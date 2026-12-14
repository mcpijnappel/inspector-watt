<script lang="ts">
  // Projects: one sensor node each, across its hardware revisions. A card per project: its revisions, the current
  // revision's controllers (the real boards) and its sessions. New projects start with one revision.
  import { router, setupHref, tabHref } from '../lib/router.svelte';
  import ProjectForm from '../components/project/ProjectForm.svelte';
  import { api, type ProjectSummary } from '../lib/api';
  import { bench } from '../lib/bench.svelte';
  import { projects } from '../lib/projectlist.svelte';
  import { fmtStarted } from '../lib/format';
  import '../components/settings/settings.css';

  let list = $state<ProjectSummary[]>([]);
  let loaded = $state(false);
  let error = $state('');
  /** The switcher's "+ New project" opens this page with ?new=1. */
  let adding = $state(router.route.query.get('new') === '1');

  async function load() {
    try {
      list = await api.projects();
      error = '';
    } catch (e) {
      error = (e as Error).message;
    } finally {
      loaded = true;
    }
  }
  $effect(() => void load());
  $effect(() => bench.ensure());
</script>

<div class="page settings">
  <div class="head">
    <div class="txt">
      <h1>All projects</h1>
      <p class="muted">One sensor node each: its hardware revisions, the boards it runs on, its parts and its sessions.</p>
    </div>
    <button class="btn primary" type="button" disabled={adding} onclick={() => (adding = true)}>New project</button>
  </div>
  {#if error}<div class="s-banner">{error}</div>{/if}
  {#if adding}
    <section class="panel s-card">
      <ProjectForm oncancel={() => (adding = false)} onsaved={(p) => { bench.refresh(); projects.refresh(); location.hash = setupHref(p.id); }} />
    </section>
  {/if}

  <div class="cards">
    {#each list as p (p.id)}
      {@const onBench = bench.projectId === p.id}
      <a class="panel card" class:on={onBench} href={tabHref(p.id, 'overview')}>
        <div class="top">
          <h2>{p.name}</h2>
          {#if p.scratch}<span class="builtin">BUILT IN</span>{/if}
          {#if onBench}<span class="bench">BENCH</span>{/if}
        </div>
        {#if p.notes}<p class="notes">{p.notes}</p>{/if}
        {#if !p.scratch}<div class="revs">
          {#each p.revisions as r (r.id)}<span class="rev" class:cur={r.status === 'current'} class:retired={r.status === 'retired'}>{r.name}{r.status !== 'old' ? ` · ${r.status}` : ''}</span>{/each}
        </div>{/if}
        <div class="ctls">
          {#each p.controllers as c (c.id)}
            <span class="ctl"><b>{c.name}</b> <span class="faint">{c.type_name}</span>{#if bench.controllerId === c.id}<span class="bench small">BENCH</span>{/if}</span>
          {:else}
            <span class="faint">{p.scratch ? 'No boards used here yet' : `No controllers in ${p.current} yet`}</span>
          {/each}
        </div>
        <div class="foot faint">{p.sessions} session{p.sessions === 1 ? '' : 's'}{p.last_session_at ? ` · last ${fmtStarted(p.last_session_at)}` : ''}</div>
      </a>
    {/each}
    {#if loaded && !adding && !list.some((p) => !p.scratch)}
        <div class="panel s-empty">No projects of your own yet. A project is one sensor node: add it, then the boards it runs on (from the controller library) and its parts. Scratch is for a quick test with any board.</div>
    {/if}
  </div>
</div>

<style>
  .page { max-width: 1180px; margin: 0 auto; padding: 16px 24px 32px; display: flex; flex-direction: column; gap: 14px; }
  .head { display: flex; align-items: flex-start; gap: 12px; flex-wrap: wrap; }
  .txt { flex: 1; min-width: 0; display: flex; flex-direction: column; gap: 4px; }
  h1 { margin: 0; font-size: var(--fs-title); }
  .muted { margin: 0; font-size: var(--fs-body); }
  .cards { display: grid; grid-template-columns: repeat(auto-fill, minmax(300px, 1fr)); gap: 12px; }
  .card { padding: 14px 16px; display: flex; flex-direction: column; gap: 8px; color: var(--text); text-decoration: none; }
  .card:hover { border-color: var(--accent); }
  .card.on { border-color: var(--ok); }
  .top { display: flex; align-items: center; gap: 8px; }
  h2 { margin: 0; font-size: var(--fs-heading); }
  .notes { margin: 0; font-size: var(--fs-body); color: var(--muted); display: -webkit-box; -webkit-line-clamp: 2; line-clamp: 2; -webkit-box-orient: vertical; overflow: hidden; }
  .revs { display: flex; gap: 4px; flex-wrap: wrap; }
  .rev { font-size: var(--fs-small); padding: 1px 7px; border-radius: var(--r-pill); background: var(--raised); color: var(--muted); }
  .rev.cur { background: var(--sel); color: var(--accent); font-weight: 600; }
  .rev.retired { color: var(--faint); }
  .ctls { display: flex; flex-direction: column; gap: 2px; font-size: var(--fs-body); }
  .ctl b { font-weight: 600; }
  .foot { font-size: var(--fs-small); margin-top: auto; }
  .bench { font-size: var(--fs-caption); font-weight: 700; color: var(--ok); background: var(--ok-bg); border-radius: var(--r-tag); padding: 1px 5px; letter-spacing: 0.04em; }
  .bench.small { margin-left: 6px; }
  .builtin { font-size: var(--fs-caption); font-weight: 600; color: var(--muted); background: var(--raised); border-radius: var(--r-tag); padding: 1px 5px; letter-spacing: 0.04em; }
  @media (max-width: 720px) { .page { padding: 12px; } }
</style>
