// The log on the time axis: which lines get a row under the current line, and where the row's text goes. Without a
// browser, so it can be tested; components/LogAxis.svelte draws it.
//
// A few lines in view: a row each, at its own moment (a staircase). More than fit: the telling ones keep a row and the
// rest are ticks on one last row. When what's in view keeps repeating (zoomed out over many wakes), lines that say the
// same share a row, with a dot for each time.
import { splitLevel } from './format.ts';
import type { LiveLine } from './live.svelte';

/** Rows for the main log before the rest is summed up, and for each other log. */
export const MAX_ROWS = 12;
export const MAX_ROWS_OTHER = 4;
/** Rows once they're all asked for. The list has every line. */
export const OPEN_ROWS = 200;
/** Rows that warnings and errors can't take: they'd hide everything else on a bad day. */
const KEPT_FREE = 1 / 3;

/** each: every line has a row. telling: the telling ones have. shared: lines that say the same share one. */
export type Mode = 'each' | 'telling' | 'shared';
export type Line = Pick<LiveLine, 'x' | 'text' | 'seq' | 'source' | 'gap'>;
export type Tone = 'E' | 'W' | '';
export type LogRow = {
  /** Stays the same while the line (or the message) is in view. */
  id: string;
  tone: Tone;
  /** The level's letter in front of the text; '' for info and lines without one. */
  mark: string;
  text: string;
  lines: Line[];
  /** Moments where the message was to be expected and didn't come. */
  missing: number[];
  /** A lost stretch of the log. */
  gap?: boolean;
};
export type LogRows = { mode: Mode; rows: LogRow[]; /** The lines without a row. */ rest: Line[]; /** Messages (shared) or lines without a row. */ more: number };

// what a line says ---------------------------------------------------------------------------------------------

// ids and addresses (0x3f4, a MAC, a long hex word with a digit in it), else a number
const NUM = /0x[0-9a-f]+|\b[0-9a-f]{2}(?::[0-9a-f]{2}){3,}\b|\b(?=[0-9]*[a-f])(?=[a-f]*[0-9])[0-9a-f]{6,}\b|\d+(?:\.\d+)*/gi;

type Said = { level: string; msg: string; key: string; words: string[]; nums: string[] };
const said = new WeakMap<object, Said>();

/** A line taken apart: the same key means it says the same, whatever the numbers in it are. */
export function sayOf(l: Pick<Line, 'text'>): Said {
  const was = said.get(l);
  if (was) return was;
  const { level, msg } = splitLevel(l.text);
  const nums = msg.match(NUM) ?? [];
  const words = msg.split(NUM);
  const s = { level, msg, key: `${level}|${words.join('#').trim()}`, words, nums };
  said.set(l, s);
  return s;
}

/** The text for lines that say the same: # where their numbers differ. */
export function sharedText(lines: Pick<Line, 'text'>[]): string {
  const first = sayOf(lines[0]);
  const same = first.nums.map((n, i) => lines.every((l) => sayOf(l).nums[i] === n));
  return first.words.reduce((out, w, i) => out + (i ? (same[i - 1] ? first.nums[i - 1] : '#') : '') + w, '').trim();
}

/** An error or a warning, for its colour. */
export function toneOf(l: Pick<Line, 'text'>): Tone {
  const { level } = sayOf(l);
  return level === 'E' || level === 'W' ? level : '';
}

// which lines get a row ----------------------------------------------------------------------------------------

export type Context = {
  a: number;
  b: number;
  limit: number;
  /** Everything gets a row. */
  open?: boolean;
  /** Where the wakes in view begin (cycles from the phase rules, else from the current), in order. */
  starts?: number[];
  /** Wakes to look for a missing line in. Leave it out when that isn't known. */
  wakes?: { a: number; b: number }[];
  /** Unexpected resets. */
  alerts?: number[];
  /** A line that starts a phase. */
  phase?: (text: string) => boolean;
  /** The line the cursor is on: it always has a row. */
  selected?: Line | null;
  /** The mode it was in: on Live it doesn't go back and forth. */
  was?: Mode;
};

