<script lang="ts">
  // Hardware › Power: do the parts of this revision get a supply and an I2C voltage they take? (#102, voltages.py)
  // The power tree (power input → the board's 3V3 → your PCB's rails → parts) or the I2C tree (the controller's pins
  // → bus → switch port → part, a level shifter as a step), Power | I2C remembered per browser; beside it the checks
  // for the board picked. A warning can be marked fine with a reason (a grey line, back when the part's rails or place
  // change), and says where it's mended: Fix in Sensors opens the parts editor, Fix in Power this panel's editor
  // (PowerEditor: your PCB's rails and the I2C pull-ups). Checked from the design only. Not in Scratch.
  import PowerEditor from './PowerEditor.svelte';
  import PowerTree from './PowerTree.svelte';
  import { api, type PowerView, type Revision, type VoltCheck } from '../../lib/api';
  import { powerView } from '../../lib/powerview.svelte';

  let { rev, onfixsensors }: { rev: Revision; onfixsensors: () => void } = $props();

  let v = $state<PowerView | null>(null);
  let error = $state('');
  let editing = $state(false);
  let dirty = $state(false);
  let pick = $state(0);
  /** The check being marked fine, and the reason typed. */
  let fineFor = $state<string | null>(null);
  let reason = $state('');
  let busy = $state(false);

  $effect(() => {
    void rev; // the project was loaded again: its sensors or controllers may have changed
    api.powerDesign(rev.id).then((x) => { v = x; error = ''; }).catch((e) => (error = (e as Error).message));
  });

  const boards = $derived(v?.boards.filter((b) => b.kind !== 'generic') ?? []);
  const generic = $derived(v?.boards.filter((b) => b.kind === 'generic') ?? []);
  const board = $derived(boards[Math.min(pick, boards.length - 1)] ?? null);
  const checks = $derived(board?.checks ?? []);
  const warns = $derived(checks.filter((c) => c.level === 'warn' && c.fine == null));
  const unticked = $derived(v?.rails.filter((r) => r.source === 'agent' && !r.checked).length ?? 0);
  const hasI2c = $derived(!!board?.i2c.length);
  const tree = $derived(board ? (powerView.mode === 'i2c' ? board.i2c : board.power) : []);

  const key = (c: VoltCheck) => `${c.code}:${c.ref ?? ''}:${c.message}`;
  const n = (k: number, w: string) => `${k} ${w}${k === 1 ? '' : 's'}`;
  const cap = $derived.by(() => {
    if (!v) return '';
    const own = v.rails.length ? `${n(v.rails.length, 'rail')} of your PCB` : "only the board's rails";
    return board ? `${own} · ${warns.length ? n(warns.length, 'warning') : 'no warnings'} on the ${board.name}` : own;
  });

  function fix(c: VoltCheck) {
    if (c.fix === 'power') editing = true;
    else onfixsensors();
  }
  async function saveFine(c: VoltCheck, why: string | null) {
    busy = true;
    error = '';
    try {
      v = await api.setPowerFine(rev.id, c, why);
      fineFor = null;
    } catch (e) {
      error = (e as Error).message;
    } finally {
      busy = false;
    }
  }
  function close() {
    editing = false;
    dirty = false;
  }
</script>

