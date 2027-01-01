<script lang="ts" module>
  /** The phase a log line falls in: its colour, and its name on the line that starts it. */
  export type PhaseMark = { color: string; name?: string };
</script>

<script lang="ts">
  // Serial log with search, level filter, click-to-select and stick-to-bottom while following.
  import type { Snippet } from 'svelte';
  import { splitLevel } from '../lib/format';
  import { gapText } from '../lib/loggaps';
  import { nearestLine } from '../lib/logrows';
  import type { LiveLine } from '../lib/live.svelte';

  type Props = {
    lines: LiveLine[];
    selected: number | null;
    onselect: (line: LiveLine) => void;
    oncontext?: (line: LiveLine, e: MouseEvent) => void;
    timeOf: (line: LiveLine) => string;
    follow?: boolean;
    status?: string;
    empty?: string;
    /** Times (line x) of unexpected resets: those lines show in red with ⚠ and count as errors. */
    alerts?: number[];
    /** Extra controls next to the title (the Live page's UART | USB switch). */
    head?: Snippet;
    /** The phase a line falls in (Project → Phases): its row is tinted in the phase's colour, and the line that starts
     *  it gets a tag with the phase's name. */
    phaseOf?: (line: LiveLine) => PhaseMark | null;
    /** A finger is on the chart at this moment (x): the list goes to the closest line. */
    near?: number | null;
  };
  let { lines, selected, onselect, oncontext, timeOf, follow = true, status = '', empty = 'No serial data yet', alerts = [], head, phaseOf, near = null }: Props = $props();
  const isAlert = (l: LiveLine) => l.x != null && alerts.some((t) => Math.abs(t - (l.x as number)) < 0.002);

  let query = $state('');
  let level = $state<'all' | 'W' | 'E'>('all');
  let box: HTMLDivElement;
  let stick = $state(true);

  const rows = $derived.by(() => {
    const q = query.trim().toLowerCase();
    return lines
      .map((l) => ({ line: l, alert: alerts.length > 0 && isAlert(l), phase: phaseOf?.(l) ?? null, ...splitLevel(l.text) }))
      .filter((r) => {
        if (r.line.gap) return true; // what's missing stays, whatever is searched for
        if (level === 'E' && r.level !== 'E' && !r.alert) return false;
        if (level === 'W' && r.level !== 'W' && r.level !== 'E' && !r.alert) return false;
        return !q || r.line.text.toLowerCase().includes(q);
      });
  });

  function onscroll() {
    if (near != null) return;
    stick = box.scrollTop + box.clientHeight >= box.scrollHeight - 12;
  }

  $effect(() => {
    void rows;
    if (follow && stick && box && near == null) queueMicrotask(() => (box.scrollTop = box.scrollHeight));
  });

  // under a finger on the chart: the closest line second from the top, and back to where it was when it's let go
  const closest = $derived(near == null ? null : (nearestLine(rows.map((r) => r.line), near)?.seq ?? null));
  let from: number | null = null;
  $effect(() => {
    if (!box) return;
    if (closest == null) {
      if (from != null && !(follow && stick)) box.scrollTop = from;
      from = null;
      return;
    }
    void rows; // near the end there may be no room yet for the lines after it
    from ??= box.scrollTop;
    const el = box.querySelector<HTMLElement>(`[data-seq="${closest}"]`);
    if (el) box.scrollTop += el.getBoundingClientRect().top - box.getBoundingClientRect().top - ((el.previousElementSibling as HTMLElement | null)?.offsetHeight ?? 0);
  });

  let flashed = $state<number | null>(null);
  let flashTimer: ReturnType<typeof setTimeout> | undefined;
  /** Scroll the log (not the page) to a line and flash it. A search or level filter that hides it is cleared. */
  export function reveal(seq: number) {
    if (!rows.some((r) => r.line.seq === seq)) {
      query = '';
      level = 'all';
    }
    stick = false;
    requestAnimationFrame(() => {
      const el = box?.querySelector<HTMLElement>(`[data-seq="${seq}"]`);
      if (!el) return;
      const at = box.getBoundingClientRect();
      if (at.bottom < 0 || at.top > innerHeight) box.scrollIntoView({ block: 'nearest' }); // the log is off screen (phone)
      const smooth = !matchMedia('(prefers-reduced-motion: reduce)').matches;
      const top = el.getBoundingClientRect().top - box.getBoundingClientRect().top + box.scrollTop;
      box.scrollTo({ top: top - box.clientHeight / 2 + el.offsetHeight / 2, behavior: smooth ? 'smooth' : 'auto' });
      clearTimeout(flashTimer);
      flashed = null;
      requestAnimationFrame(() => (flashed = seq));
      flashTimer = setTimeout(() => (flashed = null), 1600);
    });
  }
</script>

