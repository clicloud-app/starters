"""Drop 88: staked positions, near-edge warnings, richer alerts, Telegram pairing and commands,
wallets changed without a redeploy, the cleaner pool list, cached pool metadata and scan status.
Run with: python -m unittest test_drop88.py (no network)."""
import asyncio
import os
import tempfile
import unittest
from unittest import mock

from eth_abi import encode as abi_encode
from web3 import Web3

import chain
import scout
import telegram
import watcher

W = "0x9BfA762364a5464e5E763c8912288D57f14065C4"


def pos(**kw):
    base = {
        "wallet": W, "pool": "0xP", "symbol": "CL50-WETH/USDC", "token0": "WETH", "token1": "USDC", "id": 9149134, "cl": True,
        "in_range": True, "tick": -203033, "tick_lower": -203300, "tick_upper": -202950, "price": 1519.0, "price_lower": 1502.0,
        "price_upper": 1555.0, "edge_pct": 0.83, "edge_side": "top", "staked": False, "value_usd": 33.0, "fees_usd": 0.04,
        "emissions": 0.0, "emissions_symbol": "", "emissions_usd": None, "apr": 120.0,
    }
    base.update(kw)
    return base


class RangeView(unittest.TestCase):
    def test_price_and_nearest_edge(self):
        v = chain.range_view(-203033, -203300, -202950, 18, 6)
        self.assertAlmostEqual(v["price"], 1523.46, delta=0.05)  # USDC per WETH
        self.assertEqual(v["edge_side"], "top")
        self.assertAlmostEqual(v["edge_pct"], 0.83, delta=0.01)  # 83 ticks up
        self.assertIsNone(chain.range_view(-202900, -203300, -202950, 18, 6)["edge_pct"])  # out of range: no edge


class Alerts(unittest.TestCase):
    def test_near_edge_warns_once(self):
        k = "k"
        prev = watcher.carry({}, {k: pos()}, 0)
        now = watcher.carry(prev, {k: pos(edge_pct=0.2)}, 60)
        msgs = watcher.changes(prev, now, at=60)
        self.assertEqual(len(msgs), 1)
        self.assertIn("Close to the edge", msgs[0])
        self.assertIn("0.20% from the top", msgs[0])
        self.assertIn("price 1,519 USDC per WETH, range 1,502–1,555", msgs[0])
        again = watcher.carry(now, {k: pos(edge_pct=0.15)}, 120)
        self.assertEqual(watcher.changes(now, again, at=120), [])  # still near: no repeat

    def test_out_of_range_says_how_long_when_it_comes_back(self):
        k = "k"
        a = watcher.carry({}, {k: pos()}, 0)
        b = watcher.carry(a, {k: pos(in_range=False, tick=-202900, edge_pct=None)}, 1000)
        out = watcher.changes(a, b, at=1000)
        self.assertIn("Out of range", out[0])
        self.assertIn("$0.04 in fees unclaimed", out[0])
        c = watcher.carry(b, {k: pos(in_range=False, tick=-202900, edge_pct=None)}, 5000)
        self.assertEqual(c[k]["out_since"], 1000)  # keeps the start
        d = watcher.carry(c, {k: pos()}, 1000 + 3 * 3600 + 20 * 60)
        back = watcher.changes(c, d, at=1000 + 3 * 3600 + 20 * 60)
        self.assertIn("Back in range", back[0])
        self.assertIn("after 3h 20m out", back[0])

    def test_staked_position_talks_about_aero(self):
        k = "k"
        a = watcher.carry({}, {k: pos(staked=True, fees_usd=None, emissions=12.5, emissions_symbol="AERO", emissions_usd=6.25)}, 0)
        b = watcher.carry(a, {k: pos(staked=True, in_range=False, tick=-202900, edge_pct=None, fees_usd=None, emissions=12.5, emissions_symbol="AERO", emissions_usd=6.25)}, 60)
        (msg,) = watcher.changes(a, b, at=60)
        self.assertIn("isn't earning AERO", msg)
        self.assertIn("12.50 AERO ($6.25) unclaimed", msg)

    def test_status_lists_positions(self):
        text = watcher.status({"k": pos()}, 1, at=0)
        self.assertTrue(text.startswith("Watching 1 Aerodrome position across 1 wallet:"))
        self.assertIn("in range, 0.83% from the top", text)
        self.assertIn("Total $33.00", text)
        self.assertIn("no Aerodrome positions found yet", watcher.status({}, 2))


