<script lang="ts" module>
  import type { Line } from '../lib/logrows';

  /** One log to show. lines: in order of time, with its lost stretches among them (lib/loggaps.ts). */
  export type AxisLog = { id: string; label: string; lines: Line[]; main?: boolean };
</script>

<script lang="ts">
  // The log under the current line, on the chart's own time axis (its scale comes from the chart): each line at its own
  // moment, with a thin line up to the current. lib/logrows.ts decides which lines get a row; the rest are ticks on the
  // last one. Zoomed out, lines that say the same share a row with a dot for each time.
  //
  // It stands right after the chart (and the chip lanes) in a box with position: relative, and its thin lines run up
  // behind them. On Live everything slides along with the chart between two layouts.
  import { untrack } from 'svelte';
  import { hatch } from '../lib/hatch';
  import type { ChartScale } from '../lib/lanes';
  import type { Range } from '../lib/live.svelte';
  import { gapText } from '../lib/loggaps';
  import { between, dotsOf, labelAt, logRows, MAX_ROWS, MAX_ROWS_OTHER, placesFor, sameLine, sayOf, type Dot, type Label, type LogRow, type LogRows, type Mode, type Placed } from '../lib/logrows';
  import { place } from '../lib/place';
  import { theme } from '../lib/theme.svelte';
  import type { ChartMark } from '../lib/types';

  type Props = {
    logs: AxisLog[];
    scale: ChartScale | null;
    selected: Line | null;
    onselect: (l: Line) => void;
    oncontext?: (l: Line, e: MouseEvent) => void;
    timeOf: (l: Line) => string;
    /** The chart moves: names stay next to their dots, and a row keeps its place. */
    live?: boolean;
    selection?: Range | null;
    starts?: number[];
    wakes?: { a: number; b: number }[];
    alerts?: number[];
    phase?: (text: string) => boolean;
    empty?: string;
    /** For the chart: the lines it marks, and the room for the names in front of it. */
    marks?: ChartMark[];
    gutter?: number;
  };
  let { logs, scale, selected, onselect, oncontext, timeOf, live = false, selection = null, starts = [], wakes = [], alerts = [], phase, empty = 'No log lines here', marks = $bindable([]), gutter = $bindable(72) }: Props = $props();

  const AXIS = 72;
  const HEAD_H = 24;
  /** A character of the mono font at the log's size (px). */
  const CH = 7.2;
  /** Live lays the rows out again after sliding this far (px). */
  const STEP = 48;
  const coarse = matchMedia('(pointer: coarse)').matches;
  const ROW_H = coarse ? 36 : 24;

  let root = $state<HTMLDivElement>();
  let canvas = $state<HTMLCanvasElement>();
  let w = $state(0);
  /** From the rows up to the bottom of the plot (px): the time axis and the chip lanes. */
  let up = $state(0);
  let open = $state<Record<string, boolean>>({});
  let tip = $state<{ x: number; y: number; dot: Dot; row: LogRow | null } | null>(null);

  // which lines have a row ------------------------------------------------------------------------------------
  const ready = $derived(scale != null && scale.width > 0 && scale.max > scale.min);
  /** What the choice of rows depends on: on Live the lines in view, not every step of the clock, and in a burst of lines
   *  a few times a second. */
  const cut = $derived.by(() => {
    if (!scale) return '';
    if (!live) return `${scale.min}|${scale.max}`;
    const span = scale.max - scale.min;
    const beat = Math.min(0.125, span / 80);
    const end = Math.floor(scale.max / beat + 1e-6) * beat;
    return logs.map((l) => {
      const [i, j] = between(l.lines, end - span, end);
      return `${l.id}-${i}-${j}-${l.lines[j - 1]?.seq}`;
    }).join('|') + `|${span.toPrecision(6)}`;
  });
  const modes = new Map<string, Mode>();
  const sets = $derived.by<{ log: AxisLog; rows: LogRows }[]>(() => {
    void cut;
    const [s, all] = live ? untrack(() => [scale, logs] as const) : [scale, logs];
    if (!ready || !s) return [];
    return all.map((log) => {
      const main = log.main ?? false;
      const rows = logRows(log.lines, {
        a: s.min, b: s.max, limit: main ? MAX_ROWS : MAX_ROWS_OTHER, open: open[log.id], selected, was: live ? modes.get(log.id) : undefined,
        starts, wakes: main ? wakes : [], alerts: main ? alerts : [], phase: main ? phase : undefined,
      });
      modes.set(log.id, rows.mode);
      return { log, rows };
    });
  });
  /** The names stand in front of the chart, as long as one log has shared rows (not on Live: the chart would jump). */
  const named = $derived(!live && sets.some((s) => s.rows.mode === 'shared'));
  $effect(() => {
    gutter = named ? Math.round(Math.min(262, Math.max(160, w * 0.34))) : AXIS;
  });
  $effect(() => {
    marks = sets.flatMap(({ rows }) => (rows.mode === 'shared' ? [] : rows.rows.flatMap((r) => (r.gap ? [] : r.lines.map((l) => ({ x: l.x!, tone: r.tone }))))));
  });

  // where they stand -----------------------------------------------------------------------------------------
  type Item =
    | { kind: 'head'; key: string; y: number; label: string }
    | { kind: 'none'; key: string; y: number; text: string }
    | { kind: 'row'; key: string; y: number; row: LogRow; dots: Dot[]; label: Label | null; text: string; time: string }
    | { kind: 'more'; key: string; y: number; log: AxisLog; n: number; shared: boolean; ticks: Dot[] };
  const pxS = $derived(scale ? (scale.max - scale.min) / Math.max(1, scale.width) : 1);
  const step = $derived(live && scale ? Math.floor(scale.min / pxS / STEP) : 0);
  const plotW = $derived(scale?.width);
  const plotX = $derived(scale?.left);
  /** The scale the rows were laid out for; on Live they slide on from there. */
  const base = $derived.by(() => {
    void [sets, step, plotW, plotX];
    return live ? untrack(() => scale) : scale;
  });
  const shift = $derived.by(() => {
    if (!live || !scale || !base) return 0;
    const dpr = devicePixelRatio || 1;
    return Math.round(((scale.min - base.min) / pxS) * dpr) / dpr;
  });
  const places = new Map<string, Map<string, Placed>>();
  const tallest = new Map<string, number>();
  let tallFor = '';

  const laid = $derived.by<{ items: Item[]; height: number }>(() => {
    const s = base;
    if (!s) return { items: [], height: 0 };
    const px = (t: number) => ((t - s.min) / (s.max - s.min)) * s.width;
    const items: Item[] = [];
    let y = 0;
    const span = (s.max - s.min).toPrecision(6);
    if (span !== tallFor) {
      tallFor = span;
      tallest.clear();
    }
    for (const { log, rows } of sets) {
      if (logs.length > 1) {
        items.push({ kind: 'head', key: `h${log.id}`, y, label: log.label });
        y += HEAD_H;
      }
      const limit = log.main ? MAX_ROWS : MAX_ROWS_OTHER;
      const [kept, more] = live ? [tallest.get(log.id) ?? 0, tallest.has(`m${log.id}`)] : [0, false];
      if (!rows.rows.length && !rows.rest.length) {
        items.push({ kind: 'none', key: `n${log.id}`, y, text: log.main ? empty : 'No lines here' });
        y += (Math.max(1, kept) + (more ? 1 : 0)) * ROW_H;
        continue;
      }
      // on Live a row keeps its place while others come and go
      const inTime = live ? [...rows.rows].sort((p, q) => p.lines[0].x! - q.lines[0].x!) : rows.rows;
      const at = live ? placesFor(inTime.map((r) => ({ id: r.id, key: r.gap ? '' : sayOf(r.lines[0]).key })), places.get(log.id) ?? new Map(), limit) : null;
      if (at) places.set(log.id, at);
      let n = 0;
      rows.rows.forEach((row, i) => {
        const p = at?.get(row.id)?.place ?? i;
        n = Math.max(n, p + 1);
        const dots = row.gap ? row.lines.map((l) => ({ px: Math.max(0, px(l.x!)), lines: [l] })) : dotsOf(row.lines, px, rows.mode === 'shared' ? 12 : 9);
        const last = dots[dots.length - 1];
        const l = last.lines[last.lines.length - 1];
        const count = row.lines.length;
        const text = `${row.mark ? `${row.mark} ` : ''}${row.gap && rows.mode !== 'shared' ? gapText(row.lines[0]).what : row.text}`;
        const time = count > 1 ? `${count}×` : row.gap ? '' : timeOf(l);
        const width = ([...text].length + (time ? time.length + 2 : 0)) * CH + 10;
        const end = row.gap ? Math.min(s.width, px(l.gap!.end)) : last.px;
        items.push({ kind: 'row', key: `${log.id}|${rows.mode}|${row.id}`, y: y + p * ROW_H, row, dots, text, time, label: named && rows.mode === 'shared' ? null : labelAt(end, width, s.width, live ? STEP : 0) });
      });
      if (live) {
        n = Math.max(n, tallest.get(log.id) ?? 0);
        tallest.set(log.id, n);
      }
      y += n * ROW_H;
      const isOpen = !!open[log.id];
      if (rows.rest.length || (isOpen && rows.rows.length > limit)) {
        items.push({ kind: 'more', key: `m${log.id}`, y, log, n: rows.more, shared: rows.mode === 'shared', ticks: dotsOf(rows.rest, px, 2) });
        y += ROW_H;
      } else if (live && tallest.has(`m${log.id}`)) y += ROW_H;
      if (rows.rest.length) tallest.set(`m${log.id}`, 1);
    }
    return { items, height: y };
  });

  // the axis and the lanes between the plot and the rows (the scale is a new one every frame on Live: only its bottom counts)
  const bottom = $derived(scale?.bottom ?? 0);
  $effect(() => {
    const box = root?.parentElement;
    if (!root || !box) return;
    void bottom;
    const look = () => {
      const chart = box.firstElementChild as HTMLElement | null;
      if (root && chart) up = Math.max(0, root.offsetTop - chart.offsetTop - bottom);
    };
    look();
    const ro = new ResizeObserver(look);
    ro.observe(box); // the lanes can come later
    for (const el of box.children) ro.observe(el);
    return () => ro.disconnect();
  });

  // drawing --------------------------------------------------------------------------------------------------
  const EDGE = 7; // dots at the sides aren't cut in half
  const css = (n: string) => getComputedStyle(document.documentElement).getPropertyValue(n).trim();
  const has = (lines: Line[]) => selected != null && lines.some((l) => sameLine(l, selected));

  $effect(() => {
    void theme.resolved;
    const c = canvas;
    const s = base;
    const { items, height } = laid;
    if (!c || !s) return;
    const dpr = devicePixelRatio || 1;
    const [cw, ch] = [Math.round((s.width + 2 * EDGE) * dpr), Math.round((up + height) * dpr)];
    if (c.width !== cw) c.width = cw;
    if (c.height !== ch) c.height = ch;
    const g = c.getContext('2d')!;
    g.setTransform(1, 0, 0, 1, 0, 0);
    g.clearRect(0, 0, cw, ch);
    g.setTransform(dpr, 0, 0, dpr, EDGE * dpr, up * dpr);
    const crisp = (v: number) => Math.round(v * dpr) / dpr;
    const [accent, faint, muted, warn, rec, sel] = ['--accent', '--faint', '--muted', '--warn', '--rec', '--sel'].map(css);
    const colour = (t: LogRow['tone']) => (t === 'E' ? rec : t === 'W' ? warn : null);
    if (selection) {
      const a = Math.max(0, ((selection.a - s.min) / (s.max - s.min)) * s.width);
      const b = Math.min(s.width, ((selection.b - s.min) / (s.max - s.min)) * s.width);
      g.fillStyle = sel;
      if (b > a) g.fillRect(a, -up, b - a, up + height);
    }
    const stem = (px: number, y: number, color: string, alpha: number, width = 1) => {
      g.globalAlpha = alpha;
      g.fillStyle = color;
      g.fillRect(crisp(px) - (width > 1 ? 1 : 0), -up, width, up + y);
      g.globalAlpha = 1;
    };
    if (named) {
      g.fillStyle = css('--grid');
      for (const it of items) if (it.kind === 'row' && !it.label) g.fillRect(-EDGE, it.y, s.width + 2 * EDGE, 1);
    }
    for (const it of items) {
      if (it.kind !== 'row' || it.row.gap) continue;
      const mid = it.y + ROW_H / 2;
      const shared = it.key.includes('|shared|');
      for (const d of it.dots) {
        if (has(d.lines)) stem(((selected!.x! - s.min) / (s.max - s.min)) * s.width, mid, accent, 1, 2);
        else if (!shared) stem(d.px, mid, colour(it.row.tone) ?? faint, it.row.tone ? 0.8 : 0.45);
      }
    }
    for (const it of items) {
      const mid = it.y + ROW_H / 2;
      if (it.kind === 'more') {
        g.fillStyle = muted;
        for (const t of it.ticks) g.fillRect(crisp(t.px), mid - 6, 1.5, 12);
      } else if (it.kind === 'row' && it.row.gap) {
        for (const l of it.row.lines) {
          const a = Math.max(0, ((l.x! - s.min) / (s.max - s.min)) * s.width);
          const b = Math.min(s.width, Math.max(a + 4, ((l.gap!.end - s.min) / (s.max - s.min)) * s.width));
          hatch(g, a, mid - 7, b - a, 14, rec, 1, 0.8);
        }
      } else if (it.kind === 'row') {
        const c1 = colour(it.row.tone);
        g.strokeStyle = faint;
        g.lineWidth = 1;
        g.setLineDash([2, 2]);
        for (const t of it.row.missing) {
          const px = ((t - s.min) / (s.max - s.min)) * s.width;
          if (it.dots.some((d) => Math.abs(d.px - px) < 8)) continue; // too close together to tell them apart
          g.beginPath();
          g.arc(px, mid, 4, 0, 7);
          g.stroke();
        }
        g.setLineDash([]);
        for (const d of it.dots) {
          const on = has(d.lines);
          g.fillStyle = on ? accent : (c1 ?? muted);
          g.beginPath();
          if (c1 && !on && it.key.includes('|shared|')) {
            g.moveTo(d.px, mid - 5.5);
            g.lineTo(d.px + 5.5, mid + 4.5);
            g.lineTo(d.px - 5.5, mid + 4.5);
          } else g.arc(d.px, mid, on ? 5 : 3.5, 0, 7);
          g.fill();
        }
      }
    }
  });

  // pointing and the keyboard --------------------------------------------------------------------------------
  function hit(e: MouseEvent): { dot: Dot; row: LogRow | null; y: number } | null {
    if (!root || !base) return null;
    const q = root.getBoundingClientRect();
    const x = e.clientX - q.left - base.left + shift;
    const y = e.clientY - q.top;
    const it = laid.items.find((i) => y >= i.y && y < i.y + ROW_H && i.kind !== 'head');
    if (!it || it.kind === 'head' || it.kind === 'none') return null;
    let best: Dot | null = null;
    let near = coarse ? 22 : 9;
    for (const d of it.kind === 'row' ? it.dots : it.ticks) {
      const far = Math.abs(d.px - x);
      if (far < near) [best, near] = [d, far];
    }
    return best && { dot: best, row: it.kind === 'row' ? it.row : null, y: q.top + it.y };
  }
  function move(e: PointerEvent) {
    const h = e.pointerType === 'mouse' && !(e.target as Element).closest('button') ? hit(e) : null;
    tip = h && { x: e.clientX + 12, y: e.clientY + 14, dot: h.dot, row: h.row };
  }
  function click(e: MouseEvent) {
    if ((e.target as Element).closest('button')) return;
    const h = hit(e);
    if (h) onselect(h.dot.lines.find((l) => sameLine(l, selected)) ?? h.dot.lines[0]);
  }
  function menu(e: MouseEvent) {
    if (!oncontext || (e.target as Element).closest('button')) return;
    const h = hit(e);
    if (!h || h.dot.lines[0].gap) return;
    e.preventDefault();
    tip = null;
    oncontext(h.dot.lines[0], e);
  }
  const lineOf = (row: LogRow) => row.lines.find((l) => sameLine(l, selected)) ?? row.lines[0];
  function rowMenu(row: LogRow, e: MouseEvent) {
    if (!oncontext || row.gap) return;
    e.preventDefault();
    oncontext(lineOf(row), e);
  }
  /** Left and right go along a row that has more than one line. */
  function key(row: LogRow, dots: Dot[], e: KeyboardEvent) {
    if (row.lines.length < 2) return;
    const i = dots.findIndex((d) => has(d.lines));
    const to = e.key === 'ArrowRight' ? Math.min(dots.length - 1, i + 1) : e.key === 'ArrowLeft' ? Math.max(0, i < 0 ? 0 : i - 1) : e.key === 'Home' ? 0 : e.key === 'End' ? dots.length - 1 : null;
    if (to == null) return;
    e.preventDefault();
    if (to !== i) onselect(dots[to].lines[0]);
  }
  const nameOf = (row: LogRow, text: string) => {
    const n = row.lines.length;
    if (row.gap) return `${text}. Show this stretch on the chart`;
    const level = row.tone === 'E' ? (row.mark === '⚠' ? 'Reset: ' : 'Error: ') : row.tone === 'W' ? 'Warning: ' : '';
    return `${level}${row.text}, ${n > 1 ? `${n} times. Left and right arrow go along them` : timeOf(row.lines[0])}${row.missing.length ? `. Missing in ${row.missing.length} ${row.missing.length === 1 ? 'wake' : 'wakes'}` : ''}`;
  };
  const short = (n: number) => (n < 10000 ? `${n}` : `${Math.round(n / 1000)}k`);
  const plate = $derived(base ? { left: base.left, width: base.width } : { left: 0, width: 0 });
