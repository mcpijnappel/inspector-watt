// The magnifying glass over the current line: where it sits, what it shows and what it says. The component
// (components/Magnifier.svelte) handles the pointer; everything here works without a browser, apart from the drawing.
//
// The line is ZOOM times larger in both directions. Inside the glass it's drawn from the samples around the pointer
// (Details asks for them), and from what the chart has until they're there.

import type { BufferWindow, Trace } from './api';
import { fmtAmps } from './format.ts';
import { drawGlow, fade, fadeFill, outline, rampStroke, STEP, TOLERANCE, type Point, type Ramp } from './glow.ts';

export const ZOOM = 3;
/** Radius (CSS px) under a mouse and under a finger. */
export const R = 74;
export const R_TOUCH = 84;
/** Between the glass and a finger. */
export const LIFT = 44;
const RING = 5;
const HANDLE = [0.74, 1.24] as const; // from, to: along both axes, in radii
/** The value and the time, on top of the ring. */
export const PILL_H = 25;
const PAD_TOP = 16;
const PAD_BOTTOM = 14; // the note on the bottom of the ring
/** The canvas around the middle of the glass: what sticks out on the left and top, and on the right and bottom. */
export const edges = (r: number) => ({ near: r + RING, far: Math.ceil(r * HANDLE[1]) + 9 });

type Values = (number | null)[];
export type Span = { a: number; b: number };
/** Points of the line: null where data is missing. */
export type Points = { x: number[]; mn: Values; mx: Values; avg: Values };

/** What the chart shows now, in seconds, amps and CSS px from the chart's top left corner. */
export type LensView = Points & {
  min: number;
  max: number;
  left: number;
  top: number;
  width: number;
  height: number;
  /** The whole chart, with its axes. */
  outer: { width: number; height: number };
  yOf: (amps: number) => number;
  ampsAt: (y: number) => number;
  selection: Span | null;
  /** The log line that's selected. */
  cursor: number | null;
  band: boolean;
  line: boolean;
  colors: LensColors;
};
export type LensColors = { text: string; bg: string; panel: string; line: string; accent: string; selection: string; current: string; ramp: Ramp };

// where ----------------------------------------------------------------------------------------------------------

export type Glass = {
  /** The moment in the middle of the glass, and its place on the chart. */
  t: number;
  x: number;
  /** The middle of the glass, and its radius. */
  cx: number;
  cy: number;
  r: number;
  /** At the side of the chart the glass stops, and the moment goes on: a line on the chart then shows where it is. */
  apart: boolean;
};

const clamp = (v: number, lo: number, hi: number) => Math.max(lo, Math.min(Math.max(lo, hi), v));

/** The glass for a pointer at (px, py). `above`: room between the top of the window and the chart, for a glass above a finger. */
export function glassAt(v: LensView, px: number, py: number, touch: boolean, above = 0): Glass {
  const r = touch ? R_TOUCH : R;
  const x = clamp(px, v.left, v.left + v.width);
  const cx = clamp(x, r + RING / 2, v.outer.width - r - RING / 2);
  const cy = touch
    ? clamp(py - LIFT - r, r + PAD_TOP - Math.max(0, above), v.outer.height - r - PAD_BOTTOM)
    : clamp(py, r + PAD_TOP, v.outer.height - r - PAD_BOTTOM);
  return { t: v.min + ((x - v.left) / v.width) * (v.max - v.min), x, cx, cy, r, apart: Math.abs(cx - x) > 1 };
}

export const secondsPerPx = (v: LensView) => (v.max - v.min) / v.width;

/** The stretch of time in the glass, as far as the chart shows it. */
export function windowOf(v: LensView, g: Glass): Span {
  const half = (g.r / ZOOM) * secondsPerPx(v);
  return { a: Math.max(v.min, g.t - half), b: Math.min(v.max, g.t + half) };
}

// detail --------------------------------------------------------------------------------------------------------

