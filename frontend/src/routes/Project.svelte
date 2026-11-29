<script lang="ts">
  // One project, and the frame's five tabs inside it (#/p/<id>/<tab>, lib/router.svelte.ts):
  //   Overview, Hardware, Phases: the project's name and notes, the hardware revision shown (current first; switch, add
  //     a copy, edit; ?rev=<revision id>), then the tab. Hardware stacks Controllers, Sensors and Logs and buses.
  //   Live: the bench's Live when this project's board is on the bench, else "not on the bench" (Put on the bench).
  //   Sessions: this project's sessions; a session (#/p/<id>/sessions/<sid>) and Compare (#/p/<id>/compare?…) open here.
  // Scratch (built in): no revision bar (it has one), can't be deleted or renamed.
  import ControllersTab from '../components/project/ControllersTab.svelte';
  import LogsTab from '../components/project/LogsTab.svelte';
  import OverviewTab from '../components/project/OverviewTab.svelte';
  import PhasesTab from '../components/project/PhasesTab.svelte';
  import ProjectForm from '../components/project/ProjectForm.svelte';
  import RevisionForm from '../components/project/RevisionForm.svelte';
  import SensorsTab from '../components/project/SensorsTab.svelte';
  import NotOnBench from '../components/project/NotOnBench.svelte';
  import Compare from './Compare.svelte';
  import Live from './Live.svelte';
  import Session from './Session.svelte';
  import Sessions from './Sessions.svelte';
  import RecordMenu from '../components/RecordMenu.svelte';
  import { api, type Project } from '../lib/api';
  import { bench } from '../lib/bench.svelte';
  import { bus } from '../lib/bus.svelte';
  import { live } from '../lib/live.svelte';
  import { nextRevisionName, pickRevision } from '../lib/projects';
  import { projects } from '../lib/projectlist.svelte';
  import { router, tabHref, type Tab } from '../lib/router.svelte';
  import '../components/settings/settings.css';

  let { id }: { id: number } = $props();

  const r = $derived(router.route);
  /** What is shown: a tab, a session or Compare. */
  const view = $derived(r.name === 'project' ? r.tab : r.name === 'session' || r.name === 'compare' ? r.name : 'overview');
  /** The tab a revision link keeps (Overview, Hardware, Phases). */
  const current = $derived<Tab>(view === 'hardware' || view === 'phases' ? view : 'overview');
  const withHead = $derived(view === 'overview' || view === 'hardware' || view === 'phases');
  const onBench = $derived(bench.projectId === id);

  let project = $state<Project | null>(null);
  let error = $state('');
  let editing = $state<'project' | 'revision' | 'new-revision' | null>(null);
  let newName = $state('');
  let confirm = $state<'project' | 'revision' | null>(null);
  let recordOpen = $state(false);
  let busy = $state(false);

  async function load() {
    try {
      project = await api.project(id);
      error = '';
    } catch (e) {
      error = (e as Error).message;
      router.forget(id); // deleted, or never there: the landing page won't come back to it
    }
  }
  $effect(() => { void id; void load(); });
  $effect(() => bench.ensure());

  const rev = $derived(project ? pickRevision(project, router.route.query.get('rev')) : null);
  /** The bench board, when it's one of this revision's. */
  const benchHere = $derived(rev?.controllers.find((c) => c.id === bench.controllerId) ?? null);
  const recording = $derived(!!live.status?.session?.active);

  /** After a change: the new project (the API sends it back), the bench menu and the Bus panel's chip names. */
  function changed(p: Project) {
    project = p;
    editing = null;
    confirm = null;
    bench.refresh();
    projects.refresh();
    bus.chipsOf = null;
  }
  function go(revId: number | null) {
    location.hash = tabHref(id, current, revId);
  }
  async function act(fn: () => Promise<Project | void>) {
    busy = true;
    error = '';
    try {
      const p = await fn();
      if (p) changed(p);
    } catch (e) {
      error = (e as Error).message;
    } finally {
      busy = false;
    }
  }
  async function addRevision(e: SubmitEvent) {
    e.preventDefault();
    await act(async () => {
      const p = await api.newRevision(id, newName.trim(), rev?.id ?? null);
      go(p.revisions[0].id);
      return p;
    });
  }
  async function removeProject() {
    await act(async () => {
      await api.deleteProject(id);
      bench.refresh();
      projects.refresh();
      router.forget(id);
      location.hash = '#/projects';
    });
  }
  async function removeRevision() {
    if (!rev) return;
    await act(async () => {
      const p = await api.deleteRevision(rev.id);
      go(null);
      return p;
    });
  }
