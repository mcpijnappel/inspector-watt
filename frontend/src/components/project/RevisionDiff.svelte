<script lang="ts">
  // A new revision against the one before it, the last step of its setup guide: what was replaced, moved, added,
  // removed or changed, across its boards, battery, parts, pins, your PCB's rails and the log settings.
  import { api, type PinMapView, type PowerView, type Project, type Revision } from '../../lib/api';
  import { batteryText } from '../../lib/battery';

  let { project, rev }: { project: Project; rev: Revision } = $props();

  type Line = { what: string; detail: string; was?: string };
  let pins = $state<PinMapView | null>(null);
  let power = $state<PowerView | null>(null);
  let error = $state('');
  $effect(() => {
    void rev;
    Promise.all([api.pins(rev.id), api.powerDesign(rev.id)])
      .then(([p, w]) => { pins = p; power = w; error = ''; })
      .catch((e) => (error = (e as Error).message));
  });

  /** The revision before this one: the newest older one. */
  const before = $derived([...project.revisions].filter((r) => r.id < rev.id).sort((a, b) => b.id - a.id)[0] ?? null);

  const groups = $derived.by(() => {
    const g: Record<'Replaced' | 'Moved' | 'Added' | 'Removed' | 'Changed', Line[]> = { Replaced: [], Moved: [], Added: [], Removed: [], Changed: [] };
    if (!before) return g;
    // boards, by name
    for (const c of rev.controllers) {
      const was = before.controllers.find((b) => b.name === c.name);
      if (!was) g.Added.push({ what: c.name, detail: c.type.name });
      else if (was.type.id !== c.type.id) g.Replaced.push({ what: c.name, detail: c.type.name, was: was.type.name });
      else if (was.power_input !== c.power_input || was.voltage_mv !== c.voltage_mv)
        g.Changed.push({ what: c.name, detail: `${c.power_input} ${(c.voltage_mv / 1000).toFixed(2)} V`, was: `${was.power_input} ${(was.voltage_mv / 1000).toFixed(2)} V` });
    }
    for (const b of before.controllers) if (!rev.controllers.some((c) => c.name === b.name)) g.Removed.push({ what: b.name, detail: b.type.name });
    if ((rev.battery?.id ?? null) !== (before.battery?.id ?? null))
      g.Changed.push({ what: 'battery', detail: rev.battery ? batteryText(rev.battery) : 'none', was: before.battery ? batteryText(before.battery) : 'none' });
    // parts
    for (const s of rev.sensors) {
      const what = s.role || s.name || s.chip || 'part';
      if (s.status === 'replaced') g.Replaced.push({ what, detail: s.chip ?? s.name, was: s.was });
      else if (s.status === 'moved') g.Moved.push({ what, detail: s.place, was: s.was });
      else if (s.status === 'added') g.Added.push({ what, detail: [s.chip, s.place].filter(Boolean).join(' · ') });
    }
    for (const s of rev.removed) g.Removed.push({ what: s.role || s.label, detail: [s.chip, s.place].filter(Boolean).join(' · ') });
    // pins
    for (const u of pins?.uses ?? []) {
      if (u.status === 'moved') g.Moved.push({ what: u.name, detail: u.pin, was: u.was });
      else if (u.status === 'added') g.Added.push({ what: u.name, detail: `pin ${u.pin}` });
    }
    for (const u of pins?.gone ?? []) g.Removed.push({ what: u.name, detail: `pin ${u.pin}` });
    // your PCB's rails
    const mv = (v?: number | null) => (v != null ? `${(v / 1000).toFixed(2)} V` : '');
    for (const r of power?.rails ?? []) {
      if (r.status === 'added') g.Added.push({ what: r.name, detail: ['rail', mv(r.mv), r.part].filter(Boolean).join(' · ') });
      else if (r.status === 'changed') g.Changed.push({ what: r.name, detail: ['rail', mv(r.mv), r.part].filter(Boolean).join(' · ') });
    }
    for (const r of power?.gone ?? []) g.Removed.push({ what: r.name, detail: ['rail', mv(r.mv), r.part].filter(Boolean).join(' · ') });
    // log settings
    const logs = (r: Revision) => JSON.stringify([r.overrides.log_baud ?? null, r.overrides.streams ?? null]);
    if (logs(rev) !== logs(before)) g.Changed.push({ what: 'logs and buses', detail: rev.overrides.log_baud ? `${rev.overrides.log_baud} baud` : 'other stream uses' });
    return g;
  });
  const any = $derived(Object.values(groups).some((l) => l.length));
</script>

{#if error}<div class="s-banner">{error}</div>{/if}
{#if !before}
  <p class="muted">{rev.name} is the first revision: nothing to compare with.</p>
{:else if !any && pins && power}
  <p class="muted">No differences with {before.name} yet.</p>
{:else}
  <div class="diff">
    {#each Object.entries(groups) as [title, lines] (title)}
      {#if lines.length}
        <div class="grp">
          <h3>{title}</h3>
          <ul>{#each lines as l, i (i)}<li><b>{l.what}</b> {l.detail}{#if l.was}{' '}<span class="was">was {l.was}</span>{/if}</li>{/each}</ul>
        </div>
      {/if}
    {/each}
  </div>
{/if}

<style>
  .diff { display: grid; grid-template-columns: repeat(auto-fill, minmax(200px, 1fr)); gap: 12px 16px; }
  .grp { min-width: 0; display: flex; flex-direction: column; gap: 4px; }
  h3 { margin: 0; font-size: var(--fs-caption); letter-spacing: 0.06em; text-transform: uppercase; color: var(--muted); font-weight: 600; }
  ul { margin: 0; padding: 0; list-style: none; display: flex; flex-direction: column; gap: 4px; font-size: var(--fs-body); }
  li { overflow-wrap: anywhere; }
  b { font-weight: 600; }
  .was { color: var(--muted); }
  p { margin: 0; }
</style>
