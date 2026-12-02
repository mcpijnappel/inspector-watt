<script lang="ts">
  // Phase rules in a popup: the rules a session is read with (from the session page: its project's, or its revision's
  // own), or a preset in the Library (with its name; null: a new one). Tried on the session while you edit.
  import { api, type Profile } from '../lib/api';
  import { outside } from '../lib/outside';
  import { freeColor, problemOf, rulesOf, toPatch, type RuleSet } from '../lib/rules';
  import type { DraftRule } from '../lib/types';
  import RulesForm from './RulesForm.svelte';

  type Props = {
    sessionId: number | null;
    /** null: a new preset. */
    profileId: number | null;
    draft?: DraftRule | null;
    /** Which tab opens: the phases or the cycle types. */
    tab?: 'phases' | 'types';
    onclose: () => void;
    onsaved: (p: Profile) => void;
  };
  let { sessionId, profileId, draft = null, tab = 'phases', onclose, onsaved }: Props = $props();
  // svelte-ignore state_referenced_locally
  let view = $state<'phases' | 'types'>(tab);

  let profile = $state<Profile | null>(null);
  let name = $state('');
  let set = $state<RuleSet>(rulesOf(null));
  let highlight = $state<number | null>(null);
  let status = $state('');
  let statusBad = $state(false);
  let loaded = $state(false);
  let error = $state('');
  let busy = $state(false);
  const preset = $derived(profileId == null || profile?.project_id === null);

  $effect(() => {
    const id = profileId;
    if (id == null) return void (loaded = true);
    api.profiles().then((ps) => {
      profile = ps.find((p) => p.id === id) ?? null;
      if (!profile) return void (error = 'These rules are gone.');
      name = profile.name;
      const s = rulesOf(profile);
      if (draft) {
        const at = Math.min(Math.max(0, draft.insertAt), s.rules.length);
        s.rules.splice(at, 0, { ...draft.rule, color: freeColor(s.rules) });
        highlight = at;
      }
      set = s;
      loaded = true;
    }).catch((e) => (error = (e as Error).message));
  });

  const problem = $derived(preset && !name.trim() ? 'A preset needs a name' : problemOf(set));

  async function save() {
    busy = true;
    error = '';
    try {
      onsaved(profileId == null ? await api.createProfile(name.trim(), set.rules, set.types, set.wake)
        : await api.updateProfile(profileId, { ...toPatch(set), ...(preset ? { name: name.trim() } : {}) }));
    } catch (e) {
      error = (e as Error).message;
    } finally {
      busy = false;
    }
  }
</script>

<svelte:window onkeydown={(e) => e.key === 'Escape' && !busy && onclose()} />

<div class="backdrop">
  <div class="dialog panel" role="dialog" aria-modal="true" aria-label={preset ? 'Phase profile' : 'Phase rules'} use:outside={onclose}>
    <div class="panel-head">
      <h2>{preset ? (profileId == null ? 'New phase profile' : 'Edit phase profile') : 'Phase rules'}</h2>
      {#if preset}<input class="input pname" type="text" bind:value={name} maxlength="100" placeholder="Name" aria-label="Name of the phase profile" />
      {:else if profile}<span class="muted of">{profile.name}</span>{/if}
      <div class="seg" role="group" aria-label="Edit">
        <button type="button" aria-pressed={view === 'phases'} onclick={() => (view = 'phases')}>Phases ({set.rules.length})</button>
        <button type="button" aria-pressed={view === 'types'} onclick={() => (view = 'types')}>Cycle types ({set.types.length})</button>
      </div>
      <span class="spacer"></span>
      <button class="btn small ghost icon" type="button" aria-label="Close" onclick={onclose}>×</button>
    </div>
    {#if view === 'phases'}
      <p class="intro">A phase starts at the first log line that matches its rule and runs until the next phase starts. The <strong>first rule starts a new cycle</strong>.
        {#if preset}Changing a preset changes no project: a project has its own copy.{:else}Changes apply to every session of {profile?.name ?? 'its project'}.{/if}</p>
    {/if}
    {#if loaded}<RulesForm bind:set {sessionId} {view} bind:highlight bind:status bind:statusBad />{/if}
    <div class="foot">
      <span class:error={statusBad} class:muted={!statusBad}>{status}</span>
      {#if error}<span class="error">{error}</span>{:else if problem && loaded}<span class="error">{problem}</span>{/if}
      <span class="spacer"></span>
      <button class="btn ghost" type="button" onclick={onclose}>Cancel</button>
      <button class="btn primary" type="button" disabled={busy || !loaded || !!problem} onclick={save}>{busy ? 'Saving…' : 'Save'}</button>
    </div>
  </div>
</div>

<style>
  .backdrop { position: fixed; inset: 0; z-index: 100; background: var(--backdrop); display: flex; align-items: flex-start; justify-content: center; padding: 6vh 12px; overflow: auto; }
  .dialog { width: min(820px, 100%); box-shadow: var(--shadow); }
  .pname { width: min(260px, 100%); min-height: 32px; font-weight: 600; }
  .of { font-size: var(--fs-body); }
  .intro { margin: 0; padding: 10px 16px; font-size: var(--fs-body); color: var(--muted); line-height: 1.45; border-bottom: 1px solid var(--line); }
  .foot { display: flex; flex-wrap: wrap; align-items: center; gap: 8px; padding: 12px 16px; border-top: 1px solid var(--line); font-size: var(--fs-body); }
</style>
