<script lang="ts">
  // "More" next to a session's title: what you can do with the whole session. What isn't possible now says why. Delete asks
  // first, in the same menu.
  import { api, type SessionDetail } from '../../lib/api';
  import { archive } from '../../lib/archive.svelte';
  import { archivedOf, gb, whyNot } from '../../lib/archivewords';
  import { binNote } from '../../lib/backupwords';
  import { WHILE_RECORDING } from '../../lib/bundlewords';
  import { computer } from '../../lib/computer.svelte';
  import { live } from '../../lib/live.svelte';
  import { menuKeys } from '../../lib/menukeys';
  import { outside } from '../../lib/outside';
  import { place } from '../../lib/place';
  import { scratchProject } from '../../lib/scratch.svelte';
  import Icon from './Icon.svelte';

  let { s, rulesWhy, onrules, onedit, onmove, onarchive, ondelete }: {
    s: SessionDetail;
    /** Why its phase rules can't be edited here; empty: they can. */
    rulesWhy: string;
    onrules: () => void;
    onedit: () => void;
    onmove: () => void;
    /** Archive it, or fetch it back. */
    onarchive: () => void;
    ondelete: () => void;
  } = $props();

  let open = $state(false);
  let asking = $state(false);
  let root: HTMLElement;
  function close() {
    open = asking = false;
  }
  function pick(fn: () => void) {
    close();
    fn();
  }

  const archived = $derived(archivedOf(s.config));
  const busy = $derived(archive.pending(s.id));
  const running = $derived(s.status === 'running');
  const rawBytes = $derived(Object.values(s.raw ?? {}).reduce((a, r) => a + (r.bytes ?? 0), 0));
  const cant = $derived(archived ? null : whyNot({ ...s, raw_bytes: rawBytes }, scratchProject()?.id));
  const archiveOff = $derived(archive.now != null && !archive.now.settings.enabled);
  const exportWhy = $derived(archived ? 'Its full-rate files are on the share: Fetch back all first' : running || live.status?.session?.active ? WHILE_RECORDING : '');
  const bin = $derived(binNote(computer.now?.backup, s.project_id != null && s.project_id === scratchProject()?.id, !!archived));
</script>

{#snippet item(label: string, hint: string, off: boolean, fn: () => void, danger = false)}
  <button role="menuitem" type="button" class:danger disabled={off} onclick={fn}>{label}{#if hint}<span class="hint">{hint}</span>{/if}</button>
{/snippet}

<div class="anchor" bind:this={root}>
  <button class="btn" type="button" aria-haspopup="menu" aria-expanded={open} onclick={() => (open ? close() : (open = true))}><Icon name="more" size={18} />More</button>
  {#if open}
    <div class="popover menu" role={asking ? 'alertdialog' : 'menu'} aria-label={asking ? 'Delete this session' : 'This session'} use:place use:menuKeys
      use:outside={(e) => { if (e instanceof KeyboardEvent || !root.contains(e?.target as Node)) close(); }}>
      {#if asking}
        <div class="ask">
          <strong>Delete #{s.id} for good?</strong>
          {#if bin}<span class="hint">{bin}</span>{/if}
          <!-- svelte-ignore a11y_autofocus -->
          <div class="acts"><button class="btn small ghost" type="button" autofocus onclick={close}>Cancel</button><button class="btn small danger" type="button" onclick={() => pick(ondelete)}>Delete</button></div>
        </div>
      {:else}
        {@render item('Phase rules', rulesWhy, !!rulesWhy, () => pick(onrules))}
        {@render item('Edit name and notes', '', false, () => pick(onedit))}
        {@render item('Move…', running ? 'Stop the recording first' : 'To another project, revision or controller', running, () => pick(onmove))}
        {#if busy}{@render item(busy === 'fetch' ? 'Fetching back…' : busy === 'step_down' ? 'Dropping 10 ms…' : 'Archiving…', '', true, close)}
        {:else if archived}{@render item('Fetch back all', `Its full-rate files${archived.only_1s === true ? ' and 10 ms summary' : ''}, ${gb(archived.bytes)} from the share`, false, () => pick(onarchive))}
        {:else}{@render item('Archive', cant ?? (archiveOff ? 'The archive is off' : `Its full-rate files go to the share: frees ${gb(rawBytes)}. Summaries, logs and phases stay.`), !!cant || archiveOff, () => pick(onarchive))}
          {#if archiveOff && !cant}<a class="more" role="menuitem" href="#/settings/backups" onclick={close}>Switch it on in Settings → Backups</a>{/if}{/if}
        {#if exportWhy}{@render item('Export', exportWhy, true, close)}
        {:else}<a role="menuitem" href={api.exportHref(s.id)} download onclick={close}>Export<span class="hint">One .zip file, to import on another tracker or keep</span></a>{/if}
        <span class="sep" role="separator"></span>
        {@render item('Delete…', running ? 'Stop the recording first' : '', running, () => (asking = true), true)}
      {/if}
    </div>
  {/if}
</div>

<style>
  .anchor { position: relative; flex: none; }
  .menu { width: 290px; padding: 6px 0; display: flex; flex-direction: column; }
  .menu > button, .menu > a { display: flex; flex-direction: column; justify-content: center; gap: 2px; min-height: 40px; padding: 6px 14px; border: 0; background: transparent; color: var(--text); font-weight: 500; text-align: left; text-decoration: none; cursor: pointer; }
  .menu > button:hover:not(:disabled), .menu > a:hover { background: var(--raised); }
  .menu > button:disabled { color: var(--faint); cursor: default; }
  .menu > .danger:not(:disabled) { color: var(--rec); }
  .menu > a.more { min-height: 24px; padding-top: 0; font-size: var(--fs-small); color: var(--accent); }
  .menu :focus-visible { outline-offset: -2px; }
  .sep { flex: none; height: 1px; margin: 6px 0; background: var(--line); }
  .ask { display: flex; flex-direction: column; gap: 8px; padding: 8px 14px; }
  .acts { display: flex; gap: 8px; }
  @media (pointer: coarse) { .menu > button, .menu > a, .menu > a.more { min-height: 44px; } }
</style>