<section class="panel log" class:near={near != null} aria-label="Serial log">
  <div class="panel-head">
    <h2>{near == null ? 'Serial log' : 'Closest log lines'}</h2>
    {@render head?.()}
    <span class="spacer"></span>
    <label class="search">
      <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" aria-hidden="true"><circle cx="11" cy="11" r="7"></circle><path d="M21 21l-4-4"></path></svg>
      <span class="sr-only">Search the log</span>
      <input type="search" placeholder="Search" bind:value={query} />
    </label>
    <div class="levels" role="group" aria-label="Level filter">
      <button type="button" aria-pressed={level === 'all'} onclick={() => (level = 'all')}>All</button>
      <button type="button" class="w" aria-pressed={level === 'W'} onclick={() => (level = 'W')}>W+</button>
      <button type="button" class="e" aria-pressed={level === 'E'} onclick={() => (level = 'E')}>E</button>
    </div>
  </div>
  <div class="lines mono" bind:this={box} {onscroll}>
    {#each rows as r (r.line.seq)}
      {#if r.line.gap}
        {@const g = gapText(r.line)}
        <button type="button" class="row gap" class:sel={r.line.seq === selected} title="Show this stretch on the chart" onclick={() => onselect(r.line)}>
          <span class="t">{timeOf(r.line)}</span><span class="lv hatch"></span>
          <span class="msg"><b>{g.what}</b> {g.why}</span>
        </button>
      {:else}
      <button type="button" class="row" class:ph={!!r.phase} class:sel={closest != null ? r.line.seq === closest : r.line.seq === selected} class:alert={r.alert} class:flash={r.line.seq === flashed}
        style:--ph={r.phase?.color} data-seq={r.line.seq} title={r.alert ? 'Unexpected reset' : undefined} onclick={() => onselect(r.line)}
        oncontextmenu={(e) => { if (oncontext) { e.preventDefault(); oncontext(r.line, e); } }}>
        <span class="t">{timeOf(r.line)}</span>
        <span class="lv lv-{r.alert ? 'E' : r.level || 'x'}">{r.alert ? '⚠' : r.level || '·'}</span>
        <span class="msg">{r.msg}</span>
        {#if r.phase?.name != null}<span class="ptag" title="{r.phase.name} starts here"><i></i>{r.phase.name}</span>{/if}
      </button>
      {/if}
    {:else}
      <div class="empty">{query || level !== 'all' ? 'No matching lines' : empty}</div>
    {/each}
  </div>
  <div class="foot">
    <span>{status}</span>
    {#if !stick && follow}
      <button type="button" class="btn small" onclick={() => { stick = true; box.scrollTop = box.scrollHeight; }}>Jump to newest</button>
    {/if}
  </div>
</section>

<style>
  .log { display: flex; flex-direction: column; min-height: 0; }
  .search { display: flex; align-items: center; gap: 6px; padding: 0 10px; min-height: 32px; border: 1px solid var(--line); border-radius: var(--r-control); color: var(--muted); }
  .search input { width: 120px; border: 0; background: transparent; outline: none; font-size: var(--fs-body); }
  .levels { display: inline-flex; gap: 4px; }
  .levels button { padding: 5px 8px; border-radius: var(--r-control); border: 1px solid var(--line); background: transparent; color: var(--text); font-family: var(--mono); font-size: var(--fs-small); cursor: pointer; }
  .levels button[aria-pressed='true'] { background: var(--raised); font-weight: 600; }
  .levels .w { color: var(--warn); }
  .levels .e { color: var(--rec); }
  .lines { flex: 1 1 0; min-height: 200px; overflow: auto; padding: 6px 0; font-size: var(--fs-small); line-height: 1.5; }
  .row { display: flex; gap: 10px; width: 100%; text-align: left; padding: 1px 14px; border: 0; background: transparent; cursor: pointer; font-family: var(--mono); font-size: var(--fs-small); }
  .row:hover { background: var(--raised); }
  /* in a phase: tinted in its colour (the selection still wins) */
  .row.ph { background: color-mix(in srgb, var(--ph) 10%, transparent); }
  .row.ph:hover { background: color-mix(in srgb, var(--ph) 18%, transparent); }
  .row.sel, .row.sel:hover { background: var(--sel); box-shadow: inset 3px 0 0 var(--accent); }
  .row.flash { outline: 2px solid var(--accent); outline-offset: -2px; }
  .ptag { flex: 0 0 auto; align-self: flex-start; margin-left: auto; display: inline-flex; align-items: center; gap: 5px; padding: 0 8px; border-radius: var(--r-pill);
    background: color-mix(in srgb, var(--ph) 16%, transparent); color: var(--text); font-family: var(--font); font-size: var(--fs-caption); font-weight: 600; white-space: nowrap; }
  .ptag i { width: 8px; height: 8px; border-radius: 2px; background: var(--ph); }
  .row.gap { background: var(--rec-bg); color: var(--muted); padding-block: 3px; }
  .row.gap b { color: var(--rec); font-weight: 600; }
  .hatch { background-image: repeating-linear-gradient(135deg, var(--rec) 0 1px, transparent 1px 5px); border-radius: 2px; opacity: 0.7; }
  .row.alert { background: var(--rec-bg); }
  .row.alert .msg { color: var(--rec); }
  .t { color: var(--faint); flex: 0 0 auto; }
  .lv { flex: 0 0 12px; font-weight: 600; color: var(--faint); }
  .lv-I { color: var(--muted); }
  .lv-W { color: var(--warn); }
  .lv-E { color: var(--rec); }
  .msg { min-width: 0; white-space: pre-wrap; word-break: break-word; }
  .empty { padding: 16px 14px; color: var(--faint); font-family: var(--font); }
  .foot { display: flex; align-items: center; gap: 8px; min-height: 40px; padding: 4px 14px; border-top: 1px solid var(--line); font-size: var(--fs-small); color: var(--muted); }
  .foot span { flex: 1 1 0; }
  .near .search, .near .levels, .near :global(.panel-head .seg) { display: none; }
</style>
