<script lang="ts">
  // Move a session to another project, revision and controller (a Scratch session into the project it turned out to be
  // for, or one recorded on the wrong board). The revision starts at the project's current one; the controller at the
  // one built on the same library board as the session's, else the only one, else "not known". What applied when it
  // was recorded stays in its settings. Not while it records. Afterwards the session opens in its new project.
  import { api, type Project, type SessionDetail } from '../lib/api';
  import { projects } from '../lib/projectlist.svelte';
  import { sessionList } from '../lib/sessionlist.svelte';
  import { sessionHref } from '../lib/router.svelte';

  let { session, onclose }: { session: SessionDetail; onclose: () => void } = $props();

  // svelte-ignore state_referenced_locally
  const s0 = session;
  const scratchId = $derived(projects.list.find((p) => p.scratch)?.id ?? null);
  // a Scratch session usually goes to a project of your own: start at the first one
  let pid = $state<number | null>(null);
  let project = $state<Project | null>(null);
  let rid = $state<number | null>(null);
  let cid = $state<number | null>(null);
  let busy = $state(false);
  let error = $state('');

  $effect(() => {
    projects.load().then(() => {
      if (pid != null) return;
      const own = projects.list.filter((p) => !p.scratch && p.id !== s0.project_id);
      pid = (s0.project_id === scratchId ? own[0]?.id : null) ?? projects.list.find((p) => p.id !== s0.project_id)?.id ?? s0.project_id ?? null;
    }).catch((e) => (error = (e as Error).message));
  });
  $effect(() => {
    const id = pid;
    project = null;
    if (id == null) return;
    api.project(id).then((p) => {
      if (pid !== id) return;
      project = p;
      rid = p.revisions[0]?.id ?? null;
    }).catch((e) => (error = (e as Error).message));
  });
  const rev = $derived(project?.revisions.find((r) => r.id === rid) ?? null);
  $effect(() => {
    // the controller: the one on the same library board as the session's, else the only one, else not known
    if (!rev) return void (cid = null);
    const type = (s0.config.bench as { controller_type?: string } | undefined)?.controller_type;
    const same = rev.controllers.find((c) => c.id === s0.controller_id) ?? rev.controllers.find((c) => type && c.type.name === type);
    cid = (same ?? (rev.controllers.length === 1 ? rev.controllers[0] : null))?.id ?? null;
  });
  const same = $derived(pid === s0.project_id && rid === s0.revision_id && cid === (s0.controller_id ?? null));

  async function move(e: SubmitEvent) {
    e.preventDefault();
    if (pid == null) return;
    busy = true;
    error = '';
    try {
      const s = await api.moveSession(s0.id, { project_id: pid, revision_id: rid, controller_id: cid });
      projects.refresh();
      void sessionList.load();
      onclose();
      location.hash = sessionHref(s);
    } catch (err) {
      error = (err as Error).message;
    } finally {
      busy = false;
    }
  }
</script>

<form class="panel move" onsubmit={move} aria-labelledby="move-title">
  <div class="head">
    <h2 id="move-title">Move #{s0.id} to another project</h2>
    <p class="muted">Now in {s0.project_name ?? 'no project'}{s0.revision_name && s0.revision_name !== s0.project_name ? ` · ${s0.revision_name}` : ''}{s0.controller_name ? ` · ${s0.controller_name}` : ''}. The recording stays as it is; what applied when it was recorded stays in its settings. Its phases are then read with that project's rules.</p>
  </div>
  <div class="grid">
    <label class="field">Project
      <select class="input" bind:value={pid}>
        {#each projects.list as p (p.id)}<option value={p.id}>{p.name}{p.scratch ? ' (built in)' : ''}{p.id === s0.project_id ? ' · now' : ''}</option>{/each}
      </select>
    </label>
    {#if project && !project.scratch}
      <label class="field">Revision
        <select class="input" bind:value={rid}>
          {#each project.revisions as r (r.id)}<option value={r.id}>{r.name}{r.status !== 'old' ? ` · ${r.status}` : ''}</option>{/each}
        </select>
      </label>
    {/if}
    <label class="field">{project?.scratch ? 'Board' : 'Controller'}
      <select class="input" bind:value={cid} disabled={!rev}>
        <option value={null}>not known</option>
        {#each rev?.controllers ?? [] as c (c.id)}<option value={c.id}>{c.name} · {c.type.name}</option>{/each}
      </select>
    </label>
  </div>
  {#if error}<p class="error">{error}</p>{/if}
  <div class="acts">
    <button class="btn ghost" type="button" onclick={onclose}>Cancel</button>
    <button class="btn primary" type="submit" disabled={busy || pid == null || !project || same || session.status === 'running'}
      title={session.status === 'running' ? 'Stop the recording first' : ''}>Move</button>
  </div>
</form>

<style>
  .move { padding: 14px 16px; display: flex; flex-direction: column; gap: 12px; border-color: var(--accent); }
  .head { display: flex; flex-direction: column; gap: 4px; }
  h2 { margin: 0; font-size: var(--fs-heading); font-weight: 600; }
  p { margin: 0; font-size: var(--fs-body); }
  .grid { display: grid; grid-template-columns: repeat(auto-fill, minmax(200px, 1fr)); gap: 12px; }
  select.input { min-height: 38px; }
  .acts { display: flex; gap: 8px; justify-content: flex-end; flex-wrap: wrap; }
</style>
