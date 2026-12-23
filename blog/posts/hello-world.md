---
title: Hello, world
date: 2026-12-22
summary: The first post on this blog, and how to write the next one.
---

This blog runs on [CLI](https://clicloud.app). Every Markdown file in the `posts/` folder is a post.

## Writing a post

Make a file like `posts/my-second-post.md`. The file name is the post's address, so use lowercase letters, digits and dashes. Start it with:

```
---
title: My second post
date: 2026-12-23
summary: One line shown on the front page and in the feed.
---
```

Then write in Markdown. Push to your repository and CLI redeploys the blog.

Add `draft: true` to keep a post off the site until it's ready.
