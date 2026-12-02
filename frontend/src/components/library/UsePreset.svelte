<script lang="ts">
  // Library › Phase profiles › Use in a project: copies a preset over a project's rules (or a revision's own).
  import { api, type Profile, type SessionSummary } from '../../lib/api';
  import { bench } from '../../lib/bench.svelte';
  import { tabHref } from '../../lib/router.svelte';
  import { phaseText, rulesOf, sessionsText, toPatch } from '../../lib/rules';
  import Dialog from '../Dialog.svelte';

  /** owned: the projects' and revisions' own rules. */
  type Props = { preset: Profile; owned: Profile[]; sessions: SessionSummary[]; onclose: () => void; onused: () => void };
  let { preset, owned, sessions, onclose, onused }: Props = $props();

  // svelte-ignore state_referenced_locally
  let pick = $state<number | null>((owned.find((p) => p.project_id === bench.projectId && p.revision_id == null) ?? owned[0])?.id ?? null);
  let busy = $state(false);
  let error = $state('');
  let done = $state<Profile | null>(null);
  const target = $derived(owned.find((p) => p.id === pick) ?? null);
  const n = $derived(sessions.filter((s) => s.profile_id === pick).length);
  const href = (p: Profile) => tabHref(p.project_id!, 'phases', p.revision_id);

  async function use(e: SubmitEvent) {
    e.preventDefault();
    if (!target) return;
    busy = true;
    error = '';
    try {
      done = await api.updateProfile(target.id, toPatch(rulesOf(preset)));
      onused();
    } catch (err) {
      error = (err as Error).message;
    } finally {
      busy = false;
    }
  }
</script>

<Dialog title="Use {preset.name} in a project" {busy} {onclose}>
  {#if done}
    <p><b>{done.name}</b> now has a copy of {preset.name}.{n ? ` ${n === 1 ? 'Its session is' : `Its ${sessionsText(n)} are`} read with it.` : ''}</p>
  {:else}
    <form id="use-preset" onsubmit={use}>
      <label class="field">Project
        <select class="input" bind:value={pick}>
          {#each owned as p (p.id)}<option value={p.id}>{p.revision_id == null ? p.project_name : `${p.project_name} · ${p.revision_name} (its own rules)`}</option>{/each}
        </select>
      </label>
      {#if target}
        <p>This replaces the rules of <b>{target.name}</b> ({target.rules.length ? phaseText(target) : 'none yet'}){#if n}{', and '}{n === 1 ? 'its session is' : `its ${sessionsText(n)} are`} read with the new ones{/if}.</p>
      {/if}
      {#if error}<p class="error">{error}</p>{/if}
    </form>
  {/if}
  {#snippet foot()}
    {#if done}
      <button class="btn ghost" type="button" onclick={onclose}>Close</button>
      <a class="btn primary" href={href(done)}>Open its Phases</a>
    {:else}
      <button class="btn ghost" type="button" disabled={busy} onclick={onclose}>Cancel</button>
      <button class="btn primary" type="submit" form="use-preset" disabled={busy || !target}>Replace its rules</button>
    {/if}
  {/snippet}
</Dialog>

<style>
  form { display: flex; flex-direction: column; gap: 12px; }
  select.input { min-height: 38px; }
  p { margin: 0; }
</style>