</script>

{#if view === 'live' && onBench}
  <Live />
{:else if view === 'sessions'}
  {#key r.query.toString()}<Sessions projectId={id} />{/key}
{:else if r.name === 'session'}
  {#key r.session}<Session id={r.session} />{/key}
{:else if view === 'compare'}
  <!-- keyed: following a new compare link (e.g. from the session list) starts fresh -->
  {#key r.query.toString()}<Compare />{/key}
{:else if view === 'live' && project && bench.loaded}
  <NotOnBench {project} />
{:else if view === 'live'}
  <div class="page"><p class="muted">{error || 'Loading…'}</p></div>
{:else}
<div class="page settings">
  {#if !project}
    {#if error}<div class="s-banner">{error}</div><a href="#/projects">All projects</a>{:else}<p class="muted">Loading…</p>{/if}
  {:else}
    <div class="head">
      <div class="txt">
        <h1>{project.name}{#if project.scratch}{' '}<span class="tag">BUILT IN</span>{/if}</h1>
        {#if project.notes}<p class="muted">{project.notes}</p>{/if}
      </div>
      <button class="btn ghost" type="button" onclick={() => (editing = editing === 'project' ? null : 'project')}>Edit project</button>
      {#if benchHere}
        <div class="anchor">
          <button class="btn primary" type="button" disabled={recording} title={recording ? 'A session is recording' : ''} onclick={() => (recordOpen = !recordOpen)}>
            <span class="dot rec"></span>Record on {benchHere.name}
          </button>
          {#if recordOpen}<RecordMenu onclose={() => (recordOpen = false)} />{/if}
        </div>
      {/if}
    </div>
    {#if error}<div class="s-banner">{error}</div>{/if}
    {#if editing === 'project'}
      <section class="panel s-card">
        <ProjectForm {project} oncancel={() => (editing = null)} onsaved={changed} />
        {#if project.scratch}
          <p class="small muted">Scratch is built in: it keeps its name and can't be deleted.</p>
        {:else if confirm === 'project'}
          <div class="s-confirm">Delete {project.name} with its revisions, controllers and parts? Its {project.sessions} session{project.sessions === 1 ? '' : 's'} move to Scratch.
            <button class="btn small danger" type="button" disabled={busy} onclick={removeProject}>Delete</button>
            <button class="btn small ghost" type="button" onclick={() => (confirm = null)}>Cancel</button>
          </div>
        {:else}
          <div><button class="btn small ghost" type="button" onclick={() => (confirm = 'project')}>Delete project…</button></div>
        {/if}
      </section>
    {/if}

    {#if !project.scratch}
    <div class="revbar">
      <span class="muted small">Hardware</span>
      <div class="seg revs" role="group" aria-label="Hardware revision">
        {#each project.revisions as r (r.id)}
          <button type="button" aria-pressed={r.id === rev?.id} onclick={() => go(r.id)} class:retired={r.status === 'retired'}>
            {r.name}{r.status !== 'old' ? ` · ${r.status}` : ''}
          </button>
        {/each}
      </div>
      <button class="btn small ghost" type="button" onclick={() => { editing = 'new-revision'; newName = nextRevisionName(project!.revisions.map((r) => r.name)); }}>+ New revision</button>
      {#if rev}<button class="btn small ghost" type="button" onclick={() => (editing = editing === 'revision' ? null : 'revision')}>Edit {rev.name}</button>{/if}
    </div>
    {/if}
    {#if editing === 'new-revision' && rev}
      <form class="panel s-card newrev" onsubmit={addRevision}>
        <label class="field">Name of the new revision<input class="input" type="text" bind:value={newName} maxlength="30" /></label>
        <p class="small muted">A copy of {rev.name}: its controllers, parts and settings. It becomes the current one{project.revisions.some((r) => r.status === 'current') ? '; the current one becomes old' : ''}.</p>
        <div class="actions">
          <button class="btn ghost" type="button" onclick={() => (editing = null)}>Cancel</button>
          <button class="btn primary" type="submit" disabled={busy || !newName.trim()}>Add revision</button>
        </div>
      </form>
    {/if}
    {#if editing === 'revision' && rev}
      <section class="panel s-card">
        {#key rev.id}<RevisionForm {project} {rev} oncancel={() => (editing = null)} onsaved={changed} />{/key}
        {#if project.revisions.length > 1}
          {#if confirm === 'revision'}
            <div class="s-confirm">Delete {rev.name} with its controllers and parts? Its {rev.sessions} session{rev.sessions === 1 ? '' : 's'} stay, without a revision.
              <button class="btn small danger" type="button" disabled={busy} onclick={removeRevision}>Delete</button>
              <button class="btn small ghost" type="button" onclick={() => (confirm = null)}>Cancel</button>
            </div>
          {:else}
            <div><button class="btn small ghost" type="button" onclick={() => (confirm = 'revision')}>Delete {rev.name}…</button></div>
          {/if}
        {/if}
      </section>
    {/if}
    {#if rev?.status === 'retired'}<div class="s-banner warn">{rev.name} is retired: readable with its sessions, but its boards can't go on the bench.</div>{/if}

    {#if rev && withHead}
      {#key rev.id}
        {#if current === 'overview'}<OverviewTab {project} {rev} />
        {:else if current === 'hardware'}
          <h2 class="sec" id="controllers">{project.scratch ? 'Boards' : 'Controllers'}</h2>
          <ControllersTab {project} {rev} onchange={changed} />
          <h2 class="sec" id="sensors">Sensors</h2>
          <SensorsTab {project} {rev} onchange={() => load().then(() => { bench.refresh(); bus.chipsOf = null; })} />
          <h2 class="sec" id="logs">Logs and buses</h2>
          <LogsTab {project} {rev} onchange={() => load().then(() => bench.refresh())} />
        {:else}<PhasesTab {project} {rev} onchange={changed} />{/if}
      {/key}
    {/if}
  {/if}
</div>
{/if}

<style>
  .page { max-width: 1180px; margin: 0 auto; padding: 16px 24px 32px; display: flex; flex-direction: column; gap: 14px; }
  .head { display: flex; align-items: flex-start; gap: 10px; flex-wrap: wrap; }
  .txt { flex: 1; min-width: min(280px, 100%); display: flex; flex-direction: column; gap: 4px; }
  h1 { margin: 0; font-size: var(--fs-title); }
  .muted { margin: 0; font-size: var(--fs-body); }
  .anchor { position: relative; }
  .tag { font-family: var(--font); font-size: var(--fs-caption); font-weight: 600; letter-spacing: 0.05em; color: var(--muted); background: var(--raised); padding: 2px 6px; border-radius: var(--r-tag); vertical-align: middle; }
  .small { font-size: var(--fs-small); margin: 0; }
  .dot.rec { display: inline-block; width: 8px; height: 8px; border-radius: 50%; background: currentColor; margin-right: 6px; }
  .revbar { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; }
  .revs button.retired { color: var(--faint); }
  .newrev { max-width: 520px; }
  .actions { display: flex; gap: 8px; justify-content: flex-end; }
  .sec { margin: 12px 0 -4px; padding-top: 12px; border-top: 1px solid var(--line); font-size: var(--fs-heading); font-weight: 600; }
  @media (max-width: 720px) { .page { padding: 12px; } }
</style>
