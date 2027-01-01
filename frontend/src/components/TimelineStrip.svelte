<script lang="ts">
  // The timeline without current: rows on one time axis (phases as spans, log lines as ticks), where a recording with
  // current has its chart. Drag to select. Chip lanes under it line up with it (onscale), like under the chart.
  import { fmtRel, fmtSpanMs } from '../lib/format';
  import type { ChartScale } from '../lib/lanes';
  import type { Range } from '../lib/live.svelte';
  import { hatch } from '../lib/hatch';
  import { place } from '../lib/place';
  import { theme } from '../lib/theme.svelte';
  import type { ChartBand, ChartCursor, StripRow } from '../lib/types';

  type Props = {
    rows: StripRow[];
    /** What's shown, in seconds. */
    view: Range;
    /** Redraw (the rows' arrays may be the same ones). */
    version?: number;
    selection?: Range | null;
    onselect?: (r: Range) => void;
    /** Unexpected resets: a red line over the full height. */
    alerts?: number[];
    highlights?: { a: number; b: number; label?: string }[];
    cursor?: ChartCursor;
    /** A marker line (a log line under the mouse). */
    cursorX?: number | null;
    onhover?: (x: number | null) => void;
    endLabel?: string;
    xLabel?: (v: number) => string;
    onscale?: (s: ChartScale) => void;
    label?: string;
    rowH?: number;
    /** Room for the rows' names (px). */
    gutter?: number;
  };
  let { rows, view, version = 0, selection = null, onselect, alerts = [], highlights = [], cursor = null, cursorX = null, onhover, endLabel = 'now', xLabel, onscale, label = 'Timeline', rowH = 26, gutter = 72 }: Props = $props();

  const LEFT = $derived(gutter);
  const RIGHT = 12;
  const AXIS = 22;
  const STEPS = [1e-3, 2e-3, 5e-3, 0.01, 0.02, 0.05, 0.1, 0.2, 0.5, 1, 2, 5, 10, 15, 20, 30, 60, 120, 300, 600, 900, 1800, 3600, 7200, 21600, 43200, 86400, 172800, 604800];

  let canvas = $state<HTMLCanvasElement>();
  let w = $state(0);
  let drag = $state<{ a: number; b: number } | null>(null);
  let tip = $state<{ x: number; y: number; band: ChartBand } | null>(null);

  const height = $derived(rows.length * rowH + AXIS + 4);
  const plotW = $derived(Math.max(1, w - LEFT - RIGHT));
  const px = (x: number) => LEFT + ((x - view.a) / Math.max(1e-9, view.b - view.a)) * plotW;
  const at = (p: number) => view.a + ((Math.min(Math.max(p, LEFT), LEFT + plotW) - LEFT) / plotW) * (view.b - view.a);
  const css = (n: string) => getComputedStyle(document.documentElement).getPropertyValue(n).trim();

  let told = '';
  $effect(() => {
    const s = { min: view.a, max: view.b, left: LEFT, width: plotW, bottom: rows.length * rowH + 2 };
    const key = `${s.min}|${s.max}|${s.width}|${s.bottom}`;
    if (w > 0 && key !== told) {
      told = key;
      onscale?.(s);
    }
  });

  function ticks(): [number, string][] {
    const step = STEPS.find((s) => (view.b - view.a) / s <= Math.max(2, Math.floor(plotW / 90))) ?? 604800;
    const out: [number, string][] = [];
    if (xLabel) for (let t = Math.ceil(view.a / step - 1e-9) * step; t <= view.b + 1e-9 && out.length < 200; t += step) out.push([t, xLabel(t)]);
    else for (let t = view.b; t >= view.a - 1e-9 && out.length < 200; t -= step) out.push([t, fmtRel(t - view.b, endLabel)]);
    return out;
  }

  $effect(() => {
    void theme.resolved;
    void version;
    const c = canvas;
    if (!c || w <= 0) return;
    const dpr = devicePixelRatio || 1;
    c.width = Math.round(w * dpr);
    c.height = Math.round(height * dpr);
    const ctx = c.getContext('2d')!;
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    ctx.clearRect(0, 0, w, height);
    const bottom = rows.length * rowH + 2;
    const right = LEFT + plotW;
    const clip = (a: number, b: number): [number, number] | null => {
      const x0 = Math.max(LEFT, px(a)), x1 = Math.min(right, px(b));
      return x1 > x0 ? [x0, x1] : null;
    };
    // the axis and its grid
    ctx.font = `11px ${css('--mono') || 'monospace'}`;
    ctx.textBaseline = 'top';
    ctx.textAlign = 'center';
    for (const [t, text] of ticks()) {
      const x = Math.round(px(t));
      ctx.fillStyle = css('--grid');
      ctx.fillRect(x, 2, 1, bottom - 2);
      ctx.fillStyle = css('--faint');
      const half = ctx.measureText(text).width / 2;
      ctx.fillText(text, Math.min(Math.max(x, LEFT + half - 10), w - half - 1), bottom + 6);
    }
    for (const h of highlights) {
      const r = clip(h.a, Math.max(h.b, h.a + ((view.b - view.a) * 3) / plotW));
      if (!r) continue;
      ctx.fillStyle = css('--firmware-bg');
      ctx.fillRect(r[0], 2, r[1] - r[0], bottom - 2);
      ctx.fillStyle = css('--firmware');
      if (h.a >= view.a) ctx.fillRect(Math.round(r[0]), 2, 1.5, bottom - 2);
    }
    ctx.textAlign = 'left';
    ctx.textBaseline = 'middle';
    rows.forEach((r, i) => {
      const y = 2 + i * rowH, mid = y + rowH / 2;
      ctx.fillStyle = css('--grid');
      ctx.fillRect(LEFT, y + rowH - 1, plotW, 1);
      ctx.font = `11px ${css('--font') || 'sans-serif'}`;
      ctx.fillStyle = css(r.color ?? '--muted');
      let t = r.label;
      while (t.length > 2 && ctx.measureText(t).width > LEFT - 12) t = t.slice(0, -2);
      ctx.fillText(t === r.label ? t : `${t}…`, 4, mid);
      for (const b of r.spans ?? []) {
        const s = clip(b.a, b.b);
        if (!s) continue;
        ctx.fillStyle = b.color;
        // a hair between two phases, so neighbours of one colour stay apart
        ctx.fillRect(s[0], y + 5, Math.max(1, s[1] - s[0] - (s[1] - s[0] > 4 ? 1 : 0)), rowH - 11);
      }
      for (const g of r.gaps ?? []) {
        const s = clip(g.a, Math.max(g.b, g.a + ((view.b - view.a) * 3) / plotW));
        if (s) hatch(ctx, s[0], y + 4, s[1] - s[0], rowH - 9, css('--rec'));
      }
      ctx.fillStyle = css(r.tick ?? '--accent');
      let last = -Infinity;
      for (const x of r.ticks ?? []) {
        const p = Math.round(px(x));
        if (p < LEFT || p > right || p === last) continue;
        last = p;
        ctx.fillRect(p, y + 5, 1, rowH - 11);
      }
    });
    ctx.fillStyle = css('--rec');
    for (const t of alerts) {
      const x = px(t);
      if (x >= LEFT && x <= right) ctx.fillRect(Math.round(x), 2, 1.5, bottom - 2);
    }
    const line = (t: number, color: string, dash = true) => {
      const x = px(t);
      if (x < LEFT || x > right) return;
      ctx.strokeStyle = css(color);
      ctx.lineWidth = dash ? 1 : 2;
      ctx.setLineDash(dash ? [4, 3] : []);
      ctx.beginPath();
      ctx.moveTo(x, 2);
      ctx.lineTo(x, bottom);
      ctx.stroke();
      ctx.setLineDash([]);
    };
    if (cursor) line(cursor.x, '--accent', false);
    if (cursorX != null) line(cursorX, '--text');
    const sel = drag ?? (selection ? { a: selection.a, b: selection.b } : null);
    if (sel) {
      const r = clip(Math.min(sel.a, sel.b), Math.max(sel.a, sel.b));
      if (r) {
        ctx.fillStyle = css('--sel');
        ctx.fillRect(r[0], 2, r[1] - r[0], bottom - 2);
        ctx.fillStyle = css('--accent');
        ctx.fillRect(r[0], 2, 1, bottom - 2);
        ctx.fillRect(r[1] - 1, 2, 1, bottom - 2);
      }
    }
  });

  const local = (e: PointerEvent) => {
    const rc = canvas!.getBoundingClientRect();
    return { x: e.clientX - rc.left, y: e.clientY - rc.top };
  };
  function down(e: PointerEvent) {
    if (!onselect || e.button !== 0) return;
    const { x } = local(e);
    if (x < LEFT) return;
    canvas!.setPointerCapture(e.pointerId);
    drag = { a: at(x), b: at(x) };
  }
  function move(e: PointerEvent) {
    const { x, y } = local(e);
    if (drag) {
      drag = { a: drag.a, b: at(x) };
      return;
    }
    onhover?.(x >= LEFT && x <= LEFT + plotW ? at(x) : null);
    const t = at(x);
    const row = x >= LEFT ? rows[Math.floor((y - 2) / rowH)] : undefined;
    const band = row?.spans?.find((b) => b.label && b.a <= t && t < b.b);
    tip = band ? { x: e.clientX + 12, y: e.clientY + 12, band } : null;
  }
  function up() {
    const d = drag;
    drag = null;
    if (!d) return;
    const r = { a: Math.min(d.a, d.b), b: Math.max(d.a, d.b) };
    if (((r.b - r.a) / (view.b - view.a)) * plotW >= 3) onselect?.(r);
  }
  function leave() {
    tip = null;
    onhover?.(null);
  }
