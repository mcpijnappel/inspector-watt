// Svelte action for a role="menu" popup: focus goes to its first item, the arrow keys, Home and End walk through it, and
// when it closes focus goes back to the button that opened it (unless something else has it by then).
import { step } from './frame';

export function menuKeys(node: HTMLElement) {
  const opener = document.activeElement as HTMLElement | null;
  const items = () => [...node.querySelectorAll<HTMLElement>('[role="menuitem"]')].filter((e) => e.offsetParent && !(e as HTMLButtonElement).disabled);
  queueMicrotask(() => items()[0]?.focus({ preventScroll: true }));
  const onkey = (e: KeyboardEvent) => {
    const list = items();
    const to = step(e.key, list.indexOf(document.activeElement as HTMLElement), list.length);
    if (to == null) return;
    e.preventDefault();
    list[to].focus();
  };
  node.addEventListener('keydown', onkey);
  return {
    destroy() {
      node.removeEventListener('keydown', onkey);
      const now = document.activeElement;
      if ((!now || now === document.body || node.contains(now)) && opener?.isConnected) opener.focus({ preventScroll: true });
    },
  };
}
