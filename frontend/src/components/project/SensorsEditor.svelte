<script lang="ts">
  // The revision's parts list, its editor (SensorsPanel's Edit and Add sensor open it): each part's role, what fills it (a chip
  // from the sensor library, or a plain part such as a soil probe), its name on the board and where it sits. Against
  // the revision before: replaced, moved, added, and what's gone. Two chips at one I2C address are a clash. The Bus
  // panel names what it decodes from this list. Once the pin map has a second I2C bus, an I2C part says which bus
  // it's on (a Bus column; until then every part is on bus 1 and nothing asks).
  import { api, type Revision, type Sensor } from '../../lib/api';
  import { bus } from '../../lib/bus.svelte';
  import { library, onBus } from '../../lib/chips.svelte';
  import { hex } from '../../lib/projects';

  type Props = { rev: Revision; add: boolean; dirty: boolean; onsaved: () => void };
  /** add: opened with Add sensor, so with a new empty row. */
  let { rev, add, dirty = $bindable(), onsaved }: Props = $props();

  // the library's "measures" tags, plus what non-sensors are for
  const ROLES = ['temperature', 'humidity', 'pressure', 'gas', 'co2', 'light', 'spectral', 'uv', 'infrared', 'acceleration', 'rotation',
    'magnetic', 'distance', 'current', 'voltage', 'power', 'battery', 'analog', 'switch', 'memory', 'clock', 'display', 'soil moisture', 'button'];
  type Where = 'm' | '0' | '1' | '2' | '3' | '4' | '5' | '6' | '7' | 'spi' | 'none';
  type Row = { id?: string; role: string; name: string; chip: string; where: Where; addr: string; bus: number; switch?: boolean; notes: string };
  const WHERE: { id: Where; label: string }[] = [
    { id: 'm', label: 'I2C main bus' }, ...[0, 1, 2, 3, 4, 5, 6, 7].map((p) => ({ id: String(p) as Where, label: `I2C switch port ${p}` })),
    { id: 'spi', label: 'SPI (chip select)' }, { id: 'none', label: 'no bus' },
  ];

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

  function empty(): Row {
    return { role: '', name: '', chip: '', where: 'm', addr: '', bus: 1, notes: '' };
  }
  function toRows(list: Sensor[]): Row[] {
    return list.map((s) => ({
      id: s.id, role: s.role, name: s.name, chip: s.chip ?? '', notes: s.notes ?? '', switch: s.switch,
      where: s.bus === 'i2c' ? (s.port == null ? 'm' : (String(s.port) as Where)) : s.bus === 'spi' ? 'spi' : 'none',
      addr: s.address != null ? hex(s.address) : '', bus: s.bus_no ?? 1,
    }));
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
      if (!c.body.buses?.length) r.where = 'none'; // a regulator or level shifter: not on a bus itself
      if (r.where !== 'none' && r.where !== 'spi' && parseAddr(r.addr) == null && i2c?.addresses?.[0] != null) r.addr = hex(i2c.addresses[0]);
    }
    dirty = true;
  }
  const chipChoices = (r: Row) => {
    const a = parseAddr(r.addr);
    const fit = r.where === 'spi' ? library.spi : r.where === 'none' || a == null ? [] : library.at(a);
    return { fit, rest: library.list.filter((c) => !fit.includes(c)) };
  };

  async function save() {
    const out: Sensor[] = [];
    for (const r of rows) {
      const i2c = r.where !== 'spi' && r.where !== 'none';
      const a = i2c ? parseAddr(r.addr) : null;
      if (i2c && a == null) return void (error = `${r.name || r.chip || 'A part'}: ${r.addr || '(empty)'} is not an I2C address (0x03 to 0x77)`);
      out.push({
        ...(r.id ? { id: r.id } : {}), role: r.role.trim(), name: r.name.trim(), ...(r.chip ? { chip: r.chip } : {}), notes: r.notes,
        bus: i2c ? 'i2c' : r.where === 'spi' ? 'spi' : 'none',
        ...(i2c ? { address: a!, ...(r.where !== 'm' ? { port: Number(r.where) } : {}), ...(r.switch != null ? { switch: r.switch } : {}), ...(r.bus !== 1 ? { bus_no: r.bus } : {}) } : {}),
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
      <thead><tr><th>Role</th><th>Part (sensor library)</th><th>Name on the board</th><th>Where</th>{#if askBus}<th>Bus</th>{/if}<th>Address</th>{#if rev.before}<th>Since {rev.before}</th>{/if}<th>Notes</th><th></th></tr></thead>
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
              {#each WHERE as w (w.id)}<option value={w.id}>{w.label}</option>{/each}
            </select></td>
            {#if askBus}
              <td>{#if r.where === 'spi' || r.where === 'none'}<span class="faint">–</span>{:else}<select class="input sm mono bus" value={r.bus} onchange={(e) => { r.bus = Number((e.target as HTMLSelectElement).value); dirty = true; }} aria-label="I2C bus">
                {#each busChoices(r) as n (n)}<option value={n}>bus {n}</option>{/each}
              </select>{/if}</td>
            {/if}
            <td>{#if r.where === 'spi' || r.where === 'none'}<span class="faint">–</span>{:else}<input class="input sm mono addr" bind:value={r.addr} oninput={() => (dirty = true)} aria-label="Address" />{/if}</td>
            {#if rev.before}
              <td class="st">{#if !r.id || dirty && !st}<span class="faint">–</span>{:else if st?.status === 'replaced'}<span class="chg">replaced {st.was}</span>{:else if st?.status === 'moved'}<span class="chg">moved from {st.was}</span>{:else if st?.status === 'added'}<span class="add">added</span>{:else if st}<span class="faint">same</span>{/if}</td>
            {/if}
            <td><input class="input sm" bind:value={r.notes} maxlength="300" oninput={() => (dirty = true)} aria-label="Notes" /></td>
            <td><button class="btn small ghost" type="button" aria-label="Remove" onclick={() => { rows.splice(i, 1); dirty = true; }}>×</button></td>
          </tr>
        {:else}
          <tr><td colspan={askBus ? 9 : 8} class="s-empty">No parts yet. Add the sensors and chips on this revision, or let an agent do it from the schematic.</td></tr>
        {/each}
        {#each rev.removed as g (g.label + g.place)}
          <tr class="gone"><td>{g.role || '–'}</td><td colspan={askBus ? 5 : 4}><s>{g.label}</s> <span class="faint">{g.place}</span></td><td><span class="faint">removed in {rev.name}</span></td><td colspan="2"></td></tr>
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
<p class="small faint note">The role is what the part is there for: a part with the same role in the next revision shows as replaced. Agents can fill this list too (MCP <span class="mono">set_project_sensors</span>, with library edits allowed in Settings → Agents).</p>

<style>
  .intro, .note { padding: 10px 16px; }
  .parts { min-width: 940px; }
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
