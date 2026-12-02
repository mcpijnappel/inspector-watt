<script lang="ts">
  // Live of a project that isn't on the bench: Live always shows the board on the bench, so this lists the project's
  // controllers (revisions that aren't retired), each with Put on the bench. A powered board is switched off first,
  // after asking (the next board may not take the same voltage); nothing switches on by itself. Not while recording.
  // Scratch: "Put a board on the bench" opens its dialog (a Generic board or any library board). With nothing on the
  // bench at all it says why there's nothing to record: a session needs a board on the bench to know its project.
  import { type Project, type ProjectController } from '../../lib/api';
  import { bench } from '../../lib/bench.svelte';
  import { volts } from '../../lib/controllers';
  import { fwText } from '../../lib/firmware';
  import { fmtStarted } from '../../lib/format';
  import { live } from '../../lib/live.svelte';
  import { sessionHref, tabHref } from '../../lib/router.svelte';
  import { scratchDialog, scratchProject } from '../../lib/scratch.svelte';

  let { project }: { project: Project } = $props();

  let confirm = $state<ProjectController | null>(null);
  let busy = $state(false);
  let error = $state('');

  const recording = $derived(!!live.status?.session?.active);
  const revs = $derived(project.revisions.filter((r) => r.status !== 'retired'));
  const all = $derived(revs.flatMap((r) => r.controllers));
  const cur = $derived(project.revisions[0] ?? null);
  const scratch = $derived(scratchProject());

  async function put(c: ProjectController, switchOff = false) {
    if (bench.powered && !switchOff) return void (confirm = c);
    busy = true;
    error = '';
    try {
      await bench.switchTo(c.id, switchOff);
      confirm = null;
    } catch (e) {
      error = (e as Error).message;
    } finally {
      busy = false;
    }
  }
  const hint = (c: ProjectController) => [c.type.name, c.power_input, volts(c.voltage_mv), c.limit_mv ? `max ${volts(c.limit_mv)}` : ''].filter(Boolean).join(' · ');
</script>

