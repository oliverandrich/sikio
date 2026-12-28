---
description: How podcasts, YouTube, PeerTube and Mediathek programmes play, and when an item counts as finished.
---

# Playing

![A podcast playing in the detail, with chapter marks on its seek bar](../assets/shots/podcast-light.webp#only-light)
![A podcast playing in the detail, with chapter marks on its seek bar](../assets/shots/podcast-dark.webp#only-dark)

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
