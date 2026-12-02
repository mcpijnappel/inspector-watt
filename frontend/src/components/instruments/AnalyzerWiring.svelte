<script lang="ts">
  // Which of the analyzer's channels is on which signal of the board: the module's own wiring settings.
  import { api, type ModuleInfo } from '../../lib/api';
  import { chName } from '../../lib/buswords';
  import Wiring, { type Wire } from './Wiring.svelte';

  let { run, busy }: { run: (fn: () => Promise<unknown>) => Promise<boolean>; busy: boolean } = $props();
  let m = $state<ModuleInfo | null>(null);
  const load = async () => (m = (await api.modules()).find((x) => x.name === 'analyzer') ?? null);
  $effect(() => void load().catch(() => {}));
  const wiring = $derived(m?.module?.settings.filter((s) => s.group === 'wiring') ?? []);
  const wires = $derived<Wire[]>([
    ...wiring.filter((s) => m!.values[s.key] !== 'off').map((s) => ({ from: chName(m!.values[s.key]), to: s.label.replace("UART (board's TX)", 'TX (its log)') })),
    { from: 'GND', to: 'GND', kind: 'ground' }]);
  const set = (key: string, value: string) => run(async () => {
    if (m) m.values = await api.setModuleSettings('analyzer', { [key]: value });
  });
</script>

{#if m?.module}
  <p>Pick the analyzer channel that each signal of the board is on. Ground is always needed.</p>
  <div class="pins">
    {#each wiring as s (s.key)}
      <label class="pin"><span class="muted small">{s.label}</span>
        <select class="input" value={m.values[s.key]} disabled={busy} onchange={(e) => set(s.key, (e.target as HTMLSelectElement).value)}>
          {#each s.choices ?? [] as c (c)}<option value={c}>{chName(c)}</option>{/each}
        </select></label>
    {/each}
  </div>
  <Wiring left="Analyzer" right="Board" {wires} />
  <p class="muted">3.3 V signals only. Its other settings (sample rate, decoding in recordings) are in <a href="#/settings/modules">Settings › Modules</a>.</p>
{:else}
  <p class="muted">The module isn't running: step 1.</p>
{/if}

<style>
  p { margin: 0; }
  .small { font-size: var(--fs-small); }
  .pins { display: grid; grid-template-columns: repeat(auto-fill, minmax(128px, 1fr)); gap: 8px; max-width: 75ch; }
  .pin { display: flex; flex-direction: column; gap: 3px; }
</style>
