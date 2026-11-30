<script lang="ts">
  // Phases › Save to the library: a copy of the rules as a new preset, or over one that's there. Presets touch no
  // project, so replacing one changes nothing anywhere else.
  import { api, type Profile } from '../../lib/api';
  import { rulesOf, toPatch } from '../../lib/rules';
  import Dialog from '../Dialog.svelte';

  type Props = { source: Profile; presets: Profile[]; onsaved: (p: Profile) => void; onclose: () => void };
  let { source, presets, onsaved, onclose }: Props = $props();

  let over = $state<number | null>(null);
  // svelte-ignore state_referenced_locally
  let name = $state(source.name);
  let busy = $state(false);
  let error = $state('');

  async function save(e: SubmitEvent) {
    e.preventDefault();
    if (over == null && !name.trim()) return void (error = 'Give it a name.');
    busy = true;
    error = '';
    try {
      const s = rulesOf(source);
      onsaved(over != null ? await api.updateProfile(over, toPatch(s)) : await api.createProfile(name.trim(), s.rules, s.types, s.wake));
    } catch (err) {
      error = (err as Error).message;
    } finally {
      busy = false;
    }
  }
</script>

<Dialog title="Save to the library" {busy} {onclose}>
  <form id="save-preset" onsubmit={save}>
    <label class="field">Save as
      <select class="input" bind:value={over}>
        <option value={null}>a new phase profile</option>
        {#if presets.length}<optgroup label="Replace">{#each presets as p (p.id)}<option value={p.id}>{p.name}</option>{/each}</optgroup>{/if}
      </select>
    </label>
    {#if over == null}<label class="field">Name<input class="input" type="text" bind:value={name} maxlength="100" /></label>{/if}
    <p class="muted">A copy of {source.name}'s phases, cycle types and wake reason line. Later changes here don't change it, and it changes no other project.</p>
    {#if error}<p class="error">{error}</p>{/if}
  </form>
  {#snippet foot()}
    <button class="btn ghost" type="button" disabled={busy} onclick={onclose}>Cancel</button>
    <button class="btn primary" type="submit" form="save-preset" disabled={busy}>{over == null ? 'Save' : 'Replace it'}</button>
  {/snippet}
</Dialog>

<style>
  form { display: flex; flex-direction: column; gap: 12px; }
  select.input { min-height: 38px; }
  p { margin: 0; }
</style>
