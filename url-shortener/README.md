# Link shortener + Postgres

Short links on your own domain, with a count of how often each was opened.

[![Deploy to CLI](https://api.clicloud.app/v1/deploy-button.svg)](https://app.clicloud.app/deploy?template=starter-url-shortener)

Step by step with screenshots: [the url-shortener guide](https://github.com/clicloud-app/guides-and-demos/tree/main/demos/url-shortener).

## Variables

| Variable | What it's for |
| --- | --- |
| `DATABASE_URL` | Set by CLI |
| `ADMIN_KEY` | The password for `/admin` (CLI makes one) |

## Routes

- `GET /admin` make links, see opens
- `GET /<name>` redirects

Every app answers `GET /health`, which is how CLI knows it's up.

## Notes

Add your own short domain under the app's Domains.

## Run it locally

```sh
npm install
npm test
PORT=3000 npm start
```
