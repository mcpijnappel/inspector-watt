<script lang="ts">
  // Import… from one install folder: single recordings, Backed up / Archived / Deleted. Each comes in whole with a
  // new number, under its project when there's one of that name here, else Scratch (restore.py import_items). One
  // that's here already (same start time) can't be picked.
  import { api, type ShareFolderDetail, type ShareItem, type ShareWhere } from '../../lib/api';
  import { size } from '../../lib/backupwords';
  import { restoring } from '../../lib/restore.svelte';
  import { importLabel, itemSub, WHERE_HINT, WHERE_WORD } from '../../lib/restorewords';
  import Dialog from '../Dialog.svelte';

  let { folder, onclose, onstarted }: { folder: string; onclose: () => void; onstarted: () => void } = $props();

  let d = $state<ShareFolderDetail | null>(null);
  let error = $state('');
  let busy = $state(false);
  let tab = $state<ShareWhere>('recordings');
  let ticked = $state<Record<string, boolean>>({});

  $effect(() => {
    api.shareInstall(folder).then((r) => {
      d = r;
      tab = (['recordings', 'archive', 'bin'] as ShareWhere[]).find((w) => r.items.some((i) => i.where === w)) ?? 'recordings';
    }, (e) => (error = (e as Error).message));
  });

  const key = (i: ShareItem) => `${i.where}/${i.name}`;
  const TABS: ShareWhere[] = ['recordings', 'archive', 'bin'];
  const shown = $derived(d ? d.items.filter((i) => i.where === tab) : []);
  const picked = $derived(d ? d.items.filter((i) => ticked[key(i)]) : []);
  const count = (w: ShareWhere) => d?.items.filter((i) => i.where === w).length ?? 0;

  async function go() {
    busy = true;
    error = '';
    try {
      await restoring.importItems(folder, picked.map((i) => ({ where: i.where, name: i.name })));
      onstarted();
    } catch (e) {
      error = (e as Error).message;
    } finally {
      busy = false;
    }
  }
</script>

<Dialog title="Import from {folder}" {busy} {onclose}>
  {#if !d && !error}
    <p class="muted">Reading {folder}'s folder…</p>
  {:else if d}
    <div class="seg" role="group" aria-label="Which recordings">
      {#each TABS as w (w)}
        <button type="button" aria-pressed={tab === w} onclick={() => (tab = w)}>{WHERE_WORD[w]} <span class="n mono">{count(w)}</span></button>
      {/each}
    </div>
    <p class="small muted">{WHERE_HINT[tab]} An import brings it whole, with a new number.</p>
    {#if !shown.length}
      <p class="muted small">None.</p>
    {:else}
      <ul class="rows" aria-label={WHERE_WORD[tab]}>
        {#each shown as i (key(i))}
          <li class:here={i.here}>
            <label>
              <input type="checkbox" bind:checked={ticked[key(i)]} disabled={i.here || busy} />
              <span class="t">{i.title}</span>
              <span class="sz mono small">{size(i.bytes)}</span>
              <span class="sub small faint">{#each itemSub(i) as s (s)}<span>{s}</span>{/each}</span>
            </label>
          </li>
        {/each}
      </ul>
    {/if}
  {/if}
  {#if error}<div class="s-banner" role="alert">{error}</div>{/if}

  {#snippet foot()}
    {#if d}<span class="small muted free">{picked.length} picked · free here <span class="mono">{size(d.here.free)}</span></span>{/if}
    <button class="btn ghost" type="button" disabled={busy} onclick={onclose}>Cancel</button>
    <button class="btn primary" type="button" disabled={busy || !picked.length} onclick={go}>{busy ? 'Starting…' : importLabel(picked)}</button>
  {/snippet}
</Dialog>

<style>
  .seg { align-self: flex-start; flex-wrap: wrap; }
  .seg .n { color: var(--faint); margin-left: 4px; font-size: var(--fs-small); }
  .rows { list-style: none; margin: 0; padding: 0; max-height: 46vh; overflow-y: auto; border: 1px solid var(--line); border-radius: var(--r-control); }
  .rows li + li { border-top: 1px solid var(--line); }
  .rows label { display: grid; grid-template-columns: 18px minmax(0, 1fr) auto; grid-template-areas: 'box t sz' '. sub sub'; gap: 2px 10px; padding: 8px 10px; cursor: pointer; align-items: center; }
  .rows li.here label { cursor: default; color: var(--muted); }
  .rows input { grid-area: box; width: 16px; height: 16px; accent-color: var(--accent); }
  .t { grid-area: t; overflow-wrap: anywhere; }
  .sz { grid-area: sz; color: var(--muted); white-space: nowrap; }
  .sub { grid-area: sub; display: flex; flex-wrap: wrap; gap: 0 12px; }
  .free { margin-right: auto; align-self: center; }
</style>
