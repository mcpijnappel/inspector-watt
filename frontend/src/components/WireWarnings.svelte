<script lang="ts">
  // The analyzer's wires don't look right: I2C's two are swapped (with the button that swaps them in the settings), or its
  // log isn't readable text. On Live, in the Record menu and in the analyzer's guide. Nothing changes by itself.
  import { bench } from '../lib/bench.svelte';
  import { chName, swappedText } from '../lib/buswords';
  import { live } from '../lib/live.svelte';
  import { tabHref } from '../lib/router.svelte';
  import { wires } from '../lib/wires.svelte';

  /** later: with "Not now". */
  let { later = false }: { later?: boolean } = $props();
  $effect(() => wires.use());
  const i = $derived(wires.found.swapped);
  const u = $derived(wires.found.unreadable);
  const recording = $derived(!!live.status?.session?.active);
</script>

{#if i && !(later && wires.isHidden(i))}
  <div class="wire" role="status">
    <span class="txt"><strong>I2C SDA and SCL look swapped.</strong> {swappedText(i)}{#if recording}{' '}Swapped now, this recording decodes right from then on; what it has stays as it is.{/if}</span>
    <span class="acts">
      <button class="btn small primary" type="button" disabled={wires.busy} onclick={() => wires.swap(i)}>Swap in the settings</button>
      {#if later}<button class="btn small" type="button" onclick={() => wires.hide(i)}>Not now</button>{/if}
    </span>
    {#if wires.error}<span class="bad">{wires.error}</span>{/if}
  </div>
{:else if wires.note && !i}
  <div class="wire note" role="status">{wires.note}</div>
{/if}
{#if u}
  <div class="wire" role="status">
    <span class="txt"><strong>The log on {chName(u.pin)} isn't readable text</strong> ({u.baud} baud). Check its speed{#if bench.now}: <a href={tabHref(bench.now.project.id, 'hardware', bench.now.revision.id)}>Hardware › Logs & buses</a>{/if}, and that the clip is on the board's TX.</span>
  </div>
{/if}

<style>
  .wire { display: flex; flex-wrap: wrap; align-items: center; gap: 8px 12px; padding: 10px 14px; border-radius: var(--r-panel); border: 1px solid var(--warn); background: var(--warn-bg); color: var(--text); font-size: var(--fs-body); text-align: left; }
  .wire strong { color: var(--warn); }
  .wire.note { border-color: var(--line); background: var(--panel); }
  .txt { flex: 1 1 280px; min-width: 0; }
  .acts { display: flex; flex-wrap: wrap; gap: 8px; }
  .bad { color: var(--rec); flex: 1 1 100%; }
</style>
