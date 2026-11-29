<script lang="ts">
  // One project: its name and notes, the hardware revision shown (current first; switch, add a copy, edit), and the
  // tabs Overview | Controllers | Sensors | Logs and buses | Phases | Sessions (#/projects/<id>/<tab>?rev=<revision id>).
  import ControllersTab from '../components/project/ControllersTab.svelte';
  import LogsTab from '../components/project/LogsTab.svelte';
  import OverviewTab from '../components/project/OverviewTab.svelte';
  import PhasesTab from '../components/project/PhasesTab.svelte';
  import ProjectForm from '../components/project/ProjectForm.svelte';
  import RevisionForm from '../components/project/RevisionForm.svelte';
  import SensorsTab from '../components/project/SensorsTab.svelte';
  import SessionsTab from '../components/project/SessionsTab.svelte';
  import RecordMenu from '../components/RecordMenu.svelte';
  import { api, type Project } from '../lib/api';
  import { bench } from '../lib/bench.svelte';
  import { bus } from '../lib/bus.svelte';
  import { live } from '../lib/live.svelte';
  import { nextRevisionName, pickRevision, projectHref } from '../lib/projects';
  import { router } from '../lib/router.svelte';
  import '../components/settings/settings.css';

  let { id, tab }: { id: number; tab?: string } = $props();

  const TABS = [
    { id: 'overview', label: 'Overview' }, { id: 'controllers', label: 'Controllers' }, { id: 'sensors', label: 'Sensors' },
    { id: 'logs', label: 'Logs and buses' },
    { id: 'phases', label: 'Phases' }, { id: 'sessions', label: 'Sessions' },
  ];
  const current = $derived(TABS.some((t) => t.id === tab) ? tab! : 'overview');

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
    bus.chipsOf = null;
  }
  function go(revId: number | null) {
    location.hash = projectHref(id, current, revId);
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

<div class="page settings">
  {#if !project}
    {#if error}<div class="s-banner">{error}</div><a href="#/projects">All projects</a>{:else}<p class="muted">Loading…</p>{/if}
  {:else}
    <div class="crumbs"><a href="#/projects">Projects</a> ›</div>
    <div class="head">
      <div class="txt">
        <h1>{project.name}</h1>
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
        {#if confirm === 'project'}
          <div class="s-confirm">Delete {project.name} with its revisions, controllers and parts? Its {project.sessions} session{project.sessions === 1 ? '' : 's'} stay, without a project.
            <button class="btn small danger" type="button" disabled={busy} onclick={removeProject}>Delete</button>
            <button class="btn small ghost" type="button" onclick={() => (confirm = null)}>Cancel</button>
          </div>
        {:else}
          <div><button class="btn small ghost" type="button" onclick={() => (confirm = 'project')}>Delete project…</button></div>
        {/if}
      </section>
    {/if}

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

    <div class="tabs" role="tablist" aria-label="Project">
      {#each TABS as t (t.id)}
        <a role="tab" href={projectHref(id, t.id, rev && rev.id !== project.revisions[0]?.id ? rev.id : null)} aria-selected={current === t.id}>{t.label}</a>
      {/each}
    </div>

    {#if rev}
      {#key rev.id}
        {#if current === 'overview'}<OverviewTab {project} {rev} />
        {:else if current === 'controllers'}<ControllersTab {project} {rev} onchange={changed} />
        {:else if current === 'sensors'}<SensorsTab {project} {rev} onchange={() => load().then(() => { bench.refresh(); bus.chipsOf = null; })} />
        {:else if current === 'logs'}<LogsTab {project} {rev} onchange={() => load().then(() => bench.refresh())} />
        {:else if current === 'phases'}<PhasesTab {project} {rev} onchange={changed} />
        {:else}<SessionsTab {project} {rev} />{/if}
      {/key}
    {/if}
  {/if}
</div>

<style>
  .page { max-width: 1180px; margin: 0 auto; padding: 16px 24px 32px; display: flex; flex-direction: column; gap: 14px; }
  .crumbs { font-size: var(--fs-body); margin-bottom: -10px; }
  .crumbs a { color: var(--muted); text-decoration: none; }
  .crumbs a:hover { color: var(--text); text-decoration: underline; }
  .head { display: flex; align-items: flex-start; gap: 10px; flex-wrap: wrap; }
  .txt { flex: 1; min-width: min(280px, 100%); display: flex; flex-direction: column; gap: 4px; }
  h1 { margin: 0; font-size: var(--fs-title); }
  .muted { margin: 0; font-size: var(--fs-body); }
  .anchor { position: relative; }
  .dot.rec { display: inline-block; width: 8px; height: 8px; border-radius: 50%; background: currentColor; margin-right: 6px; }
  .revbar { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; }
  .revs button.retired { color: var(--faint); }
  .newrev { max-width: 520px; }
  .actions { display: flex; gap: 8px; justify-content: flex-end; }
  .tabs { display: flex; gap: 4px 20px; border-bottom: 1px solid var(--line); flex-wrap: wrap; overflow-x: auto; }
  .tabs a { padding: 6px 0 8px; border-bottom: 2px solid transparent; margin-bottom: -1px; color: var(--muted); font-size: var(--fs-body); text-decoration: none; white-space: nowrap; }
  .tabs a:hover { color: var(--text); }
  .tabs a[aria-selected='true'] { border-bottom-color: var(--accent); color: var(--text); font-weight: 600; }
  @media (max-width: 720px) { .page { padding: 12px; } }
</style>
