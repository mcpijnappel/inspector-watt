<script lang="ts">
  // The setup guide's Phases step: the rules the revision is read with (its own, else the project's), and Load to
  // replace them with a copy of a Library preset or of another project's rules. The full editor stays on Phases.
  import LoadPreset from './LoadPreset.svelte';
  import { api, type Profile, type Project, type Revision } from '../../lib/api';
  import { tabHref } from '../../lib/router.svelte';

  let { project, rev, onreload }: { project: Project; rev: Revision; onreload: () => void } = $props();

  let all = $state<Profile[]>([]);
  let loading = $state(false);
  let error = $state('');
  let open = $state(false);
  const profileId = $derived(rev.profile_id ?? project.profile_id);
  const profile = $derived(all.find((p) => p.id === profileId) ?? null);
  /** Library presets first, then the rules of other projects (and their revisions with their own). */
  const sources = $derived([
    ...all.filter((p) => p.project_id == null),
    ...all.filter((p) => p.project_id != null && p.project_id !== project.id && p.rules.length)
      .map((p) => ({ ...p, name: `${p.project_name ?? 'Project'}${p.revision_name ? ` ${p.revision_name}` : ''} (project)` })),
  ]);

  async function load() {
    loading = true;
    try {
      all = await api.profiles();
      error = '';
    } catch (e) {
      error = (e as Error).message;
    } finally {
      loading = false;
    }
  }
  $effect(() => { void profileId; void load(); });
</script>

<div class="ph">
  {#if error}<div class="s-banner">{error}</div>{/if}
  {#if profile}
    <p>{#if profile.rules.length}<b>{profile.rules.length} rule{profile.rules.length === 1 ? '' : 's'}</b>{rev.profile_id != null ? ` of ${rev.name}'s own` : ''}: {profile.rules.map((r) => r.name).join(', ')}{:else}No phase rules yet.{/if}</p>
  {:else if loading}<p class="faint">Loading…</p>{/if}
  <div class="acts">
    <button class="btn" type="button" disabled={!profile} onclick={() => (open = true)}>{profile?.rules.length ? 'Replace with a preset…' : 'Start from a preset…'}</button>
    <a class="more" href={tabHref(project.id, 'phases', rev.id)}>Edit on Phases →</a>
  </div>
</div>
{#if open && profile}
  <LoadPreset target={{ ...profile, name: rev.profile_id != null ? `${project.name} ${rev.name}` : project.name }} presets={sources} sessions={rev.profile_id != null ? rev.sessions : project.sessions} dirty={false}
    onclose={() => (open = false)} onloaded={() => { open = false; void load(); onreload(); }} />
{/if}

<style>
  .ph { display: flex; flex-direction: column; gap: 8px; }
  p { margin: 0; max-width: 75ch; }
  b { font-weight: 600; }
  .acts { display: flex; gap: 12px; align-items: center; flex-wrap: wrap; }
  .more { font-size: var(--fs-body); }
</style>
