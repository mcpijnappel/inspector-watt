<script lang="ts">
  // Current over time with uPlot: glowing mean line (lib/glow.ts) + min/max band, optional log scale,
  // log lines as thin marks from the line down, and a cursor with a small label.
  //
  // Smooth mode (Live while following, lib/smooth.ts): the right edge follows the clock instead of the newest data.
  // The chart is redrawn when data arrives, a little wider than shown, and slid along between updates with a CSS
  // transform. The axes and the grid stay still: they're copied onto a canvas underneath, and the plot area slides in a
  // clipped box above it. Everything drawn in the plot (trace, markers, gaps, bands, highlights, cursor) slides with it.
  import uPlot from 'uplot';
  import 'uplot/dist/uPlot.min.css';
  import { untrack } from 'svelte';
  import { fmtAmpsAxis, fmtRel } from '../lib/format';
  import { theme } from '../lib/theme.svelte';
  import type { ChartBand, ChartCursor, ChartMark } from '../lib/types';
  import { hatch } from '../lib/hatch';
  import type { ChartScale } from '../lib/lanes';
  import type { LensColors, LensView } from '../lib/lens';
  import Magnifier, { type Lens } from './Magnifier.svelte';
  import type { GapSpan } from '../lib/loggaps';
  import type { Range } from '../lib/live.svelte';
  import { drawGlow, fadeFill, rampStroke, seriesOutline, type Ramp } from '../lib/glow';
  import { AHEAD_S, LAG_S, slidePx, smoothRange, StreamClock } from '../lib/smooth';

  type Props = {
    x: number[];
    mn: (number | null)[];
    mx: (number | null)[];
    avg: (number | null)[];
    version: number;
    log?: boolean;
    /** Log lines to mark (lib/logrows.ts picks them when they have rows under the chart). */
    markers?: ChartMark[];
    /** Room for the value axis (px): wider when the log's rows have their names there. */
    gutter?: number;
    /** Where lines of the log were lost: hatching along the top. */
    gaps?: GapSpan[];
    /** Times of something that went wrong (unexpected resets): a red line over the full height. */
    alerts?: number[];
    cursor?: ChartCursor;
    showBand?: boolean;
    showAvg?: boolean;
    /** Draw the line along the peaks instead of the average (a whole session, where the average hides the wakes). */
    peaks?: boolean;
    selection?: Range | null;
    bands?: ChartBand[];
    /** bands: light wash + bottom strip · lines: thin line at each phase start + thin strip · ticks: only the lines */
    bandStyle?: 'bands' | 'lines' | 'ticks';
    /** Things done to the board (a firmware flash): a wash in the flash colour with a line and a label at the start. */
    highlights?: { a: number; b: number; label?: string }[];
    onselect?: (r: Range) => void;
    endLabel?: string;
    height?: number;
    xLabel?: (v: number, latest: number) => string;
    label?: string;
    /** Called when the x scale or the plot area changes (chip lanes under the chart line up with it). */
    onscale?: (s: ChartScale) => void;
    /** Follow the clock and slide smoothly between updates, showing this many seconds (Live while following); 0 draws as before. */
    smooth?: number;
    /** Smooth mode: stop sliding for now (the magnifier is on it). The page gives it the same data meanwhile. */
    hold?: boolean;
    /** The magnifying glass; null: none. */
    lens?: Lens | null;
  };

  let { x, mn, mx, avg, version, log = true, markers = [], gutter = 72, gaps = [], alerts = [], cursor = null, showBand = true, showAvg = true, peaks = false, selection = null, bands = [], bandStyle = 'bands', highlights = [], onselect, endLabel = 'now', height = 360, xLabel, label = 'Current over time', onscale, smooth = 0, hold = false, lens = null }: Props = $props();

  let host: HTMLDivElement;
  let root = $state<HTMLDivElement>();
  let glass = $state<Magnifier>();
  let look: LensColors;
  let plot: uPlot | null = null;
  let cursorLeft = $state<number | null>(null);
  /** The cursor's distance from the right edge when it's in the right half: its tooltip then goes to its left. */
  let cursorRight = $state<number | null>(null);
  let tipEl = $state<HTMLDivElement>();
  const FLOOR = 1e-8; // log scale can't show 0

  // smooth mode ------------------------------------------------------------------------------------------------
  const clock = new StreamClock();
  /** The last smooth draw: its right edge and range (s), seconds per device pixel, and the pixels shown / drawn. */
  let sm: { edge: number; min: number; max: number; pxS: number; visPx: number; totalPx: number } | null = null;
  /** CSS pixels drawn past the right edge (smooth mode). */
  let ahead = 0;
  /** Device pixels the drawn chart is slid to the left. */
  let slide = 0;
  let still: HTMLCanvasElement | null = null;
  let clip: HTMLDivElement | null = null;
  let raf = 0;
  /** The moment at the right edge in the last frame (s): where a chart that holds still stays. */
  let edgeNow: number | null = null;
  let layoutKey = '';
  /** Plot width shown (device px): in smooth mode the part drawn past the right edge is hidden. */
  const shownW = (u: uPlot) => (sm ? sm.visPx : u.bbox.width);

  const css = (name: string) => getComputedStyle(document.documentElement).getPropertyValue(name).trim();
  const latest = () => (x.length ? x[x.length - 1] : 0);
  /** The moment the time axis counts back from: the newest sample, or in smooth mode the right edge. */
  const endOf = () => (sm ? sm.edge : latest());
  const clamp = (a: (number | null)[]) => (log ? a.map((v) => (v == null ? null : Math.max(v, FLOOR))) : a);
  const data = () => [x, clamp(mx), clamp(mn), clamp(avg)] as uPlot.AlignedData;

  // Phase bands: a light wash behind the data plus a solid strip along the bottom edge.
  function drawBands(u: uPlot) {
    if (!bands.length) return;
    const ctx = u.ctx;
    const dpr = devicePixelRatio || 1;
    const { top, left, width, height: h } = u.bbox;
    ctx.save();
    const stripH = (bandStyle === 'bands' ? 5 : 3) * dpr;
    let lastLine = -Infinity;
    for (const b of bands) {
      const start = u.valToPos(b.a, 'x', true);
      const x0 = Math.max(left, start);
      const x1 = Math.min(left + width, u.valToPos(b.b, 'x', true));
      if (x1 <= x0) continue;
      ctx.fillStyle = b.color;
      if (bandStyle === 'bands') {
        ctx.globalAlpha = 0.1;
        ctx.fillRect(x0, top, x1 - x0, h);
      } else if (start >= left && start - lastLine >= 3 * dpr) {
        // one thin line per phase start; skipped where lines would sit on top of each other
        ctx.globalAlpha = 0.7;
        ctx.fillRect(Math.round(start), top, Math.max(1, dpr), h);
        lastLine = start;
      }
      if (bandStyle === 'ticks') continue;
      ctx.globalAlpha = 0.9;
      ctx.fillRect(x0, top + h - stripH, Math.max(x1 - x0, 1), stripH);
    }
    ctx.restore();
  }

  function drawHighlights(u: uPlot) {
    if (!highlights.length) return;
    const ctx = u.ctx;
    const dpr = devicePixelRatio || 1;
    const { top, left, width, height: h } = u.bbox;
    ctx.save();
    for (const hl of highlights) {
      const start = u.valToPos(hl.a, 'x', true);
      const x0 = Math.max(left, start);
      const x1 = Math.min(left + width, Math.max(u.valToPos(hl.b, 'x', true), start + 3 * dpr));
      if (x1 <= x0) continue;
      ctx.fillStyle = css('--firmware-bg');
      ctx.fillRect(x0, top, x1 - x0, h);
      if (start < left) continue;
      ctx.fillStyle = css('--firmware');
      ctx.fillRect(Math.round(start), top, Math.max(1, 1.5 * dpr), h);
      if (hl.label) {
        ctx.font = `600 ${11 * dpr}px ${css('--font') || 'sans-serif'}`;
        ctx.textBaseline = 'top';
        const tw = ctx.measureText(hl.label).width;
        ctx.fillText(hl.label, Math.min(start + 5 * dpr, left + shownW(u) - tw - 2 * dpr), top + 4 * dpr);
      }
    }
    ctx.restore();
  }

  /** Where the line is at a moment (device px); the bottom when there's no data. */
  function lineY(u: uPlot, t: number): number {
    const bottom = u.bbox.top + u.bbox.height;
    const i = u.valToIdx(t);
    const v = (lineAt() === 3 ? avg : mx)[i] ?? mx[i];
    return v == null ? bottom - 12 * (devicePixelRatio || 1) : Math.min(bottom, Math.max(u.bbox.top, u.valToPos(log ? Math.max(v, FLOOR) : v, 'y', true)));
  }

  /** Log lines: thin and grey, from the current down, behind the line; only the selected one is blue. When they'd turn
   *  into a grey field they're short marks along the bottom. */
  function drawMarks(u: uPlot) {
    if (!markers.length && !cursor) return;
    const ctx = u.ctx;
    const dpr = devicePixelRatio || 1;
    const { top, left, width, height: h } = u.bbox;
    const at = new Map<number, ChartMark>();
    for (const m of markers) {
      const px = Math.round(u.valToPos(m.x, 'x', true));
      if (px < left || px > left + width) continue;
      const was = at.get(px);
      if (was == null || (was.tone !== 'E' && m.tone)) at.set(px, m);
    }
    const short = at.size > width / dpr / 8;
    ctx.save();
    for (const [px, { x: t, tone }] of at) {
      ctx.fillStyle = css(tone === 'E' ? '--rec' : tone === 'W' ? '--warn' : '--faint');
      ctx.globalAlpha = tone ? 0.8 : 0.45;
      const y = short ? top + h - 10 * dpr : lineY(u, t);
      ctx.fillRect(px, y, Math.max(1, Math.round(dpr)), top + h - y);
    }
    if (cursor) {
      const px = Math.round(u.valToPos(cursor.x, 'x', true));
      if (px >= left && px <= left + width) {
        const w = Math.round(2 * dpr);
        const y = lineY(u, cursor.x);
        ctx.globalAlpha = 1;
        ctx.fillStyle = css('--accent');
        ctx.fillRect(px - Math.floor(w / 2), y, w, top + h - y);
      }
    }
    ctx.restore();
  }

  let lastScale = '';
  function tellScale(u: uPlot) {
    if (!onscale) return;
    const dpr = devicePixelRatio || 1;
    const shift = sm ? slide * sm.pxS : 0;
    const s = sm
      ? { min: sm.min + shift, max: sm.edge + shift, left: u.bbox.left / dpr, width: sm.visPx / dpr, bottom: (u.bbox.top + u.bbox.height) / dpr }
      : { min: u.scales.x.min ?? 0, max: u.scales.x.max ?? 1, left: u.bbox.left / dpr, width: u.bbox.width / dpr, bottom: (u.bbox.top + u.bbox.height) / dpr };
    const key = `${s.min}|${s.max}|${s.left}|${s.width}|${s.bottom}`;
    if (key !== lastScale) {
      lastScale = key;
      onscale(s);
    }
  }

  function drawOverlay(u: uPlot) {
    tellScale(u);
    const ctx = u.ctx;
    const dpr = devicePixelRatio || 1;
    const { top, left, width, height: h } = u.bbox;
    ctx.save();
    for (const g of gaps) {
      const a = Math.max(left, u.valToPos(g.a, 'x', true));
      const b = Math.min(left + width, Math.max(u.valToPos(g.b, 'x', true), a + 3 * dpr));
      if (b > a) hatch(ctx, a, top, b - a, 9 * dpr, css('--rec'), dpr);
    }
    ctx.strokeStyle = css('--rec');
    ctx.lineWidth = 1.5 * dpr;
    for (const m of alerts) {
      const px = u.valToPos(m, 'x', true);
      if (px < left || px > left + width) continue;
      ctx.beginPath();
      ctx.moveTo(px, top);
      ctx.lineTo(px, top + h);
      ctx.stroke();
    }
    ctx.lineWidth = dpr;
    let pos: number | null = null;
    if (cursor) {
      const px = u.valToPos(cursor.x, 'x', true);
      if (px >= left && px <= left + shownW(u)) {
        pos = px / dpr;
      }
    }
    ctx.restore();
    glass?.refresh();
    cursorLeft = pos;
    cursorRight = pos != null && pos > host.clientWidth / 2 ? host.clientWidth - pos : null;
    // Keep the selection box attached to its time range when the data or zoom changes.
    if (selection) {
      const l = u.valToPos(selection.a, 'x');
      const r = u.valToPos(selection.b, 'x');
      u.setSelect({ left: Math.max(0, l), width: Math.max(0, Math.min(u.bbox.width / dpr, r) - Math.max(0, l)), top: 0, height: u.bbox.height / dpr }, false);
    } else if (u.select.width > 0 && !(u.cursor.drag as { _x?: boolean })._x) {
      // (not the one that's being dragged now: Live redraws in the middle of it)
      u.setSelect({ left: 0, width: 0, top: 0, height: 0 }, false);
    }
  }

  // Log axis: one line and label per decade (1 µA, 10 µA, ...), not uPlot's 1..9 per decade.
  // uPlot rounds tick values before formatting (1e-4 would become 0), so labels come from this list.
  let decadeTicks: number[] = [];
  function decades(u: uPlot, _i: number, min: number, max: number): number[] {
    let out: number[] = [];
    for (let k = Math.ceil(Math.log10(min) - 1e-9); 10 ** k <= max * (1 + 1e-9); k++) out.push(10 ** k);
    // Low charts: label every 2nd/3rd decade so the labels don't overlap.
    const maxTicks = Math.max(2, Math.floor(u.bbox.height / (devicePixelRatio || 1) / 22));
    const every = Math.ceil(out.length / maxTicks);
    if (every > 1) out = out.filter((_, i) => (out.length - 1 - i) % every === 0);
    decadeTicks = out;
    return out;
  }

  // Time axis relative to the newest sample: ticks at round steps back from "now".
  const STEPS = [1e-5, 2e-5, 5e-5, 1e-4, 2e-4, 5e-4, 1e-3, 2e-3, 5e-3, 0.01, 0.02, 0.05, 0.1, 0.2, 0.5, 1, 2, 5, 10, 15, 20, 30, 60, 120, 300, 600, 900, 1800, 3600, 7200, 10800, 21600, 43200, 86400];
  function relativeSplits(u: uPlot, _i: number, min: number, max: number): number[] {
    const end = endOf();
    // smooth: ticks only where the chart is shown, at round times back from its right edge (they stay still)
    if (sm) [min, max] = [sm.edge - smooth, sm.edge];
    const maxTicks = Math.max(2, Math.floor(shownW(u) / (devicePixelRatio || 1) / 80));
    const step = STEPS.find((s) => (max - min) / s <= maxTicks) ?? 3600;
    const out: number[] = [];
    for (let t = end; t >= min - 1e-9 && out.length < 200; t -= step) if (t <= max + 1e-9) out.push(t);
    return out.reverse();
  }

  // Absolute time axis (xLabel given): ticks at round multiples of a step.
  function absoluteSplits(u: uPlot, _i: number, min: number, max: number): number[] {
    const maxTicks = Math.max(2, Math.floor(u.bbox.width / (devicePixelRatio || 1) / 90));
    const step = STEPS.find((s) => (max - min) / s <= maxTicks) ?? 86400;
    const out: number[] = [];
    for (let t = Math.ceil(min / step - 1e-9) * step; t <= max + 1e-9 && out.length < 200; t += step) out.push(t);
    return out;
  }

  /** What the magnifying glass sees: the part that's shown, as it is on the screen now. */
  function lensView(): LensView | null {
    const u = plot;
    if (!u || !x.length) return null;
    const dpr = devicePixelRatio || 1;
    const shift = sm ? slide * sm.pxS : 0;
    const [min, max] = sm ? [sm.min + shift, sm.edge + shift] : [u.scales.x.min ?? 0, u.scales.x.max ?? 1];
    const [left, top, width] = [u.bbox.left / dpr, u.bbox.top / dpr, shownW(u) / dpr];
    const at = (px: number) => min + (px / width) * (max - min);
    return {
      x, mn, mx, avg, min, max, left, top, width,
      height: u.bbox.height / dpr,
      outer: { width: host.clientWidth, height },
      yOf: (a) => top + u.valToPos(log ? Math.max(a, FLOOR) : a, 'y'),
      ampsAt: (y) => u.posToVal(y - top, 'y'),
      selection: u.select.width > 0 ? { a: at(u.select.left), b: at(u.select.left + u.select.width) } : null,
      cursor: cursor?.x ?? null,
      band: showBand,
      line: lineAt() != null,
      colors: look,
    };
  }

  /** The glowing line: the average, or the peaks (series 1). Null when the average is switched off. */
  const lineAt = () => (peaks ? 1 : showAvg ? 3 : null);

  function build() {
    destroy();
    sm = null;
    ahead = smooth > 0 ? Math.ceil((AHEAD_S / smooth) * (host.clientWidth || 600)) + 2 : 0;
    const grid = css('--grid');
    const faint = css('--faint');
    const font = `11px ${css('--mono') || 'monospace'}`;
    const axis = { stroke: faint, font, grid: { stroke: grid, width: 1 }, ticks: { stroke: grid, width: 1 } };
    const at = lineAt();
    const current = css('--current');
    const ramp: Ramp = [css('--current-low'), current, css('--current-high')];
    look = { text: css('--text'), bg: css('--bg'), panel: css('--panel'), line: css('--line'), accent: css('--accent'), selection: css('--sel'), current, ramp };
    const stroke = (u: uPlot) => rampStroke(u.ctx, u.bbox, (f) => u.posToVal(f * u.bbox.height, 'y', true), ramp);
    const none = { stroke: 'transparent', points: { show: false } };
    const line = (width: number) => ({ stroke, width, points: { show: false } });
    const opts: uPlot.Options = {
      width: (host.clientWidth || 600) + ahead,
      height,
      legend: { show: false },
      cursor: { show: true, x: true, y: false, points: { show: false }, drag: { x: true, y: false, setScale: false } },
      // Explicit ranges: with no data yet uPlot gets null min/max, which its log scale can't handle.
      scales: {
        x: { time: false, range: (_u, min, max) => (sm ? [sm.min, sm.max] : min == null || max == null || min === max ? [min ?? 0, (max ?? 0) + 1] : [min, max]) },
        y: log
          ? { distr: 3, log: 10, range: (_u, min, max) => (min == null || max == null ? [1e-6, 1e-1] : uPlot.rangeLog(Math.max(min, FLOOR), Math.max(max, FLOOR * 10), 10, true)) }
          : { range: (_u, _min, max) => [0, (max || 1e-3) * 1.1] },
      },
      series: [
        {},
        at === 1 ? line(1) : none,
        none,
        at === 3 ? line(1.5) : none,
      ],
      bands: showBand ? [{ series: [1, 2], fill: css('--current-band') }] : [],
      axes: [
        {
          ...axis,
          splits: xLabel ? absoluteSplits : relativeSplits,
          values: (_u, splits) => splits.map((v) => (xLabel ? xLabel(v, latest()) : fmtRel(v - endOf(), endLabel))),
        },
        {
          ...axis,
          size: gutter,
          ...(log ? { splits: decades } : {}),
          values: (_u, splits) => (log && decadeTicks.length === splits.length ? decadeTicks : splits).map((v) => fmtAmpsAxis(v)),
        },
      ],
      hooks: {
        // smooth: the axes and grid are copied to the still canvas before the bands go on (they slide)
        ...(smooth > 0 ? { drawAxes: [copyStill, drawBands, drawHighlights, drawMarks] } : { drawClear: [drawBands, drawHighlights], drawAxes: [drawMarks] }),
        drawSeries: [
          (u, i) => {
            if (i !== 3 || at == null) return; // the glow goes behind the lines and the band, once they're all drawn
            const dpr = devicePixelRatio || 1;
            drawGlow(u.ctx, u.bbox, dpr, seriesOutline(u, at, dpr), stroke(u), fadeFill(u.ctx, u.bbox, current));
          },
        ],
        draw: [drawOverlay],
        setSelect: [
          (u) => {
            if (u.select.width < 3 || !onselect) return;
            let a = u.posToVal(u.select.left, 'x');
            let b = u.posToVal(u.select.left + u.select.width, 'x');
            if (sm) {
              // the drawing under the mouse has slid on since it was drawn
              const shift = slide * sm.pxS;
              a += shift;
              b = Math.min(b + shift, sm.edge + shift);
            }
            if (!selection || Math.abs(selection.a - a) > 1e-9 || Math.abs(selection.b - b) > 1e-9) onselect({ a, b });
          },
        ],
      },
    };
    plot = new uPlot(opts, data(), host);
    if (smooth > 0) {
      // the still canvas (axes, grid) underneath; the plot canvas slides in a box clipped to the plot area
      const can = plot.ctx.canvas;
      const wrap = can.parentElement!;
      still = document.createElement('canvas');
      clip = document.createElement('div');
      for (const el of [still, clip]) Object.assign(el.style, { position: 'absolute', left: '0', top: '0', pointerEvents: 'none' });
      clip.style.overflow = 'hidden';
      Object.assign(can.style, { position: 'absolute', willChange: 'transform' });
      wrap.prepend(still);
      wrap.insertBefore(clip, can);
      clip.appendChild(can);
      layoutKey = '';
      if (x.length) clock.update(x[x.length - 1], performance.now());
      smoothRedraw();
      const frame = () => {
        raf = requestAnimationFrame(frame);
        if (hold) return;
        const now = sm && clock.at(performance.now());
        if (now != null && sm) setSlide(slidePx((edgeNow = now - LAG_S), sm.edge, sm.pxS));
      };
      raf = requestAnimationFrame(frame);
    }
  }

  function destroy() {
    cancelAnimationFrame(raf);
    plot?.destroy();
    plot = null;
    still = clip = null;
    slide = 0;
    if (tipEl) tipEl.style.transform = tipEl.style.visibility = '';
  }

  /** Smooth mode: redraw with the right edge at the clock's "now − lag" (on new data, a resize, a tab coming back). */
  function smoothRedraw() {
    if (!plot || !(smooth > 0)) return;
    const dpr = devicePixelRatio || 1;
    const now = clock.at(performance.now());
    const totalPx = plot.bbox.width;
    const visPx = Math.max(1, totalPx - Math.round(ahead * dpr));
    // holding still: where it was, as long as that's in the data (after a pause it starts again somewhere else)
    const kept = hold && edgeNow != null && x.length > 0 && edgeNow > x[0] && edgeNow < latest() + 1 ? edgeNow : null;
    const right = kept ?? (now != null ? now - LAG_S : latest());
    edgeNow = right;
    const r = smoothRange(right, smooth, visPx, totalPx);
    sm = { ...r, visPx, totalPx };
    setSlide(now != null ? slidePx(right, r.edge, r.pxS) : 0);
    plot.setData(data());
  }

  /** Slide what was drawn to the left by `px` device pixels (with the cursor's label). */
  function setSlide(px: number) {
    if (px === slide) return;
    slide = px;
    if (plot) {
      plot.ctx.canvas.style.transform = px ? `translate3d(${-px / (devicePixelRatio || 1)}px,0,0)` : '';
      tellScale(plot);
    }
    slideTip();
  }

  /** The cursor's label slides with the drawing. */
  function slideTip() {
    if (!tipEl) return;
    const dpr = devicePixelRatio || 1;
    tipEl.style.transform = slide ? `translateX(${-slide / dpr}px)` : '';
    // slid past the left edge of the plot: hidden until the next redraw drops the cursor
    tipEl.style.visibility = plot && cursorLeft != null && cursorLeft - slide / dpr < plot.bbox.left / dpr ? 'hidden' : '';
  }
  $effect(() => {
    void tipEl;
    void cursorLeft;
    untrack(slideTip);
  });

  /** Smooth mode, before the bands and the data are drawn: the axes and the grid go on the still canvas. */
  function copyStill(u: uPlot) {
    if (!still || !clip || !sm) return;
    const dpr = devicePixelRatio || 1;
    const can = u.ctx.canvas;
    const { left, top, height: h } = u.bbox;
    const visPx = sm.visPx;
    const sw = Math.min(can.width, Math.round((host.clientWidth || 600) * dpr));
    const key = `${sw}|${can.width}|${can.height}|${left}|${top}|${visPx}|${h}|${dpr}`;
    if (key !== layoutKey) {
      layoutKey = key;
      if (still.width !== sw) still.width = sw;
      if (still.height !== can.height) still.height = can.height;
      Object.assign(still.style, { width: `${sw / dpr}px`, height: `${can.height / dpr}px` });
      Object.assign(clip.style, { left: `${left / dpr}px`, top: `${top / dpr}px`, width: `${visPx / dpr}px`, height: `${h / dpr}px` });
      Object.assign(can.style, { left: `${-left / dpr}px`, top: `${-top / dpr}px`, width: `${u.width}px`, height: `${u.height}px` });
    }
    const g = still.getContext('2d')!;
    g.clearRect(0, 0, still.width, still.height);
    g.drawImage(can, 0, 0, sw, can.height, 0, 0, sw, can.height);
    g.clearRect(left + visPx, top, sw, h); // the grid drawn past the right edge
    u.ctx.clearRect(left, top, u.bbox.width, h); // the sliding canvas keeps only what's drawn from here on
    // the layout moved (a resize, axes settling): draw again with the new width
    if (u.bbox.width !== sm.totalPx) requestAnimationFrame(smoothRedraw);
  }

  // (Re)build when the look changes.
  $effect(() => {
    void theme.resolved;
    void log;
    void height;
    void showBand;
    void showAvg;
    void peaks;
    void smooth;
    void gutter;
    untrack(build);
    return destroy;
  });

  // New data.
  $effect(() => {
    void version;
    untrack(() => {
      glass?.invalidate();
      if (!plot) return;
      if (!(smooth > 0)) return plot.setData(data());
      if (x.length) clock.update(x[x.length - 1], performance.now());
      else clock.reset();
      smoothRedraw();
    });
  });

  // A tab that comes back (its frames were paused): snap to the clock.
  $effect(() => {
    const back = () => {
      if (document.hidden || !(smooth > 0)) return;
      clock.snap();
      smoothRedraw();
    };
    document.addEventListener('visibilitychange', back);
    return () => document.removeEventListener('visibilitychange', back);
  });

  // Cursor, markers or selection changed.
  $effect(() => {
    void cursor;
    void markers;
    void gaps;
    void alerts;
    void selection;
    void bands;
    void bandStyle;
    void highlights;
    untrack(() => plot?.redraw(false));
  });

  $effect(() => {
    const ro = new ResizeObserver(() => {
      if (smooth > 0) ahead = Math.ceil((AHEAD_S / smooth) * (host.clientWidth || 600)) + 2;
      plot?.setSize({ width: host.clientWidth + (smooth > 0 ? ahead : 0), height });
    });
    ro.observe(host);
    return () => ro.disconnect();
  });
