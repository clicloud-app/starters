"""The Slipstream V3 maths in chain.py, checked against a real position (WETH/USDC CL50 on Base)."""
import math
import unittest

import chain


class SlipstreamV3(unittest.TestCase):
    def test_amounts_and_value(self):
        liquidity, tick = 0x2C7BD535BC6C, -203033
        a0, a1 = chain.amounts(liquidity, int(math.sqrt(1.0001**tick) * 2**96), -203300, -202950)
        self.assertAlmostEqual(a0 / 1e18, 0.00519, places=4)  # WETH
        self.assertAlmostEqual(a1 / 1e6, 25.32, places=1)  # USDC
        prices = chain.usd_prices({chain._USDC: 660442896993743034154498697, chain._WETH: 10**18}, {chain._USDC: 6, chain._WETH: 18})
        self.assertAlmostEqual(prices[chain._USDC], 1.0)
        self.assertAlmostEqual(prices[chain._WETH], 1514.14, places=1)

    def test_out_of_range_holds_one_token(self):
        below = chain.amounts(10**12, int(math.sqrt(1.0001**-203400) * 2**96), -203300, -202950)
        above = chain.amounts(10**12, int(math.sqrt(1.0001**-202900) * 2**96), -203300, -202950)
        self.assertGreater(below[0], 0)
        self.assertEqual(below[1], 0)
        self.assertEqual(above[0], 0)
        self.assertGreater(above[1], 0)


if __name__ == "__main__":
    unittest.main()