type Found = LogRow & { rank: number; loud: boolean; at: number };

const median = (v: number[]) => (v.length ? [...v].sort((p, q) => p - q)[v.length >> 1] : 0);
/** Index of the last value <= t in a sorted list, or -1. */
function before(v: number[], t: number): number {
  let lo = 0;
  let hi = v.length;
  while (lo < hi) {
    const m = (lo + hi) >> 1;
    if (v[m] <= t) lo = m + 1;
    else hi = m;
  }
  return lo - 1;
}
export const sameLine = (p: Line | null | undefined, q: Line | null | undefined) => !!p && !!q && p.seq === q.seq && p.source === q.source;

/** Most of the lines come back later in the view: then they share rows. */
function repeats(lines: Line[], span: number, was?: Mode): boolean {
  const first = new Map<string, number>();
  const again = new Set<string>();
  for (const l of lines) {
    const k = sayOf(l).key;
    const t = first.get(k);
    if (t == null) first.set(k, l.x!);
    else if (l.x! - t > span * 0.03) again.add(k);
  }
  let n = 0;
  for (const l of lines) if (again.has(sayOf(l).key)) n++;
  return n >= lines.length * (was === 'shared' ? 0.3 : 0.5);
}

/** The rows for one log. lines: in order of time, with its lost stretches among them (withGaps). */
export function logRows(all: Line[], c: Context): LogRows {
  const span = Math.max(1e-9, c.b - c.a);
  const lines = all.filter((l) => l.x != null && !l.gap && l.x >= c.a && l.x <= c.b);
  const lost = all.filter((l) => l.gap && l.x != null && l.gap.end > c.a && l.x < c.b);
  const starts = c.starts ?? [];
  const alerts = c.alerts ?? [];
  // a reset is one line: the closest one to its moment
  const xs = lines.map((l) => l.x!);
  const bad = new Set<Line>();
  for (const t of alerts) {
    const i = before(xs, t);
    const l = [lines[i], lines[i + 1]].filter((q) => q && Math.abs(q.x! - t) < 0.002).sort((p, q) => Math.abs(p.x! - t) - Math.abs(q.x! - t))[0];
    if (l) bad.add(l);
  }
  const isAlert = (l: Line) => bad.has(l);

  // how telling a line is by itself: what it is, then how long it was quiet before it
  const quiet = new Map<Line, number>();
  const opens = new Set<Line>();
  lines.forEach((l, i) => {
    const prev = i ? lines[i - 1].x! : c.a;
    quiet.set(l, Math.min(1, (l.x! - prev) / span));
    const s = before(starts, l.x! + 0.05);
    if (s >= 0 && (!i || prev < starts[s] - 0.05 || before(starts, prev + 0.05) < s)) opens.add(l);
  });
  const rankOf = (ls: Line[]) => {
    const { level } = sayOf(ls[0]);
    const kind = ls.some(isAlert) ? 5 : level === 'E' ? 4 : level === 'W' ? 3 : ls.some((l) => c.phase?.(l.text)) ? 2 : ls.filter((l) => opens.has(l)).length * 2 > ls.length ? 1 : 0;
    return kind + 0.99 * median(ls.map((l) => quiet.get(l)!));
  };
  const make = (id: string, ls: Line[], missing: number[] = []): Found => {
    const { level } = sayOf(ls[0]);
    const alert = ls.some(isAlert);
    const tone: Tone = alert || level === 'E' ? 'E' : level === 'W' ? 'W' : '';
    return { id, tone, mark: alert ? '⚠' : tone, text: sharedText(ls), lines: ls, missing, rank: rankOf(ls), loud: tone !== '', at: ls[0].x! };
  };
  const gapRow = (id: string, ls: Line[]): Found => ({ id, tone: 'E', mark: '', text: 'log lines missing', lines: ls, missing: [], gap: true, rank: 9, loud: true, at: Math.max(c.a, ls[0].x!) });

  const fits = lines.length + lost.length <= c.limit;
  const mode: Mode = fits ? 'each' : repeats(lines, span, c.was) ? 'shared' : 'telling';
  let found: Found[];
  if (mode === 'shared') {
    const by = new Map<string, Line[]>();
    for (const l of lines) (by.get(sayOf(l).key) ?? by.set(sayOf(l).key, []).get(sayOf(l).key)!).push(l);
    const absent = missingIn(lines, lost, c);
    found = [...by].map(([k, ls]) => make(k, ls, absent(ls)));
    // in the order they come after a wake's start
    for (const f of found) f.at = starts.length ? median(f.lines.map((l) => l.x! - (starts[before(starts, l.x! + 0.05)] ?? c.a))) : f.at;
    if (lost.length) found.push(gapRow('gap', lost));
  } else {
    // the same line again and again at one moment is one row
    const near = mode === 'each' ? -1 : span / 90;
    const open = new Map<string, Line[]>();
    const sets: Line[][] = [];
    for (const l of lines) {
      const k = sayOf(l).key;
      const s = open.get(k);
      if (s && l.x! - s[s.length - 1].x! <= near) s.push(l);
      else {
        const next = [l];
        open.set(k, next);
        sets.push(next);
      }
    }
    found = [...sets.map((ls) => make(`${ls[0].seq}`, ls)), ...lost.map((l) => gapRow(`g${l.seq}`, [l]))];
  }

  const limit = c.open ? OPEN_ROWS : c.limit;
  let picked = found;
  if (found.length > limit) {
    const best = [...found].sort((p, q) => q.rank - p.rank || p.at - q.at);
    const loud = Math.max(limit - Math.round(limit * KEPT_FREE), limit - best.filter((f) => !f.loud).length);
    let n = 0;
    const kept = best.filter((f) => !f.loud || n++ < loud).slice(0, limit);
    const sel = c.selected && found.find((f) => f.lines.some((l) => sameLine(l, c.selected)));
    if (sel && !kept.includes(sel)) kept[kept.length - 1] = sel;
    picked = kept;
  }
  // shared: what's wrong goes on top, the rest in the order of a wake
  const loudness = (f: Found) => (mode === 'shared' && f.loud ? Math.floor(f.rank) : -1);
  picked = [...picked].sort((p, q) => loudness(q) - loudness(p) || p.at - q.at);
  const has = new Set(picked.flatMap((f) => f.lines));
  const left = found.filter((f) => !picked.includes(f));
  const rest = lines.filter((l) => !has.has(l));
  return {
    mode, rest, more: mode === 'shared' ? left.length : left.reduce((n, f) => n + f.lines.length, 0),
    rows: picked.map(({ rank: _r, loud: _l, at: _a, ...row }) => row),
  };
}

