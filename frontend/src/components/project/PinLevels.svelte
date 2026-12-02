<script lang="ts">
  // The two levels of a custom PCB's pin map, one row per signal: on the left the module's pin and what it does here
  // (level 1), on the right the outside points that carry it (level 2: connectors, test points), joined by a line in the
  // colour of its kind. Points no pin is behind (3V3, GND, a name) come last, on the right only. Fits 360 px: the
  // labels wrap, nothing scrolls sideways.
  import type { PinCheck, PinPin, PinPointView, PinUseView } from '../../lib/api';
  import { kindColor, levelRows, unchecked, warned } from '../../lib/pinmap';

  let { uses, points, pins, checks }: { uses: PinUseView[]; points: PinPointView[]; pins: Map<string, PinPin>; checks: PinCheck[] } = $props();
  const rows = $derived(levelRows(uses, points));
  const pointWarned = (p: PinPointView) => checks.some((c) => c.point === p.id && c.level === 'warn');
</script>

<div class="lv" role="table" aria-label="Pins and the outside points that carry them">
  <div class="hd" role="row"><span role="columnheader">Pin and its use</span><span aria-hidden="true"></span><span role="columnheader">Outside, where you can clip</span></div>
  {#each rows as r, i (r.use?.id ?? `p${i}`)}
    <div class="row" role="row">
      <div class="l" role="cell">
        {#if r.use}
          {@const g = pins.get(r.use.pin)?.gpio}
          <span class="pad mono">{r.use.pin}</span>
          <span class="w">
            <span class="use"><i class="k" style:background={kindColor(r.use.kind)}></i><b>{r.use.name}</b>{#if warned(checks, r.use.pin)}<span class="wk" title="This pin has a check">⚠</span>{/if}</span>
            {#if g && g !== r.use.pin}<span class="g">{g}</span>{/if}
            {#if unchecked(r.use)}<span class="tag warn">by agent, not checked</span>{/if}
          </span>
        {/if}
      </div>
      <div class="line" role="presentation">
        {#if r.use && r.points.length}<i style:background={kindColor(r.use.kind)}></i>{/if}
      </div>
      <div class="r" role="cell">
        {#each r.points as p (p.id)}
          <span class="pt">
            <span class="pad mono">{p.at}</span>
            {#if !r.use}<b class:wkt={pointWarned(p)}>{p.label}{#if pointWarned(p)} ⚠{/if}</b>{/if}
            {#if p.notes}<span class="nt">{p.notes}</span>{/if}
            {#if p.source === 'agent' && !p.checked}<span class="tag warn">by agent</span>{/if}
          </span>
        {/each}
      </div>
    </div>
  {/each}
</div>

<style>
  .lv { display: grid; grid-template-columns: minmax(0, 1fr) clamp(24px, 10%, 72px) minmax(0, 1fr); font-size: var(--fs-small); }
  .hd, .row { display: contents; }
  .hd span { font-size: var(--fs-caption); color: var(--faint); text-transform: uppercase; letter-spacing: 0.06em; padding-bottom: 6px; }
  .l, .r { display: flex; flex-wrap: wrap; align-items: center; gap: 4px 8px; min-width: 0; padding: 4px 0; border-top: 1px solid var(--line); min-height: 36px; }
  .l { justify-content: flex-start; }
  .r { flex-direction: column; align-items: flex-start; justify-content: center; }
  .line { display: flex; align-items: center; border-top: 1px solid var(--line); }
  .line i { display: block; height: 2px; width: 100%; border-radius: 1px; }
  .pad { font-weight: 600; font-size: var(--fs-small); font-variant-numeric: tabular-nums; min-width: 40px; height: 24px; padding: 0 5px; display: inline-grid; place-items: center;
         background: var(--panel); border: 1px solid var(--line); border-radius: var(--r-tag); white-space: nowrap; }
  .w { display: flex; flex-direction: column; min-width: 0; gap: 1px; flex: 1 1 80px; }
  .use { display: inline-flex; gap: 5px; align-items: baseline; min-width: 0; }
  .use b { font-weight: 600; overflow-wrap: anywhere; }
  .k { display: inline-block; width: 8px; height: 8px; border-radius: 2px; flex: none; }
  .pt { display: flex; flex-wrap: wrap; align-items: center; gap: 2px 8px; min-width: 0; }
  .pt b { font-weight: 600; overflow-wrap: anywhere; }
  .g { font: var(--fs-caption) var(--mono); color: var(--faint); overflow-wrap: anywhere; }
  .nt { font-size: var(--fs-caption); color: var(--faint); overflow-wrap: anywhere; }
  .wk, .wkt { color: var(--warn); }
  .tag { font-size: var(--fs-caption); padding: 0 6px; border-radius: var(--r-pill); white-space: nowrap; }
  .tag.warn { background: var(--warn-bg); color: var(--warn); }
  .mono { font-family: var(--mono); }
</style>
