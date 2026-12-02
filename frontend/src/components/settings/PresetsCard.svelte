<script lang="ts">
  // The record presets (Settings › Measurement & safety): what each one sets, and deleting them. They're made from the
  // Record menu.
  import { api, type Preset } from '../../lib/api';

  let presets = $state<Preset[]>([]);
  let confirm = $state<number | null>(null);
  let error = $state('');

  async function load() {
    try {
      presets = await api.presets();
    } catch (e) {
      error = (e as Error).message;
    }
  }
  $effect(() => void load());

  async function remove(id: number) {
    confirm = null;
    error = '';
    try {
      await api.deletePreset(id);
    } catch (e) {
      error = (e as Error).message;
    }
    await load();
  }
  function summary(c: Preset['config']): string {
    const parts: string[] = [c.kind ?? 'detail'];
    if (c.battery) parts.push(`battery ${c.battery.chemistry} ${c.battery.mode === 'charge' ? `${c.battery.capacity_mah} mAh` : `${c.battery.sweep_min} min sweep`}`);
    else if (c.voltage_mv) parts.push(`${(c.voltage_mv / 1000).toFixed(2)} V`);
    if (c.wake_threshold_ua) parts.push(`wake ≥ ${c.wake_threshold_ua / 1000} mA`);
    if (c.uart_baud) parts.push(`${c.uart_baud} baud`);
    if (c.max_duration_s) parts.push(`stop after ${c.max_duration_s / 60} min`);
    return parts.join(' · ');
  }
</script>

<h3 class="s-sub">Record presets</h3>
<p class="s-note">Made from the Record menu: Record ▾ → other settings → Save as preset.</p>
{#if error}<div class="s-banner">{error}</div>{/if}
{#if presets.length}
  <section class="panel list" aria-label="Record presets">
    {#each presets as p (p.id)}
      <div class="row">
        <div class="txt"><strong>{p.name}</strong><span class="muted small">{summary(p.config)}</span></div>
        {#if confirm === p.id}
          <button class="btn small danger" type="button" onclick={() => remove(p.id)}>Delete</button>
          <button class="btn small ghost" type="button" onclick={() => (confirm = null)}>Cancel</button>
        {:else}
          <button class="btn small ghost" type="button" aria-label="Delete {p.name}" onclick={() => (confirm = p.id)}>Delete</button>
        {/if}
      </div>
    {/each}
  </section>
{:else}
  <p class="faint small">No presets yet.</p>
{/if}

<style>
  .list { display: flex; flex-direction: column; }
  .row { display: flex; flex-wrap: wrap; align-items: center; gap: 8px; padding: 12px 16px; }
  .row + .row { border-top: 1px solid var(--line); }
  .txt { display: flex; flex-direction: column; gap: 4px; flex: 1; min-width: 0; }
</style>
