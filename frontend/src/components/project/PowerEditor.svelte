<script lang="ts">
  // The Power panel's editor: the rails your PCB makes (name, the rail it's made from, the power part from the sensor
  // library or typed, its voltage) under the board's own rails (greyed: they come from the controller library), and
  // where each I2C bus is pulled up, with a row per switch port that has its own pull-ups. An agent's rail is "not
  // checked" until it's ticked here. Which rail each part is on is set in the Sensors editor.
  import { api, type DesignRail, type PowerBoard, type PowerView, type PullUp, type Revision } from '../../lib/api';
  import { library } from '../../lib/chips.svelte';
  import { outputsText, parseV, vField, volts } from '../../lib/volts';
  import type { Converter } from '../../lib/api';

  type Props = { rev: Revision; view: PowerView; board: PowerBoard | null; dirty: boolean; onsaved: (v: PowerView) => void };
  let { rev, view, board, dirty = $bindable(), onsaved }: Props = $props();

  type Row = { id?: string; name: string; from: string; part: string; mv: string; notes: string; agent?: string; checked: boolean };
  type Port = { port: number; rail: string };
  // svelte-ignore state_referenced_locally
  let rows = $state<Row[]>(view.rails.map((r) => ({ id: r.id, name: r.name, from: r.from, part: r.part ?? '', mv: vField(r.mv),
    notes: r.notes ?? '', agent: r.source === 'agent' ? (r.agent ?? 'agent') : undefined, checked: r.source !== 'agent' || !!r.checked })));
  /** The I2C buses the parts are on, and the ones with pull-ups said already. */
  // svelte-ignore state_referenced_locally
  const busNos = [...new Set([...view.parts.filter((p) => p.bus === 'i2c').map((p) => p.bus_no ?? 1), ...view.pullups.map((p) => p.bus_no)])].sort((a, b) => a - b);
  // svelte-ignore state_referenced_locally
  let buses = $state<Record<number, { rail: string; ports: Port[] }>>(Object.fromEntries(busNos.map((n) => [n, {
    rail: view.pullups.find((p) => p.bus_no === n && p.port == null)?.rail ?? '',
    ports: view.pullups.filter((p) => p.bus_no === n && p.port != null).map((p) => ({ port: p.port!, rail: p.rail })),
  }])));
  let busy = $state(false);
  let error = $state('');
  $effect(() => library.ensure());

  const boardRails = $derived(board?.rails.filter((r) => r.where === 'board') ?? []);
  const powerParts = $derived(library.list.filter((c) => c.body.category === 'power' && c.body.converter));
  const railNames = $derived([...boardRails.map((r) => r.name), ...rows.map((r) => r.name.trim()).filter(Boolean)]);
  const span = (lo: number | null, hi: number | null) => (hi == null ? 'unknown' : lo == null ? `up to ${volts(hi)}` : lo === hi ? volts(hi) : `${volts(lo, false)}–${volts(hi)}`);
  /** The ports parts sit on, for "+ a port with its own pull-ups". */
  const usedPorts = (n: number) => [...new Set(view.parts.filter((p) => p.bus === 'i2c' && (p.bus_no ?? 1) === n && p.port != null).map((p) => p.port!))].sort((a, b) => a - b);
  const touch = () => (dirty = true);
  /** What a power part puts out, short: "1.8 V, 3.3 V", "17 outputs 0.7–3.45 V", "adjustable 1.2–5.5 V". */
  function outs(c: Converter): string {
    const o = c.outputs_mv ?? [];
    if (o.length <= 4) return outputsText(c);
    return [`${o.length} outputs ${volts(o[0], false)}–${volts(o[o.length - 1])}`, c.adjustable ? 'adjustable' : ''].filter(Boolean).join(' · ');
  }

  function setPart(r: Row, name: string) {
    r.part = name;
    const c = library.get(name)?.body.converter;
    if (c && !c.adjustable && c.outputs_mv?.length === 1) r.mv = vField(c.outputs_mv[0]);
    touch();
  }
  function addPort(n: number) {
    const b = buses[n];
    const taken = new Set(b.ports.map((p) => p.port));
    const port = [...usedPorts(n), 0, 1, 2, 3, 4, 5, 6, 7].find((p) => !taken.has(p));
    if (port != null) b.ports.push({ port, rail: '' });
    touch();
  }

  async function save() {
    const out: DesignRail[] = [];
    for (const r of rows) {
      if (!r.name.trim()) return void (error = 'Every rail needs a name (1V8, VDD_SENS)');
      if (!r.from) return void (error = `${r.name}: the rail it's made from`);
      const mv = parseV(r.mv);
      if (Number.isNaN(mv)) return void (error = `${r.name}: a voltage in volts, e.g. 1.8`);
      out.push({ ...(r.id ? { id: r.id } : {}), name: r.name.trim(), from: r.from, ...(r.part ? { part: r.part } : {}),
        ...(mv != null ? { mv } : {}), notes: r.notes.trim(), checked: r.checked });
    }
    const ups: PullUp[] = [];
    for (const [n, b] of Object.entries(buses)) {
      if (b.rail) ups.push({ bus_no: Number(n), rail: b.rail });
      for (const p of b.ports) if (p.rail) ups.push({ bus_no: Number(n), port: p.port, rail: p.rail });
    }
    busy = true;
    error = '';
    try {
      const v = await api.setPowerDesign(rev.id, { rails: out, pullups: ups });
      dirty = false;
      onsaved(v);
    } catch (e) {
      error = (e as Error).message;
    } finally {
      busy = false;
    }
  }
