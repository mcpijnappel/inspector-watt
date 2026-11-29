<script lang="ts">
  // The project's sessions (mockup screen 7), newest first: this revision's, or all of the project's; a controller
  // filter. The Sessions page has the same filters for comparing and deleting.
  import { api, type Project, type Revision, type SessionSummary } from '../../lib/api';
  import { fwText, sessionFirmware } from '../../lib/firmware';
  import { fmtAmps, fmtCharge, fmtSpan, fmtStarted } from '../../lib/format';
  import { router } from '../../lib/router.svelte';

  let { project, rev }: { project: Project; rev: Revision } = $props();

  let sessions = $state<SessionSummary[]>([]);
  let loaded = $state(false);
  let error = $state('');
  let scope = $state<'revision' | 'all'>('revision');
  let controller = $state<number | 'all'>(Number(router.route.query.get('controller')) || 'all');
  $effect(() => {
    api.sessions().then((s) => { sessions = s.filter((x) => x.project_id === project.id); loaded = true; }).catch((e) => (error = (e as Error).message));
  });
  const ctls = $derived.by(() => {
    const seen = new Map<number, string>();
    for (const s of sessions) if (s.controller_id != null && (scope === 'all' || s.revision_id === rev.id) && !seen.has(s.controller_id))
      seen.set(s.controller_id, `${s.controller_name}${scope === 'all' && s.revision_name ? ` (${s.revision_name})` : ''}`);
    return [...seen];
  });
  const shown = $derived(sessions.filter((s) => (scope === 'all' || s.revision_id === rev.id) && (controller === 'all' || s.controller_id === controller)));
</script>

{#if error}<div class="s-banner">{error}</div>{/if}
<div class="bar">
  <div class="seg" role="group" aria-label="Which sessions">
    <button type="button" aria-pressed={scope === 'revision'} onclick={() => (scope = 'revision')}>{rev.name}</button>
    <button type="button" aria-pressed={scope === 'all'} onclick={() => (scope = 'all')}>All revisions</button>
  </div>
  {#if ctls.length > 1 || controller !== 'all'}
    <select class="input sm" bind:value={controller} aria-label="Controller">
      <option value="all">All controllers</option>
      {#each ctls as [id, label] (id)}<option value={id}>{label}</option>{/each}
    </select>
  {/if}
  <span class="spacer"></span>
  <a class="small" href="#/sessions?project={project.id}{controller !== 'all' ? `&controller=${controller}` : ''}">On the Sessions page →</a>
</div>
<section class="panel">
  <div class="s-tablewrap">
    <table class="s-table">
      <thead><tr><th>#</th><th>Name</th><th>Controller</th>{#if scope === 'all'}<th>Revision</th>{/if}<th>Firmware</th><th>Started</th><th class="num">Length</th><th class="num">Avg current</th><th class="num">Charge</th></tr></thead>
      <tbody>
        {#each shown as s (s.id)}
          <tr>
            <td class="mono">{s.id}</td>
            <td><a href="#/sessions/{s.id}">{s.name}</a>{#if s.status === 'running'}<span class="rec"> recording</span>{/if}</td>
            <td>{s.controller_name ?? '–'}</td>
            {#if scope === 'all'}<td>{s.revision_name ?? '–'}</td>{/if}
            <td>{#if sessionFirmware(s.config)}<span class="fw">{fwText(sessionFirmware(s.config))}</span>{:else}<span class="faint">unknown</span>{/if}</td>
            <td class="mono">{fmtStarted(s.started_at)}</td>
            <td class="num mono">{fmtSpan(s.duration_s)}</td>
            <td class="num mono">{fmtAmps(s.avg_current_a)}</td>
            <td class="num mono">{fmtCharge(s.charge_c)}</td>
          </tr>
        {:else}
          <tr><td colspan="9" class="s-empty">{loaded ? 'No sessions here yet. Put a controller on the bench and record.' : 'Loading…'}</td></tr>
        {/each}
      </tbody>
    </table>
  </div>
</section>

<style>
  .bar { display: flex; align-items: center; gap: 10px; flex-wrap: wrap; }
  .sm { min-height: 34px; padding: 0 8px; font-size: var(--fs-body); width: auto; }
  .rec { color: var(--rec); font-size: var(--fs-small); font-weight: 600; }
</style>