</script>

<!-- svelte-ignore a11y_click_events_have_key_events, a11y_no_noninteractive_element_interactions -->
<div class="axis" role="group" aria-label="Log lines under the line" bind:this={root} bind:clientWidth={w} style:height="{laid.height}px"
  style:--row="{ROW_H}px" onclick={click} onpointermove={move} onpointerleave={() => (tip = null)} oncontextmenu={menu}>
  <div class="clip under" style:left="{plate.left - EDGE}px" style:width="{plate.width + 2 * EDGE}px" style:top="{-up}px" style:height="{up + laid.height}px">
    <canvas bind:this={canvas} style:width="{plate.width + 2 * EDGE}px" style:height="{up + laid.height}px" style:transform={shift ? `translate3d(${-shift}px,0,0)` : null}></canvas>
  </div>
  {#each laid.items as it (it.key)}
    {#if it.kind === 'head'}
      <h3 style:top="{it.y}px">{it.label}</h3>
    {:else if it.kind === 'none'}
      <p class="none" style:top="{it.y}px" style:left="{plate.left}px">{it.text}</p>
    {:else if it.kind === 'more'}
      <button type="button" class="more" class:named style:top="{it.y}px" style:width="{plate.left - 10}px" aria-expanded={!!open[it.log.id]}
        aria-label={it.n ? `${it.n} more ${it.shared ? 'messages' : 'log lines'}: show them all` : 'Show fewer rows'}
        title={open[it.log.id] ? 'Only the telling lines' : 'Give every line a row'} onclick={() => (open = { ...open, [it.log.id]: !open[it.log.id] })}>
        {open[it.log.id] ? 'Fewer' : `+ ${short(it.n)} more`}</button>
    {:else if !it.label}
      <button type="button" class="name mono {it.row.tone}" class:on={has(it.row.lines)} style:top="{it.y}px" style:width="{plate.left - 12}px" title={it.text} aria-label={nameOf(it.row, it.text)}
        aria-pressed={has(it.row.lines)} onclick={() => onselect(lineOf(it.row))} oncontextmenu={(e) => rowMenu(it.row, e)} onkeydown={(e) => key(it.row, it.dots, e)}>
        <span class="t">{it.text}</span><span class="n">{it.row.gap ? '' : `${it.row.lines.length}×`}</span></button>
    {/if}
  {/each}
  <div class="clip" style:left="{plate.left - EDGE}px" style:width="{plate.width + 2 * EDGE}px" style:height="{laid.height}px">
    <div class="slide" style:left="{EDGE}px" style:transform={shift ? `translate3d(${-shift}px,0,0)` : null}>
      {#each laid.items as it (it.key)}
        {#if it.kind === 'row' && it.label}
          <button type="button" class="label mono {it.row.tone}" class:on={has(it.row.lines)} style:top="{it.y + (ROW_H - 20) / 2}px" style:left="{it.label.left}px" style:max-width="{it.label.width}px"
            title={it.text} aria-label={nameOf(it.row, it.text)} aria-pressed={has(it.row.lines)}
            onclick={() => onselect(lineOf(it.row))} oncontextmenu={(e) => rowMenu(it.row, e)} onkeydown={(e) => key(it.row, it.dots, e)}>
            <span class="t">{it.text}</span>{#if it.time}<span class="n">{it.time}</span>{/if}</button>
        {/if}
      {/each}
    </div>
  </div>
  {#if tip}
    {@const l = tip.dot.lines[0]}
    <div class="tip" use:place={{ x: tip.x, y: tip.y }}>
      <div class="mono muted">{timeOf(l)}{tip.dot.lines.length > 1 ? ` · ${tip.dot.lines.length} lines` : ''}</div>
      {#if l.gap}{@const g = gapText(l)}<div>{g.what} {g.why}</div>
      {:else}{#each tip.dot.lines.slice(0, 5) as t (t.seq)}<div class="mono">{t.text}</div>{/each}
        {#if tip.dot.lines.length > 5}<div class="muted">and {tip.dot.lines.length - 5} more</div>{/if}{/if}
    </div>
  {/if}
  <span class="sr-only" aria-live="polite">{selected && sets.some((s) => s.rows.rows.some((r) => r.lines.length > 1 && has(r.lines))) ? `${timeOf(selected)}: ${selected.text}` : ''}</span>
</div>

<style>
  .axis { position: relative; min-width: 0; }
  .clip { position: absolute; top: 0; overflow: clip; contain: strict; pointer-events: none; }
  .under { z-index: -1; }
  canvas { display: block; will-change: transform; }
  .slide { position: absolute; top: 0; width: 100%; height: 100%; will-change: transform; }
  .none { position: absolute; margin: 0; line-height: var(--row); font-size: var(--fs-small); color: var(--muted); }
  h3 { position: absolute; left: 4px; right: 0; margin: 0; padding-top: 6px; border-top: 1px solid var(--line); font-size: var(--fs-small); font-weight: 600; color: var(--muted); }
  button { position: absolute; border: 0; background: transparent; cursor: pointer; color: var(--text); font-size: var(--fs-small); text-align: left; white-space: nowrap; }
  .E { color: var(--rec); }
  .W { color: var(--warn); }
  .t { min-width: 0; overflow: hidden; text-overflow: ellipsis; }
  .n { flex: 0 0 auto; color: var(--faint); }
  /* next to its dot; its background keeps the thin lines of later rows out of the text */
  .label { pointer-events: auto; display: flex; gap: 14px; height: 20px; align-items: center; padding: 0 5px; border-radius: var(--r-tag); background: var(--panel); }
  .label:hover, .name:hover { background: var(--raised); }
  .label.on, .label.on .n { background: var(--accent); color: var(--on-accent); }
  /* in front of the chart: the row's line runs on under the dots */
  .name { left: 0; height: var(--row); display: flex; gap: 10px; align-items: center; padding: 0 10px 0 6px; border-top: 1px solid var(--grid); }
  .name .t { flex: 1 1 0; }
  .name .n { color: var(--muted); }
  .name.on { background: var(--sel); }
  .more { left: 0; height: var(--row); padding: 0 8px 0 0; text-align: right; font-weight: 600; color: var(--accent); }
  .more.named { text-align: left; padding-left: 6px; }
  .more:hover { text-decoration: underline; }
  .tip { position: absolute; z-index: 50; pointer-events: none; max-width: 420px; background: var(--raised); border: 1px solid var(--line); border-radius: var(--r-control);
    padding: 6px 9px; font-size: var(--fs-small); line-height: 1.45; box-shadow: var(--shadow); overflow-wrap: anywhere; }
</style>