/** Where a message didn't come: only for one that comes in most wakes, and only in wakes that are whole in view with
 *  the log intact. */
function missingIn(lines: Line[], lost: Line[], c: Context): (ls: Line[]) => number[] {
  const all = lines.map((l) => l.x!);
  const whole = (c.wakes ?? []).filter((w) => w.a >= c.a && w.b <= c.b && before(all, w.b) > before(all, w.a - 0.05)
    && !lost.some((g) => g.gap!.end > w.a && g.x! < w.b));
  if (whole.length < 3) return () => [];
  return (ls) => {
    const at = ls.map((l) => l.x!);
    const off: number[] = [];
    const gone: { a: number; b: number }[] = [];
    for (const w of whole) {
      const i = before(at, w.a - 0.05) + 1;
      if (i < at.length && at[i] < w.b - 1e-9) off.push(at[i] - w.a);
      else gone.push(w);
    }
    if (off.length * 2 <= whole.length) return [];
    const d = median(off);
    return gone.map((w) => Math.min(w.a + d, w.b));
  };
}

// where it goes ------------------------------------------------------------------------------------------------

export type Dot = { px: number; lines: Line[] };

/** Dots of one row: lines closer together than `apart` px share one. */
export function dotsOf(lines: Line[], pxOf: (t: number) => number, apart: number): Dot[] {
  const out: Dot[] = [];
  for (const l of lines) {
    const px = pxOf(l.x!);
    const last = out[out.length - 1];
    if (last && px - last.px < apart) last.lines.push(l);
    else out.push({ px, lines: [l] });
  }
  return out;
}

