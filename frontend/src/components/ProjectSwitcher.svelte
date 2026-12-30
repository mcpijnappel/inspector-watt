<script lang="ts">
  // The project switcher at the left of the top bar: the open project and its revision; the menu lists the project on
  // the bench, every project, All projects and New project. Picking one keeps the tab you are on (a session or
  // Compare: its Sessions tab).
  import { bench } from '../lib/bench.svelte';
  import { outside } from '../lib/outside';
  import { place } from '../lib/place';
  import { projects } from '../lib/projectlist.svelte';
  import { router, tabHref, tabOf } from '../lib/router.svelte';

  let open = $state(false);
  $effect(() => projects.ensure());
  $effect(() => { if (open) projects.refresh(); });

  const pid = $derived(router.projectId);
  const shown = $derived(projects.byId(pid));
  /** The revision shown: the one picked with ?rev=, else the current one. */
  const revName = $derived.by(() => {
    const rev = router.inProject ? router.route.query.get('rev') : null;
    return shown?.revisions.find((r) => String(r.id) === rev)?.name ?? shown?.current ?? '';
  });
  const tab = $derived(tabOf(router.route) ?? 'overview');
  const plural = (n: number, w: string) => `${n} ${w}${n === 1 ? '' : 's'}`;
</script>

<div class="anchor">
  <button class="switch" type="button" aria-haspopup="menu" aria-expanded={open} onclick={() => (open = !open)}
    aria-label={shown ? `Project: ${shown.name}${revName ? `, ${revName}` : ''}. Switch project` : 'Pick a project'}>
    <span class="name">{shown?.name ?? (projects.loaded && !projects.list.length ? 'No projects' : 'Projects')}</span>
    {#if revName && !shown?.scratch}<span class="rev">{revName}</span>{/if}
    <svg width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.5" aria-hidden="true"><path d={open ? 'M18 15l-6-6-6 6' : 'M6 9l6 6 6-6'}></path></svg>
  </button>
  {#if open}
    <div class="popover menu" role="menu" aria-label="Projects" use:place={'left'} use:outside={() => (open = false)}>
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
  .switch { display: flex; align-items: center; gap: 8px; height: 44px; max-width: 100%; padding: 0 12px; border: 1px solid var(--line); border-radius: var(--r-control); background: var(--panel); color: var(--text); font: 600 var(--fs-heading) var(--font); cursor: pointer; }
  .switch[aria-expanded='true'] { border-color: var(--accent); box-shadow: 0 0 0 3px var(--sel); }
  .switch svg { flex: none; }
  .name { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
  .rev { font-size: var(--fs-small); font-weight: 500; color: var(--muted); white-space: nowrap; }
  .menu { left: 0; top: calc(100% + 6px); width: 380px; max-width: calc(100vw - 24px); max-height: min(75vh, 600px); overflow-y: auto; padding: 6px 0; display: flex; flex-direction: column; }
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
  @media (max-width: 720px) {
    .rev { display: none; }
    .menu { width: calc(100vw - 24px); }
  }
</style>
