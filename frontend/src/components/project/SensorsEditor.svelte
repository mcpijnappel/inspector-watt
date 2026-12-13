<script lang="ts">
  // The revision's parts list, its editor (SensorsPanel's Edit and Add sensor open it): each part's role, what fills it (a chip
  // from the sensor library, or a plain part such as a soil probe), its name on the board and where it sits. Against
  // the revision before: replaced, moved, added, and what's gone. Two chips at one I2C address are a clash. The Bus
  // panel names what it decodes from this list. Once the pin map has a second I2C bus, an I2C part says which bus
  // it's on (a Bus column; until then every part is on bus 1 and nothing asks).
  // Voltages (#102): Supply says which rail a part's VDD is on (and a chip with its own I/O supply its VDDIO; a level
  // shifter its bus side and parts side); a level shifter sits on I2C without an address, and parts can sit behind it
  // (Where); a part on a breakout gets the breakout's own ranges (the row under it). The Power panel checks them.
  import { api, type Breakout, type PowerView, type Revision, type Sensor } from '../../lib/api';
  import { bus } from '../../lib/bus.svelte';
  import { library, onBus } from '../../lib/chips.svelte';
  import { hex } from '../../lib/projects';
  import { parseV, vField, volts } from '../../lib/volts';

  type Props = { rev: Revision; add: boolean; dirty: boolean; onsaved: () => void };
  /** add: opened with Add sensor, so with a new empty row. */
  let { rev, add, dirty = $bindable(), onsaved }: Props = $props();

  // the library's "measures" tags, plus what non-sensors are for
  const ROLES = ['temperature', 'humidity', 'pressure', 'gas', 'co2', 'light', 'spectral', 'uv', 'infrared', 'acceleration', 'rotation',
    'magnetic', 'distance', 'current', 'voltage', 'power', 'battery', 'analog', 'switch', 'memory', 'clock', 'display', 'soil moisture', 'button'];
  /** m: I2C main bus, 0-7: a switch port, b:<id>: behind that level shifter. */
  type Where = string;
  type Br = { on: boolean; open: boolean; vinMin: string; vinMax: string; pins: string; high: string };
  type Row = { id?: string; role: string; name: string; chip: string; where: Where; addr: string; bus: number; switch?: boolean; notes: string;
    rail: string; ioRail: string; br: Br };
  const PLACES: { id: Where; label: string }[] = [
    { id: 'm', label: 'I2C main bus' }, ...[0, 1, 2, 3, 4, 5, 6, 7].map((p) => ({ id: String(p), label: `I2C switch port ${p}` })),
  ];
  const isI2c = (w: Where) => w !== 'spi' && w !== 'none';

  // svelte-ignore state_referenced_locally
  let rows = $state<Row[]>(add ? [...toRows(rev.sensors), empty()] : toRows(rev.sensors));
  let busy = $state(false);
  let error = $state('');
  /** The pin map's I2C bus numbers (bus 1 when a use has none). */
  const i2cBuses = $derived([...new Set((rev.pins?.uses ?? []).filter((u) => u.kind === 'i2c_sda' || u.kind === 'i2c_scl').map((u) => u.bus_no ?? 1))].sort((a, b) => a - b));
  /** Ask for the bus once the map has two, or a part is on another bus already. */
  const askBus = $derived(i2cBuses.length > 1 || rows.some((r) => r.bus !== 1));
  const busChoices = (r: Row) => [...new Set([1, ...i2cBuses, r.bus])].sort((a, b) => a - b);
  $effect(() => library.ensure());
  $effect(() => bus.watch());
  /** The rails the parts can be on, and what each place is pulled up to (the Power panel's view). */
  let power = $state<PowerView | null>(null);
  $effect(() => {
    api.powerDesign(rev.id).then((v) => (power = v)).catch(() => (power = null));
  });
  const pboard = $derived(power?.boards.find((b) => b.kind !== 'generic') ?? null);
  const rails = $derived(pboard?.rails ?? []);
  const railV = (name: string) => {
    const r = rails.find((x) => x.name === name);
    return !r || r.hi == null ? '' : r.lo == null || r.lo === r.hi ? volts(r.hi) : `${volts(r.lo, false)}–${volts(r.hi)}`;
  };
  /** The voltage a place is pulled up to: "3.3 V", or "" when not known. */
  function placeV(w: Where, busNo: number): string {
    if (!pboard) return '';
    const ups = power?.pullups ?? [];
    const own = w !== 'm' ? ups.find((p) => p.bus_no === busNo && p.port === Number(w)) : undefined;
    const name = own?.rail ?? ups.find((p) => p.bus_no === busNo && p.port == null)?.rail ?? pboard.io ?? '';
    return railV(name);
  }
  const isShifter = (chip: string) => library.get(chip)?.body.category === 'shifter';
  const hasIo = (chip: string) => !!library.get(chip)?.body.voltage?.io_supply || isShifter(chip);
  /** Where a part can sit: the I2C places (with what they're pulled up to), behind a saved level shifter, SPI, no bus. */
  function places(r: Row): { id: Where; label: string }[] {
    const shifters = rows.filter((x) => x !== r && x.id && isShifter(x.chip) && isI2c(x.where) && !x.where.startsWith('b:'));
    return [...PLACES.map((p) => ({ ...p, label: placeV(p.id, r.bus) ? `${p.label} · ${placeV(p.id, r.bus)}` : p.label })),
      ...(isShifter(r.chip) ? [] : shifters.map((x) => ({ id: `b:${x.id}`, label: `behind ${x.name || x.chip} (parts side${x.ioRail ? ` · ${railV(x.ioRail) || x.ioRail}` : ''})` }))),
      { id: 'spi', label: 'SPI (chip select)' }, { id: 'none', label: 'no bus' }];
  }
  function noBr(): Br {
    return { on: false, open: false, vinMin: '', vinMax: '', pins: '', high: '' };
  }

  function empty(): Row {
    return { role: '', name: '', chip: '', where: 'm', addr: '', bus: 1, notes: '', rail: '', ioRail: '', br: noBr() };
  }
  function toRows(list: Sensor[]): Row[] {
    return list.map((s) => ({
      id: s.id, role: s.role, name: s.name, chip: s.chip ?? '', notes: s.notes ?? '', switch: s.switch,
      where: s.bus === 'i2c' ? (s.behind ? `b:${s.behind}` : s.port == null ? 'm' : String(s.port)) : s.bus === 'spi' ? 'spi' : 'none',
      addr: s.address != null ? hex(s.address) : '', bus: s.bus_no ?? 1, rail: s.rail ?? '', ioRail: s.io_rail ?? '',
      br: s.breakout ? { on: true, open: false, vinMin: vField(s.breakout.vin?.min_mv), vinMax: vField(s.breakout.vin?.max_mv),
        pins: vField(s.breakout.pins_max_mv), high: vField(s.breakout.high_from_mv) } : noBr(),
    }));
  }
  function breakout(r: Row): Breakout | string | undefined {
    if (!r.br.on) return undefined;
    const lo = parseV(r.br.vinMin), hi = parseV(r.br.vinMax), pins = parseV(r.br.pins), high = parseV(r.br.high);
    const who = r.name || r.chip || 'A part';
    if ([lo, hi, pins, high].some((x) => Number.isNaN(x))) return `${who}'s breakout: voltages in volts, e.g. 3.3`;
    if ((lo == null) !== (hi == null)) return `${who}'s breakout: VIN needs its lowest and highest voltage`;
    return { ...(lo != null && hi != null ? { vin: { min_mv: lo, max_mv: hi } } : {}), ...(pins != null ? { pins_max_mv: pins } : {}),
      ...(high != null ? { high_from_mv: high } : {}) };
  }
  function parseAddr(t: string): number | null {
    const v = t.trim().toLowerCase();
    const n = v.startsWith('0x') ? parseInt(v.slice(2), 16) : /^\d+$/.test(v) ? parseInt(v, 10) : NaN;
    return Number.isInteger(n) && n >= 0x03 && n <= 0x77 ? n : null;
  }
  const status = (id?: string) => rev.sensors.find((s) => s.id === id);
  const clashIds = $derived(new Set(rev.clashes.flatMap((c) => c.ids)));

  function setChip(r: Row, name: string) {
    r.chip = name;
    const c = library.get(name);
    if (c) {
      if (!r.role || ROLES.includes(r.role) || r.role.includes(',')) r.role = (c.body.tags ?? []).join(', ') || (c.body.category ?? '');
      const i2c = onBus(c, 'i2c');
      if (i2c && (r.where === 'none' || r.where === 'spi') && !onBus(c, 'spi')) r.where = 'm';
      if (!i2c && onBus(c, 'spi')) r.where = 'spi';
      if (!c.body.buses?.length) r.where = c.body.category === 'shifter' ? (isI2c(r.where) && !r.where.startsWith('b:') ? r.where : 'm') : 'none'; // a regulator: no bus; a level shifter: on I2C without an address
      if (isI2c(r.where) && parseAddr(r.addr) == null && i2c?.addresses?.[0] != null) r.addr = hex(i2c.addresses[0]);
    }
    dirty = true;
  }
  const chipChoices = (r: Row) => {
    const a = parseAddr(r.addr);
    const fit = r.where === 'spi' ? library.spi : r.where === 'none' || a == null ? [] : library.at(a);
    if (r.where !== 'none' && r.where !== 'spi' && a == null) fit.push(...library.list.filter((c) => c.body.category === 'shifter'));
    return { fit, rest: library.list.filter((c) => !fit.includes(c)) };
  };

  async function save() {
    const out: Sensor[] = [];
    for (const r of rows) {
      const i2c = isI2c(r.where);
      const shifter = isShifter(r.chip);
      const a = i2c && !shifter ? parseAddr(r.addr) : null;
      if (i2c && !shifter && a == null) return void (error = `${r.name || r.chip || 'A part'}: ${r.addr || '(empty)'} is not an I2C address (0x03 to 0x77)`);
      const behind = r.where.startsWith('b:') ? r.where.slice(2) : undefined;
      const sh = behind ? rows.find((x) => x.id === behind) : undefined;
      const busNo = sh ? sh.bus : r.bus;
      const br = breakout(r);
      if (typeof br === 'string') return void (error = br);
      out.push({
        ...(r.id ? { id: r.id } : {}), role: r.role.trim(), name: r.name.trim(), ...(r.chip ? { chip: r.chip } : {}), notes: r.notes,
        bus: i2c ? 'i2c' : r.where === 'spi' ? 'spi' : 'none',
        ...(i2c ? { ...(a != null ? { address: a } : {}), ...(behind ? { behind } : r.where !== 'm' ? { port: Number(r.where) } : {}),
          ...(r.switch != null && !shifter ? { switch: r.switch } : {}), ...(busNo !== 1 ? { bus_no: busNo } : {}) } : {}),
        ...(r.rail ? { rail: r.rail } : {}), ...(r.ioRail && hasIo(r.chip) ? { io_rail: r.ioRail } : {}), ...(br ? { breakout: br } : {}),
      });
    }
    busy = true;
    error = '';
    try {
      await api.setSensors(rev.id, out);
      dirty = false;
      onsaved();
    } catch (e) {
      error = (e as Error).message;
    } finally {
      busy = false;
    }
  }
