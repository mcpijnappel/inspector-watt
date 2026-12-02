<script lang="ts">
  // Library › Phase profiles: presets of phase rules, cycle types and the wake reason line. A project has its own copy,
  // so nothing here touches a project: Edit and Delete change the preset only, "Use in a project…" copies it over a
  // project's rules. A project's rules are edited in its Phases tab.
  import { api, type Profile, type SessionSummary } from '../../lib/api';
  import { phaseText } from '../../lib/rules';
  import RulesEditor from '../RulesEditor.svelte';
  import SectionHead from '../settings/SectionHead.svelte';
  import UsePreset from './UsePreset.svelte';

  let all = $state<Profile[]>([]);
  let sessions = $state<SessionSummary[]>([]);
  let loaded = $state(false);
  let error = $state('');
  let confirmDelete = $state<number | null>(null);
  let editing = $state<number | 'new' | null>(null);
  let using = $state<Profile | null>(null);

  const presets = $derived(all.filter((p) => p.project_id == null));
  /** The projects' and revisions' own rules. */
  const owned = $derived(all.filter((p) => p.project_id != null).sort((a, b) => a.name.localeCompare(b.name)));

  async function load() {
    try {
      [all, sessions] = await Promise.all([api.profiles(), api.sessions()]);
      loaded = true;
    } catch (e) {
      error = (e as Error).message;
    }
  }
  $effect(() => void load());

  async function act(fn: () => Promise<unknown>) {
    error = '';
    try {
      await fn();
      await load();
    } catch (e) {
      error = (e as Error).message;
    }
  }
  function copy(p: Profile) {
    let name = `${p.name} copy`;
    for (let n = 2; presets.some((x) => x.name === name); n++) name = `${p.name} copy ${n}`;
    void act(() => api.createProfile(name, p.rules, p.types, p.wake_pattern ?? ''));
  }
</script>

<div class="s-section">
  <SectionHead title="Phase profiles" intro="Presets of phase rules and cycle types. A project has its own copy and edits it in its Phases tab, so changing a preset changes no project.">
    {#snippet action()}<button class="btn primary" type="button" onclick={() => (editing = 'new')}>New phase profile</button>{/snippet}
  </SectionHead>
  {#if error}<div class="s-banner">{error}</div>{/if}

  <section class="panel list">
    {#each presets as p (p.id)}
      <article aria-label={p.name}>
        <div class="what">
          <h3>{p.name}</h3>
          <span class="muted small">{p.types.length ? `cycle types: ${p.types.map((t) => t.name).join(', ')}` : 'no cycle types'}</span>
        </div>
        <div class="phases">
          {#each p.rules as r, i (i)}{#if i}<span class="arrow" aria-hidden="true">→</span>{/if}<span class="ph" title={r.match === 'regex' ? `/${r.pattern}/` : `contains "${r.pattern}"`}><i style:background={r.color}></i>{r.name}</span>{:else}<span class="faint">no phases yet</span>{/each}
        </div>
        {#if confirmDelete === p.id}
          <div class="s-confirm">Delete {p.name}? Projects keep their own copies.
            <button class="btn small danger" type="button" onclick={() => { confirmDelete = null; void act(() => api.deleteProfile(p.id)); }}>Delete</button>
            <button class="btn small ghost" type="button" onclick={() => (confirmDelete = null)}>Cancel</button>
          </div>
        {:else}
          <div class="actions">
            <button class="btn small" type="button" onclick={() => (editing = p.id)}>Edit</button>
            <button class="btn small ghost" type="button" onclick={() => copy(p)}>Copy</button>
            <button class="btn small ghost" type="button" disabled={!owned.length} title={phaseText(p)} onclick={() => (using = p)}>Use in a project…</button>
            <button class="btn small ghost" type="button" onclick={() => (confirmDelete = p.id)}>Delete</button>
          </div>
        {/if}
      </article>
    {:else}
      <div class="s-empty">{loaded ? 'No phase profiles yet. Make one here, or save a project\'s rules from its Phases tab.' : 'Loading…'}</div>
    {/each}
  </section>
</div>

{#if editing != null}
  <!-- tried on the newest session, whatever its project: a preset has none -->
  <RulesEditor sessionId={sessions[0]?.id ?? null} profileId={editing === 'new' ? null : editing} onclose={() => (editing = null)}
    onsaved={() => { editing = null; void load(); }} />
{/if}
{#if using}<UsePreset preset={using} {owned} {sessions} onclose={() => (using = null)} onused={() => void load()} />{/if}

<style>
  .list { display: flex; flex-direction: column; }
  article { display: grid; grid-template-columns: minmax(0, 260px) minmax(0, 1fr) auto; align-items: center; gap: 8px 16px; padding: 12px 16px; }
  article + article { border-top: 1px solid var(--line); }
  .what { display: flex; flex-direction: column; gap: 4px; min-width: 0; }
  h3 { margin: 0; font-size: var(--fs-body); font-weight: 600; overflow-wrap: anywhere; }
  .phases { display: flex; flex-wrap: wrap; align-items: center; gap: 4px 8px; font-family: var(--mono); font-size: var(--fs-small); color: var(--muted); }
  .ph { display: inline-flex; align-items: center; gap: 6px; }
  .ph i { width: 10px; height: 10px; border-radius: var(--r-tag); }
  .arrow { color: var(--faint); }
  .actions { display: flex; flex-wrap: wrap; gap: 8px; }
  @media (max-width: 960px) { article { grid-template-columns: minmax(0, 1fr); } }
</style>
