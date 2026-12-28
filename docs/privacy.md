---
description: What the browser extension and this website read, send and store.
---

# Privacy

This page covers the Sikio browser extension and this website.
A Sikio instance is run by whoever installed it, so ask them about the data stored there.

## The browser extension

The extension sends what it finds only to the Sikio you connected.
Its developer receives no data.
There is no tracking, no analytics and no advertising, and no data is sold.

### Before you connect it

Without a connected Sikio, the extension reads no page's links and sends nothing.

### What it reads

On every page you open, it reads the page's address and the feed links in its code.
It does not read the page's text, your input or your browsing history.

To tell a podcast from a news feed, it fetches a linked feed without cookies.
The host of that feed sees this request, as it sees any visit.
On YouTube, it may read a channel's page a second time to find the channel's feed.

### What it sends to your Sikio

| When | What |
| --- | --- |
| You open a page with a podcast or channel | The addresses of its feeds, or the YouTube channel's id, to show whether you subscribe |
| You open the page of an episode or video | The page's address, to show whether it is in your library |
| You open the popup on a page with something to add | The page's address |
| You subscribe or add an item | The feed's or the page's address |
| You turned on **Look up pages in the background** | The address of every page with something to add |

Pages without a podcast, channel, episode or video are never sent.
Pictures in the popup load through your Sikio, so publishers do not see them being opened.
Your Sikio may read a page it was sent, and that website then sees your server.

### What it stores

In the browser, the extension keeps:

- the address of your Sikio, the access token and the name of this browser in Sikio
- your choice about the background lookup
- the browser's light or dark appearance, for its icon

Until the browser closes, it also keeps which feeds are podcasts and what it last found for the open tabs.

**Disconnect** deletes the token.
Removing the extension deletes everything it stored.
Remove the connection in Sikio as well, under **Settings**, then **Browser extensions**.

### Permissions

- **Access to websites** lets it find feeds and recognise episodes and videos on the pages you open.
- **Access to your Sikio** lets it ask and add there.
- **Storage** keeps the values above.

## This website

This website sets no tracking cookies, has no analytics and loads nothing from other hosts.
Your browser stores your choice of light or dark locally.
GitHub Pages hosts it, and GitHub logs visitors' IP addresses for security.
See [GitHub's privacy statement](https://docs.github.com/en/site-policy/privacy-policies/github-general-privacy-statement).

## Questions

Open an [issue on GitHub](https://github.com/oliverandrich/sikio-extension/issues) for questions about this page.
Changes to it are in the [history of its source](https://github.com/oliverandrich/sikio/commits/main/docs/privacy.md).
