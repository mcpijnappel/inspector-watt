<script lang="ts">
  // A project's own settings: name, notes, and the wake threshold every revision and controller starts
  // from (the phase rules: Phases; the log speed and stream uses: Hardware › Logs & buses; the batteries: Hardware). New
  // projects also name their first hardware revision and the preset their phase rules are copied from.
  import { api, type Profile, type Project, type ProjectForm } from '../../lib/api';
  import { parseNum } from '../../lib/projects';

  let { project, onsaved, oncancel }: { project?: Project; onsaved: (p: Project) => void; oncancel?: () => void } = $props();

  // svelte-ignore state_referenced_locally
  const start = project;
  let form = $state<ProjectForm>(start
    ? { name: start.name, notes: start.notes, wake_threshold_ua: start.wake_threshold_ua, log_baud: start.log_baud, streams: start.streams }
    : { name: '', notes: '', wake_threshold_ua: 5000, log_baud: 115200, streams: {} });
  let revision = $state('Rev A');
  let wakeMa = $state(String(form.wake_threshold_ua / 1000));
  let presets = $state<Profile[]>([]);
  let preset = $state<number | null>(null);
  let busy = $state(false);
  let error = $state('');
  $effect(() => {
    if (start) return;
    api.profiles().then((all) => {
      presets = all.filter((p) => p.project_id == null);
      preset = (presets.find((p) => p.name === 'Default') ?? presets[0])?.id ?? null;
    }).catch(() => {});
  });

  async function save(e: SubmitEvent) {
    e.preventDefault();
    const body = { ...form, name: form.name.trim(), wake_threshold_ua: parseNum(wakeMa) * 1000 };
    if (!body.name) return void (error = 'Give it a name.');
    if (!(body.wake_threshold_ua > 0)) return void (error = 'The wake threshold is a current above 0 mA.');
    busy = true;
    error = '';
    try {
      onsaved(start ? await api.updateProject(start.id, body) : await api.createProject({ ...body, revision: revision.trim() || 'Rev A', preset_id: preset }));
    } catch (err) {
      error = (err as Error).message;
    } finally {
      busy = false;
    }
  }
</script>

<form class="form" onsubmit={save}>
  <div class="grid">
    <label class="field wide">Name<input class="input" type="text" bind:value={form.name} maxlength="60" placeholder="Garden node" disabled={start?.scratch} />{#if start?.scratch}<span class="hint">Built in: its name stays</span>{/if}</label>
    {#if !start}
      <label class="field">First hardware revision<input class="input" type="text" bind:value={revision} maxlength="30" /><span class="hint">Rev A, 0.1, breadboard…</span></label>
    {/if}
    {#if !start}
      <label class="field">Phase rules, start from
        <select class="input" bind:value={preset}>
          {#each presets as p (p.id)}<option value={p.id}>{p.name}</option>{/each}
          <option value={null}>none</option>
        </select>
        <span class="hint">A copy of the preset; change it in Phases</span>
      </label>
    {/if}
    <label class="field">Wake threshold<span class="input-unit"><input type="text" inputmode="decimal" bind:value={wakeMa} /><span class="muted">mA</span></span><span class="hint">Above this the board counts as awake</span></label>
    <label class="field wide">Notes<textarea class="input" rows="2" bind:value={form.notes} placeholder="What the node does, how often it wakes…"></textarea></label>
  </div>
  <p class="hint">Revisions and controllers can override the wake threshold. The phase rules: Phases. The logs, buses and log speed: Hardware › Logs &amp; buses.</p>
  {#if error}<div class="error">{error}</div>{/if}
  <div class="actions">
    {#if oncancel}<button class="btn ghost" type="button" onclick={oncancel}>Cancel</button>{/if}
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
  .hint { margin: 0; font-size: var(--fs-small); color: var(--muted); }
</style>