</script>

<div class="ed">
  <p class="muted small">The rails your PCB makes from the board's (an LDO making 1V8 from 3V3), and where each I2C bus is pulled up. Which rail each part is on goes in the Sensors editor.</p>
  <h3>Rails</h3>
  <div class="s-tablewrap">
    <table class="s-table rails">
      <thead><tr><th>Name</th><th>Made from</th><th>Power part (sensor library)</th><th>Voltage (V)</th><th>Notes</th><th></th></tr></thead>
      <tbody>
        {#each boardRails as b (b.name)}
          <tr class="board"><td><b>{b.name}</b></td><td colspan="2">{b.kind === 'input' ? 'power input' : b.what} · the {board?.name}'s</td><td class="mono">{span(b.lo, b.hi)}</td><td colspan="2" class="faint">from the controller library</td></tr>
        {/each}
        {#each rows as r, i (i)}
          {@const conv = library.get(r.part)?.body.converter}
          <tr>
            <td><input class="input sm name" bind:value={r.name} maxlength="24" placeholder="1V8" oninput={touch} aria-label="Rail name" />
              {#if r.agent}<span class="tag warn">by {r.agent}{r.checked ? '' : ', not checked'}</span>{/if}</td>
            <td><select class="input sm" bind:value={r.from} onchange={touch} aria-label="Made from">
              <option value="" disabled>pick a rail</option>
              {#each railNames.filter((x) => x !== r.name.trim()) as x (x)}<option value={x}>{x}</option>{/each}
              {#if r.from && !railNames.includes(r.from)}<option value={r.from}>{r.from} (not a rail here)</option>{/if}
            </select></td>
            <td><select class="input sm" value={r.part} onchange={(e) => setPart(r, (e.target as HTMLSelectElement).value)} aria-label="Power part">
              <option value="">typed, no part</option>
              {#each powerParts as c (c.id)}<option value={c.name}>{c.name}{c.body.kind ? ` · ${c.body.kind}` : ''}</option>{/each}
              {#if r.part && !library.get(r.part)}<option value={r.part}>{r.part} (not in the library)</option>{/if}
            </select>{#if conv}<span class="sub">{outs(conv)} · in {volts(conv.input.min_mv, false)}–{volts(conv.input.max_mv)}</span>{/if}</td>
            <td><input class="input sm mono v" bind:value={r.mv} placeholder="1.8" oninput={touch} aria-label="Voltage" /></td>
            <td><input class="input sm" bind:value={r.notes} maxlength="300" oninput={touch} aria-label="Notes" /></td>
            <td class="end">
              {#if r.agent && !r.checked}<label class="tick"><input type="checkbox" bind:checked={r.checked} onchange={touch} /> checked</label>{/if}
              <button class="btn small ghost" type="button" aria-label="Remove" onclick={() => { rows.splice(i, 1); touch(); }}>×</button>
            </td>
          </tr>
        {/each}
      </tbody>
    </table>
  </div>
  <div><button class="btn small" type="button" onclick={() => { rows.push({ name: '', from: board?.io ?? '', part: '', mv: '', notes: '', checked: true }); touch(); }}>+ Add a rail</button></div>

  <h3>I2C pull-ups</h3>
  {#if !busNos.length}
    <p class="small faint">No I2C parts on {rev.name} yet.</p>
  {/if}
  {#each busNos as nb (nb)}
    {@const b = buses[nb]}
    <div class="bus">
      <label class="pl"><span>Bus {nb} pulled up to</span>
        <select class="input sm" bind:value={b.rail} onchange={touch} aria-label="Bus {nb} pull-up rail">
          <option value="">not set (taken as {board?.io ?? "the controller's 3V3"})</option>
          {#each railNames as x (x)}<option value={x}>{x}</option>{/each}
          {#if b.rail && !railNames.includes(b.rail)}<option value={b.rail}>{b.rail} (not a rail here)</option>{/if}
        </select>
      </label>
      {#each b.ports as p, j (j)}
        <div class="port">
          <select class="input sm" bind:value={p.port} onchange={touch} aria-label="Switch port">
            {#each [0, 1, 2, 3, 4, 5, 6, 7] as x (x)}<option value={x} disabled={x !== p.port && b.ports.some((o) => o.port === x)}>port {x}</option>{/each}
          </select>
          <span>its own pull-ups on</span>
          <select class="input sm" bind:value={p.rail} onchange={touch} aria-label="Port {p.port} pull-up rail">
            <option value="" disabled>pick a rail</option>
            {#each railNames as x (x)}<option value={x}>{x}</option>{/each}
          </select>
          <button class="btn small ghost" type="button" aria-label="Remove" onclick={() => { b.ports.splice(j, 1); touch(); }}>×</button>
        </div>
      {/each}
      {#if b.ports.length < 8}<div><button class="btn small ghost" type="button" onclick={() => addPort(nb)}>+ a port with its own pull-ups</button></div>{/if}
    </div>
  {/each}

  <div class="s-foot">
    <span class="spacer"></span>
    {#if error}<span class="error">{error}</span>{/if}
    {#if dirty}<button class="btn small primary" type="button" disabled={busy} onclick={save}>Save</button>{/if}
  </div>
</div>

<style>
  .ed { padding: 12px 16px; display: flex; flex-direction: column; gap: 10px; min-width: 0; }
  .ed p { margin: 0; }
  .small { font-size: var(--fs-small); }
  h3 { margin: 6px 0 0; font-size: var(--fs-body); font-weight: 600; }
  .rails { min-width: 820px; }
  .rails td { vertical-align: middle; }
  tr.board td { color: var(--muted); background: var(--raised); }
  .sm { min-height: 30px; padding: 0 8px; font-size: var(--fs-body); width: auto; max-width: 100%; }
  .name { width: 100px; }
  .v { width: 70px; }
  .sub { display: block; font-size: var(--fs-caption); color: var(--muted); }
  .end { white-space: nowrap; }
  .tick { font-size: var(--fs-small); margin-right: 6px; }
  .tag { font-size: var(--fs-caption); padding: 0 6px; border-radius: var(--r-pill); margin-left: 6px; white-space: nowrap; }
  .tag.warn { background: var(--warn-bg); color: var(--warn); }
  .bus { display: flex; flex-direction: column; gap: 6px; }
  .pl, .port { display: flex; flex-wrap: wrap; gap: 6px 8px; align-items: center; font-size: var(--fs-body); }
  .port { padding-left: 16px; }
  .faint { color: var(--faint); }
  .s-foot { padding: 0; }
</style>
