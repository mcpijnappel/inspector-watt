<script lang="ts">
  // The project's Overview. It opens with one controller's days on a charge in large type (DaysHead), a block per phase
  // as big as the charge it uses (LifeBlocks), and what if it wakes less often. Without a battery it's the average
  // current, and the days for the saved sizes. Then the bench and what is still open in the setup, and three columns:
  // the firmware versions, the latest sessions, the controllers and the notes. Edit (on the notes) opens the project's
  // own settings, with Delete.
  // The overview can take seconds right after the tracker starts. Until then a hidden stand-in with the same layout
  // (standIn, lib/days.ts) keeps the headline's room, so nothing below it moves when the numbers arrive. It stays under the
  // real one: a shorter text then leaves the blocks a little taller instead of the page shorter.
  import BenchNow from './BenchNow.svelte';
  import ControllerLives from './ControllerLives.svelte';
  import DaysHead from './DaysHead.svelte';
  import DeleteProject from './DeleteProject.svelte';
  import FirmwareLife from './FirmwareLife.svelte';
  import LifeBlocks from './LifeBlocks.svelte';
  import ProjectForm from './ProjectForm.svelte';
  import SetupPanel from './SetupPanel.svelte';
  import Sparkline from '../Sparkline.svelte';
  import { api, type Overview, type OverviewRow, type Project, type Revision, type SessionSummary } from '../../lib/api';
  import { archivedOf } from '../../lib/archivewords';
  import { batteryText } from '../../lib/battery';
  import { everyWords, lifeWords, standIn } from '../../lib/days';
  import { fmtAmps, fmtDuration, fmtSpan, fmtStarted } from '../../lib/format';
  import { live } from '../../lib/live.svelte';
  import { sessionHref, tabHref } from '../../lib/router.svelte';
  import { settings } from '../../lib/settings.svelte';

  type Props = { project: Project; rev: Revision; onchange: (p: Project) => void; ondeleted: () => void };
  let { project, rev, onchange, ondeleted }: Props = $props();

  const LATEST = 4;
  const SIZES = 6;
  let ov = $state<Overview | null>(null);
  let sessions = $state<SessionSummary[] | null>(null);
  let editing = $state(false);
  let deleting = $state(false);
  let error = $state('');
  let listError = $state('');
  let loads = $state(0);

  /** The session recording now, if it's this project's: its row counts along. */
  const recording = $derived(live.status?.session?.active ? live.status.session.session : undefined);
  const recordingId = $derived(recording?.id ?? null);
  let asked = 0;
  let shown = 0;
  function loadOverview() {
    const mine = ++asked; // an older answer doesn't replace a newer one, and the first one doesn't wait for the next
    return api.overview(project.id, rev.id).then(
      (o) => { if (mine > shown) { shown = mine; ov = o; loads++; error = ''; } },
      (e) => { if (mine === asked) error = (e as Error).message; });
  }
  function again() {
    error = '';
    void loadOverview();
  }
  $effect(() => {
    void recordingId; // again when a recording starts or stops
    void project;
    void loadOverview();
    api.sessions().then((l) => { sessions = l.filter((s) => s.project_id === project.id); listError = ''; }, (e) => (listError = (e as Error).message));
  });
  $effect(() => void settings.load());

  const measured = $derived((ov?.controllers ?? []).filter((c) => c.session));
  let pick = $state<number | null>(null);
  const last = (a: OverviewRow, b: OverviewRow) => (b.session!.started_at > a.session!.started_at ? b : a);
  /** The controller the page opens with: the one picked, else the one on the bench, else the one measured last. */
  const row = $derived(measured.find((c) => c.id === pick) ?? measured.find((c) => c.on_bench) ?? (measured.length ? measured.reduce(last) : null));
  let option = $state(0);
  const key = $derived(row ? `${row.id}/${row.session!.id}` : '');
  $effect(() => {
    void key;
    option = 0;
  });
  const capacity = $derived(ov ? ov.capacity_mah : (rev.battery?.capacity_mah ?? null));
  const stand = $derived(standIn(rev.controllers, capacity));
  const someSessions = $derived((ov?.controllers ?? rev.controllers).some((c) => c.sessions > 0));

  const latest = $derived([...(sessions ?? [])].sort((a, b) => b.id - a.id).slice(0, LATEST));
  const nSessions = $derived(sessions?.length ?? project.sessions);
  const noted = $derived(rev.controllers.filter((c) => c.notes.trim()));
  const n = (k: number, w: string) => `${k} ${w}${k === 1 ? '' : 's'}`;
  const hardware = $derived(tabHref(project.id, 'hardware', rev.id));
