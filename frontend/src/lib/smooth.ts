// Smooth scrolling of the Live chart: the maths, kept apart from the drawing so it can be tested.
//
// Live data arrives in uneven bursts (capture checks every 40 ms and sends what the PPK2 has delivered: steps of about
// 40 or 80 ms). Smooth scrolling puts the chart's right edge at "now − LAG" by the PC's clock instead of at the newest
// data. The chart is redrawn when data arrives, a little wider than shown, and slid along between updates.
//
// StreamClock maps the PC clock (performance.now(), ms) to stream time (s). Data never arrives before it was measured,
// so the update with the least delay tells the offset best: the target is the highest (newest stream time − PC time)
// over the last couple of seconds. The offset in use eases toward the target (at most SLEW s per s, so the scrolling
// speeds up or slows down by a few per cent instead of jumping) and snaps when it's far off: a new stream, a reconnect,
// a tab that comes back.

/** The right edge trails the clock by this much, so the data is there when it scrolls in. */
export const LAG_S = 0.2;
/** Drawn past the right edge, to slide into between updates: the lag plus a little. */
export const AHEAD_S = LAG_S + 0.15;
/** Live keeps this much data before the window's left edge (the edge trails the newest data). */
export const MARGIN_S = 1;

export class StreamClock {
  private hist: { p: number; off: number }[] = [];
  private used: number | null = null;
  private usedAt = 0;
  private spanMs: number;
  private slew: number;
  private snapS: number;

  /**
   * @param spanMs updates looked at for the target (ms)
   * @param slew how fast the offset in use moves toward the target (s per s)
   * @param snapS further off than this and it snaps (s)
   */
  constructor(spanMs = 2000, slew = 0.1, snapS = 0.5) {
    this.spanMs = spanMs;
    this.slew = slew;
    this.snapS = snapS;
  }

  /** Forget everything (no data, a new window). */
  reset() {
    this.hist = [];
    this.used = null;
  }

  /** Jump to the target at the next look instead of easing (a hidden tab came back). */
  snap() {
    this.used = null;
  }

  /** Data came in: its newest stream time `newest` (s), at PC time `p` (ms). */
  update(newest: number, p: number) {
    const off = newest - p / 1000;
    const tgt = this.target();
    if (tgt != null && Math.abs(off - tgt) > this.snapS) this.hist = []; // another timeline: start over
    this.hist.push({ p, off });
    let i = 0;
    while (i < this.hist.length - 1 && this.hist[i].p < p - this.spanMs) i++;
    if (i) this.hist.splice(0, i);
  }

  /** The offset the updates point to (stream time − PC seconds), null before any. */
  target(): number | null {
    if (!this.hist.length) return null;
    let m = -Infinity;
    for (const h of this.hist) if (h.off > m) m = h.off;
    return m;
  }

  /** Stream time at PC time `p` (ms), null before any update. Eases the offset in use toward the target. */
  at(p: number): number | null {
    const tgt = this.target();
    if (tgt == null) return null;
    if (this.used == null || Math.abs(tgt - this.used) > this.snapS) this.used = tgt;
    else {
      const step = (this.slew * Math.max(0, p - this.usedAt)) / 1000;
      this.used += Math.max(-step, Math.min(step, tgt - this.used));
    }
    this.usedAt = p;
    return p / 1000 + this.used;
  }
}

/**
 * Where the chart is drawn for a right edge `right` (s): `show` seconds across `visPx` device pixels, plus `totalPx`
 * − `visPx` pixels past the edge. The edge is rounded down to a whole pixel's time, so every redraw puts each moment on
 * the same pixel column as the last one, only a whole number of pixels further along: what's drawn stays fixed in time
 * while it slides, and min/max per pixel don't shimmer.
 */
export function smoothRange(right: number, show: number, visPx: number, totalPx: number) {
  const pxS = show / visPx;
  const edge = Math.floor(right / pxS + 1e-9) * pxS;
  const min = edge - show;
  return { edge, min, max: min + pxS * totalPx, pxS };
}

/** Whole device pixels to slide what was drawn at `edge` so that its right edge shows `right` (never backwards). */
export function slidePx(right: number, edge: number, pxS: number): number {
  return Math.max(0, Math.round((right - edge) / pxS));
}

/** The smooth-scrolling setting: kept in the browser; off by default for people who asked for less motion. */
export function loadSmooth(): boolean {
  try {
    const v = localStorage.getItem('liveSmooth');
    if (v === '1' || v === '0') return v === '1';
  } catch {
    /* storage blocked */
  }
  try {
    return !matchMedia('(prefers-reduced-motion: reduce)').matches;
  } catch {
    return true;
  }
}

export function saveSmooth(on: boolean) {
  try {
    localStorage.setItem('liveSmooth', on ? '1' : '0');
  } catch {
    /* storage blocked */
  }
}
