<script lang="ts">
  // The project's home (mockup choice D): per controller of the revision, what its last session measured (sleep,
  // average, charge per wake, battery life); the parts and whether they answered on the bus; the phases of the
  // bench board's last session.
  import { sessionHref } from '../../lib/router.svelte';
  import { api, type Overview, type Project, type Revision } from '../../lib/api';
  import { bus } from '../../lib/bus.svelte';
  import { fwText } from '../../lib/firmware';
  import { fmtAmps, fmtCharge, fmtSpan, fmtStarted } from '../../lib/format';
  import { projectHref } from '../../lib/projects';

  let { project, rev }: { project: Project; rev: Revision } = $props();

  const SIZES = [250, 500, 1000, 2000, 3000];
  let capacity = $state(1000);
  let ov = $state<Overview | null>(null);
  let error = $state('');
  $effect(() => bus.watch());
  $effect(() => {
    const cap = capacity;
    api.overview(project.id, rev.id, cap).then((o) => { ov = o; error = ''; }).catch((e) => (error = (e as Error).message));
  });

  const days = (d: number | null | undefined) => (d == null ? '–' : d >= 2 ? `${Math.round(d)} days` : `${(d * 24).toFixed(1)} h`);
  /** Phases: the bench board's last session, else the newest one in this revision. */
  const phaseRow = $derived(ov?.controllers.find((c) => c.on_bench && c.session?.phases) ??
    ov?.controllers.filter((c) => c.session?.phases).sort((a, b) => (b.session!.id - a.session!.id))[0] ?? null);
  const seen = $derived(ov?.sensors?.parts ?? null);
</script>

