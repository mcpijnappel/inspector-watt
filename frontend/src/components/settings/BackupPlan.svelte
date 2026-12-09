<script lang="ts">
  // Settings → Backups, below the share: the backup switch and its ticks (each saves at once), and the last runs with
  // their errors. The api runs them (backuprun.py): bundles wait while a recording runs, Scratch never goes.
  import type { BackupSchedule } from '../../lib/api';
  import { backups } from '../../lib/backups.svelte';
  import { runErrors, runResult, runWhat, size, took, when } from '../../lib/backupwords';

  let { shareSet }: { shareSet: boolean } = $props();

  $effect(() => backups.watch());

  const r = $derived(backups.now);
  const s = $derived(r?.settings);
  let saving = $state(false);
  let error = $state('');
  let note = $state('');

  async function save(change: Parameters<typeof backups.save>[0]) {
    saving = true;
    error = note = '';
    try {
      await backups.save(change);
      note = 'Saved.';
    } catch (e) {
      error = (e as Error).message;
    } finally {
      saving = false;
    }
  }
  const tick = (e: Event) => (e.target as HTMLInputElement).checked;
  const sched = (k: Partial<BackupSchedule>) => save({ schedule: { ...s!.schedule, ...k } });
  function days(e: Event, key: 'bin_days' | 'overdue_days', min: number) {
    const el = e.target as HTMLInputElement;
    const v = Math.round(Number(el.value));
    if (!Number.isFinite(v) || v < min || v > 3650) {
      error = key === 'bin_days' ? 'The bin: 0 to 3650 days.' : 'Warn after: 1 to 365 days.';
      el.value = String(s![key]);
      return;
    }
    if (v !== s![key]) void save({ [key]: v });
  }
  function hours(e: Event) {
    const el = e.target as HTMLInputElement;
    const v = Math.round(Number(el.value));
    if (!Number.isFinite(v) || v < 1 || v > 24) {
      error = 'Every 1 to 24 hours.';
      el.value = String(s!.schedule.hours);
      return;
    }
    if (v !== s!.schedule.hours) void sched({ hours: v });
  }
  const EVERY: [BackupSchedule['every'], string][] = [['daily', 'Daily'], ['weekly', 'Weekly'], ['hours', 'Every N hours']];
  const DAYS = ['Monday', 'Tuesday', 'Wednesday', 'Thursday', 'Friday', 'Saturday', 'Sunday'];
  const off = $derived(!shareSet || saving);
</script>

