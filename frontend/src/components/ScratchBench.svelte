<script lang="ts">
  // "Put a board on the bench in Scratch": Generic board on top (no library entry: you set its voltage and max), then a
  // search box with "+ Create a board…" right beside it (it stays in view however long the library gets), then the
  // library's dev boards. Scratch keeps one controller per library board (api: POST /api/scratch/board), so picking a
  // board again uses the same one. A powered board is switched off first, after asking; nothing switches on by itself.
  // Not while recording. Afterwards Scratch's Live opens.
  import { untrack } from 'svelte';
  import ControllerForm from './settings/ControllerForm.svelte';
  import { api, type Ctl, type CtlBody, type CtlSummary, type Project } from '../lib/api';
  import { bench } from '../lib/bench.svelte';
  import { copyOf, range, volts } from '../lib/controllers';
  import { live } from '../lib/live.svelte';
  import { parseMv } from '../lib/projects';
  import { projects } from '../lib/projectlist.svelte';
  import { tabHref } from '../lib/router.svelte';
  import { scratchDialog, scratchProject } from '../lib/scratch.svelte';

  let list = $state<CtlSummary[]>([]);
  let scratch = $state<Project | null>(null);
  let q = $state('');
  let voltsText = $state('3.30');
  let maxText = $state('3.60');
  let creating = $state<CtlBody | null>(null);
  let confirm = $state<{ type_id: number | null; label: string } | null>(null);
  let busy = $state(false);
  let error = $state('');

  const recording = $derived(!!live.status?.session?.active);
  const boards = $derived(list.filter((c) => c.kind === 'board'));
  const shown = $derived.by(() => {
    const words = q.trim().toLowerCase().split(/\s+/).filter(Boolean);
    return boards.filter((c) => words.every((w) => `${c.name} ${c.vendor} ${c.mcu ?? ''} ${c.footprint}`.toLowerCase().includes(w)));
  });
  /** Scratch's controllers, by library entry (null: its Generic board). */
  const mine = $derived(new Map((scratch?.revisions[0]?.controllers ?? []).map((c) => [c.type_id, c])));

  $effect(() => untrack(() => {
    bench.ensure();
    api.controllers().then((l) => (list = l)).catch((e) => (error = (e as Error).message));
    projects.load().then(async () => {
      const s = scratchProject();
      if (!s) return void (error = 'The built-in Scratch project is missing: the api needs its update.');
      scratch = await api.project(s.id);
      const g = scratch.revisions[0]?.controllers.find((c) => c.type_id == null);
      if (g) {
        voltsText = (g.voltage_mv / 1000).toFixed(2);
        if (g.limit_mv) maxText = (g.limit_mv / 1000).toFixed(2);
      }
    }).catch((e) => (error = (e as Error).message));
  }));

  /** The input the PPK2 usually feeds: the battery input, else a 3.3 V one, else the only one. */
  function inputText(c: CtlSummary): string {
    const ins = c.power_inputs ?? [];
    const p = ins.find((x) => x.charger) ?? ins.find((x) => /3v3/i.test(x.name)) ?? (ins.length === 1 ? ins[0] : undefined);
    return p ? [p.name, range(p)].filter(Boolean).join(' ') : '';
  }
  function hint(c: CtlSummary): string {
    const used = mine.get(c.id);
    return [c.vendor.replace(/ Studio$/, ''), inputText(c), c.flash_family ? '' : 'no flash yet',
      used && used.id === bench.controllerId ? 'on the bench' : used ? 'in Scratch' : ''].filter(Boolean).join(' · ');
  }

  async function put(type_id: number | null, label: string, switchOff = false) {
    error = '';
    let body: { type_id: number | null; voltage_mv?: number; max_mv?: number } = { type_id };
    if (type_id == null) {
      const v = parseMv(voltsText), m = parseMv(maxText);
      if (!Number.isFinite(v) || !Number.isFinite(m)) return void (error = 'Give the voltage and the max in V, e.g. 3.3 and 3.6.');
      if (v > m) return void (error = 'The voltage is above the max.');
      body = { type_id, voltage_mv: v, max_mv: m };
    }
    if (bench.powered && !switchOff) return void (confirm = { type_id, label });
    busy = true;
    try {
      const c = await api.scratchBoard(body);
      await bench.switchTo(c.id, switchOff && !!bench.powered);
      projects.refresh();
      const s = scratchProject();
      scratchDialog.close();
      if (s) location.hash = tabHref(s.id, 'live');
    } catch (e) {
      error = (e as Error).message;
      confirm = null;
    } finally {
      busy = false;
    }
  }

  async function create() {
    const words = q.trim().toLowerCase();
    const from = (words && shown[0]) || boards.find((c) => c.name === 'XIAO ESP32C6') || boards[0];
    if (!from) return void (creating = { kind: 'board', name: '', based_on: '', pins: [] });
    try {
      const full = await api.controller(from.id);
      creating = copyOf(full.body, `${full.body.name} (mine)`);
    } catch (e) {
      error = (e as Error).message;
    }
  }
  async function created(c: Ctl) {
    creating = null;
    list = await api.controllers().catch(() => list);
    await put(c.id, c.name);
  }

  function onkey(e: KeyboardEvent) {
    if (e.key === 'Escape' && !creating && !busy) {
      e.preventDefault();
      scratchDialog.close();
    }
  }
