<script lang="ts">
  // The controller library: MCUs with the modules and dev boards built on them on the left, the chosen entry on the
  // right (its chip, power inputs, USB, flash, a read-only pinout and its onboard parts). A dev board with a layout
  // shows its pins as a drawing or the table (Drawing | Table, remembered per browser). Built-ins come from the
  // makers' pinout pages and count as checked; "Add dev board" copies one (ControllerForm, Form | JSON).
  // Above the pins, the chip's Features panel: pick a feature and the pins that can do it light up in the drawing
  // and the table (the others dim). Pin rows show what's fixed to the pin, plus its options on a pick-a-few chip;
  // what any GPIO can do is said once, above the table.
  import { api, type Ctl, type CtlBody, type CtlGpio, type CtlPin, type CtlSummary } from '../../lib/api';
  import { FEATURE_KIND_NAMES, KIND_NAMES, anyGpio, chipInfo, copyOf, flashText, litPins, optionIs, pinCan, powerText, provenance, range, toJson, usbText, type FeaturePick } from '../../lib/controllers';
  import { ioText, railText } from '../../lib/volts';
  import FeaturePanel from '../FeaturePanel.svelte';
  import { bus } from '../../lib/bus.svelte';
  import { pinView } from '../../lib/pinview.svelte';
  import ControllerForm from './ControllerForm.svelte';
  import PinDrawing from '../PinDrawing.svelte';
  import PinViewSwitch from '../PinViewSwitch.svelte';
  import SectionHead from '../settings/SectionHead.svelte';

  const SEL_KEY = 'pst.controllers.selected';
  let list = $state<CtlSummary[]>([]);
  let loaded = $state(false);
  let error = $state('');
  let q = $state('');
  let selected = $state<string>(remembered());
  let entry = $state<Ctl | null>(null);
  let busy = $state(false);
  let confirm = $state<'delete' | 'restore' | null>(null);
  let copied = $state(false);
  let form = $state<{ id: number | null; start: CtlBody; json?: boolean; copyFrom?: boolean } | null>(null);
  let pinSel = $state<string | null>(null);
  let featPick = $state<FeaturePick | null>(null);

  function remembered(): string {
    try {
      return localStorage.getItem(SEL_KEY) ?? 'XIAO ESP32C6';
    } catch {
      return 'XIAO ESP32C6';
    }
  }

  async function load() {
    try {
      list = await api.controllers();
      loaded = true;
    } catch (e) {
      error = (e as Error).message;
    }
  }
  $effect(() => {
    load();
  });

  // the tree: one group per MCU (the ones the tracker can flash first), modules then dev boards under it
  type Group = { mcu: CtlSummary; items: CtlSummary[] };
  const groups = $derived.by<Group[]>(() => {
    const f = q.trim().toLowerCase();
    const hit = (c: CtlSummary) => !f || `${c.name} ${c.vendor} ${c.mcu ?? ''} ${c.footprint}`.toLowerCase().includes(f);
    const out: Group[] = [];
    for (const m of list.filter((c) => c.kind === 'mcu')) {
      const items = list.filter((c) => c.kind !== 'mcu' && c.mcu === m.name && (hit(c) || hit(m)))
        .sort((a, b) => (a.kind === b.kind ? a.name.localeCompare(b.name) : a.kind === 'module' ? -1 : 1));
      if (hit(m) || items.length) out.push({ mcu: m, items });
    }
    return out.sort((a, b) => (+!a.mcu.flash_family - +!b.mcu.flash_family) || a.mcu.name.localeCompare(b.mcu.name));
  });
  const current = $derived(list.find((c) => c.name === selected) ?? list.find((c) => c.kind === 'board') ?? list[0] ?? null);
  const unchecked = $derived(list.filter((c) => c.source === 'agent' && !c.checked).length);
  const boards = $derived(list.filter((c) => c.kind === 'board').length);

  $effect(() => {
    const c = current;
    if (!c) return;
    try {
      localStorage.setItem(SEL_KEY, c.name);
    } catch { /* private window */ }
    let stale = false;
    api.controller(c.id).then((r) => { if (!stale) entry = r; }).catch((e) => (error = (e as Error).message));
    return () => { stale = true; };
  });

  // the chosen entry in view in the tree (it can be far down the list)
  let treeEl = $state<HTMLElement | null>(null);
  $effect(() => {
    const id = current?.id;
    if (!treeEl || id == null || !loaded) return;
    const el = treeEl.querySelector<HTMLElement>(`[data-id="${id}"]`);
    if (!el) return;
    // scroll the list only, never the page
    const r = el.getBoundingClientRect(), t = treeEl.getBoundingClientRect();
    if (r.top < t.top || r.bottom > t.bottom) treeEl.scrollTop += r.top - t.top - (t.height - r.height) / 2;
  });

  function pick(c: CtlSummary) {
    selected = c.name;
    confirm = null;
    pinSel = null;
    featPick = null;
  }
  function goto(name: string | null | undefined) {
    const c = list.find((x) => x.name === name);
    if (c) pick(c);
  }

  const shown = $derived(entry && current && entry.id === current.id ? entry : null);
  const chip = $derived(shown?.kind === 'mcu' ? chipInfo(shown.body.gpios, shown.body.features) : chipInfo(shown?.gpios, shown?.features));
  const lit = $derived(litPins(chip, featPick));
  const anyLine = $derived(anyGpio(chip));
  const picked = $derived(featPick ? chip.features[featPick.i] : undefined);
  /** A lit row's marker: the signal(s) it would be, unless one of its options already says so. */
  function litText(g: CtlGpio | undefined): string {
    const sig = g ? lit?.get(g.name) : undefined;
    if (!g || !sig || !picked) return '';
    if (sig.length && g.options?.some((o) => optionIs(o, sig))) return '';
    if (sig.length) return sig.join(', ');
    return picked.pins === 'any' ? `${FEATURE_KIND_NAMES[picked.kind]} · any GPIO` : picked.name;
  }
  const rowGpio = (p: CtlPin) => (p.gpio ? chip.gpios.get(p.gpio) : undefined);
  const changed = (c: CtlSummary) => c.built_in && c.source !== 'built-in';
  const who = (c: CtlSummary) => (c.source === 'agent' ? `an agent${c.agent ? ` (${c.agent})` : ''}` : 'you');
  const host = (u: string | undefined) => { try { return u ? new URL(u).hostname.replace(/^www\./, '') : ''; } catch { return ''; } };

  async function act(f: () => Promise<unknown>) {
    busy = true;
    error = '';
    try {
      await f();
      await load();
      if (current) entry = await api.controller(current.id);
    } catch (e) {
      error = (e as Error).message;
    } finally {
      busy = false;
      confirm = null;
    }
  }

  async function addBoard() {
    const from = list.find((c) => c.kind === 'board' && c.name === (current?.kind === 'board' ? current.name : 'XIAO ESP32C6'))
      ?? list.find((c) => c.kind === 'board');
    if (!from) return;
    const full = from.id === shown?.id ? shown : await api.controller(from.id);
    form = { id: null, start: copyOf(full.body, `${full.body.name} (mine)`), copyFrom: true };
  }

  async function copyJson(b: CtlBody) {
    try {
      await navigator.clipboard.writeText(toJson(b));
      copied = true;
      setTimeout(() => (copied = false), 1500);
    } catch {
      form = { id: null, start: b, json: true };
    }
  }

  async function saved(c: Ctl) {
    form = null;
    await load();
    selected = c.name;
    entry = c;
  }