</script>

<p class="muted small intro">The parts on {rev.name}: pick a chip from the sensor library, or add a plain part (a soil probe, a button).{#if bus.analyzer}{' '}The Bus panel names what it decodes from this list, and the table shows which parts answered.{/if}{#if rev.before}{' '}Compared with {rev.before}.{/if}</p>
<div>
  <div class="s-tablewrap">
    <table class="s-table parts">
      <thead><tr><th>Role</th><th>Part (sensor library)</th><th>Name on the board</th><th>Where</th>{#if askBus}<th>Bus</th>{/if}<th>Address</th><th>Supply</th>{#if rev.before}<th>Since {rev.before}</th>{/if}<th>Notes</th><th></th></tr></thead>
      <tbody>
        {#each rows as r, i (i)}
          {@const ch = chipChoices(r)}
          {@const t = library.get(r.chip)}
          {@const st = status(r.id)}
          <tr class:clash={r.id && clashIds.has(r.id)}>
            <td><input class="input sm role" list="roles" bind:value={r.role} oninput={() => (dirty = true)} placeholder="temperature" aria-label="Role" /></td>
            <td>
              <select class="input sm" value={r.chip} onchange={(e) => setChip(r, (e.target as HTMLSelectElement).value)} aria-label="Part">
                <option value="">plain part</option>
                {#if ch.fit.length}<optgroup label={r.where === 'spi' ? 'SPI chips' : 'Answers at this address'}>{#each ch.fit as c (c.id)}<option value={c.name}>{c.name}</option>{/each}</optgroup>{/if}
                <optgroup label="All chips">{#each ch.rest as c (c.id)}<option value={c.name}>{c.name}</option>{/each}</optgroup>
                {#if r.chip && !t}<option value={r.chip}>{r.chip} (not in the library)</option>{/if}
              </select>
              {#if t && !t.checked}<span class="tag warn" title="This table isn't checked yet">not checked</span>{/if}
            </td>
            <td><input class="input sm" bind:value={r.name} placeholder={r.chip || 'name'} maxlength="40" oninput={() => (dirty = true)} aria-label="Name" /></td>
            <td><select class="input sm" bind:value={r.where} onchange={() => (dirty = true)} aria-label="Where">
              {#each places(r) as w (w.id)}<option value={w.id}>{w.label}</option>{/each}
              {#if r.where.startsWith('b:') && !places(r).some((w) => w.id === r.where)}<option value={r.where}>behind a level shifter that's gone</option>{/if}
            </select></td>
            {#if askBus}
              <td>{#if !isI2c(r.where) || r.where.startsWith('b:')}<span class="faint">–</span>{:else}<select class="input sm mono bus" value={r.bus} onchange={(e) => { r.bus = Number((e.target as HTMLSelectElement).value); dirty = true; }} aria-label="I2C bus">
                {#each busChoices(r) as n (n)}<option value={n}>bus {n}</option>{/each}
              </select>{/if}</td>
            {/if}
            <td>{#if !isI2c(r.where) || isShifter(r.chip)}<span class="faint">–</span>{:else}<input class="input sm mono addr" bind:value={r.addr} oninput={() => (dirty = true)} aria-label="Address" />{/if}</td>
            <td><div class="sup">
              {#if r.chip || r.rail}
                <select class="input sm" bind:value={r.rail} onchange={() => (dirty = true)} aria-label={isShifter(r.chip) ? 'Bus side on' : 'Supply (VDD) on'}>
                  <option value="">{isShifter(r.chip) ? 'bus side: ' : hasIo(r.chip) ? 'VDD: ' : ''}not set{pboard?.io ? ` (${pboard.io})` : ''}</option>
                  {#each rails as x (x.name)}<option value={x.name}>{isShifter(r.chip) ? 'bus side: ' : hasIo(r.chip) ? 'VDD: ' : ''}{x.name} · {railV(x.name)}</option>{/each}
                  {#if r.rail && !rails.some((x) => x.name === r.rail)}<option value={r.rail}>{r.rail} (not a rail here)</option>{/if}
                </select>
                {#if hasIo(r.chip)}
                  <select class="input sm" bind:value={r.ioRail} onchange={() => (dirty = true)} aria-label={isShifter(r.chip) ? 'Parts side on' : 'I/O supply (VDDIO) on'}>
                    <option value="">{isShifter(r.chip) ? 'parts side: not set' : 'VDDIO: same as VDD'}</option>
                    {#each rails as x (x.name)}<option value={x.name}>{isShifter(r.chip) ? 'parts side' : 'VDDIO'}: {x.name} · {railV(x.name)}</option>{/each}
                    {#if r.ioRail && !rails.some((x) => x.name === r.ioRail)}<option value={r.ioRail}>{r.ioRail} (not a rail here)</option>{/if}
                  </select>
                {/if}
                {#if r.chip && !isShifter(r.chip) && library.get(r.chip)?.body.category !== 'power'}
                  <button class="btn small ghost" type="button" aria-expanded={r.br.open} onclick={() => { r.br.open = !r.br.open; if (r.br.open && !r.br.on) { r.br.on = true; dirty = true; } }}>{r.br.on ? 'on a breakout' : 'breakout…'}</button>
                {/if}
              {:else}<span class="faint">–</span>{/if}
            </div></td>
            {#if rev.before}
              <td class="st">{#if !r.id || dirty && !st}<span class="faint">–</span>{:else if st?.status === 'replaced'}<span class="chg">replaced {st.was}</span>{:else if st?.status === 'moved'}<span class="chg">moved from {st.was}</span>{:else if st?.status === 'added'}<span class="add">added</span>{:else if st}<span class="faint">same</span>{/if}</td>
            {/if}
            <td><input class="input sm" bind:value={r.notes} maxlength="300" oninput={() => (dirty = true)} aria-label="Notes" /></td>
            <td><button class="btn small ghost" type="button" aria-label="Remove" onclick={() => { rows.splice(i, 1); dirty = true; }}>×</button></td>
          </tr>
          {#if r.br.on && r.br.open}
            <tr class="br"><td colspan={(askBus ? 10 : 9) + (rev.before ? 1 : 0)}>
              <div class="brf">
                <span>{r.name || r.chip} on a breakout: its own ranges replace the chip's.</span>
                <label>VIN <input class="input sm mono v" bind:value={r.br.vinMin} placeholder="3.0" oninput={() => (dirty = true)} aria-label="VIN lowest" />–<input class="input sm mono v" bind:value={r.br.vinMax} placeholder="5.5" oninput={() => (dirty = true)} aria-label="VIN highest" /> V</label>
                <label>I2C pins take up to <input class="input sm mono v" bind:value={r.br.pins} placeholder="5.5" oninput={() => (dirty = true)} aria-label="Pins take up to" /> V</label>
                <label>read high from <input class="input sm mono v" bind:value={r.br.high} placeholder="2.0" oninput={() => (dirty = true)} aria-label="Read high from" /> V</label>
                <span class="faint">Empty: not known (then not checked).</span>
                <button class="btn small ghost" type="button" onclick={() => { r.br = noBr(); dirty = true; }}>Not on a breakout</button>
              </div>
            </td></tr>
          {/if}
        {:else}
          <tr><td colspan={askBus ? 10 : 9} class="s-empty">No parts yet. Add the sensors and chips on this revision, or let an agent do it from the schematic.</td></tr>
        {/each}
        {#each rev.removed as g (g.label + g.place)}
          <tr class="gone"><td>{g.role || '–'}</td><td colspan={askBus ? 6 : 5}><s>{g.label}</s> <span class="faint">{g.place}</span></td><td><span class="faint">removed in {rev.name}</span></td><td colspan="2"></td></tr>
        {/each}
      </tbody>
    </table>
  </div>
  <datalist id="roles">{#each ROLES as r (r)}<option value={r}></option>{/each}</datalist>
  <div class="s-foot">
    <button class="btn small" type="button" onclick={() => { rows.push(empty()); dirty = true; }}>Add part</button>
    <span class="spacer"></span>
    {#if error}<span class="error">{error}</span>{/if}
    {#if dirty}
      <button class="btn small ghost" type="button" onclick={() => { rows = toRows(rev.sensors); dirty = false; error = ''; }}>Undo</button>
      <button class="btn small primary" type="button" disabled={busy} onclick={save}>Save parts</button>
    {/if}
  </div>
</div>
<p class="small faint note">The role is what the part is there for: a part with the same role in the next revision shows as replaced. Supply is the rail a part is on (the Power panel checks it; your PCB's own rails are added there). Agents can fill this list too (MCP <span class="mono">set_project_sensors</span>, with library edits allowed in Settings → Agents).</p>

<style>
  .intro, .note { padding: 10px 16px; }
  .parts { min-width: 1500px; }
  /* Supply: VDD and VDDIO side by side, the breakout button after them */
  .sup { display: flex; gap: 4px; align-items: center; }
  .sup select { width: 170px; }
  tr.br td { background: var(--raised); }
  .brf { display: flex; flex-wrap: wrap; gap: 6px 14px; align-items: center; font-size: var(--fs-small); }
  .brf label { display: inline-flex; gap: 4px; align-items: center; white-space: nowrap; }
  .brf .v { width: 64px; }
  .parts td { vertical-align: middle; }
  .sm { min-height: 30px; padding: 0 8px; font-size: var(--fs-body); width: auto; max-width: 100%; }
  .role { width: 190px; }
  .addr { width: 72px; }
  .bus { width: 80px; }
  tr.clash td { background: var(--warn-bg); }
  tr.gone td { color: var(--faint); }
  .st { white-space: nowrap; font-size: var(--fs-small); }
  .chg { color: var(--accent); }
  .add { color: var(--ok); }
  .tag { font-size: var(--fs-caption); padding: 0 6px; border-radius: var(--r-pill); margin-left: 6px; }
  .tag.warn { background: var(--warn-bg); color: var(--warn); }
  .faint { color: var(--faint); }
</style>
