<script lang="ts">
  // The Hardware tab (#/p/<id>/hardware?rev=<rid>): on the left the project's revisions (current on top, retired below,
  // New revision) and its batteries; on the right the revision picked: its battery, Edit and Retire, its controllers,
  // its voltage checks (Power), its pin map (Pins), Logs & buses and sensors. Scratch (built in) has one revision, so
  // no list, no revision of its own to edit, no power design and no pin map.
  import BatteriesCard from './BatteriesCard.svelte';
  import ControllersPanel from './ControllersPanel.svelte';
  import LogsPanel from './LogsPanel.svelte';
  import PinsPanel from './PinsPanel.svelte';
  import PowerPanel from './PowerPanel.svelte';
  import RevisionForm from './RevisionForm.svelte';
  import SensorsPanel from './SensorsPanel.svelte';
  import { api, type Project, type Revision } from '../../lib/api';
  import { batteryText } from '../../lib/battery';
  import { bench } from '../../lib/bench.svelte';
  import { nextRevisionName } from '../../lib/projects';
  import { tabHref } from '../../lib/router.svelte';

  type Props = { project: Project; rev: Revision; onchange: (p: Project) => void; onreload: () => void };
  let { project, rev, onchange, onreload }: Props = $props();

  let adding = $state(false);
  /** The Sensors editor, opened by the Power panel's "Fix in Sensors" too. */
  let sensorsMode = $state<'edit' | 'add' | null>(null);
  function fixSensors() {
    sensorsMode = rev.sensors.length ? 'edit' : 'add';
    requestAnimationFrame(() => document.getElementById('sensors')?.scrollIntoView({ behavior: 'smooth', block: 'start' }));
  }
  let newName = $state('');
  let editing = $state(false);
  let confirm = $state<'retire' | 'delete' | null>(null);
  let busy = $state(false);
  let error = $state('');
  // another revision picked: its forms start closed
  $effect(() => {
    void rev.id;
    editing = false;
    confirm = null;
    error = '';
  });

  const n = (k: number, w: string) => `${k} ${w}${k === 1 ? '' : 's'}`;
  const day = (iso: string) => new Date(iso).toLocaleString('en-GB', { day: 'numeric', month: 'short' });
  const onBench = $derived(rev.controllers.some((c) => c.id === bench.controllerId));
  const projectDefault = $derived(project.batteries.find((b) => b.default));

  async function act(fn: () => Promise<Project>): Promise<Project | null> {
    busy = true;
    error = '';
    try {
      const p = await fn();
      onchange(p);
      confirm = null;
      return p;
    } catch (e) {
      error = (e as Error).message;
      return null;
    } finally {
      busy = false;
    }
  }
  const body = (change: Partial<Revision>) => {
    const { name, status, notes, overrides, power } = { ...rev, ...change };
    return { name, status, notes, overrides, power };
  };
  async function add(e: SubmitEvent) {
    e.preventDefault();
    const p = await act(() => api.newRevision(project.id, newName.trim(), rev.id));
    if (!p) return;
    adding = false;
    location.hash = tabHref(project.id, 'hardware', p.revisions[0].id);
  }
  async function pickBattery(sel: HTMLSelectElement) {
    const { battery: _, ...o } = rev.overrides;
    const ok = await act(() => api.updateRevision(rev.id, body({ overrides: sel.value ? { ...o, battery: sel.value } : o })));
    if (!ok) sel.value = rev.overrides.battery ?? '';
  }
  async function remove() {
    if (await act(() => api.deleteRevision(rev.id))) location.hash = tabHref(project.id, 'hardware');
  }
</script>

