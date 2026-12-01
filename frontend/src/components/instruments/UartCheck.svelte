<script lang="ts">
  // Do bytes come in, and are they readable text? If not, the speed is wrong: try another one here, and keep it as the log
  // speed of the board on the bench (its project's, or where that's overridden).
  import { api, type LogLine } from '../../lib/api';
  import { bench } from '../../lib/bench.svelte';
  import { live } from '../../lib/live.svelte';
  import { BAUDS } from '../../lib/projects';

  let { onok, run, busy }: { onok: (ok: boolean) => void; run: (fn: () => Promise<unknown>) => Promise<boolean>; busy: boolean } = $props();
  const u = $derived(live.status?.sources.uart);
  const recording = $derived(!!live.status?.session?.active);
  const good = $derived((u?.recent_bytes ?? 0) >= 20 && (u?.readable ?? 0) > 0.9);
  $effect(() => onok(good));
  let lines = $state<LogLine[]>([]);
  let kept = $state('');
  $effect(() => {
    const load = async () => {
      const total = live.status?.sources.uart?.lines ?? 0;
      if (total) lines = await api.sourceLines('uart', Math.max(-1, total - 6), 5).catch(() => []);
    };
    void load();
    const t = setInterval(load, 1500);
    return () => clearInterval(t);
  });
  const speeds = $derived(u && !BAUDS.includes(u.baud) ? [...BAUDS, u.baud].sort((a, b) => a - b) : BAUDS);
  const set = (baud: number) => run(async () => {
    kept = '';
    await api.setBaud('uart', baud);
    await live.pollStatus();
  });
  const logBaud = $derived(bench.now?.settings.log_baud);
  async function keep() {
    if (!u || !bench.now) return;
    const baud = u.baud, b = bench.now;
    await run(async () => {
      const v = await api.projectStreams(b.project.id, b.revision.id);
      const from = v.levels.find((l) => l.level === 'controller' && l.id === b.controller.id)?.log_baud_from ?? 'project';
      const lv = v.levels.find((l) => l.level === from && (from !== 'controller' || l.id === b.controller.id));
      if (!lv) throw new Error('the log speed of this board was not found');
      await api.setProjectStreams(b.project.id, { level: lv.level, id: lv.id, streams: lv.set, log_baud: baud }, b.revision.id);
      await bench.load();
      kept = `${baud} baud is the log speed of ${lv.name} now.`;
    });
  }
</script>

<p>Reset the board, or wait for it to print something.</p>
<div class="row">
  <label class="row">Speed
    <select class="input" value={u?.baud} disabled={busy || recording || !u} onchange={(e) => set(Number((e.target as HTMLSelectElement).value))}>
      {#each speeds as b (b)}<option value={b}>{b} baud</option>{/each}
    </select></label>
  {#if recording}<span class="muted">A session is recording: the speed stays.</span>
  {:else if u && bench.now && logBaud && u.baud !== logBaud}<button class="btn small" type="button" disabled={busy} onclick={keep}>Keep {u.baud} for {bench.now.project.name}</button>
  {:else if u && !bench.now}<span class="muted small">Only until a board is put on the bench: its project has the log speed.</span>{/if}
</div>
{#if kept}<p class="ok" role="status">{kept}</p>{/if}
<p role="status" class:ok={good} class:warn={u?.readable != null && !good}>
  {#if u?.readable == null}Nothing came in during the last 10 seconds.
  {:else if good}✓ {u.recent_bytes} bytes in the last 10 seconds, readable text.
  {:else if u.readable > 0.9}{u.recent_bytes} bytes in the last 10 seconds so far.
  {:else}{u.recent_bytes} bytes in the last 10 seconds, {Math.round(u.readable * 100)} % of it text: try another speed.{/if}
</p>
{#if lines.length}<pre class="mono">{lines.map((l) => l.text).join('\n')}</pre>{/if}

<style>
  p { margin: 0; }
  .row { display: flex; gap: 8px 12px; align-items: center; flex-wrap: wrap; }
  .input { width: auto; }
  .small { font-size: var(--fs-small); }
  .ok { color: var(--ok); }
  .warn { color: var(--warn); }
  pre { margin: 0; padding: 8px 10px; border-radius: var(--r-control); background: var(--raised); font-size: var(--fs-small); overflow-x: auto; max-width: 100%; }
</style>
