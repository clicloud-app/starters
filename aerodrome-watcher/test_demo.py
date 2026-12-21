"""Drop 88.1, the demo pieces: the buyer agent's x402 payment, range suggestions, the range bar and
sparklines, the epoch countdown, mute, alert buttons, the live feed and the share card. No network."""
import base64
import json
import os
import tempfile
import time
import unittest
from datetime import datetime, timezone
from unittest import mock

from eth_account import Account
from eth_account.messages import encode_typed_data

import buyer_agent
import watcher

OPTION = {
    "scheme": "exact", "network": "eip155:8453", "amount": "10000", "asset": "0x833589fCD6eDb6E08f4c7C32D4f71b54bdA02913",
    "payTo": "0x2222222222222222222222222222222222222222", "maxTimeoutSeconds": 120, "extra": {"name": "USD Coin", "version": "2"},
}


class Buyer(unittest.TestCase):
    def test_signs_a_transfer_authorization_the_facilitator_can_check(self):
        acct = Account.create()
        header = json.loads(base64.b64decode(buyer_agent.sign(acct, OPTION, now=1_000_000)))
        self.assertEqual(header["x402Version"], 2)
        self.assertEqual(header["accepted"], OPTION)
        auth = header["payload"]["authorization"]
        self.assertEqual((auth["from"], auth["to"], auth["value"]), (acct.address, OPTION["payTo"], "10000"))
        self.assertEqual((auth["validAfter"], auth["validBefore"]), ("999940", "1000120"))
        msg = {
            "types": buyer_agent.TYPES, "primaryType": "TransferWithAuthorization",
            "domain": {"name": "USD Coin", "version": "2", "chainId": 8453, "verifyingContract": OPTION["asset"]},
            "message": {**{k: int(v) if k.startswith(("value", "valid")) else v for k, v in auth.items()}},
        }
        self.assertEqual(Account.recover_message(encode_typed_data(full_message=msg), signature=header["payload"]["signature"]), acct.address)

    def test_pays_the_402_and_respects_the_budget(self):
        acct = Account.create()
        sent = []

        class R:
            def __init__(self, code, body, headers=None):
                self.status_code, self._b, self.headers, self.text = code, body, headers or {}, json.dumps(body)

            def json(self):
                return self._b

            def raise_for_status(self):
                pass

        class S:
            def get(self, url, headers=None, timeout=None):
                sent.append(headers or {})
                if not headers:
                    return R(402, {"x402Version": 2, "accepts": [{**OPTION, "network": "solana:x"}, OPTION]})
                return R(200, {"pools": [{"address": "0xP", "symbol": "CL100-WETH/USDC", "apr": 395.3}]})

        paid, data = buyer_agent.buy(S(), acct, "https://scout/api/opportunities", 1_000_000)
        self.assertEqual(paid, 10_000)
        self.assertEqual(data["pools"][0]["symbol"], "CL100-WETH/USDC")
        self.assertIn("PAYMENT-SIGNATURE", sent[1])
        with self.assertRaises(SystemExit):
            buyer_agent.buy(S(), acct, "https://scout/api/opportunities", 5_000)  # costs more than is left


class FixRange(unittest.TestCase):
    def test_same_width_centred_on_the_price(self):
        p = {"cl": True, "price_lower": 1502.0, "price_upper": 1555.0, "price": 1580.0, "apr": 120.0}
        s = watcher.suggest_range(p)
        self.assertAlmostEqual(s["upper"] / s["lower"], 1555 / 1502, places=6)
        self.assertAlmostEqual((s["upper"] * s["lower"]) ** 0.5, 1580, places=6)
        self.assertIn("1,553–1,608", watcher.fix_text(p))
        self.assertIsNone(watcher.suggest_range({"cl": False}))


