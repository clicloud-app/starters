// A mint page for an NFT collection already deployed on Base. Collectors connect their wallet and mint
// from it; the transaction goes from their wallet straight to your contract, so this app holds no keys
// and never touches funds. It shows how many are minted when the contract says.
// Variables: CONTRACT_ADDRESS, MINT_FUNCTION (your contract's mint: "mint(uint256)" by default; also
// "mint()" or "mint(address,uint256)", where the address is the collector), PRICE_ETH (per item, "0" for
// free), MAX_PER_TX (default 5), COLLECTION_NAME, DESCRIPTION, IMAGE_URL (https), MAX_SUPPLY (optional,
// if the contract doesn't expose it), RPC_URL (your Base RPC, recommended), NETWORK (base or base-sepolia).
import { createServer } from "node:http";
import { parseAbi, parseEther, toFunctionSelector } from "viem";
import { chainId, client, explorer, isAddress, NETWORKS, network } from "./chain.js";

const READS = parseAbi(["function totalSupply() view returns (uint256)", "function maxSupply() view returns (uint256)", "function MAX_SUPPLY() view returns (uint256)", "function name() view returns (string)"]);
const SHAPES = { "()": "none", "(uint256)": "qty", "(address,uint256)": "to-qty" };
const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[c]);

/** Works out how the mint call is built from MINT_FUNCTION. */
export function mintCall(signature = "mint(uint256)") {
  const sig = signature.replace(/\s+/g, "");
  const m = sig.match(/^([A-Za-z_][A-Za-z0-9_]*)(\(.*\))$/);
  if (!m || !SHAPES[m[2]]) throw new Error(`MINT_FUNCTION must look like mint(), mint(uint256) or mint(address,uint256); got "${signature}"`);
  return { signature: sig, selector: toFunctionSelector(`function ${sig}`), shape: SHAPES[m[2]] };
}

/** Calldata for a mint, as the browser builds it (kept here too so it's tested). */
export function calldata(call, to, qty) {
  const word = (hex) => hex.replace(/^0x/, "").toLowerCase().padStart(64, "0");
  if (call.shape === "none") return call.selector;
  if (call.shape === "qty") return call.selector + word(BigInt(qty).toString(16));
  return call.selector + word(to) + word(BigInt(qty).toString(16));
}

export async function supply(c, address, env) {
  const read = (fn) => c.readContract({ address, abi: READS, functionName: fn }).catch(() => null);
  const [minted, max1, max2] = await Promise.all([read("totalSupply"), read("maxSupply"), read("MAX_SUPPLY")]);
  const max = max1 ?? max2 ?? (env.MAX_SUPPLY ? BigInt(env.MAX_SUPPLY) : null);
  return { minted: minted === null ? null : Number(minted), max: max === null ? null : Number(max) };
}

export function config(env) {
  const call = mintCall(env.MINT_FUNCTION || undefined);
  const priceWei = parseEther(String(env.PRICE_ETH || "0"));
  return { contract: env.CONTRACT_ADDRESS, call, priceWei: priceWei.toString(), price: String(env.PRICE_ETH || "0"), maxPerTx: Math.min(Math.max(Number(env.MAX_PER_TX) || 5, 1), 100), chainIdHex: "0x" + chainId(env).toString(16), network: network(env), explorer: explorer(env), rpc: NETWORKS[network(env)].rpcs[1] };
}

