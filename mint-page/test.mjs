import { test } from "node:test";
import assert from "node:assert/strict";
import { encodeFunctionData, parseAbi } from "viem";
import { mintCall, calldata, config, page, supply } from "./server.js";

const TO = "0x" + "ab".repeat(20);

test("builds the same calldata viem would", () => {
  for (const [sig, args] of [["mint(uint256)", [3n]], ["mint(address,uint256)", [TO, 2n]], ["mint()", []]]) {
    const want = encodeFunctionData({ abi: parseAbi([`function ${sig}`]), functionName: "mint", args });
    assert.equal(calldata(mintCall(sig), TO, args.at(-1) ?? 1n), want, sig);
  }
  assert.throws(() => mintCall("mint(string)"), /MINT_FUNCTION/);
});

test("config and page", async () => {
  const env = { CONTRACT_ADDRESS: TO, PRICE_ETH: "0.001", MAX_PER_TX: "500", COLLECTION_NAME: "<Cats>" };
  const cfg = config(env);
  assert.deepEqual([cfg.priceWei, cfg.maxPerTx, cfg.chainIdHex], ["1000000000000000", 100, "0x2105"]);
  const html = page(env, cfg, { minted: 10, max: 10 });
  assert.match(html, /&lt;Cats&gt;/);
  assert.match(html, /Sold out/);
  const c = { async readContract({ functionName }) { if (functionName === "totalSupply") return 7n; throw new Error("no"); } };
  assert.deepEqual(await supply(c, TO, { MAX_SUPPLY: "100" }), { minted: 7, max: 100 });
});
