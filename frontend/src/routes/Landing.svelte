<script lang="ts">
  // Where the app lands (#/, the logo, and every old address such as #/live or #/sessions/14):
  // a board on the bench → its project's Overview; nothing on the bench → the project opened last (else the first);
  // no projects → a welcome page with New project.
  import ProjectForm from '../components/project/ProjectForm.svelte';
  import { bench } from '../lib/bench.svelte';
  import { projects } from '../lib/projectlist.svelte';
  import { router, tabHref } from '../lib/router.svelte';
  import '../components/settings/settings.css';

  let error = $state('');
  let welcome = $state(false);

  $effect(() => {
    let gone = false;
    Promise.all([bench.load(), projects.load()])
      .then(() => {
        if (gone) return;
        const last = projects.byId(router.projectId);
        if (router.projectId != null && !last) router.forget(router.projectId);
        const pid = bench.projectId ?? last?.id ?? projects.list[0]?.id ?? null;
        if (pid != null) location.replace(tabHref(pid, 'overview'));
        else welcome = true;
      })
      .catch((e) => (error = (e as Error).message));
    return () => (gone = true);
  });
</script>

<div class="page settings">
  {#if error}
    <div class="s-banner">{error}</div>
  {:else if welcome}
    <div class="txt">
      <h1>Welcome to Inspector Watt</h1>
      <p class="muted">Everything happens inside a project: one sensor node, its hardware revisions, the boards it runs on and their sessions. Make the first one, then put one of its boards on the bench.</p>
    </div>
    <section class="panel s-card">
      <ProjectForm onsaved={(p) => { bench.refresh(); projects.refresh(); location.hash = tabHref(p.id, 'hardware'); }} />
    </section>
  {:else}
    <p class="muted">Loading…</p>
  {/if}
</div>

<style>
  .page { max-width: 720px; margin: 0 auto; padding: 32px 24px; display: flex; flex-direction: column; gap: 16px; }
  .txt { display: flex; flex-direction: column; gap: 8px; }
  h1 { margin: 0; font-size: var(--fs-title); }
  .muted { margin: 0; }
  @media (max-width: 720px) { .page { padding: 16px 12px; } }
</style>
