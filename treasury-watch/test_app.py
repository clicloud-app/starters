import os
import unittest
from unittest import mock

from eth_abi import encode

import app

SAFE = "0x420214e769e58aF4E02fc85492BD5b92F3421273"
OWNER_A, OWNER_B = "0x1111111111111111111111111111111111111111", "0x2222222222222222222222222222222222222222"
USDC = "0x833589fcd6edb6e08f4c7c32d4f71b54bda02913"


def safe_reads(owners, threshold, usdc_units):
    def multiread(items):
        out = []
        for to, sig, ret, args in items:
            if sig == "balanceOf(address)":
                out.append((usdc_units,) if to.lower() == USDC else (0,))
            elif sig == "getOwners()":
                out.append((owners,))
            elif sig == "getThreshold()":
                out.append((threshold,))
            else:
                out.append(("1.4.1",))
        return out

    return multiread


def transfer_log(frm, to, units, block=100, tx="0xaa"):
    return {"address": USDC, "topics": [app.TRANSFER, app.chain.topic_address(frm), app.chain.topic_address(to)], "data": hex(units), "transactionHash": tx, "logIndex": "0x1", "blockNumber": hex(block)}


class Treasury(unittest.TestCase):
    def setUp(self):
        app.STATE.update(safes={}, lastBlock=None, transfers=[], summaryDay=None)
        app.notify.FEED.clear()

    def run_check(self, owners, threshold, logs=(), usdc=250_000 * 10**6, head=200):
        with mock.patch.dict(os.environ, {"SAFES": SAFE, "MONTHLY_BURN_USD": "50000", "LARGE_TRANSFER_USD": "10000"}), \
                mock.patch.object(app.chain, "multiread", side_effect=safe_reads(owners, threshold, usdc)), mock.patch.object(app.chain, "eth_balance", return_value=0), \
                mock.patch.object(app.chain, "prices", return_value={USDC: 1.0}), mock.patch.object(app.chain, "block_number", return_value=head), \
                mock.patch.object(app.chain, "logs", side_effect=lambda addr, topics, s, e: [l for l in logs if (topics[1] and l["topics"][1] in topics[1]) or (len(topics) > 2 and l["topics"][2] in topics[2])]):
            return app.check()

    def test_balances_runway_and_safe_details(self):
        self.run_check([OWNER_A, OWNER_B], 2)
        s = app.STATE["safes"][SAFE.lower()]
        self.assertEqual((s["isSafe"], s["threshold"], s["totalUsd"]), (True, 2, 250_000))
        with mock.patch.dict(os.environ, {"SAFES": SAFE, "MONTHLY_BURN_USD": "50000"}):
            self.assertEqual(app.runway_months(s["totalUsd"]), 5.0)
            self.assertIn("5.0 months", app.page())

    def test_large_transfers_out_and_in_alert_and_small_ones_dont(self):
        self.run_check([OWNER_A], 1)
        logs = [transfer_log(SAFE, OWNER_B, 25_000 * 10**6, block=250, tx="0x01"), transfer_log(OWNER_A, SAFE, 50 * 10**6, block=260, tx="0x02")]
        sent = self.run_check([OWNER_A], 1, logs, head=300)
        self.assertEqual(len(sent), 1)
        self.assertIn("sent 25,000.00 USDC ($25,000) to 0x2222…2222", sent[0])
        self.assertEqual(len(app.STATE["transfers"]), 2)

    def test_signer_and_threshold_changes(self):
        self.run_check([OWNER_A, OWNER_B], 2)
        sent = self.run_check([OWNER_A], 1, head=300)
        self.assertIn("removed 0x2222…2222", sent[0])
        self.assertIn("threshold 2 → 1", sent[0])
        self.assertIn("Now 1 of 1", sent[0])

    def test_api_and_tools(self):
        self.assertEqual(app.api_treasury("/api/treasury/nope", {})[0], 400)
        names = [t["name"] for t in app.agent.mcp({"jsonrpc": "2.0", "id": 1, "method": "tools/list"})["result"]["tools"]]
        self.assertEqual(names, ["treasury"])


if __name__ == "__main__":
    unittest.main()
