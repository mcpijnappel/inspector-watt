<script lang="ts">
  // The battery a revision's estimates use: one of the project's batteries, or the project's default. On Hardware
  // (the revision's head) and in the setup guide's Board step.
  import { api, type Project, type Revision } from '../../lib/api';
  import { batteryText } from '../../lib/battery';

  type Props = { project: Project; rev: Revision; onchange: (p: Project) => void; disabled?: boolean };
  let { project, rev, onchange, disabled = false }: Props = $props();

  let busy = $state(false);
  let error = $state('');
  const projectDefault = $derived(project.batteries.find((b) => b.default));

  async function pick(sel: HTMLSelectElement) {
    const { battery: _, ...o } = rev.overrides;
    const { name, status, notes, power } = rev;
    busy = true;
    error = '';
    try {
      onchange(await api.updateRevision(rev.id, { name, status, notes, power, overrides: sel.value ? { ...o, battery: sel.value } : o }));
    } catch (e) {
      error = (e as Error).message;
      sel.value = rev.overrides.battery ?? '';
    } finally {
      busy = false;
    }
  }
</script>

<label class="bat">Battery
  <select class="input" value={rev.overrides.battery ?? ''} disabled={disabled || busy || !project.batteries.length} aria-label="Battery for {rev.name}" onchange={(e) => pick(e.target as HTMLSelectElement)}>
    <option value="">{projectDefault ? `Project default · ${batteryText(projectDefault)}` : 'No batteries yet'}</option>
    {#each project.batteries as b (b.id)}<option value={b.id}>{batteryText(b)}</option>{/each}
  </select>
</label>
{#if error}<span class="error">{error}</span>{/if}

<style>
  .bat { display: flex; align-items: center; gap: 8px; font-size: var(--fs-body); color: var(--muted); min-width: 0; }
  .bat select { width: auto; min-width: 0; max-width: 100%; }
  .error { color: var(--rec); font-size: var(--fs-small); }
</style>