export type Label = { left: number; width: number; side: 'left' | 'right' };

/** A label of width w next to a dot, on a plot this wide: after it, else before it, else where there's more room (cut).
 *  slide: the plot moves this far to the left before the next layout; a label's first words stay in it until then. */
export function labelAt(px: number, w: number, plot: number, slide = 0, gap = 8): Label {
  const right = plot - px - gap;
  const left = px - gap - slide;
  if (w <= right) return { left: px + gap, width: w, side: 'right' };
  if (w <= left) return { left: px - gap - w, width: w, side: 'left' };
  return right >= left ? { left: px + gap, width: Math.max(0, right), side: 'right' } : { left: slide, width: Math.max(0, left), side: 'left' };
}

/** A row's place, and what it says (sayOf's key; '' for a lost stretch). */
export type Placed = { place: number; key: string };

/** Live: which place each row has. One that's there stays where it is; a new one goes below the newest, and at the top
 *  again when that was the last place. When lines start to share a row (or stop to), what a row says keeps its place.
 *  rows: in order of time. */
export function placesFor(rows: { id: string; key: string }[], was: Map<string, Placed>, size: number): Map<string, Placed> {
  const n = Math.max(size, rows.length);
  const out = new Map<string, Placed>();
  const taken = new Set<number>();
  let last = -1;
  const put = (r: { id: string; key: string }, place: number) => {
    out.set(r.id, { place, key: r.key });
    taken.add(place);
    last = place;
  };
  const free = (p: Placed | undefined) => p != null && p.place < n && !taken.has(p.place);
  for (const r of rows) if (free(was.get(r.id))) put(r, was.get(r.id)!.place);
  // rows that went away give their place to one that says the same
  const now = new Set(rows.map((r) => r.id));
  const gone = new Map<string, Placed>();
  for (const [id, p] of was) if (p.key && !now.has(id) && (gone.get(p.key)?.place ?? Infinity) > p.place) gone.set(p.key, p);
  for (const r of rows) if (!out.has(r.id) && free(gone.get(r.key))) put(r, gone.get(r.key)!.place);
  for (const r of rows) {
    if (out.has(r.id)) continue;
    let p = (last + 1) % n;
    while (taken.has(p)) p = (p + 1) % n;
    put(r, p);
  }
  return out;
}

/** The lines between two moments (a list in order of time): [from, to). */
export function between(lines: Line[], a: number, b: number): [number, number] {
  const at = (t: number) => {
    let lo = 0;
    let hi = lines.length;
    while (lo < hi) {
      const m = (lo + hi) >> 1;
      if ((lines[m].x ?? -Infinity) < t) lo = m + 1;
      else hi = m;
    }
    return lo;
  };
  return [at(a), at(b)];
}

/** The line closest to a moment, for the list under a finger on the chart. */
export function nearestLine<T extends Line>(lines: T[], t: number): T | null {
  let best: T | null = null;
  for (const l of lines) if (l.x != null && !l.gap && (!best || Math.abs(l.x - t) < Math.abs(best.x! - t))) best = l;
  return best;
}

/** What a rule says a line must have to start its phase, as a test for rows (a Python regex this browser can't read: no). */
export function startsPhase(rules: { match: string; pattern: string }[]): (text: string) => boolean {
  const tests = rules.flatMap((r) => {
    if (!r.pattern) return [];
    if (r.match !== 'regex') return [(t: string) => t.includes(r.pattern)];
    try {
      const re = new RegExp(r.pattern.replace(/^\(\?[aimsux]+\)/, '').replace(/\(\?P</g, '(?<'), /^\(\?[amsux]*i/.test(r.pattern) ? 'i' : '');
      return [(t: string) => re.test(t)];
    } catch {
      return [];
    }
  });
  return (t) => tests.some((f) => f(t));
}
