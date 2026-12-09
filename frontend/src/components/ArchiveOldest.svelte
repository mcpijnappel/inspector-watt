<script lang="ts">
  // Next to the disk warning: "Archive the oldest N recordings (frees about X GB)", the same step as by hand anywhere
  // (never the running recording, Scratch, or a pinned one). With the archive off it says so and points to the switch.
  import { api, type ComputerWarning } from '../lib/api';
  import { archive } from '../lib/archive.svelte';
  import { oldestLabel } from '../lib/archivewords';

  let { offer, ondone }: { offer: NonNullable<ComputerWarning['archive']>; ondone?: () => void } = $props();
  let busy = $state(false);
  let said = $state('');

  async function go() {
    busy = true;
    said = '';
    try {
      const r = await api.archiveOldest(offer.n);
      said = r.queued.length ? `${r.queued.length} on the way to the share.` : 'Nothing could go.';
      await archive.poke();
      ondone?.();
    } catch (e) {
      said = (e as Error).message;
    } finally {
      busy = false;
    }
  }
</script>

{#if offer.on}
  <div class="arch">
    <button class="btn small" type="button" disabled={busy} onclick={go}>{oldestLabel(offer.n, offer.bytes)}</button>
    {#if said}<span class="said" role="status">{said}</span>{/if}
  </div>
{:else}
  <span class="said">Archiving the oldest {offer.n === 1 ? 'recording' : `${offer.n} recordings`} would free about {(offer.bytes / 1e9).toFixed(1)} GB, but the archive is off:
    <a href="#/settings/backups">Settings → Backups</a></span>
{/if}

<style>
  .arch { display: flex; flex-wrap: wrap; align-items: center; gap: 6px 10px; }
  .said { font-size: var(--fs-small); color: var(--muted); }
  a { color: var(--accent); text-decoration: none; }
  a:hover { text-decoration: underline; }
  @media (pointer: coarse) { a { display: inline-flex; align-items: center; min-height: 44px; } }
</style>