</script>

<svelte:window onkeydown={onkey} />

<div class="backdrop" role="presentation" onpointerdown={(e) => e.target === e.currentTarget && !creating && scratchDialog.close()}>
  <div class="dialog panel" role="dialog" aria-modal="true" aria-labelledby="scratch-title">
    <div class="panel-head">
      <h2 id="scratch-title">Put a board on the bench <span class="muted">· Scratch</span></h2>
      <span class="spacer"></span>
      <button class="btn small ghost icon" type="button" aria-label="Close" onclick={() => scratchDialog.close()}>×</button>
    </div>
    <div class="body">
      <p class="small muted lead">For a quick test with a board that isn't part of a project. Its sessions land in Scratch; move one to a project later.</p>
      {#if confirm}
        <div class="confirm" role="alert">
          <p>{bench.now?.label ?? 'The board'} is powered. Switch it off and put <strong>{confirm.label}</strong> on the bench?</p>
          <div class="row">
            <button class="btn primary" type="button" disabled={busy} onclick={() => confirm && put(confirm.type_id, confirm.label, true)}>Switch off and put on the bench</button>
            <button class="btn ghost" type="button" onclick={() => (confirm = null)}>Cancel</button>
          </div>
        </div>
      {/if}
      {#if recording}<p class="warnline">A session is recording: stop it to change the board on the bench.</p>{/if}
      {#if error}<p class="error">{error}</p>{/if}

      <section class="generic" aria-labelledby="generic-title">
        <div class="gtxt">
          <h3 id="generic-title">Generic board</h3>
          <span class="sub">No library entry: you set the supply voltage and the max. Nothing goes above the max.</span>
        </div>
        <div class="gform">
          <label class="field">Voltage<span class="input-unit"><input type="text" inputmode="decimal" bind:value={voltsText} aria-label="Generic board voltage" /><span class="muted">V</span></span></label>
          <label class="field">Max<span class="input-unit"><input type="text" inputmode="decimal" bind:value={maxText} aria-label="Generic board max voltage" /><span class="muted">V</span></span></label>
          <button class="btn primary" type="button" disabled={busy || recording || !!confirm} onclick={() => put(null, 'Generic board')}>Put on the bench</button>
        </div>
        {#if mine.get(null)}<span class="sub">{mine.get(null)?.id === bench.controllerId ? 'On the bench now' : 'In Scratch'} at {volts(mine.get(null)!.voltage_mv)}, max {volts(mine.get(null)!.limit_mv ?? 0)}</span>{/if}
      </section>

      <div class="searchrow">
        <input class="input search" type="search" bind:value={q} placeholder={`Search ${boards.length || ''} library boards`} aria-label="Search the library's boards" />
        <button class="btn" type="button" disabled={busy} onclick={create}>+ Create a board…</button>
      </div>

      <div class="list" role="list" aria-label="Library boards">
        {#each shown as c (c.id)}
          <div role="listitem">
            <button type="button" class="item" disabled={busy || recording || !!confirm} onclick={() => put(c.id, c.name)}>
              <span class="txt"><b>{c.name}</b><span class="sub">{hint(c)}</span></span>
              <span class="go" aria-hidden="true">Put on the bench</span>
            </button>
          </div>
        {:else}
          <p class="sub pad">{list.length ? `No board matches “${q.trim()}”. Create it with + Create a board…` : 'Loading the library…'}</p>
        {/each}
      </div>
    </div>
  </div>
</div>

{#if creating}
  <ControllerForm start={creating} copyFrom {list} onclose={() => (creating = null)} onsaved={created} />
{/if}

<style>
  .backdrop { position: fixed; inset: 0; z-index: 90; background: var(--backdrop); display: flex; align-items: flex-start; justify-content: center; padding: 6vh 12px; }
  .dialog { width: min(560px, 100%); max-height: 88vh; display: flex; flex-direction: column; box-shadow: var(--shadow); }
  .panel-head h2 { font-family: var(--display); font-size: var(--fs-title); }
  .panel-head h2 .muted { font-family: var(--font); font-size: var(--fs-heading); font-weight: 500; }
  .body { overflow: auto; padding: 14px 16px 16px; display: flex; flex-direction: column; gap: 12px; min-height: 0; }
  .body > * { flex-shrink: 0; }
  p { margin: 0; }
  .small { font-size: var(--fs-small); }
  .sub { display: block; font-size: var(--fs-small); color: var(--muted); }
  .warnline { font-size: var(--fs-body); color: var(--warn); }
  .generic { display: flex; flex-direction: column; gap: 10px; padding: 12px 14px; border: 1px solid var(--accent); border-radius: var(--r-panel); background: var(--sel); }
  .gtxt { display: flex; flex-direction: column; gap: 2px; }
  h3 { margin: 0; font-size: var(--fs-heading); font-weight: 600; }
  .gform { display: flex; align-items: flex-end; gap: 10px; flex-wrap: wrap; }
  .gform .field { width: 110px; }
  .searchrow { display: flex; gap: 8px; align-items: center; position: sticky; top: -14px; background: var(--panel); padding: 6px 0; z-index: 1; }
  .search { flex: 1 1 auto; min-width: 0; }
  .list { display: flex; flex-direction: column; border: 1px solid var(--line); border-radius: var(--r-control); overflow: hidden; }
  .list > div + div { border-top: 1px solid var(--line); }
  .item { all: unset; box-sizing: border-box; width: 100%; display: flex; align-items: center; gap: 10px; min-height: 48px; padding: 8px 12px; cursor: pointer; }
  .item:hover:not(:disabled), .item:focus-visible { background: var(--raised); }
  .item:focus-visible { outline: 2px solid var(--accent); outline-offset: -2px; }
  .item:disabled { opacity: 0.55; cursor: default; }
  .txt { flex: 1; min-width: 0; display: flex; flex-direction: column; gap: 2px; }
  .txt b { font-weight: 600; }
  .go { font-size: var(--fs-small); font-weight: 600; color: var(--accent); white-space: nowrap; }
  .confirm { display: flex; flex-direction: column; gap: 8px; padding: 12px 14px; border: 1px solid var(--line); border-radius: var(--r-control); background: var(--raised); }
  .row { display: flex; gap: 8px; flex-wrap: wrap; }
  .pad { padding: 12px; }
  @media (max-width: 720px) {
    .backdrop { padding: 0; }
    .dialog { max-height: 100vh; height: 100%; border-radius: 0; }
    .go { display: none; }
    .gform { display: grid; grid-template-columns: minmax(0, 1fr) minmax(0, 1fr); }
    .gform .field { width: auto; }
    .gform .btn { grid-column: 1 / -1; }
  }
</style>
