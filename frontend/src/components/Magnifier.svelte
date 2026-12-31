<script lang="ts" module>
  import type { Loader } from '../lib/lens';

  /** What a page gives its chart for the magnifying glass. */
  export type Lens = {
    /** The samples of a stretch of the line. */
    load: Loader;
    /** A moment on the pill; `scale`: seconds per pixel of the chart. */
    timeOf: (t: number, scale: number) => string;
    /** The glass came or went. */
    onactive?: (on: boolean) => void;
    /** The moment under the glass (null: it left). */
    onmoment?: (t: number | null) => void;
    /** Shown next to the glass while the chart holds still for it. */
    holding?: string;
  };
</script>

<script lang="ts">
  // The magnifying glass over the current line (lib/lens.ts has the sums and the drawing). It follows the mouse, and
  // sits above a finger that's held on the chart; a finger that moves up or down still scrolls the page.
  import { drawGlass, Details, edges, glassAt, lensNote, nearestValue, pill, PILL_H, secondsPerPx, shown, valueAt, windowOf, type Glass, type LensView } from '../lib/lens';

  type Props = { root: HTMLElement; view: () => LensView | null; lens: Lens };
  let { root, view, lens }: Props = $props();

  /** A finger that rests this long on the chart asks for the glass, … */
  const HOLD_MS = 250;
  /** … one that went this far (px) before that is doing something else. */
  const SLOP = 10;

  let canvas = $state<HTMLCanvasElement>();
  let glass = $state.raw<Glass | null>(null);
  let text = $state('');
  let note = $state('');
  let pillW = $state(0);
  let box = $state.raw({ width: 0, top: 0, height: 0, left: 0, beside: 0 });
  let pos: { x: number; y: number; touch: boolean } | null = null;
  let raf = 0;
  let details: Details | null = null;

  const load = $derived(lens.load);
  $effect(() => {
    const d = new Details(load, later);
    details = d;
    return () => d.clear();
  });

  /** The bar that stays on top of the page (TopRow sets it): no room for the glass there. */
  const topbar = () => parseFloat(document.documentElement.style.getPropertyValue('--topbar-h')) || 0;

  /** Draw at the next frame: by then the chart knows how far a selection is dragged. */
  function later() {
    if (!raf && pos) raf = requestAnimationFrame(draw);
  }
  /** The chart was drawn again. */
  export const refresh = later;
  /** The chart has other data. */
  export function invalidate() {
    details?.invalidate();
  }

  function draw() {
    raf = 0;
    const v = pos && view();
    if (!pos || !v || !details || !canvas) return conceal(); // no data yet: the pointer is remembered
    const q = root.getBoundingClientRect();
    const g = glassAt(v, pos.x, pos.y, pos.touch, q.top - topbar());
    const w = windowOf(v, g);
    const scale = secondsPerPx(v);
    const block = details.at(w, { a: v.min, b: v.max }, scale, g.r, (v.x[v.x.length - 1] - v.x[0]) / Math.max(1, v.x.length - 1));
    const s = shown(v, block?.detail ?? null, w);
    const value = valueAt(s, g.t, scale);
    text = pill(value, lens.timeOf(g.t, scale));
    note = value == null ? '' : lensNote(block, s, g.t);
    box = { width: v.outer.width, top: v.top, height: v.height, left: v.left, beside: document.documentElement.clientWidth - q.right };

    const dpr = devicePixelRatio || 1;
    const { near, far } = edges(g.r);
    const size = Math.ceil((near + far) * dpr);
    if (canvas.width !== size) canvas.width = canvas.height = size;
    const ctx = canvas.getContext('2d')!;
    ctx.setTransform(1, 0, 0, 1, 0, 0);
    ctx.clearRect(0, 0, size, size);
    ctx.translate(near * dpr, near * dpr);
    drawGlass(ctx, dpr, v, g, s, value ?? nearestValue(s, g.t));
    if (!glass) lens.onactive?.(true);
    glass = g;
    lens.onmoment?.(g.t);
  }

  function conceal() {
    details?.stop();
    if (!glass) return;
    glass = null;
    lens.onactive?.(false);
    lens.onmoment?.(null);
  }
  /** The pointer left. */
  function hide() {
    pos = null;
    cancelAnimationFrame(raf);
    raf = 0;
    conceal();
  }

  $effect(() => {
    const el = root;
    let hold: ReturnType<typeof setTimeout> | undefined;
    let finger: { id: number; x: number; y: number } | null = null;
    /** The mouse left with its button down: a selection goes on until it's let go. */
    let outside = false;

    const at = (e: { clientX: number; clientY: number }, touch: boolean) => {
      const q = el.getBoundingClientRect();
      pos = { x: e.clientX - q.left, y: e.clientY - q.top, touch };
      later();
    };
    const onPlot = (e: PointerEvent) => {
      const v = view();
      const q = el.getBoundingClientRect();
      const [x, y] = [e.clientX - q.left, e.clientY - q.top];
      return !v || (x >= v.left - 1 && x <= v.left + v.width + 1 && y >= v.top && y <= v.top + v.height);
    };
    const drop = () => {
      clearTimeout(hold);
      finger = null;
      hide();
    };
    const down = (e: PointerEvent) => {
      if (e.pointerType !== 'touch') return;
      if (finger || !e.isPrimary) return drop(); // two fingers: a pinch
      if (!onPlot(e)) return;
      finger = { id: e.pointerId, x: e.clientX, y: e.clientY };
      hold = setTimeout(() => finger && at({ clientX: finger.x, clientY: finger.y }, true), HOLD_MS);
    };
    const move = (e: PointerEvent) => {
      if (e.pointerType !== 'touch') {
        outside = false;
        return onPlot(e) || (glass && e.buttons & 1) ? at(e, false) : hide();
      }
      if (e.pointerId !== finger?.id) return;
      if (pos) return at(e, true);
      const [dx, dy] = [Math.abs(e.clientX - finger.x), Math.abs(e.clientY - finger.y)];
      if (dx > SLOP && dx > dy) at(e, true); // along the line: nothing else on the page wants that
      else if (dy > SLOP) drop();
    };
    const up = (e: PointerEvent) => {
      if (e.pointerType === 'touch' ? e.pointerId === finger?.id : outside) drop();
      outside = false;
    };
    const leave = (e: PointerEvent) => {
      if (e.pointerType === 'touch') return;
      if (e.buttons & 1) outside = true;
      else hide();
    };
    // while the glass is there the finger moves the glass, not the page; and letting go isn't a tap
    const keep = (e: Event) => { if (finger && pos && e.cancelable) e.preventDefault(); };
    const menu = (e: Event) => { if (finger) e.preventDefault(); };

    const ctl = new AbortController();
    const { signal } = ctl;
    el.addEventListener('pointerdown', down, { signal });
    el.addEventListener('pointermove', move, { signal });
    el.addEventListener('pointerleave', leave, { signal });
    window.addEventListener('pointerup', up, { signal });
    window.addEventListener('pointercancel', up, { signal });
    el.addEventListener('touchmove', keep, { signal, passive: false });
    el.addEventListener('touchend', keep, { signal, passive: false });
    el.addEventListener('contextmenu', menu, { signal });
    return () => {
      ctl.abort();
      drop();
    };
  });

  const off = $derived(glass ? edges(glass.r) : { near: 0, far: 0 });
  /** The pill stays inside the chart, also where the glass is at its side. */
  const pillX = $derived(glass ? Math.max(pillW / 2, Math.min(box.width - pillW / 2, glass.cx)) : 0);
  $effect(() => {
    root.classList.toggle('lensed', glass != null);
    return () => root.classList.remove('lensed');
  });
