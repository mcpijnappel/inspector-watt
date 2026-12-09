<script lang="ts">
  // Settings → Backups, under Share: Restore and import (restore.py, docs/backups.md "Restore"). Lists every install
  // folder on the share; Restore… brings one back here (everything, settings only, or what's missing), Import… picks
  // single recordings from any of them. While one runs the card shows it, with Stop after this one; after an api restart
  // it goes on by itself.
  import { untrack } from 'svelte';
  import { api, type ShareFolders } from '../../lib/api';
  import { restoring } from '../../lib/restore.svelte';
  import { blockedWhy, doneText, installFacts, progressFraction, progressLine, resultLine } from '../../lib/restorewords';
  import ImportPicker from './ImportPicker.svelte';
  import RestoreDialog from './RestoreDialog.svelte';

  let { shareSet }: { shareSet: boolean } = $props();

  $effect(() => restoring.watch());

  let list = $state<ShareFolders | null>(null);
  let reading = $state(false);
  let error = $state('');
  let busy = $state(false);
  let open = $state<{ what: 'restore' | 'import'; folder: string } | null>(null);

  async function read() {
    reading = true;
    error = '';
    try {
      list = await api.shareInstalls();
    } catch (e) {
      error = (e as Error).message;
    } finally {
      reading = false;
    }
  }

  const job = $derived(restoring.now?.job ?? null);
  const running = $derived(!!restoring.now?.running);
  const here = $derived(restoring.now?.here ?? list?.here);
  const why = $derived(blockedWhy(!!here?.recording, running));
  const top = $derived(job ? resultLine(job) : null);
  const frac = $derived(job && running ? progressFraction(job) : 0);

  // when a job ends, read the list again, so "here already" and the counts are right
  let wasRunning = false;
  $effect(() => {
    if (running) wasRunning = true;
    else if (wasRunning) {
      wasRunning = false;
      if (untrack(() => list)) void read();
    }
  });

  async function act(fn: () => Promise<void>) {
    busy = true;
    error = '';
    try {
      await fn();
    } catch (e) {
      error = (e as Error).message;
    } finally {
      busy = false;
    }
  }
  function started() {
    open = null;
  }
</script>

<section class="panel s-card" aria-label="Restore and import">
  <div class="head">
    <h3 class="s-label">Restore and import</h3>
    <span class="spacer"></span>
    {#if shareSet}
      <button class="btn small ghost" type="button" disabled={reading} onclick={read}>{reading ? 'Reading the share…' : list ? 'Read the share again' : 'Read the share'}</button>
    {/if}
  </div>

  {#if job && top}
    <div class="job" aria-live="polite">
      <div class="jhead">
        <span class="dot {top.state === 'busy' ? 'pulse' : top.state}" aria-hidden="true"></span>
        <span class="s-label">{top.text}</span>
        <span class="spacer"></span>
        {#if running}
          <button class="btn small" type="button" disabled={busy || job.stop} onclick={() => act(restoring.stop)}>{job.stop ? 'Stops after this one…' : 'Stop after this one'}</button>
        {:else if job.result === 'stopped' || job.result === 'failed' || job.result === 'partial'}
          <button class="btn small" type="button" disabled={busy || !!why} title={why ?? ''} onclick={() => act(restoring.goOn)}>Go on</button>
        {/if}
      </div>
      {#if running}
        <p class="small muted mono">{progressLine(job)}</p>
        <div class="bar" role="progressbar" aria-label={job.kind === 'import' ? 'Imported' : 'Restored'} aria-valuemin="0" aria-valuemax="100" aria-valuenow={Math.round(frac * 100)}>
          <i style:width="{frac * 100}%"></i>
        </div>
        <p class="small faint">Backups, the archive and recording wait until it's done. It goes on by itself after a restart.</p>
      {:else}
        <p class="small">{doneText(job)}</p>
      {/if}
    </div>
  {/if}

  {#if !shareSet}
    <p class="muted small">Pick a share above and Save it first. Then this lists every install's folder there, to restore one here or import single recordings from it.</p>
  {:else if !list}
    <p class="muted small">Restore brings an install back here from its folder on the share, for example onto a new SD card. Import picks single recordings from any install's folder.
      Reading the share opens every recording's summary once; on a big share that takes a minute.</p>
  {:else if !list.installs.length}
    <p class="muted small">No install folders in <code>{list.where}</code> yet.</p>
  {:else}
    <ul class="installs" aria-label="Install folders on the share">
      {#each list.installs as i (i.folder)}
        <li>
          <div class="who">
            <span class="name mono">{i.folder}</span>
            {#if i.mine}<span class="chip">this install</span>{/if}
            {#if i.archive_only}<span class="chip">archive only</span>{/if}
          </div>
          <div class="facts small muted">{#each installFacts(i) as f (f)}<span>{f}</span>{/each}</div>
          <div class="acts">
            <button class="btn small" type="button" disabled={!!why || busy} title={why ?? ''} onclick={() => (open = { what: 'import', folder: i.folder })}>Import…</button>
            <button class="btn small" type="button" disabled={!!why || busy} title={why ?? ''} onclick={() => (open = { what: 'restore', folder: i.folder })}>Restore…</button>
          </div>
        </li>
      {/each}
    </ul>
    {#if why && !running}<p class="small muted">{why}</p>{/if}
  {/if}
  {#if error || restoring.error}<div class="s-banner" role="alert">{error || restoring.error}</div>{/if}
</section>

{#if open?.what === 'restore'}
  <RestoreDialog folder={open.folder} onclose={() => (open = null)} onstarted={started} />
{:else if open?.what === 'import'}
  <ImportPicker folder={open.folder} onclose={() => (open = null)} onstarted={started} />
{/if}

<style>
  .head, .jhead { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; }
  .head h3 { margin: 0; }
  .job { display: flex; flex-direction: column; gap: 8px; padding-bottom: 12px; border-bottom: 1px solid var(--line); }
  .bar { height: 6px; border-radius: 999px; background: var(--raised); overflow: hidden; }
  .bar i { display: block; height: 100%; background: var(--accent); }
  @media (prefers-reduced-motion: no-preference) { .bar i { transition: width 0.4s; } }
  .installs { list-style: none; margin: 0; padding: 0; display: flex; flex-direction: column; }
  .installs li { display: grid; grid-template-columns: minmax(0, 1fr) auto; grid-template-areas: 'who acts' 'facts acts'; gap: 4px 12px; padding: 10px 0; align-items: center; }
  .installs li + li { border-top: 1px solid var(--line); }
  .who { grid-area: who; display: flex; align-items: center; gap: 8px; flex-wrap: wrap; }
  .name { font-weight: 600; }
  .facts { grid-area: facts; display: flex; flex-wrap: wrap; gap: 2px 14px; }
  .acts { grid-area: acts; display: flex; gap: 8px; }
  code { font-family: var(--mono); font-size: var(--fs-small); overflow-wrap: anywhere; }
  @media (max-width: 560px) {
    .installs li { grid-template-columns: minmax(0, 1fr); grid-template-areas: 'who' 'facts' 'acts'; }
  }
</style>
