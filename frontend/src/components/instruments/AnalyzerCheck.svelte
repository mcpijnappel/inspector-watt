<script lang="ts">
  // Edges on each wired pin in the last second: a pin that never changes is wired wrong, or has nothing to say.
  import { api, type AnalyzerEdges, type ModuleInfo } from '../../lib/api';

  let { onok }: { onok: () => void } = $props();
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
    if (all) onok();
  });
</script>

<p>Let the board do something (reset it): every wired pin should change. The buses are quiet while it sleeps.</p>
{#if error}<p class="bad">{error}</p>{/if}
{#if edges && rows.length}
  <div class="s-tablewrap"><table class="s-table">
    <thead><tr><th>Signal</th><th>Pin</th><th class="num">Edges/s</th><th>Seen</th></tr></thead>
    <tbody>
      {#each rows as r (r.label)}
        <tr><td>{r.label}</td><td class="mono">{r.pin}</td><td class="mono num">{edges.pins[r.pin]?.edges ?? 0}</td>
          <td class:ok={most[r.pin] > 0} class:muted={!(most[r.pin] > 0)}>{most[r.pin] > 0 ? '✓' : '–'}</td></tr>
      {/each}
    </tbody>
  </table></div>
  <p class="muted">I2C wired the wrong way round (SDA and SCL swapped) also shows edges. Swapped, the Bus panel on Live finds only one-bit addresses and no data.</p>
{:else if !error}<p class="muted">{rows.length || !m ? 'Looking…' : 'No pin is wired yet: the step before.'}</p>{/if}

<style>
  p { margin: 0; }
  .ok { color: var(--ok); }
  .bad { color: var(--rec); }
</style>