<div class="page">
  <section class="panel box">
    <div class="txt">
      <h1>{project.name} isn't on the bench</h1>
      <p class="muted">Live always shows the board on the bench. To watch {project.name}, {project.scratch ? 'put a board on the bench here: a Generic board or one from the library' : 'put one of its controllers on the bench'}.{#if bench.now}{' '}{bench.now.label} {bench.powered ? 'is switched off first, and it' : ''} keeps its own settings.{/if}</p>
    </div>
    {#if bench.loaded && !bench.now}
      <div class="notice" role="status">
        <b>Nothing is on the bench, so nothing can be recorded.</b>
        <span>A session needs a board on the bench to know its project. Put one of {project.scratch ? 'your boards' : `${project.name}'s controllers`} on the bench{project.scratch || !scratch ? '' : ', or a board in Scratch for a quick test'}.</span>
      </div>
    {/if}
    {#if project.scratch}
      <div class="row"><button class="btn primary" type="button" disabled={busy || recording} onclick={() => scratchDialog.show()}>Put a board on the bench…</button></div>
    {:else if bench.loaded && !bench.now && scratch}
      <div class="row"><button class="btn ghost" type="button" disabled={busy || recording} onclick={() => scratchDialog.show()}>A board in Scratch…</button></div>
    {/if}
    {#if error}<div class="error">{error}</div>{/if}
    {#if confirm}
      <div class="confirm" role="alert">
        <p>{bench.now?.label ?? 'The board'} is powered. Switch it off and put <strong>{confirm.name}</strong> on the bench?</p>
        <div class="row">
          <button class="btn primary" type="button" disabled={busy} onclick={() => confirm && put(confirm, true)}>Switch off and put on the bench</button>
          <button class="btn ghost" type="button" onclick={() => (confirm = null)}>Cancel</button>
        </div>
      </div>
    {/if}
    {#each revs as r (r.id)}
      {#if r.controllers.length}
        <div class="tablewrap">
          <table>
            <thead><tr><th scope="col">{project.scratch ? 'Boards used in Scratch' : `Controller in ${r.name}${r.status === 'current' ? '' : ` · ${r.status}`}`}</th><th scope="col">Firmware on it</th><th scope="col">Last session</th><th scope="col"><span class="sr-only">Put on the bench</span></th></tr></thead>
            <tbody>
              {#each r.controllers as c (c.id)}
                <tr>
                  <td><b>{c.name}</b><span class="sub">{hint(c)}</span></td>
                  <td>{#if c.firmware}<span class="fw">{fwText(c.firmware)}</span>{:else}<span class="faint">unknown</span>{/if}</td>
                  <td>{#if c.last_session}<a href={sessionHref({ id: c.last_session.id, project_id: project.id })}>#{c.last_session.id} {c.last_session.name}</a><span class="sub">{fmtStarted(c.last_session.started_at)}</span>{:else}<span class="faint">no sessions yet</span>{/if}</td>
                  <td class="act">
                    <button class="btn primary" type="button" disabled={busy || recording || !!confirm} title={recording ? 'A session is recording: stop it first' : ''}
                      onclick={() => put(c)}>Put on the bench</button>
                  </td>
                </tr>
              {/each}
            </tbody>
          </table>
        </div>
      {/if}
    {/each}
    {#if !all.length && !project.scratch}
      <p class="muted">{project.name} has no controllers yet. <a href={tabHref(project.id, 'hardware')}>Add one on the Hardware tab</a>.</p>
    {/if}
    {#if recording}<p class="small muted">A session is recording: stop it to change the board.</p>{/if}
    <p class="small muted">The power and logs set for a controller apply when it goes on the bench. Nothing switches on by itself: press On on Live.</p>
  </section>

  <section class="cards">
    <a class="panel card" href={tabHref(project.id, 'sessions')}><b>Sessions</b><span class="sub">{project.sessions} recording{project.sessions === 1 ? '' : 's'} of {project.name}</span></a>
    <a class="panel card" href={tabHref(project.id, 'hardware')}><b>Hardware</b><span class="sub">{cur ? `${project.scratch ? '' : `${cur.name} · `}${cur.controllers.length} ${project.scratch ? 'board' : 'controller'}${cur.controllers.length === 1 ? '' : 's'} · ${cur.sensors.length ? `${cur.sensors.length} part${cur.sensors.length === 1 ? '' : 's'}` : 'no sensors yet'}` : 'no revisions'}</span></a>
    <a class="panel card" href={tabHref(project.id, 'phases')}><b>Phases</b><span class="sub">{project.phases.length ? project.phases.join(' → ') : 'no phase rules yet'}</span></a>
  </section>
  <p class="small muted">Everything except Live works for any project, on the bench or not.</p>
</div>

<style>
  .page { max-width: 1100px; margin: 0 auto; padding: 24px 24px 32px; display: flex; flex-direction: column; gap: 16px; }
  .box { padding: 24px; display: flex; flex-direction: column; gap: 16px; border-radius: var(--r-panel); }
  .txt { display: flex; flex-direction: column; gap: 8px; }
  h1 { margin: 0; font-size: var(--fs-title); }
  p { margin: 0; }
  .muted { max-width: 72ch; }
  .small { font-size: var(--fs-small); }
  .tablewrap { border: 1px solid var(--line); border-radius: var(--r-control); overflow-x: auto; }
  table { width: 100%; border-collapse: collapse; font-size: var(--fs-body); }
  th { text-align: left; font-size: var(--fs-small); font-weight: 500; color: var(--muted); background: var(--bg); padding: 10px 16px; }
  td { padding: 12px 16px; border-top: 1px solid var(--line); vertical-align: middle; }
  td b { font-weight: 600; display: block; }
  .sub { display: block; font-size: var(--fs-small); color: var(--muted); }
  .faint { color: var(--faint); }
  .act { text-align: right; width: 1%; }
  .notice { display: flex; flex-direction: column; gap: 2px; padding: 10px 14px; border-radius: var(--r-control); background: var(--warn-bg); font-size: var(--fs-body); }
  .notice b { color: var(--warn); font-weight: 600; }
  .confirm { display: flex; flex-direction: column; gap: 8px; padding: 12px 14px; border: 1px solid var(--line); border-radius: var(--r-control); background: var(--raised); }
  .row { display: flex; gap: 8px; flex-wrap: wrap; }
  .cards { display: grid; grid-template-columns: repeat(auto-fit, minmax(240px, 1fr)); gap: 12px; }
  .card { padding: 16px; display: flex; flex-direction: column; gap: 6px; text-decoration: none; color: var(--text); border-radius: var(--r-panel); }
  .card:hover { border-color: var(--faint); }
  @media (max-width: 720px) {
    .page { padding: 12px; }
    .box { padding: 16px; }
    th:nth-child(2), td:nth-child(2), th:nth-child(3), td:nth-child(3) { display: none; }
  }
</style>
