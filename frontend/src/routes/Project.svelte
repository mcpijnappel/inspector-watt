<script lang="ts">
  // One project, and the frame's five tabs inside it (#/p/<id>/<tab>, lib/router.svelte.ts):
  //   Overview: its bench state, its controllers' numbers, its latest sessions and notes (OverviewTab).
  //   Hardware: its revisions and batteries, and what the revision picked is made of (?rev=<revision id>, HardwareTab).
  //   Phases: the phase rules and cycle types of the revision picked (its own, else the project's), next to a log.
  //   Live: the bench's Live when this project's board is on the bench, else "not on the bench" (Put on the bench).
  //   Sessions: this project's sessions; a session (#/p/<id>/sessions/<sid>) and Compare (#/p/<id>/compare?…) open here.
// The guided setup of a revision (#/p/<id>/setup?rev=<rid>, SetupGuide) opens here too, under Overview.
  // Scratch (built in): no revision list (it has one), can't be deleted or renamed.
  import HardwareTab from '../components/project/HardwareTab.svelte';
  import OverviewTab from '../components/project/OverviewTab.svelte';
  import PhasesTab from '../components/project/PhasesTab.svelte';
  import SetupGuide from '../components/project/SetupGuide.svelte';
  import NotOnBench from '../components/project/NotOnBench.svelte';
  import Compare from './Compare.svelte';
  import Live from './Live.svelte';
  import Session from './Session.svelte';
  import Sessions from './Sessions.svelte';
  import { api, type Project } from '../lib/api';
  import { bench } from '../lib/bench.svelte';
  import { bus } from '../lib/bus.svelte';
  import { pickRevision } from '../lib/projects';
  import { projects } from '../lib/projectlist.svelte';
  import { router, tabHref } from '../lib/router.svelte';
  import '../components/settings/settings.css';

  let { id }: { id: number } = $props();

  const r = $derived(router.route);
  /** What is shown: a tab, a session or Compare. */
  const view = $derived(r.name === 'project' ? r.tab : r.name === 'session' || r.name === 'compare' || r.name === 'setup' ? r.name : 'overview');
  const onBench = $derived(bench.projectId === id);

  let project = $state<Project | null>(null);
  let error = $state('');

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

  /** After a change: the new project (the API sends it back), the bench menu and the Bus panel's chip names. */
  function changed(p: Project) {
    project = p;
    bench.refresh();
    projects.refresh();
    bus.chipsOf = null;
  }
  /** After the Delete popup: its sessions moved to Scratch or went too. */
  function projectGone() {
    bench.refresh();
    projects.refresh();
    router.forget(id);
    location.hash = '#/projects';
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
<div class="page settings" class:wide={view !== 'phases'} class:full={view === 'phases'}>
  {#if !project}
    {#if error}<div class="s-banner">{error}</div><a href="#/projects">All projects</a>{:else}<p class="muted">Loading…</p>{/if}
  {:else if !rev}
    <p class="muted">{project.name} has no hardware revision.</p>
  {:else}
    {#if error}<div class="s-banner">{error}</div>{/if}
    {#if view === 'setup'}
      {#if project.scratch}
        <p class="muted">Scratch is for a quick test with any board: it has no setup guide.</p>
      {:else}
        {#key rev.id}<SetupGuide {project} {rev} onchange={changed} onreload={() => load().then(() => { bench.refresh(); bus.chipsOf = null; })} />{/key}
      {/if}
    {:else if view === 'hardware'}
      <HardwareTab {project} {rev} onchange={changed} onreload={() => load().then(() => { bench.refresh(); bus.chipsOf = null; })} />
    {:else if view === 'phases'}
      <div class="txt">
        <h1>Phases</h1>
      </div>
      {#if !project.scratch}
        <div class="revbar">
          <span class="muted small">Hardware</span>
          <div class="seg revs" role="group" aria-label="Hardware revision">
            {#each project.revisions as r (r.id)}
              <button type="button" aria-pressed={r.id === rev.id} onclick={() => (location.hash = tabHref(id, 'phases', r.id))} class:retired={r.status === 'retired'}>
                {r.name}{r.status !== 'old' ? ` · ${r.status}` : ''}{r.profile_id != null ? ' · own rules' : ''}
              </button>
            {/each}
          </div>
        </div>
      {/if}
      {#key rev.id}<PhasesTab {project} {rev} onchange={changed} />{/key}
    {:else}
      {#key rev.id}<OverviewTab {project} {rev} onchange={changed} ondeleted={projectGone} />{/key}
    {/if}
  {/if}
</div>
{/if}

<style>
  .page { max-width: 1180px; margin: 0 auto; padding: 16px 24px 32px; display: flex; flex-direction: column; gap: 14px; }
  .page.full { max-width: 1680px; }
  .page.wide { max-width: 1400px; gap: 16px; }
  .txt { display: flex; flex-direction: column; gap: 4px; }
  h1 { margin: 0; font-size: var(--fs-title); }
  .muted { margin: 0; font-size: var(--fs-body); }
  .small { font-size: var(--fs-small); margin: 0; }
  .revbar { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; }
  .revs button.retired { color: var(--faint); }
  @media (max-width: 720px) { .page { padding: 12px; } }
</style>
