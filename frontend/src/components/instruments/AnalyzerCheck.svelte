<script lang="ts">
  // Edges on each wired channel in the last second (one that never changes is wired wrong, or has nothing to say), and what
  // the check of the wires says: I2C the right way round, the log readable.
  import { api, type AnalyzerEdges, type ModuleInfo } from '../../lib/api';
  import { chName, results } from '../../lib/buswords';
  import { wires } from '../../lib/wires.svelte';

  let { onok }: { onok: () => void } = $props();
  $effect(() => wires.use());
  const found = $derived(results(wires.check));
  let m = $state<ModuleInfo | null>(null);
  let edges = $state<AnalyzerEdges | null>(null);
  let error = $state('');
  /** The most edges a pin had since this opened (a board only talks now and then). */
  let most = $state<Record<string, number>>({});
  $effect(() => {
    let gone = false;
    const load = async () => {
      try {
        m ??= (await api.modules()).find((x) => x.name === 'analyzer') ?? null;
        const e = await api.analyzerEdges();
        if (gone) return;
        edges = e;
        error = '';
        most = Object.fromEntries(Object.entries(e.pins).map(([p, v]) => [p, Math.max(v.edges, most[p] ?? 0)]));
      } catch (e) {
        error = (e as Error).message;
      }
    };
    void load();
    const t = setInterval(load, 1000);
    return () => { gone = true; clearInterval(t); };
  });
  const rows = $derived((m?.module?.settings ?? []).filter((s) => s.group === 'wiring' && m!.values[s.key] !== 'off')
    .map((s) => ({ label: s.label, pin: String(m!.values[s.key]) })));
  const all = $derived(rows.length > 0 && rows.every((r) => most[r.pin] > 0));
  $effect(() => {
    if (all && !wires.found.swapped && !wires.found.unreadable) onok();
  });
</script>

<p>Let the board do something (reset it): every wired channel should change. The buses are quiet while it sleeps.</p>
{#if error}<p class="bad">{error}</p>{/if}
{#if edges && rows.length}
  <div class="s-tablewrap"><table class="s-table">
    <thead><tr><th>Signal</th><th>Channel</th><th class="num">Edges/s</th><th>Seen</th></tr></thead>
    <tbody>
      {#each rows as r (r.label)}
        <tr><td>{r.label}</td><td class="mono">{chName(r.pin)}</td><td class="mono num">{edges.pins[r.pin]?.edges ?? 0}</td>
          <td class:ok={most[r.pin] > 0} class:muted={!(most[r.pin] > 0)}>{most[r.pin] > 0 ? '✓' : '–'}</td></tr>
      {/each}
    </tbody>
  </table></div>
  {#if found.length}
    <div class="s-tablewrap"><table class="s-table">
      <thead><tr><th>Bus</th><th>Channels</th><th>Looks right</th></tr></thead>
      <tbody>
        {#each found as r (r.label)}
          <tr><td>{r.label}</td><td class="mono">{r.channels}</td><td class:ok={r.tone === 'ok'} class:warn={r.tone === 'warn'} class:muted={!r.tone}>{r.text}</td></tr>
        {/each}
      </tbody>
    </table></div>
    <p class="muted">I2C that's wired the wrong way round shows edges too: what tells is whether its messages fit. That takes about 20 of them.</p>
  {/if}
{:else if !error}<p class="muted">{rows.length || !m ? 'Looking…' : 'No channel is wired yet: the step before.'}</p>{/if}

<style>
  p { margin: 0; }
  .ok { color: var(--ok); }
  .warn { color: var(--warn); }
  .bad { color: var(--rec); }
</style>
