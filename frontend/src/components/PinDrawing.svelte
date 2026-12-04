<script lang="ts">
  // A board's pins drawn where they sit, generated from its layout (the api's footprints.py, or the entry's own):
  // left and right edges with the board in between, then top / bottom edges, pads on the back and the pins whose
  // place isn't known ("other pads"). Tap a pin for its GPIO and what it can do. Fits 360 px wide: labels wrap.
  // The Hardware tab's Pins panel passes `label` / `detail` to show a pin's use instead.
  // With a feature picked in a Features panel (`lit`: the GPIOs that can do it), those pins get a heavy accent edge
  // and the others are dimmed; the tapped pin's details say which signal it would be.
  import type { Snippet } from 'svelte';
  import type { CtlPin, PinLayout } from '../lib/api';
  import { chipInfo, optionIs, pinCan, type ChipInfo } from '../lib/controllers';
  import { pickable, pinRows, pinWords, type PinCell } from '../lib/pinlayout';

  let { layout, pins, chip = chipInfo([], []), lit = null, title, sub = '', selected = $bindable(null), label, detail }: {
    layout: PinLayout;
    pins: CtlPin[];
    chip?: ChipInfo; // the MCU's GPIOs and features, for what a pin can do
    lit?: Map<string, string[]> | null; // GPIO -> signals that light up (null: nothing picked)
    title: string; // written on the board
    sub?: string;
    selected?: string | null; // the tapped pin's name
    label?: Snippet<[PinCell, 'l' | 'r']>; // what's written next to a pin (default: its label and GPIO)
    detail?: Snippet<[PinCell & { pin: CtlPin }]>; // the tapped pin's details (default: GPIO, label, can do, notes)
  } = $props();

  const d = $derived(pinRows(layout, pins));
  const picked = $derived.by(() => {
    const all = [...d.rows.flatMap((r) => [r.left, r.right]), ...d.top, ...d.bottom, ...d.back, ...d.other];
    return all.find((c) => pickable(c) && c.name === selected) ?? null;
  });
  function pick(c: PinCell) {
    selected = selected === c.name ? null : c.name;
  }
  const on = (c: PinCell) => !!lit && !!c.pin?.gpio && lit.has(c.pin.gpio);
  const sigText = (c: PinCell) => (c.pin?.gpio ? (lit?.get(c.pin.gpio) ?? []).join(', ') : '');
</script>

