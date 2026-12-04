<script lang="ts">
  // A chip's features (its peripherals): how many, where they go (any GPIO, fixed pins, a few to pick from, no pins)
  // and whether they work in deep sleep. Pick one and the pins that can do it light up in the drawing and the table
  // next to it (the parent passes litPins() to them); a feature with instances (I2C0, I2C1) can be narrowed to one.
  // The library shows it as a table above the pin table; the project's Pins panel as a row of chips (`compact`).
  // Fits 360 px: the table's columns stack on a phone.
  import type { CtlFeature, CtlPin } from '../lib/api';
  import { type ChipInfo, type FeaturePick, featurePins, featureWhere, instances } from '../lib/controllers';

  let { chip, pins = null, what = 'board', picked = $bindable(null), compact = false, chipName = '' }: {
    chip: ChipInfo;
    pins?: CtlPin[] | null; // a board's or module's pins; null on a chip's own page
    what?: string; // "board", "module": how the summary names the pins' owner
    picked?: FeaturePick | null;
    compact?: boolean;
    chipName?: string;
  } = $props();

  // timers and other features without pins of their own last, as the datasheets list them
  const order = $derived(chip.features.map((f, i) => ({ f, i })).sort((a, b) => +(a.f.pins === 'none') - +(b.f.pins === 'none')));
  const cur = $derived(picked && chip.features[picked.i] ? chip.features[picked.i] : null);
  const inst = $derived(cur ? instances(cur) : []);
  const lit = $derived(cur && picked ? featurePins(cur, chip, picked.inst) : null);

  function toggle(i: number) {
    picked = picked?.i === i ? null : { i, inst: null };
  }
  const sigs = (s: string[]) => (s.length ? ` (${s.join(', ')})` : '');
  const byGpio = (xs: [string, string[]][]) => xs.sort((a, b) => a[0].localeCompare(b[0], undefined, { numeric: true }));
  const cut = (xs: string[], n = 14) => (xs.length > n ? `${xs.slice(0, n).join(', ')} and ${xs.length - n} more` : xs.join(', '));

  /** Which of the board's pins light up, and the chip's GPIOs that can do it but aren't on the board. */
  const summary = $derived.by(() => {
    if (!cur || !lit) return null;
    if (cur.pins === 'none') return { on: '', off: '', none: 'No pins of its own.' };
    if (!pins) {
      if (!lit.size) return { on: '', off: '', none: 'No GPIO in the library is marked for it.' };
      if (cur.pins === 'any') return { on: `Any of the ${lit.size} GPIOs.`, off: '', none: '' };
      return { on: `${cut(byGpio([...lit]).map(([g, s]) => `${g}${sigs(s)}`))}.`, off: '', none: '' };
    }
    const here = pins.filter((p) => p.gpio && lit.has(p.gpio));
    const onBoard = new Set(here.map((p) => p.gpio));
    const off = byGpio([...lit].filter(([g]) => !onBoard.has(g))).map(([g, s]) => `${g}${sigs(s)}`);
    return {
      on: here.length ? (cur.pins === 'any' ? `All ${here.length} GPIO pins of this ${what}.` : `On this ${what}: ${cut(here.map((p) => `${p.pin}${sigs(lit.get(p.gpio!) ?? [])}`))}.`) : '',
      none: here.length ? '' : `None of this ${what}'s pins.`,
      off: off.length && cur.pins !== 'any' ? `On the ${chipName || 'chip'}, not wired out here: ${cut(off)}.` : '',
    };
  });
</script>