class Pairing(unittest.TestCase):
    def setUp(self):
        self.env = mock.patch.dict(os.environ, {"TELEGRAM_BOT_TOKEN": "123:abc"}, clear=False)
        self.env.start()
        os.environ.pop("TELEGRAM_CHAT_ID", None)
        self.saved = 0
        self.state = {}
        self.bot = telegram.Bot(self.state, self._save, {"status": lambda a: "STATUS", "watch": lambda a: f"WATCH {a}"})
        self.bot.username = "my_scout_bot"

    def tearDown(self):
        self.env.stop()

    def _save(self):
        self.saved += 1

    def msg(self, text, chat_id=42):
        return {"message": {"text": text, "chat": {"id": chat_id, "type": "private"}}}

    def test_link_then_start_connects_and_rotates_the_code(self):
        link = self.bot.connect_link()
        code = self.state["code"]
        self.assertEqual(link, f"https://t.me/my_scout_bot?start={code}")
        self.assertIn("Open the Connect Telegram link", self.bot.handle(self.msg("/start wrong"))[1])
        chat, reply = self.bot.handle(self.msg(f"/start {code}"))
        self.assertEqual(chat, "42")
        self.assertIn("Connected", reply)
        self.assertIn("STATUS", reply)
        self.assertEqual(self.state["chat"], "42")
        self.assertNotEqual(self.state["code"], code)  # the old link can't be reused
        self.assertIsNone(self.bot.connect_link())  # and the page stops showing one

    def test_strangers_get_nothing(self):
        self.bot.handle(self.msg(f"/start {self.state['code']}"))
        self.assertIsNone(self.bot.handle(self.msg("/status", chat_id=99)))
        self.assertIn("another chat", self.bot.handle(self.msg("/start abc", chat_id=99))[1])

    def test_commands_and_disconnect(self):
        self.bot.handle(self.msg(f"/start {self.state['code']}"))
        self.assertEqual(self.bot.handle(self.msg(f"/watch {W}"))[1], f"WATCH {W}")
        self.assertEqual(self.bot.handle(self.msg("/status@my_scout_bot"))[1], "STATUS")
        self.assertIn("/watch", self.bot.handle(self.msg("/nope"))[1])
        self.assertIn("Disconnected", self.bot.handle(self.msg("/disconnect"))[1])
        self.assertNotIn("chat", self.state)

    def test_a_fixed_channel_needs_no_link(self):
        with mock.patch.dict(os.environ, {"TELEGRAM_CHAT_ID": "@scoutchannel"}):
            self.assertIsNone(self.bot.connect_link())
            post = {"channel_post": {"text": "/status", "chat": {"id": -100, "username": "scoutchannel"}}}
            self.assertEqual(self.bot.handle(post)[1], "STATUS")