</script>

<div class="chart" class:lens={lens != null} role="img" aria-label={label} bind:this={root}>
  <div bind:this={host} class:smooth={smooth > 0}></div>
  {#if cursor && cursorLeft != null}
    <div class="tip" style:left={cursorRight == null ? `${cursorLeft}px` : null} style:right={cursorRight == null ? null : `${cursorRight}px`} bind:this={tipEl}>
      <div class="mono muted small">{cursor.title}</div>
      <div class="mono text">{cursor.text}</div>
    </div>
  {/if}
  {#if lens && root}<Magnifier bind:this={glass} {root} view={lensView} {lens} />{/if}
</div>

<style>
  .chart { position: relative; min-width: 0; }
  /* a finger held on the line gets the magnifier; up and down scrolls the page as ever */
  .lens { touch-action: pan-y pinch-zoom; user-select: none; -webkit-user-select: none; -webkit-touch-callout: none; }
  .smooth { overflow: hidden; } /* the part drawn past the right edge */
  .tip {
    position: absolute; top: 14px; margin: 0 10px; max-width: min(340px, 45%);
    background: var(--raised); border: 1px solid var(--line); border-radius: var(--r-control); padding: 8px 10px;
    box-shadow: var(--shadow); pointer-events: none;
  }
  .small { font-size: var(--fs-small); }
  .text { font-size: var(--fs-small); margin-top: 4px; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
  :global(.chart .u-wrap) { background: transparent; }
</style>
