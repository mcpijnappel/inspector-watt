// Svelte action: keep a popup inside the window, whatever opens it and wherever that sits.
// `use:place` lines its right edge up with the anchor's, `use:place={'left'}` its left edge, and
// `use:place={{ x, y }}` puts it at a point in the window (a right-click, a chart tooltip).
// The popup is fixed to the window, so a scrolling table around it can't cut it off either.
// Every `.popover` needs it: tests/place.test.mjs fails on one without.
export const MARGIN = 12;
const GAP = 6;

export type Point = { x: number; y: number };
export type Place = 'left' | 'right' | Point;
type Box = { left: number; right: number; top: number; bottom: number };
type Size = { w: number; h: number };

/** Where a popup of this size goes: under its anchor, or above it when there's more room there; never past an edge. One
 *  that lines up right but doesn't fit between `from` (the menu's right edge) and there lines up left. */
export function placed(anchor: Box, size: Size, win: Size, align: 'left' | 'right' = 'right', gap = GAP, from = MARGIN) {
  const w = Math.min(size.w, win.w - 2 * MARGIN);
  const left = Math.max(MARGIN, Math.min(align === 'left' || anchor.right - w < from ? anchor.left : anchor.right - w, win.w - MARGIN - w));
  // an anchor scrolled out of the window counts as being at its edge
  const under = Math.max(MARGIN, Math.min(anchor.bottom + gap, win.h - MARGIN));
  const over = Math.max(MARGIN, Math.min(anchor.top - gap, win.h - MARGIN));
  const below = win.h - MARGIN - under;
  const above = over - MARGIN;
  if (size.h <= below || below >= above) return { left, top: under, width: w, height: Math.min(size.h, below) };
  const height = Math.min(size.h, above);
  return { left, top: over - height, width: w, height };
}

/** The frame's menu at the left (0 on a phone). */
const menuWidth = () => parseFloat(getComputedStyle(document.documentElement).getPropertyValue('--rail-w')) || 0;

export function place(node: HTMLElement, how: Place = 'right') {
  const anchor = (node.offsetParent ?? node.parentElement) as HTMLElement | null;
  const s = node.style;
  Object.assign(s, { position: 'fixed', right: 'auto', bottom: 'auto', margin: '0', maxWidth: `calc(100vw - ${2 * MARGIN}px)` });

  const fit = () => {
    const scrolled = node.scrollTop;
    // measured from the corner: near an edge the browser would make it narrower
    Object.assign(s, { left: '0', top: '0', maxHeight: '' });
    const r = node.getBoundingClientRect();
    if (!r.width) return; // not shown (a closed <details>)
    const size = { w: r.width, h: r.height };
    const win = { w: document.documentElement.clientWidth, h: window.innerHeight };
    const to = typeof how === 'object'
      ? placed({ left: how.x, right: how.x, top: how.y, bottom: how.y }, size, win, 'left', 0)
      : placed(anchor!.getBoundingClientRect(), size, win, how, GAP, MARGIN + menuWidth());
    // r.left and r.top are 0, unless something around the popup holds fixed boxes (a container or a transform)
    s.left = `${to.left - r.left}px`;
    s.top = `${to.top - r.top}px`;
    if (to.height < r.height) {
      s.maxHeight = `${to.height}px`;
      s.overflowY = 'auto';
    }
    node.scrollTop = scrolled;
  };
  // The anchor moves when the page scrolls, and when something next to it appears or gets wider: no event tells of
  // that one, so look at where it is on every frame while the popup is open.
  let was = '';
  let frame = 0;
  const follow = () => {
    const r = anchor?.getBoundingClientRect();
    const now = r ? `${r.left} ${r.top} ${r.right} ${r.bottom}` : '';
    if (now !== was) fit();
    was = now;
    frame = requestAnimationFrame(follow);
  };

  fit();
  if (typeof how !== 'object') follow();
  const ro = new ResizeObserver(fit); // its content changed size
  ro.observe(node);
  window.addEventListener('resize', fit);
  return {
    update(next: Place = 'right') {
      how = next;
      fit();
    },
    destroy() {
      cancelAnimationFrame(frame);
      ro.disconnect();
      window.removeEventListener('resize', fit);
    },
  };
}
