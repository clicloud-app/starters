# Blog

A Markdown blog with an RSS feed. Every file in `posts/` is a post; no database.

[![Deploy to CLI](https://api.clicloud.app/v1/deploy-button.svg)](https://app.clicloud.app/deploy?template=starter-blog)

Step by step with screenshots: [the blog guide](https://github.com/clicloud-app/guides-and-demos/tree/main/demos/blog).

## Variables

| Variable | What it's for |
| --- | --- |
| `SITE_TITLE` | The blog's name |
| `SITE_DESCRIPTION` | One line under the name |
| `SITE_URL` | Its public address, for the feed's links (optional) |

## Routes

- `GET /` posts, newest first
- `GET /<post>` one post
- `GET /feed.xml` RSS

Every app answers `GET /health`, which is how CLI knows it's up.

## Notes

Fork this repository, add Markdown files to `blog/posts/`, and point the service at your copy. Each push redeploys the blog. `draft: true` in a post's front matter keeps it hidden.

## Run it locally

```sh
npm install
npm test
PORT=3000 npm start
```
