# AI summarizer

Paste text or a link and get a short summary and key points. A page for people and a JSON API for code.

[![Deploy to CLI](https://api.clicloud.app/v1/deploy-button.svg)](https://app.clicloud.app/deploy?template=starter-ai-summarizer)

Step by step with screenshots: [the ai-summarizer guide](https://github.com/clicloud-app/guides-and-demos/tree/main/demos/ai-summarizer).

## Variables

| Variable | What it's for |
| --- | --- |
| `OPENAI_BASE_URL` / `OPENAI_API_KEY` / `AI_MODEL` | Set by CLI when its AI models are on, or your own |
| `STYLE` | How to summarize, e.g. `for a busy executive` (optional) |

## Routes

- `GET /` the page
- `POST /api/summarize` `{"text"}` or `{"url"}`

Every app answers `GET /health`, which is how CLI knows it's up.

## Notes

Links must be public http(s) pages; local and private addresses are refused, and each redirect is checked.

## Run it locally

```sh
npm install
npm test
PORT=3000 npm start
```
