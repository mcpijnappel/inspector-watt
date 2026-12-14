<script lang="ts">
  // The project's Overview, one short screen: the bench (the live current, Record, Open Live), what is still open in
  // the revision's setup (SetupPanel, #104), what each controller's
  // last session with current measured (sleep, average, charge per wake, battery life on the revision's battery) and the firmware on
  // it, the latest sessions, and the notes. Edit (on the notes) opens the project's own settings, with Delete.
  import BenchNow from './BenchNow.svelte';
  import DeleteProject from './DeleteProject.svelte';
  import ProjectForm from './ProjectForm.svelte';
  import SetupPanel from './SetupPanel.svelte';
  import { api, type Overview, type Project, type Revision, type SessionSummary } from '../../lib/api';
  import { batteryText } from '../../lib/battery';
  import { fwText } from '../../lib/firmware';
  import { fmtAmps, fmtCharge, fmtDuration, fmtLife, fmtSpan, fmtStarted } from '../../lib/format';
  import { live } from '../../lib/live.svelte';
  import { sessionHref, tabHref } from '../../lib/router.svelte';

  type Props = { project: Project; rev: Revision; onchange: (p: Project) => void; ondeleted: () => void };
  let { project, rev, onchange, ondeleted }: Props = $props();

  const LATEST = 3;
  let ov = $state<Overview | null>(null);
  let sessions = $state<SessionSummary[] | null>(null);
  let editing = $state(false);
  let deleting = $state(false);
  let error = $state('');

  /** The session recording now, if it's this project's: its row counts along. */
  const recording = $derived(live.status?.session?.active ? live.status.session.session : undefined);
  const recordingId = $derived(recording?.id ?? null);
  $effect(() => {
    void recordingId; // again when a recording starts or stops
    void project;
    api.overview(project.id, rev.id).then((o) => { ov = o; error = ''; }).catch((e) => (error = (e as Error).message));
    api.sessions().then((l) => (sessions = l.filter((s) => s.project_id === project.id))).catch((e) => (error = (e as Error).message));
  });
  const latest = $derived([...(sessions ?? [])].sort((a, b) => b.id - a.id).slice(0, LATEST));
  const nSessions = $derived(sessions?.length ?? project.sessions);
  const noted = $derived(rev.controllers.filter((c) => c.notes.trim()));
  const n = (k: number, w: string) => `${k} ${w}${k === 1 ? '' : 's'}`;
  const hardware = $derived(tabHref(project.id, 'hardware', rev.id));
</script>