class Wallets(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.env = mock.patch.dict(os.environ, {"STATE_PATH": os.path.join(self.dir, "s.json"), "WALLETS": W, "SCOUT": "on"})
        self.env.start()

    def tearDown(self):
        self.env.stop()

    def test_watch_and_unwatch_survive_a_restart(self):
        import app

        w = app.Watch()
        other = "0x2222222222222222222222222222222222222222"
        self.assertIn("isn't a Base address", w.watch_wallet("0x12"))
        self.assertIn("Watching 0x2222…2222 too", w.watch_wallet(other))
        self.assertIn("Already watching", w.watch_wallet(other.upper().replace("0X", "0x")))
        self.assertIn("Stopped watching", w.unwatch_wallet(W))
        self.assertEqual(app.Watch().wallets, [other])  # saved, and wins over WALLETS

    def test_test_alert_once_a_minute(self):
        import app

        w = app.Watch()
        with mock.patch("notify.configured", return_value=["Telegram"]), mock.patch("notify.send") as send:
            self.assertIn("Sent a test alert", w.test_alert())
            self.assertIn("less than a minute ago", w.test_alert())
        send.assert_called_once()

    def test_page_shows_connect_link_and_busy_state(self):
        import app

        w = app.Watch()
        w.bot = mock.Mock(connect_link=lambda: "https://t.me/b?start=x", error=None, chat=None)
        w.scanning_since = 1.0
        html = app.page(w)
        self.assertIn("Connect Telegram", html)
        self.assertIn("Updating the pools", html)


class PoolList(unittest.TestCase):
    def test_hot_pools_go_after_steady_ones(self):
        pools = {
            "a": {"symbol": "A", "tvl": 1e6, "apr": 30000, "hot": True},
            "b": {"symbol": "B", "tvl": 1e6, "apr": 400, "hot": False},
            "c": {"symbol": "C", "tvl": 1e6, "apr": 90, "hot": False},
        }
        self.assertEqual([p["symbol"] for p in scout.rank(pools, 3)], ["B", "C", "A"])
        self.assertEqual([p["symbol"] for p in scout.rank(pools, 3, sort="tvl")][0], "A")  # other sorts don't care

    def test_page_shows_both_aprs_links_and_tags(self):
        import app

        env = mock.patch.dict(os.environ, {"STATE_PATH": os.path.join(tempfile.mkdtemp(), "s.json"), "WALLETS": "", "SCOUT": "on"})
        env.start()
        try:
            w = app.Watch()
            w.pools = {"x": {"symbol": "CL10-USDC/ORCLc", "cl": True, "fee": 0.05, "tvl": 2e5, "apr": 1400, "emissionsApr": 1400, "feeApr": 12.5,
                             "hot": True, "stocks": ["ORCLc"], "url": "https://aerodrome.finance/deposit?x", "emissionsPerDay": 4000, "emissionsToken": "AERO", "volume": 0}}
            html = app.page(w)
        finally:
            env.stop()
        self.assertIn("Staked APR", html)
        self.assertIn("12.5%", html)
        self.assertIn("stock: ORCLc", html)
        self.assertIn("volatile", html)
        self.assertIn('href="https://aerodrome.finance/deposit?x"', html)


# ------------------------------------------------------------------ a fake chain for the V3 readers

NFPM = Web3.to_checksum_address("0x4857db576ee0e45f10525ec59527bfd10beec60b")
FACTORY = Web3.to_checksum_address(chain._V3_FACTORIES[0])
POOL = Web3.to_checksum_address("0x4a7af46bc8abc00048c6c7920a1488daf568366c")
GAUGE = Web3.to_checksum_address("0x46a9dca72d78366571be583aa69c1dc16e6889fb")
WETH, USDC, AERO = chain._WETH, chain._USDC, Web3.to_checksum_address(chain._AERO)
CALLS = {"allPools": 0}


class Fn:
    def __init__(self, fn, args, contract):
        self.fn, self.args, self.c = fn, args, contract

    async def call(self, block_identifier="latest"):
        return self.c.answer(self.fn, self.args, block_identifier)


class Contract:
    def __init__(self, address):
        self.address = Web3.to_checksum_address(address)

    @property
    def functions(self):
        outer = self

        class F:
            def __getattr__(self, fn):
                return lambda *args: Fn(fn, args, outer)

        return F()

    def answer(self, fn, args, block):
        a = self.address
        if fn == "aggregate3":
            return [self.sub(t, d, block) for t, _, d in args[0]]
        if a == NFPM:
            if fn == "balanceOf":
                return 0  # nothing in the wallet itself: the one position is staked
            if fn == "factory":
                return FACTORY
            if fn == "positions":
                return (0, "0x0", WETH, USDC, 50, -203300, -202950, 0x2C7BD535BC6C, 0, 0, 0, 0)
        if a == FACTORY and fn == "getPool":
            return POOL
        if a == POOL and fn == "slot0":
            return (int((1.0001 ** -203033) ** 0.5 * 2**96), -203033, 0, 0, 0, True)
        if a == GAUGE:
            return {"nft": NFPM, "stakedValues": [9149134], "earned": 25 * 10**18}[fn]
        if fn == "symbol":
            return {WETH: "WETH", USDC: "USDC", AERO: "AERO"}[a]
        if fn == "decimals":
            return {WETH: 18, USDC: 6, AERO: 18}[a]
        if fn == "getManyRatesToEthWithCustomConnectors":
            return [{WETH: 10**18, USDC: 660_000_000_000_000_000_000_000_000, AERO: 330_000_000_000_000}[t] for t in args[0]]
        raise AssertionError(f"unexpected {fn} on {a}")

    def sub(self, target, data, block):
        sel, target = data[:4].hex(), Web3.to_checksum_address(target)
        if target == FACTORY and sel == "efde4e64":
            return True, abi_encode(["uint256"], [1])
        if target == FACTORY and sel == "41d1de97":
            CALLS["allPools"] += 1
            return True, abi_encode(["address"], [POOL])
        if target == POOL:
            vals = {"0dfe1681": (["address"], [WETH]), "d21220a7": (["address"], [USDC]), "d0c93a7c": (["int24"], [50]), "a6f19c84": (["address"], [GAUGE])}
            return (True, abi_encode(*vals[sel])) if sel in vals else (False, b"")
        if target == GAUGE and sel == "ae775c32":
            return True, abi_encode(["uint256"], [1])
        if sel == "95d89b41":
            return True, abi_encode(["string"], [{WETH: "WETH", USDC: "USDC", AERO: "AERO"}[target]])
        if sel == "313ce567":
            return True, abi_encode(["uint8"], [{WETH: 18, USDC: 6, AERO: 18}[target]])
        return False, b""


class FakeWeb3:
    codec = Web3().codec

    class eth:
        @staticmethod
        def contract(address, abi):
            return Contract(address)

    @staticmethod
    def to_checksum_address(a):
        return Web3.to_checksum_address(a)


class StakedPositions(unittest.TestCase):
    def setUp(self):
        chain._static.update(at=0.0, pools={}, tokens={})
        chain._pool_rows.clear()
        CALLS["allPools"] = 0

    def test_finds_a_position_staked_in_a_gauge(self):
        out = asyncio.run(chain._v3_positions(FakeWeb3(), W))
        (p,) = out.values()
        self.assertTrue(p["staked"])
        self.assertEqual(p["id"], 9149134)
        self.assertEqual(p["emissions"], 25.0)
        self.assertEqual(p["emissions_symbol"], "AERO")
        self.assertAlmostEqual(p["emissions_usd"], 25 * 0.5, delta=0.01)  # AERO at half a USDC here
        self.assertIsNone(p["fees_usd"])  # staked: its fees go to voters
        self.assertTrue(p["in_range"])
        self.assertEqual(p["edge_side"], "top")

    def test_pool_metadata_is_read_once(self):
        asyncio.run(chain._v3_positions(FakeWeb3(), W))
        asyncio.run(chain._v3_positions(FakeWeb3(), W))
        self.assertEqual(CALLS["allPools"], 1)


if __name__ == "__main__":
    unittest.main()
