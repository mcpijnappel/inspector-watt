<script lang="ts">
  // The project's name, on top of the second column or (row) in the top row, with the revision and board the page is
  // about. Its menu lists the project on the bench, every project (the open one with its revisions), All projects and New
  // project. Picking one keeps the tab you are on (a session or Compare: its Sessions tab).
  import { bench } from '../lib/bench.svelte';
  import { frame } from '../lib/frame.svelte';
  import { outside } from '../lib/outside';
  import { place } from '../lib/place';
  import { projects } from '../lib/projectlist.svelte';
  import { menuKeys } from '../lib/menukeys';
  import { router, tabHref, tabOf } from '../lib/router.svelte';
  import { sessionList } from '../lib/sessionlist.svelte';

  let { row = false, title }: {
    /** One line, for the top row; else the name with the revision under it. */
    row?: boolean;
    /** Shown in place of the name (the phone's Live). */
    title?: string;
  } = $props();

  let open = $state(false);
  let root: HTMLElement;
  $effect(() => projects.ensure());
  $effect(() => { if (open) projects.refresh(); });

  const pid = $derived(frame.projectId);
  const shown = $derived(projects.byId(pid));
  /** The revision picked with ?rev= (on the tabs that have one). */
  const picked = $derived(router.inProject ? Number(router.route.query.get('rev')) || null : null);
  const revId = $derived(shown?.revisions.find((r) => r.id === picked)?.id ?? shown?.revisions.find((r) => r.name === shown.current)?.id);
  /** What the page is about: a session's own revision and board, on Live those on the bench, else the revision picked or the current one. */
  const about = $derived.by(() => {
    if (!shown) return '';
    const r = router.route;
    const s = r.name === 'session' ? sessionList.byId(r.session) : null;
    const b = r.name === 'project' && r.tab === 'live' && bench.projectId === pid ? bench.now : null;
    const rev = s ? s.revision_name : b ? b.revision.name : shown.revisions.find((x) => x.id === picked)?.name ?? shown.current;
    return [shown.scratch ? null : rev, s ? s.controller_name : b?.controller.name].filter(Boolean).join(' · ');
  });
  const tab = $derived(tabOf(router.route) ?? 'overview');
  const plural = (n: number, w: string) => `${n} ${w}${n === 1 ? '' : 's'}`;
</script>

