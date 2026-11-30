<script lang="ts">
  // Hardware › Controllers: one row per real board of the revision, with Put on the bench. A row opens its details
  // below it: where each value comes from ("project", "revision" or its "own"), what flashing it takes, its upload
  // token and the firmware on it, its sessions, Edit and Delete. "Add controller" and Edit open the form in place.
  import ControllerEditor from './ControllerEditor.svelte';
  import TokenRow from '../TokenRow.svelte';
  import { api, type CtlSummary, type Level, type Profile, type Project, type ProjectController, type Revision } from '../../lib/api';
  import { bench } from '../../lib/bench.svelte';
  import { flashText, range, usbText, volts } from '../../lib/controllers';
  import { fwText } from '../../lib/firmware';
  import { fmtStarted } from '../../lib/format';
  import { uploads } from '../../lib/uploads.svelte';
  import { live } from '../../lib/live.svelte';
  import { KIND_WORDS, LEVEL_NAMES, ma, projectHref } from '../../lib/projects';
  import { scratchDialog } from '../../lib/scratch.svelte';

  let { project, rev, onchange }: { project: Project; rev: Revision; onchange: (p: Project) => void } = $props();

  let types = $state<CtlSummary[]>([]);
  let profiles = $state<Profile[]>([]);
  /** The row opened (its details), and the form open: a controller's id or a new one. */
  let open = $state<number | null>(null);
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
  function powerText(c: ProjectController): string {
    const inp = c.inputs.find((p) => p.name === c.power_input);
    return [c.power_input, inp ? range(inp) : c.limit_mv ? `up to ${volts(c.limit_mv)}` : ''].filter(Boolean).join(' · ') || '–';
  }

  async function putOnBench(c: ProjectController, switchOff = false) {
    if (powered && !switchOff) return void (confirmSwitch = c.id);
    busy = true;
    error = '';
    try {
      await bench.switchTo(c.id, switchOff);
      confirmSwitch = null;
      onchange(await api.project(project.id));
    } catch (e) {
      error = (e as Error).message;
    } finally {
      busy = false;
    }
  }
  async function remove(c: ProjectController) {
    confirmDelete = null;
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
  function toggle(c: ProjectController) {
    open = open === c.id ? null : c.id;
    editing = null;
    confirmDelete = null;
  }
</script>

{#snippet from(l: Level)}<span class="lvl" class:own={l !== 'project'}>{LEVEL_NAMES[l]}</span>{/snippet}

<section class="panel" id="controllers" aria-label={project.scratch ? 'Boards' : 'Controllers'}>
  <div class="panel-head">
    <h2>{project.scratch ? 'Boards' : 'Controllers'}</h2>
    <span class="cap">{project.scratch ? 'used in Scratch: one per library board, and a Generic board' : `the real boards of ${rev.name}${rev.single ? ': a bare chip or module, so just one' : ''}`}</span>
    <span class="spacer"></span>
    {#if project.scratch}<button class="btn" type="button" disabled={recording} onclick={() => scratchDialog.show()}>Put a board on the bench…</button>
    {:else if !retired && !rev.single}<button class="btn" type="button" disabled={editing === 'new'} onclick={() => { editing = 'new'; open = null; }}>+ Add controller</button>{/if}
  </div>
  {#if error}<div class="s-banner in">{error}</div>{/if}
  {#if editing === 'new'}
    <div class="formbox"><ControllerEditor {project} {rev} {types} {profiles} oncancel={() => (editing = null)} onsaved={saved} /></div>
  {/if}
  {#if rev.controllers.length}
    <div class="s-tablewrap">
      <table class="s-table ctls">
        <thead><tr><th scope="col">{project.scratch ? 'Board' : 'Controller'}</th><th scope="col">Library board</th><th scope="col" class="wide">Power</th><th scope="col" class="wide">Upload token</th><th scope="col"><span class="sr-only">Bench</span></th></tr></thead>
        <tbody>
          {#each rev.controllers as c (c.id)}
            <tr class="ctl" class:open={open === c.id}>
              <td><button class="name" type="button" aria-expanded={open === c.id} onclick={() => toggle(c)}>
                <svg width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M9 6l6 6-6 6"></path></svg>{c.name}</button></td>
              <td>{c.type.name}</td>
              <td class="mono wide">{powerText(c)}</td>
              <td class="wide">{#if c.type.flash_family && !retired && uploads.of(c.id)}<span class="mono">set</span>{:else}<span class="faint">none</span>{/if}</td>
              <td class="act">
                {#if c.on_bench}<span class="pill ok">on the bench</span>
                {:else if !retired}<button class="btn small" type="button" disabled={busy || recording} title={recording ? 'A session is recording: stop it first' : ''} onclick={() => putOnBench(c)}>Put on the bench</button>{/if}
              </td>
            </tr>
            {#if confirmSwitch === c.id}
              <tr class="more"><td colspan="5"><div class="s-confirm">{bench.now?.controller.name ?? 'The board'} is powered. Switch it off and put {c.name} on the bench?
                <button class="btn small" type="button" disabled={busy} onclick={() => putOnBench(c, true)}>Switch off and change</button>
                <button class="btn small ghost" type="button" onclick={() => (confirmSwitch = null)}>Cancel</button>
              </div></td></tr>
            {/if}
            {#if open === c.id}
              <tr class="more"><td colspan="5">
                {#if editing === c.id}
                  <ControllerEditor {project} {rev} ctl={c} {types} {profiles} oncancel={() => (editing = null)} onsaved={saved} />
                {:else}
                  <dl class="kv">
                    <dt>What it is</dt><dd>{c.type.kind === 'generic' ? 'no library entry: you set its voltage and max' : `${c.type.name} · ${KIND_WORDS[c.type.kind]}${c.type.mcu && c.type.mcu !== c.type.name ? ` · ${c.type.mcu}` : ''}`}</dd>
                    <dt>Power</dt><dd>{[c.power_input, volts(c.voltage_mv)].filter(Boolean).join(' · ')}{#if c.limit_mv}{' '}<span class="faint">(max {volts(c.limit_mv)})</span>{/if}</dd>
                    <dt>Wake threshold</dt><dd>{ma(c.settings.wake_threshold_ua)} {@render from(c.from.wake_threshold_ua)}</dd>
                    <dt>Log speed</dt><dd>{c.settings.log_baud} {@render from(c.from.log_baud)}</dd>
                    <dt>Phase rules</dt><dd>{profileName(c.settings.profile_id)} {@render from(c.from.profile_id)}</dd>
                    {#if c.type.kind !== 'generic'}<dt>Flash</dt><dd>{flashText(c.type.flash_family, c.type.default_power)}</dd>{/if}
                    {#if c.type.flash_family && !retired}<dt>Upload token</dt><dd><TokenRow controllerId={c.id} name={c.name} compact /></dd>{/if}
                    <dt>Firmware</dt><dd>{#if c.firmware}<span class="fw">{fwText(c.firmware, true)}</span> <span class="faint">flashed {fmtStarted(c.firmware.at)}</span>{:else}<span class="faint">unknown: not flashed by the tracker</span>{/if}</dd>
                    {#if c.type.usb[0]}<dt>USB</dt><dd>{usbText(c.type.usb[0])}</dd>{/if}
                    <dt>Sessions</dt><dd>{#if c.sessions}<a href={`${projectHref(project.id, 'sessions', rev.id)}&controller=${c.id}`}>{c.sessions}</a>{:else}0{/if}</dd>
                    {#if c.notes}<dt>Notes</dt><dd class="notes">{c.notes}</dd>{/if}
                  </dl>
                  {#if confirmDelete === c.id}
                    <div class="s-confirm">Delete {c.name}? Its sessions stay, without a controller.
                      <button class="btn small danger" type="button" onclick={() => remove(c)}>Delete</button>
                      <button class="btn small ghost" type="button" onclick={() => (confirmDelete = null)}>Cancel</button>
                    </div>
                  {:else}
                    <div class="actions">
                      <button class="btn small" type="button" onclick={() => (editing = c.id)}>Edit</button>
                      {#if !c.on_bench}<button class="btn small ghost" type="button" onclick={() => (confirmDelete = c.id)}>Delete…</button>{/if}
                    </div>
                  {/if}
                  <p class="small muted">"project" means the value comes from the project, "revision" from {rev.name}, "own" from the controller itself.{#if c.type.flash_family && !retired}{' '}Settings › <a href="#/settings/firmware">Firmware upload</a> has its platformio.ini.{/if}{retired ? ` ${rev.name} is retired: its boards' tokens don't work.` : ''}</p>
                {/if}
              </td></tr>
            {/if}
          {/each}
        </tbody>
      </table>
    </div>
  {:else if editing !== 'new'}
    <div class="s-empty">{project.scratch ? 'No boards used in Scratch yet. Put one on the bench: a Generic board or one from the library.' : `No controllers in ${rev.name} yet. Add the boards this revision runs on, from the controller library.`}</div>
  {/if}
</section>

<style>
  .cap { font-size: var(--fs-small); color: var(--muted); }
  .in { margin: 12px 16px; }
  .formbox { padding: 12px 16px; border-bottom: 1px solid var(--line); }
  .ctls tr.ctl > td { vertical-align: middle; }
  .ctls tr.ctl { position: relative; }
  .ctls tr.ctl:hover > td, .ctls tr.open > td { background: var(--bg); }
  /* the name's button covers its row: a click anywhere opens it, except on the bench button */
  .name { display: inline-flex; align-items: center; gap: 8px; border: 0; background: none; padding: 6px 0; min-height: 32px; color: var(--text); font: inherit; font-weight: 600; cursor: pointer; text-align: left; }
  .name::after { content: ''; position: absolute; inset: 0; }
  .name svg { color: var(--faint); transition: transform 0.15s; flex: none; }
  .name[aria-expanded='true'] svg { transform: rotate(90deg); }
  .ctls td.act { text-align: right; }
  .act .btn { position: relative; z-index: 1; }
  .pill { font-size: var(--fs-small); padding: 3px 8px; border-radius: var(--r-pill); white-space: nowrap; }
  .pill.ok { color: var(--ok); background: var(--ok-bg); }
  .more > td { background: var(--bg); padding-left: 36px !important; border-top: 0 !important; }
  .more > td > :global(* + *) { margin-top: 12px; }
  .kv { display: grid; grid-template-columns: 110px minmax(0, 1fr); gap: 4px 12px; font-size: var(--fs-body); margin: 0; }
  .kv dt { color: var(--faint); }
  .kv dd { margin: 0; min-width: 0; }
  .notes { white-space: pre-wrap; }
  .lvl { font-size: var(--fs-caption); color: var(--faint); background: var(--raised); border-radius: var(--r-tag); padding: 0 5px; margin-left: 4px; font-weight: 600; }
  .lvl.own { color: var(--accent); background: var(--sel); }
  .actions { display: flex; gap: 8px; flex-wrap: wrap; }
  @media (pointer: coarse) { .name { min-height: 44px; } }
  @media (max-width: 720px) {
    .wide { display: none; }
    .more > td { padding-left: 16px !important; }
    .kv { grid-template-columns: 92px minmax(0, 1fr); }
  }
  @media (prefers-reduced-motion: reduce) { .name svg { transition: none; } }
</style>