export function page(env, cfg, s) {
  const name = env.COLLECTION_NAME || "My collection";
  const img = /^https:\/\//.test(env.IMAGE_URL || "") ? `<img src="${esc(env.IMAGE_URL)}" alt="${esc(name)}">` : `<div class="ph" aria-hidden="true">✦</div>`;
  const left = s.max !== null && s.minted !== null ? `${s.minted.toLocaleString()} / ${s.max.toLocaleString()} minted` : s.minted !== null ? `${s.minted.toLocaleString()} minted` : "";
  const soldOut = s.max !== null && s.minted !== null && s.minted >= s.max;
  return `<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1"><title>${esc(name)}</title>
<meta property="og:title" content="${esc(name)}"><meta name="description" content="${esc(env.DESCRIPTION || "")}">${/^https:\/\//.test(env.IMAGE_URL || "") ? `<meta property="og:image" content="${esc(env.IMAGE_URL)}">` : ""}
<style>body{margin:0;min-height:100vh;display:grid;place-items:center;font:17px/1.5 system-ui,sans-serif;background:#f1efe9;color:#16151a}main{width:100%;max-width:440px;padding:28px 20px}img,.ph{width:100%;aspect-ratio:1;object-fit:cover;border-radius:18px;background:#16151a;color:#f1efe9;display:grid;place-items:center;font-size:90px}h1{margin:18px 0 4px;font-size:1.8rem}p{margin:0 0 12px;color:#55525d}.row{display:flex;gap:10px;align-items:center;margin-top:16px}.qty{display:flex;align-items:center;border:1.5px solid #16151a;border-radius:12px}.qty button{background:none;border:0;width:42px;height:46px;font-size:22px;cursor:pointer;color:inherit}.qty span{min-width:28px;text-align:center;font-weight:700}#mint{flex:1;height:50px;border:0;border-radius:12px;background:#16151a;color:#fff;font:inherit;font-weight:700;cursor:pointer}#mint:disabled{opacity:.5}.meta{display:flex;justify-content:space-between;color:#55525d;font-size:15px;margin-top:10px}#msg{min-height:1.5em;margin-top:14px}#msg a{color:#0052ff}.err{color:#a3240b}</style></head>
<body><main>${img}<h1>${esc(name)}</h1><p>${esc(env.DESCRIPTION || "")}</p>
<div class="meta"><span>${cfg.price === "0" ? "Free mint" : esc(cfg.price) + " ETH each"}</span><span>${esc(left)}</span></div>
<div class="row"><div class="qty"><button id="less" aria-label="Fewer">−</button><span id="n">1</span><button id="more" aria-label="More">+</button></div><button id="mint"${soldOut ? " disabled" : ""}>${soldOut ? "Sold out" : "Mint"}</button></div>
<p id="msg" aria-live="polite"></p><div class="meta"><a href="${cfg.explorer}/address/${esc(cfg.contract)}" style="color:inherit">Contract on ${cfg.network === "base" ? "Base" : "Base Sepolia"}</a></div>
<script>
const C=${JSON.stringify({ contract: cfg.contract, selector: cfg.call.selector, shape: cfg.call.shape, priceWei: cfg.priceWei, max: cfg.maxPerTx, chainId: cfg.chainIdHex, explorer: cfg.explorer, rpc: cfg.rpc, network: cfg.network })};
let n=1;const $=id=>document.getElementById(id),msg=$('msg');
const show=()=>{$('n').textContent=n;};$('less').onclick=()=>{n=Math.max(1,n-1);show()};$('more').onclick=()=>{n=Math.min(C.max,n+1);show()};
const word=h=>h.replace(/^0x/,'').toLowerCase().padStart(64,'0');
$('mint').onclick=async()=>{const eth=window.ethereum;if(!eth){msg.textContent='Open this page in a wallet app or a browser with a wallet extension (Coinbase Wallet, MetaMask, Rabby).';return;}
const b=$('mint');b.disabled=true;msg.className='';msg.textContent='Check your wallet…';
try{const [from]=await eth.request({method:'eth_requestAccounts'});
try{await eth.request({method:'wallet_switchEthereumChain',params:[{chainId:C.chainId}]});}catch(e){if(e.code===4902)await eth.request({method:'wallet_addEthereumChain',params:[{chainId:C.chainId,chainName:C.network==='base'?'Base':'Base Sepolia',nativeCurrency:{name:'Ether',symbol:'ETH',decimals:18},rpcUrls:[C.rpc],blockExplorerUrls:[C.explorer]}]});else throw e;}
const q=BigInt(n).toString(16);const data=C.shape==='none'?C.selector:C.shape==='qty'?C.selector+word(q):C.selector+word(from)+word(q);
const value='0x'+(BigInt(C.priceWei)*BigInt(n)).toString(16);
const hash=await eth.request({method:'eth_sendTransaction',params:[{from,to:C.contract,data,value}]});
msg.innerHTML='Minting… <a href="'+C.explorer+'/tx/'+hash+'" target="_blank" rel="noopener">see the transaction</a>';}
catch(e){msg.className='err';msg.textContent=e&&e.code===4001?'You cancelled in your wallet.':(e&&e.message?e.message.slice(0,160):'Something went wrong.');}
b.disabled=false;};
</script></main></body></html>`;
}

if (process.argv[1] === import.meta.filename) {
  const c = client(process.env);
  let cached = { at: 0, s: { minted: null, max: null } };
  createServer(async (req, res) => {
    const path = new URL(req.url, "http://x").pathname;
    if (path === "/health") return res.end("ok");
    if (path !== "/") return res.writeHead(404).end("Not found");
    const html = (status, body) => res.writeHead(status, { "content-type": "text/html; charset=utf-8" }).end(body);
    if (!isAddress(process.env.CONTRACT_ADDRESS)) return html(503, "<h1>Set CONTRACT_ADDRESS to your NFT contract on Base.</h1>");
    let cfg;
    try { cfg = config(process.env); } catch (e) { return html(500, `<h1>${esc(e.message)}</h1>`); }
    if (Date.now() - cached.at > 15_000) cached = { at: Date.now(), s: await supply(c, cfg.contract, process.env) };
    html(200, page(process.env, cfg, cached.s));
  }).listen(Number(process.env.PORT) || 3000, "0.0.0.0");
}