{#snippet pad(c: PinCell | null)}
  {#if pickable(c)}
    <button type="button" class="pad" class:lit={on(c)} class:dim={!!lit && !on(c)} aria-pressed={selected === c.name}
            aria-label={lit ? `${c.name}, ${on(c) ? `can${sigText(c) ? `: ${sigText(c)}` : ''}` : "can't"}` : undefined} onclick={() => pick(c)}>{c.name}</button>
  {:else if c}
    <span class="pad free" class:dim={!!lit}>{c.name}</span>
  {:else}
    <span></span>
  {/if}
{/snippet}

{#snippet words(c: PinCell | null, side: 'l' | 'r')}
  {#if c && label}
    <div class="lab {side}">{@render label(c, side)}</div>
  {:else if c}
    {@const w = pinWords(c)}
    <div class="lab {side}">
      {#if w.label}<span class="lb">{w.label}</span>{/if}
      {#if w.gpio}<span class="g">{w.gpio}</span>{/if}
    </div>
  {:else}
    <span></span>
  {/if}
{/snippet}

<div class="pd">
  {#if d.top.length}<div class="edge" aria-label="Top edge">{#each d.top as c, i (i)}{@render pad(c)}{/each}</div>{/if}
  <div class="fp" style="--rows: {Math.max(1, d.rows.length)}">
    <div class="pcb" class:usb-top={layout.usb === 'top'} class:usb-bottom={layout.usb === 'bottom'}>
      {#if layout.usb}<span class="usb">USB{layout.usb === 'left' || layout.usb === 'right' ? ` ${layout.usb === 'left' ? '←' : '→'}` : ''}</span>{/if}
      <span class="silk"><b>{title}</b>{#if sub}<span>{sub}</span>{/if}</span>
    </div>
    {#each d.rows as r, i (i)}
      <div class="cell end" style="grid-row: {i + 1}; grid-column: 1">{@render words(r.left, 'l')}</div>
      <div class="cell end" style="grid-row: {i + 1}; grid-column: 2">{@render pad(r.left)}</div>
      <div class="cell" style="grid-row: {i + 1}; grid-column: 4">{@render pad(r.right)}</div>
      <div class="cell" style="grid-row: {i + 1}; grid-column: 5">{@render words(r.right, 'r')}</div>
    {/each}
  </div>
  {#if d.bottom.length}<div class="edge" aria-label="Bottom edge">{#each d.bottom as c, i (i)}{@render pad(c)}{/each}</div>{/if}
  {#if d.back.length}
    <div class="more"><span class="faint small">Back</span>{#each d.back as c, i (i)}{@render pad(c)}{/each}</div>
  {/if}
  {#if d.other.length}
    <div class="more" title="Pads on the back or elsewhere: where they sit differs per board">
      <span class="faint small">Other pads</span>{#each d.other as c, i (i)}{@render pad(c)}{/each}
    </div>
  {/if}

  <div class="sel" aria-live="polite">
    {#if picked && pickable(picked)}
      {#if detail}{@render detail(picked)}{:else}
        {@const p = picked.pin}
        <div class="sel-head"><b class="mono">{p.pin}</b>{#if p.gpio}<span class="mono">{p.gpio}</span>{/if}{#if p.label}<span class="muted">{p.label}</span>{/if}</div>
        {@const g = p.gpio ? chip.gpios.get(p.gpio) : undefined}
        {@const sig = p.gpio ? lit?.get(p.gpio) : undefined}
        <div>{#each pinCan(p, chip) as c (c.text)}<span class="can" class:caution={c.caution}>{c.text}</span>{:else}{#if !g?.options?.length}<span class="faint small">{p.gpio ? 'a plain GPIO' : 'no GPIO: power, ground or reset'}</span>{/if}{/each}</div>
        {#if g?.options?.length}<div>{#each g.options as o (o)}<span class="can opt" class:on={!!sig?.length && optionIs(o, sig)}>{o}</span>{/each}</div>{/if}
        {#if lit}<p class="small">{sig ? `Can do the picked feature${sig.length ? `: ${sig.join(', ')}` : ''}.` : "Can't do the picked feature."}</p>{/if}
        {#if p.notes}<p class="faint small">{p.notes}</p>{/if}
      {/if}
    {:else}
      <span class="faint small">Tap a pin for its GPIO and what it can do.</span>
    {/if}
  </div>
</div>

<style>
  .pd { display: flex; flex-direction: column; gap: 8px; min-width: 0; }
  /* the board takes a share of the width (not a fixed one), so the labels keep room on a phone */
  .fp { display: grid; grid-template-columns: minmax(0, 1fr) auto minmax(44px, 0.6fr) auto minmax(0, 1fr); width: 100%; max-width: 640px; margin: 0 auto;
        grid-template-rows: repeat(var(--rows), minmax(32px, auto)); align-items: center; row-gap: 2px; }
  .cell { display: flex; align-items: center; min-width: 0; height: 100%; }
  .cell.end { justify-content: flex-end; } /* the left side hugs the board */
  .pcb { grid-column: 3; grid-row: 1 / span var(--rows); align-self: stretch; position: relative; display: flex; flex-direction: column;
         align-items: center; justify-content: center; gap: 4px; padding: 16px 4px; text-align: center; background: var(--raised);
         border: 1px solid var(--line); border-radius: var(--r-panel); font-size: var(--fs-caption); color: var(--muted); overflow-wrap: anywhere; }
  .pcb b { color: var(--text); font-weight: 600; font-size: var(--fs-small); }
  /* the name runs along the board, like its silk print: it fits a narrow board on a phone */
  .silk { writing-mode: vertical-rl; display: flex; align-items: center; gap: 6px; white-space: nowrap; max-height: 100%; overflow: hidden; }
  .usb { position: absolute; left: 50%; translate: -50% 0; top: -9px; padding: 0 6px; line-height: 16px; border-radius: var(--r-tag);
         background: var(--panel); border: 1px solid var(--line); font-size: var(--fs-caption); color: var(--muted); white-space: nowrap; }
  .usb-bottom .usb { top: auto; bottom: -9px; }
  .pad { font: 600 var(--fs-small) var(--mono); font-variant-numeric: tabular-nums; min-width: 40px; height: 26px; padding: 0 5px; margin: 0 4px;
         display: inline-grid; place-items: center; background: var(--panel); border: 1px solid var(--line); border-radius: var(--r-tag);
         color: var(--text); white-space: nowrap; }
  button.pad { cursor: pointer; }
  button.pad:hover { border-color: var(--muted); }
  button.pad[aria-pressed='true'] { border-color: var(--accent); background: var(--sel); }
  button.pad:focus-visible { outline: 2px solid var(--accent); outline-offset: 1px; }
  .pad.free { color: var(--faint); font-weight: 400; }
  .lab { display: flex; flex-direction: column; justify-content: center; gap: 1px; min-width: 0; max-width: 100%; line-height: 1.2; }
  .lab.l { align-items: flex-end; text-align: right; }
  .lab.r { align-items: flex-start; }
  .lb { font-size: var(--fs-small); overflow-wrap: break-word; min-width: 0; max-width: 100%; }
  .g { font: var(--fs-caption) var(--mono); color: var(--faint); }
  .lab .lb:only-child { color: var(--faint); }
  .edge { display: flex; flex-wrap: wrap; justify-content: center; gap: 4px; }
  .more { display: flex; flex-wrap: wrap; align-items: center; gap: 6px 0; padding-top: 8px; border-top: 1px dashed var(--line); }
  .more > span { margin-right: 6px; }
  .sel { display: flex; flex-direction: column; gap: 4px; min-height: 44px; padding: 8px 12px; border-radius: var(--r-control); background: var(--raised); font-size: var(--fs-body); }
  .sel-head { display: flex; flex-wrap: wrap; gap: 4px 10px; align-items: baseline; }
  .sel p { margin: 0; }
  .can { display: inline-block; font-size: var(--fs-small); padding: 0 6px; margin: 1px 4px 1px 0; border-radius: var(--r-tag); background: var(--panel); color: var(--muted); white-space: nowrap; }
  .can.caution { background: var(--warn-bg); color: var(--warn); }
  .can.opt { background: none; border: 1px solid var(--line); font-family: var(--mono); }
  .can.opt.on { border-color: var(--accent); color: var(--accent); background: var(--sel); }
  /* a picked feature: the pins that can do it get a heavy accent edge, the rest fade */
  .pad.lit { border: 2px solid var(--accent); background: var(--sel); color: var(--accent); }
  .pad.dim { opacity: 0.4; }
  .mono { font-family: var(--mono); }
  .muted { color: var(--muted); }
  .faint { color: var(--faint); }
  .small { font-size: var(--fs-small); }
  @media (pointer: coarse) {
    .fp { grid-template-rows: repeat(var(--rows), minmax(44px, auto)); row-gap: 0; }
    .pad { height: 40px; min-width: 44px; }
  }
</style>