{#snippet details(f: CtlFeature)}
  <div class="detail" aria-live="polite">
    <div class="d-head"><b>{f.name}</b>{#if f.count}<span class="mono small muted">{f.count}</span>{/if}{#if f.sleep}<span class="sleep">works in deep sleep</span>{/if}</div>
    {#if inst.length}
      <div class="inst" role="group" aria-label="Which {f.name}">
        <button type="button" class="pick" aria-pressed={!picked?.inst} onclick={() => picked && (picked = { ...picked, inst: null })}>All</button>
        {#each inst as n (n)}<button type="button" class="pick" aria-pressed={picked?.inst === n} onclick={() => picked && (picked = { ...picked, inst: n })}>{n}</button>{/each}
      </div>
    {/if}
    {#if summary}
      {#if summary.on}<span>{summary.on}</span>{/if}
      {#if summary.none}<span class="muted">{summary.none}</span>{/if}
      {#if summary.off}<span class="muted">{summary.off}</span>{/if}
    {/if}
    {#if f.notes}<span class="small muted">{f.notes}</span>{/if}
    {#if f.source}<span class="small faint">{f.source}</span>{/if}
  </div>
{/snippet}

{#if chip.features.length}
  {#if compact}
    <div class="chips" role="group" aria-label="Light up the pins that can do">
      <span class="small muted">Light up:</span>
      {#each order as { f, i } (i)}
        {#if f.pins !== 'none'}<button type="button" class="pick" aria-pressed={picked?.i === i} title={`${f.count ?? ''} · ${featureWhere(f, chip)}`} onclick={() => toggle(i)}>{f.name}</button>{/if}
      {/each}
    </div>
    {#if cur}{@render details(cur)}{/if}
  {:else}
    <div class="feat">
      <div class="row head" aria-hidden="true"><span>Feature</span><span>How many</span><span>Pins</span><span>Deep sleep</span></div>
      {#each order as { f, i } (i)}
        <button type="button" class="row" aria-pressed={picked?.i === i} onclick={() => toggle(i)}>
          <span class="nm">{f.name}</span>
          <span class="mono small cnt">{f.count ?? ''}</span>
          <span class="small where" class:faint={f.pins === 'none'}>{featureWhere(f, chip)}</span>
          <span class="small sl">{#if f.sleep}<span class="sleep">works</span>{/if}</span>
        </button>
        {#if picked?.i === i}{@render details(f)}{/if}
      {/each}
    </div>
  {/if}
{/if}

<style>
  .feat { display: flex; flex-direction: column; border: 1px solid var(--line); border-radius: var(--r-panel); overflow: hidden; }
  .row { display: grid; grid-template-columns: minmax(0, 1.3fr) minmax(0, 1.3fr) minmax(0, 1.2fr) 72px; gap: 4px 12px; align-items: baseline;
         padding: 6px 12px; border-top: 1px solid var(--line); text-align: left; font: inherit; font-size: var(--fs-body); color: var(--text); background: none; }
  .row.head { border-top: 0; font-size: var(--fs-small); color: var(--faint); }
  button.row { all: unset; box-sizing: border-box; display: grid; grid-template-columns: minmax(0, 1.3fr) minmax(0, 1.3fr) minmax(0, 1.2fr) 72px;
               gap: 4px 12px; align-items: baseline; padding: 6px 12px; border-top: 1px solid var(--line); cursor: pointer; font-size: var(--fs-body); }
  button.row:hover { background: var(--raised); }
  button.row[aria-pressed='true'] { background: var(--sel); box-shadow: inset 3px 0 0 var(--accent); }
  button.row[aria-pressed='true'] .nm { font-weight: 600; }
  button.row:focus-visible { outline: 2px solid var(--accent); outline-offset: -2px; }
  .nm, .cnt, .where { min-width: 0; overflow-wrap: anywhere; }
  .cnt { color: var(--muted); }
  .sleep { font-size: var(--fs-small); color: var(--ok); }
  .detail { display: flex; flex-direction: column; gap: 4px; padding: 8px 12px 10px; background: var(--raised); font-size: var(--fs-body); border-top: 1px solid var(--line); }
  .chips + .detail { border: 0; border-radius: var(--r-control); }
  .d-head { display: flex; flex-wrap: wrap; gap: 4px 10px; align-items: baseline; }
  .inst, .chips { display: flex; flex-wrap: wrap; gap: 4px 6px; align-items: center; }
  .pick { font: inherit; font-size: var(--fs-small); padding: 3px 10px; border: 1px solid var(--line); border-radius: var(--r-control);
          background: var(--panel); color: var(--text); cursor: pointer; }
  .pick:hover { border-color: var(--muted); }
  .pick[aria-pressed='true'] { border-color: var(--accent); color: var(--accent); background: var(--sel); font-weight: 600; }
  .pick:focus-visible { outline: 2px solid var(--accent); outline-offset: 1px; }
  .mono { font-family: var(--mono); font-variant-numeric: tabular-nums; }
  .small { font-size: var(--fs-small); }
  .muted { color: var(--muted); }
  .faint { color: var(--faint); }
  /* a phone: name on top, the rest on a second line */
  @media (max-width: 560px) {
    .row.head { display: none; }
    button.row { grid-template-columns: minmax(0, 1fr) auto; }
    button.row .cnt, button.row .where { grid-column: 1 / -1; }
    button.row .sl { grid-row: 1; grid-column: 2; }
  }
  @media (pointer: coarse) {
    button.row { min-height: 44px; }
    .pick { min-height: 44px; padding: 0 12px; }
  }
</style>
