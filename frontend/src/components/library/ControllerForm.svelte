<script lang="ts">
  // Add or edit a controller library entry, as a popup. A new dev board starts as a copy of one in the library ("Copy
  // from"); the form has its basics, the pins (each pin picks a GPIO of its MCU), power inputs, USB ports, flash and
  // onboard parts. MCUs and modules get their GPIO or pad table; an MCU also its features (peripherals: how many,
  // where they go) and per GPIO its options on a pick-a-few chip. Form | JSON switches to the raw entry, as agents
  // write it (MCP controller_save). A board's own pin layout (`layout`) has no form fields: it is kept as it is and
  // edited in JSON. So are an MCU's I/O voltages (`io`) and a board's 3V3 outputs (`rails`), used by the voltage checks.
  import { api, CTL_BUSES, CTL_CAN, CTL_DEFAULTS, CTL_FEATURE_KINDS, type Ctl, type CtlBody, type CtlBus, type CtlDefault, type CtlFeature, type CtlFeatureKind, type CtlGpio, type CtlLayout, type CtlSummary, type IoVoltage, type Rail } from '../../lib/api';
  import { CAN_NAMES, DEFAULT_NAMES, FEATURE_KIND_NAMES, KIND_NAMES, copyOf, fromJson, toJson } from '../../lib/controllers';

  let { id = null, start, json: asJson = false, copyFrom = false, list, chipLibrary = false, onclose, onsaved }: {
    id?: number | null; // null: a new entry
    start: CtlBody;
    json?: boolean;
    copyFrom?: boolean; // a new dev board: offer "Copy from" the library's boards
    list: CtlSummary[];
    chipLibrary?: boolean; // the chip library is there (a bus-decoding module): mention it for onboard chips
    onclose: () => void;
    onsaved: (c: Ctl) => void;
  } = $props();

  // the form works on strings where people type numbers (volts, I2C addresses), turned back on save
  type DPower = { name: string; pin: string; min: string; max: string; charger: boolean; notes: string };
  type DPart = { name: string; gpio: string; chip: string; bus: string; address: string; notes: string };
  type DGpio = { name: string; can: string; adc: string; options: string; notes: string };
  // a feature's pins: any / none / per-gpio, or "signals" written one per line as "SDA: GPIO6 GPIO22"
  type DFeature = { kind: string; name: string; count: string; where: string; signals: string; sleep: boolean; notes: string; source: string };
  type DPin = { pin: string; gpio: string; label: string; default: string[]; notes: string };
  type DUsb = { connector: string; kind: string; bridge: string; vbus: string; notes: string };
  type Draft = {
    kind: CtlBody['kind']; name: string; vendor: string; url: string; datasheet: string; datasheet_url: string; notes: string;
    family: string; flash_family: string; core: string; vmin: string; vmax: string; gpios: DGpio[]; features: DFeature[];
    based_on: string; memory: string; footprint: string; pins: DPin[]; power: DPower[]; usb: DUsb[]; board_flash: string; default_power: string; onboard: DPart[];
    layout: CtlLayout | null; // kept as it is (no form fields)
    io: IoVoltage | null; rails: Rail[]; // kept as they are (no form fields)
  };

  const v = (mv: number | null | undefined) => (mv == null ? '' : String(mv / 1000));
  function toDraft(b: CtlBody): Draft {
    return {
      kind: b.kind, name: b.name ?? '', vendor: b.vendor ?? '', url: b.url ?? '', datasheet: b.datasheet ?? '', datasheet_url: b.datasheet_url ?? '',
      notes: b.notes ?? '', family: b.family ?? '', flash_family: b.flash_family ?? '', core: b.core ?? '',
      vmin: v(b.voltage?.min_mv), vmax: v(b.voltage?.max_mv),
      gpios: (b.gpios ?? []).map((g) => ({ name: g.name, can: (g.can ?? []).join(' '), adc: g.adc ?? '', options: (g.options ?? []).join(', '), notes: g.notes ?? '' })),
      features: (b.features ?? []).map((f) => ({ kind: f.kind, name: f.name, count: f.count ?? '', where: typeof f.pins === 'string' ? f.pins : 'signals',
        signals: typeof f.pins === 'object' ? Object.entries(f.pins).map(([k, gs]) => `${k}: ${gs.join(' ')}`).join('\n') : '',
        sleep: !!f.sleep, notes: f.notes ?? '', source: f.source ?? '' })),
      based_on: b.based_on ?? '', memory: b.memory ?? '', footprint: b.footprint ?? '',
      pins: (b.pins ?? []).map((p) => ({ pin: p.pin, gpio: p.gpio ?? '', label: p.label ?? '', default: [...(p.default ?? [])], notes: p.notes ?? '' })),
      power: (b.power_inputs ?? []).map((p) => ({ name: p.name, pin: p.pin ?? '', min: v(p.min_mv), max: v(p.max_mv), charger: !!p.charger, notes: p.notes ?? '' })),
      usb: (b.usb ?? []).map((u) => ({ connector: u.connector, kind: u.kind ?? '', bridge: u.bridge ?? '', vbus: u.needs_vbus == null ? '' : u.needs_vbus ? 'yes' : 'no', notes: u.notes ?? '' })),
      board_flash: b.flash?.family ?? '', default_power: b.flash?.default_power ?? '',
      onboard: (b.onboard ?? []).map((o) => ({ name: o.name, gpio: (o.gpio ?? []).join(' '), chip: o.chip ?? '', bus: o.bus ?? '',
        address: o.address == null ? '' : `0x${o.address.toString(16).toUpperCase()}`, notes: o.notes ?? '' })),
      layout: b.layout ? (JSON.parse(JSON.stringify(b.layout)) as CtlLayout) : null,
      io: b.io ? (JSON.parse(JSON.stringify(b.io)) as IoVoltage) : null,
      rails: JSON.parse(JSON.stringify(b.rails ?? [])) as Rail[],
    };
  }

  function fromDraft(d: Draft): { body: CtlBody; errors: string[] } {
    const errors: string[] = [];
    const mv = (t: string, what: string): number | null => {
      if (!t.trim()) return null;
      const n = Number(t.replace(',', '.'));
      if (!Number.isFinite(n) || n <= 0 || n > 30) { errors.push(`${what}: a voltage in V, e.g. 3.3`); return null; }
      return Math.round(n * 1000);
    };
    if (!d.name.trim()) errors.push('A name is needed');
    const s = (x: string) => x.trim();
    const common = { kind: d.kind, name: s(d.name), vendor: s(d.vendor), url: s(d.url), datasheet: s(d.datasheet), datasheet_url: s(d.datasheet_url), notes: s(d.notes) };
    const lo = mv(d.vmin, 'Supply'), hi = mv(d.vmax, 'Supply');
    const voltage = lo != null && hi != null ? { min_mv: lo, max_mv: hi } : null;
    if ((lo == null) !== (hi == null)) errors.push('Supply: give both the lowest and the highest voltage, or neither');
    const pins = d.pins.filter((p) => s(p.pin)).map((p) => ({ pin: s(p.pin), gpio: s(p.gpio) || null, label: s(p.label), default: p.default as CtlDefault[], notes: s(p.notes) }));
    if (d.kind === 'mcu') {
      const gpios: CtlGpio[] = d.gpios.filter((g) => s(g.name)).map((g) => {
        const can = g.can.split(/[\s,]+/).filter(Boolean);
        const bad = can.filter((c) => !(CTL_CAN as readonly string[]).includes(c));
        if (bad.length) errors.push(`${g.name}: not a feature: ${bad.join(', ')} (use ${CTL_CAN.join(' ')})`);
        return { name: s(g.name), can: can.filter((c) => !bad.includes(c)) as CtlGpio['can'], adc: s(g.adc),
          options: g.options.split(',').map(s).filter(Boolean), notes: s(g.notes) };
      });
      if (!gpios.length) errors.push('An MCU needs its GPIOs');
      const names = new Set(gpios.map((g) => g.name));
      const features: CtlFeature[] = d.features.filter((f) => s(f.name)).map((f) => {
        let pins: CtlFeature['pins'] = f.where as 'any' | 'none' | 'per-gpio';
        if (f.where === 'signals') {
          const sig: Record<string, string[]> = {};
          for (const ln of f.signals.split('\n').map(s).filter(Boolean)) {
            const at = ln.lastIndexOf(':');
            const k = at > 0 ? s(ln.slice(0, at)) : '';
            const gs = at > 0 ? ln.slice(at + 1).split(/[\s,]+/).filter(Boolean) : [];
            if (!k || !gs.length) { errors.push(`${f.name}: write each signal as "SDA: GPIO6 GPIO22"`); continue; }
            const missing = gs.filter((g) => !names.has(g));
            if (missing.length) errors.push(`${f.name} ${k}: not a GPIO of this MCU: ${missing.join(', ')}`);
            sig[k] = gs;
          }
          if (!Object.keys(sig).length) errors.push(`${f.name}: give its signals and their GPIOs, or pick any GPIO, no pins or per pin`);
          pins = sig;
        }
        return { kind: f.kind as CtlFeatureKind, name: s(f.name), count: s(f.count), pins, sleep: f.sleep, notes: s(f.notes), source: s(f.source) };
      });
      return { body: { ...common, family: s(d.family), flash_family: (d.flash_family || null) as CtlBody['flash_family'], core: s(d.core), voltage, gpios, features, ...(d.io ? { io: d.io } : {}) }, errors };
    }
    if (!d.based_on) errors.push(d.kind === 'module' ? 'Pick its MCU' : 'Pick the module or MCU it is built on');
    if (d.kind === 'module') return { body: { ...common, based_on: d.based_on, voltage, memory: s(d.memory), pins }, errors };
    if (!pins.length) errors.push('A dev board needs its pins');
    const power_inputs = d.power.filter((p) => s(p.name)).map((p) => ({ name: s(p.name), pin: s(p.pin), min_mv: mv(p.min, p.name), max_mv: mv(p.max, p.name), charger: p.charger, notes: s(p.notes) }));
    const usb = d.usb.filter((u) => s(u.connector)).map((u) => ({ connector: s(u.connector), kind: u.kind as 'native' | 'bridge' | '', bridge: s(u.bridge),
      needs_vbus: u.vbus === 'yes' ? true : u.vbus === 'no' ? false : null, notes: s(u.notes) }));
    const onboard = d.onboard.filter((o) => s(o.name)).map((o) => {
      let address: number | null = null;
      if (s(o.address)) {
        address = /^0x/i.test(s(o.address)) ? parseInt(s(o.address), 16) : Number(s(o.address));
        if (!Number.isInteger(address) || address < 3 || address > 0x77) { errors.push(`${o.name}: an I2C address is 0x03 to 0x77`); address = null; }
      }
      return { name: s(o.name), gpio: o.gpio.split(/[\s,]+/).filter(Boolean), chip: s(o.chip), bus: o.bus as CtlBus | '', address, notes: s(o.notes) };
    });
    return { body: { ...common, based_on: d.based_on, footprint: s(d.footprint), ...(d.layout ? { layout: d.layout } : {}), pins, power_inputs, usb, ...(d.rails.length ? { rails: d.rails } : {}),
      flash: { family: (d.board_flash || null) as 'esp32' | 'rp2' | 'none' | null, default_power: (d.default_power || null) as 'ppk2' | 'usb' | null }, onboard }, errors };
  }

  // svelte-ignore state_referenced_locally
  let draft = $state<Draft>(toDraft(start));
  // svelte-ignore state_referenced_locally
  const initial = JSON.stringify(fromDraft(toDraft(start)).body);
  // svelte-ignore state_referenced_locally
  let mode = $state<'form' | 'json'>(asJson ? 'json' : 'form');
  // svelte-ignore state_referenced_locally
  let json = $state(asJson ? toJson(start) : '');
  let shownJson = '';
  let error = $state('');
  let errors = $state<string[]>([]);
  let busy = $state(false);
  let leaving = $state(false);
  let gpios = $state<CtlGpio[]>([]);
  // svelte-ignore state_referenced_locally
  let copySource = $state(copyFrom ? (list.find((c) => c.kind === 'board' && start.name.startsWith(c.name))?.name ?? '') : '');

  const parents = $derived(list.filter((c) => (draft.kind === 'module' ? c.kind === 'mcu' : draft.kind === 'board' ? c.kind !== 'board' : false)));
  const boards = $derived(list.filter((c) => c.kind === 'board'));
  // the footprints in the library: the pin drawing comes from the footprint's name
  const footprints = $derived([...new Set(boards.map((c) => c.footprint).filter(Boolean))].sort());
  // the MCU's GPIOs, for the pins' GPIO choices
  $effect(() => {
    const p = list.find((c) => c.name.toLowerCase() === draft.based_on.toLowerCase());
    if (!p || draft.kind === 'mcu') { gpios = []; return; }
    let stale = false;
    api.controller(p.id).then((r) => { if (!stale) gpios = (r.kind === 'mcu' ? r.body.gpios : r.gpios) ?? []; }).catch(() => {});
    return () => { stale = true; };
  });
  const gpioNames = $derived(new Set(gpios.map((g) => g.name)));
  const chipFlash = $derived(list.find((c) => c.name.toLowerCase() === draft.based_on.toLowerCase())?.mcu_flash_family ?? null);

  function current(): CtlBody | null {
    if (mode === 'json') {
      try {
        return fromJson(json);
      } catch (e) {
        error = (e as Error).message;
        return null;
      }
    }
    const r = fromDraft(draft);
    errors = r.errors;
    return r.errors.length ? null : r.body;
  }
  const dirty = () => {
    try {
      return JSON.stringify(mode === 'json' ? fromJson(json) : fromDraft(draft).body) !== initial;
    } catch {
      return true;
    }
  };

  function setMode(m: 'form' | 'json') {
    if (m === mode) return;
    error = '';
    if (m === 'json') {
      json = toJson(fromDraft(draft).body);
      shownJson = json;
      errors = [];
    } else if (json !== shownJson) {
      try {
        draft = toDraft(fromJson(json));
      } catch (e) {
        error = (e as Error).message;
        return;
      }
    }
    mode = m;
  }

  async function copy(name: string) {
    const c = list.find((x) => x.name === name);
    if (!c) return;
    try {
      const full = await api.controller(c.id);
      const keep = draft.name.trim() && !draft.name.endsWith('(mine)') ? draft.name : `${full.body.name} (mine)`;
      draft = toDraft(copyOf(full.body, keep));
      json = toJson(fromDraft(draft).body);
    } catch (e) {
      error = (e as Error).message;
    }
  }

  async function loadFile(e: Event) {
    const f = (e.currentTarget as HTMLInputElement).files?.[0];
    if (!f) return;
    json = await f.text();
    error = '';
  }

  async function save() {
    error = '';
    const b = current();
    if (!b) return;
    busy = true;
    try {
      onsaved(id != null ? await api.updateController(id, b) : await api.createController(b));
    } catch (e) {
      error = (e as Error).message;
    } finally {
      busy = false;
    }
  }

  function close() {
    if (busy) return;
    if (!leaving && dirty()) leaving = true;
    else onclose();
  }
  function onkey(e: KeyboardEvent) {
    if (e.key === 'Escape') {
      e.preventDefault();
      close();
    }
  }
  function toggleDefault(p: DPin, d: string) {
    p.default = p.default.includes(d) ? p.default.filter((x) => x !== d) : [...p.default, d];
  }
  const without = <T,>(xs: T[], i: number) => xs.filter((_, j) => j !== i);
  const title = $derived(id != null ? `Edit ${start.name}` : copyFrom ? 'Add dev board' : `New ${KIND_NAMES[draft.kind].toLowerCase()}`);
