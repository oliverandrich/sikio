// SPDX-License-Identifier: AGPL-3.0-or-later
// Behaviours attach code to elements by selector, as LiveView hooks did.
// update() mounts new matches after every swap and unmounts elements that left the document.

const behaviors = [];
const mounted = new Map(); // element → behaviours mounted on it

export function register(selector, { mount, unmount = () => {} }) {
  behaviors.push({ selector, mount, unmount });
  update();
}

export function update() {
  for (const [element, list] of mounted) {
    if (element.isConnected) continue;
    for (const behavior of list) behavior.unmount(element);
    mounted.delete(element);
  }
  for (const behavior of behaviors) {
    for (const element of document.querySelectorAll(behavior.selector)) {
      const list = mounted.get(element) ?? [];
      if (list.includes(behavior)) continue;
      list.push(behavior);
      mounted.set(element, list);
      behavior.mount(element);
    }
  }
}