/** What a request brought: the points, the seconds each one stands for, and what's kept if that isn't every sample. */
export type Detail = Points & { step: number; only?: Trace['tier']; away?: boolean };
export type Loader = (a: number, b: number, points: number, signal: AbortSignal) => Promise<Detail>;

export const fromTrace = (t: Trace): Detail => ({
  x: t.x, mn: t.min, mx: t.max, avg: t.mean, step: t.bucket_s,
  ...(t.raw_available === false ? { only: t.tier } : {}), ...(t.share === 'away' ? { away: true } : {}),
});

/** From the live buffer; `period` is the time of one sample. */
export function fromWindow(w: BufferWindow, period: number): Detail {
  const avg = w.current ?? w.mean ?? [];
  return { x: avg.map((_, i) => (w.start + i * w.bin_samples) * period), mn: w.current ?? w.min ?? [], mx: w.current ?? w.max ?? [], avg, step: w.bin_samples * period };
}

/** Ask once the pointer has been still this long, … */
export const WAIT_MS = 100;
/** … or has moved over parts that aren't loaded for this long. */
export const MAX_WAIT_MS = 300;
/** Loaded on both sides of the glass, in widths of the glass: enough to move around in without asking again. */
const AROUND = 2.5;
const AROUND_NARROW = 0.25;
/** Points per CSS px inside the glass. More makes a solid block of a restless line; but never fewer than the chart has
 *  there (a narrow screen), or a short peak would be lower in the glass than on the line. */
const DENSITY = [1, 3] as const;
const KEEP = 12;

type Want = Span & { scale: number; narrow: boolean; points: number };
type Block = Want & { stale: boolean; detail: Detail | null };
const covers = (o: Span, w: Span) => { const e = (w.b - w.a) * 1e-6; return o.a <= w.a + e && o.b >= w.b - e; };
const same = (a: number, b: number) => Math.abs(a - b) <= 1e-6 * Math.abs(b);

type Clock = { now: () => number; set: (f: () => void, ms: number) => unknown; clear: (t: never) => void };
const REAL: Clock = { now: () => performance.now(), set: (f, ms) => setTimeout(f, ms), clear: (t) => clearTimeout(t) };

/** The samples around the pointer: asks for them, keeps what came in, and drops answers nobody waits for any more. */
export class Details {
  private blocks: Block[] = [];
  private timer: unknown = null;
  private since: number | null = null;
  private next: Want | null = null;
  private busy: { want: Want; ctl: AbortController } | null = null;
  private load: Loader;
  private changed: () => void;
  private clock: Clock;

  /** @param changed called when an answer is in: draw again */
  constructor(load: Loader, changed: () => void, clock: Clock = REAL) {
    this.load = load;
    this.changed = changed;
    this.clock = clock;
  }

  /** What's there for `w` (null: nothing yet). Asks for it when it isn't. `scale`: seconds per pixel of the chart,
   *  `step`: seconds per point of the chart. */
  at(w: Span, view: Span, scale: number, r: number, step = Infinity): Block | null {
    const here = this.blocks.filter((k) => same(k.scale, scale) && covers(k, w));
    here.sort((p, q) => Number(p.stale) - Number(q.stale) || (p.detail?.step ?? Infinity) - (q.detail?.step ?? Infinity));
    const fresh = here.filter((k) => !k.stale);
    // A recording can keep its samples around the wakes only. Asked for a wide stretch it then gives the summary, also
    // where the samples are: ask again for just what's in the glass.
    const narrow = fresh.length > 0 && fresh.every((k) => k.detail?.only && !k.detail.away && !k.narrow);
    if (!fresh.length || narrow) this.want(w, view, scale, r, step, narrow);
    else this.settle();
    return here[0] ?? null;
  }

