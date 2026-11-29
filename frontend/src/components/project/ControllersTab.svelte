<script lang="ts">
  // The revision's controllers (mockup screen 4): one card per real board, with where each value comes from
  // ("project", "revision" or its "own"), what flashing it takes, its upload token and the firmware on it, its
  // sessions; put it on the bench, edit, delete.
  import ControllerEditor from './ControllerEditor.svelte';
  import TokenRow from '../TokenRow.svelte';
  import { api, type CtlSummary, type Level, type Profile, type Project, type ProjectController, type Revision } from '../../lib/api';
  import { bench } from '../../lib/bench.svelte';
  import { flashText, usbText, volts } from '../../lib/controllers';
  import { fwText } from '../../lib/firmware';
  import { fmtStarted } from '../../lib/format';
  import { uploads } from '../../lib/uploads.svelte';
  import { live } from '../../lib/live.svelte';
  import { KIND_WORDS, LEVEL_NAMES, ma, projectHref } from '../../lib/projects';
  import { scratchDialog } from '../../lib/scratch.svelte';

  let { project, rev, onchange }: { project: Project; rev: Revision; onchange: (p: Project) => void } = $props();

  let types = $state<CtlSummary[]>([]);
  let profiles = $state<Profile[]>([]);
  let editing = $state<number | 'new' | null>(null);
  let confirmDelete = $state<number | null>(null);
  let confirmSwitch = $state<number | null>(null);
  let busy = $state(false);
  let error = $state('');
  $effect(() => {
    api.controllers().then((t) => (types = t)).catch((e) => (error = (e as Error).message));
    api.profiles().then((p) => (profiles = p)).catch(() => {});
  });
  // the tokens: again when the controllers change (a new board has one)
  $effect(() => {
    void rev.controllers.length;
    uploads.refresh();
  });

  const recording = $derived(!!live.status?.session?.active);
  const powered = $derived(!!live.status?.ppk2.dut_power);
  const retired = $derived(rev.status === 'retired');
  const profileName = (id: number | null) => (id == null ? 'last used' : profiles.find((p) => p.id === id)?.name ?? `#${id}`);

  async function putOnBench(c: ProjectController, switchOff = false) {
    if (powered && !switchOff) return void (confirmSwitch = c.id);
    busy = true;
    error = '';
    try {
      if (switchOff) await api.setDut(false);
      await bench.put(c.id);
      await live.pollStatus();
      confirmSwitch = null;
      onchange(await api.project(project.id));
    } catch (e) {
      error = (e as Error).message;
    } finally {
      busy = false;
    }
  }
  async function remove(c: ProjectController) {
    try {
      onchange(await api.deleteProjectController(project.id, c.id));
    } catch (e) {
      error = (e as Error).message;
    }
  }
  function saved(p: Project) {
    editing = null;
    onchange(p);
    live.pollStatus().catch(() => {});
  }
</script>

