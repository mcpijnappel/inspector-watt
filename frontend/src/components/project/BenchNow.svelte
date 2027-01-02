<script lang="ts">
  // The Overview's bench row: this project's board on the bench with its power, the current now (average of the last
  // half second) and over the last minute (no meter on this bench: how long the last cycle took), and Record / Open Live. Another project's board there: says so.
  // The minute comes from the live buffer once a second, whatever Live itself shows (its window, paused or not).
  import RecordMenu from '../RecordMenu.svelte';
  import { api, type Project } from '../../lib/api';
  import { bench } from '../../lib/bench.svelte';
  import { fmtAmps, fmtDuration, fmtSpanMs } from '../../lib/format';
  import { liveCycles } from '../../lib/livecycles.svelte';
  import { live, meanFrom, PERIOD } from '../../lib/live.svelte';
  import { tabHref } from '../../lib/router.svelte';

  let { project }: { project: Project } = $props();

  const SPAN_S = 60;
  const BINS = 240; // a quarter of a second each
  const W = 240;
  const H = 40;

  const here = $derived(bench.projectId === project.id);
  const m = $derived(live.status?.meter);
  const measuring = $derived(here && !!m?.connected && !!m.streaming && !!bench.powered);
  const session = $derived(live.status?.session?.active ? live.status.session.session : undefined);
  let recordOpen = $state(false);
  $effect(() => (here && live.noMeter ? liveCycles.use() : undefined));

  let mean = $state.raw<(number | null)[]>([]);
  let loading = false;
  async function load(end: number, start: number) {
    if (loading) return;
    loading = true;
    try {
      const w = await api.window(Math.max(start, end - Math.round(SPAN_S / PERIOD)), end, BINS);
      mean = w.mean ?? w.current ?? [];
    } catch { /* the next second tries again */ } finally {
      loading = false;
    }
  }
  $effect(() => {
    const b = live.status?.buffer;
    if (!measuring || !b) return;
    void load(b.end_idx, b.start_idx);
  });
  const now = $derived(measuring ? meanFrom(mean, mean.length - 2) : null);
  const minute = $derived(measuring ? meanFrom(mean, 0) : null);
  /** The last minute, log scale, as wide as what's in it. */
  const path = $derived.by(() => {
    const v = mean.map((a) => (a == null ? null : Math.log10(Math.max(a, 1e-7))));
    const have = v.filter((a): a is number => a != null);
    if (have.length < 2) return '';
    let lo = Math.min(...have);
    let hi = Math.max(...have);
    if (hi - lo < 0.3) [lo, hi] = [(lo + hi) / 2 - 0.15, (lo + hi) / 2 + 0.15];
    const x = (i: number) => W - ((v.length - 1 - i) / (BINS - 1)) * W;
    let d = '';
    let pen = false;
    v.forEach((a, i) => {
      if (a == null) return void (pen = false);
      d += `${pen ? 'L' : 'M'}${x(i).toFixed(1)} ${(H - 3 - ((a - lo) / (hi - lo)) * (H - 6)).toFixed(1)}`;
      pen = true;
    });
    return d;
  });
</script>

<section class="panel bench" aria-label="On the bench">
  <div class="who">
    <span class="dot" class:ok={here && (bench.powered || (live.status != null && !bench.canSwitch))}></span>
    <div class="col">
      <span class="cap">On the bench</span>
      {#if here}<strong>{bench.now!.controller.name} · {bench.powerText}</strong>
      {:else if !bench.loaded}<span class="faint">…</span>
      {:else}<strong>{bench.now ? `${bench.now.label}` : 'nothing'}</strong>{/if}
    </div>
  </div>
  {#if here}
    {#if live.noMeter}
    <div class="col"><span class="cap">Last cycle</span><span class="num">{liveCycles.now?.last_cycle_s != null ? fmtSpanMs(liveCycles.now.last_cycle_s) : '–'}</span></div>
    <div class="col"><span class="cap">Log</span><span class="num">{liveCycles.now ? `${liveCycles.now.lines_per_min} lines/min` : '–'}</span></div>
    {:else}
    <div class="col"><span class="cap">Now</span><span class="num">{fmtAmps(now)}</span></div>
    <div class="col"><span class="cap">Last minute</span><span class="num">{minute != null ? `${fmtAmps(minute)} avg` : '–'}</span></div>
    {/if}
    {#if measuring && path}
      <svg viewBox="0 0 {W} {H}" height={H} preserveAspectRatio="none" role="img" aria-label="Current over the last minute"><path d={path} vector-effect="non-scaling-stroke"></path></svg>
    {/if}
    <span class="spacer"></span>
    {#if session}<span class="cap rec"><span class="dot rec"></span>recording {fmtDuration(session.duration_s)}</span>{/if}
    <div class="anchor">
      <button class="btn record" type="button" disabled={!!session} title={session ? 'A session is recording' : ''} onclick={() => (recordOpen = !recordOpen)}><span class="dot white"></span>Record</button>
      {#if recordOpen}<RecordMenu onclose={() => (recordOpen = false)} />{/if}
    </div>
    <a class="btn" href={tabHref(project.id, 'live')}>Open Live</a>
  {:else if bench.loaded}
    <span class="cap">{project.name} isn't on the bench.</span>
    <span class="spacer"></span>
    <a class="btn" href={tabHref(project.id, 'live')}>Put on the bench…</a>
  {/if}
</section>

<style>
  .bench { display: flex; flex-wrap: wrap; align-items: center; gap: 12px 24px; padding: 16px; }
  .who { display: flex; align-items: center; gap: 12px; min-width: 0; }
  .col { display: flex; flex-direction: column; gap: 2px; min-width: 0; }
  .cap { font-size: var(--fs-small); color: var(--muted); }
  strong { font-weight: 600; font-size: var(--fs-body); }
  .num { font-family: var(--mono); font-size: var(--fs-number); font-weight: 600; line-height: 1.2; font-variant-numeric: tabular-nums; min-width: 7ch; }
  svg { flex: 1 1 80px; width: 80px; max-width: 240px; }
  path { fill: none; stroke: var(--current); stroke-width: 1.5; stroke-linejoin: round; }
  .anchor { position: relative; }
  .btn { text-decoration: none; }
  .rec { display: inline-flex; align-items: center; gap: 6px; }
  .dot.white { background: #fff; }
  @media (max-width: 720px) {
    svg, .bench > .spacer { display: none; }
    .who { flex-basis: 100%; }
    .anchor, .bench > .btn { flex: 1 1 35%; }
    .anchor .btn.record { width: 100%; }
  }
</style>