</script>

{#snippet features(pins: CtlPin[] | null, what: string)}
  {#if chip.features.length}
    <div>
      <div class="eyebrow">Features{current?.mcu && current.kind !== 'mcu' ? ` of the ${current.mcu}` : ''}</div>
      <FeaturePanel {chip} {pins} {what} chipName={current?.mcu ?? current?.name ?? ''} bind:picked={featPick} />
      <p class="faint small hint">Pick a feature to light up the pins that can do it.</p>
    </div>
  {/if}
{/snippet}

{#snippet anyText()}
  {#if anyLine.length}<p class="small muted anyline">Any GPIO also does: {anyLine.join(', ')}.</p>{/if}
{/snippet}

{#snippet canDo(p: CtlPin, g: CtlGpio | undefined, noAdc = false)}
  {@const sig = g ? lit?.get(g.name) : undefined}
  {@const mark = litText(g)}
  {#if mark}<span class="can on">{mark}</span>{/if}
  {#each pinCan(p, chip) as c (c.text)}{#if !(noAdc && c.text === g?.adc)}<span class="can" class:caution={c.caution}>{c.text}</span>{/if}{/each}
  {#each g?.options ?? [] as o (o)}<span class="can opt" class:on={!!sig?.length && optionIs(o, sig)}>{o}</span>{/each}
{/snippet}

<div class="s-section">
  <SectionHead title="Controllers" intro="The chips your boards are built on, the modules that carry them and the dev boards on either: pinouts with what each pin can do, power inputs, USB and onboard parts. Built-ins are checked against the makers' pinout pages; a project's controller points at one of them.">
    {#snippet action()}
      <button class="btn" type="button" onclick={() => (form = { id: null, start: { kind: 'board', name: '', based_on: '', pins: [] }, json: true })}>Import JSON</button>
      <button class="btn primary" type="button" disabled={!boards} onclick={addBoard}>Add dev board</button>
    {/snippet}
  </SectionHead>
  {#if error}<div class="s-banner">{error}</div>{/if}
  {#if unchecked}<div class="s-banner warn">{unchecked} entr{unchecked === 1 ? 'y' : 'ies'} by an agent to check.</div>{/if}

  <section class="panel lib">
    <div class="tree">
      <div class="search">
        <input class="input" type="search" placeholder="Board, chip or vendor" bind:value={q} aria-label="Search the controller library" />
      </div>
      <div class="items" bind:this={treeEl}>
        {#each groups as g (g.mcu.id)}
          <button type="button" class="mcu" data-id={g.mcu.id} aria-current={current?.id === g.mcu.id} onclick={() => pick(g.mcu)}>
            <span class="nm">{g.mcu.name}</span>
            <span class="tag" class:dim={!g.mcu.flash_family}>{g.mcu.flash_family ?? 'no flash yet'}</span>
          </button>
          {#each g.items as c (c.id)}
            <button type="button" class="db" data-id={c.id} aria-current={current?.id === c.id} onclick={() => pick(c)}>
              <span class="nm">{c.name}</span>
              {#if c.kind === 'module'}<span class="tag dim">module</span>{/if}
              {#if c.source === 'agent' && !c.checked}<span class="tag warn">to check</span>{:else if !c.built_in}<span class="tag">yours</span>{/if}
            </button>
          {/each}
        {:else}
          <p class="muted small pad">{loaded ? (q ? 'Nothing matches.' : 'The library is empty.') : 'Loading…'}</p>
        {/each}
      </div>
    </div>

    <div class="detail">
      {#if current}
        {@const b = shown?.body}
        <div class="d-head">
          <h3>{current.name}</h3>
          <span class="tag" class:ok={current.checked} class:warn={!current.checked}>{provenance(current)}</span>
          <span class="faint small">{KIND_NAMES[current.kind]}{current.vendor ? ` · ${current.vendor}` : ''}</span>
        </div>
        <div class="prov">
          <span>
            {#if current.source === 'built-in'}
              {#if b?.datasheet_url}From <a href={b.datasheet_url} target="_blank" rel="noreferrer">{b.datasheet || 'the maker’s page'}</a>{host(b.datasheet_url) ? ` (${host(b.datasheet_url)})` : ''}{:else}From the maker’s pages{/if}
            {:else if changed(current)}Built in, changed by {who(current)}: updates of the built-in entry don't reach it.
            {:else if current.source === 'agent'}By {who(current)}{b?.datasheet ? ` · from “${b.datasheet}”` : ''}.{current.checked ? '' : ' Compare it with the maker’s pages, then mark it checked.'}
            {:else}By you{b?.datasheet ? ` · from “${b.datasheet}”` : ''}{/if}
          </span>
          <span class="spacer"></span>
          {#if current.source === 'agent'}
            {#if !current.checked}<button class="btn small primary" type="button" disabled={busy} onclick={() => act(() => api.checkController(current.id, true))}>Mark as checked</button>
            {:else}<button class="btn small ghost" type="button" disabled={busy} onclick={() => act(() => api.checkController(current.id, false))}>Not checked</button>{/if}
          {/if}
          {#if changed(current)}<button class="btn small ghost" type="button" onclick={() => (confirm = 'restore')}>Back to built in</button>{/if}
          {#if b}
            {#if current.kind === 'board'}<button class="btn small ghost" type="button" onclick={() => (form = { id: null, start: copyOf(b, `${b.name} (mine)`), copyFrom: true })}>Copy as new</button>{/if}
            <button class="btn small ghost" type="button" onclick={() => (form = { id: current.id, start: b })}>Edit</button>
            <button class="btn small ghost" type="button" onclick={() => copyJson(b)}>{copied ? 'Copied' : 'Copy JSON'}</button>
          {/if}
          {#if !current.built_in}<button class="btn small ghost" type="button" onclick={() => (confirm = 'delete')}>Delete</button>{/if}
        </div>
        {#if confirm === 'delete'}
          <div class="s-confirm">{#if current.used_by.length}{current.used_by.join(', ')} {current.used_by.length === 1 ? 'is' : 'are'} built on {current.name}: change or delete {current.used_by.length === 1 ? 'it' : 'them'} first.
            {:else}Delete {current.name} from the library?
              <button class="btn small danger" type="button" disabled={busy} onclick={() => act(async () => { await api.deleteController(current.id); selected = ''; })}>Delete</button>{/if}
            <button class="btn small ghost" type="button" onclick={() => (confirm = null)}>Cancel</button>
          </div>
        {:else if confirm === 'restore'}
          <div class="s-confirm">Put {current.name} back to the built-in entry? Your changes are lost.
            <button class="btn small primary" type="button" disabled={busy} onclick={() => act(() => api.restoreController(current.id))}>Back to built in</button>
            <button class="btn small ghost" type="button" onclick={() => (confirm = null)}>Cancel</button>
          </div>
        {/if}
        {#if shown?.problems.length}<div class="s-banner warn">{shown.problems.join('; ')}</div>{/if}

        {#if !b}
          <p class="muted small">Loading…</p>
        {:else if b.kind === 'board'}
          <dl class="kv">
            <dt>Chip</dt><dd><button class="linkbtn" type="button" onclick={() => goto(current.mcu)}>{current.mcu}</button> <span class="faint">({current.mcu_flash_family ? `flash family ${current.mcu_flash_family}` : 'no flash yet'})</span></dd>
            {#if shown?.module}<dt>Module</dt><dd><button class="linkbtn" type="button" onclick={() => goto(shown.module?.name)}>{shown.module.name}</button>{shown.module.memory ? ` · ${shown.module.memory}` : ''}</dd>{/if}
            {#if b.footprint}<dt>Footprint</dt><dd>{b.footprint} · {b.pins?.length ?? 0} pins</dd>{/if}
            <dt>USB</dt><dd>{#each b.usb ?? [] as u, i (i)}<span class="line">{usbText(u)}</span>{:else}<span class="faint">–</span>{/each}</dd>
            <dt>Power inputs</dt><dd>{#each b.power_inputs ?? [] as p, i (i)}<span class="line" title={p.notes ?? ''}>{powerText(p)}</span>{:else}<span class="faint">–</span>{/each}</dd>
            <dt>3V3 out</dt><dd>{#each b.rails ?? [] as r, i (i)}<span class="line">{railText(r)}</span>{#if r.notes}<span class="line faint small">{r.notes}</span>{/if}{#if r.source}<span class="line faint small">From: {r.source}</span>{/if}{:else}<span class="faint">not in the library yet</span>{/each}</dd>
            {#if shown?.io}<dt>GPIOs</dt><dd>{ioText(shown.io)}{' '}<span class="faint small">· from its chip, {current.mcu}</span></dd>{/if}
            <dt>Flash</dt><dd class:faint={!current.flash_family}>{flashText(current.flash_family, b.flash?.default_power)}{#if current.flash_from === 'board'}<span class="faint"> · set on this board (the chip: {current.mcu_flash_family ?? 'no flash yet'})</span>{/if}</dd>
          </dl>
          {#if b.notes}<p class="small muted notes">{b.notes}</p>{/if}
          {@const lay = shown?.layout}
          {@render features(b.pins ?? [], 'board')}
          <div class="pins-head">
            <div class="eyebrow">Pins</div>
            <span class="spacer"></span>
            {#if lay}<PinViewSwitch />{/if}
          </div>
          {#if lay && pinView.mode === 'drawing'}
            {@render anyText()}
            <PinDrawing layout={lay} pins={b.pins ?? []} {chip} {lit} title={b.footprint || current.name} sub={current.mcu ?? ''} bind:selected={pinSel} />
            <p class="faint small">{lay.from === 'entry' ? 'Where the pins sit: this entry’s own layout.' : `Where the pins sit: ${lay.source}.`}{lay.usb ? ` Seen from the top, USB ${lay.usb === 'top' || lay.usb === 'bottom' ? `at the ${lay.usb}` : `on the ${lay.usb}`}.` : ''}</p>
          {:else}
            {@render anyText()}
            <div class="s-tablewrap"><table class="tbl">
              <thead><tr><th>Pin</th><th>GPIO</th><th>Label</th><th>Can do</th></tr></thead>
              <tbody>{#each b.pins ?? [] as p (p.pin)}<tr class:power={!p.gpio} class:lit={!!lit && !!p.gpio && lit.has(p.gpio)} class:dim={!!lit && !(p.gpio && lit.has(p.gpio))}>
                <td class="mono">{p.pin}</td><td class="mono">{p.gpio ?? '–'}</td><td class="mono small">{p.label ?? ''}</td>
                <td>{@render canDo(p, rowGpio(p))}{#if p.notes}<span class="pnote">{p.notes}</span>{/if}</td>
              </tr>{/each}</tbody>
            </table></div>
          {/if}
          {#if b.onboard?.length}
            <div><div class="eyebrow">Onboard parts</div>
              <div class="parts">
                {#each b.onboard as o, i (i)}
                  <div class="part" title={o.notes ?? ''}>
                    <span class="pn">{o.name}{#if o.chip}<span class="faint"> · {o.chip}</span>{/if}{#if o.bus === 'i2c' && o.address != null}<span class="faint"> · 0x{o.address.toString(16).toUpperCase()}</span>{/if}</span>
                    <span class="mono pg">{o.gpio?.join(' ') || '–'}</span>
                    {#if o.notes}<span class="pnote">{o.notes}</span>{/if}
                  </div>
                {/each}
              </div>
            </div>
          {/if}
        {:else if b.kind === 'module'}
          <dl class="kv">
            <dt>Chip</dt><dd><button class="linkbtn" type="button" onclick={() => goto(current.mcu)}>{current.mcu}</button> <span class="faint">({current.mcu_flash_family ? `flash family ${current.mcu_flash_family}` : 'no flash yet'})</span></dd>
            {#if b.voltage}<dt>Supply</dt><dd>{range(b.voltage)}</dd>{/if}
            {#if shown?.io}<dt>GPIOs</dt><dd>{ioText(shown.io)}{' '}<span class="faint small">· from its chip, {current.mcu}</span></dd>{/if}
            {#if b.memory}<dt>Memory</dt><dd>{b.memory}</dd>{/if}
            <dt>Dev boards</dt><dd>{#each current.used_by as n (n)}<button class="linkbtn chipbtn" type="button" onclick={() => goto(n)}>{n}</button>{:else}<span class="faint">–</span>{/each}</dd>
          </dl>
          {#if b.notes}<p class="small muted notes">{b.notes}</p>{/if}
          {#if b.pins?.length}
            {@render features(b.pins, 'module')}
            {@render anyText()}
            <div class="s-tablewrap"><table class="tbl">
              <thead><tr><th>Pad</th><th>GPIO</th><th>Can do</th></tr></thead>
              <tbody>{#each b.pins as p (p.pin)}<tr class:lit={!!lit && !!p.gpio && lit.has(p.gpio)} class:dim={!!lit && !(p.gpio && lit.has(p.gpio))}>
                <td class="mono">{p.pin}</td><td class="mono">{p.gpio ?? '–'}</td>
                <td>{@render canDo(p, rowGpio(p))}</td>
              </tr>{/each}</tbody>
            </table></div>
          {:else}<p class="faint small">The pads aren't in the library yet.</p>{/if}
        {:else}
          <dl class="kv">
            {#if b.core}<dt>Core</dt><dd>{b.core}</dd>{/if}
            {#if b.voltage}<dt>Supply</dt><dd>{range(b.voltage)}</dd>{/if}
            {#if b.io}<dt>GPIOs</dt><dd>{ioText(b.io)}{#if b.io.source}<span class="line faint small">From: {b.io.source}</span>{/if}</dd>{/if}
            <dt>Flash</dt><dd class:faint={!b.flash_family}>{flashText(b.flash_family)}</dd>
            <dt>Built on it</dt><dd>{#each current.used_by as n (n)}<button class="linkbtn chipbtn" type="button" onclick={() => goto(n)}>{n}</button>{:else}<span class="faint">–</span>{/each}</dd>
          </dl>
          {#if b.notes}<p class="small muted notes">{b.notes}</p>{/if}
          {@render features(null, 'chip')}
          {@render anyText()}
          <div class="s-tablewrap"><table class="tbl">
            <thead><tr><th>GPIO</th><th>ADC</th><th>Can do</th><th>Notes</th></tr></thead>
            <tbody>{#each b.gpios ?? [] as g (g.name)}<tr class:lit={!!lit && lit.has(g.name)} class:dim={!!lit && !lit.has(g.name)}>
              <td class="mono">{g.name}</td><td class="mono small">{g.adc ?? ''}</td>
              <td>{@render canDo({ pin: g.name, gpio: g.name }, g, true)}</td>
              <td class="small muted">{g.notes ?? ''}</td>
            </tr>{/each}</tbody>
          </table></div>
        {/if}
      {/if}
    </div>
  </section>
</div>

{#if form}
  <ControllerForm id={form.id} start={form.start} json={form.json} copyFrom={form.copyFrom} {list} chipLibrary={bus.analyzer != null}
                  onclose={() => (form = null)} onsaved={saved} />
{/if}

<style>
  .lib { display: grid; grid-template-columns: minmax(200px, 250px) minmax(0, 1fr); min-height: 460px; }
  .tree { border-right: 1px solid var(--line); display: flex; flex-direction: column; min-width: 0; }
  .search { padding: 10px; border-bottom: 1px solid var(--line); }
  .items { overflow: auto; max-height: 680px; padding: 4px 0 8px; }
  .mcu, .db { all: unset; box-sizing: border-box; width: 100%; cursor: pointer; display: flex; align-items: center; gap: 6px; }
  .mcu { padding: 10px 12px 3px; font-weight: 600; font-size: var(--fs-body); }
  .db { padding: 5px 12px 5px 24px; font-size: var(--fs-body); color: var(--muted); }
  .mcu:hover, .db:hover { background: var(--raised); }
  .mcu[aria-current='true'], .db[aria-current='true'] { background: var(--sel); color: var(--text); }
  .db[aria-current='true'] .nm { font-weight: 600; }
  .mcu:focus-visible, .db:focus-visible { outline: 2px solid var(--accent); outline-offset: -2px; }
  .nm { flex: 1; min-width: 0; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
  .tag { font-size: var(--fs-caption); font-weight: 500; padding: 0 6px; border-radius: var(--r-pill); background: var(--raised); color: var(--muted); white-space: nowrap; }
  .tag.ok { background: var(--ok-bg); color: var(--ok); }
  .tag.warn { background: var(--warn-bg); color: var(--warn); }
  .tag.dim { color: var(--faint); }
  .pad { padding: 10px 14px; }
  .detail { padding: 14px 18px; display: flex; flex-direction: column; gap: 12px; min-width: 0; }
  h3 { margin: 0; font-size: var(--fs-title); }
  .d-head { display: flex; flex-wrap: wrap; align-items: baseline; gap: 6px 10px; }
  .prov { display: flex; flex-wrap: wrap; align-items: center; gap: 8px; padding: 8px 12px; border-radius: var(--r-control); background: var(--raised); font-size: var(--fs-body); color: var(--muted); }
  .prov a { color: var(--accent); }
  .kv { display: grid; grid-template-columns: 112px minmax(0, 1fr); gap: 5px 12px; margin: 0; font-size: var(--fs-body); }
  .kv dt { color: var(--faint); }
  .kv dd { margin: 0; min-width: 0; }
  .line { display: block; }
  .chipbtn { margin-right: 10px; }
  .notes { margin: 0; white-space: pre-wrap; }
  .tbl { width: 100%; border-collapse: collapse; font-size: var(--fs-body); }
  .tbl th { text-align: left; font-weight: 500; color: var(--faint); font-size: var(--fs-small); padding: 6px 10px; border-bottom: 1px solid var(--line); white-space: nowrap; }
  .tbl td { padding: 5px 10px; border-bottom: 1px solid var(--line); vertical-align: top; }
  .tbl tr:last-child td { border-bottom: 0; }
  .tbl tr.power td { color: var(--faint); }
  .can { display: inline-block; font-size: var(--fs-small); padding: 0 6px; margin: 1px 4px 1px 0; border-radius: var(--r-tag); background: var(--raised); color: var(--muted); white-space: nowrap; }
  .can.caution { background: var(--warn-bg); color: var(--warn); }
  .can.opt { background: none; border: 1px solid var(--line); font-family: var(--mono); }
  .can.on { border: 1px solid var(--accent); color: var(--accent); background: var(--sel); font-weight: 600; }
  /* a picked feature: rows that can do it are tinted and say so (.can.on), the rest fade */
  .tbl tr.lit td { background: var(--sel); }
  .tbl tr.dim td { opacity: 0.45; }
  .anyline, .hint { margin: 0; }
  .hint { margin-top: 4px; }
  .pnote { display: block; color: var(--faint); font-size: var(--fs-small); }
  .pins-head { display: flex; align-items: center; gap: 8px; }
  .pins-head .eyebrow { margin-bottom: 0; }
  .eyebrow { font-size: var(--fs-caption); letter-spacing: 0.08em; text-transform: uppercase; color: var(--faint); font-weight: 600; margin-bottom: 6px; }
  .parts { display: grid; grid-template-columns: repeat(auto-fill, minmax(220px, 1fr)); gap: 8px; }
  .part { border: 1px solid var(--line); border-radius: var(--r-control); padding: 7px 10px; font-size: var(--fs-body); display: flex; flex-wrap: wrap; justify-content: space-between; gap: 2px 8px; }
  .part .pn { min-width: 0; }
  .part .pg { color: var(--muted); font-size: var(--fs-small); }
  .part .pnote { flex-basis: 100%; }
  .mono { font-family: var(--mono); }
  .small { font-size: var(--fs-small); }
  @media (max-width: 560px) {
    /* a phone: the pin table's chips wrap instead of running off the edge */
    .tbl .can { white-space: normal; overflow-wrap: anywhere; }
    .tbl td, .tbl th { padding: 5px 6px; }
  }
  @media (max-width: 760px) {
    .lib { grid-template-columns: minmax(0, 1fr); }
    .tree { border-right: 0; border-bottom: 1px solid var(--line); }
    .items { max-height: 260px; }
    .kv { grid-template-columns: 96px minmax(0, 1fr); }
  }
</style>