  private want(w: Span, view: Span, scale: number, r: number, step: number, narrow: boolean) {
    if (this.busy && this.busy.want.narrow === narrow && same(this.busy.want.scale, scale) && covers(this.busy.want, w)) return this.settle();
    const width = ((2 * r) / ZOOM) * scale;
    const side = width * (narrow ? AROUND_NARROW : AROUND);
    const [a, b] = [Math.max(view.a, w.a - side), Math.min(view.b, w.b + side)];
    this.next = { a, b, scale, narrow, points: Math.max(10, Math.ceil(((b - a) / width) * 2 * r * clamp(scale / ZOOM / step, ...DENSITY))) };
    const now = this.clock.now();
    this.since ??= now;
    if (this.timer != null) this.clock.clear(this.timer as never);
    this.timer = this.clock.set(() => void this.ask(), Math.max(0, Math.min(WAIT_MS, this.since + MAX_WAIT_MS - now)));
  }

  private async ask() {
    const want = this.next;
    this.settle();
    if (!want) return;
    this.busy?.ctl.abort();
    const mine = { want, ctl: new AbortController() };
    this.busy = mine;
    const detail = await this.load(want.a, want.b, want.points, mine.ctl.signal).catch(() => null);
    if (this.busy !== mine) return; // something else is wanted by now
    this.busy = null;
    this.blocks = [...this.blocks.filter((k) => !(k.stale && same(k.scale, want.scale) && covers(want, k))), { ...want, stale: false, detail }].slice(-KEEP);
    this.changed();
  }

  /** Nothing (more) to wait for. */
  private settle() {
    if (this.timer != null) this.clock.clear(this.timer as never);
    this.timer = this.since = this.next = null;
  }

  /** The chart has other data (a recording that goes on): what's here is good enough until it's asked again. */
  invalidate() {
    for (const k of this.blocks) k.stale = true;
  }

  /** The glass went away: ask for nothing more. */
  stop() {
    this.settle();
    this.busy?.ctl.abort();
    this.busy = null;
  }

  clear() {
    this.stop();
    this.blocks = [];
  }
}

// what's in the glass --------------------------------------------------------------------------------------------

/** Index of the last x <= t, or -1. */
function before(x: number[], t: number): number {
  let [lo, hi] = [0, x.length];
  while (lo < hi) {
    const mid = (lo + hi) >> 1;
    if (x[mid] <= t) lo = mid + 1;
    else hi = mid;
  }
  return lo - 1;
}

export type Shown = Points & {
  /** Where the detail has nothing and the chart does: that part comes from the chart. */
  filled: Span[];
};

/** The points for the glass: the detail in `w`, with the chart's own points where the detail has none (samples kept
 *  only around the wakes). A place where the chart has nothing either is missing data, and stays a gap. */
export function shown(chart: Points, detail: Detail | null, w: Span): Shown {
  const out: Shown = { x: [], mn: [], mx: [], avg: [], filled: [] };
  const push = (p: Points, i: number) => { out.x.push(p.x[i]); out.mn.push(p.mn[i]); out.mx.push(p.mx[i]); out.avg.push(p.avg[i]); };
  // one point further on both sides: the line runs on past the edge of the glass
  const range = (p: Points) => [Math.max(0, before(p.x, w.a) - 1), Math.min(p.x.length - 1, before(p.x, w.b) + 1)];
  if (!detail) {
    const [i0, i1] = range(chart);
    for (let i = i0; i <= i1; i++) push(chart, i);
    return out;
  }
  const eps = detail.step * 0.01;
  const hole = (a: number, b: number) => {
    const n = out.x.length;
    let from: number | null = null;
    const end = (t: number) => { if (from != null) out.filled.push({ a: from, b: t }); from = null; };
    for (let i = Math.max(0, before(chart.x, a - eps)); i < chart.x.length && chart.x[i] < b; i++) {
      // a point of the chart stands for the time up to the next one
      const to = chart.x[i + 1] ?? chart.x[i] + (i ? chart.x[i] - chart.x[i - 1] : 0);
      if (chart.x[i] < a - eps || to > b + eps) continue;
      if (chart.avg[i] == null) end(chart.x[i]);
      else from ??= chart.x[i];
      push(chart, i);
    }
    end(b);
    if (out.x.length === n && b > a + eps) { out.x.push(a); out.mn.push(null); out.mx.push(null); out.avg.push(null); }
  };
  const [i0, i1] = range(detail);
  let at = w.a; // up to here it's known
  for (let i = i0; i <= i1; i++) {
    if (detail.avg[i] == null) continue;
    if (detail.x[i] - at > detail.step * 0.5 + eps) hole(at, detail.x[i]);
    push(detail, i);
    at = Math.max(at, detail.x[i] + detail.step);
  }
  if (w.b - at > detail.step * 0.5 + eps) hole(at, w.b);
  return out;
}

