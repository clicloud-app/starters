# REST API + Postgres

A JSON API with create, read, update and delete on Postgres, behind an API key. Copy its routes for your own resources.

[![Deploy to CLI](https://api.clicloud.app/v1/deploy-button.svg)](https://app.clicloud.app/deploy?template=starter-rest-api)

Step by step with screenshots: [the rest-api guide](https://github.com/clicloud-app/guides-and-demos/tree/main/demos/rest-api).

## Variables

| Variable | What it's for |
| --- | --- |
| `DATABASE_URL` | Set by CLI |
| `API_KEY` | Sent as `Authorization: Bearer …` (CLI makes one) |
| `CORS_ORIGIN` | A site allowed to call it from the browser (optional) |

## Routes

- `GET/POST /tasks`
- `GET/PATCH/DELETE /tasks/:id`
- `GET /` describes the API

Every app answers `GET /health`, which is how CLI knows it's up.

## Notes

Errors come back as `{"error": {"code", "message"}}` with the right status code.

## Run it locally

```sh
npm install
npm test
PORT=3000 npm start
```