class Visuals(unittest.TestCase):
    def test_range_bar_and_spark(self):
        import app

        p = {"price_lower": 1502.0, "price_upper": 1555.0, "price": 1523.0, "in_range": True, "near_edge": False}
        bar = app.range_bar(p, [[0, 1510.0], [60, 1520.0], [120, 1523.0]])
        self.assertIn("<svg class=rbar", bar)
        self.assertIn('aria-label="Price 1,523, range 1,502 to 1,555"', bar)
        self.assertNotIn("polyline", bar)  # the day's prices widen the span; the line is its own sparkline
        self.assertIn("var(--bad)", app.range_bar({**p, "price": 1600.0, "in_range": False}))
        self.assertEqual(app.spark([1.0]), "")
        self.assertIn("polyline", app.spark([1.0, 3.0, 2.0]))

    def test_next_epoch_is_thursday_midnight_utc(self):
        import app

        tue = datetime(2026, 12, 22, 15, 0, tzinfo=timezone.utc).timestamp()
        self.assertEqual(datetime.fromtimestamp(app.next_epoch(tue), timezone.utc), datetime(2026, 12, 24, tzinfo=timezone.utc))
        thu = datetime(2026, 12, 24, 0, 0, 1, tzinfo=timezone.utc).timestamp()
        self.assertEqual(datetime.fromtimestamp(app.next_epoch(thu), timezone.utc), datetime(2026, 12, 31, tzinfo=timezone.utc))


class AppBits(unittest.TestCase):
    def setUp(self):
        self.env = mock.patch.dict(os.environ, {"STATE_PATH": os.path.join(tempfile.mkdtemp(), "s.json"), "WALLETS": "0x9BfA762364a5464e5E763c8912288D57f14065C4", "SCOUT": "on"})
        self.env.start()

    def tearDown(self):
        self.env.stop()

    def test_mute_keeps_alerts_on_the_page_only(self):
        import app

        w = app.Watch()
        self.assertIn("Muted for 1h 0m", w.mute(""))
        with mock.patch("notify.send") as send:
            w.say("Out of range: x")
        send.assert_not_called()
        self.assertEqual(w.feed[-1]["text"], "Out of range: x")
        w.unmute()
        with mock.patch("notify.send") as send:
            w.say("Back in range: x")
        send.assert_called_once()

    def test_alert_buttons(self):
        import app

        w = app.Watch()
        rows = w.buttons({"cl": True, "in_range": False, "url": "https://aerodrome.finance/deposit?x"})
        self.assertEqual(rows[0], [{"text": "Fix range on Aerodrome", "url": "https://aerodrome.finance/deposit?x"}])
        self.assertEqual([b["callback_data"] for b in rows[1]], ["status", "mute"])

    def test_history_and_live_feed(self):
        import app

        w = app.Watch()
        reading = {"k": {"wallet": "0x9BfA762364a5464e5E763c8912288D57f14065C4", "symbol": "CL50-WETH/USDC", "id": 1, "cl": True, "in_range": True,
                         "tick": 0, "tick_lower": -1, "tick_upper": 1, "price": 1523.0, "price_lower": 1502.0, "price_upper": 1555.0, "edge_pct": 0.8,
                         "edge_side": "top", "staked": False, "value_usd": 33.0, "fees_usd": 0.04, "emissions": 0.0, "emissions_symbol": "",
                         "emissions_usd": None, "apr": None}}

        async def read(_w):
            return {k: dict(v) for k, v in reading.items()}

        with mock.patch("notify.send"):
            w.look(read)
            w.look(read)
        self.assertEqual(len(w.price_hist["k"]), 2)
        live = w.live()
        self.assertTrue(live["feed"][0]["text"].startswith("Watching 1 Aerodrome position"))
        self.assertIn("ago", live["feed"][0])
        html = app.page(w)
        self.assertIn("<svg class=rbar", html)
        self.assertIn("/api/live", html)
        self.assertIn('property=og:image content="/card.png"', html)
        # The positions come before the pools and feed, the feed is short, and multi-line alerts keep their lines.
        w.scout = True
        w.feed = [{"at": time.time() - i, "text": f"3 pool changes this scan, including:\n- APR up: A{i}\n- APR up: B{i}"} for i in range(20)]
        html = app.page(w)
        self.assertLess(html.index("Watched positions"), html.index("Best pools right now"))
        self.assertEqual(html.count("pool changes this scan"), app.FEED_LINES)
        self.assertIn("including:<br>- APR up: A0<br>- APR up: B0", html)
        self.assertLessEqual(len(w.live()["feed"]), app.FEED_LINES)

    def test_card_png(self):
        import app
        import card

        w = app.Watch()
        png = card.png(w.card_facts())
        self.assertEqual(png[:8], b"\x89PNG\r\n\x1a\n")


if __name__ == "__main__":
    unittest.main()
