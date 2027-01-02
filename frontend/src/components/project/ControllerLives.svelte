<script lang="ts">
  // The Overview's controllers, two lines each: what was flashed on it and its battery life, then asleep, average, per wake,
  // and the session they come from with the version it ran. Until the overview is in: the names, and room for those lines.
  import type { Overview, OverviewRow, Project, Revision } from '../../lib/api';
  import { ampWords, lifeWords, newerShort, sleptWords, waitingRows } from '../../lib/days';
  import { fwText } from '../../lib/firmware';
  import { fmtAmps, fmtCharge, fmtStarted } from '../../lib/format';
  import { sessionHref, tabHref } from '../../lib/router.svelte';

  let { project, rev, ov, failed }: { project: Project; rev: Revision; ov: Overview | null; failed: boolean } = $props();

  const rows = $derived(ov?.controllers ?? waitingRows(rev.controllers));
  /** Lines a controller's numbers usually take: its numbers, and a newer session that doesn't count. */
  const room = (id: number) => {
    const c = rev.controllers.find((x) => x.id === id);
    return !c?.measured ? 1 : c.sessions > 1 ? 3 : 2;
  };

  const hardware = $derived(tabHref(project.id, 'hardware', rev.id));
  /** The version those numbers are of, unless it's what the tracker flashed last: that one is next to the name. */
  const ran = (c: OverviewRow) => (c.session?.version && c.session.version !== c.firmware?.version?.replace(/^v(?=\d)/i, '') ? c.session.version : null);
  const numbers = (c: OverviewRow) => {
    const s = c.session!;
    return [s.slept === false ? sleptWords(s.sleep_wakes, s.wakes) : s.sleep_a != null ? `${fmtAmps(s.sleep_a)} asleep` : null, `${fmtAmps(s.avg_a)} average`, s.wake_c != null ? `${fmtCharge(s.wake_c)} per wake` : null].filter(Boolean).join(' · ');
  };
</script>

<section aria-label="Controllers">
  <div class="top"><h2>{project.scratch ? 'Boards used in Scratch' : 'Controllers'}</h2><a href={hardware}>Hardware</a></div>
  {#each rows as c (c.id)}
    {@const s = c.session}
    {@const v = ran(c)}
    {@const w = s ? (ov!.capacity_mah == null ? ampWords(s.avg_a) : lifeWords(s.battery_days)) : null}
    <div class="ctl">
      <div class="one">
        <b>{c.name}</b>
        {#if c.firmware}<span class="fw" title="Flashed {fmtStarted(c.firmware.at)}">{fwText(c.firmware)}</span>{/if}
        {#if c.on_bench}<span class="cap">on the bench</span>{/if}
        {#if w}<span class="life">{w.value} {w.unit}</span>{/if}
      </div>
      <div class="cap" style:min-height="{room(c.id) * 1.5}em">
        {#if !ov}{#if failed}Not loaded{:else}<span class="loading">Loading…</span>{/if}
        {:else if s}{numbers(c)} · <a href={sessionHref({ id: s.id, project_id: project.id })} title={s.name}>#{s.id}</a>{#if v}{' '}<span class="fw" title="The version #{s.id} ran">{v}</span>{/if}{s.how === 'whole' ? ', whole recording' : ''}
        {:else if c.sessions}No sessions with current yet
        {:else}No sessions yet{/if}
        {#if c.newer && c.newer.why !== 'pinned'}<br />Newer: <a href={sessionHref({ id: c.newer.id, project_id: project.id })} title={c.newer.name}>#{c.newer.id}</a>, {newerShort(c.newer)}{/if}
      </div>
    </div>
  {:else}
    <p class="cap">{project.scratch ? 'No boards used in Scratch yet.' : `No controllers in ${rev.name} yet.`} {#if !project.scratch}<a href={hardware}>Add one</a>{/if}</p>
  {/each}
</section>

<style>
  section { min-width: 0; }
  .top { display: flex; align-items: baseline; justify-content: space-between; gap: 12px; }
  .top a { font-size: var(--fs-body); text-decoration: none; }
  h2 { margin: 0; font-family: var(--display); font-size: var(--fs-title); font-weight: 600; line-height: 1.2; }
  .ctl { display: flex; flex-direction: column; gap: 4px; padding: 10px 0; }
  .ctl + .ctl { border-top: 1px solid var(--line); }
  .one { display: flex; flex-wrap: wrap; align-items: baseline; gap: 4px 8px; font-size: var(--fs-body); }
  b, .life { font-weight: 600; overflow-wrap: anywhere; }
  .life { margin-left: auto; font-variant-numeric: tabular-nums; white-space: nowrap; }
  .cap { margin: 0; font-size: var(--fs-small); color: var(--muted); line-height: 1.5; }
  p.cap { padding: 10px 0; }
</style>
