# Telegram bot

A Telegram bot that answers with an AI model (CLI's AI models or your OpenAI key), or echoes when none is set.

[![Deploy to CLI](https://api.clicloud.app/v1/deploy-button.svg)](https://app.clicloud.app/deploy?template=starter-telegram-bot)

Step by step with screenshots: [the telegram-bot guide](https://github.com/clicloud-app/guides-and-demos/tree/main/demos/telegram-bot).

## Variables

| Variable | What it's for |
| --- | --- |
| `TELEGRAM_BOT_TOKEN` | From @BotFather |
| `SYSTEM_PROMPT` | What the bot should do |
| `ALLOWED_USERS` | Telegram user IDs allowed AI replies (optional) |
| `OPENAI_BASE_URL` / `OPENAI_API_KEY` / `AI_MODEL` | Set by CLI when its AI models are on, or your own |

## Routes

- `/start`, `/help`, `/ping`, `/reset` in Telegram
- `GET /health` for CLI

Every app answers `GET /health`, which is how CLI knows it's up.

## Notes

It long-polls Telegram, so it needs no webhook or domain. It remembers the last few messages of each chat until it restarts.

## Run it locally

```sh
npm install
npm test
PORT=3000 npm start
```