</script>

<svelte:window onkeydown={onkey} />

<div class="backdrop" role="presentation" onpointerdown={(e) => e.target === e.currentTarget && close()}>
  <div class="dialog panel" role="dialog" aria-modal="true" aria-label={title}>
    <div class="panel-head">
      <h2>{title}</h2>
      <span class="spacer"></span>
      <div class="seg" role="group" aria-label="Edit as">
        <button type="button" aria-pressed={mode === 'form'} onclick={() => setMode('form')}>Form</button>
        <button type="button" aria-pressed={mode === 'json'} onclick={() => setMode('json')}>JSON</button>
      </div>
      <button class="btn small ghost icon" type="button" aria-label="Close" onclick={close}>×</button>
    </div>

    <div class="body">
      {#if mode === 'json'}
        <div class="jsonbar">
          <p class="hint-line">The entry as JSON, as agents write it (MCP <code>controller_save</code>): <code>"kind"</code> is mcu, module or board. Paste one, or load an exported file; Form shows it before you save.</p>
          <label class="btn small ghost file">Load a file<input type="file" accept=".json,application/json" onchange={loadFile} /></label>
        </div>
        <textarea class="input json" bind:value={json} spellcheck="false" aria-label="Entry as JSON"></textarea>
      {:else}
        {#if copyFrom && id == null}
          <label class="f copyfrom"><span>Copy from</span>
            <select class="input" bind:value={copySource} onchange={() => copy(copySource)}>
              {#each boards as c (c.id)}<option value={c.name}>{c.name}</option>{/each}
            </select>
          </label>
        {/if}
        <div class="grid">
          <label class="f"><span>Name</span><input class="input" bind:value={draft.name} placeholder="e.g. My carrier board" /></label>
          <label class="f"><span>Vendor</span><input class="input" bind:value={draft.vendor} /></label>
          {#if draft.kind !== 'mcu'}
            <label class="f"><span>{draft.kind === 'module' ? 'MCU' : 'Built on (module or MCU)'}</span>
              <select class="input" bind:value={draft.based_on}>
                <option value="">–</option>
                {#each parents as c (c.id)}<option value={c.name}>{c.name}{c.kind === 'module' ? ' (module)' : ''}</option>{/each}
              </select>
            </label>
          {/if}
          {#if draft.kind === 'board'}
            <label class="f"><span>Footprint</span><input class="input" bind:value={draft.footprint} placeholder="e.g. XIAO" list="ctl-footprints" /></label>
            <datalist id="ctl-footprints">{#each footprints as f (f)}<option value={f}></option>{/each}</datalist>
            <label class="f"><span>Upload</span>
              <select class="input" bind:value={draft.board_flash}>
                <option value="">As its chip ({chipFlash ?? 'no flash yet'})</option>
                <option value="esp32">esp32 (esptool)</option><option value="rp2">rp2 (picotool, UF2)</option>
                <option value="none">Not by the tracker</option>
              </select>
            </label>
            <label class="f"><span>Power while flashing</span>
              <select class="input" bind:value={draft.default_power}>
                <option value="">The family's default</option><option value="ppk2">PPK2</option><option value="usb">USB</option>
              </select>
            </label>
          {:else}
            <label class="f"><span>Supply, lowest (V)</span><input class="input" bind:value={draft.vmin} inputmode="decimal" placeholder="3.0" /></label>
            <label class="f"><span>Supply, highest (V)</span><input class="input" bind:value={draft.vmax} inputmode="decimal" placeholder="3.6" /></label>
          {/if}
          {#if draft.kind === 'mcu'}
            <label class="f"><span>Family</span><input class="input" bind:value={draft.family} placeholder="e.g. esp32, rp2, nrf52" /></label>
            <label class="f"><span>Flash family</span>
              <select class="input" bind:value={draft.flash_family}>
                <option value="">No flash yet</option><option value="esp32">esp32 (esptool)</option><option value="rp2">rp2 (picotool)</option>
              </select>
            </label>
            <label class="f wide2"><span>Core</span><input class="input" bind:value={draft.core} placeholder="CPU and radio, one line" /></label>
          {/if}
          {#if draft.kind === 'module'}<label class="f wide2"><span>Memory</span><input class="input" bind:value={draft.memory} placeholder="e.g. 4 MB flash" /></label>{/if}
          <label class="f"><span>Pinout page or datasheet (name and version)</span><input class="input" bind:value={draft.datasheet} /></label>
          <label class="f"><span>Its link</span><input class="input" bind:value={draft.datasheet_url} placeholder="https://…" class:bad={!!draft.datasheet_url.trim() && !/^https?:\/\/\S+$/.test(draft.datasheet_url.trim())} /></label>
          <label class="f wide"><span>Notes</span><textarea class="input notes" bind:value={draft.notes}></textarea></label>
        </div>

        {#if draft.kind === 'mcu'}
          <div class="sect"><h3>GPIOs</h3><span class="hint-line">Features, space separated: {CTL_CAN.map((c) => `${c} (${CAN_NAMES[c]})`).join(', ')}</span></div>
          <div class="scroll"><table class="rtbl wide"><thead><tr><th>GPIO</th><th>Can do</th><th>ADC</th><th>Options</th><th>Notes</th><th></th></tr></thead>
            <tbody>{#each draft.gpios as g, i (i)}<tr>
              <td class="c-s"><input class="input mono" bind:value={g.name} aria-label="GPIO name" /></td>
              <td class="c-m"><input class="input mono" bind:value={g.can} aria-label="{g.name} can do" /></td>
              <td class="c-s"><input class="input mono" bind:value={g.adc} aria-label="{g.name} ADC channel" /></td>
              <td class="c-o"><input class="input mono" bind:value={g.options} aria-label="{g.name} options" placeholder="I2C1 SDA, PWM3 A" /></td>
              <td class="c-m"><input class="input" bind:value={g.notes} aria-label="{g.name} notes" /></td>
              <td class="c-act"><button class="iconbtn" type="button" aria-label="Remove {g.name}" onclick={() => (draft.gpios = without(draft.gpios, i))}>×</button></td>
            </tr>{/each}</tbody></table></div>
          <div><button class="btn small ghost" type="button" onclick={() => (draft.gpios = [...draft.gpios, { name: `GPIO${draft.gpios.length}`, can: 'pwm', adc: '', options: '', notes: '' }])}>Add GPIO</button></div>
          <p class="hint-line">Options: only on a chip where a peripheral goes on one of a few pins (RP2040, STM32, SAMD21): what this GPIO can be, as the datasheet writes it, comma separated.</p>

          <div class="sect"><h3>Features</h3><span class="hint-line">The chip's peripherals: how many, and where they go. Signals one per line, e.g. <code>SDA: GPIO6 GPIO22</code>.</span></div>
          <div class="scroll"><table class="rtbl wide"><thead><tr><th>Kind</th><th>Name</th><th>How many</th><th>Pins</th><th>Signals</th><th>Deep sleep</th><th>Notes</th><th>Source</th><th></th></tr></thead>
            <tbody>{#each draft.features as f, i (i)}<tr>
              <td class="c-k"><select class="input" bind:value={f.kind} aria-label="{f.name} kind">{#each CTL_FEATURE_KINDS as k (k)}<option value={k}>{FEATURE_KIND_NAMES[k]}</option>{/each}</select></td>
              <td class="c-m"><input class="input" bind:value={f.name} aria-label="Feature name" /></td>
              <td class="c-m"><input class="input" bind:value={f.count} aria-label="{f.name} how many" placeholder="6 channels" /></td>
              <td class="c-k"><select class="input" bind:value={f.where} aria-label="{f.name} pins">
                <option value="any">Any GPIO</option><option value="signals">Per signal</option><option value="per-gpio">Per pin (GPIO flags)</option><option value="none">No pins</option>
              </select></td>
              <td class="c-o">{#if f.where === 'signals'}<textarea class="input mono sig" bind:value={f.signals} aria-label="{f.name} signals" rows={Math.min(4, Math.max(1, f.signals.split('\n').length))} placeholder="SDA: GPIO6"></textarea>{:else}<span class="faint small">–</span>{/if}</td>
              <td class="c-c"><input type="checkbox" bind:checked={f.sleep} aria-label="{f.name} works in deep sleep" /></td>
              <td class="c-m"><input class="input" bind:value={f.notes} aria-label="{f.name} notes" /></td>
              <td class="c-m"><input class="input" bind:value={f.source} aria-label="{f.name} source" placeholder="datasheet v1.6 §4.2" /></td>
              <td class="c-act"><button class="iconbtn" type="button" aria-label="Remove {f.name}" onclick={() => (draft.features = without(draft.features, i))}>×</button></td>
            </tr>{/each}</tbody></table></div>
          <div><button class="btn small ghost" type="button" onclick={() => (draft.features = [...draft.features, { kind: 'pwm', name: '', count: '', where: 'any', signals: '', sleep: false, notes: '', source: '' }])}>Add feature</button></div>
        {:else}
          <div class="sect"><h3>{draft.kind === 'module' ? 'Pads' : 'Pins'}</h3><span class="hint-line">Each {draft.kind === 'module' ? 'pad' : 'pin'} names its MCU GPIO; what it can do comes from the MCU. Leave the GPIO empty for power, ground and reset.</span></div>
          <table class="rtbl"><thead><tr><th>{draft.kind === 'module' ? 'Pad' : 'Pin'}</th><th>GPIO</th>{#if draft.kind === 'board'}<th>Label</th><th>Default bus</th>{/if}<th>Notes</th><th></th></tr></thead>
            <tbody>{#each draft.pins as p, i (i)}<tr>
              <td class="c-s"><input class="input mono" bind:value={p.pin} aria-label="Pin" /></td>
              <td class="c-g">
                <input class="input mono" class:bad={!!p.gpio && gpios.length > 0 && !gpioNames.has(p.gpio)} list="ctl-gpios" bind:value={p.gpio} aria-label="{p.pin} GPIO" />
              </td>
              {#if draft.kind === 'board'}
                <td class="c-s"><input class="input mono" bind:value={p.label} aria-label="{p.pin} label" /></td>
                <td class="c-d">
                  <details class="defs"><summary>{p.default.length ? p.default.map((d) => DEFAULT_NAMES[d as keyof typeof DEFAULT_NAMES]).join(', ') : '–'}</summary>
                    <div class="defpick">{#each CTL_DEFAULTS as d (d)}<label><input type="checkbox" checked={p.default.includes(d)} onchange={() => toggleDefault(p, d)} />{DEFAULT_NAMES[d]}</label>{/each}</div>
                  </details>
                </td>
              {/if}
              <td><input class="input" bind:value={p.notes} aria-label="{p.pin} notes" /></td>
              <td class="c-act"><button class="iconbtn" type="button" aria-label="Remove {p.pin}" onclick={() => (draft.pins = without(draft.pins, i))}>×</button></td>
            </tr>{/each}</tbody></table>
          <datalist id="ctl-gpios">{#each gpios as g (g.name)}<option value={g.name}></option>{/each}</datalist>
          <div><button class="btn small ghost" type="button" onclick={() => (draft.pins = [...draft.pins, { pin: '', gpio: '', label: '', default: [], notes: '' }])}>Add {draft.kind === 'module' ? 'pad' : 'pin'}</button></div>
        {/if}

        {#if draft.kind === 'board'}
          <div class="sect"><h3>Power inputs</h3><span class="hint-line">Where the board can be powered and the maker's range; a project's controller can't be set above the highest.</span></div>
          <table class="rtbl"><thead><tr><th>Name</th><th>Pin</th><th>Lowest V</th><th>Highest V</th><th>Charger</th><th>Notes</th><th></th></tr></thead>
            <tbody>{#each draft.power as p, i (i)}<tr>
              <td><input class="input" bind:value={p.name} aria-label="Power input" /></td>
              <td class="c-s"><input class="input" bind:value={p.pin} aria-label="{p.name} pin" /></td>
              <td class="c-n"><input class="input" bind:value={p.min} inputmode="decimal" aria-label="{p.name} lowest volts" /></td>
              <td class="c-n"><input class="input" bind:value={p.max} inputmode="decimal" aria-label="{p.name} highest volts" /></td>
              <td class="c-c"><input type="checkbox" bind:checked={p.charger} aria-label="{p.name} has a charger" /></td>
              <td><input class="input" bind:value={p.notes} aria-label="{p.name} notes" /></td>
              <td class="c-act"><button class="iconbtn" type="button" aria-label="Remove {p.name}" onclick={() => (draft.power = without(draft.power, i))}>×</button></td>
            </tr>{/each}</tbody></table>
          <div><button class="btn small ghost" type="button" onclick={() => (draft.power = [...draft.power, { name: '', pin: '', min: '', max: '', charger: false, notes: '' }])}>Add power input</button></div>

          <div class="sect"><h3>USB</h3></div>
          <table class="rtbl"><thead><tr><th>Connector</th><th>Goes to</th><th>Bridge chip</th><th>Needs 5 V</th><th>Notes</th><th></th></tr></thead>
            <tbody>{#each draft.usb as u, i (i)}<tr>
              <td class="c-s"><input class="input" bind:value={u.connector} aria-label="USB connector" /></td>
              <td class="c-s"><select class="input" bind:value={u.kind} aria-label="{u.connector} goes to"><option value="">Not stated</option><option value="native">The chip's own USB</option><option value="bridge">A USB-to-UART bridge</option></select></td>
              <td class="c-s"><input class="input" bind:value={u.bridge} aria-label="{u.connector} bridge chip" /></td>
              <td class="c-s"><select class="input" bind:value={u.vbus} aria-label="{u.connector} needs 5 V"><option value="">Not known</option><option value="yes">Yes</option><option value="no">No</option></select></td>
              <td><input class="input" bind:value={u.notes} aria-label="{u.connector} notes" /></td>
              <td class="c-act"><button class="iconbtn" type="button" aria-label="Remove {u.connector}" onclick={() => (draft.usb = without(draft.usb, i))}>×</button></td>
            </tr>{/each}</tbody></table>
          <div><button class="btn small ghost" type="button" onclick={() => (draft.usb = [...draft.usb, { connector: 'USB-C', kind: '', bridge: '', vbus: '', notes: '' }])}>Add USB port</button></div>

          <div class="sect"><h3>Onboard parts</h3><span class="hint-line">LEDs, buttons, switches and sensors{chipLibrary ? '; a bus chip names its type in the chip library (Chips and sensors)' : ''}.</span></div>
          <table class="rtbl"><thead><tr><th>Name</th><th>GPIOs</th><th>Chip</th><th>Bus</th><th>I2C address</th><th>Notes</th><th></th></tr></thead>
            <tbody>{#each draft.onboard as o, i (i)}<tr>
              <td><input class="input" bind:value={o.name} aria-label="Part" /></td>
              <td class="c-s"><input class="input mono" bind:value={o.gpio} aria-label="{o.name} GPIOs" placeholder="GPIO15" /></td>
              <td class="c-s"><input class="input" bind:value={o.chip} aria-label="{o.name} chip" /></td>
              <td class="c-n"><select class="input" bind:value={o.bus} aria-label="{o.name} bus"><option value="">–</option>{#each CTL_BUSES as b (b)}<option value={b}>{b.toUpperCase()}</option>{/each}</select></td>
              <td class="c-n"><input class="input mono" bind:value={o.address} aria-label="{o.name} I2C address" placeholder="0x6A" /></td>
              <td><input class="input" bind:value={o.notes} aria-label="{o.name} notes" /></td>
              <td class="c-act"><button class="iconbtn" type="button" aria-label="Remove {o.name}" onclick={() => (draft.onboard = without(draft.onboard, i))}>×</button></td>
            </tr>{/each}</tbody></table>
          <div><button class="btn small ghost" type="button" onclick={() => (draft.onboard = [...draft.onboard, { name: '', gpio: '', chip: '', bus: '', address: '', notes: '' }])}>Add part</button></div>
        {/if}
      {/if}
    </div>

    <div class="foot">
      {#if leaving}
        <span class="warnmsg">Close without saving your changes?</span>
        <span class="spacer"></span>
        <button class="btn ghost" type="button" onclick={() => (leaving = false)}>Keep editing</button>
        <button class="btn danger" type="button" onclick={onclose}>Discard</button>
      {:else}
        <div class="msgs" class:none={!error && !errors.length}>
          {#if error}<div class="error">{error}</div>{/if}
          {#each errors.slice(0, 4) as e (e)}<div class="error">{e}</div>{/each}
          {#if errors.length > 4}<div class="error">and {errors.length - 4} more</div>{/if}
        </div>
        <span class="spacer"></span>
        <button class="btn ghost" type="button" onclick={close}>Cancel</button>
        <button class="btn primary" type="button" disabled={busy} onclick={save}>{id != null ? 'Save' : 'Add to the library'}</button>
      {/if}
    </div>
  </div>
</div>

<style>
  .backdrop { position: fixed; inset: 0; z-index: 100; background: var(--backdrop); display: flex; align-items: flex-start; justify-content: center; padding: 4vh 12px; }
  .dialog { width: min(1040px, 100%); max-height: 92vh; display: flex; flex-direction: column; box-shadow: var(--shadow); }
  .panel-head h2 { font-size: var(--fs-heading); }
  .body { overflow: auto; padding: 14px 16px; display: flex; flex-direction: column; gap: 12px; min-height: 0; }
  .body > * { flex-shrink: 0; }
  .foot { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; padding: 10px 16px; border-top: 1px solid var(--line); }
  .msgs { display: flex; flex-direction: column; gap: 2px; min-width: 0; flex: 1 1 260px; }
  .msgs .error { font-size: var(--fs-body); }
  .msgs.none { display: none; }
  .warnmsg { font-size: var(--fs-body); }
  .btn.danger { background: var(--rec-strong); border-color: var(--rec-strong); color: #fff; }
  .grid { display: grid; grid-template-columns: repeat(auto-fill, minmax(210px, 1fr)); gap: 10px 14px; }
  .f { display: flex; flex-direction: column; gap: 4px; min-width: 0; }
  .f > span { font-size: var(--fs-small); color: var(--faint); }
  .f.wide { grid-column: 1 / -1; }
  .f.wide2 { grid-column: span 2; }
  .copyfrom { max-width: 320px; }
  .input.bad { border-color: var(--rec); }
  .notes { min-height: 54px; padding: 8px 10px; resize: vertical; }
  .jsonbar { display: flex; align-items: flex-start; gap: 10px; }
  .jsonbar p { flex: 1; }
  .file { position: relative; overflow: hidden; }
  .file input { position: absolute; inset: 0; opacity: 0; cursor: pointer; }
  .json { min-height: 440px; padding: 10px; font-family: var(--mono); font-size: var(--fs-small); white-space: pre; resize: vertical; }
  .mono { font-family: var(--mono); }
  .sect { display: flex; flex-wrap: wrap; align-items: baseline; gap: 4px 12px; border-top: 1px solid var(--line); padding-top: 10px; }
  .sect h3 { margin: 0; font-size: var(--fs-heading); }
  .rtbl { width: 100%; border-collapse: collapse; font-size: var(--fs-body); }
  .rtbl th { text-align: left; font-weight: 500; color: var(--faint); font-size: var(--fs-small); padding: 4px; border-bottom: 1px solid var(--line); white-space: nowrap; }
  .rtbl td { padding: 3px 4px; border-bottom: 1px solid var(--line); vertical-align: middle; }
  .rtbl .input { min-height: 30px; padding: 0 7px; font-size: var(--fs-body); width: 100%; box-sizing: border-box; }
  .rtbl .c-s { width: 120px; }
  .rtbl .c-g { width: 110px; }
  .rtbl .c-n { width: 82px; }
  .rtbl .c-c { width: 56px; text-align: center; }
  .rtbl .c-d { width: 150px; }
  .rtbl .c-act { width: 1%; white-space: nowrap; }
  /* the MCU's GPIO and feature tables are wide: they scroll sideways */
  .scroll { overflow-x: auto; }
  .rtbl.wide { min-width: 900px; }
  .rtbl .c-k { width: 130px; }
  .rtbl .c-m { min-width: 140px; }
  .rtbl .c-o { min-width: 220px; }
  .sig { min-height: 30px; padding: 5px 7px; resize: vertical; white-space: pre; }
  .faint { color: var(--faint); }
  .small { font-size: var(--fs-small); }
  .defs summary { cursor: pointer; font-size: var(--fs-small); color: var(--muted); white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
  .defpick { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 2px 10px; padding: 6px 0; font-size: var(--fs-small); }
  .defpick label { display: flex; align-items: center; gap: 5px; white-space: nowrap; }
  .iconbtn { border: 0; background: none; color: var(--faint); cursor: pointer; font-size: var(--fs-body); padding: 2px 5px; border-radius: var(--r-tag); }
  .iconbtn:hover { color: var(--text); background: var(--raised); }
  @media (max-width: 760px) {
    .backdrop { padding: 0; }
    .dialog { max-height: 100vh; height: 100%; border-radius: 0; }
    .f.wide2 { grid-column: 1 / -1; }
    .rtbl { display: block; overflow-x: auto; white-space: nowrap; }
  }
</style>