{#if error}<div class="s-banner">{error}</div>{/if}

<section class="panel">
  <div class="phead">
    <h3>Controllers in {rev.name}</h3>
    <span class="spacer"></span>
    <label class="cap small muted">Battery
      <select class="input sm" bind:value={capacity} aria-label="Battery capacity">
        {#each SIZES as s (s)}<option value={s}>{s} mAh</option>{/each}
      </select>
    </label>
  </div>
  <div class="s-tablewrap">
    <table class="s-table">
      <thead><tr><th>Controller</th><th>Firmware on it</th><th class="num">Sleep</th><th class="num">Average</th><th class="num">Per wake</th><th class="num">Battery ({capacity} mAh)</th><th>Last session</th></tr></thead>
      <tbody>
        {#each ov?.controllers ?? [] as c (c.id)}
          {@const s = c.session}
          <tr>
            <td class="who"><b>{c.name}</b>{#if c.on_bench}<span class="bench">BENCH</span>{/if}<span class="sub">{c.type}</span></td>
            <td>{#if c.firmware}<span class="fw">{fwText(c.firmware)}</span>{:else}<span class="faint">unknown</span>{/if}</td>
            <td class="num mono">{s?.sleep_a != null ? fmtAmps(s.sleep_a) : '–'}</td>
            <td class="num mono">{s?.avg_a != null ? fmtAmps(s.avg_a) : '–'}</td>
            <td class="num mono">{s?.wake_c != null ? fmtCharge(s.wake_c) : '–'}</td>
            <td class="num mono">{days(s?.battery_days)}</td>
            <td>{#if s}<a href={sessionHref({ id: s.id, project_id: project.id })}>#{s.id} {s.name}</a><span class="sub">{fmtStarted(s.started_at)} · {fmtSpan(s.duration_s)}{s.profile ? '' : ' · no phase rules'}</span>{:else}<span class="faint">no sessions yet</span>{/if}</td>
          </tr>
        {:else}
          <tr><td colspan="7" class="s-empty">{ov ? `No controllers in ${rev.name} yet.` : 'Loading…'} {#if ov}<a href={projectHref(project.id, 'controllers', rev.id)}>Add one</a>{/if}</td></tr>
        {/each}
      </tbody>
    </table>
  </div>
  <div class="s-foot"><span>Sleep, per wake and battery come from the phase rules of each controller's last session.</span></div>
</section>

<div class="two">
  <section class="panel s-card">
    <div class="phead0"><h3>Sensors</h3>{#if ov?.sensors}<span class="small faint">session #{ov.sensors.session.id}{ov.sensors.session.controller ? ` on ${ov.sensors.session.controller}` : ''}</span>{/if}</div>
    {#each rev.sensors as p (p.id)}
      {@const st = seen?.[p.id]}
      <div class="part">
        <b>{p.name || p.chip || p.role || 'part'}</b>
        <span class="mono faint">{p.place}</span>
        {#if st?.state === 'answered'}<span class="ok">✓ answered</span>
        {:else if st?.state === 'no_answer'}<span class="warn">⚠ didn't answer</span>
        {:else if st?.state === 'not_seen'}<span class="faint">not on the bus</span>{/if}
        <span class="spacer"></span>
        {#if st?.values}<span class="vals">{Object.values(st.values).join(' · ')}</span>{:else if p.bus === 'none'}<span class="faint small">parts list only</span>{/if}
      </div>
    {:else}
      <p class="muted small">No parts yet. <a href={projectHref(project.id, 'sensors', rev.id)}>Add them</a>.</p>
    {/each}
    {#if rev.removed.length}<p class="small faint">Not in {rev.name} any more: {rev.removed.map((r) => r.label).join(', ')}.</p>{/if}
    {#each rev.clashes as c (c.message)}<div class="wbox">⚠ {c.message}</div>{/each}
    {#if !bus.analyzer && rev.sensors.some((p) => p.bus !== 'none')}<p class="small faint">With the logic analyzer installed, this shows which parts answered and their last readings.</p>{/if}
  </section>

  <section class="panel s-card">
    <div class="phead0"><h3>Phases</h3>{#if phaseRow?.session}<span class="small faint">{phaseRow.session.profile} · #{phaseRow.session.id} on {phaseRow.name}</span>{/if}</div>
    {#each phaseRow?.session?.phases ?? [] as ph (ph.phase)}
      <div class="part"><b>{ph.phase}</b><span class="spacer"></span><span class="mono">{ph.duration_s != null ? fmtSpan(ph.duration_s) : '–'} · {fmtCharge(ph.charge_per_cycle_c)}</span></div>
    {:else}
      <p class="muted small">{project.profile_name ? 'No complete wakes in the last sessions yet.' : 'No phase rules picked for this project yet.'} <a href={projectHref(project.id, 'phases', rev.id)}>Phases</a></p>
    {/each}
  </section>
</div>

<style>
  .phead { display: flex; align-items: center; gap: 10px; padding: 12px 16px 4px; flex-wrap: wrap; }
  .phead0 { display: flex; align-items: baseline; gap: 10px; flex-wrap: wrap; }
  h3 { margin: 0; font-size: var(--fs-heading); }
  .cap { display: flex; align-items: center; gap: 6px; }
  .sm { min-height: 30px; padding: 0 8px; font-size: var(--fs-body); width: auto; }
  .two { display: grid; grid-template-columns: repeat(auto-fit, minmax(320px, 1fr)); gap: 12px; }
  .part { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; font-size: var(--fs-body); padding: 4px 0; }
  .part + .part { border-top: 1px solid var(--line); }
  .part b { min-width: 90px; }
  .ok { color: var(--ok); }
  .warn { color: var(--warn); }
  .vals { font-variant-numeric: tabular-nums; }
  .wbox { background: var(--warn-bg); color: var(--warn); border-radius: var(--r-control); padding: 6px 8px; font-size: var(--fs-body); }
  .bench { margin-left: 6px; font-size: var(--fs-caption); font-weight: 700; color: var(--ok); background: var(--ok-bg); border-radius: var(--r-tag); padding: 1px 5px; letter-spacing: 0.04em; }
  .faint { color: var(--faint); }
  .who { white-space: nowrap; }
</style>
