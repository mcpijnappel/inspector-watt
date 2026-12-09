<script lang="ts">
  // Settings → Backups, below backing up: the archive (archive.py, docs/backups.md "The archive"). Its switch is its
  // own, with or without backup. When the disk runs low the oldest recordings' full-rate files go to the share; with
  // everything archived, the oldest drop their 10 ms summary too (a tick). Each change saves at once.
  import { api } from '../../lib/api';
  import { archive } from '../../lib/archive.svelte';
  import { busyText, gb, logLine } from '../../lib/archivewords';
  import { when } from '../../lib/backupwords';

  let { shareSet }: { shareSet: boolean } = $props();

  $effect(() => archive.watch());

  const r = $derived(archive.now);
  const s = $derived(r?.settings);
  let saving = $state(false);
  let error = $state('');
  let note = $state('');

  async function save(change: Parameters<typeof archive.save>[0]) {
    saving = true;
    error = note = '';
    try {
      await archive.save(change);
      note = 'Saved.';
    } catch (e) {
      error = (e as Error).message;
    } finally {
      saving = false;
    }
  }
  const tick = (e: Event) => (e.target as HTMLInputElement).checked;
  const GiB = 2 ** 30;
  const defaultGb = $derived(r ? Math.round((r.default_below / GiB) * 10) / 10 : 12);
  function below(e: Event) {
    const el = e.target as HTMLInputElement;
    const t = el.value.trim().replace(',', '.');
    if (t === '') {
      if (s!.below_gb !== null) void save({ below_gb: null });
      return;
    }
    const v = Number(t);
    if (!Number.isFinite(v) || v < 1 || v > 100000) {
      error = 'Start below 1 to 100000 GB free (empty: the default).';
      el.value = s!.below_gb == null ? '' : String(s!.below_gb);
      return;
    }
    if (v !== s!.below_gb) void save({ below_gb: v });
  }
  let asking = $state(false);
  async function oldest() {
    if (!r) return;
    asking = true;
    error = note = '';
    try {
      const q = await api.archiveOldest(r.archivable.recordings);
      note = q.queued.length ? `${q.queued.length} on the way.` : 'Nothing to archive.';
      await archive.poke();
    } catch (e) {
      error = (e as Error).message;
    } finally {
      asking = false;
    }
  }
  const off = $derived(!shareSet || saving);
  const recent = $derived((r?.log ?? []).slice(0, 8));
</script>

{#if s && r}
  <section class="panel s-card" aria-label="Archive">
    <div class="s-row first">
      <div class="txt">
        <label class="s-label" for="ar-on">Archive when the disk runs low</label>
        <span class="hint">{shareSet
          ? `The oldest recordings' full-rate files go to the share; their summaries, logs and phases stay, and zooming below 10 ms reads from the share. ${r.backup ? 'Backed-up ones only move on the share.' : 'With backup off each is written to the share and checked first.'} Never the running recording, Scratch, or one pinned to stay (Sessions list).`
          : 'Pick a share above and Save it first.'}</span>
      </div>
      <input id="ar-on" type="checkbox" checked={s.enabled} disabled={off} onchange={(e) => save({ enabled: tick(e) })} />
    </div>
    <div class="s-row">
      <div class="txt"><label for="ar-below">Start below</label>
        <span class="hint">Free disk space. Empty: the space to keep (Settings → Storage) plus 2 GB, now {defaultGb} GB. It archives until there's 1 GB more than this.</span></div>
      <span class="input-unit n"><input id="ar-below" type="text" inputmode="decimal" value={s.below_gb ?? ''} placeholder={String(defaultGb)} disabled={off} onchange={below} />GB</span>
    </div>
    <div class="s-row">
      <div class="txt"><label for="ar-step">Still low after that: drop the 10 ms summary</label>
        <span class="hint">Of the oldest archived recordings (ended over a day ago); they keep the 1 s one, and their chart starts at 1 s. Fetch back all brings it back.</span></div>
      <input id="ar-step" type="checkbox" checked={s.step_down} disabled={off} onchange={(e) => save({ step_down: tick(e) })} />
    </div>
    <div class="s-row">
      <div class="txt"><span class="s-label">Archived</span>
        <span class="hint mono">{r.archived.recordings} {r.archived.recordings === 1 ? 'recording' : 'recordings'}, {gb(r.archived.bytes)} on the share{r.archived.only_1s ? ` · ${r.archived.only_1s} with only the 1 s summary` : ''} · {gb(r.free)} free here</span></div>
      {#if r.archivable.recordings}
        <button class="btn small" type="button" disabled={off || !s.enabled || asking} onclick={oldest}
          title={s.enabled ? 'Every recording that may go, oldest first' : 'Switch the archive on first'}>Archive all {r.archivable.recordings} now (frees {gb(r.archivable.bytes)})</button>
      {/if}
    </div>
    {#if r.busy}<p class="busy small" role="status"><span class="dot pulse" aria-hidden="true"></span>{busyText(r.busy)}{r.queue.length ? ` · ${r.queue.length} more waiting` : ''}</p>{/if}
    {#if error}<div class="s-banner" role="alert">{error}</div>{/if}
    {#if note}<p class="small ok-text" role="status">{note}</p>{/if}
  </section>

  {#if recent.length}
    <section class="panel runs" aria-label="Recent archive steps">
      <h3 class="s-label pad">Recent archive steps</h3>
      <div class="s-tablewrap">
        <table class="s-table">
          <thead><tr><th>When</th><th>What</th><th>Result</th></tr></thead>
          <tbody>
            {#each recent as e, i (`${e.at}-${e.id}-${i}`)}
              {@const l = logLine(e)}
              <tr>
                <td class="mono">{when(e.at)}</td>
                <td>{l.text}</td>
                <td class="res"><span class="dot {l.state}" aria-hidden="true"></span>{l.result}</td>
              </tr>
            {/each}
          </tbody>
        </table>
      </div>
    </section>
  {/if}
{/if}

<style>
  .s-row.first { padding-top: 0; }
  .input-unit.n { width: 110px; color: var(--muted); font-size: var(--fs-small); }
  .input-unit:focus-within { outline: 2px solid var(--accent); outline-offset: 1px; }
  .ok-text { color: var(--ok); }
  .busy { display: flex; align-items: center; gap: 8px; color: var(--muted); margin: 8px 0 0; }
  .runs { display: flex; flex-direction: column; }
  .pad { padding: 12px 16px 4px; margin: 0; }
  .res { white-space: nowrap; }
  .res .dot { display: inline-block; vertical-align: middle; margin-right: 6px; }
  @media (max-width: 560px) {
    .s-table thead { display: none; }
    .s-table tr { display: grid; grid-template-columns: minmax(0, 1fr) auto; border-top: 1px solid var(--line); padding: 6px 0; }
    .s-table td { border: 0; padding: 2px 8px; }
    .s-table td:first-child { padding-left: 16px; }
    .s-table td:nth-child(2) { grid-column: 1 / -1; grid-row: 2; padding-left: 16px; }
    .s-table td.res { padding-right: 16px; }
  }
</style>
