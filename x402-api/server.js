// A paid API on Base: every call to /api/* costs a little USDC, paid over x402 by people or AI agents.
// CLI's paywall collects the payment before a request reaches this app, so there's no payment code here:
// write normal routes and set the price per route in the app's Paid API tab.
//
// It comes with three example routes. Replace them with yours:
//   GET /api/eth-price   ETH in US dollars, from Chainlink's feed on Base
//   GET /api/gas         Base's current gas price and latest block
//   GET /api/wallet/:address   ETH and USDC balances of any Base address
// Free: GET / (what it sells, for people and agents), GET /health.
// Variables: API_NAME, RPC_URL (your Base RPC, recommended), NETWORK (base or base-sepolia).
import { createServer } from "node:http";
import { formatEther, formatUnits, parseAbi } from "viem";
import { client, isAddress, network, NETWORKS } from "./chain.js";

// Chainlink ETH / USD on Base mainnet.
const ETH_USD = "0x71041dddad3595F9CEd3DcCFBe3D1F4b0a16Bb70";
const FEED = parseAbi(["function latestRoundData() view returns (uint80, int256, uint256, uint256, uint80)", "function decimals() view returns (uint8)"]);
const ERC20 = parseAbi(["function balanceOf(address) view returns (uint256)"]);

export const ROUTES = [
  { path: "/api/eth-price", description: "ETH price in USD (Chainlink on Base)" },
  { path: "/api/gas", description: "Base gas price and latest block" },
  { path: "/api/wallet/:address", description: "ETH and USDC balances of a Base address" },
];

export function makeApi(env, c = client(env)) {
  const net = network(env);
  return {
    async ethPrice() {
      if (net !== "base") throw Object.assign(new Error("The ETH price feed is on Base mainnet only."), { status: 501 });
      const [[, answer, , updatedAt], decimals] = await Promise.all([c.readContract({ address: ETH_USD, abi: FEED, functionName: "latestRoundData" }), c.readContract({ address: ETH_USD, abi: FEED, functionName: "decimals" })]);
      return { usd: Number(formatUnits(answer, decimals)), updatedAt: new Date(Number(updatedAt) * 1000).toISOString(), source: "Chainlink ETH/USD on Base" };
    },
    async gas() {
      const [gasPrice, block] = await Promise.all([c.getGasPrice(), c.getBlock()]);
      return { gwei: Number(formatUnits(gasPrice, 9)), baseFeeGwei: block.baseFeePerGas == null ? null : Number(formatUnits(block.baseFeePerGas, 9)), block: Number(block.number), at: new Date(Number(block.timestamp) * 1000).toISOString() };
    },
    async wallet(address) {
      if (!isAddress(address)) throw Object.assign(new Error("Give a 0x address."), { status: 400 });
      const [eth, usdc] = await Promise.all([c.getBalance({ address }), c.readContract({ address: NETWORKS[net].usdc, abi: ERC20, functionName: "balanceOf", args: [address] })]);
      return { address, network: net, eth: formatEther(eth), usdc: formatUnits(usdc, 6) };
    },
  };
}

export function makeHandler(env, api = makeApi(env)) {
  const name = env.API_NAME || "Base data API";
  return async (req, res) => {
    const path = new URL(req.url, "http://x").pathname;
    const json = (status, body) => res.writeHead(status, { "content-type": "application/json", "cache-control": "no-store" }).end(JSON.stringify(body));
    try {
      if (path === "/health") return json(200, { ok: true });
      if (path === "/") {
        if (String(req.headers.accept || "").includes("text/html"))
          return res.writeHead(200, { "content-type": "text/html; charset=utf-8" }).end(`<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1"><title>${name.replace(/[<&"]/g, "")}</title><style>body{margin:0;font:16px/1.6 system-ui,sans-serif;background:#f5f7fb;color:#0b1530}main{max-width:680px;margin:0 auto;padding:44px 20px}code{background:#e6ebf5;padding:2px 6px;border-radius:5px}li{margin:8px 0}</style></head><body><main><h1>${name.replace(/[<&"]/g, "")}</h1><p>Pay per call in USDC on Base with <a href="https://x402.org">x402</a>. No account or API key: an x402-capable client or AI agent pays and gets the answer in one request.</p><ul>${ROUTES.map((r) => `<li><code>GET ${r.path}</code> ${r.description}</li>`).join("")}</ul><p>Prices are shown in each route's 402 response.</p></main></body></html>`);
        return json(200, { name, payment: "x402 (USDC on Base); prices are in each route's 402 response", routes: ROUTES });
      }
      if (path === "/api/eth-price") return json(200, await api.ethPrice());
      if (path === "/api/gas") return json(200, await api.gas());
      const w = path.match(/^\/api\/wallet\/([^/]+)$/);
      if (w) return json(200, await api.wallet(w[1]));
      json(404, { error: "No such route. See / for the list." });
    } catch (e) {
      if (e.status) return json(e.status, { error: e.message });
      console.error(e);
      json(502, { error: "Couldn't read Base just now. Try again." });
    }
  };
}

if (process.argv[1] === import.meta.filename) {
  createServer(makeHandler(process.env)).listen(Number(process.env.PORT) || 3000, "0.0.0.0");
}
