import { test } from "node:test";
import assert from "node:assert/strict";
import { privateKeyToAccount } from "viem/accounts";
import { verifyMessage } from "viem";
import { makeGate, sign, unsign, cookie } from "./server.js";

// A throwaway test key (never funded), so the signature check runs for real.
const account = privateKeyToAccount("0x59c6995e998f97a5a0044966f0945389dc9e86dae88c7a8412f4603b6b78690d");
const TOKEN = "0x" + "1".repeat(40);

const fakeClient = (balance) => ({
  async readContract({ functionName }) { return { decimals: 18, symbol: "CLI", balanceOf: balance }[functionName]; },
  verifyMessage: (args) => verifyMessage(args),
});

test("signed cookies round-trip, expire and resist tampering", () => {
  const v = sign("s", { a: "0xabc", exp: 2000 });
  assert.equal(unsign("s", v, 1000).a, "0xabc");
  assert.equal(unsign("s", v, 3000), null);
  assert.equal(unsign("other", v, 1000), null);
  assert.equal(unsign("s", v.replace(/^./, "x"), 1000), null);
  assert.equal(cookie("a=1; gate=xyz; b=2", "gate"), "xyz");
});

test("a holder signs in; a non-holder is told what they need", async () => {
  const gate = makeGate({ TOKEN_ADDRESS: TOKEN, MIN_BALANCE: "100" }, fakeClient(150n * 10n ** 18n));
  const message = gate.challenge(account.address, "gate.example");
  assert.match(message, /gate.example wants you to sign in/);
  const r = await gate.verify(account.address, await account.signMessage({ message }));
  assert.equal(r.holder, true);
  await assert.rejects(gate.verify(account.address, "0x00"), /expired/);

  const poor = makeGate({ TOKEN_ADDRESS: TOKEN, MIN_BALANCE: "100" }, fakeClient(5n * 10n ** 18n));
  const m2 = poor.challenge(account.address, "gate.example");
  const r2 = await poor.verify(account.address, await account.signMessage({ message: m2 }));
  assert.deepEqual([r2.holder, r2.balance, r2.need], [false, "5", "100"]);
});

test("a signature for another message is refused", async () => {
  const gate = makeGate({ TOKEN_ADDRESS: TOKEN }, fakeClient(1n));
  gate.challenge(account.address, "gate.example");
  await assert.rejects(gate.verify(account.address, await account.signMessage({ message: "something else" })), /doesn't match/);
});
