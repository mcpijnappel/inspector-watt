<script lang="ts">
  // Delete a project, as a popup: its revisions, controllers and parts go; its sessions move to Scratch, or, when
  // ticked, are deleted too, for good. Not while one of its boards is on the bench (the API says so).
  import { api, type Project } from '../../lib/api';

  let { project, ondeleted, onclose }: { project: Project; ondeleted: () => void; onclose: () => void } = $props();

  let what = $state<'scratch' | 'delete'>('scratch');
  let busy = $state(false);
  let error = $state('');
  const n = $derived(project.sessions);
  const plural = (k: number) => `${k} session${k === 1 ? '' : 's'}`;
  const one = $derived(n === 1);

  async function remove() {
    busy = true;
    error = '';
    try {
      await api.deleteProject(project.id, n ? what : 'scratch');
      ondeleted();
    } catch (e) {
      error = (e as Error).message;
    } finally {
      busy = false;
    }
  }
  function onkey(e: KeyboardEvent) {
    if (e.key === 'Escape' && !busy) {
      e.preventDefault();
      onclose();
    }
  }
</script>

<svelte:window onkeydown={onkey} />

<div class="backdrop" role="presentation" onpointerdown={(e) => e.target === e.currentTarget && !busy && onclose()}>
  <div class="dialog panel" role="alertdialog" aria-modal="true" aria-labelledby="del-title" aria-describedby="del-what">
    <div class="panel-head">
      <h2 id="del-title">Delete {project.name}?</h2>
      <span class="spacer"></span>
      <button class="btn small ghost icon" type="button" aria-label="Close" onclick={onclose}>×</button>
    </div>
    <div class="body">
      <p id="del-what">{project.revisions.length === 1 ? 'Its revision, with its' : `Its ${project.revisions.length} revisions, with their`} controllers and parts, go{project.revisions.length === 1 ? 'es' : ''}, and so do its phase rules. This can't be undone.</p>
      {#if n}
        <fieldset>
          <legend>Its {plural(n)}</legend>
          <label class="opt" class:on={what === 'scratch'}>
            <input type="radio" name="sessions" value="scratch" bind:group={what} />
            <span><b>Move {one ? 'it' : 'them'} to Scratch</b><span class="sub">{one ? 'It stays' : 'They stay'}, without a controller, and {one ? 'is' : 'are'} read with Scratch's phase rules; move {one ? 'it' : 'one'} to another project later.</span></span>
          </label>
          <label class="opt danger" class:on={what === 'delete'}>
            <input type="radio" name="sessions" value="delete" bind:group={what} />
            <span><b>Delete {one ? 'it' : 'them'} too</b><span class="sub">{one ? 'The session, its' : `The ${plural(n)}, their`} measurements and logs, for good.</span></span>
          </label>
        </fieldset>
      {:else}
        <p class="sub">It has no sessions.</p>
      {/if}
      {#if error}<p class="error">{error}</p>{/if}
    </div>
    <div class="foot">
      <button class="btn ghost" type="button" onclick={onclose}>Cancel</button>
      <button class="btn danger" type="button" disabled={busy} onclick={remove}>
        {n && what === 'delete' ? `Delete project and ${plural(n)}` : 'Delete project'}
      </button>
    </div>
  </div>
</div>

<style>
  .backdrop { position: fixed; inset: 0; z-index: 100; background: var(--backdrop); display: flex; align-items: flex-start; justify-content: center; padding: 12vh 12px; overflow: auto; }
  .dialog { width: min(480px, 100%); display: flex; flex-direction: column; box-shadow: var(--shadow); }
  .panel-head h2 { font-family: var(--display); font-size: var(--fs-title); }
  .body { padding: 14px 16px; display: flex; flex-direction: column; gap: 12px; font-size: var(--fs-body); }
  p { margin: 0; }
  fieldset { border: 0; margin: 0; padding: 0; display: flex; flex-direction: column; gap: 8px; }
  legend { font-weight: 600; margin-bottom: 6px; padding: 0; }
  .opt { display: flex; align-items: flex-start; gap: 10px; padding: 10px 12px; border: 1px solid var(--line); border-radius: var(--r-control); cursor: pointer; }
  .opt input { margin: 3px 0 0; accent-color: var(--accent); }
  .opt.on { border-color: var(--accent); background: var(--sel); }
  .opt.danger.on { border-color: var(--rec); background: var(--rec-bg); }
  .opt.danger input { accent-color: var(--rec-strong); }
  .opt b { display: block; font-weight: 600; }
  .sub { display: block; font-size: var(--fs-small); color: var(--muted); }
  .foot { display: flex; justify-content: flex-end; gap: 8px; flex-wrap: wrap; padding: 10px 16px; border-top: 1px solid var(--line); }
  .btn.danger { background: var(--rec-strong); border-color: var(--rec-strong); color: #fff; }
  @media (max-width: 720px) { .backdrop { padding: 12px; align-items: center; } }
</style>
