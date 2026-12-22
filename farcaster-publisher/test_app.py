import os
import unittest
from unittest import mock

import app


class R:
    status_code = 200

    def __init__(self, j):
        self.j = j

    def json(self):
        return self.j


class Publisher(unittest.TestCase):
    def setUp(self):
        app.STATE.update(casts=[], seen={}, relayed={}, digestDay=None)

    def test_publish_needs_the_secret_and_dry_runs_without_neynar(self):
        with mock.patch.dict(os.environ, {"PUBLISH_SECRET": "s", "NEYNAR_API_KEY": "", "NEYNAR_SIGNER_UUID": "", "FARCASTER_CHANNEL": "base"}):
            self.assertEqual(app.api_publish({"text": "gm"}, {"authorization": "Bearer x"})[0], 401)
            code, r = app.api_publish({"text": "gm Base", "embeds": ["https://clicloud.app", "javascript:x"]}, {"authorization": "Bearer s"})
        self.assertEqual(code, 200)
        self.assertEqual(r["would"], {"text": "gm Base", "embeds": [{"url": "https://clicloud.app"}], "channel_id": "base"})

    def test_deduplicates_and_caps_per_hour(self):
        with mock.patch.dict(os.environ, {"NEYNAR_API_KEY": "", "MAX_CASTS_PER_HOUR": "2"}):
            app.publish("one")
            self.assertIn("already cast", app.publish("one")["skipped"])
            app.publish("two")
            self.assertIn("hourly cap", app.publish("three")["skipped"])

    def test_relays_only_new_items_from_other_agents(self):
        feeds = [{"feed": [{"at": 100, "text": "old alert", "kind": "warn"}]},
                 {"feed": [{"at": 100, "text": "old alert"}, {"at": 200, "text": "Liquidation risk: Morpho …", "kind": "danger"}, {"at": 210, "text": "Paid call", "paid": True}]}]
        with mock.patch.dict(os.environ, {"RELAY_FROM": "https://watcher-00d176.clicloud.dev", "NEYNAR_API_KEY": ""}), mock.patch.object(app.requests, "get", side_effect=[R(f) for f in feeds]) as g:
            self.assertEqual(app.relay(), 0)  # first look: starts from now
            self.assertEqual(app.relay(), 1)
        self.assertEqual(g.call_args[0][0], "https://watcher-00d176.clicloud.dev/api/live")
        self.assertEqual([c["text"] for c in app.STATE["casts"]], ["Liquidation risk: Morpho …"])
        self.assertEqual(app.STATE["casts"][0]["source"], "watcher-00d176")

    def test_digest_reads_prices_moves_and_gas(self):
        px = {app.chain.KNOWN_WETH: 1476.0, "0x3f5bf3edac59d650d8fdf9657a71f2f904a3a4ee": 0.385, "0xcbb7c0000ab88b473b1f5afd9ef808440eed33bf": 44950.0}
        moves = {"coins": {"base:0x4200000000000000000000000000000000000006": -3.74, "base:0x3f5bF3EdAc59d650D8fDf9657a71F2f904A3a4Ee": -5.66, "base:0xcbB7C0000aB88B473b1f5aFd9ef808440eed33Bf": -0.02}}
        with mock.patch.object(app.chain, "prices", return_value=px), mock.patch.object(app.requests, "get", return_value=R(moves)), mock.patch.object(app.chain, "rpc", return_value=hex(5_000_000)):
            t = app.digest_text()
        self.assertEqual(t, "Base today: ETH $1,476 (-3.7%) · AERO $0.3850 (-5.7%) · cbBTC $44,950 (flat) · gas 0.0050 gwei")

    def test_page_shows_dry_run(self):
        with mock.patch.object(app, "digest_text", return_value="Base today: …"), mock.patch.dict(os.environ, {"NEYNAR_API_KEY": ""}):
            self.assertIn("DRY RUN", app.page())


if __name__ == "__main__":
    unittest.main()
