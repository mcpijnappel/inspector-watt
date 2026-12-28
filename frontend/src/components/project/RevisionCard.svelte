<script lang="ts">
  // "In Rev C": what the revision before has, next to the steps of a new revision's guide (SetupGuide), so you can
  // tell what changed without going back to Hardware: controllers, parts, pins, power, firmware and logs. It stays
  // there during every step. On a narrow screen it sits above the steps, folded until Show.
  import type { Project, Revision, StreamUse } from '../../lib/api';
  import { batteryText } from '../../lib/battery';
  import { fwText } from '../../lib/firmware';
  import { sourceText } from '../../lib/guidewords';
  import { byKind, KIND_NAMES } from '../../lib/pinmap';
  import { volts } from '../../lib/volts';

  let { project, rev }: { project: Project; rev: Revision } = $props();

  let shown = $state(false);

  const n = (k: number, w: string) => `${k} ${w}${k === 1 ? '' : 's'}`;
  const pins = $derived(byKind(rev.pins?.uses ?? []));
  const rails = $derived(rev.power_design?.rails ?? []);
  const summary = $derived([n(rev.controllers.length, 'controller'), n(rev.sensors.length, 'part'), n(pins.length, 'pin')].join(' · '));

  /** "115200 baud · main log: analyzer UART0" */
  function logText(baud: number, streams: Record<string, StreamUse>): string {
    const main = Object.entries(streams).find(([, s]) => s.use === 'main');
    return `${main?.[1].baud ?? baud} baud${main ? ` · main log: ${sourceText(main[0])}` : ''}`;
  }
  /** The log settings per controller; one line for all while they are the same. */
  const logs = $derived.by(() => {
    const each = rev.controllers.map((c) => logText(c.settings.log_baud, c.settings.streams));
    return each.length ? each : [logText(rev.overrides.log_baud ?? project.log_baud, project.streams)];
  });
  const sameLogs = $derived(logs.every((l) => l === logs[0]));
  const uploaded = $derived(rev.controllers.some((c) => c.firmware));
</script>

<aside class="panel card" class:shown aria-label="In {rev.name}">
  <div class="panel-head">
    <div class="name"><h2>In {rev.name}</h2><span class="cap">{summary}</span></div>
    <button class="btn small toggle" type="button" aria-expanded={shown} onclick={() => (shown = !shown)}>{shown ? 'Hide' : 'Show'}</button>
  </div>
  <div class="body">
    <section>
      <h3>Controllers</h3>
      <ul>
        {#each rev.controllers as c (c.id)}
          <li><b>{c.name}</b>{#if c.type.name !== c.name}{' '}<span class="sub">{c.type.name}</span>{/if}</li>
        {:else}<li class="none">none</li>{/each}
      </ul>
    </section>
    <section>
      <h3>Sensors and parts</h3>
      <ul>
        {#each rev.sensors as s (s.id)}
          {@const name = s.chip || s.name || s.role || 'part'}
          <li class="split">
            <span><b>{name}</b>{' '}<span class="sub">{[s.role, s.name].filter((x) => x && x !== name).join(' · ')}</span></span>
            <span class="mono at">{s.place}</span>
          </li>
        {:else}<li class="none">none</li>{/each}
      </ul>
    </section>
    <section>
      <h3>Pins</h3>
      {#if pins.length}
        <ul class="pins">{#each pins as u, i (u.id ?? i)}<li><span class="mono">{u.pin}</span> {u.name || KIND_NAMES[u.kind]}</li>{/each}</ul>
      {:else}<p class="none">no pin map</p>{/if}
    </section>
    <section>
      <h3>Power</h3>
      <ul>
        <li><b>Battery</b> <span class="sub">{rev.battery ? batteryText(rev.battery) : 'none set'}</span></li>
        {#each rev.controllers as c (c.id)}
          <li><b>{c.name}</b> <span class="sub">{c.power_input} <span class="mono">{volts(c.voltage_mv)}</span></span></li>
        {/each}
        {#each rails as r, i (r.id ?? i)}
          <li><b>{r.name}</b> <span class="sub">rail from {r.from}{#if r.mv != null}{' '}<span class="mono">{volts(r.mv)}</span>{/if}{r.part ? ` · ${r.part}` : ''}</span></li>
        {:else}<li class="none">no rails of your own</li>{/each}
      </ul>
    </section>
    <section>
      <h3>Firmware and logs</h3>
      <ul>
        {#if uploaded || !sameLogs}
          {#each rev.controllers as c, i (c.id)}
            <li><b>{c.name}</b> {#if c.firmware}<span class="fw">{fwText(c.firmware)}</span>{:else}<span class="none">no upload seen</span>{/if}{#if !sameLogs}<div class="sub">{logs[i]}</div>{/if}</li>
          {/each}
        {:else}<li class="none">no upload seen</li>{/if}
        {#if sameLogs}<li class="sub">{logs[0]}</li>{/if}
      </ul>
    </section>
  </div>
</aside>

<style>
  .card { min-width: 0; }
  .name { flex: 1; min-width: 0; display: flex; flex-wrap: wrap; align-items: baseline; gap: 0 10px; }
  .cap { font-size: var(--fs-small); color: var(--muted); }
  .toggle, .card .cap { display: none; }
  .body { padding: 12px 16px 16px; display: flex; flex-direction: column; gap: 16px; }
  section { display: flex; flex-direction: column; gap: 4px; min-width: 0; }
  h3 { margin: 0; font-size: var(--fs-caption); letter-spacing: 0.06em; text-transform: uppercase; color: var(--muted); font-weight: 600; }
  ul { margin: 0; padding: 0; list-style: none; display: flex; flex-direction: column; gap: 4px; font-size: var(--fs-body); }
  li { overflow-wrap: anywhere; }
  .split { display: flex; justify-content: space-between; gap: 12px; }
  .at { flex: none; font-size: var(--fs-small); color: var(--muted); }
  .pins { flex-direction: row; flex-wrap: wrap; gap: 4px 12px; }
  .pins .mono { color: var(--muted); font-size: var(--fs-small); }
  b { font-weight: 600; }
  p { margin: 0; }
  .sub { color: var(--muted); }
  .none { color: var(--faint); font-size: var(--fs-body); }
  /* narrow: above the steps, folded */
  @media (max-width: 1080px) {
    .panel-head { flex-wrap: nowrap; }
    .toggle { display: inline-flex; flex: none; }
    .card .cap { display: inline; }
    .card:not(.shown) .body { display: none; }
    .card:not(.shown) .panel-head { border-bottom: 0; }
  }
</style>
