<script lang="ts">
  // The phase rules new sessions of this project get: the project picks a profile; a revision or a controller may
  // pick another one (shown here, changed on its own form). The rules themselves are edited in Settings → Phase
  // profiles (or from a session's log).
  import { api, type Profile, type Project, type Revision } from '../../lib/api';
  import { LEVEL_NAMES } from '../../lib/projects';

  let { project, rev, onchange }: { project: Project; rev: Revision; onchange: (p: Project) => void } = $props();

  let profiles = $state<Profile[]>([]);
  let busy = $state(false);
  let error = $state('');
  $effect(() => void api.profiles().then((p) => (profiles = p)).catch((e) => (error = (e as Error).message)));

  const chosen = $derived(profiles.find((p) => p.id === project.profile_id) ?? null);
  const name = (id: number | null) => (id == null ? 'the last ones used' : profiles.find((p) => p.id === id)?.name ?? `#${id}`);

  async function pick(v: string) {
    busy = true;
    error = '';
    try {
      const { name: n, notes, wake_threshold_ua, log_baud, streams } = project;
      onchange(await api.updateProject(project.id, { name: n, notes, wake_threshold_ua, log_baud, streams, profile_id: v === '' ? null : Number(v) }));
    } catch (e) {
      error = (e as Error).message;
    } finally {
      busy = false;
    }
  }
</script>

{#if error}<div class="s-banner">{error}</div>{/if}
<section class="panel s-card">
  <div class="row">
    <label class="field">Phase rules of {project.name}
      <select class="input" value={project.profile_id ?? ''} disabled={busy} onchange={(e) => pick((e.target as HTMLSelectElement).value)}>
        <option value="">the last ones used</option>
        {#each profiles as p (p.id)}<option value={p.id}>{p.name}</option>{/each}
      </select>
    </label>
    <a class="btn ghost" href="#/settings/profiles">Edit rules in Settings → Phase profiles</a>
  </div>
  {#if chosen}
    <div class="phases">
      {#each chosen.rules as r, i (i)}
        <span class="ph"><span class="sw" style="background:{r.color}"></span>{r.name}<span class="faint mono">{r.match === 'regex' ? '/' + r.pattern + '/' : `"${r.pattern}"`}</span></span>
      {/each}
    </div>
    {#if chosen.types.length}<p class="small muted">Cycle types: {chosen.types.map((t) => t.name).join(', ')}</p>{/if}
  {/if}
  <p class="small muted">The first rule starts a cycle. A rule can also be made from a session's log line (right-click it).</p>
</section>

<section class="panel">
  <div class="s-tablewrap">
    <table class="s-table">
      <thead><tr><th>In {rev.name}</th><th>Phase rules</th><th>From</th></tr></thead>
      <tbody>
        <tr><td>{rev.name}</td><td>{name(rev.overrides.profile_id ?? project.profile_id)}</td><td>{rev.overrides.profile_id != null ? 'revision' : 'project'}</td></tr>
        {#each rev.controllers as c (c.id)}
          <tr><td>{c.name}</td><td>{name(c.settings.profile_id)}</td><td>{LEVEL_NAMES[c.from.profile_id]}</td></tr>
        {/each}
      </tbody>
    </table>
  </div>
  <div class="s-foot"><span>A revision picks its own on Edit {rev.name}, a controller on its card.</span></div>
</section>

<style>
  .row { display: flex; align-items: flex-end; gap: 12px; flex-wrap: wrap; }
  .row .field { min-width: 240px; }
  select.input { min-height: 38px; }
  .phases { display: flex; flex-wrap: wrap; gap: 6px 14px; font-size: var(--fs-body); }
  .ph { display: inline-flex; align-items: center; gap: 6px; }
  .sw { width: 10px; height: 10px; border-radius: var(--r-tag); }
  .faint { color: var(--faint); font-size: var(--fs-small); }
</style>
