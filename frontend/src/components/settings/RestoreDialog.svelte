<script lang="ts">
  // Restore… for one install folder: Everything, Settings only or Missing recordings, from which snapshot, and on an
  // install that isn't empty, its folder name typed to replace it (restore.py plan()).
  import { api, type RestoreMode, type ShareFolderDetail } from '../../lib/api';
  import { size } from '../../lib/backupwords';
  import { restoring } from '../../lib/restore.svelte';
  import { modeLines, notEmptyText, snapshotLabel } from '../../lib/restorewords';
  import Dialog from '../Dialog.svelte';

  let { folder, onclose, onstarted }: { folder: string; onclose: () => void; onstarted: () => void } = $props();

  let d = $state<ShareFolderDetail | null>(null);
  let error = $state('');
  let busy = $state(false);
  let mode = $state<RestoreMode>('everything');
  let snap = $state<string>('');
  let typed = $state('');

  $effect(() => {
    api.shareInstall(folder).then((r) => {
      d = r;
      snap = r.snapshots_list[0]?.name ?? '';
      if (!r.newest) mode = 'everything';
    }, (e) => (error = (e as Error).message));
  });

  const MODES: [RestoreMode, string, string][] = [
    ['everything', 'Everything', 'settings and every recording'],
    ['settings', 'Settings only', 'roll the settings back; recordings here stay'],
    ['missing', 'Missing recordings', "only the ones that aren't here; nothing here changes"],
  ];
  const lines = $derived(d ? modeLines(d, mode) : []);
  const notEmpty = $derived(mode === 'everything' ? notEmptyText(d?.here) : null);
  const typedOk = $derived(!notEmpty || typed.trim().toLowerCase() === folder.toLowerCase());
  const missingN = $derived(d ? d.items.filter((i) => i.where !== 'bin' && !i.here).length : 0);
  const can = $derived(!!d && !busy && typedOk && (mode !== 'settings' || !!snap) && (mode !== 'missing' || missingN > 0));
  const label = $derived(busy ? 'Starting…' : mode === 'settings' ? 'Restore the settings' : mode === 'missing' ? `Bring back ${missingN}` : notEmpty ? 'Replace and restore' : 'Restore');

  async function go() {
    busy = true;
    error = '';
    try {
      await restoring.start({ folder, mode, snapshot: mode === 'missing' ? null : snap || null, confirm: notEmpty ? typed.trim() : null });
      onstarted();
    } catch (e) {
      error = (e as Error).message;
    } finally {
      busy = false;
    }
  }
</script>

<Dialog title="Restore from {folder}" {busy} {onclose}>
  {#if !d && !error}
    <p class="muted">Reading {folder}'s folder…</p>
  {:else if d}
    {#if d.archive_only}
      <p class="small muted">This folder has no settings: that install only used the archive. A restore brings its archived recordings back, under Scratch.</p>
    {/if}
    <div class="modes" role="radiogroup" aria-label="What to restore">
      {#each MODES as [m, name, sub] (m)}
        {@const off = m !== 'everything' && d.archive_only && m === 'settings'}
        <label class="opt" class:on={mode === m} class:off>
          <input type="radio" name="restore-mode" value={m} bind:group={mode} disabled={off || busy} />
          <span><b>{name}</b>: {sub}</span>
        </label>
      {/each}
    </div>
    <ul class="what" aria-label="What comes back">
      {#each lines as l (l.text)}
        <li><span>{l.text}</span>{#if l.sub}<span class="small faint">{l.sub}</span>{/if}</li>
      {/each}
      {#if mode === 'everything'}
        <li><span>Recordings keep their numbers. This install carries on backing up in {folder}'s folder.</span></li>
      {/if}
    </ul>
    {#if mode !== 'missing' && d.snapshots_list.length}
      <label class="field">Settings from
        <select class="input" bind:value={snap} disabled={busy}>
          {#each d.snapshots_list as s, i (s.name)}<option value={s.name}>{snapshotLabel(s, i === 0)}</option>{/each}
        </select>
      </label>
    {/if}
    {#if notEmpty}
      <div class="replace">
        <p class="small">{notEmpty} A restore deletes all of it first, recordings too, and puts {folder}'s in its place.</p>
        <label class="field">Type <b class="mono">{folder}</b> to replace this install
          <input class="input mono" bind:value={typed} autocomplete="off" spellcheck="false" disabled={busy} aria-invalid={!typedOk} />
        </label>
      </div>
    {/if}
  {/if}
  {#if error}<div class="s-banner" role="alert">{error}</div>{/if}

  {#snippet foot()}
    {#if d}<span class="small muted free">Free here <span class="mono">{size(d.here.free)}</span></span>{/if}
    <button class="btn ghost" type="button" disabled={busy} onclick={onclose}>Cancel</button>
    <button class="btn {notEmpty ? 'danger' : 'primary'}" type="button" disabled={!can} onclick={go}>{label}</button>
  {/snippet}
</Dialog>

<style>
  .modes { display: flex; flex-direction: column; gap: 6px; }
  .opt { display: flex; gap: 10px; align-items: flex-start; padding: 8px 10px; border: 1px solid var(--line); border-radius: var(--r-control); cursor: pointer; }
  .opt.on { border-color: var(--accent); background: var(--raised); }
  .opt.off { opacity: 0.5; cursor: default; }
  .opt input { margin-top: 3px; accent-color: var(--accent); }
  .what { margin: 0; padding-left: 18px; display: flex; flex-direction: column; gap: 6px; }
  .what li { display: flex; flex-direction: column; gap: 2px; }
  .field { display: flex; flex-direction: column; gap: 4px; font-size: var(--fs-small); color: var(--muted); }
  .field .input { color: var(--text); font-size: var(--fs-body); }
  .replace { display: flex; flex-direction: column; gap: 8px; padding: 10px 12px; border-radius: var(--r-control); border: 1px solid var(--rec); background: var(--rec-bg); }
  .free { margin-right: auto; align-self: center; }
  .btn.danger { background: var(--rec-strong); border-color: var(--rec-strong); color: #fff; }
</style>
