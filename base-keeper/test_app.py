import json
import os
import unittest
from unittest import mock

from eth_abi import encode

os.environ.pop("LIVE", None)
import app  # noqa: E402

UPKEEP = "0x1111111111111111111111111111111111111111"
KEY = "0x" + "11" * 32  # a throwaway test key


def rpc_stub(gas=57379, base_fee=10**7, tip=10**6, fail=False):
    sent = []

    def rpc(method, params):
        if method == "eth_call":
            if fail:
                raise app.chain.RpcError("execution reverted: not due")
            data = params[0]["data"]
            if data.startswith(app.chain.calldata("checkUpkeep(bytes)", b"")[:10]):
                return "0x" + encode(["bool", "bytes"], [True, b"\x01\x02"]).hex()
            return "0x"
        if method == "eth_estimateGas":
            return hex(gas)
        if method == "eth_getBlockByNumber":
            return {"baseFeePerGas": hex(base_fee)}
        if method == "eth_maxPriorityFeePerGas":
            return hex(tip)
        if method == "eth_getTransactionCount":
            return "0x5"
        if method == "eth_sendRawTransaction":
            sent.append(params[0])
            return "0x" + "ab" * 32
        if method == "eth_getBalance":
            return hex(10**18)
        raise AssertionError(method)

    return rpc, sent


class Keeper(unittest.TestCase):
    def setUp(self):
        app.STATE.update(jobs={}, sent=[], lastDue={})
        app.notify.FEED.clear()

    def test_dry_run_example_simulates_and_reports(self):
        rpc, sent = rpc_stub()
        with mock.patch.dict(os.environ, {"UPKEEPS": "", "CALLS": ""}), mock.patch.object(app.chain, "rpc", side_effect=rpc):
            app.run()
        [job] = app.STATE["jobs"].values()
        self.assertEqual((job["simulated"], job["gas"]), (True, 57379))
        self.assertIn("Dry run", app.notify.feed(1)[0]["text"])
        self.assertEqual(sent, [])

    def test_scheduled_calls_wait_their_turn(self):
        rpc, _ = rpc_stub()
        calls = json.dumps([{"label": "Harvest", "to": UPKEEP, "signature": "harvest()", "args": [], "everyMinutes": 60}])
        with mock.patch.dict(os.environ, {"CALLS": calls, "UPKEEPS": ""}), mock.patch.object(app.chain, "rpc", side_effect=rpc):
            app.run()
            app.run()
        self.assertEqual(len(app.notify.feed(5)), 1)

    def test_live_upkeep_is_signed_for_the_right_chain_and_target(self):
        rpc, sent = rpc_stub()
        env = {"LIVE": "1", "KEEPER_PRIVATE_KEY": KEY, "UPKEEPS": UPKEEP, "CALLS": "[]", "MAX_GAS_GWEI": "1"}
        with mock.patch.dict(os.environ, env), mock.patch.object(app.chain, "rpc", side_effect=rpc):
            app.run()
        self.assertEqual(len(sent), 1)
        from eth_account import Account
        from eth_account.typed_transactions import TypedTransaction

        from hexbytes import HexBytes

        tx = TypedTransaction.from_bytes(HexBytes(sent[0])).as_dict()
        self.assertEqual(tx["chainId"], 8453)
        self.assertEqual(tx["to"].lower() if isinstance(tx["to"], str) else "0x" + tx["to"].hex(), UPKEEP)
        self.assertEqual(tx["nonce"], 5)
        self.assertEqual(tx["data"] if isinstance(tx["data"], str) else "0x" + tx["data"].hex(), app.chain.calldata("performUpkeep(bytes)", b"\x01\x02"))
        self.assertLessEqual(tx["maxFeePerGas"], 10**9)
        self.assertIn("Kept: Upkeep", app.notify.feed(1)[0]["text"])

    def test_holds_when_gas_is_over_the_cap_and_never_sends_elsewhere(self):
        rpc, sent = rpc_stub(base_fee=5 * 10**9)
        with mock.patch.dict(os.environ, {"LIVE": "1", "KEEPER_PRIVATE_KEY": KEY, "UPKEEPS": UPKEEP, "CALLS": "[]", "MAX_GAS_GWEI": "1"}), mock.patch.object(app.chain, "rpc", side_effect=rpc):
            app.run()
            self.assertIn("over the 1 gwei cap", app.STATE["jobs"][UPKEEP]["refused"])
            self.assertEqual(app.send("x", "0x2222222222222222222222222222222222222222", "0x", {"gas": 1})["refused"], "not one of the configured contracts")
        self.assertEqual(sent, [])

    def test_failed_simulation_is_never_sent(self):
        rpc, sent = rpc_stub(fail=True)
        calls = json.dumps([{"label": "Harvest", "to": UPKEEP, "signature": "harvest()", "args": [], "everyMinutes": 1}])
        with mock.patch.dict(os.environ, {"LIVE": "1", "KEEPER_PRIVATE_KEY": KEY, "CALLS": calls, "UPKEEPS": ""}), mock.patch.object(app.chain, "rpc", side_effect=rpc):
            app.run()
        [job] = app.STATE["jobs"].values()
        self.assertFalse(job["simulated"])
        self.assertEqual(sent, [])

    def test_paid_check_and_page(self):
        rpc, _ = rpc_stub()
        with mock.patch.object(app.chain, "rpc", side_effect=rpc):
            code, data = app.api_check("", {"target": UPKEEP})
        self.assertEqual((code, data["needed"], data["performData"]), (200, True, "0x0102"))
        self.assertEqual(app.api_check("", {"target": "x"})[0], 400)
        with mock.patch.dict(os.environ, {"UPKEEPS": "", "CALLS": ""}), mock.patch.object(app.chain, "rpc", side_effect=rpc):
            self.assertIn("DRY RUN", app.page())


if __name__ == "__main__":
    unittest.main()
