// SPDX-License-Identifier: AGPL-3.0-or-later
// The landing page's player: the page is an episode, its sections are the chapters.
// The scroll position is the playback position, and Play scrolls through the page.
// Without this script the bar stays hidden and the contents are plain links.

// The whole page as an episode, in seconds.
const LENGTH = 150;
const SCROLL_KEYS = new Set(["ArrowUp", "ArrowDown", "PageUp", "PageDown", "Home", "End"]);

const clock = (seconds) => {
  const whole = Math.round(seconds);
  return `${Math.floor(whole / 60)}:${String(whole % 60).padStart(2, "0")}`;
};

function mount(home, signal) {
  const player = home.querySelector(".page-player");
  const seek = player.querySelector("input");
  const button = player.querySelector("[data-play]");
  const track = player.querySelector(".track");
  const label = (name) => player.querySelector(`[data-${name}]`);
  // Compared by hash, since the theme makes each href absolute.
  const links = [...home.querySelectorAll(".contents a")];
  let chapters = [];
  let frame = 0;

  const root = document.documentElement;
  const range = () => Math.max(1, root.scrollHeight - innerHeight);
  const share = () => Math.min(1, Math.max(0, scrollY / range()));

  const update = () => {
    const at = share();
    const current = chapters.findLast((chapter) => chapter.at <= at + 0.002) ?? chapters[0];
    player.style.setProperty("--at", at);
    seek.value = Math.round(at * 1000);
    label("now").textContent = clock(at * LENGTH);
    label("left").textContent = `−${clock((1 - at) * LENGTH)}`;
    label("title").textContent = current.title;
    seek.setAttribute("aria-valuetext", `${clock(at * LENGTH)}, ${current.title}`);
    for (const mark of track.querySelectorAll("i")) {
      mark.classList.toggle("passed", Number(mark.dataset.at) <= at);
    }
  };

  // The places move when pictures load, fonts arrive or the window changes.
  const measure = () => {
    chapters = [...home.querySelectorAll("[data-chapter]")].map((section, n) => {
      const top = section.getBoundingClientRect().top + scrollY;
      const offset = parseFloat(getComputedStyle(section).scrollMarginTop) || 0;
      const at = n ? Math.min(1, (top - offset) / range()) : 0;
      return { at, title: section.dataset.chapter, section };
    });
    track.querySelectorAll("i").forEach((mark) => mark.remove());
    for (const { at, section } of chapters) {
      const time = clock(at * LENGTH);
      const places = [
        section.querySelector(".stamp time"),
        links.find((link) => link.hash === `#${section.id}`)?.querySelector("time"),
      ];
      places.forEach((place) => place && (place.textContent = time));
      if (!at) continue;

      const mark = document.createElement("i");
      mark.dataset.at = at;
      mark.style.setProperty("--mark", at);
      track.append(mark);
    }
    update();
  };

  const pause = () => {
    cancelAnimationFrame(frame);
    frame = 0;
    player.removeAttribute("data-playing");
    button.setAttribute("aria-label", "Play this page");
  };

  const play = () => {
    // From the end, it starts over.
    let at = share() > 0.995 ? 0 : share();
    let last = performance.now();
    let place = scrollY;
    const step = (now) => {
      // The scrollbar sends no event of its own, only a place that no step set.
      if (Math.abs(scrollY - place) > 2) return pause();

      at = Math.min(1, at + (now - last) / 1000 / LENGTH);
      last = now;
      scrollTo({ top: at * range(), behavior: "instant" });
      place = scrollY;
      if (at === 1) pause();
      else frame = requestAnimationFrame(step);
    };
    frame = requestAnimationFrame(step);
    player.setAttribute("data-playing", "");
    button.setAttribute("aria-label", "Pause");
  };

  button.addEventListener("click", () => (frame ? pause() : play()), { signal });
  seek.addEventListener(
    "input",
    () => {
      pause();
      scrollTo({ top: (seek.value / 1000) * range(), behavior: "instant" });
    },
    { signal },
  );
  // Scrolling by hand takes over from Play.
  for (const type of ["wheel", "touchmove"]) {
    addEventListener(type, () => frame && pause(), { signal, passive: true });
  }
  addEventListener(
    "keydown",
    // Play keeps the focus after a click, and there Space and Enter press it.
    (event) => {
      if (frame && (SCROLL_KEYS.has(event.key) || !player.contains(event.target))) pause();
    },
    { signal },
  );
  links.forEach((link) => link.addEventListener("click", pause, { signal }));
  addEventListener("scroll", update, { signal, passive: true });

  const resized = new ResizeObserver(measure);
  resized.observe(home);
  signal.addEventListener("abort", () => {
    resized.disconnect();
    pause();
  });

  player.hidden = false;
  measure();
}

let mounted = new AbortController();
// The theme emits document$ on the first load and after each instant navigation.
window.document$.subscribe(() => {
  mounted.abort();
  mounted = new AbortController();
  const home = document.querySelector(".home");
  if (home) mount(home, mounted.signal);
});
