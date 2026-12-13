<script lang="ts">
  // A chip's voltages on its library page (#102): supply, I/O supply, what its bus pins take and read as high; a power
  // part's input and outputs; a level shifter's two sides. Nothing when the table has none of them.
  import type { ChipTable } from '../../lib/api';
  import { CONVERTER_NAMES, highText, outputsText, pinsText, range, volts } from '../../lib/volts';

  let { t }: { t: ChipTable } = $props();
  const v = $derived(t.voltage);
  const io = $derived(!!v?.io_supply);
  const src = $derived(v?.source || t.converter?.source || t.shifter?.source);
</script>

{#if v || t.converter || t.shifter}
  <section class="vf" aria-label="Voltages">
    <h4>{t.converter ? 'Power' : t.shifter ? 'Level shifter' : 'Voltages'}</h4>
    <dl class="facts">
      {#if v}
        <div><dt>Supply (VDD)</dt><dd class="mono">{range(v.supply)}</dd></div>
        {#if v.io_supply}<div><dt>I/O supply (VDDIO)</dt><dd class="mono">{range(v.io_supply)}{#if v.io_over_supply_mv != null}<span class="sub">at most supply + {volts(v.io_over_supply_mv)}</span>{/if}</dd></div>{/if}
        <div><dt>Bus pins take</dt><dd>{v.pins_max ? pinsText(v.pins_max, io) : 'not given'}</dd></div>
        <div><dt>Read high from</dt><dd>{v.high_from ? highText(v.high_from, io) : 'not given'}</dd></div>
      {/if}
      {#if t.converter}
        {@const c = t.converter}
        <div><dt>Kind</dt><dd>{CONVERTER_NAMES[c.kind]}</dd></div>
        <div><dt>Input</dt><dd class="mono">{range(c.input)}</dd></div>
        <div><dt>Output</dt><dd class="mono">{outputsText(c)}</dd></div>
        {#if c.dropout_mv != null}<div><dt>Dropout</dt><dd class="mono">{c.dropout_mv} mV</dd></div>{/if}
        {#if c.max_ma != null}<div><dt>Current</dt><dd class="mono">up to {c.max_ma} mA</dd></div>{/if}
      {/if}
      {#if t.shifter}
        {@const x = t.shifter}
        <div><dt>A side</dt><dd class="mono">{range(x.a)}</dd></div>
        <div><dt>B side</dt><dd class="mono">{range(x.b)}</dd></div>
        {#if x.a_below_b}<div><dt>Rule</dt><dd>{x.gap_mv ? `B side at least ${volts(x.gap_mv)} above the A side` : 'A side at or below the B side'}</dd></div>{/if}
      {/if}
    </dl>
    {#if v?.notes}<p class="small muted">{v.notes}</p>{/if}
    {#if src}<p class="small faint">From: {src}</p>{/if}
  </section>
{/if}

<style>
  .vf { display: flex; flex-direction: column; gap: 6px; border-top: 1px solid var(--line); padding-top: 10px; }
  h4 { margin: 0; font-size: var(--fs-body); font-weight: 600; }
  .facts { display: grid; grid-template-columns: repeat(auto-fit, minmax(150px, 1fr)); gap: 8px 16px; margin: 0; font-size: var(--fs-body); }
  .facts div { display: flex; flex-direction: column; gap: 2px; }
  dt { color: var(--faint); font-size: var(--fs-small); }
  dd { margin: 0; }
  .sub { display: block; color: var(--faint); font-size: var(--fs-small); font-family: var(--font); }
  .small { font-size: var(--fs-small); margin: 0; }
  .muted { color: var(--muted); }
  .faint { color: var(--faint); }
</style>
