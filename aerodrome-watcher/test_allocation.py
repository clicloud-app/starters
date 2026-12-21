"""Aero's Predictive Allocation view: fee share against reward share, per pool."""
import unittest

import app


def pool(addr, sym, fees, rewards, tvl=1e6):
    return {"address": addr, "symbol": sym, "url": f"https://x/{sym}", "tvl": tvl, "operatorFeesPerDay": fees, "emissionsPerDay": rewards}


class Allocation(unittest.TestCase):
    def test_ranks_under_allocated_pools_and_measures_the_error(self):
        pools = {
            "a": pool("a", "CL100-WETH/USDC", fees=600, rewards=300),  # 60% of fees, 25% of rewards
            "b": pool("b", "CL1-USDC/EURC", fees=300, rewards=300),  # 30% / 25%
            "c": pool("c", "CL200-AERO/WETH", fees=100, rewards=600),  # 10% / 50%: over-rewarded
            "d": pool("d", "CL50-tiny", fees=5, rewards=0),  # under the fee floor: left out of the ranking
        }
        a = app.allocation(pools, limit=5, min_fees=25)
        self.assertEqual([o["symbol"] for o in a["underAllocated"]], ["CL100-WETH/USDC", "CL1-USDC/EURC", "CL200-AERO/WETH"])
        top = a["underAllocated"][0]
        self.assertAlmostEqual(top["feeShare"], 600 / 1005 * 100)
        self.assertAlmostEqual(top["rewardShare"], 25.0)
        self.assertAlmostEqual(top["rewardsPerFeeDollar"], 0.5)
        self.assertAlmostEqual(a["rewardsPerFeeDollar"], 1200 / 1005)
        # Allocation error: half the total |fee share − reward share|.
        shares = [(600, 300), (300, 300), (100, 600), (5, 0)]
        expect = sum(abs(f / 1005 - r / 1200) for f, r in shares) / 2 * 100
        self.assertAlmostEqual(a["allocationError"], expect)

    def test_the_page_section_and_empty_case(self):
        self.assertEqual(app.allocation({}, 5)["underAllocated"], [])

        class W:
            def allocation(self, n):
                return app.allocation({"a": pool("a", "CL100-WETH/USDC", 600, 300), "c": pool("c", "CL200-AERO/WETH", 100, 600)}, n)

        html = app.allocation_html(W())
        self.assertIn("Where allocating earns most", html)
        self.assertIn("CL100-WETH/USDC", html)
        self.assertNotIn("CL200-AERO/WETH", html)  # over-rewarded: not a place to add allocation
        self.assertIn("Allocation error now", html)


if __name__ == "__main__":
    unittest.main()
