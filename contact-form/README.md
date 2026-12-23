# Contact form + Postgres

A contact page that saves messages and emails them to you. Post to it from your own site's form too.

[![Deploy to CLI](https://api.clicloud.app/v1/deploy-button.svg)](https://app.clicloud.app/deploy?template=starter-contact-form)

Step by step with screenshots: [the contact-form guide](https://github.com/clicloud-app/guides-and-demos/tree/main/demos/contact-form).

## Variables

| Variable | What it's for |
| --- | --- |
| `DATABASE_URL` | Set by CLI |
| `ADMIN_KEY` | The password for `/admin` |
| `NOTIFY_EMAIL` | Where each message goes |
| `EMAIL_FROM` | An address on a domain added under the project's Email in CLI |
| `CLI_EMAIL_URL` / `CLI_EMAIL_KEY` | Set by CLI |
| `ALLOWED_ORIGIN` | Your site, if you post to `/send` from it (optional) |

## Routes

- `GET /` the form
- `POST /send` fields `name`, `email`, `message`
- `GET /admin` every message

Every app answers `GET /health`, which is how CLI knows it's up.

## Notes

Bots are caught by a hidden field, and each address can send five messages an hour. Messages are saved even before email is set up.

## Run it locally

```sh
npm install
npm test
PORT=3000 npm start
```