<section class="panel" id="power" aria-label="Power">
  <div class="panel-head">
    <h2>Power</h2>
    <span class="cap">{cap}</span>
    <span class="spacer"></span>
    {#if !editing && boards.length}
      <div class="seg" role="group" aria-label="Show">
        <button type="button" aria-pressed={powerView.mode === 'power'} onclick={() => powerView.set('power')}>Power</button>
        <button type="button" aria-pressed={powerView.mode === 'i2c'} onclick={() => powerView.set('i2c')}>I2C</button>
      </div>
    {/if}
    {#if editing}<button class="btn" type="button" onclick={close}>{dirty ? 'Cancel' : 'Done'}</button>
    {:else if v}<button class="btn" type="button" onclick={() => (editing = true)}>Edit</button>{/if}
  </div>
  {#if error}<div class="s-banner in">{error}</div>{/if}
  {#if !v}
    {#if !error}<p class="body faint">Loading…</p>{/if}
  {:else if editing}
    <PowerEditor {rev} view={v} {board} bind:dirty onsaved={(x) => { v = x; close(); }} />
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
        <div class="s-banner warn">{unticked === 1 ? '1 rail' : `${unticked} rails`} by an agent {unticked === 1 ? "isn't" : "aren't"} checked yet. <button class="btn small" type="button" onclick={() => (editing = true)}>Check them</button></div>
      {/if}
      {#if board}
        <div class="two">
          <div class="view">
            {#if powerView.mode === 'i2c' && !hasI2c}
              <p class="small faint">No I2C parts on {rev.name}: nothing to check on a bus.</p>
            {:else}
              <PowerTree nodes={tree} />
            {/if}
            {#if v.gone.length}<p class="small faint">Gone since {v.before}: {v.gone.map((g) => g.name + (g.part ? ` (${g.part})` : '')).join(', ')}.</p>{/if}
            {#if !v.rails.length && !v.pullups.length}
              <p class="small faint">Nothing about your PCB's own rails or pull-ups yet: parts without a rail are taken to be on {board.io ?? "the controller's 3V3"}. Edit adds them; an agent can fill them from the schematic (MCP <span class="mono">set_rail_map</span>, with library edits allowed in Settings → Agents).</p>
            {/if}
            {#if generic.length}<p class="small faint">{generic.map((g) => g.controllers.join(', ')).join(', ')}: a Generic board, not checked.</p>{/if}
          </div>
          <div class="side">
            <h3>Checks on the {board.name}</h3>
            <div class="checks">
              {#if !warns.length}
                <div class="ck ok"><span class="ic" aria-hidden="true">✓</span><span>Every part checked fits its rails and its bus on the {board.name}.</span></div>
              {/if}
              {#each checks as c (key(c))}
                <div class="ck" class:note={c.level === 'note'} class:fine={c.fine != null}>
                  <span class="ic" aria-hidden="true">{c.fine != null ? '–' : c.level === 'warn' ? '⚠' : 'i'}</span>
                  <div class="what">
                    <span>{c.message}</span>
                    {#if c.fine != null}
                      <span class="why">Marked fine: {c.fine} <button class="btn small ghost" type="button" disabled={busy} onclick={() => saveFine(c, null)}>Undo</button></span>
                    {:else if fineFor === key(c)}
                      <form class="fineform" onsubmit={(e) => { e.preventDefault(); if (reason.trim()) void saveFine(c, reason.trim()); }}>
                        <input class="input sm" bind:value={reason} maxlength="200" placeholder="Why it's fine here" aria-label="Why it's fine here" />
                        <button class="btn small primary" type="submit" disabled={busy || !reason.trim()}>Save</button>
                        <button class="btn small ghost" type="button" onclick={() => (fineFor = null)}>Cancel</button>
                      </form>
                    {:else if c.fix || (c.level === 'warn' && c.ref)}
                      <span class="acts">
                        {#if c.fix}<button class="btn small ghost" type="button" onclick={() => fix(c)}>Fix in {c.fix === 'power' ? 'Power' : 'Sensors'}</button>{/if}
                        {#if c.level === 'warn' && c.ref}<button class="btn small ghost" type="button" onclick={() => { fineFor = key(c); reason = ''; }}>It's fine…</button>{/if}
                      </span>
                    {/if}
                  </div>
                </div>
              {/each}
            </div>
            <p class="small faint">From the design only: the sensor and controller libraries' datasheet ranges, nothing measured.</p>
          </div>
        </div>
      {:else}
        <p class="small faint">{generic.length ? 'A Generic board has no library entry, so no rails to check.' : `${rev.name} has no controllers yet: add one above to see its rails and checks.`}</p>
      {/if}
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
  .small, .view p { margin: 0; }
  .two { display: flex; flex-wrap: wrap; gap: 16px; align-items: flex-start; }
  .view { flex: 3 1 320px; min-width: 0; display: flex; flex-direction: column; gap: 10px; }
  .side { flex: 2 1 240px; min-width: 0; display: flex; flex-direction: column; gap: 8px; }
  h3 { margin: 0; font-size: var(--fs-body); font-weight: 600; }
  .checks { display: flex; flex-direction: column; gap: 10px; font-size: var(--fs-body); }
  .ck { display: grid; grid-template-columns: 16px minmax(0, 1fr); gap: 6px; }
  .ck .ic { color: var(--warn); font-weight: 700; }
  .ck.ok .ic { color: var(--ok); }
  .ck.note .ic { color: var(--muted); }
  .ck.fine, .ck.fine .ic { color: var(--faint); }
  .what { display: flex; flex-direction: column; gap: 4px; min-width: 0; }
  .acts { display: flex; flex-wrap: wrap; gap: 6px; }
  .why { font-size: var(--fs-small); }
  .fineform { display: flex; flex-wrap: wrap; gap: 6px; align-items: center; }
  .fineform .input { flex: 1 1 160px; width: auto; }
  .sm { min-height: 30px; padding: 0 8px; font-size: var(--fs-body); }
</style>
