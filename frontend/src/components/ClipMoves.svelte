<script lang="ts">
  // "Move 1 clip: ch 1 (SDA) from D4 to J1-3" with Moved: the board on the bench (or its pin map) puts a signal
  // elsewhere than its clip sat. In the bench menu and on Live. Goes away after Moved, or by itself when the bus decodes
  // from the new place; nothing is blocked.
  import { bench } from '../lib/bench.svelte';
  import { clips } from '../lib/clips.svelte';
  import { movesText } from '../lib/clipwords';

  /** menu: as a row of the bench menu. */
  let { menu = false }: { menu?: boolean } = $props();
  $effect(() => clips.use());
  // another board on the bench: its list now, not at the next poll
  let seen: number | null | undefined;
  $effect(() => {
    const id = bench.controllerId;
    if (seen !== undefined && id !== seen) void clips.load();
    seen = id;
  });
  const moves = $derived(clips.w?.moves ?? []);
  const t = $derived(movesText(moves));
</script>

{#if moves.length}
  <div class="mv" class:menu role="status">
    <span class="txt"><strong>{t.head}</strong> {t.list.join(', ')}.</span>
    <button class="btn small" type="button" disabled={clips.busy} onclick={() => clips.moved()}>Moved</button>
    {#if clips.error}<span class="bad">{clips.error}</span>{/if}
  </div>
{/if}

<style>
  .mv { display: flex; flex-wrap: wrap; align-items: center; gap: 8px 12px; padding: 10px 14px; border-radius: var(--r-panel); border: 1px solid var(--line); background: var(--panel); color: var(--text); font-size: var(--fs-body); text-align: left; }
  .mv.menu { margin: 4px 16px 6px; padding: 8px 10px; background: var(--raised); border-color: transparent; font-size: var(--fs-small); }
  .txt { flex: 1 1 240px; min-width: 0; overflow-wrap: anywhere; }
  .bad { color: var(--rec); flex: 1 1 100%; }
</style>