{#snippet from(l: Level)}<span class="lvl" class:own={l !== 'project'}>{LEVEL_NAMES[l]}</span>{/snippet}

<div class="bar">
  <p class="muted small">{project.scratch ? 'The boards used in Scratch: one per library board, and a Generic board. Picking one again uses the same one.' : rev.single ? `${rev.name} is built on a bare chip or module: it has one controller.` : 'Each controller is one real board. The same firmware, built per controller.'}</p>
  <span class="spacer"></span>
  {#if project.scratch}<button class="btn primary" type="button" disabled={recording} onclick={() => scratchDialog.show()}>Put a board on the bench…</button>
  {:else if !retired && !rev.single}<button class="btn primary" type="button" disabled={editing === 'new'} onclick={() => (editing = 'new')}>Add controller</button>{/if}
</div>
{#if error}<div class="s-banner">{error}</div>{/if}
{#if editing === 'new'}
  <section class="panel s-card"><ControllerEditor {project} {rev} {types} {profiles} oncancel={() => (editing = null)} onsaved={saved} /></section>
{/if}

<div class="cards">
  {#each rev.controllers as c (c.id)}
    {#if editing === c.id}
      <section class="panel s-card wide"><ControllerEditor {project} {rev} ctl={c} {types} {profiles} oncancel={() => (editing = null)} onsaved={saved} /></section>
    {:else}
      <section class="panel card" class:on={c.on_bench} aria-label={c.name}>
        <div class="top"><h3>{c.name}</h3>{#if c.on_bench}<span class="bench">ON THE BENCH</span>{/if}</div>
        <div class="faint small">{c.type.kind === 'generic' ? 'no library entry: you set its voltage and max' : `${c.type.name} · ${KIND_WORDS[c.type.kind]}${c.type.mcu && c.type.mcu !== c.type.name ? ` · ${c.type.mcu}` : ''}`}</div>
        <dl class="kv">
          <dt>Power</dt><dd>{[c.power_input, volts(c.voltage_mv)].filter(Boolean).join(' · ')}{#if c.limit_mv}{' '}<span class="faint">(max {volts(c.limit_mv)})</span>{/if}</dd>
          <dt>Wake threshold</dt><dd>{ma(c.settings.wake_threshold_ua)} {@render from(c.from.wake_threshold_ua)}</dd>
          <dt>Log speed</dt><dd><a href={projectHref(project.id, 'logs', rev.id)} title="Set in Logs and buses">{c.settings.log_baud}</a> {@render from(c.from.log_baud)}</dd>
          <dt>Phase rules</dt><dd>{profileName(c.settings.profile_id)} {@render from(c.from.profile_id)}</dd>
          {#if c.type.kind !== 'generic'}<dt>Flash</dt><dd>{flashText(c.type.flash_family, c.type.default_power)}</dd>{/if}
          {#if c.type.flash_family && !retired}<dt>Upload token</dt><dd><TokenRow controllerId={c.id} name={c.name} compact /></dd>{/if}
          <dt>Firmware</dt><dd>{#if c.firmware}<span class="fw">{fwText(c.firmware, true)}</span><span class="sub">flashed {fmtStarted(c.firmware.at)}</span>{:else}<span class="faint">unknown: not flashed by the tracker</span>{/if}</dd>
          {#if c.type.usb[0]}<dt>USB</dt><dd>{usbText(c.type.usb[0])}</dd>{/if}
          <dt>Sessions</dt><dd>{#if c.sessions}<a href={`${projectHref(project.id, 'sessions', rev.id)}&controller=${c.id}`}>{c.sessions}</a>{:else}0{/if}</dd>
          {#if c.notes}<dt>Notes</dt><dd class="notes">{c.notes}</dd>{/if}
        </dl>
        {#if confirmSwitch === c.id}
          <div class="s-confirm">{bench.now?.controller.name ?? 'The board'} is powered. Switch it off and put {c.name} on the bench?
            <button class="btn small" type="button" disabled={busy} onclick={() => putOnBench(c, true)}>Switch off and change</button>
            <button class="btn small ghost" type="button" onclick={() => (confirmSwitch = null)}>Cancel</button>
          </div>
        {:else if confirmDelete === c.id}
          <div class="s-confirm">Delete {c.name}? Its sessions stay, without a controller.
            <button class="btn small danger" type="button" onclick={() => remove(c)}>Delete</button>
            <button class="btn small ghost" type="button" onclick={() => (confirmDelete = null)}>Cancel</button>
          </div>
        {:else}
          <div class="actions">
            {#if !c.on_bench && !retired}<button class="btn small" type="button" disabled={busy || recording} title={recording ? 'A session is recording' : ''} onclick={() => putOnBench(c)}>Put on the bench</button>{/if}
            <button class="btn small ghost" type="button" onclick={() => (editing = c.id)}>Edit</button>
            {#if !c.on_bench}<button class="btn small ghost" type="button" onclick={() => (confirmDelete = c.id)}>Delete</button>{/if}
          </div>
        {/if}
      </section>
    {/if}
  {:else}
    {#if editing !== 'new'}<div class="panel s-empty">{project.scratch ? 'No boards used in Scratch yet. Put one on the bench: a Generic board or one from the library.' : `No controllers in ${rev.name} yet. Add the boards this revision runs on, from the controller library.`}</div>{/if}
  {/each}
</div>
<p class="small faint">"project" means the value comes from the project, "revision" from {rev.name}, "own" from the controller itself. Each board has its own upload token: an upload with it is for that board, and asks to switch the bench to it when it isn't there. Settings › <a href="#/settings/firmware">Firmware upload</a> shows the platformio.ini for each.{retired ? ` ${rev.name} is retired: its boards' tokens don't work.` : ''}</p>

<style>
  .bar { display: flex; align-items: center; gap: 10px; flex-wrap: wrap; }
  .bar p { margin: 0; }
  .cards { display: grid; grid-template-columns: repeat(auto-fill, minmax(300px, 1fr)); gap: 12px; }
  .wide { grid-column: 1 / -1; }
  .card { padding: 14px 16px; display: flex; flex-direction: column; gap: 8px; }
  .card.on { border-color: var(--ok); }
  .top { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; }
  h3 { margin: 0; font-size: var(--fs-heading); }
  .kv { display: grid; grid-template-columns: 110px minmax(0, 1fr); gap: 4px 10px; font-size: var(--fs-body); margin: 0; }
  .kv dt { color: var(--faint); }
  .kv dd { margin: 0; min-width: 0; }
  .notes { white-space: pre-wrap; }
  .lvl { font-size: var(--fs-caption); color: var(--faint); background: var(--raised); border-radius: var(--r-tag); padding: 0 5px; margin-left: 4px; font-weight: 600; }
  .lvl.own { color: var(--accent); background: var(--sel); }
  .actions { display: flex; gap: 8px; flex-wrap: wrap; margin-top: auto; }
  .bench { font-size: var(--fs-caption); font-weight: 700; color: var(--ok); background: var(--ok-bg); border-radius: var(--r-tag); padding: 1px 5px; letter-spacing: 0.04em; }
  .faint { color: var(--faint); }
  .sub { display: block; color: var(--faint); font-size: var(--fs-small); }
</style>
