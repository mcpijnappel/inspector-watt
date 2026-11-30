<script lang="ts">
  // Add or edit a project's controller: one real board. What it is comes from the controller library (a dev board,
  // a module or a bare chip), then how it's fed (its power input, default voltage and a lower limit if wanted), its
  // notes, and the project settings it overrides (its log speed and stream uses: Hardware › Logs & buses).
  // In Scratch it may also be a Generic board: no library entry, only its voltage and a max (which it then needs).
  import { api, type Ctl, type CtlSummary, type Profile, type Project, type ProjectController, type Revision } from '../../lib/api';
  import { range, volts } from '../../lib/controllers';
  import { KIND_WORDS, parseMv, parseNum } from '../../lib/projects';

  type Props = { project: Project; rev: Revision; ctl?: ProjectController; types: CtlSummary[]; profiles: Profile[]; onsaved: (p: Project) => void; oncancel: () => void };
  let { project, rev, ctl, types, profiles, onsaved, oncancel }: Props = $props();

  // svelte-ignore state_referenced_locally
  const c0 = ctl;
  // svelte-ignore state_referenced_locally
  const others = rev.controllers.filter((c) => c.id !== c0?.id);
  // A revision on a bare chip or module has one controller: a second one can only be a dev board, and only on
  // dev-board revisions.
  const onlyBoards = others.length > 0;
  let typeId = $state<number | 'generic' | null>(c0 ? (c0.type_id ?? 'generic') : null);
  let name = $state(c0?.name ?? '');
  let powerInput = $state(c0?.power_input ?? '');
  let voltsText = $state(((c0?.voltage_mv ?? 3700) / 1000).toFixed(2));
  let maxText = $state(c0?.max_mv != null ? (c0.max_mv / 1000).toFixed(2) : '');
  let notes = $state(c0?.notes ?? '');
  let wakeMa = $state(c0?.overrides.wake_threshold_ua != null ? String(c0.overrides.wake_threshold_ua / 1000) : '');
  let profileId = $state<number | ''>(c0?.overrides.profile_id ?? '');
  let entry = $state<Ctl | null>(null);
  let busy = $state(false);
  let error = $state('');

  const choices = $derived({
    board: types.filter((t) => t.kind === 'board'),
    module: onlyBoards ? [] : types.filter((t) => t.kind === 'module'),
    mcu: onlyBoards ? [] : types.filter((t) => t.kind === 'mcu'),
  });
  $effect(() => {
    const id = typeId;
    entry = null;
    if (typeof id === 'number') api.controller(id).then((e) => { if (typeId === id) entry = e; }).catch((e) => (error = (e as Error).message));
  });
  /** Where it can be fed: a dev board's power inputs; a bare chip or module: the revision's input, else its supply. */
  const inputs = $derived.by(() => {
    if (!entry) return [];
    if (entry.kind === 'board') return (entry.body.power_inputs ?? []).map((p) => ({ name: p.name, min_mv: p.min_mv ?? null, max_mv: p.max_mv ?? null, charger: !!p.charger }));
    if (rev.power) return [{ ...rev.power, charger: false }];
    const v = entry.body.voltage;
    return v ? [{ name: 'supply', min_mv: v.min_mv, max_mv: v.max_mv, charger: false }] : [];
  });
  $effect(() => {
    // a new entry: its battery input if it has one (where the PPK2 usually goes), else its only one
    if (!entry || inputs.some((p) => p.name === powerInput)) return;
    powerInput = (inputs.find((p) => p.charger) ?? inputs[0])?.name ?? '';
  });
  $effect(() => {
    if (!c0 && entry && !name.trim()) name = entry.name.replace(/^(Seeed Studio |Raspberry Pi )?/, '');
    if (!c0 && typeId === 'generic' && !name.trim()) name = 'Generic board';
  });
  const input = $derived(inputs.find((p) => p.name === powerInput));

  async function save(e: SubmitEvent) {
    e.preventDefault();
    if (typeId == null) return void (error = 'Pick what it is from the library.');
    if (typeId === 'generic' && !maxText.trim()) return void (error = 'A Generic board needs its max voltage.');
    const overrides: Record<string, number> = {};
    if (wakeMa.trim()) overrides.wake_threshold_ua = parseNum(wakeMa) * 1000;
    if (profileId !== '') overrides.profile_id = profileId;
    const body = {
      revision_id: rev.id, name: name.trim(), type_id: typeId === 'generic' ? null : typeId, power_input: inputs.length ? powerInput : '',
      voltage_mv: parseMv(voltsText), max_mv: maxText.trim() ? parseMv(maxText) : null, notes, overrides: { ...(ctl?.overrides.streams ? { streams: ctl.overrides.streams } : {}), ...(ctl?.overrides.log_baud != null ? { log_baud: ctl.overrides.log_baud } : {}), ...overrides },
    };
    if (!body.name) return void (error = 'Give it a name, e.g. C6 #1.');
    if (!Number.isFinite(body.voltage_mv)) return void (error = 'Check the voltage.');
    busy = true;
    error = '';
    try {
      onsaved(c0 ? await api.updateProjectController(project.id, c0.id, body) : await api.addController(project.id, body));
    } catch (err) {
      error = (err as Error).message;
    } finally {
      busy = false;
    }
  }
