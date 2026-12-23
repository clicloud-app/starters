import { test } from "node:test";
import assert from "node:assert/strict";
import { makeApi, makeHandler } from "./server.js";
import { rpcUrls, network } from "./chain.js";

const call = (h, path, accept = "application/json") => new Promise((ok) => {
  const res = { status: 0, body: "", writeHead(s) { this.status = s; return this; }, end(b = "") { this.body = b; ok(this); } };
  h({ url: path, headers: { accept } }, res);
});

const fakeClient = {
  async readContract({ functionName }) { return functionName === "decimals" ? 8 : functionName === "balanceOf" ? 2_500_000n : [1n, 345_000_000_000n, 0n, 1_800_000_000n, 1n]; },
  async getGasPrice() { return 12_000_000n; },
  async getBlock() { return { number: 100n, timestamp: 1_800_000_000n, baseFeePerGas: 10_000_000n }; },
  async getBalance() { return 10n ** 18n; },
};

test("reads price, gas and balances", async () => {
  const api = makeApi({}, fakeClient);
  assert.equal((await api.ethPrice()).usd, 3450);
  assert.equal((await api.gas()).gwei, 0.012);
  assert.deepEqual([(await api.wallet("0x" + "a".repeat(40))).eth, (await api.wallet("0x" + "a".repeat(40))).usdc], ["1", "2.5"]);
  await assert.rejects(api.wallet("nope"), /0x address/);
  await assert.rejects(makeApi({ NETWORK: "base-sepolia" }, fakeClient).ethPrice(), /mainnet/);
});

test("routes and errors", async () => {
  const h = makeHandler({}, makeApi({}, fakeClient));
  assert.equal(JSON.parse((await call(h, "/")).body).routes.length, 3);
  assert.match((await call(h, "/", "text/html")).body, /x402/);
  assert.equal(JSON.parse((await call(h, "/api/gas")).body).block, 100);
  assert.equal((await call(h, "/api/wallet/bad")).status, 400);
  assert.equal((await call(h, "/api/nope")).status, 404);
});

test("RPC list puts yours first and keeps the network's public ones", () => {
  assert.deepEqual(rpcUrls({ RPC_URL: "https://mine" }).slice(0, 2), ["https://mine", "https://base-rpc.publicnode.com"]);
  assert.equal(network({ NETWORK: "nope" }), "base");
  assert.ok(rpcUrls({ NETWORK: "base-sepolia" }).every((u) => u.includes("sepolia")));
});
