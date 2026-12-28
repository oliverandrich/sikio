---
description: Add podcasts, channels, series and conferences by link or search, and choose where new items go.
---

# Sources

![The search on Add a source, with hits from podcasts, YouTube, PeerTube, the Mediathek and media.ccc.de](../assets/shots/search-light.webp#only-light)
![The search on Add a source, with hits from podcasts, YouTube, PeerTube, the Mediathek and media.ccc.de](../assets/shots/search-dark.webp#only-dark)

## Adding sources

**Add a source** opens a single field that takes a link or a search term.

### With a link

A link is looked up at once:

- A podcast feed, or a podcast's website that links its feed.
  If the page links several feeds, such as one per audio format, you choose one.
- A page that embeds one episode in the player of [Podigee](https://www.podigee.com/).
  It leads to that episode and its podcast, besides the feeds the page links.
- An Apple Podcasts link to a show or an episode.
- A YouTube channel, handle, video, Shorts or live link.
  A video leads to its channel.
- A video's page on [DjangoTV](https://djangotv.com/) or [PyVideo](https://pyvideo.org/).
  It leads to the video on YouTube and to its channel; videos hosted elsewhere are not found.
- A PeerTube channel, account or video link.
- A search feed of [MediathekViewWeb](https://mediathekviewweb.de/), for programmes of the German public broadcasters.
  Sign-language, audio-description and plain-language copies and trailers are left out.
- A page of [DjangoTV](https://djangotv.com/) that links its feed, such as a conference, a year, a podcast or a meetup.
  Its newest videos are listed, 20 for most pages; a year's page lists more.
  The feed of the whole site is left out, since it lists only the newest 10 videos of all channels.
- A conference or a talk on [media.ccc.de](https://media.ccc.de/).
  A talk leads to the talk and its conference.
  A conference can be subscribed to before its first talk is released.
  Sikio plays the MP4 files; a few old conferences have none and stay empty.
- A link to one episode or video also offers that item alone.
  **To the inbox** or **To the queue** saves it without a subscription.

`/add/?url=` followed by an encoded link looks the link up at once, for bookmarklets and share sheets.

### With a search term

A term of 2 to 120 characters searches these services at once:

- **Apple Podcasts** for podcasts.
- **YouTube** through its results page, without an API key.
- **PeerTube** through an index of many instances, [Sepia Search](https://sepiasearch.org/) by default.
- **The Mediathek** through MediathekViewWeb, in titles and topics.
  It finds series, which you subscribe to, and single programmes, which you save to the inbox or the queue.
  A series subscribed with all its items takes its newest 100 programmes; later checks see the newest 20.
- **media.ccc.de** for talks, and for conferences by their title or acronym, such as `39c3`.

The hits appear in one list, best match first, after at most five seconds.
Without a filter the list shows the best 20.
Buttons above the list filter it by kind and show every hit of that kind.

The requests come from the server, so these services see the term and the server's address, not yours.

## Subscribing

**Subscribe** asks two questions:

- **Items so far**: only the newest, all of them oldest first, or none.
- **New items go to**: the inbox, the end of the queue, or the archive, unheard.

The items taken go where new ones go.
With the archive, no present item is taken.
The others are archived and stay in the source's list of all items.
Subscribing again after unsubscribing keeps what you heard, started or queued.

A podcast whose feed names no artwork takes its cover from Apple Podcasts, when Apple lists the feed.
A YouTube channel's Shorts stay hidden unless its subscription settings show them.

## New items

Sikio checks each source on its own schedule.
A source that published this morning is checked about hourly; one silent for months, once a day.
YouTube channels can be **Live**: Google's hub then announces their new videos.
The subscriptions page marks them, and Sikio still checks them once a day.
The operator's settings are in [Operations](../operations.md#background-work).
