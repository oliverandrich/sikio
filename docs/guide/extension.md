---
description: Subscribe to what a page offers, or add its episode or video, straight from the browser.
---

# Browser extension

The extension adds what you are looking at.
On the page of a podcast, channel, episode or video, you subscribe or fill your queue without leaving the page.
It is made for Firefox, Chrome and Safari, and speaks English and German.

![The extension's popup on an episode's page, with buttons for the inbox, the queue and a subscription](../assets/shots/extension-popup-light.webp#only-light){ width="448" }
![The extension's popup on an episode's page, with buttons for the inbox, the queue and a subscription](../assets/shots/extension-popup-dark.webp#only-dark){ width="448" }

!!! note "Not in the stores yet"

    The extension is ready, but Mozilla, Google and Apple have not published it yet.
    Until then you can [build it from source](https://github.com/oliverandrich/sikio-extension/blob/main/CONTRIBUTING.md).

## Connect it to your Sikio

1. Open the extension's options.
2. Enter the address of your Sikio, such as `https://sikio.example.org`, and press **Connect**.
3. Allow access to that address when the browser asks.
4. Sikio opens in a new tab.
   Sign in with your passkey and confirm the connection.

The tab closes by itself, and the options show the connected Sikio.
There is no token to copy.

![The extension's options with a connected Sikio](../assets/shots/extension-options-light.webp#only-light)
![The extension's options with a connected Sikio](../assets/shots/extension-options-dark.webp#only-dark)

If the options show **Website access**, press **Allow on all websites**.
Chrome always asks for this step, and Firefox does if you withheld the access.
Without it, the extension cannot tell what a page offers.

## The toolbar button

The button shows what the open page has for you:

| Button | Meaning |
| --- | --- |
| ![Grey](../assets/icons/sikio-off.svg){ width="28" } | Nothing to add here |
| ![In colour](../assets/icons/sikio.svg){ width="28" } | A source, episode or video you can add |
| ![With a check](../assets/icons/sikio-in.svg){ width="28" } | You subscribe to it, or it is in your library |

Pages that were open before the installation need a reload.

## The popup

A click on the button opens the popup.
An episode or video goes to the **Inbox** or the **Queue**, without a subscription.
**Subscribe** follows the source and takes its newest item.
The other choices, such as where new items go, are in the [subscription's settings](subscriptions.md) in Sikio.

It works on:

- websites that link a podcast's feed
- YouTube channels, videos, Shorts and live streams
- PeerTube videos, and channels that link their feed
- shows and episodes on Apple Podcasts
- DjangoTV, and PyVideo's videos from YouTube
- conferences and talks on media.ccc.de

News and blog feeds have nothing to play, so the extension leaves them out.

## Look up pages in the background

The popup asks Sikio when you open it, which can take a moment.
**Look up pages in the background** asks earlier, so the popup opens with its content.
Sikio learns the address of an episode's or video's page as soon as you open that page, for the toolbar button.
With the option, it also learns the address of every page that offers only a source.
The option is off until you turn it on.

## Disconnect it

**Disconnect** in the extension's options forgets the connection in this browser.
Sikio lists it under **Settings**, then **Browser extensions**, until you remove it there.
Removing it there ends the connection at once, also for a browser you no longer have.

[Privacy](../privacy.md#the-browser-extension) lists what the extension reads, sends and stores.