</script>

<div class="title">
  <h1 class="sr-only">{project.name}</h1>{#if project.scratch}<span class="tag">BUILT IN</span>{/if}
  <span class="muted">{project.scratch ? '' : `${rev.name}${rev.status === 'retired' ? ' (retired)' : ''} · `}{n(rev.controllers.length, project.scratch ? 'board' : 'controller')} · {n(rev.sensors.length, 'sensor')} · {n(nSessions, 'session')}{rev.battery ? ` · ${batteryText(rev.battery)}` : ''}</span>
</div>
{#if error && ov}<div class="s-banner">{error}</div>{/if}
{#if listError && sessions}<div class="s-banner">{listError}</div>{/if}

{#snippet hero(o: Overview, c: OverviewRow, from: SessionSummary[], names: { id: number; name: string }[])}
  {@const s = c.session!}
  {@const options = o.capacity_mah != null && s.options.length > 1 ? s.options : []}
  <div class="head">
    {#if names.length > 1}
      <div class="seg which" role="group" aria-label="Controller">
        {#each names as m (m.id)}<button type="button" aria-pressed={m.id === c.id} onclick={() => (pick = m.id)}>{m.name}</button>{/each}
      </div>
    {/if}
    {#key c.id}<DaysHead pid={project.id} ov={o} row={c} {option} sessions={from} onpinned={loadOverview} />{/key}
  </div>
  <div class="tree"><LifeBlocks session={s} {option} phasesHref={tabHref(project.id, 'phases', rev.id)} /></div>
  {#if options.length}
    <div class="what">
      <h2>If it wakes every</h2>
      <div class="cards">
        {#each options as x, i (i)}
          {@const w = lifeWords(x.days)}
          <button class="card" type="button" aria-pressed={i === option} onclick={() => (option = i)}><span class="v">{w.value} <small>{w.unit}</small></span><span>{everyWords(x.every_s)}{#if i === 0}<span class="sr-only"> (as measured)</span>{/if}</span></button>
        {/each}
      </div>
    </div>
  {:else if o.capacity_mah == null}
    <div class="what">
      {#if s.avg_a}
        <h2>Days on a charge with</h2>
        <div class="cards">
          {#each settings.batteries.sizes_mah.slice(0, SIZES) as mah (mah)}
            {@const w = lifeWords(mah / (s.avg_a * 1000) / 24)}
            <div class="card"><span class="v">{w.value} <small>{w.unit}</small></span><span>{+mah} mAh</span></div>
          {/each}
        </div>
      {/if}
      <div><a class="btn primary" href={hardware}>Set a battery</a></div>
    </div>
  {/if}
{/snippet}

{#snippet empty()}
  <p class="lead">How long does a charge last?</p>
  <p class="muted">{someSessions ? `None of the sessions${project.scratch ? '' : ` of ${rev.name}`} measured a current. ` : ''}Record a few wakes with a current meter on the bench. This page then opens with {capacity != null ? 'the days on a charge' : 'the average current'}, and with what each phase uses.{#if capacity == null}{' '}For the days it also needs to know the battery: <a href={hardware}>set a battery</a>.{/if}</p>
{/snippet}

<div class="opening" aria-busy={!ov && !error}>
  {#if stand && (!ov || row)}
    <div class="hero stand" aria-hidden="true" inert>{@render hero(stand.overview, stand.row, stand.sessions, stand.names)}</div>
  {/if}
  {#if ov && row}
    <div class="hero" aria-label="Battery life of {row.name}" role="group">{@render hero(ov, row, sessions ?? [], measured)}</div>
  {:else if ov}
    <div class="empty">{@render empty()}</div>
  {:else}
    {#if !stand}<div class="empty stand" aria-hidden="true" inert>{@render empty()}</div>{/if}
    <div class="wait" role="status">
      {#if error}<p class="error">The numbers couldn't be loaded: {error}</p><button class="btn" type="button" onclick={again}>Try again</button>
      {:else}<p class="muted loading">Loading…</p>{/if}
    </div>
  {/if}
</div>

<div class="work">
  <BenchNow {project} />
  {#if !project.scratch}<SetupPanel {project} {rev} />{/if}
</div>

<div class="three">
  <div class="fwlife"><FirmwareLife pid={project.id} cid={row?.id ?? null} {capacity} again={loads} state={ov ? 'known' : error ? 'failed' : 'loading'} /></div>

  <section class="sessions" aria-label="Latest sessions">
    <div class="top"><h2>Latest sessions</h2>{#if nSessions}<a href={tabHref(project.id, 'sessions')}>All {nSessions}</a>{/if}</div>
    {#each latest as s (s.id)}
      <a class="srow" href={sessionHref(s)}>
        <span class="what1"><b>{s.name}</b>
          <span class="cap">{#if s.id === recordingId}<span class="rec"><span class="dot rec"></span>recording {fmtDuration(recording!.duration_s)}</span>{' · '}{:else if s.status === 'interrupted'}<span class="warn">interrupted</span>{' · '}{/if}{[`#${s.id}`, s.controller_name ?? null, s.revision_id !== rev.id ? (s.revision_name ?? null) : null, fmtStarted(s.started_at), s.id === recordingId ? null : fmtSpan(s.duration_s), archivedOf(s.config) ? 'archived' : null].filter((x) => x != null).map((x) => x.replaceAll(' ', '\u00a0')).join(' · ')}</span></span>
        {#if s.charge_c != null || s.id === recordingId}
          <span class="spark">{#if s.id !== recordingId}<Sparkline id={s.id} duration={s.duration_s} label="Current over the session" />{/if}</span>
          <span class="mono avg">{fmtAmps(s.avg_current_a)}</span>
        {:else}<span class="cap avg">no current</span>{/if}
      </a>
    {:else}
      {#if sessions}<p class="muted">No sessions yet. Put a board on the bench and press Record.</p>
      {:else if listError}<p class="error">{listError}</p>
      {:else}
        <!-- as high as the rows that will come: hidden text of the usual length -->
        <div class="rows">
          <p class="muted loading">Loading…</p>
          {#each { length: Math.min(LATEST, project.sessions) } as _, i (i)}
            <div class="srow stand" aria-hidden="true"><span class="what1"><b>–</b><span class="cap">{['#888', rev.controllers[0]?.name ?? 'board', fmtStarted('2026-12-28T12:28:00Z'), '28 min 28 s'].map((x) => x.replaceAll(' ', '\u00a0')).join(' · ')}</span></span><span class="spark"></span><span class="mono avg">–</span></div>
          {/each}
        </div>
      {/if}
    {/each}
  </section>

  <div class="side">
    <ControllerLives {project} {rev} {ov} failed={!!error} />
    <section aria-label="Notes">
      <div class="top"><h2>Notes</h2><button class="btn small ghost" type="button" aria-expanded={editing} onclick={() => (editing = !editing)}>{editing ? 'Close' : 'Edit'}</button></div>
      <div class="ntext">
        {#if project.notes}<p>{project.notes}</p>{:else if !noted.length}<p>No notes yet: what the node does, how often it wakes…</p>{/if}
        {#each noted as c (c.id)}<p><b>{c.name}</b> {c.notes}</p>{/each}
      </div>
    </section>
  </div>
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
  h2 { margin: 0; font-family: var(--display); font-size: var(--fs-title); font-weight: 600; line-height: 1.2; }
  p { margin: 0; line-height: 1.45; }
  .muted { font-size: var(--fs-body); }
  .tag { font-family: var(--font); font-size: var(--fs-caption); font-weight: 600; letter-spacing: 0.05em; color: var(--muted); background: var(--raised); padding: 2px 6px; border-radius: var(--r-tag); vertical-align: middle; }
  .cap { font-size: var(--fs-small); color: var(--muted); }

  /* the real one on top of its stand-in: as high as the highest. The blocks take up the difference (--tree, LifeBlocks). */
  .opening { display: grid; grid-template-columns: minmax(0, 1fr); }
  .opening > * { grid-area: 1 / 1; min-width: 0; }
  .stand { visibility: hidden; }
  .hero { --tree: 410px; display: grid; grid-template-columns: minmax(300px, 412px) minmax(0, 1fr); grid-template-rows: 1fr auto; grid-template-areas: 'head tree' 'what tree'; gap: 24px 28px; }
  .hero.stand { --tree: 490px; }
  .wait { display: flex; flex-direction: column; align-items: flex-start; gap: 12px; padding: 12px 0; }
  .rows { position: relative; }
  .rows > .loading { position: absolute; top: 8px; }
  .head { grid-area: head; min-width: 0; display: flex; flex-direction: column; gap: 20px; }
  .tree { grid-area: tree; min-width: 0; display: grid; }
  .what { grid-area: what; min-width: 0; display: flex; flex-direction: column; gap: 10px; }
  /* above the days: the box around their large letters reaches over it and would take the clicks */
  .which { position: relative; z-index: 1; align-self: flex-start; max-width: 100%; overflow-x: auto; }
  .which button { white-space: nowrap; }
  .cards { display: grid; grid-template-columns: repeat(3, minmax(0, 1fr)); gap: 8px; }
  .card { display: flex; flex-direction: column; gap: 2px; min-width: 0; padding: 10px 12px; border: 1px solid var(--line); border-radius: var(--r-control); background: var(--panel); text-align: left; font-size: var(--fs-body); }
  button.card { cursor: pointer; }
  button.card:hover { border-color: var(--faint); }
  button.card[aria-pressed='true'] { border-color: var(--accent); background: var(--sel); }
  .v { font-family: var(--display); font-size: var(--fs-number); font-weight: 600; line-height: 1.2; font-variant-numeric: tabular-nums; }
  .v small { font-size: var(--fs-small); font-weight: 500; }
  .empty { display: flex; flex-direction: column; gap: 8px; max-width: 720px; padding: 12px 0; }
  .empty .lead { font-family: var(--display); font-size: var(--fs-lead); font-weight: 600; line-height: 1.2; letter-spacing: -0.01em; }
  .empty .muted { font-size: var(--fs-heading); }

  .work { display: flex; flex-wrap: wrap; align-items: flex-start; gap: 16px; }
  .work > :global(.bench) { flex: 3 1 560px; min-width: 0; }
  .work > :global(:not(.bench)) { flex: 2 1 360px; min-width: 0; }

  .three { display: grid; grid-template-columns: minmax(300px, 412px) minmax(0, 1fr) 350px; gap: 28px; margin-top: 8px; }
  .top { display: flex; align-items: baseline; justify-content: space-between; gap: 12px; }
  .top a { font-size: var(--fs-body); text-decoration: none; }
  .sessions { min-width: 0; }
  .srow { display: flex; align-items: center; gap: 4px 12px; padding: 8px 0; min-height: 44px; color: var(--text); font-size: var(--fs-body); text-decoration: none; }
  .srow + .srow { border-top: 1px solid var(--line); }
  .srow:hover b { text-decoration: underline; }
  .what1 { flex: 1; min-width: 0; display: flex; flex-direction: column; gap: 2px; }
  .srow b { font-weight: 600; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
  .spark { flex: 0 0 108px; }
  .avg { flex: 0 0 72px; text-align: right; white-space: nowrap; }
  .rec { color: var(--rec); }
  .rec .dot { display: inline-block; margin-right: 5px; }
  .warn { color: var(--warn); }
  .side { min-width: 0; display: flex; flex-direction: column; gap: 20px; }
  /* long notes scroll: the page stays short */
  .ntext { margin-top: 6px; display: flex; flex-direction: column; gap: 8px; max-height: 168px; overflow: auto; font-size: var(--fs-body); color: var(--muted); }
  .ntext p { white-space: pre-wrap; overflow-wrap: anywhere; }
  .ntext b { color: var(--text); font-weight: 600; }

  @media (max-width: 1320px) {
    .three { grid-template-columns: repeat(2, minmax(0, 1fr)); }
    .three .sessions { grid-column: 1 / -1; order: -1; }
  }
  @media (max-width: 900px) {
    .hero { grid-template-columns: repeat(2, minmax(0, 1fr)); grid-template-rows: auto 1fr; grid-template-areas: 'head what' 'tree tree'; }
    .hero { --tree: 340px; }
    .hero.stand { --tree: 430px; }
    .head, .what { align-self: end; }
    .card { padding: 10px 8px; }
  }
  @media (max-width: 720px) {
    .hero, .three { grid-template-columns: minmax(0, 1fr); }
    .three .sessions { order: 0; }
    .hero { --tree: 270px; grid-template-rows: auto 1fr auto; grid-template-areas: 'head' 'tree' 'what'; gap: 16px; }
    .hero.stand { --tree: 390px; }
    .spark { flex-basis: 64px; }
  }
</style>