/** The line's own value at `t`: the average over `width` seconds (a pixel of the chart), or null in a gap. */
export function valueAt(p: Points, t: number, width: number): number | null {
  const i = before(p.x, t);
  if (i < 0 || p.avg[i] == null) return null;
  // past the last point: it stands for as long as the one before it
  if (i === p.x.length - 1 && i > 0 && t - p.x[i] > 1.5 * (p.x[i] - p.x[i - 1])) return null;
  let [sum, n] = [0, 0];
  for (let k = before(p.x, t - width / 2) + 1; k < p.x.length && p.x[k] < t + width / 2; k++) {
    const y = p.avg[k];
    if (y != null) { sum += y; n++; }
  }
  return n ? sum / n : p.avg[i];
}

/** The value closest to `t`, to keep the sides of a gap in the glass. */
export function nearestValue(p: Points, t: number): number | null {
  let best: number | null = null;
  let d = Infinity;
  for (let i = 0; i < p.x.length; i++) {
    const y = p.avg[i];
    if (y != null && Math.abs(p.x[i] - t) < d) [best, d] = [y, Math.abs(p.x[i] - t)];
  }
  return best;
}

// words ---------------------------------------------------------------------------------------------------------

/** Decimals of a second that a pixel of the chart can tell apart. */
export const decimals = (scale: number) => clamp(Math.round(-Math.log10(scale)), 0, 5);

/** A moment in a recording: "5.55 s", or "1:23.4" from a minute on. */
export function lensTime(t: number, scale: number): string {
  const d = decimals(scale);
  if (Number(t.toFixed(d)) < 60) return `${t.toFixed(d)} s`;
  const whole = Math.round(t * 10 ** d); // rounded first: 119.96 is 2:00.0, not 1:60.0
  const unit = 10 ** d;
  const [h, m, s] = [Math.floor(whole / unit / 3600), Math.floor(whole / unit / 60) % 60, (whole % (60 * unit)) / unit];
  const ss = s.toFixed(d).padStart(d ? d + 3 : 2, '0');
  return h ? `${h}:${String(m).padStart(2, '0')}:${ss}` : `${m}:${ss}`;
}

export const pill = (amps: number | null, time: string) => `${amps == null ? 'No data' : fmtAmps(amps)} · ${time}`;

const TIER: Partial<Record<Trace['tier'], string>> = { '10ms': '10 ms', '1s': '1 s', '1m': '1 min', '1h': '1 h' };

/** What the glass has to say when it can't show every sample at `t`, or nothing. */
export function lensNote(block: { detail: Detail | null } | null, s: Shown, t: number): string {
  if (!block) return '';
  const d = block.detail;
  if (!d) return 'Detail didn’t load';
  if (d.only) return `${d.away ? 'Share away: ' : 'Only '}${TIER[d.only] ?? d.only} averages`;
  return s.filled.some((f) => t >= f.a && t < f.b) ? 'Only averages kept here' : '';
}

// drawing -------------------------------------------------------------------------------------------------------

const LINE_W = 2.6;
const BAND = 0.28;

