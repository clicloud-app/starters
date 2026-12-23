# Link in bio

A one-page list of your links for social profiles. Set it up entirely from variables.

[![Deploy to CLI](https://api.clicloud.app/v1/deploy-button.svg)](https://app.clicloud.app/deploy?template=starter-link-in-bio)

Step by step with screenshots: [the link-in-bio guide](https://github.com/clicloud-app/guides-and-demos/tree/main/demos/link-in-bio).

## Variables

| Variable | What it's for |
| --- | --- |
| `NAME` | Your name |
| `BIO` | One line about you |
| `LINKS` | `Label|https://url` pairs separated by `;` |
| `AVATAR_URL` | An https image (optional) |
| `ACCENT` | A CSS colour (optional) |

## Routes

- `GET /` the page

Every app answers `GET /health`, which is how CLI knows it's up.

## Notes

Change the variables and the page updates on the next restart. Only `https:`, `http:`, `mailto:` and `tel:` links are shown.

## Run it locally

```sh
npm install
npm test
PORT=3000 npm start
```
