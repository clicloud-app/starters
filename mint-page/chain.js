// Reads Base for the Node starters (copied into each one by _kit/sync.py; edit it here).
// RPC_URL: your Base RPC (recommended; comma-separated for several). Public ones are used after it,
// and on their own if it's unset. NETWORK: base (default) or base-sepolia.
import { createPublicClient, fallback, http } from "viem";
import { base, baseSepolia } from "viem/chains";

export const NETWORKS = {
  base: { chain: base, rpcs: ["https://base-rpc.publicnode.com", "https://mainnet.base.org"], explorer: "https://basescan.org", usdc: "0x833589fCD6eDb6E08f4c7C32D4f71b54bdA02913" },
  "base-sepolia": { chain: baseSepolia, rpcs: ["https://base-sepolia-rpc.publicnode.com", "https://sepolia.base.org"], explorer: "https://sepolia.basescan.org", usdc: "0x036CbD53842c5426634e7929541eC2318f3dCF7e" },
};

export function network(env = process.env) {
  const n = (env.NETWORK || "base").toLowerCase();
  return NETWORKS[n] ? n : "base";
}

export function rpcUrls(env = process.env) {
  const own = String(env.RPC_URL || env.BASE_RPC_URL || "").split(",").map((s) => s.trim()).filter(Boolean);
  return [...own, ...NETWORKS[network(env)].rpcs.filter((u) => !own.includes(u))];
}

export function client(env = process.env) {
  const n = NETWORKS[network(env)];
  return createPublicClient({ chain: n.chain, transport: fallback(rpcUrls(env).map((u) => http(u, { timeout: 15_000, retryCount: 1 }))) });
}

export const explorer = (env = process.env) => NETWORKS[network(env)].explorer;
export const chainId = (env = process.env) => NETWORKS[network(env)].chain.id;
export const isAddress = (a) => /^0x[0-9a-fA-F]{40}$/.test(String(a || ""));

/** getLogs over a block range in chunks, halving the chunk when an RPC says the range is too big. */
export async function logsInChunks(c, { address, event, args, fromBlock, toBlock, chunk = 2000n, onChunk }) {
  let from = BigInt(fromBlock);
  const to = BigInt(toBlock);
  let size = BigInt(chunk);
  const all = [];
  while (from <= to) {
    const end = from + size - 1n > to ? to : from + size - 1n;
    try {
      const logs = await c.getLogs({ address, event, args, fromBlock: from, toBlock: end });
      if (onChunk) await onChunk(logs, end); else all.push(...logs);
      from = end + 1n;
      if (size < BigInt(chunk)) size *= 2n;
    } catch (e) {
      if (size <= 10n) throw e;
      size /= 2n;
    }
  }
  return all;
}