<div class="title">
  <h1>{project.name}{#if project.scratch}{' '}<span class="tag">BUILT IN</span>{/if}</h1>
  <span class="muted">{project.scratch ? '' : `${rev.name}${rev.status === 'retired' ? ' (retired)' : ''} · `}{n(rev.controllers.length, project.scratch ? 'board' : 'controller')} · {n(rev.sensors.length, 'sensor')} · {n(nSessions, 'session')} · {#if rev.battery}battery {batteryText(rev.battery)}{:else}<a href={hardware}>set a battery</a>{/if}</span>
</div>
{#if error}<div class="s-banner">{error}</div>{/if}

<BenchNow {project} />

{#if !project.scratch}<SetupPanel {project} {rev} />{/if}

<section class="panel" aria-label="Controllers">
  <div class="panel-head">
    <h2>{project.scratch ? 'Boards used in Scratch' : `Controllers in ${rev.name}`}</h2>
    <span class="cap">from each one's last session{(ov?.controllers ?? []).some((c) => c.newer) ? ' with current' : ''}</span>
    <span class="spacer"></span>
    <a class="more" href={hardware}>Hardware →</a>
  </div>
  <div class="s-tablewrap">
    <table class="s-table ctls">
      <thead><tr><th scope="col">{project.scratch ? 'Board' : 'Controller'}</th><th scope="col">Firmware on it</th><th scope="col" class="num">Sleep</th><th scope="col" class="num">Average</th><th scope="col" class="num">Per wake</th><th scope="col" class="num">Battery{rev.battery ? ` (${rev.battery.capacity_mah} mAh)` : ''}</th><th scope="col">Last session</th></tr></thead>
      <tbody>
        {#each ov?.controllers ?? [] as c (c.id)}
          {@const s = c.session}
          <tr>
            <td class="who"><b>{c.name}</b>{' '}<span class="cap">{c.on_bench ? 'on the bench' : c.type !== c.name ? c.type : ''}</span></td>
            <td class="firm">{#if c.firmware}<span class="fw">{fwText(c.firmware)}</span>{' '}<span class="cap">{fmtStarted(c.firmware.at)}</span>{:else}<span class="faint">unknown</span>{/if}</td>
            <td class="num mono" data-l="Sleep">{fmtAmps(s?.sleep_a)}</td>
            <td class="num mono" data-l="Average">{fmtAmps(s?.avg_a)}</td>
            <td class="num mono" data-l="Per wake">{fmtCharge(s?.wake_c)}</td>
            <td class="num mono" data-l="Battery">{s?.battery_days != null ? fmtLife(s.battery_days * 24) : '–'}</td>
            <td class="last">{#if s}<a href={sessionHref({ id: s.id, project_id: project.id })}>#{s.id} {s.name}</a>{#if !s.profile}{' '}<span class="cap">no phase rules</span>{/if}{:else if !c.newer}<span class="cap">no sessions yet</span>{/if}{#if c.newer}<div class="cap">{s ? 'newer, without current:' : 'without current:'} <a href={sessionHref({ id: c.newer.id, project_id: project.id })}>#{c.newer.id} {c.newer.name}</a></div>{/if}</td>
          </tr>
        {:else}
          <tr><td colspan="7" class="s-empty">{ov ? (project.scratch ? 'No boards used in Scratch yet.' : `No controllers in ${rev.name} yet.`) : 'Loading…'} {#if ov && !project.scratch}<a href={hardware}>Add one</a>{/if}</td></tr>
        {/each}
      </tbody>
    </table>
  </div>
</section>

<div class="two">
  <section class="panel sessions" aria-label="Latest sessions">
    <div class="panel-head"><h2>Latest sessions</h2><span class="spacer"></span>{#if nSessions}<a class="more" href={tabHref(project.id, 'sessions')}>{nSessions > LATEST ? `All ${nSessions} sessions →` : 'Sessions →'}</a>{/if}</div>
    {#each latest as s (s.id)}
      <a class="srow" href={sessionHref(s)}>
        <b>#{s.id} {s.name}</b>
        <span class="cap">{[s.controller_name, s.revision_id !== rev.id ? s.revision_name : null, fmtStarted(s.started_at)].filter(Boolean).join(' · ')}</span>
        <span class="mono dur">{s.id === recordingId ? `REC ${fmtDuration(recording!.duration_s)}` : fmtSpan(s.duration_s)}</span>
      </a>
    {:else}
      <div class="s-empty">{sessions ? 'No sessions yet. Put a board on the bench and press Record.' : 'Loading…'}</div>
    {/each}
  </section>

  <section class="panel notes" aria-label="Notes">
    <div class="panel-head"><h2>Notes</h2><span class="spacer"></span><button class="btn" type="button" aria-expanded={editing} onclick={() => (editing = !editing)}>{editing ? 'Close' : 'Edit'}</button></div>
    <div class="ntext">
      {#if project.notes}<p>{project.notes}</p>{:else if !noted.length}<p class="faint">No notes yet: what the node does, how often it wakes…</p>{/if}
      {#each noted as c (c.id)}<p><b>{c.name}</b> {c.notes}</p>{/each}
    </div>
  </section>
</div>

{#if editing}
  <section class="panel s-card" aria-label="Edit project">
    <ProjectForm {project} oncancel={() => (editing = false)} onsaved={(p) => { editing = false; onchange(p); }} />
    {#if project.scratch}
      <p class="small muted">Scratch is built in: it keeps its name and can't be deleted.</p>
    {:else}
      <div><button class="btn small ghost" type="button" onclick={() => (deleting = true)}>Delete project…</button></div>
      {#if deleting}<DeleteProject {project} {ondeleted} onclose={() => (deleting = false)} />{/if}
    {/if}
  </section>
{/if}

<style>
  .title { display: flex; flex-wrap: wrap; align-items: baseline; gap: 4px 12px; }
  h1 { margin: 0; font-size: var(--fs-title); }
  .title .muted { font-size: var(--fs-body); }
  .tag { font-family: var(--font); font-size: var(--fs-caption); font-weight: 600; letter-spacing: 0.05em; color: var(--muted); background: var(--raised); padding: 2px 6px; border-radius: var(--r-tag); vertical-align: middle; }
  .cap { font-size: var(--fs-small); color: var(--muted); }
  .more { font-size: var(--fs-body); white-space: nowrap; }
  .who { white-space: nowrap; }
  td b { font-weight: 600; }
  .two { display: flex; flex-wrap: wrap; gap: 16px; align-items: stretch; }
  .sessions { flex: 999 1 560px; min-width: 0; }
  .notes { flex: 1 1 340px; min-width: 0; display: flex; flex-direction: column; }
  .srow { display: flex; align-items: center; gap: 4px 12px; padding: 10px 16px; min-height: 44px; box-sizing: border-box; text-decoration: none; color: var(--text); font-size: var(--fs-body); }
  .srow + .srow { border-top: 1px solid var(--line); }
  .srow:hover { background: var(--bg); }
  .srow b { flex: 1; font-weight: 600; min-width: 0; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
  .dur { min-width: 80px; text-align: right; white-space: nowrap; }
  /* long notes scroll: the page stays one short screen */
  .ntext { padding: 12px 16px; display: flex; flex-direction: column; gap: 8px; max-height: 148px; overflow: auto; font-size: var(--fs-body); color: var(--muted); }
  .ntext p { white-space: pre-wrap; }
  .ntext b { color: var(--text); font-weight: 600; }
  /* phones: a row per controller becomes a small card, so no number hides behind a sideways scroll */
  @media (max-width: 720px) {
    .ctls thead { display: none; }
    .ctls tbody tr { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 8px 12px; padding: 12px 16px; }
    .ctls tbody tr + tr { border-top: 1px solid var(--line); }
    .ctls td { display: block; border: 0 !important; padding: 0 !important; min-width: 0; }
    .ctls td.who, .ctls td.firm, .ctls td.last, .ctls td.s-empty { grid-column: 1 / -1; }
    .ctls td.num { text-align: left; font-size: var(--fs-body); }
    .ctls td.num::before { content: attr(data-l); display: block; font-family: var(--font); font-size: var(--fs-small); color: var(--muted); }
  }
  @media (max-width: 720px) { .srow { flex-wrap: wrap; } .srow b { flex-basis: 100%; } .srow .cap { flex: 1; } }
</style>
