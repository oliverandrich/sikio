# Using Sikio

Sikio is a media library for podcasts, YouTube, PeerTube, the Mediathek, DjangoTV and media.ccc.de.
One instance serves a small group.
Members sign in with passkeys and join by invitation; see [Authentication](authentication.md).
Browsers can install it as an app.

## Adding sources

**Add a source** opens a single field that takes a link or a search term.

A link is looked up at once:

- A podcast feed, or a podcast's website that links its feed.
  If the page links several feeds, such as an MP3 and an Opus version, you choose one.
- A page that embeds one episode in the player of [Podigee](https://www.podigee.com/).
  It leads to that episode and its podcast, besides the feeds the page links.
- An Apple Podcasts link to a show or an episode.
- A YouTube channel, handle, video, Shorts or live link.
  A video leads to its channel.
- A video's page on [DjangoTV](https://djangotv.com/) or [PyVideo](https://pyvideo.org/).
  It leads to the video on YouTube and to its channel; videos hosted elsewhere are not found.
- A PeerTube channel, account or video link.
- A search feed of MediathekViewWeb, for programmes of the German public broadcasters.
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

Other input of 2 to 120 characters searches Apple Podcasts, YouTube, PeerTube, the Mediathek and media.ccc.de at once.
YouTube is searched through its results page, without an API key.
PeerTube is searched through an index of many instances, Sepia Search by default.
The Mediathek is searched through MediathekViewWeb, in titles and topics.
On media.ccc.de the search finds talks, and conferences by their title or acronym, such as `39c3`.
It finds series, which you subscribe to, and single programmes, which you save to the inbox or the queue.
A series subscribed with all its items takes its newest 100 programmes; later checks see the newest 20.
The requests come from the server, so these services see the term and the server's address, not yours.
The hits appear in one list, best match first, after at most five seconds.
Without a filter the list shows the best 20.
Buttons above the list filter it by kind and show every hit of that kind.

`/add/?url=` followed by an encoded link looks the link up at once, for bookmarklets and share sheets.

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

## The library

The library has these lists:

- **Inbox**: new items that are not queued.
- **Queue**: items to play, in your order.
  Drag a row by its handle to move it; a filtered queue has no handles.
- **History**: finished items, with a month calendar whose days open their items.
- **Favourites**: starred items.
- **All items**: every item.

Each source and each tag has its own list of unfinished, finished or all items.
The search field filters a list as you type.
The list, its filter and the selected item are part of the address, so reloads and the back button keep them.
Lists load more rows as you scroll.
Changes from other tabs or devices appear without a reload.

On a wide screen, the sidebar holds the lists, sources and tags with their counts.
It can show every source or only those with new items.
On a phone, the library page is the home, with the lists, sources and tags and a search of every item.
Every other page leads back to its parent through the button at the top left.
The button at the bottom right adds a source.

**Archive all** in a list's head sets every item of the list aside unheard.
It spares the playing item unless you tick its box.
A tag's head renames or deletes the tag.
A source's head opens its settings.

Settings choose the start page, the language and whether the queue plays on.
The start page is the queue, the inbox or a tag.

### An item

Selecting an item shows its details beside the list, with its show notes and chapters.
From there you play it, queue it or take it out of the queue, and mark it finished.
**Archive** sets it aside unheard, and the star makes it a favourite.
**Share** opens the system's share sheet or copies the link.
A saved or starred item that no subscription brings can be removed from the library.

### Keys

| Key | Action |
| --- | --- |
| `j`, `k` | Next or previous item |
| `m` | Mark the item finished or unfinished |
| `s` | Star or unstar the item |
| `f` | Search the list |
| `p` | Play or pause |
| Left, Right | 15 seconds back or 30 seconds forward |
| Shift and Left, Right | Previous or next chapter |
| `u` | Turn the sound off or on |
| `x` | Show a video full screen |
| `?` | Show all keys |
| Esc | Close the search or the overview of keys |

## Playing

**Play** starts the item in the player, which keeps playing while you move through Sikio.
The player sits beside the item it plays, or in a corner, or as a capsule on a phone.

- Podcasts play in Sikio's own controls, at 0.75× to 2× speed.
- Chapters come from the feed or from timestamps in the show notes, and each plays from its start.
- YouTube videos play in YouTube's privacy-enhanced embed with YouTube's own controls.
- PeerTube videos and Mediathek programmes play as video above Sikio's own controls.
  Safari plays their streams itself; other browsers play them through hls.js, up to 1080p.
  **Full screen** or `x` shows the video full screen with the browser's controls.
- **Sound only** plays the audio-only file of a PeerTube video or a media.ccc.de talk from the same place.
  On iOS it keeps playing in the background.
  The player reports views to the PeerTube instance, as PeerTube's own player does, without cookies.
- An item counts as finished in its last minute, or at 90 % when it is under ten minutes long.
- The position is saved every five seconds, after seeking, on pause and when the tab is hidden.
- **Play on with the queue**, on by default, plays the next queued item when one ends.
- Playing an item in another tab or on another device stops it here.
- Marking the playing item finished or archived ends playback as if it had ended.

Audio and video load directly from the publisher's server.
Sikio stores no audio or video.

## Subscriptions

**Subscriptions** lists your sources with their checks.
There you can:

- Order the list by name or by date added.
- Search it by name, address, website, kind or tag; every word must match.
- Check one source now, or every source.
- Pause or resume a source's checks.
- Open a source's website.
- Rename it, choose where its new items go, tag it, show a channel's Shorts, or unsubscribe.
- Import an OPML file of up to 1 MB and 50 sources, after a preview.
  Known sources keep their settings and gain the file's tags.
- Export your sources as OPML.
  The file holds sources and tags only.

A failed check names its reason beside the source.
A source paused by you still updates for others who follow it.
Sources are shared between accounts, and unsubscribing deletes no shared items.

### Moving to another Sikio

**Move your library** exports one JSON file with sources, tags, queue, history, favourites, saved items and settings.
It holds no passkeys, recovery codes or sessions.
Importing it on another Sikio fetches every source again and adds to the library there.
Settings apply only while that account still has the defaults.
An item its feed no longer lists comes back through its page, if you had queued, started, starred or saved it.
An import takes up to 5 MB, 500 sources and 20,000 items.

## New items

Sikio checks each source on its own schedule.
A source that published this morning is checked about hourly; one silent for months, once a day.
YouTube channels can be **Live**: Google's hub then announces their new videos.
The subscriptions page marks them, and Sikio still checks them once a day.
The operator's settings are in [Operations](operations.md#background-work).

## Administration

The account that claimed the instance is its administrator.
**Settings** and the account menu lead administrators to the admin site, which asks for a passkey confirmation.
There they manage accounts and the administrator role.
They cannot delete their own account.
They remove a feed or an item for everyone; a refresh does not bring a removed item back.
They switch podcasts, YouTube, PeerTube, the Mediathek, DjangoTV and media.ccc.de on or off.
A platform that is off is not searched and takes no new subscriptions or saved items.
Existing subscriptions keep receiving new items.
