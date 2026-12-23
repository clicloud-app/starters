# CLI starters

Small, working apps that CLI's starter templates deploy in one click. Publish this folder as the
public repository `clicloud-app/starters`; each template points at one subfolder.

| Folder | Template | What it is |
| --- | --- | --- |
| `nextjs-postgres` | Next.js + Postgres | A Next.js app (App Router) with a notes page stored in Postgres |
| `fastapi` | FastAPI + Postgres | A Python API with a `/items` endpoint stored in Postgres |
| `discord-bot` | Discord bot | A discord.js bot that answers `/ping`, with a small health endpoint |
| `cron-worker` | Cron worker | A Python job CLI runs on a schedule, with a small health endpoint |
| `aerodrome-watcher` | Aerodrome Scout | Scouts Aerodrome pools on Base, watches positions, and sells its data to other agents over x402 (read-only) |
| `landing-page` | Landing page | A one-page site (plain HTML and CSS) served by a tiny Node server |
| `waitlist` | Waitlist + Postgres | A sign-up page saving emails to Postgres, with `/admin` and CSV download |
| `saas` | SaaS starter | Next.js and Postgres with CLI sign-in (emailed codes), private notes per person, and a welcome email |
| `ai-chat` | AI chatbot | A chat page that calls an OpenAI-compatible model (CLI's AI models or your key) |
| `blog` | Blog | A Markdown blog with an RSS feed; every file in `posts/` is a post |
| `link-in-bio` | Link in bio | One page of your links, set up from variables |
| `url-shortener` | Link shortener + Postgres | Short links with open counts and an `/admin` page |
| `webhook-inbox` | Webhook inbox + Postgres | Records any webhook so you can read exactly what was sent |
| `contact-form` | Contact form + Postgres | Saves messages, emails them to you, lists them at `/admin` |
| `telegram-bot` | Telegram bot | Answers with an AI model, or echoes without one |
| `rest-api` | REST API + Postgres | A JSON CRUD API behind an API key |
| `ai-summarizer` | AI summarizer | Summary and key points of any text or link, as a page and an API |
| `x402-api` | Paid API (x402) | An API that charges per call in USDC; CLI's paywall takes the payment |
| `token-gate` | Token-gated page | Holders of a token or NFT sign in with their wallet to see members' content |
| `base-indexer` | Token indexer + Postgres | Every transfer of an ERC-20 in Postgres: holders, transfers, a JSON API |
| `mint-page` | NFT mint page | Collectors mint your collection from their own wallet |
| `usdc-checkout` | USDC checkout | Payment links in USDC, marked paid when the money arrives, with signed webhooks |
| `data-judge` | Data Judge | An AI judge for training data with blind human checks; inspired by [Sapien](https://www.sapien.io) |

Every app listens on `$PORT` and answers `GET /health`, which is how CLI knows it's up.

## Deploy in one click

Each button opens CLI with the starter ready to deploy: you see what it is and what it costs before anything starts.

| Starter | |
| --- | --- |
| Blog | [![Deploy to CLI](https://api.clicloud.app/v1/deploy-button.svg)](https://app.clicloud.app/deploy?template=starter-blog) |
| Link in bio | [![Deploy to CLI](https://api.clicloud.app/v1/deploy-button.svg)](https://app.clicloud.app/deploy?template=starter-link-in-bio) |
| Link shortener + Postgres | [![Deploy to CLI](https://api.clicloud.app/v1/deploy-button.svg)](https://app.clicloud.app/deploy?template=starter-url-shortener) |
| Webhook inbox + Postgres | [![Deploy to CLI](https://api.clicloud.app/v1/deploy-button.svg)](https://app.clicloud.app/deploy?template=starter-webhook-inbox) |
| Contact form + Postgres | [![Deploy to CLI](https://api.clicloud.app/v1/deploy-button.svg)](https://app.clicloud.app/deploy?template=starter-contact-form) |
| Telegram bot | [![Deploy to CLI](https://api.clicloud.app/v1/deploy-button.svg)](https://app.clicloud.app/deploy?template=starter-telegram-bot) |
| REST API + Postgres | [![Deploy to CLI](https://api.clicloud.app/v1/deploy-button.svg)](https://app.clicloud.app/deploy?template=starter-rest-api) |
| AI summarizer | [![Deploy to CLI](https://api.clicloud.app/v1/deploy-button.svg)](https://app.clicloud.app/deploy?template=starter-ai-summarizer) |
| Paid API (x402) | [![Deploy to CLI](https://api.clicloud.app/v1/deploy-button.svg)](https://app.clicloud.app/deploy?template=base-x402-api) |
| Token-gated page | [![Deploy to CLI](https://api.clicloud.app/v1/deploy-button.svg)](https://app.clicloud.app/deploy?template=base-token-gate) |
| Token indexer + Postgres | [![Deploy to CLI](https://api.clicloud.app/v1/deploy-button.svg)](https://app.clicloud.app/deploy?template=base-token-indexer) |
| NFT mint page | [![Deploy to CLI](https://api.clicloud.app/v1/deploy-button.svg)](https://app.clicloud.app/deploy?template=base-mint-page) |
| USDC checkout | [![Deploy to CLI](https://api.clicloud.app/v1/deploy-button.svg)](https://app.clicloud.app/deploy?template=base-usdc-checkout) |
| Data Judge | [![Deploy to CLI](https://api.clicloud.app/v1/deploy-button.svg)](https://app.clicloud.app/deploy?template=starter-data-judge) |

The Base starters hold no private keys: they read Base, and anything that moves funds happens in the user's own wallet.

## Versions and security

- Node starters pin exact versions with a `package-lock.json` and Node 22 (`.nvmrc`, `engines`).
  Python starters pin every dependency with hashes in `requirements.txt` (made from
  `requirements.in` with `pip-compile --generate-hashes`) and Python 3.13 (`.python-version`).
- `npm audit` and `pip-audit` report no known vulnerabilities as of 13 November 2026. Re-run them,
  and update, before each release of this repository; Dependabot opens the PRs.
- Health checks say whether the database is reachable, never why: the details go to the app's logs.

## Before real traffic

These are demos. The notes page (`nextjs-postgres`) and the `/items` endpoint (`fastapi`) accept
writes from anyone who finds the URL. Add sign-in (CLI's app auth, or your own) before you put
anything real behind them. The waitlist's `/admin` is protected by the `ADMIN_KEY` variable:
set a long one.