</script>

<form class="form" onsubmit={save}>
  <div class="grid">
    <label class="field">What it is
      <select class="input" bind:value={typeId}>
        <option value={null} disabled>Pick from the library…</option>
        {#if project.scratch}<option value="generic">Generic board (no library entry)</option>{/if}
        {#each [['board', 'Dev boards'], ['module', 'Modules (on your PCB)'], ['mcu', 'Bare chips (on your PCB)']] as [k, label] (k)}
          {@const list = choices[k as 'board' | 'module' | 'mcu']}
          {#if list.length}<optgroup {label}>{#each list as t (t.id)}<option value={t.id}>{t.name}{t.flash_family ? '' : ' (no flash yet)'}</option>{/each}</optgroup>{/if}
        {/each}
      </select>
      <span class="hint">{onlyBoards ? 'A second controller here is a dev board (one footprint, several boards)' : 'Settings → Library → Controllers has them all'}</span>
    </label>
    <label class="field">Name<input class="input" type="text" bind:value={name} maxlength="40" placeholder="C6 #1" /><span class="hint">This one board</span></label>
    {#if inputs.length}
      <label class="field">Power input
        <select class="input" bind:value={powerInput}>
          {#each inputs as p (p.name)}<option value={p.name}>{p.name}{range(p) ? ` · ${range(p)}` : ''}</option>{/each}
        </select>
        <span class="hint">{entry?.kind === 'board' ? 'Where the PPK2 feeds it' : rev.power ? `Set on ${rev.name}` : `The chip's supply range; set your PCB's on ${rev.name}`}</span>
      </label>
    {:else if entry}
      <p class="field hint">{entry.name} lists no power input with a range: set the limit below.</p>
    {/if}
    <label class="field">Default voltage<span class="input-unit"><input type="text" inputmode="decimal" bind:value={voltsText} /><span class="muted">V</span></span><span class="hint">Turn on and new recordings</span></label>
    <label class="field">Limit<span class="input-unit"><input type="text" inputmode="decimal" bind:value={maxText} placeholder={input?.max_mv ? (input.max_mv / 1000).toFixed(2) : ''} /><span class="muted">V</span></span>
      <span class="hint">{input?.max_mv ? `Empty: the input's ${volts(input.max_mv)}` : 'Nothing goes above it'}</span></label>
    <label class="field">Wake threshold<span class="input-unit"><input type="text" inputmode="decimal" bind:value={wakeMa} placeholder={String(project.wake_threshold_ua / 1000)} /><span class="muted">mA</span></span><span class="hint">Empty: the project's</span></label>
    <label class="field">Phase rules
      <select class="input" bind:value={profileId}>
        <option value="">the project's</option>
        {#each profiles as p (p.id)}<option value={p.id}>{p.name}</option>{/each}
      </select>
    </label>
    <label class="field wide">Notes<textarea class="input" rows="2" bind:value={notes} placeholder="Light sensors not soldered on this one…"></textarea></label>
  </div>
  {#if entry && entry.kind !== 'board'}<p class="hint">A {KIND_WORDS[entry.kind]} on your own PCB: {rev.name} then has this one controller. Another chip goes in a sibling revision (3.A, 3.B).</p>{/if}
  {#if error}<div class="error">{error}</div>{/if}
  <div class="actions">
    <button class="btn ghost" type="button" onclick={oncancel}>Cancel</button>
    <button class="btn primary" type="submit" disabled={busy}>{c0 ? 'Save' : 'Add controller'}</button>
  </div>
</form>

<style>
  .form { display: flex; flex-direction: column; gap: 12px; }
  .grid { display: grid; grid-template-columns: repeat(auto-fill, minmax(200px, 1fr)); gap: 12px; }
  .wide { grid-column: 1 / -1; }
  textarea.input { resize: vertical; font: inherit; padding: 8px 10px; }
  select.input { min-height: 38px; }
  .actions { display: flex; gap: 8px; justify-content: flex-end; flex-wrap: wrap; }
  .hint { margin: 0; font-size: var(--fs-small); color: var(--muted); }
</style>