</script>

<div class="strip" bind:clientWidth={w}>
  <canvas bind:this={canvas} style:height="{height}px" class:drag={!!onselect} aria-label="{label}: {rows.map((r) => `${r.label} ${r.spans?.length ?? r.ticks?.length ?? 0}`).join(', ')}"
    onpointerdown={down} onpointermove={move} onpointerup={up} onpointercancel={() => (drag = null)} onpointerleave={leave}></canvas>
  {#if tip}
    <div class="tip" use:place={{ x: tip.x, y: tip.y }}>
      <b><i class="sq" style:background={tip.band.color}></i>{tip.band.label}</b> <span class="mono">{fmtSpanMs(tip.band.b - tip.band.a)}</span>
    </div>
  {:else if cursor && cursor.x >= view.a && cursor.x <= view.b}
    <div class="tip cur" style:left="{Math.min(px(cursor.x) + 8, Math.max(0, w - 260))}px">
      <div class="mono muted">{cursor.title}</div>
      <div class="mono text">{cursor.text}</div>
    </div>
  {/if}
</div>

<style>
  .strip { position: relative; min-width: 0; }
  canvas { display: block; width: 100%; touch-action: pan-y; }
  canvas.drag { cursor: crosshair; }
  .tip { position: absolute; z-index: 50; pointer-events: none; max-width: 260px; background: var(--raised); border: 1px solid var(--line); border-radius: var(--r-control); padding: 6px 9px; font-size: var(--fs-small); box-shadow: var(--shadow); white-space: nowrap; }
  .cur { top: 4px; z-index: 3; }
  .text { overflow: hidden; text-overflow: ellipsis; }
  .sq { display: inline-block; width: 9px; height: 9px; border-radius: var(--r-tag); margin-right: 5px; vertical-align: -1px; }
</style>
