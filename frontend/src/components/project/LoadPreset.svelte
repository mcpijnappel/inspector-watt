<script lang="ts">
  // Phases › Load a preset: replaces the rules of the project (or of a revision with its own) with a copy of a preset
  // from the Library. Its sessions are read with the new rules at once.
  import { api, type Profile } from '../../lib/api';
  import { phaseText, rulesOf, sessionsText, toPatch } from '../../lib/rules';
  import Dialog from '../Dialog.svelte';

  type Props = { target: Profile; presets: Profile[]; sessions: number; dirty: boolean; onloaded: (p: Profile) => void; onclose: () => void };
  let { target, presets, sessions, dirty, onloaded, onclose }: Props = $props();

  // svelte-ignore state_referenced_locally
  let pick = $state<number | null>(presets[0]?.id ?? null);
  let busy = $state(false);
  let error = $state('');
  const preset = $derived(presets.find((p) => p.id === pick) ?? null);

  async function load() {
    if (!preset) return;
    busy = true;
    error = '';
    try {
      onloaded(await api.updateProfile(target.id, toPatch(rulesOf(preset))));
    } catch (e) {
      error = (e as Error).message;
    } finally {
      busy = false;
    }
  }
</script>

<Dialog title="Load a preset" {busy} {onclose}>
  {#if presets.length}
    <div class="list" role="radiogroup" aria-label="Preset">
      {#each presets as p (p.id)}
        <label class="opt" class:on={pick === p.id}>
          <input type="radio" name="preset" value={p.id} bind:group={pick} />
          <span><b>{p.name}</b><span class="sub">{phaseText(p) || 'no phases'}</span></span>
        </label>
      {/each}
    </div>
    <p>This replaces the rules of <b>{target.name}</b>{#if sessions}{', and '}{sessions === 1 ? 'its session is' : `its ${sessionsText(sessions)} are`} read with the new ones{/if}.{dirty ? ' Your unsaved changes go.' : ''} The preset itself stays as it is.</p>
  {:else}
    <p>The Library has no phase profiles. Make one in <a href="#/library/phase-profiles">Library › Phase profiles</a>, or save this project's rules there.</p>
  {/if}
  {#if error}<p class="error">{error}</p>{/if}
  {#snippet foot()}
    <button class="btn ghost" type="button" disabled={busy} onclick={onclose}>Cancel</button>
    <button class="btn primary" type="button" disabled={busy || !preset} onclick={load}>Replace the rules</button>
  {/snippet}
</Dialog>

<style>
  p { margin: 0; }
  .list { display: flex; flex-direction: column; gap: 8px; max-height: 40vh; overflow: auto; }
  .opt { display: flex; align-items: flex-start; gap: 12px; padding: 8px 12px; border: 1px solid var(--line); border-radius: var(--r-control); cursor: pointer; }
  .opt.on { border-color: var(--accent); background: var(--sel); }
  .opt input { margin: 3px 0 0; accent-color: var(--accent); }
  .opt b { display: block; font-weight: 600; }
  .sub { display: block; font-size: var(--fs-small); color: var(--muted); overflow-wrap: anywhere; }
</style>
