<script lang="ts">
  // Hardware › Sensors: the revision's parts, each with where it sits and a note: how it changed since the revision
  // before, and (with the logic analyzer) whether it answered in the last recording, with its last values. Edit and
  // Add sensor swap the table for the editor (SensorsEditor).
  import SensorsEditor from './SensorsEditor.svelte';
  import { api, type Overview, type Project, type Revision, type SensorView } from '../../lib/api';
  import { library } from '../../lib/chips.svelte';

  type Props = { project: Project; rev: Revision; onchange: () => void; mode?: 'edit' | 'add' | null };
  /** mode: the editor open (Edit, Add sensor), or null; the Power panel's "Fix in Sensors" opens it too. */
  let { project, rev, onchange, mode = $bindable(null) }: Props = $props();

  let dirty = $state(false);
  let seen = $state<Overview['sensors']>(null);
  $effect(() => library.ensure());
  $effect(() => {
    void rev.sensors;
    api.overview(project.id, rev.id).then((o) => (seen = o.sensors)).catch(() => (seen = null));
  });

  const where = (s: SensorView) => (s.bus === 'i2c' ? `I2C ${s.place}` : s.bus === 'spi' ? 'SPI' : '–');
  const behind = (s: SensorView) => rev.sensors.find((x) => x.id === s.behind);
  /** "on 1V8", "on 3V3 · VDDIO 1V8", "behind PCA9306": the voltage side of where it sits. */
  function supply(s: SensorView): string {
    const sh = behind(s);
    return [s.rail ? `on ${s.rail}` : '', s.io_rail ? `${library.get(s.chip)?.body.category === 'shifter' ? 'parts side' : 'VDDIO'} ${s.io_rail}` : '',
      sh ? `behind ${sh.name || sh.chip}` : '', s.breakout ? 'breakout' : ''].filter(Boolean).join(' · ');
  }
  function since(s: SensorView): string {
    if (!rev.before || !s.status) return '';
    if (s.status === 'same') return `same as ${rev.before}`;
    if (s.status === 'replaced') return `replaced (${rev.before}: ${s.was})`;
    if (s.status === 'moved') return `moved (${rev.before}: ${s.was})`;
    return `new in ${rev.name}`;
  }
  function close() {
    mode = null;
    dirty = false;
  }
</script>

<section class="panel" id="sensors" aria-label="Sensors">
  <div class="panel-head">
    <h2>Sensors</h2>
    <span class="cap">{project.scratch ? 'on the boards used in Scratch' : `on every controller of ${rev.name}`}{seen && !mode ? ` · readings from session #${seen.session.id}${seen.session.controller ? ` on ${seen.session.controller}` : ''}` : ''}</span>
    <span class="spacer"></span>
    {#if mode}<button class="btn" type="button" onclick={close}>{dirty ? 'Cancel' : 'Done'}</button>
    {:else}
      {#if rev.sensors.length}<button class="btn" type="button" onclick={() => (mode = 'edit')}>Edit</button>{/if}
      <button class="btn" type="button" onclick={() => (mode = 'add')}>+ Add sensor</button>
    {/if}
  </div>
  {#each rev.clashes as c (c.message)}<div class="s-banner warn in">{c.message}.</div>{/each}
  {#if mode}
    <SensorsEditor {rev} add={mode === 'add'} bind:dirty onsaved={() => { close(); onchange(); }} />
  {:else if rev.sensors.length || rev.removed.length}
    <div class="s-tablewrap">
      <table class="s-table">
        <thead><tr><th scope="col">Role</th><th scope="col">Chip</th><th scope="col">Bus</th><th scope="col">Note</th></tr></thead>
        <tbody>
          {#each rev.sensors as s (s.id)}
            {@const st = seen?.parts[s.id]}
            <tr>
              <td><b>{s.role || s.name || s.chip || 'part'}</b>{#if s.name && s.role}<span class="sub">{s.name}</span>{/if}</td>
              <td>{s.chip ?? 'plain part'}{#if s.chip && library.get(s.chip) && !library.get(s.chip)!.checked}{' '}<span class="tag" title="Its table in the sensor library isn't checked yet">not checked</span>{/if}</td>
              <td class="mono">{where(s)}{#if supply(s)}<span class="sub">{supply(s)}</span>{/if}</td>
              <td class="note">
                {#if st?.state === 'answered'}<span class="ok">answered</span>{#if st.values}<span class="vals">{Object.values(st.values).join(' · ')}</span>{/if}
                {:else if st?.state === 'no_answer'}<span class="warn">didn't answer</span>
                {:else if st?.state === 'not_seen'}<span>not on the bus</span>{/if}
                {#if since(s)}<span>{since(s)}</span>{/if}
                {#if s.notes}<span>{s.notes}</span>{/if}
              </td>
            </tr>
          {/each}
          {#each rev.removed as g (g.label + g.place)}
            <tr class="gone"><td>{g.role || '–'}</td><td><s>{g.label}</s></td><td class="mono">{g.place}</td><td class="note"><span>removed in {rev.name}</span></td></tr>
          {/each}
        </tbody>
      </table>
    </div>
  {:else}
    <div class="s-empty">No sensors yet. Add the sensors and chips on {project.scratch ? 'your board' : rev.name}, or let an agent do it from the schematic.</div>
  {/if}
</section>

<style>
  .cap { font-size: var(--fs-small); color: var(--muted); }
  .in { margin: 12px 16px; }
  td b { font-weight: 600; }
  .note > span { color: var(--muted); font-size: var(--fs-small); }
  .note > span + span::before { content: '· '; color: var(--faint); }
  .note .ok { color: var(--ok); }
  .note .warn { color: var(--warn); }
  .note .vals { color: var(--text); font-family: var(--mono); font-variant-numeric: tabular-nums; }
  .tag { font-size: var(--fs-caption); padding: 0 6px; border-radius: var(--r-pill); background: var(--warn-bg); color: var(--warn); white-space: nowrap; }
  .gone td { color: var(--faint); }
</style>
