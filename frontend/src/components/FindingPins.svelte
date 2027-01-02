<script lang="ts">
  // The findings on the line: a numbered pin above the chart at each one's moment, and a wash over the piece the picked
  // one is about. Around the chart (or the timeline), on its own scale. While a piece is being picked for a finding, a
  // drag over the plot picks it, also with a finger (then the glass waits and the page still scrolls up and down).
  import type { Snippet } from 'svelte';
  import { findingText, pinAt, placeOf, spread, type Finding } from '../lib/findings';
  import type { ChartScale } from '../lib/lanes';
  import type { Range } from '../lib/live.svelte';

  type Props = {
    findings: Finding[];
    scale: ChartScale | null;
    selected: string | null;
    /** Which time of the picked one. */
    step: number;
    onpick: (f: Finding) => void;
    /** A drag picks a piece. */
    picking?: boolean;
    onpiece?: (r: Range) => void;
    children: Snippet;
  };
  let { findings, scale, selected, step, onpick, picking = false, onpiece, children }: Props = $props();

  const PIN = 28;
  const px = (x: number, s: ChartScale) => ((x - s.min) / Math.max(1e-12, s.max - s.min)) * s.width;
  const pins = $derived.by(() => {
    const s = scale;
    if (!s) return [];
    const view = { a: s.min, b: s.max };
    const here = findings.map((f) => {
      const p = f.key === selected ? placeOf(f, step) : null;
      // the picked one stands at the time that's shown
      return { f, x: p && p.a === p.b && p.a >= view.a && p.a <= view.b ? p.a : pinAt(f, view) };
    }).filter((p): p is { f: Finding; x: number } => p.x != null);
    const at = spread(here.map((p) => px(p.x, s)), s.width, PIN);
    return here.map((p, i) => ({ f: p.f, x: at[i] }));
  });
  const wash = $derived.by(() => {
    const s = scale;
    const f = findings.find((x) => x.key === selected);
    if (!s || !f) return null;
    const p = placeOf(f, step);
    if (p.b < s.min || p.a > s.max) return null;
    const a = Math.max(0, px(p.a, s));
    return { x: a, w: Math.max(2, Math.min(s.width, px(p.b, s)) - a) };
  });

  let drag = $state<{ id: number; from: number; to: number } | null>(null);
  const at = (e: PointerEvent) => {
    const box = (e.currentTarget as HTMLElement).getBoundingClientRect();
    return Math.max(0, Math.min(1, (e.clientX - box.left) / box.width));
  };
  const band = $derived(drag && { a: Math.min(drag.from, drag.to), b: Math.max(drag.from, drag.to) });
  function down(e: PointerEvent) {
    if (e.button !== 0) return;
    (e.currentTarget as HTMLElement).setPointerCapture(e.pointerId);
    const x = at(e);
    drag = { id: e.pointerId, from: x, to: x };
  }
  function up(e: PointerEvent) {
    const s = scale;
    const b = band;
    if (e.pointerId !== drag?.id) return;
    drag = null;
    if (s && b && (b.b - b.a) * s.width >= 3) onpiece?.({ a: s.min + b.a * (s.max - s.min), b: s.min + b.b * (s.max - s.min) });
  }
</script>

<div class="pins" style:margin-left="{scale?.left ?? 0}px" style:width={scale ? `${scale.width}px` : null}>
  {#each pins as p (p.f.key)}
    <button type="button" style:left="{p.x}px" aria-pressed={p.f.key === selected} aria-label="Finding {p.f.n}: {findingText(p.f)}" title={findingText(p.f)} onclick={() => onpick(p.f)}>{p.f.n}</button>
  {/each}
</div>
<div class="plot">
  {@render children()}
  {#if scale}
    {#if wash}<i class="wash" style:left="{scale.left + wash.x}px" style:width="{wash.w}px" style:height="{scale.bottom ?? 0}px"></i>{/if}
    {#if picking}
      <div class="pick" role="presentation" style:left="{scale.left}px" style:width="{scale.width}px" style:height="{scale.bottom ?? 0}px"
        onpointerdown={down} onpointermove={(e) => { if (e.pointerId === drag?.id) drag = { ...drag, to: at(e) }; }} onpointerup={up} onpointercancel={() => (drag = null)}>
        {#if band}<i style:left="{band.a * 100}%" style:width="{(band.b - band.a) * 100}%"></i>{/if}
      </div>
    {/if}
  {/if}
</div>

<style>
  /* always there, also without pins: the line stays where it is when they arrive */
  .pins { position: relative; height: 32px; }
  button { position: absolute; top: 2px; width: 26px; height: 26px; padding: 0; transform: translateX(-50%); border: 1.5px solid var(--text); border-radius: 50%; background: var(--panel); color: var(--text); font-size: var(--fs-small); font-weight: 600; font-variant-numeric: tabular-nums; cursor: pointer; }
  button:hover { background: var(--raised); }
  button[aria-pressed='true'] { z-index: 1; background: var(--accent); border-color: var(--accent); color: var(--on-accent); }
  @media (pointer: coarse) { button::after { content: ''; position: absolute; inset: -4px -1px -8px; } }
  .plot { position: relative; }
  .wash { position: absolute; top: 0; z-index: 1; pointer-events: none; background: var(--sel); outline: 1.5px solid var(--accent); outline-offset: -1.5px; }
  .pick { position: absolute; top: 0; z-index: 6; cursor: crosshair; touch-action: pan-y; }
  .pick i { position: absolute; top: 0; bottom: 0; background: var(--sel); box-shadow: inset 1px 0 0 var(--accent), inset -1px 0 0 var(--accent); }
</style>
