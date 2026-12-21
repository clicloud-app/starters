"""The V3 pool scan in chain.py, against a fake chain that answers Multicall3 like Base does."""
import asyncio
import unittest

from eth_abi import decode as abi_decode, encode as abi_encode
from web3 import Web3

import chain

POOL = Web3.to_checksum_address("0x4a7af46bc8abc00048c6c7920a1488daf568366c")
FACTORY = Web3.to_checksum_address(chain._V3_FACTORIES[0])
WETH, USDC, AERO = chain._WETH, chain._USDC, chain._AERO
GAUGE = Web3.to_checksum_address("0x46a9dca72d78366571be583aa69c1dc16e6889fb")
Q = 2**128


QUIET = False  # set by a test: the pool went untouched for three hours before the window
NO_HOUR = False  # set by a test: nobody touched the pool in the last hour; it last moved a day ago


def answers(block):
    later = block == "latest"
    long_ago = block == 0  # the fake chain's day-back block
    last_then = 1_000_000 - (3 * 3600 if QUIET else 3600)
    if NO_HOUR:
        last = {"latest": 1_000_000 - 7200}.get(block, 1_000_000 - 7200 if not long_ago else 1_000_000 - 86_400)
    else:
        last = 1_000_000 if later else last_then
    grew = later or (NO_HOUR and not long_ago)
    # Seconds per unit of staked liquidity: the rewards above streamed over 1h (3h when QUIET, 22h when
    # NO_HOUR), with 3e15 staked; the scan divides reward growth by this growth.
    secs = 22 * 3600 if NO_HOUR else (3 * 3600 if QUIET else 3600)
    sps = 7 * Q + (secs * Q) // (3 * 10**15) if grew else 7 * Q
    return {
        ("00d0139a", POOL): (["uint160"], [sps % 2**160]),
        ("d0b06f5d", POOL): (["uint48"], [last]),
        ("efde4e64", FACTORY): (["uint256"], [1]),
        ("41d1de97", FACTORY): (["address"], [POOL]),
        ("0dfe1681", POOL): (["address"], [WETH]),
        ("d21220a7", POOL): (["address"], [USDC]),
        ("d0c93a7c", POOL): (["int24"], [50]),
        ("ddca3f43", POOL): (["uint24"], [500]),  # 0.05%
        ("1a686502", POOL): (["uint128"], [4 * 10**15]),
        ("3ab04b20", POOL): (["uint128"], [3 * 10**15]),
        ("a6f19c84", POOL): (["address"], [GAUGE]),
        # Over the hour: 3e15 staked liquidity earned 3,600 AERO; 1e15 unstaked earned 0.36 WETH + 540 USDC in fees.
        ("57806ada", POOL): (["uint256"], [(5 * Q + (3600 * 10**18 * Q) // (3 * 10**15)) if grew else 5 * Q]),
        ("f3058399", POOL): (["uint256"], [((36 * 10**16) * Q) // 10**15 if later else 0]),
        ("46141319", POOL): (["uint256"], [((540 * 10**6) * Q) // 10**15 if later else 0]),
        ("95d89b41", WETH): (["string"], ["WETH"]),
        ("95d89b41", USDC): (["string"], ["USDC"]),
        ("95d89b41", AERO): (["string"], ["AERO"]),
        ("313ce567", WETH): (["uint8"], [18]),
        ("313ce567", USDC): (["uint8"], [6]),
        ("313ce567", AERO): (["uint8"], [18]),
    }


class FakeFn:
    def __init__(self, calls):
        self.calls = calls

    async def call(self, block_identifier="latest"):
        table = answers(block_identifier)
        out = []
        for target, _, data in self.calls:
            sel = data[:4].hex()
            if sel == chain._BALANCE[2:]:
                token = Web3.to_checksum_address(target)
                out.append((True, abi_encode(["uint256"], [10 * 10**18 if token == WETH else 30_000 * 10**6])))
                continue
            hit = table.get((sel, Web3.to_checksum_address(target)))
            out.append((True, abi_encode(*hit)) if hit else (False, b""))
        return out


class FakeEth:
    block_number = None

    def __init__(self):
        async def bn():
            return 10_000
        self._bn = bn

    def __getattribute__(self, name):
        if name == "block_number":
            return object.__getattribute__(self, "_bn")()
        return object.__getattribute__(self, name)

    async def get_block(self, n):
        return {"timestamp": 1_000_000 + (n - 10_000) * 2}  # 2-second blocks

    def contract(self, address, abi):
        class C:
            class functions:
                @staticmethod
                def aggregate3(calls):
                    return FakeFn(calls)
        return C()


class FakeWeb3:
    codec = Web3().codec
    eth = FakeEth()

    @staticmethod
    def to_checksum_address(a):
        return Web3.to_checksum_address(a)


async def flat_prices(web3, gate, tokens, meta):
    return {WETH: 3000.0, USDC: 1.0, AERO: 1.0}


class V3Pools(unittest.TestCase):
    def test_one_pool(self):
        chain._WINDOW = 1800  # one hour of 2-second blocks
        rows = asyncio.run(chain.read_v3_pools(FakeWeb3(), prices_for=flat_prices))
        r = rows[POOL.lower()]
        self.assertEqual(r["symbol"], "CL50-WETH/USDC")
        self.assertAlmostEqual(r["tvl"], 60_000, delta=1)  # 10 WETH at $3,000 + 30,000 USDC
        self.assertAlmostEqual(r["emissionsPerDay"], 3600 * 24, delta=5)  # 3,600 AERO an hour at $1
        self.assertAlmostEqual(r["fee"], 0.05)
        # Fees: (0.36 WETH x $3,000 + $540) an hour = $1,620/h; volume = fees / 0.05%.
        self.assertAlmostEqual(r["volume"], 1620 * 24 / 0.0005, delta=50)
        # Stakers: $86,400/day of AERO on the staked three quarters of $60,000.
        self.assertAlmostEqual(r["emissionsApr"], 86_400 * 365 / 45_000 * 100, delta=10)
        # Unstaked liquidity: $1,620/h of fees on the other quarter.
        self.assertAlmostEqual(r["feeApr"], 1620 * 24 * 365 / 15_000 * 100, delta=10)
        self.assertEqual(r["apr"], max(r["emissionsApr"], r["feeApr"]))
        self.assertTrue(r["hot"])
        self.assertIn("aerodrome.finance/deposit", r["url"])
        self.assertEqual(r["gauge"], GAUGE)

    def test_quiet_pool_spreads_rewards_over_the_real_time(self):
        global QUIET
        QUIET = True
        try:
            rows = asyncio.run(chain.read_v3_pools(FakeWeb3(), prices_for=flat_prices))
        finally:
            QUIET = False
        # The same 3,600 AERO, but it built up over three hours, not one: a third of the rate.
        self.assertAlmostEqual(rows[POOL.lower()]["emissionsPerDay"], 3600 * 24 / 3, delta=5)

    def test_untouched_for_an_hour_looks_a_day_back(self):
        global NO_HOUR
        NO_HOUR = True
        try:
            rows = asyncio.run(chain.read_v3_pools(FakeWeb3(), prices_for=flat_prices))
        finally:
            NO_HOUR = False
        # 3,600 AERO between updates 22 hours apart: still earning, not "emissions off".
        self.assertAlmostEqual(rows[POOL.lower()]["emissionsPerDay"], 3600 * 24 / 22, delta=5)

    def test_emission_rate_ignores_liquidity_swings(self):
        # 100 reward over 50 seconds, whatever the staked liquidity did meanwhile: 2 a second.
        q = 2**128
        self.assertAlmostEqual(chain.emission_rate(100 * q // 7 + q, q, 50 * q // 7 + 3 * q, 3 * q), 2.0, places=6)
        self.assertEqual(chain.emission_rate(5, 5, 9, 9), 0.0)  # nothing moved: unknown, not infinite

    def test_growth_counter_wraps(self):
        self.assertGreater(chain.growth_per_second(5, 2**256 - 5, 10**18, 1), 0)
        self.assertEqual(chain.growth_per_second(1, 5, 10**18, 1), 0)  # went backwards: a reset


if __name__ == "__main__":
    unittest.main()