</script>

<div class="layer" aria-hidden="true" style:right="{-box.beside}px" style:visibility={glass ? null : 'hidden'}>
  {#if glass?.apart}<i class="at" style:left="{glass.x}px" style:top="{box.top}px" style:height="{box.height}px"></i>{/if}
  <canvas bind:this={canvas} style:width="{off.near + off.far}px" style:height="{off.near + off.far}px"
    style:transform={glass ? `translate(${glass.cx - off.near}px, ${glass.cy - off.near}px)` : null}></canvas>
  {#if glass}
    <span class="pill mono" bind:offsetWidth={pillW} style:height="{PILL_H}px" style:left="{pillX}px" style:top="{glass.cy - glass.r}px">{text}</span>
    {#if note}<span class="note" style:left="{glass.cx}px" style:top="{glass.cy + glass.r}px">{note}</span>{/if}
    {#if lens.holding}
      <span class="holding" style:top="{box.top + 8}px" style:left={glass.cx > box.width / 2 ? `${box.left + 8}px` : null} style:right={glass.cx > box.width / 2 ? null : `${box.beside + 20}px`}>
        <svg width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.5" stroke-linecap="round" aria-hidden="true"><path d="M8 5v14M16 5v14"></path></svg>
        {lens.holding}</span>
    {/if}
  {/if}
</div>

<style>
  /* up to the side of the window: the handle never makes the page wider */
  .layer { position: absolute; inset: 0; overflow-x: clip; pointer-events: none; z-index: 5; }
  canvas { position: absolute; left: 0; top: 0; }
  .at { position: absolute; width: 1px; background: var(--muted); }
  .pill, .note { position: absolute; transform: translate(-50%, -50%); white-space: nowrap; border-radius: 999px; }
  .pill { display: inline-flex; align-items: center; padding: 0 10px; background: var(--text); color: var(--bg); font-size: var(--fs-small); font-weight: 600; font-variant-numeric: tabular-nums; }
  .note, .holding { background: var(--raised); border: 1px solid var(--line); color: var(--text); font-size: var(--fs-caption); padding: 3px 9px; }
  .holding { position: absolute; display: inline-flex; align-items: center; gap: 6px; border-radius: var(--r-control); font-size: var(--fs-small); }
  :global(.lensed .u-over) { cursor: none; }
  :global(.lensed .u-cursor-x) { display: none; }
</style>