<div class="anchor" class:row bind:this={root}>
  <button class="switch" type="button" aria-haspopup="menu" aria-expanded={open} onclick={() => (open = !open)}
    aria-label={shown ? `Project: ${shown.name}${about ? `, ${about}` : ''}. Switch project` : 'Pick a project'}>
    <span class="name" title={shown?.name}>{title ?? shown?.name ?? (projects.loaded && !projects.list.length ? 'No projects' : 'Projects')}</span>
    <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.5" aria-hidden="true"><path d={open ? 'M18 15l-6-6-6 6' : 'M6 9l6 6 6-6'}></path></svg>
    {#if about && title == null}<span class="rev">{about}</span>{/if}
  </button>
  {#if open}
    <div class="popover menu" role="menu" aria-label="Projects" use:place={'left'} use:menuKeys
      use:outside={(e) => { if (e instanceof KeyboardEvent || !root.contains(e?.target as Node)) open = false; }}>
      {#if bench.now}
        <div class="sec">On the bench</div>
        <a class="item" role="menuitem" href={tabHref(bench.now.project.id, tab)} onclick={() => (open = false)}>
          <span class="dot" class:ok={bench.powered}></span>
          <span class="txt"><strong>{bench.now.project.name}</strong><span class="sub">{bench.now.controller.name} · {bench.now.revision.name} · <span class="mono">{bench.powerText}</span></span></span>
          <span class="tag">BENCH</span>
        </a>
        <div class="hr"></div>
      {/if}
      <div class="sec">Projects</div>
      {#each projects.list as p (p.id)}
        <a class="item" role="menuitem" href={tabHref(p.id, tab)} aria-current={p.id === pid ? 'true' : undefined} onclick={() => (open = false)}>
          <span class="dot blank"></span>
          <span class="txt"><strong>{p.name}</strong><span class="sub">{(p.scratch ? ['built in · any board, for a quick test', plural(p.sessions, 'session')] : [p.current, plural(p.controllers.length, 'controller'), plural(p.sessions, 'session')]).filter(Boolean).join(' · ')}</span></span>
          {#if p.id === pid}
            <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.5" class="tick" role="img" aria-label="Open now"><path d="M5 12l5 5L20 7"></path></svg>
          {/if}
        </a>
        {#if p.id === pid && p.revisions.length > 1 && tab !== 'live'}
          <div class="revs" role="group" aria-label="Revisions of {p.name}">
            {#each p.revisions as r (r.id)}
              <a class="revlink" role="menuitem" href={tabHref(p.id, tab, r.id)} aria-current={r.id === revId ? 'true' : undefined} onclick={() => (open = false)}>{r.name}{r.status !== 'old' ? ` · ${r.status}` : ''}</a>
            {/each}
          </div>
        {/if}
      {:else}
        <p class="sub pad">{projects.loaded ? 'No projects yet.' : 'Loading…'}</p>
      {/each}
      <div class="hr"></div>
      <a class="item link" role="menuitem" href="#/projects" onclick={() => (open = false)}>All projects</a>
      <a class="item link" role="menuitem" href="#/projects?new=1" onclick={() => (open = false)}>+ New project</a>
    </div>
  {/if}
</div>

<style>
  .anchor { position: relative; min-width: 0; }
  .switch { display: grid; grid-template-columns: minmax(0, 1fr) auto; align-items: center; gap: 2px 8px; width: 100%; min-height: 44px; padding: 4px 8px; border: 0; border-radius: var(--r-control); background: transparent; color: var(--text); text-align: left; cursor: pointer; }
  .switch:hover, .switch[aria-expanded='true'] { background: var(--raised); }
  .switch svg { color: var(--faint); }
  .name { font: 600 var(--fs-title)/1.2 var(--display); overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
  .rev { grid-column: 1 / -1; font-size: var(--fs-small); color: var(--muted); overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
  .row .switch { display: flex; }
  .row .rev { flex: 0 1 auto; min-width: 0; }
  .revs { display: flex; flex-wrap: wrap; gap: 6px; padding: 4px 14px 8px 32px; }
  .revlink { display: inline-flex; align-items: center; min-height: 30px; padding: 0 10px; border: 1px solid var(--line); border-radius: var(--r-pill); font-size: var(--fs-small); color: var(--text); text-decoration: none; }
  .revlink:hover { border-color: var(--faint); }
  .revlink[aria-current='true'] { border-color: var(--accent); background: var(--sel); font-weight: 600; }
  @media (pointer: coarse) { .revlink { min-height: 44px; } }
  .menu { width: 380px; max-height: min(75vh, 600px); overflow-y: auto; padding: 6px 0; display: flex; flex-direction: column; }
  .sec { padding: 10px 14px 4px; font-size: var(--fs-caption); font-weight: 600; letter-spacing: 0.06em; text-transform: uppercase; color: var(--muted); }
  .item { display: flex; align-items: center; gap: 10px; min-height: 44px; padding: 8px 14px; color: var(--text); text-decoration: none; box-sizing: border-box; }
  .item:hover { background: var(--raised); }
  .item[aria-current='true'] { background: var(--sel); }
  .item.link { color: var(--accent); font-weight: 500; }
  .dot.blank { background: transparent; }
  .txt { display: flex; flex-direction: column; gap: 2px; flex: 1; min-width: 0; }
  .txt strong { font-weight: 600; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
  .sub { font-size: var(--fs-small); color: var(--muted); }
  .tag { font-size: var(--fs-caption); font-weight: 600; letter-spacing: 0.05em; color: var(--ok); background: var(--ok-bg); padding: 2px 6px; border-radius: var(--r-tag); }
  .tick { color: var(--accent); flex: none; }
  .hr { height: 1px; background: var(--line); margin: 6px 0; }
  .pad { margin: 0; padding: 4px 14px; }
  @media (max-width: 720px) { .menu { width: calc(100vw - 24px); } }
</style>
