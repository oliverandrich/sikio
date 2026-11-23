// SPDX-License-Identifier: AGPL-3.0-or-later
// A PeerTube or Mediathek video in the dock's <video>. A video file plays by its URL. An HLS
// playlist plays natively in Safari; other browsers play it through hls.js, loaded on first use.

// The tallest rendition hls.js picks; taller ones cost bandwidth without a visible gain.
export const MAX_HEIGHT = 1080;

// Whether the browser plays HLS itself. Chromium answers "maybe" for the type but cannot play
// it, so only Apple's engine counts.
export function playsHls(video, vendor = globalThis.navigator?.vendor ?? "") {
  return vendor.startsWith("Apple") && Boolean(video.canPlayType("application/vnd.apple.mpegurl"));
}

export function isPlaylist(url) {
  try {
    return new URL(url).pathname.endsWith(".m3u8");
  } catch {
    return false;
  }
}

// The index of the tallest level up to MAX_HEIGHT, or -1 for no cap when none fits.
export function cappedLevel(levels) {
  let chosen = -1;
  levels.forEach((level, index) => {
    if (level.height <= MAX_HEIGHT && (chosen < 0 || level.height > levels[chosen].height)) {
      chosen = index;
    }
  });
  return chosen;
}

// Gives the video its source and calls `failed` when it cannot play. Returns a function that
// stops the stream. `Hls` returns a promise of the hls.js class, called for HLS outside Safari
// alone. hls.js starts at `start` seconds, since it replaces the element's source.
export function stream(video, src, { Hls, failed, start = 0 }) {
  // A detached video keeps loading its stream until it has no source.
  const empty = () => {
    video.removeAttribute("src");
    video.load();
  };
  if (!isPlaylist(src) || playsHls(video)) {
    video.src = src;
    return empty;
  }
  let hls = null;
  let stopped = false;
  Hls()
    .then((Player) => {
      if (stopped) return;
      if (!Player.isSupported()) {
        failed();
        return;
      }
      // The content security policy admits no blob: workers, so hls.js runs on the page.
      hls = new Player({ enableWorker: false, startPosition: start });
      hls.on(Player.Events.MANIFEST_PARSED, () => {
        hls.autoLevelCapping = cappedLevel(hls.levels);
      });
      hls.on(Player.Events.ERROR, (_event, data) => data.fatal && failed());
      hls.loadSource(src);
      hls.attachMedia(video);
    })
    .catch(failed);
  return () => {
    stopped = true;
    hls?.destroy();
    empty();
  };
}

// Toggles full screen for the video. iOS knows only webkitEnterFullscreen, which throws before
// the video's metadata loaded.
export function toggleFullscreen(video, doc = globalThis.document) {
  if (doc.fullscreenElement) {
    doc.exitFullscreen?.().catch(() => {});
  } else if (video.requestFullscreen) {
    video.requestFullscreen().catch(() => {});
  } else {
    try {
      video.webkitEnterFullscreen?.();
    } catch {
      // Without metadata iOS refuses; the next press after loading succeeds.
    }
  }
}
