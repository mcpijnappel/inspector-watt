<script lang="ts">
  // Hardware › Pins: what each pin does on this revision (the pin map, one for every controller of it), drawn where
  // the pins sit on the board or as a table sorted by kind of use (Drawing | Table, remembered per browser; a board
  // without a layout has only the table). Tap a pin for its GPIO, what it can do, its use and what moved since the
  // revision before. Beside it the design checks for the board picked; a warning can be marked fine with a reason
  // (a grey line, back when the pin changes). Edit opens the editor (PinsEditor). Not in Scratch.
  // Outside points (level 2: a carrier's connectors and test points) show as a quieter line under the use they carry
  // ("→ J1-3"); a board without a layout (a module or chip on a custom PCB) with points draws both levels (PinLevels).
  // A row of the chip's features above it: pick one and the pins that can do it light up (FeaturePanel, compact).
  import FeaturePanel from '../FeaturePanel.svelte';
  import PinDrawing from '../PinDrawing.svelte';
  import PinViewSwitch from '../PinViewSwitch.svelte';
  import PinLevels from './PinLevels.svelte';
  import PinsEditor from './PinsEditor.svelte';
  import { api, type PinCheck, type PinMapView, type PinPoint, type PinUse, type Revision } from '../../lib/api';
  import { anyGpio, chipInfo, litPins, optionIs, pinCan, type FeaturePick } from '../../lib/controllers';
  import { pinWords, type PinCell } from '../../lib/pinlayout';
  import { byKind, byPlace, checksFor, fromLabels, kindColor, kindText, manyBuses, markFine, pointsOf, pointToSave, sinceText, unchecked, usesOn, warned } from '../../lib/pinmap';
  import { pinView } from '../../lib/pinview.svelte';

  let { rev }: { rev: Revision } = $props();

  let m = $state<PinMapView | null>(null);
  let error = $state('');
  /** The editor's first rows while it's open. */
  let editing = $state<PinUse[] | null>(null);
  let editingPoints = $state<PinPoint[]>([]);
  let startDirty = $state(false);
  let dirty = $state(false);
  let pick = $state(0);
  let selected = $state<string | null>(null);
  /** The check being marked fine, and the reason typed. */
  let fineFor = $state<string | null>(null);
  let reason = $state('');
  let busy = $state(false);

  $effect(() => {
    void rev; // the project was loaded again: its sensors or controllers may have changed
    api.pins(rev.id).then((v) => { m = v; error = ''; }).catch((e) => (error = (e as Error).message));
  });

  const boards = $derived(m?.boards.filter((b) => b.kind !== 'generic') ?? []);
  const generic = $derived(m?.boards.filter((b) => b.kind === 'generic') ?? []);
  const board = $derived(boards[Math.min(pick, boards.length - 1)] ?? null);
  const pinsByName = $derived(new Map((board?.pins ?? []).map((p) => [p.pin, p])));
  const chip = $derived(chipInfo(board?.gpios, board?.features));
  let featPick = $state<FeaturePick | null>(null);
  const boardKey = $derived(board?.type_id ?? null);
  $effect(() => {
    void boardKey; // another board: its chip's features
    featPick = null;
  });
  const lit = $derived(litPins(chip, featPick));
  const anyLine = $derived(anyGpio(chip));
  const litOn = (pin: string) => { const g = pinsByName.get(pin)?.gpio; return !!g && !!lit?.has(g); };
  const checks = $derived(m ? checksFor(m, board) : []);
  const open = $derived(checks.filter((c) => c.fine == null));
  const sorted = $derived(m ? byKind(m.uses) : []);
  /** The buses with more than bus 1: their uses say which bus ("I2C data · bus 2"). */
  const many = $derived(manyBuses(m?.uses ?? []));
  const unticked = $derived((m?.uses.filter(unchecked).length ?? 0) + (m?.points.filter(unchecked).length ?? 0));
  const labelled = $derived(board ? fromLabels(board) : []);
  const parts = $derived(new Map(m?.sensors.map((s) => [s.id, s.label]) ?? []));
  const points = $derived(m?.points ?? []);
  /** Points no use of the map is behind: 3V3, GND, a name. */
  const loose = $derived(byPlace(points.filter((p) => !p.use)));
  /** A drawing exists: the board's own, or both levels of a custom PCB. */
  const canDraw = $derived(!!board?.layout || (!!board && points.length > 0));
  const drawing = $derived(canDraw && pinView.mode === 'drawing');
  const filled = $derived(!!m && (m.uses.length > 0 || points.length > 0));
  const outside = (id: string) => pointsOf(points, id).map((p) => p.at).join(', ');

  const key = (c: PinCheck) => `${c.code}:${c.use ?? ''}:${c.pin ?? ''}:${c.message}`;
  const n = (k: number, w: string) => `${k} ${w}${k === 1 ? '' : 's'}`;
  const forText = (ids: string[]) => ids.map((i) => parts.get(i) ?? i).join(', ');

  function edit(rows: PinUse[], changed = false) {
    editing = rows.map((u) => ({ ...u, for: [...(u.for ?? [])], fine: u.fine ? [...u.fine] : undefined }));
    editingPoints = (m?.points ?? []).map(pointToSave);
    startDirty = changed;
    dirty = changed;
  }
  function close() {
    editing = null;
    dirty = false;
  }
  async function saveFine(c: PinCheck, why: string | null) {
    if (!m) return;
    busy = true;
    error = '';
    try {
      m = await api.setPins(rev.id, markFine(m.uses, c, why));
      fineFor = null;
    } catch (e) {
      error = (e as Error).message;
    } finally {
      busy = false;
    }
  }
  /** What's fixed to the pin (the same words as the library's pin table; any-GPIO features are said once). */
  function can(gpio: string | null | undefined): string {
    const p = gpio ? board?.pins.find((x) => x.gpio === gpio) : undefined;
    if (!p) return '';
    return pinCan({ pin: p.pin, gpio: p.gpio }, chip).map((c) => c.text).join(', ') || (p.options?.length ? '' : 'a plain GPIO');
  }
