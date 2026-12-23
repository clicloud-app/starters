// A token-gated page on Base: people sign in with their wallet, and holders of your token or NFT see
// the members' content (a Discord invite, a download, a secret link). Works with browser wallets and
// smart wallets (Coinbase Smart Wallet signatures are checked onchain too). Read-only: no keys, no gas.
// Variables: TOKEN_ADDRESS (an ERC-20 or ERC-721 on Base), MIN_BALANCE (how many they need, default 1),
// SITE_TITLE, MEMBERS_TEXT (what holders see), MEMBERS_LINK (an optional button for holders),
// SESSION_SECRET (CLI makes one), RPC_URL (your Base RPC, recommended), NETWORK (base or base-sepolia).
import { createServer } from "node:http";
import { createHmac, randomBytes, timingSafeEqual } from "node:crypto";
import { formatUnits, getAddress, parseAbi, parseUnits } from "viem";
import { chainId, client, explorer, isAddress } from "./chain.js";

const ABI = parseAbi(["function balanceOf(address) view returns (uint256)", "function decimals() view returns (uint8)", "function symbol() view returns (string)", "function name() view returns (string)"]);
const SESSION_HOURS = 24;
const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[c]);

/** Signed cookie value: base64url(payload).hmac */
export function sign(secret, payload) {
  const body = Buffer.from(JSON.stringify(payload)).toString("base64url");
  return `${body}.${createHmac("sha256", secret).update(body).digest("base64url")}`;
}
export function unsign(secret, value, now = Date.now()) {
  const [body, mac] = String(value || "").split(".");
  if (!body || !mac) return null;
  const want = createHmac("sha256", secret).update(body).digest("base64url");
  if (mac.length !== want.length || !timingSafeEqual(Buffer.from(mac), Buffer.from(want))) return null;
  try { const p = JSON.parse(Buffer.from(body, "base64url").toString()); return p.exp > now ? p : null; } catch { return null; }
}
export const cookie = (header, name) => (String(header || "").split(/;\s*/).find((c) => c.startsWith(name + "=")) || "").slice(name.length + 1);

export function makeGate(env, c = client(env), now = () => Date.now()) {
  const secret = env.SESSION_SECRET || randomBytes(32).toString("hex");
  const nonces = new Map();
  let tokenInfo = null;
  async function token() {
    if (tokenInfo) return tokenInfo;
    const address = env.TOKEN_ADDRESS;
    const [decimals, symbol] = await Promise.all([c.readContract({ address, abi: ABI, functionName: "decimals" }).catch(() => 0), c.readContract({ address, abi: ABI, functionName: "symbol" }).catch(() => "tokens")]);
    tokenInfo = { address, decimals: Number(decimals), symbol, need: parseUnits(String(env.MIN_BALANCE || "1"), Number(decimals)) };
    return tokenInfo;
  }
  return {
    secret,
    token,
    /** The message the wallet signs: names the site, the address and a one-time nonce. */
    challenge(address, host) {
      if (!isAddress(address)) throw Object.assign(new Error("Give a 0x address."), { status: 400 });
      const nonce = randomBytes(12).toString("hex");
      const message = `${host} wants you to sign in with your wallet:\n${getAddress(address)}\n\nSign in to see members' content. This doesn't cost anything or send a transaction.\n\nChain ID: ${chainId(env)}\nNonce: ${nonce}\nIssued At: ${new Date(now()).toISOString()}`;
      for (const [k, v] of nonces) if (v.exp < now()) nonces.delete(k);
      nonces.set(getAddress(address), { message, exp: now() + 5 * 60_000 });
      return message;
    },
    async verify(address, signature) {
      if (!isAddress(address)) throw Object.assign(new Error("Give a 0x address."), { status: 400 });
      const a = getAddress(address);
      const pending = nonces.get(a);
      nonces.delete(a);
      if (!pending || pending.exp < now()) throw Object.assign(new Error("That sign-in expired. Try again."), { status: 400 });
      const ok = await c.verifyMessage({ address: a, message: pending.message, signature });
      if (!ok) throw Object.assign(new Error("That signature doesn't match the wallet."), { status: 401 });
      const t = await token();
      const balance = await c.readContract({ address: t.address, abi: ABI, functionName: "balanceOf", args: [a] });
      return { address: a, holder: balance >= t.need, balance: formatUnits(balance, t.decimals), need: formatUnits(t.need, t.decimals), symbol: t.symbol };
    },
  };
}

const PAGE = (title, inner) => `<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1"><title>${esc(title)}</title>
<style>body{margin:0;min-height:100vh;display:grid;place-items:center;font:17px/1.55 system-ui,sans-serif;background:#0a0b10;color:#eceef4}main{max-width:480px;padding:32px 22px;text-align:center}h1{margin:0 0 8px;font-size:1.9rem}p{color:#a6abba}button,.btn{display:inline-block;margin-top:18px;padding:13px 22px;border:0;border-radius:12px;background:#0052ff;color:#fff;font:inherit;font-weight:600;cursor:pointer;text-decoration:none}button:disabled{opacity:.6}.card{margin-top:20px;padding:20px;border-radius:14px;background:#141722;text-align:left;white-space:pre-wrap;color:#eceef4}.err{color:#ff8a8a}small a{color:#8aa8ff}</style></head><body><main>${inner}</main></body></html>`;

