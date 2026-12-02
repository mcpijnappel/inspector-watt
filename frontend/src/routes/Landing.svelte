<script lang="ts">
  // Where the app lands (#/, the logo, and every old address such as #/live or #/sessions/14):
  // a board on the bench → its project's Overview; nothing on the bench → the project opened last (Scratch too), else
  // the first one; a new install → "What is on your bench?" first; no projects of your own → a welcome page: New project, or put a board on the bench in Scratch.
  import ProjectForm from '../components/project/ProjectForm.svelte';
  import FirstStart from '../components/instruments/FirstStart.svelte';
  import { api } from '../lib/api';
  import { bench } from '../lib/bench.svelte';
  import { projects } from '../lib/projectlist.svelte';
  import { router, tabHref } from '../lib/router.svelte';
  import { ownProjects, scratchDialog, scratchProject } from '../lib/scratch.svelte';
  import '../components/settings/settings.css';

  let error = $state('');
  let welcome = $state(false);
  let first = $state(false);

  $effect(() => {
    let gone = false;
    Promise.all([bench.load(), projects.load()])
      .then(async () => {
        if (bench.projectId == null && !ownProjects().length) first = await api.setup().then((s) => s.first_start, () => false);
        if (gone || first) return;
        const last = projects.byId(router.projectId);
        if (router.projectId != null && !last) router.forget(router.projectId);
        const pid = bench.projectId ?? last?.id ?? ownProjects()[0]?.id ?? null;
        if (pid != null) location.replace(tabHref(pid, 'overview'));
        else welcome = true;
      })
      .catch((e) => (error = (e as Error).message));
    return () => (gone = true);
  });
  const scratch = $derived(scratchProject());
</script>

<div class="page settings">
  {#if error}
    <div class="s-banner">{error}</div>
  {:else if first}
    <FirstStart onskip={() => { first = false; welcome = true; }} />
  {:else if welcome}
    <div class="txt">
      <h1>Welcome to Inspector Watt</h1>
      <p class="muted">Everything happens inside a project: one sensor node, its hardware revisions, the boards it runs on and their sessions. Make the first one, or try a board in Scratch first.</p>
    </div>
    <div class="ways">
      <section class="panel s-card way">
        <h2>New project</h2>
        <p class="muted small">Then add the boards it runs on and put one on the bench.</p>
        <ProjectForm onsaved={(p) => { bench.refresh(); projects.refresh(); location.hash = tabHref(p.id, 'hardware'); }} />
      </section>
      <section class="panel s-card way try">
        <h2>Just try a board</h2>
        <p class="muted small">Scratch is built in, for a board that isn't part of a project: a Generic board (you set the voltage and its max) or one from the library. Its sessions can move to a project later.</p>
        <div class="acts">
          <button class="btn primary" type="button" disabled={!scratch} onclick={() => scratchDialog.show()}>Put a board on the bench in Scratch</button>
          {#if scratch}<a class="btn ghost" href={tabHref(scratch.id, 'overview')}>Open Scratch</a>{/if}
        </div>
      </section>
    </div>
  {:else}
    <p class="muted">Loading…</p>
  {/if}
</div>

<style>
  .page { max-width: 1000px; margin: 0 auto; padding: 32px 24px; display: flex; flex-direction: column; gap: 16px; }
  .txt { display: flex; flex-direction: column; gap: 8px; }
  h1 { margin: 0; font-size: var(--fs-title); }
  h2 { margin: 0; font-size: var(--fs-heading); font-weight: 600; }
  .muted { margin: 0; max-width: 72ch; }
  .small { font-size: var(--fs-small); }
  .ways { display: grid; grid-template-columns: minmax(0, 3fr) minmax(0, 2fr); gap: 16px; align-items: start; }
  .way { display: flex; flex-direction: column; gap: 10px; }
  .acts { display: flex; gap: 8px; flex-wrap: wrap; }
  @media (max-width: 720px) {
    .page { padding: 16px 12px; }
    .ways { grid-template-columns: minmax(0, 1fr); }
    .way.try { order: -1; } /* the short one first: the form is long on a phone */
  }
</style>
