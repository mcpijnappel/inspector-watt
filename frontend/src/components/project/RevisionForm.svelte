<script lang="ts">
  // A hardware revision: name, status (current / old / retired), notes, its power input when it's built on a bare
  // chip or module, and the project settings it overrides (phase rules, wake threshold, log speed).
  import { api, type Profile, type Project, type Revision, type RevisionForm } from '../../lib/api';
  import { BAUDS, parseMv, parseNum } from '../../lib/projects';

  let { project, rev, onsaved, oncancel }: { project: Project; rev: Revision; onsaved: (p: Project) => void; oncancel: () => void } = $props();

  // svelte-ignore state_referenced_locally
  const r0 = rev;
  let form = $state<RevisionForm>({ name: r0.name, status: r0.status, notes: r0.notes, overrides: { ...r0.overrides }, power: r0.power });
  let wakeMa = $state(r0.overrides.wake_threshold_ua != null ? String(r0.overrides.wake_threshold_ua / 1000) : '');
  let pName = $state(r0.power?.name ?? 'battery');
  let pMin = $state(r0.power?.min_mv != null ? (r0.power.min_mv / 1000).toFixed(2) : '');
  let pMax = $state(r0.power ? (r0.power.max_mv / 1000).toFixed(2) : '');
  let profiles = $state<Profile[]>([]);
  let busy = $state(false);
  let error = $state('');
  $effect(() => void api.profiles().then((p) => (profiles = p)).catch(() => {}));

  async function save(e: SubmitEvent) {
    e.preventDefault();
    const o = { ...form.overrides };
    if (wakeMa.trim()) o.wake_threshold_ua = parseNum(wakeMa) * 1000; else delete o.wake_threshold_ua;
    if (o.profile_id == null) delete o.profile_id;
    if (o.log_baud == null) delete o.log_baud;
    let power = null;
    if (pMax.trim()) power = { name: pName.trim() || 'supply', min_mv: pMin.trim() ? parseMv(pMin) : null, max_mv: parseMv(pMax) };
    busy = true;
    error = '';
    try {
      onsaved(await api.updateRevision(r0.id, { ...form, name: form.name.trim(), overrides: o, power }));
    } catch (err) {
      error = (err as Error).message;
    } finally {
      busy = false;
    }
  }
  const pick = (v: string) => (v === '' ? null : Number(v));
</script>

<form class="form" onsubmit={save}>
  <div class="grid">
    <label class="field">Name<input class="input" type="text" bind:value={form.name} maxlength="30" /></label>
    <label class="field">Status
      <select class="input" bind:value={form.status}>
        <option value="current">current</option>
        <option value="old">old</option>
        <option value="retired">retired: readable, off the bench menu</option>
      </select>
    </label>
    <label class="field">Phase rules
      <select class="input" value={form.overrides.profile_id ?? ''} onchange={(e) => (form.overrides.profile_id = pick((e.target as HTMLSelectElement).value))}>
        <option value="">the project's ({project.profile_name ?? 'last used'})</option>
        {#each profiles as p (p.id)}<option value={p.id}>{p.name}</option>{/each}
      </select>
    </label>
    <label class="field">Wake threshold<span class="input-unit"><input type="text" inputmode="decimal" bind:value={wakeMa} placeholder={String(project.wake_threshold_ua / 1000)} /><span class="muted">mA</span></span>
      <span class="hint">Empty: the project's</span></label>
    <label class="field">Log speed
      <select class="input" value={form.overrides.log_baud ?? ''} onchange={(e) => (form.overrides.log_baud = pick((e.target as HTMLSelectElement).value))}>
        <option value="">the project's ({project.log_baud})</option>
        {#each BAUDS as b (b)}<option value={b}>{b} baud</option>{/each}
      </select>
    </label>
    {#if rev.single || !rev.controllers.length}
      <fieldset class="field wide power">
        <legend>Power input <span class="hint">for a bare chip or module on your PCB (dev boards bring their own)</span></legend>
        <div class="row">
          <label class="field">Name<input class="input" type="text" bind:value={pName} maxlength="40" /></label>
          <label class="field">From<span class="input-unit"><input type="text" inputmode="decimal" bind:value={pMin} /><span class="muted">V</span></span></label>
          <label class="field">Up to<span class="input-unit"><input type="text" inputmode="decimal" bind:value={pMax} /><span class="muted">V</span></span><span class="hint">Empty: the chip's own range</span></label>
        </div>
      </fieldset>
    {/if}
    <label class="field wide">Notes<textarea class="input" rows="2" bind:value={form.notes} placeholder="What changed in this revision…"></textarea></label>
  </div>
  {#if error}<div class="error">{error}</div>{/if}
  <div class="actions">
    <button class="btn ghost" type="button" onclick={oncancel}>Cancel</button>
    <button class="btn primary" type="submit" disabled={busy}>Save</button>
  </div>
</form>

<style>
  .form { display: flex; flex-direction: column; gap: 12px; }
  .grid { display: grid; grid-template-columns: repeat(auto-fill, minmax(200px, 1fr)); gap: 12px; }
  .wide { grid-column: 1 / -1; }
  .power { border: 1px solid var(--line); border-radius: 8px; padding: 8px 12px 12px; margin: 0; }
  .power legend { font-size: 13px; padding: 0 4px; }
  .power .row { display: grid; grid-template-columns: repeat(auto-fill, minmax(150px, 1fr)); gap: 12px; }
  textarea.input { resize: vertical; font: inherit; padding: 8px 10px; }
  select.input { min-height: 38px; }
  .actions { display: flex; gap: 8px; justify-content: flex-end; flex-wrap: wrap; }
</style>
