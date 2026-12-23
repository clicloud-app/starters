# Data Judge

An AI judge for training data. Paste a dataset and your rules for a good example: the judge marks each one **keep**, **correct** (with the fixed label) or **discard**, with a reason and a confidence. Unsure cases, plus a random blind sample of confident ones, go to people. The judge's own verdicts only count once it agrees with people often enough on those blind checks. Export the cleaned dataset with a quality report and its SHA-256.

[![Deploy to CLI](https://api.clicloud.app/v1/deploy-button.svg)](https://app.clicloud.app/deploy?template=starter-data-judge)

Step by step with screenshots: [the data-judge guide](https://github.com/clicloud-app/guides-and-demos/tree/main/demos/data-judge).

> **Credit.** This starter is inspired by [Sapien](https://www.sapien.io)'s approach to trustworthy training data: AI judges that must match expert decisions on unseen examples before they score a dataset, with experts spot-checking a sample blind. It isn't made by or affiliated with Sapien. We plan to connect it to Sapien's SDK or API once one is public, so datasets judged here can be sent to Sapien's network of human experts.

## How it decides

1. **The judge** (an AI model) reads your rules and each example and answers keep, correct or discard, with a confidence from 0 to 1.
2. **Unsure answers** (under `REVIEW_BELOW`, 0.75 by default) go to the review queue, showing what the judge leaned towards.
3. **Blind checks:** a share of the confident answers (`SAMPLE_RATE`, 10%) also go to people, who decide without seeing the judge's answer.
4. **Qualifying:** once there are `MIN_SAMPLES` blind checks (20) and the judge agrees on at least `QUALIFY_AT` of them (90%), its verdicts count. Until then only people's decisions are final.
5. **Export:** kept and corrected items as JSON Lines, each marked `decided_by` person or judge, and a report with the counts, the judge's agreement and the export's SHA-256 (to record or anchor it anywhere).

## Variables

| Variable | What it's for |
| --- | --- |
| `DATABASE_URL` | Set by CLI |
| `ADMIN_KEY` | The password for `/admin` and exports (CLI makes one) |
| `REVIEW_KEY` | The password for `/review`, for reviewers who shouldn't see `/admin` (CLI makes one) |
| `OPENAI_BASE_URL` / `OPENAI_API_KEY` / `AI_MODEL` | Set by CLI when its AI models are on, or your own (any OpenAI-compatible API) |
| `REVIEW_BELOW` | Confidence under which a person decides (default 0.75) |
| `SAMPLE_RATE` | Share of confident answers checked blind (default 0.1) |
| `MIN_SAMPLES` / `QUALIFY_AT` | Blind checks needed, and agreement needed, before the judge's verdicts count (20, 0.9) |

## Routes

- `GET /admin` add datasets, watch progress and agreement, export
- `GET /review` the review queue for people
- `POST /api/judge` `{"rules", "input", "label"}` → `{"verdict", "correction", "reason", "confidence", "needsPerson"}`: one judgement for code and AI agents, paid per call in USDC on Base over x402 by CLI's paywall
- `GET /api/datasets/:id/export?key=…` the cleaned JSON Lines (`&report=1` for the report)

Every app answers `GET /health`, which is how CLI knows it's up.

## Run it locally

```sh
npm install
npm test            # set TEST_DATABASE_URL to also run the full loop on Postgres
PORT=3000 DATABASE_URL=postgres://… ADMIN_KEY=… OPENAI_API_KEY=… npm start
```