<div class="hw">
  <aside>
    {#if !project.scratch}
      <section class="panel revs" aria-label="Revisions">
        <h2 class="eyebrow">Revisions</h2>
        {#each project.revisions as r (r.id)}
          <a class="rev" class:retired={r.status === 'retired'} href={tabHref(project.id, 'hardware', r.id)} aria-current={r.id === rev.id ? 'true' : undefined}>
            <span class="rname">{r.name}</span>
            <span class="cap">{r.status} · {n(r.controllers.length, 'controller')}{r.status === 'retired' ? '' : ` · ${n(r.sensors.length, 'sensor')}`}</span>
          </a>
        {/each}
        {#if adding}
          <form class="newrev" onsubmit={add}>
            <label class="field">Name of the new revision<input class="input" type="text" bind:value={newName} maxlength="30" /></label>
            <p class="cap">A copy of {rev.name}: its controllers, sensors, power design, pin map and settings. It becomes the current one{project.revisions.some((r) => r.status === 'current') ? '; the current one becomes old' : ''}.</p>
            <div class="actions">
              <button class="btn small ghost" type="button" onclick={() => (adding = false)}>Cancel</button>
              <button class="btn small primary" type="submit" disabled={busy || !newName.trim()}>Add revision</button>
            </div>
          </form>
        {:else}
          <button class="btn new" type="button" onclick={() => { adding = true; newName = nextRevisionName(project.revisions.map((r) => r.name)); }}>+ New revision</button>
        {/if}
      </section>
    {/if}
    <BatteriesCard {project} {onchange} />
  </aside>

  <div class="main">
    {#if error}<div class="s-banner">{error}</div>{/if}
    {#if project.scratch}
      <h1>{project.name}</h1>
    {:else}
      <section class="panel rhead" aria-label={rev.name}>
        <div class="top">
          <div class="txt">
            <h1>{rev.name}</h1>
            <span class="muted">{rev.notes ? `${rev.notes.trim().replace(/[.\s]*$/, '.')} ` : ''}Since {day(rev.created_at)}.</span>
          </div>
          <label class="bat">Battery
            <select class="input" value={rev.overrides.battery ?? ''} disabled={busy || !project.batteries.length} aria-label="Battery for {rev.name}" onchange={(e) => pickBattery(e.target as HTMLSelectElement)}>
              <option value="">{projectDefault ? `Project default · ${batteryText(projectDefault)}` : 'No batteries yet'}</option>
              {#each project.batteries as b (b.id)}<option value={b.id}>{batteryText(b)}</option>{/each}
            </select>
          </label>
          <button class="btn" type="button" aria-expanded={editing} onclick={() => (editing = !editing)}>Edit</button>
          {#if rev.status === 'retired'}<button class="btn" type="button" disabled={busy} onclick={() => { editing = false; void act(() => api.updateRevision(rev.id, body({ status: 'old' }))); }}>Bring back</button>
          {:else}<button class="btn" type="button" disabled={busy || onBench} title={onBench ? 'Its board is on the bench: pick another one first' : ''} onclick={() => { editing = false; confirm = 'retire'; }}>Retire</button>{/if}
        </div>
        {#if rev.status === 'retired'}<p class="muted">Retired: readable with its sessions, but its boards can't go on the bench.</p>{/if}
        {#if confirm === 'retire'}
          <div class="s-confirm">Retire {rev.name}? It stays readable with its sessions, but its boards can't go on the bench any more.
            <button class="btn small" type="button" disabled={busy} onclick={() => act(() => api.updateRevision(rev.id, body({ status: 'retired' })))}>Retire</button>
            <button class="btn small ghost" type="button" onclick={() => (confirm = null)}>Cancel</button>
          </div>
        {/if}
        {#if editing}
          {#key rev.id}<RevisionForm {project} {rev} oncancel={() => (editing = false)} onsaved={(p) => { editing = false; onchange(p); }} />{/key}
          {#if project.revisions.length > 1}
            {#if confirm === 'delete'}
              <div class="s-confirm">Delete {rev.name} with its controllers and sensors? Its {n(rev.sessions, 'session')} stay{rev.sessions === 1 ? 's' : ''}, without a revision.
                <button class="btn small danger" type="button" disabled={busy} onclick={remove}>Delete</button>
                <button class="btn small ghost" type="button" onclick={() => (confirm = null)}>Cancel</button>
              </div>
            {:else}
              <div><button class="btn small ghost" type="button" onclick={() => (confirm = 'delete')}>Delete {rev.name}…</button></div>
            {/if}
          {/if}
        {/if}
      </section>
    {/if}
    {#key rev.id}
      <ControllersPanel {project} {rev} {onchange} />
      {#if !project.scratch}<PowerPanel {rev} onfixsensors={fixSensors} />{/if}
      {#if !project.scratch}<PinsPanel {rev} />{/if}
      <LogsPanel {project} {rev} onchange={onreload} />
      <SensorsPanel {project} {rev} onchange={onreload} bind:mode={sensorsMode} />
    {/key}
  </div>
</div>

<style>
  .hw { display: grid; grid-template-columns: 264px minmax(0, 1fr); gap: 16px; align-items: start; }
  aside, .main { display: flex; flex-direction: column; gap: 16px; min-width: 0; }
  .revs { padding: 8px; display: flex; flex-direction: column; gap: 2px; }
  .eyebrow { margin: 0; padding: 8px 12px 4px; font-size: var(--fs-caption); font-weight: 600; letter-spacing: 0.06em; text-transform: uppercase; color: var(--muted); }
  .rev { display: flex; flex-direction: column; gap: 2px; padding: 8px 12px; min-height: 44px; box-sizing: border-box; border-radius: var(--r-control); text-decoration: none; color: var(--text); font-size: var(--fs-body); }
  .rev:hover { background: var(--raised); }
  .rev[aria-current] { background: var(--sel); }
  .rname { font-weight: 600; }
  .rev.retired .rname { font-weight: 500; color: var(--muted); }
  .cap { font-size: var(--fs-small); color: var(--muted); }
  .new { margin: 8px; }
  .newrev { display: flex; flex-direction: column; gap: 8px; padding: 12px; }
  .actions { display: flex; gap: 8px; justify-content: flex-end; }
  .rhead { padding: 12px 16px; display: flex; flex-direction: column; gap: 12px; }
  .top { display: flex; flex-wrap: wrap; align-items: center; gap: 12px 16px; }
  .txt { flex: 1 1 220px; min-width: 0; display: flex; flex-direction: column; gap: 2px; }
  h1 { margin: 0; font-size: var(--fs-title); }
  .muted { font-size: var(--fs-body); }
  .bat { display: flex; align-items: center; gap: 8px; font-size: var(--fs-body); color: var(--muted); min-width: 0; }
  .bat select { width: auto; min-width: 0; max-width: 100%; }
  @media (max-width: 900px) { .hw { grid-template-columns: minmax(0, 1fr); } }
</style>
