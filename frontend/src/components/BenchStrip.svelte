<script lang="ts">
  // The strip under the top bar while you look at a project that isn't the one on the bench, on every tab:
  // "You're looking at X. The bench has Y · board, powered." with a link back to Y (the same tab).
  import { bench } from '../lib/bench.svelte';
  import { projects } from '../lib/projectlist.svelte';
  import { router, tabHref, tabOf } from '../lib/router.svelte';

  const open = $derived(router.inProject ? projects.byId(router.projectId) : undefined);
  const shown = $derived(!!bench.now && !!open && bench.projectId !== open.id);
  const state = $derived(bench.powered == null ? '' : bench.powered ? ', powered' : ', switched off');
</script>

{#if shown && bench.now && open}
  <div class="strip" role="status">
    <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" aria-hidden="true"><circle cx="12" cy="12" r="9"></circle><path d="M12 8h.01M11 12h1v5h1"></path></svg>
    <span>You're looking at <strong>{open.name}</strong>. The bench has <strong>{bench.now.label}</strong>{state}.</span>
    <a href={tabHref(bench.now.project.id, tabOf(router.route) ?? 'overview')}>Back to {bench.now.project.name}</a>
  </div>
{/if}

<style>
  .strip { display: flex; flex-wrap: wrap; align-items: center; gap: 8px 12px; padding: 10px 24px; background: var(--sel); border-bottom: 1px solid var(--line); font-size: var(--fs-body); color: var(--text); }
  .strip svg { flex: none; }
  strong { font-weight: 600; }
  a { font-weight: 500; }
  @media (max-width: 720px) { .strip { padding: 8px 12px; } }
</style>