{#if s && r}
  <section class="panel s-card" aria-label="Backup">
    <div class="s-row first">
      <div class="txt">
        <label class="s-label" for="bk-on">Back up to the share</label>
        <span class="hint">{shareSet ? 'Settings and every recording, each written once. Recordings wait while one is recording, so it never slows one down. Scratch recordings never go.' : 'Pick a share above and Save it first.'}</span>
      </div>
      <input id="bk-on" type="checkbox" checked={s.enabled} disabled={off} onchange={(e) => save({ enabled: tick(e) })} />
    </div>
    <div class="s-row">
      <div class="txt"><label for="bk-after">After each recording</label><span class="hint">5 min after it stops, unless another one has started by then</span></div>
      <input id="bk-after" type="checkbox" checked={s.after_recording} disabled={off} onchange={(e) => save({ after_recording: tick(e) })} />
    </div>
    <div class="s-row">
      <div class="txt">
        <label for="bk-sched">On a schedule</label>
        <div class="sched">
          <div class="seg" role="group" aria-label="How often">
            {#each EVERY as [k, label] (k)}
              <button type="button" aria-pressed={s.schedule.every === k} disabled={off} onclick={() => sched({ every: k })}>{label}</button>
            {/each}
          </div>
          {#if s.schedule.every === 'weekly'}
            <label class="inline">on
              <select class="input" value={s.schedule.weekday} disabled={off} onchange={(e) => sched({ weekday: Number((e.target as HTMLSelectElement).value) })}>
                {#each DAYS as d, i (d)}<option value={i}>{d}</option>{/each}
              </select>
            </label>
          {:else if s.schedule.every === 'hours'}
            <label class="inline">every
              <span class="input-unit n"><input type="number" min="1" max="24" value={s.schedule.hours} disabled={off} onchange={hours} aria-label="Hours between backups" />h</span>
            </label>
          {/if}
          <label class="inline">{s.schedule.every === 'hours' ? 'from' : 'at'}
            <input class="input mono" type="time" value={s.schedule.at} disabled={off}
              onchange={(e) => { const v = (e.target as HTMLInputElement).value; if (/^\d\d:\d\d$/.test(v)) void sched({ at: v }); }} />
          </label>
        </div>
        <span class="hint">In this browser's time zone ({s.schedule.tz}). Missed while the computer was off: it runs once when it's back.</span>
      </div>
      <input id="bk-sched" type="checkbox" checked={s.schedule.on} disabled={off} onchange={(e) => sched({ on: tick(e) })} />
    </div>
    <div class="s-row">
      <div class="txt"><label for="bk-before">Before an update or a restart</label>
        <span class="hint">Settings only, a few seconds: when the app starts with database changes to make, and before Restart or Shut down in Health</span></div>
      <input id="bk-before" type="checkbox" checked={s.before_update} disabled={off} onchange={(e) => save({ before_update: tick(e) })} />
    </div>
    <div class="s-row">
      <div class="txt"><label for="bk-bin">Deleted recordings stay in the share's bin</label>
        <span class="hint">Then they're deleted there too. 0: the share only mirrors this computer. The bin is all the app ever empties.</span></div>
      <span class="input-unit n"><input id="bk-bin" type="number" min="0" max="3650" value={s.bin_days} disabled={off} onchange={(e) => days(e, 'bin_days', 0)} />days</span>
    </div>
    <div class="s-row">
      <div class="txt"><label for="bk-late">Warn when the last good backup is older than</label>
        <span class="hint">A chip in the top bar, and a line in Settings → Health</span></div>
      <span class="input-unit n"><input id="bk-late" type="number" min="1" max="365" value={s.overdue_days} disabled={off} onchange={(e) => days(e, 'overdue_days', 1)} />days</span>
    </div>
    {#if error}<div class="s-banner" role="alert">{error}</div>{/if}
    {#if note}<p class="small ok-text" role="status">{note}</p>{/if}
  </section>

  <section class="panel runs" aria-label="Last runs">
    <h3 class="s-label pad">Last runs</h3>
    {#if !r.runs.length}
      <p class="s-empty">None yet.</p>
    {:else}
      <div class="s-tablewrap">
        <table class="s-table">
          <thead><tr><th>When</th><th>What</th><th class="num">Size</th><th class="num">Took</th><th>Result</th></tr></thead>
          <tbody>
            {#each r.runs as run (run.id)}
              {@const res = runResult(run)}
              <tr>
                <td class="mono">{when(run.started)}</td>
                <td>{runWhat(run)}{#each runErrors(run) as e (e)}<span class="err">{e}</span>{/each}</td>
                <td class="num mono">{run.result === 'failed' && !run.bytes ? '–' : size(run.bytes)}</td>
                <td class="num mono">{took(run)}</td>
                <td class="res"><span class="dot {res.state}" aria-hidden="true"></span>{res.text}</td>
              </tr>
            {/each}
          </tbody>
        </table>
      </div>
      <p class="s-foot">The last {r.runs.length} {r.runs.length === 1 ? 'run' : 'runs'}. Times are this browser's.</p>
    {/if}
  </section>
{/if}

<style>
  .s-row.first { padding-top: 0; }
  .sched { display: flex; flex-wrap: wrap; align-items: center; gap: 8px 12px; margin: 4px 0 2px; }
  .inline { display: inline-flex; align-items: center; gap: 6px; color: var(--muted); }
  .input-unit.n { width: 110px; color: var(--muted); font-size: var(--fs-small); }
  .input-unit:focus-within { outline: 2px solid var(--accent); outline-offset: 1px; }
  .ok-text { color: var(--ok); }
  .runs { display: flex; flex-direction: column; }
  .pad { padding: 12px 16px 4px; margin: 0; }
  .err { display: block; color: var(--rec); font-size: var(--fs-small); margin-top: 3px; overflow-wrap: anywhere; }
  .res { white-space: nowrap; }
  .res .dot { display: inline-block; vertical-align: middle; margin-right: 6px; }
  @media (max-width: 560px) {
    /* a run in two lines: when, size, took, result; then what it did */
    .s-table thead { display: none; }
    .s-table tr { display: grid; grid-template-columns: minmax(0, 1fr) auto auto auto; border-top: 1px solid var(--line); padding: 6px 0; }
    .s-table td { border: 0; padding: 2px 8px; }
    .s-table td:first-child { padding-left: 16px; }
    .s-table td:nth-child(2) { grid-column: 1 / -1; grid-row: 2; padding-left: 16px; }
    .s-table td.res { padding-right: 16px; }
  }
</style>
