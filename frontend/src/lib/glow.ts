// The glow around the current line, and its colour: lighter as the current rises (darker in the light theme).
// The glow is a few wide, faint strokes behind the sharp line. They follow a simplified outline: a wide stroke along
// every point of a noisy line takes several times as long as the line itself, and Live redraws many times a second.
// No canvas blur either, for the same reason.

import type uPlot from 'uplot';

/** Width (CSS px) and opacity of each stroke, widest first. Together they stay faint enough to read a small step in. */
export const GLOW: readonly (readonly [width: number, alpha: number])[] = [[13, 0.06], [8, 0.1], [4.5, 0.14]];
/** The outline takes at most the lowest and the highest point per this many CSS px, … */
export const STEP = 3;
/** … and leaves out changes smaller than this (CSS px): they stay under the narrowest stroke. */
export const TOLERANCE = 2;
/** Opacity of the fill under the line, at the top of the chart; it fades out towards the bottom. */
export const FILL = 0.2;

/** The line's colours, as hex: at LOW_A and below, halfway, and at HIGH_A and above. */
export type Ramp = readonly [low: string, mid: string, high: string];
/** From just under a sleeping board to a radio that sends: fixed, so a colour means the same current on every chart. */
export const LOW_A = 3e-6;
export const HIGH_A = 0.2;
const MID = 0.55;

const rgb = (hex: string) => [1, 3, 5].map((i) => parseInt(hex.slice(i, i + 2), 16));

/** `hex` with an opacity, as a colour a canvas takes. */
export const fade = (hex: string, alpha: number) => `rgba(${rgb(hex).join(', ')}, ${alpha})`;

function mix(a: string, b: string, t: number): string {
  const [p, q] = [rgb(a), rgb(b)];
  return `rgb(${p.map((v, i) => Math.round(v + (q[i] - v) * t)).join(', ')})`;
}

/** The line's colour at a current: even steps per decade, so sleep and radio differ on a linear scale too. */
export function rampColor(amps: number, [low, mid, high]: Ramp): string {
  const span = Math.log10(HIGH_A / LOW_A);
  const t = amps > LOW_A ? Math.min(1, Math.log10(amps / LOW_A) / span) : 0;
  return t < MID ? mix(low, mid, t / MID) : mix(mid, high, (t - MID) / (1 - MID));
}

/** Colour stops from the top (0) to the bottom (1) of a chart; `ampsAt` gives the current at such a fraction. */
export function rampStops(ampsAt: (f: number) => number, ramp: Ramp, n = 16): [number, string][] {
  return Array.from({ length: n + 1 }, (_, i) => [i / n, rampColor(ampsAt(i / n), ramp)]);
}

type Box = { left: number; top: number; width: number; height: number };

/** The line's colour over the plot area. */
export function rampStroke(ctx: CanvasRenderingContext2D, box: Box, ampsAt: (f: number) => number, ramp: Ramp): CanvasGradient {
  const g = ctx.createLinearGradient(0, box.top, 0, box.top + box.height);
  for (const [f, c] of rampStops(ampsAt, ramp)) g.addColorStop(f, c);
  return g;
}

/** The fill under the line over the plot area. */
export function fadeFill(ctx: CanvasRenderingContext2D, box: Box, color: string): CanvasGradient {
  const g = ctx.createLinearGradient(0, box.top, 0, box.top + box.height);
  g.addColorStop(0, fade(color, FILL));
  g.addColorStop(1, fade(color, 0));
  return g;
}

export type Point = readonly [x: number, y: number];

/** The line with less detail, one list of points per stretch without a gap. `at` gives a point in canvas px, null in a
 *  gap, or undefined where this line has no point (Compare joins two lines). The columns count from `origin`, the
 *  place of time 0, so a scrolling chart takes the same points again on every redraw. */
export function outline(i0: number, i1: number, at: (i: number) => Point | null | undefined, step: number, tolerance: number, origin = 0): Point[][] {
  const out: Point[][] = [];
  let run: Point[] = [];
  /** The column so far: its lowest and highest point, and the last one. */
  let col: { k: number; min: Point; max: Point } | null = null;
  let last: Point | null = null;
  /** The end of a level piece that isn't in the run yet. */
  let level: Point | null = null;

  const add = (p: Point) => {
    const prev = run[run.length - 1];
    if (prev && Math.abs(p[1] - prev[1]) <= tolerance) level = [p[0], prev[1]];
    else {
      if (level) run.push(level);
      level = null;
      run.push(p);
    }
  };
  const endColumn = () => {
    if (!col) return;
    const { min, max } = col;
    if (max[1] - min[1] <= 2 * tolerance) add([(min[0] + max[0]) / 2, (min[1] + max[1]) / 2]);
    else for (const p of min[0] <= max[0] ? [min, max] : [max, min]) add(p);
    col = null;
  };
  const endRun = () => {
    endColumn();
    if (last && run.length) run.push([last[0], level ? run[run.length - 1][1] : last[1]]);
    if (run.length) out.push(run);
    run = [];
    level = last = null;
  };

  for (let i = i0; i <= i1; i++) {
    const p = at(i);
    if (p === undefined) continue;
    if (p === null) {
      endRun();
      continue;
    }
    if (!last) run.push(p); // a stretch starts exactly where the line starts
    const k = Math.floor((p[0] - origin) / step);
    if (!col || col.k !== k) {
      endColumn();
      col = { k, min: p, max: p };
    } else if (p[1] < col.min[1]) col.min = p;
    else if (p[1] > col.max[1]) col.max = p;
    last = p;
  }
  endRun();
  return out;
}

/** Draw the glow of a line, and the fill under it if given, behind everything that is on the canvas already. */
export function drawGlow(ctx: CanvasRenderingContext2D, box: Box, dpr: number, runs: Point[][], stroke: string | CanvasGradient, fill?: CanvasGradient) {
  if (!runs.length) return;
  const trace = (close: boolean) => {
    ctx.beginPath();
    for (const run of runs) {
      run.forEach(([x, y], i) => (i ? ctx.lineTo(x, y) : ctx.moveTo(x, y)));
      if (!close) continue;
      ctx.lineTo(run[run.length - 1][0], box.top + box.height);
      ctx.lineTo(run[0][0], box.top + box.height);
      ctx.closePath();
    }
  };
  ctx.save();
  ctx.beginPath();
  ctx.rect(box.left, box.top, box.width, box.height);
  ctx.clip();
  ctx.globalCompositeOperation = 'destination-over';
  if (fill) {
    trace(true);
    ctx.fillStyle = fill;
    ctx.fill();
  }
  trace(false);
  ctx.setLineDash([]);
  ctx.lineJoin = 'round';
  ctx.strokeStyle = stroke;
  for (const [width, alpha] of GLOW) {
    ctx.lineWidth = width * dpr;
    ctx.globalAlpha = alpha;
    ctx.stroke();
  }
  ctx.restore();
}

/** The outline of one line of a chart, as far as it is in view. */
export function seriesOutline(u: uPlot, series: number, dpr: number): Point[][] {
  const xs = u.data[0];
  const ys = u.data[series];
  const [i0, i1] = u.series[0].idxs ?? [0, xs.length - 1];
  const at = (i: number): Point | null | undefined => {
    const y = ys[i];
    return y == null ? y : [u.valToPos(xs[i], 'x', true), u.valToPos(y, 'y', true)];
  };
  // one point further on both sides: the line runs on past the edges
  return outline(Math.max(0, i0 - 1), Math.min(xs.length - 1, i1 + 1), at, STEP * dpr, TOLERANCE * dpr, u.valToPos(0, 'x', true));
}