/** Draw the glass with its middle at (0, 0). Everything inside goes behind what's there already, as the glow does. */
export function drawGlass(ctx: CanvasRenderingContext2D, dpr: number, v: LensView, g: Glass, s: Shown, value: number | null) {
  const { r } = g;
  const c = v.colors;
  const px = (ZOOM / secondsPerPx(v)) * dpr;
  const y0 = value == null ? v.top + v.height / 2 : v.yOf(value);
  const X = (t: number) => (t - g.t) * px;
  const Y = (a: number) => (v.yOf(a) - y0) * ZOOM * dpr;
  const R1 = r * dpr;
  const box = { left: -R1, top: -R1, width: 2 * R1, height: 2 * R1 };
  const circle = () => { ctx.beginPath(); ctx.arc(0, 0, R1, 0, 2 * Math.PI); };

  ctx.save();
  circle();
  ctx.clip();
  const runs: number[][] = [[]];
  s.x.forEach((_, i) => (s.avg[i] == null ? runs.push([]) : runs[runs.length - 1].push(i)));
  if (v.band) {
    ctx.fillStyle = fade(c.current, BAND);
    for (const run of runs) {
      if (run.length < 2) continue;
      ctx.beginPath();
      for (const i of run) ctx.lineTo(X(s.x[i]), Y(s.mx[i]!));
      for (const i of [...run].reverse()) ctx.lineTo(X(s.x[i]), Y(s.mn[i]!));
      ctx.fill();
    }
  }
  if (v.line) {
    const stroke = rampStroke(ctx, box, (f) => v.ampsAt(y0 + ((f * 2 - 1) * r) / ZOOM), c.ramp);
    ctx.strokeStyle = stroke;
    ctx.lineWidth = LINE_W * dpr;
    ctx.lineJoin = 'round';
    ctx.lineCap = 'round';
    ctx.beginPath();
    for (const run of runs) {
      run.forEach((i, k) => (k ? ctx.lineTo(X(s.x[i]), Y(s.avg[i]!)) : ctx.moveTo(X(s.x[i]), Y(s.avg[i]!))));
      if (run.length === 1) ctx.lineTo(X(s.x[run[0]]) + 0.01, Y(s.avg[run[0]]!)); // one point alone: a dot
    }
    ctx.stroke();
    const at = (i: number): Point | null => (s.avg[i] == null ? null : [X(s.x[i]), Y(s.avg[i]!)]);
    drawGlow(ctx, box, dpr, outline(0, s.x.length - 1, at, STEP * dpr, TOLERANCE * dpr), stroke, fadeFill(ctx, box, c.current));
  }
  ctx.globalCompositeOperation = 'destination-over';
  const upright = (x: number, color: string, w: number, dash: number[] = []) => {
    ctx.strokeStyle = color;
    ctx.lineWidth = w * dpr;
    ctx.setLineDash(dash.map((d) => d * dpr));
    ctx.beginPath();
    ctx.moveTo(x, -R1);
    ctx.lineTo(x, R1);
    ctx.stroke();
    ctx.setLineDash([]);
  };
  if (v.cursor != null) upright(X(v.cursor), c.accent, 1, [4, 3]);
  if (v.selection) {
    const { a, b } = v.selection;
    for (const t of [a, b]) upright(X(t), c.accent, 1);
    ctx.fillStyle = c.selection;
    ctx.fillRect(X(a), -R1, X(b) - X(a), 2 * R1);
  }
  upright(0, c.line, 1.5);
  ctx.fillStyle = c.panel;
  ctx.fillRect(-R1, -R1, 2 * R1, 2 * R1);
  ctx.restore();

  ctx.save();
  circle();
  ctx.strokeStyle = c.text;
  ctx.lineWidth = RING * dpr;
  ctx.stroke();
  ctx.globalCompositeOperation = 'destination-over';
  ctx.lineCap = 'round';
  for (const [w, color] of [[10, c.text], [16, c.bg]] as const) {
    ctx.beginPath();
    ctx.moveTo(R1 * HANDLE[0], R1 * HANDLE[0]);
    ctx.lineTo(R1 * HANDLE[1], R1 * HANDLE[1]);
    ctx.lineWidth = w * dpr;
    ctx.strokeStyle = color;
    ctx.stroke();
  }
  ctx.restore();
}