</script>

{#snippet label(c: PinCell, side: 'l' | 'r')}
  {@const us = m ? usesOn(m.uses, c.name) : []}
  {#if us.length}
    <span class="uses" class:l={side === 'l'}>
      {#each us as u (u.id)}<span class="use"><i class="k" style:background={kindColor(u.kind)}></i><b>{u.name}</b></span>{/each}
      {#if warned(checks, c.name)}<span class="wk" title="This pin has a check">⚠</span>{/if}
    </span>
    {#if c.pin?.gpio}<span class="g">{c.pin.gpio}</span>{/if}
    {#each us as u (u.id)}{#if outside(u.id)}<span class="out">→ {outside(u.id)}</span>{/if}{/each}
    {#each us as u (u.id)}{#if u.status === 'moved' || u.status === 'added'}<span class="since">{sinceText(u, m?.before ?? null, rev.name)}</span>{/if}{/each}
  {:else}
    {@const w = pinWords(c)}
    {#if w.label}<span class="free">{w.label}</span>{/if}
    {#if w.gpio}<span class="g">{w.gpio}</span>{/if}
  {/if}
{/snippet}

{#snippet detail(c: PinCell)}
  {@const p = pinsByName.get(c.name)}
  {@const us = m ? usesOn(m.uses, c.name) : []}
  <div class="sel-head"><b class="mono">{c.name}</b>{#if us.length}<span>{us.map((u) => u.name).join(' · ')}</span>{/if}</div>
  <dl class="kv">
    <dt>GPIO</dt><dd class="mono">{p?.gpio ?? '–'}</dd>
    <dt>Can</dt><dd>{p?.gpio ? can(p.gpio) : 'no GPIO: power, ground or reset'}{#if p?.options?.length}{@const sig = p.gpio ? lit?.get(p.gpio) : undefined}<span class="opts">{#each p.options as o (o)}<span class="opt" class:on={!!sig?.length && optionIs(o, sig)}>{o}</span>{/each}</span>{/if}</dd>
    {#if lit && p?.gpio}<dt>Picked</dt><dd>{lit.has(p.gpio) ? `can do it${lit.get(p.gpio)?.length ? `: ${lit.get(p.gpio)?.join(', ')}` : ''}` : "can't do it"}</dd>{/if}
    {#if p?.onboard?.length}<dt>On the board</dt><dd>{p.onboard.join(', ')} use{p.onboard.length === 1 ? 's' : ''} it</dd>{/if}
    {#each us as u (u.id)}
      <dt>Use</dt>
      <dd>{kindText(u, many)}{#if u.for.length} · for {forText(u.for)}{/if}{#if u.notes} · {u.notes}{/if}{#if unchecked(u)}{' '}<span class="tag warn">by agent, not checked</span>{/if}</dd>
      {#if outside(u.id)}<dt>Outside</dt><dd class="mono">{outside(u.id)}</dd>{/if}
      {#if m?.before}<dt>Compared with {m.before}</dt><dd>{sinceText(u, m.before, rev.name)}</dd>{/if}
    {:else}
      <dt>Use</dt><dd class="faint">free</dd>
    {/each}
  </dl>
{/snippet}

<section class="panel" id="pins" aria-label="Pins">
  <div class="panel-head">
    <h2>Pins</h2>
    <span class="cap">{filled && m ? `${n(m.uses.length, 'use')}${points.length ? ` · ${n(points.length, 'outside point')}` : ''} · one map for every controller of ${rev.name}` : 'no pin map yet'}</span>
    <span class="spacer"></span>
    {#if !editing && canDraw && filled}<PinViewSwitch />{/if}
    {#if editing}<button class="btn" type="button" onclick={close}>{dirty ? 'Cancel' : 'Done'}</button>
    {:else if filled}<button class="btn" type="button" onclick={() => m && edit(m.uses)}>Edit</button>{/if}
  </div>
  {#if error}<div class="s-banner in">{error}</div>{/if}
  {#if !m}
    {#if !error}<p class="body faint">Loading…</p>{/if}
  {:else if editing}
    <PinsEditor {rev} map={m} start={editing} startPoints={editingPoints} {startDirty} bind:dirty onsaved={(v) => { m = v; close(); }} />
  {:else if !filled}
    <div class="body">
      <p class="muted">Nothing is said about the pins of {rev.name} yet. Without it nothing can be checked.</p>
      <div class="row">
        <button class="btn" type="button" onclick={() => edit([])}>Fill in by hand</button>
        {#if labelled.length}<button class="btn" type="button" onclick={() => edit(labelled, true)}>Start from the board's labels</button>{/if}
      </div>
      {#if labelled.length && board}<p class="small faint">The {board.name} prints {labelled.map((u) => `${u.name} at ${u.pin}`).join(', ')}: starting from them gives {n(labelled.length, 'use')} to correct.</p>{/if}
      <p class="small faint">An agent can fill it from the firmware's pin definitions (MCP <span class="mono">set_pin_map</span>, with library edits allowed in Settings → Agents).</p>
    </div>
  {:else}
    <div class="body">
      {#if boards.length > 1}
        <div class="row"><span class="small muted">Board</span>
          <div class="seg wrap" role="group" aria-label="Board">
            {#each boards as b, i (b.type_id)}<button type="button" aria-pressed={b === board} title={b.controllers.join(', ')} onclick={() => (pick = i)}>{b.name}</button>{/each}
          </div>
        </div>
      {/if}
      {#if unticked}
        <div class="s-banner warn">{unticked === 1 ? '1 entry' : `${unticked} entries`} by an agent {unticked === 1 ? "isn't" : "aren't"} checked yet. <button class="btn small" type="button" onclick={() => m && edit(m.uses)}>Check them</button></div>
      {/if}
      <div class="two">
        <div class="view">
          {#if board && chip.features.length && !(drawing && !board.layout)}
            <FeaturePanel {chip} pins={board.pins} what={board.kind === 'module' ? 'module' : board.kind === 'mcu' ? 'chip' : 'board'} chipName={board.mcu ?? ''} bind:picked={featPick} compact />
          {/if}
          {#if board && anyLine.length}<p class="small faint">Any GPIO of the {board.mcu ?? 'chip'} also does: {anyLine.join(', ')}.</p>{/if}
          {#if board && drawing && board.layout}
            <PinDrawing layout={board.layout} pins={board.pins} {chip} {lit} title={board.footprint || board.name} sub={board.mcu ?? ''} bind:selected {label} {detail} />
            {#if loose.length}<p class="small faint">Also on the PCB: {loose.map((p) => `${p.at} ${p.label}`).join(', ')}.</p>{/if}
          {:else if board && drawing}
            <PinLevels uses={m.uses} {points} pins={pinsByName} {checks} />
          {:else}
            <div class="s-tablewrap">
              <table class="s-table">
                <thead><tr><th scope="col">Pin</th><th scope="col">Use</th><th scope="col">Kind</th>{#if board}<th scope="col">GPIO</th>{/if}<th scope="col">For</th>{#if points.length}<th scope="col">Outside</th>{/if}{#if m.before}<th scope="col">Since {m.before}</th>{/if}</tr></thead>
                <tbody>
                  {#each sorted as u (u.id)}
                    {@const p = pinsByName.get(u.pin)}
                    <tr class:lit={!!lit && litOn(u.pin)} class:dim={!!lit && !litOn(u.pin)}>
                      <td class="mono">{u.pin}{#if warned(checks, u.pin)}{' '}<span class="wk" title="This pin has a check">⚠</span>{/if}</td>
                      <td><span class="use"><i class="k" style:background={kindColor(u.kind)}></i><b>{u.name}</b></span>{#if unchecked(u)}{' '}<span class="tag warn">by agent, not checked</span>{/if}{#if u.notes}<span class="sub">{u.notes}</span>{/if}</td>
                      <td>{kindText(u, many)}</td>
                      {#if board}<td class="mono">{p ? (p.gpio ?? '–') : 'not on this board'}{#if lit && litOn(u.pin)}{' '}<span class="tag on">can{lit.get(p?.gpio ?? '')?.length ? `: ${lit.get(p?.gpio ?? '')?.join(', ')}` : ''}</span>{/if}</td>{/if}
                      <td>{forText(u.for) || '–'}</td>
                      {#if points.length}<td class="mono">{outside(u.id) || '–'}</td>{/if}
                      {#if m.before}<td class="since">{sinceText(u, m.before, rev.name)}</td>{/if}
                    </tr>
                  {/each}
                  {#each loose as p (p.id)}
                    <tr><td class="faint">–</td><td><b>{p.label}</b>{#if p.notes}<span class="sub">{p.notes}</span>{/if}</td><td class="faint">{p.signal === '3v3' || p.signal === 'gnd' ? 'power' : 'no pin'}</td>{#if board}<td></td>{/if}<td></td><td class="mono">{p.at}</td>{#if m.before}<td></td>{/if}</tr>
                  {/each}
                  {#each m.gone as g (g.name + g.pin)}
                    <tr class="gone"><td class="mono">{g.pin}</td><td><s>{g.name}</s></td><td>{kindText(g)}</td>{#if board}<td></td>{/if}<td></td>{#if points.length}<td></td>{/if}{#if m.before}<td class="since">gone in {rev.name}</td>{/if}</tr>
                  {/each}
                </tbody>
              </table>
            </div>
          {/if}
          {#if drawing && m.gone.length}<p class="small faint">Gone since {m.before}: {m.gone.map((g) => `${g.name} (${g.pin})`).join(', ')}.</p>{/if}
          {#if !boards.length}<p class="small faint">{generic.length ? 'A Generic board has no library entry, so no pins, GPIOs or checks.' : `${rev.name} has no controllers yet: add one above to see its pins, GPIOs and checks.`}</p>
          {:else if generic.length}<p class="small faint">{generic.map((g) => g.controllers.join(', ')).join(', ')}: a Generic board, not checked.</p>{/if}
        </div>
        <div class="side">
          <h3>Checks{board ? ` on the ${board.name}` : ''}</h3>
          <div class="checks">
            {#if !open.length}
              <div class="ck ok"><span class="ic" aria-hidden="true">✓</span><span>No pin used twice, and every use fits what its pin can do{board ? ` on the ${board.name}` : ''}.</span></div>
            {/if}
            {#each checks as c (key(c))}
              <div class="ck" class:note={c.level === 'note'} class:fine={c.fine != null}>
                <span class="ic" aria-hidden="true">{c.fine != null ? '–' : c.level === 'warn' ? '⚠' : 'i'}</span>
                <div class="what">
                  <span>{c.message}</span>
                  {#if c.fine != null}
                    <span class="why">Marked fine: {c.fine} <button class="btn small ghost" type="button" disabled={busy} onclick={() => saveFine(c, null)}>Undo</button></span>
                  {:else if c.use && c.level === 'warn'}
                    {#if fineFor === key(c)}
                      <form class="fineform" onsubmit={(e) => { e.preventDefault(); if (reason.trim()) void saveFine(c, reason.trim()); }}>
                        <input class="input sm" bind:value={reason} maxlength="200" placeholder="Why it's fine here" aria-label="Why it's fine here" />
                        <button class="btn small primary" type="submit" disabled={busy || !reason.trim()}>Save</button>
                        <button class="btn small ghost" type="button" onclick={() => (fineFor = null)}>Cancel</button>
                      </form>
                    {:else}
                      <span><button class="btn small ghost" type="button" onclick={() => { fineFor = key(c); reason = ''; }}>It's fine…</button></span>
                    {/if}
                  {/if}
                </div>
              </div>
            {/each}
          </div>
        </div>
      </div>
    </div>
  {/if}
</section>

<style>
  .cap { font-size: var(--fs-small); color: var(--muted); }
  .in { margin: 12px 16px; }
  .body { padding: 12px 16px; display: flex; flex-direction: column; gap: 12px; min-width: 0; margin: 0; }
  .body > p { margin: 0; }
  .row { display: flex; flex-wrap: wrap; gap: 8px; align-items: center; }
  .seg.wrap { flex-wrap: wrap; }
  .small { font-size: var(--fs-small); }
  /* the drawing takes the room it needs; the checks go beside it, or under it on a narrow screen */
  .two { display: flex; flex-wrap: wrap; gap: 16px; align-items: flex-start; }
  .view { flex: 3 1 340px; min-width: 0; display: flex; flex-direction: column; gap: 8px; }
  .side { flex: 2 1 240px; min-width: 0; display: flex; flex-direction: column; gap: 8px; }
  h3 { margin: 0; font-size: var(--fs-body); font-weight: 600; }
  .checks { display: flex; flex-direction: column; gap: 8px; font-size: var(--fs-body); }
  .ck { display: grid; grid-template-columns: 16px minmax(0, 1fr); gap: 6px; }
  .ck .ic { color: var(--warn); font-weight: 700; }
  .ck.ok .ic { color: var(--ok); }
  .ck.note .ic { color: var(--muted); }
  .ck.fine, .ck.fine .ic { color: var(--faint); }
  .what { display: flex; flex-direction: column; gap: 4px; min-width: 0; }
  .why { font-size: var(--fs-small); }
  .fineform { display: flex; flex-wrap: wrap; gap: 6px; align-items: center; }
  .fineform .input { flex: 1 1 160px; width: auto; }
  .sm { min-height: 30px; padding: 0 8px; font-size: var(--fs-body); }
  .use { display: inline-flex; gap: 5px; align-items: baseline; min-width: 0; }
  .use b { font-weight: 600; overflow-wrap: anywhere; }
  .k { display: inline-block; width: 8px; height: 8px; border-radius: 2px; flex: none; }
  .uses { display: flex; flex-wrap: wrap; gap: 2px 8px; align-items: baseline; font-size: var(--fs-small); min-width: 0; }
  .uses.l { justify-content: flex-end; }
  .wk { color: var(--warn); font-weight: 600; }
  .g { font: var(--fs-caption) var(--mono); color: var(--faint); }
  .free { font-size: var(--fs-small); color: var(--faint); overflow-wrap: break-word; }
  .since { font-size: var(--fs-caption); color: var(--accent); }
  .out { font: var(--fs-caption) var(--mono); color: var(--muted); }
  td.since { font-size: var(--fs-small); color: var(--muted); white-space: nowrap; }
  .sub { display: block; font-size: var(--fs-small); color: var(--muted); }
  .tag { font-size: var(--fs-caption); padding: 0 6px; border-radius: var(--r-pill); white-space: nowrap; }
  .tag.warn { background: var(--warn-bg); color: var(--warn); }
  .tag.on { border: 1px solid var(--accent); color: var(--accent); background: var(--sel); }
  /* a picked feature: uses on pins that can do it are tinted and say so, the rest fade */
  tr.lit td { background: var(--sel); }
  tr.dim td { opacity: 0.45; }
  .opts { display: flex; flex-wrap: wrap; gap: 2px 4px; margin-top: 2px; }
  .opt { font: var(--fs-caption) var(--mono); padding: 0 5px; border: 1px solid var(--line); border-radius: var(--r-tag); color: var(--muted); }
  .opt.on { border-color: var(--accent); color: var(--accent); background: var(--sel); }
  .gone td { color: var(--faint); }
  .sel-head { display: flex; flex-wrap: wrap; gap: 4px 10px; align-items: baseline; }
  .sel-head span { font-weight: 600; }
  .kv { display: grid; grid-template-columns: max-content minmax(0, 1fr); gap: 2px 14px; margin: 0; font-size: var(--fs-small); }
  .kv dt { color: var(--muted); }
  .kv dd { margin: 0; overflow-wrap: anywhere; }
  .s-banner.warn { display: flex; flex-wrap: wrap; align-items: center; gap: 8px 12px; }
</style>
