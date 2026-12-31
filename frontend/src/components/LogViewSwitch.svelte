<script lang="ts">
  // Where the log is (Session and Live): under the line, or as a list. A phone always has the list.
  import { frame } from '../lib/frame.svelte';
  import { logview } from '../lib/logview.svelte';

  /** waiting: the board asks for something in its USB console, one of the list's tabs. */
  let { waiting = false }: { waiting?: boolean } = $props();
</script>

{#if !frame.phone}
  <div class="seg" role="group" aria-label="Where the log is">
    <button type="button" aria-pressed={logview.mode === 'rows'} title="Every line at its own moment, on the chart's time axis" onclick={() => logview.set('rows')}>Log under the line</button>
    <button type="button" aria-pressed={logview.mode === 'list'} title="All lines next to the chart, to search, filter and copy" onclick={() => logview.set('list')}>Log as a list{#if waiting && logview.mode !== 'list'}<span class="badge" role="img" aria-label="the USB menu is waiting"></span>{/if}</button>
  </div>
{/if}

<style>
  .badge { display: inline-block; width: 8px; height: 8px; margin-left: 6px; border-radius: 50%; background: var(--warn); }
</style>
