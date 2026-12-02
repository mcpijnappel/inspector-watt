<script lang="ts">
  // The analyzer guide's "Wire it": the clip list for the board on the bench (which channel goes where on it), then which
  // signal each channel reads: the module's own wiring settings (they're the bench's, never a project's).
  import ClipList from '../ClipList.svelte';
  import { api, type ModuleInfo } from '../../lib/api';
  import { chName } from '../../lib/buswords';
  import { clips } from '../../lib/clips.svelte';

  let { run, busy }: { run: (fn: () => Promise<unknown>) => Promise<boolean>; busy: boolean } = $props();
  let m = $state<ModuleInfo | null>(null);
  const load = async () => (m = (await api.modules()).find((x) => x.name === 'analyzer') ?? null);
  $effect(() => void load().catch(() => {}));
  const wiring = $derived(m?.module?.settings.filter((s) => s.group === 'wiring') ?? []);
  const set = (key: string, value: string) => run(async () => {
    if (m) m.values = await api.setModuleSettings('analyzer', { [key]: value });
    await clips.load();
  });
</script>

{#if m?.module}
  <ClipList />
  <p>Which signal each analyzer channel reads. Ground is always needed. These stay the same for every board: the list above works out where each clip goes.</p>
  <div class="pins">
    {#each wiring as s (s.key)}
      <label class="pin"><span class="muted small">{s.label}</span>
        <select class="input" value={m.values[s.key]} disabled={busy} onchange={(e) => set(s.key, (e.target as HTMLSelectElement).value)}>
          {#each s.choices ?? [] as c (c)}<option value={c}>{chName(c)}</option>{/each}
        </select></label>
    {/each}
  </div>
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