export function makeHandler(env, gate = makeGate(env)) {
  const title = env.SITE_TITLE || "Holders only";
  return async (req, res) => {
    const url = new URL(req.url, "http://x");
    const host = req.headers["x-forwarded-host"] || req.headers.host || "this site";
    const json = (status, body, headers = {}) => res.writeHead(status, { "content-type": "application/json", ...headers }).end(JSON.stringify(body));
    const readJson = () => new Promise((ok) => { let b = ""; req.on("data", (c) => { b += c; if (b.length > 10_000) req.destroy(); }); req.on("end", () => { try { ok(JSON.parse(b || "{}")); } catch { ok({}); } }); });
    try {
      if (url.pathname === "/health") return json(200, { ok: true });
      if (!isAddress(env.TOKEN_ADDRESS)) return res.writeHead(503, { "content-type": "text/html; charset=utf-8" }).end(PAGE(title, `<h1>Almost there</h1><p>Set the TOKEN_ADDRESS variable to your token or NFT contract on Base.</p>`));
      if (url.pathname === "/auth/nonce" && req.method === "POST") return json(200, { message: gate.challenge((await readJson()).address, host) });
      if (url.pathname === "/auth/verify" && req.method === "POST") {
        const b = await readJson();
        const r = await gate.verify(b.address, b.signature);
        const headers = r.holder ? { "set-cookie": `gate=${sign(gate.secret, { a: r.address, exp: Date.now() + SESSION_HOURS * 3_600_000 })}; Path=/; HttpOnly; Secure; SameSite=Lax; Max-Age=${SESSION_HOURS * 3600}` } : {};
        return json(200, r, headers);
      }
      if (url.pathname === "/auth/sign-out") return res.writeHead(302, { location: "/", "set-cookie": "gate=; Path=/; Max-Age=0" }).end();
      if (url.pathname === "/") {
        const session = unsign(gate.secret, cookie(req.headers.cookie, "gate"));
        const t = await gate.token();
        const tokenLink = `<small><a href="${explorer(env)}/token/${esc(t.address)}">${esc(t.symbol)} on Base</a></small>`;
        if (session) return res.writeHead(200, { "content-type": "text/html; charset=utf-8", "cache-control": "no-store" }).end(PAGE(title, `<h1>Welcome in</h1><p>Signed in as ${esc(session.a.slice(0, 6))}…${esc(session.a.slice(-4))}</p><div class="card">${esc(env.MEMBERS_TEXT || "You're a holder. Put what members get in the MEMBERS_TEXT variable.")}</div>${/^https:\/\//.test(env.MEMBERS_LINK || "") ? `<a class="btn" href="${esc(env.MEMBERS_LINK)}" rel="noopener">Open</a>` : ""}<p><small><a href="/auth/sign-out">Sign out</a></small></p>`));
        return res.writeHead(200, { "content-type": "text/html; charset=utf-8", "cache-control": "no-store" }).end(PAGE(title, `<h1>${esc(title)}</h1><p>Hold at least ${esc(env.MIN_BALANCE || "1")} ${esc(t.symbol)} to get in. Sign in with your wallet: it's free and sends no transaction.</p><button id="go">Sign in with wallet</button><p id="msg" aria-live="polite"></p>${tokenLink}
<script>
const go=document.getElementById('go'),msg=document.getElementById('msg');
go.onclick=async()=>{const eth=window.ethereum;if(!eth){msg.innerHTML='Open this page in a wallet app or a browser with a wallet extension (Coinbase Wallet, MetaMask, Rabby).';return;}
go.disabled=true;msg.className='';msg.textContent='Check your wallet…';
try{const [address]=await eth.request({method:'eth_requestAccounts'});
const {message}=await (await fetch('/auth/nonce',{method:'POST',headers:{'content-type':'application/json'},body:JSON.stringify({address})})).json();
const signature=await eth.request({method:'personal_sign',params:[message,address]});
const r=await (await fetch('/auth/verify',{method:'POST',headers:{'content-type':'application/json'},body:JSON.stringify({address,signature})})).json();
if(r.error){msg.className='err';msg.textContent=r.error;}else if(r.holder){location.reload();}else{msg.className='err';msg.textContent='This wallet holds '+r.balance+' '+r.symbol+'. You need '+r.need+'.';}}
catch(e){msg.className='err';msg.textContent=e&&e.code===4001?'You cancelled in your wallet.':'Something went wrong. Try again.';}
go.disabled=false;};
</script>`));
      }
      json(404, { error: "Not found" });
    } catch (e) {
      if (e.status) return json(e.status, { error: e.message });
      console.error(e);
      json(502, { error: "Couldn't check Base just now. Try again." });
    }
  };
}

if (process.argv[1] === import.meta.filename) {
  if (!process.env.SESSION_SECRET) console.log("SESSION_SECRET isn't set: sign-ins end when the app restarts.");
  createServer(makeHandler(process.env)).listen(Number(process.env.PORT) || 3000, "0.0.0.0");
}
