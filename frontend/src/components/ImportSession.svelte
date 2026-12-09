<script lang="ts">
  // Import a recording's zip (exported here or on another install). It gets a new number, and goes to the project,
  // revision and board with the same names here, else under Scratch (api bundle.py, docs/bundle.md). Not while a
  // recording runs. Afterwards it links to the recording, wherever it went.
  import { importSession } from '../lib/api';
  import { placedText, sentText, WHILE_RECORDING, type ImportResult } from '../lib/bundlewords';
  import { live } from '../lib/live.svelte';
  import { sessionHref } from '../lib/router.svelte';

  let { onclose, ondone }: { onclose: () => void; ondone: (r: ImportResult) => void } = $props();

  let file = $state<File | null>(null);
  let phase = $state<'pick' | 'upload' | 'adding' | 'done' | 'error'>('pick');
  let sent = $state(0);
  let total = $state(0);
  let result = $state<ImportResult | null>(null);
  let error = $state('');
  let stop: AbortController | null = null;
  const recording = $derived(!!live.status?.session?.active);
  const busy = $derived(phase === 'upload' || phase === 'adding');

  async function start(f: File) {
    file = f;
    phase = 'upload';
    sent = 0;
    total = f.size;
    error = '';
    result = null;
    stop = new AbortController();
    try {
      result = await importSession(f, (a, b) => {
        sent = a;
        total = b;
        if (a >= b) phase = 'adding';
      }, stop.signal);
      phase = 'done';
      ondone(result);
    } catch (e) {
      error = (e as Error).message;
      phase = 'error';
    } finally {
      stop = null;
    }
  }

  function picked(e: Event) {
    const input = e.currentTarget as HTMLInputElement;
    const f = input.files?.[0];
    input.value = ''; // the same file can be picked again after an error
    if (f) void start(f);
  }
</script>

<section class="panel imp" aria-labelledby="imp-title">
  <div class="panel-head">
    <h2 id="imp-title">Import a recording</h2>
    <span class="spacer"></span>
    <button class="btn ghost icon" type="button" aria-label="Close" title={busy ? 'Wait until the import is done' : 'Close'} disabled={busy} onclick={onclose}>
      <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" aria-hidden="true"><path d="M6 6l12 12M18 6L6 18"></path></svg>
    </button>
  </div>
  <div class="body">
    <p class="muted">A <span class="mono">.zip</span> from Export, on this tracker or another one. It gets a new number here and goes to the project, revision and board with the same names; if one of them isn't here, under Scratch.</p>
    {#if recording && !busy}
      <p class="note"><svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" aria-hidden="true"><circle cx="12" cy="12" r="9"></circle><path d="M12 8v5M12 16.5v.5"></path></svg>{WHILE_RECORDING}.</p>
    {/if}
    <div class="row">
      <label class="btn" class:primary={phase === 'pick'} aria-disabled={busy || recording}>
        <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M12 20V9M7 14l5-5 5 5M5 4h14"></path></svg>
        {phase === 'done' || phase === 'error' ? 'Import another…' : 'Choose a file…'}
        <input class="sr-only" type="file" accept=".zip,application/zip" disabled={busy || recording} onchange={picked} />
      </label>
      {#if file}<span class="mono fname">{file.name}</span>{/if}
    </div>
    {#if phase === 'upload'}
      <div class="progress" role="progressbar" aria-label="Uploading" aria-valuemin="0" aria-valuemax={total} aria-valuenow={sent}>
        <i style:width="{total ? (100 * sent) / total : 0}%"></i>
      </div>
      <div class="row">
        <span class="mono muted">Uploading… {sentText(sent, total)}</span>
        <button class="btn ghost small" type="button" onclick={() => stop?.abort()}>Cancel</button>
      </div>
    {:else if phase === 'adding'}
      <p class="row muted"><span class="dot pulse" aria-hidden="true"></span>Uploaded. Checking it and adding it… a long recording takes a few minutes.</p>
    {:else if phase === 'done' && result}
      <p class="row"><span class="dot ok" aria-hidden="true"></span><span><strong>Imported.</strong> {placedText(result)}</span></p>
      <div class="row"><a class="btn primary" href={sessionHref({ id: result.id, project_id: result.project_id })}>Open it</a></div>
    {:else if phase === 'error'}
      <p class="row error"><span class="dot bad" aria-hidden="true"></span><span><strong>Not imported:</strong> {error}</span></p>
    {/if}
  </div>
</section>

<style>
  .imp { max-width: 640px; }
  .body { display: flex; flex-direction: column; gap: 12px; padding: 12px 14px 16px; }
  .body p { margin: 0; }
  .row { display: flex; flex-wrap: wrap; align-items: center; gap: 8px 12px; }
  .note { display: flex; gap: 8px; align-items: flex-start; color: var(--muted); }
  .note svg { flex: none; margin-top: 2px; }
  label.btn { position: relative; }
  label.btn:focus-within { outline: 2px solid var(--accent); outline-offset: 2px; }
  label.btn[aria-disabled='true'] { opacity: 0.55; cursor: default; }
  .fname { overflow-wrap: anywhere; color: var(--muted); }
  .progress { height: 8px; border-radius: var(--r-pill); background: var(--raised); overflow: hidden; }
  .progress i { display: block; height: 100%; background: var(--accent); }
</style>
