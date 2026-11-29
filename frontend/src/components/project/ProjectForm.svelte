<script lang="ts">
  // A project's own settings: name, notes, and what every revision and controller starts from (phase profile, wake
  // threshold, log speed). New projects also name their first hardware revision.
  import { api, type Profile, type Project, type ProjectForm } from '../../lib/api';
  import { BAUDS, parseNum } from '../../lib/projects';

  let { project, onsaved, oncancel }: { project?: Project; onsaved: (p: Project) => void; oncancel: () => void } = $props();

  // svelte-ignore state_referenced_locally
  const start = project;
  let form = $state<ProjectForm>(start
    ? { name: start.name, notes: start.notes, profile_id: start.profile_id, wake_threshold_ua: start.wake_threshold_ua, log_baud: start.log_baud, streams: start.streams }
    : { name: '', notes: '', profile_id: null, wake_threshold_ua: 5000, log_baud: 115200, streams: {} });
  let revision = $state('Rev A');
  let wakeMa = $state(String(form.wake_threshold_ua / 1000));
  let profiles = $state<Profile[]>([]);
  let busy = $state(false);
  let error = $state('');
  $effect(() => void api.profiles().then((p) => (profiles = p)).catch(() => {}));

  async function save(e: SubmitEvent) {
    e.preventDefault();
    const body = { ...form, name: form.name.trim(), wake_threshold_ua: parseNum(wakeMa) * 1000 };
    if (!body.name) return void (error = 'Give it a name.');
    if (!(body.wake_threshold_ua > 0)) return void (error = 'The wake threshold is a current above 0 mA.');
    busy = true;
    error = '';
    try {
      onsaved(start ? await api.updateProject(start.id, body) : await api.createProject({ ...body, revision: revision.trim() || 'Rev A' }));
    } catch (err) {
      error = (err as Error).message;
    } finally {
      busy = false;
    }
  }
</script>

<form class="form" onsubmit={save}>
  <div class="grid">
    <label class="field wide">Name<input class="input" type="text" bind:value={form.name} maxlength="60" placeholder="Garden node" /></label>
    {#if !start}
      <label class="field">First hardware revision<input class="input" type="text" bind:value={revision} maxlength="30" /><span class="hint">Rev A, 0.1, breadboard…</span></label>
    {/if}
    <label class="field">Phase rules
      <select class="input" bind:value={form.profile_id}>
        <option value={null}>the last ones used</option>
        {#each profiles as p (p.id)}<option value={p.id}>{p.name}</option>{/each}
      </select>
      <span class="hint">New sessions get these</span>
    </label>
    <label class="field">Wake threshold<span class="input-unit"><input type="text" inputmode="decimal" bind:value={wakeMa} /><span class="muted">mA</span></span><span class="hint">Above this the board counts as awake</span></label>
    <label class="field">Log speed
      <select class="input" bind:value={form.log_baud}>
        {#each BAUDS.includes(form.log_baud) ? BAUDS : [...BAUDS, form.log_baud].sort((a, b) => a - b) as b (b)}<option value={b}>{b} baud</option>{/each}
      </select>
      <span class="hint">The board's log UART</span>
    </label>
    <label class="field wide">Notes<textarea class="input" rows="2" bind:value={form.notes} placeholder="What the node does, how often it wakes…"></textarea></label>
  </div>
  <p class="hint">Revisions and controllers can override the phase rules, wake threshold and log speed.</p>
  {#if error}<div class="error">{error}</div>{/if}
  <div class="actions">
    <button class="btn ghost" type="button" onclick={oncancel}>Cancel</button>
    <button class="btn primary" type="submit" disabled={busy}>{start ? 'Save' : 'Add project'}</button>
  </div>
</form>

<style>
  .form { display: flex; flex-direction: column; gap: 12px; }
  .grid { display: grid; grid-template-columns: repeat(auto-fill, minmax(200px, 1fr)); gap: 12px; }
  .wide { grid-column: 1 / -1; }
  textarea.input { resize: vertical; font: inherit; padding: 8px 10px; }
  select.input { min-height: 38px; }
  .actions { display: flex; gap: 8px; justify-content: flex-end; flex-wrap: wrap; }
  .hint { margin: 0; font-size: 12px; color: var(--muted); }
</style>
