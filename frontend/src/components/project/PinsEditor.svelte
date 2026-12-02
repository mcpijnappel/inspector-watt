<script lang="ts">
  // The pin map's editor (Hardware › Pins › Edit): one row per use: the pin, what it's for here, its kind (an
  // interrupt says whether it wakes the board), the parts it serves and a note. An agent's row says "by agent" with a
  // tick box: ticked, a person checked it. A wide table that scrolls sideways on a phone: editing is bench-PC work.
  import { api, PIN_KINDS, type PinMapView, type PinUse, type Revision } from '../../lib/api';
  import { KIND_NAMES } from '../../lib/pinmap';

  type Props = { rev: Revision; map: PinMapView; start: PinUse[]; startDirty: boolean; dirty: boolean; onsaved: (v: PinMapView) => void };
  let { rev, map, start, startDirty, dirty = $bindable(), onsaved }: Props = $props();

  // svelte-ignore state_referenced_locally
  let rows = $state<PinUse[]>(start.length ? start : [empty()]);
  let busy = $state(false);
  let error = $state('');

  /** Every pin name of the revision's boards, in the first board's order. */
  const choices = $derived([...new Set(map.boards.flatMap((b) => b.pins.map((p) => p.pin)))]);
  /** With one board, its GPIO next to the pin; with several they differ per board (the view shows each). */
  const gpioOf = (pin: string) => (map.boards.length === 1 ? (map.boards[0].pins.find((p) => p.pin === pin)?.gpio ?? '') : '');

  function empty(): PinUse {
    return { pin: '', name: '', kind: 'output', for: [], notes: '' };
  }
  function changed() {
    dirty = true;
  }
  function toggle(r: PinUse, id: string, on: boolean) {
    r.for = on ? [...r.for, id] : r.for.filter((x) => x !== id);
    changed();
  }
  const forText = (r: PinUse) => r.for.map((i) => map.sensors.find((s) => s.id === i)?.label ?? i).join(', ');

  async function save() {
    const bad = rows.find((r) => !r.pin.trim() || !r.name.trim());
    if (bad) return void (error = bad.name.trim() ? `${bad.name}: which pin?` : `${bad.pin || 'A row'}: give it a name (SDA, Sensor power, …)`);
    busy = true;
    error = '';
    try {
      const v = await api.setPins(rev.id, rows.map((r) => ({ ...r, pin: r.pin.trim(), name: r.name.trim(), ...(r.kind === 'interrupt' ? {} : { wake: undefined }) })));
      dirty = false;
      onsaved(v);
    } catch (e) {
      error = (e as Error).message;
    } finally {
      busy = false;
    }
  }
</script>

<p class="muted small intro">One row per use: what a pin does on {rev.name}. Every controller of {rev.name} shares this map; the GPIO behind each pin and the checks come from the library, per board.</p>
<div class="s-tablewrap">
  <table class="s-table uses">
    <thead><tr><th>Pin</th><th>Name</th><th>Kind</th><th>For</th><th>Notes</th><th>Checked</th><th></th></tr></thead>
    <tbody>
      {#each rows as r, i (i)}
        <tr class:agent={r.source === 'agent' && !r.checked}>
          <td>
            {#if choices.length}
              <select class="input sm mono pin" bind:value={r.pin} onchange={changed} aria-label="Pin">
                <option value="" disabled>pin</option>
                {#each choices as p (p)}<option value={p}>{p}{gpioOf(p) ? ` · ${gpioOf(p)}` : ''}</option>{/each}
                {#if r.pin && !choices.includes(r.pin)}<option value={r.pin}>{r.pin} (not on these boards)</option>{/if}
              </select>
            {:else}
              <input class="input sm mono pin" bind:value={r.pin} oninput={changed} maxlength="24" placeholder="D4" aria-label="Pin" />
            {/if}
          </td>
          <td><input class="input sm" bind:value={r.name} oninput={changed} maxlength="40" placeholder="SDA" aria-label="Name" /></td>
          <td class="kind">
            <select class="input sm" bind:value={r.kind} onchange={changed} aria-label="Kind">
              {#each PIN_KINDS as k (k)}<option value={k}>{KIND_NAMES[k]}</option>{/each}
            </select>
            {#if r.kind === 'interrupt'}<label class="check wake"><input type="checkbox" bind:checked={r.wake} onchange={changed} /> wakes the board</label>{/if}
          </td>
          <td>
            {#if map.sensors.length}
              <details class="for">
                <summary class="input sm">{forText(r) || '–'}</summary>
                <div class="popover menu">
                  {#each map.sensors as s (s.id)}<label class="check"><input type="checkbox" checked={r.for.includes(s.id)} onchange={(e) => toggle(r, s.id, (e.target as HTMLInputElement).checked)} /> {s.label}</label>{/each}
                </div>
              </details>
            {:else}<span class="faint">no parts</span>{/if}
          </td>
          <td><input class="input sm" bind:value={r.notes} oninput={changed} maxlength="300" aria-label="Notes" /></td>
          <td>
            {#if r.source === 'agent'}
              <label class="check" title={r.agent ? `Written by ${r.agent}` : 'Written by an agent'}><input type="checkbox" bind:checked={r.checked} onchange={changed} /> by agent</label>
            {:else}<span class="faint">–</span>{/if}
          </td>
          <td><button class="btn small ghost" type="button" aria-label="Remove" onclick={() => { rows.splice(i, 1); changed(); }}>×</button></td>
        </tr>
      {/each}
    </tbody>
  </table>
</div>
<div class="s-foot">
  <button class="btn small" type="button" onclick={() => { rows.push(empty()); changed(); }}>Add use</button>
  <span class="spacer"></span>
  {#if error}<span class="error">{error}</span>{/if}
  {#if dirty}
    <button class="btn small ghost" type="button" onclick={() => { rows = start.length ? start.map((u) => ({ ...u, for: [...u.for] })) : [empty()]; dirty = startDirty; error = ''; }}>Undo</button>
    <button class="btn small primary" type="button" disabled={busy} onclick={save}>Save pin map</button>
  {/if}
</div>
<p class="small faint note">An interrupt that wakes the board is checked against the pins that can wake it; an analog input against the ADC pins. Agents can fill this map too (MCP <span class="mono">set_pin_map</span>, with library edits allowed in Settings → Agents); what they write stays "by agent" until you tick it. The logic analyzer's channels stay in its own settings.</p>

<style>
  .intro, .note { padding: 10px 16px; margin: 0; }
  .small { font-size: var(--fs-small); }
  .uses { min-width: 780px; }
  .uses td { vertical-align: middle; }
  .sm { min-height: 30px; padding: 0 8px; font-size: var(--fs-body); width: auto; max-width: 100%; }
  .pin { width: 130px; }
  td input.input.sm { width: 100%; min-width: 120px; }
  .kind { white-space: nowrap; }
  .wake { display: inline-flex; margin-left: 8px; font-size: var(--fs-small); min-height: 0; gap: 6px; }
  .for { position: relative; }
  .for summary { display: flex; align-items: center; min-width: 120px; max-width: 220px; cursor: pointer; list-style: none; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
  .for summary::-webkit-details-marker { display: none; }
  .menu { top: calc(100% + 4px); left: 0; padding: 8px 12px; min-width: 200px; display: flex; flex-direction: column; gap: 2px; }
  tr.agent td { background: var(--warn-bg); }
  .faint { color: var(--faint); }
</style>
