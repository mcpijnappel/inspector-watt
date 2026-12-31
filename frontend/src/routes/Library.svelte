<script lang="ts">
  // Library (#/library/<tab>): what every project picks from. Controllers (MCUs, modules, dev boards), chips and sensors
  // (only with a module that decodes buses: the logic analyzer), phase profiles, batteries. The real boards, the rules
  // and the batteries of a project are in that project.
  import BatteriesTab from '../components/library/BatteriesTab.svelte';
  import ChipsTab from '../components/library/ChipsTab.svelte';
  import ControllersTab from '../components/library/ControllersTab.svelte';
  import ProfilesTab from '../components/library/ProfilesTab.svelte';
  import { bus } from '../lib/bus.svelte';
  import '../components/settings/settings.css';

  let { tab }: { tab?: string } = $props();

  $effect(() => bus.watch());
  const chips = $derived(bus.analyzer != null);
  const TABS = $derived([
    { id: 'controllers', label: 'Controllers' },
    ...(chips ? [{ id: 'chips', label: 'Chips and sensors' }] : []),
    { id: 'phase-profiles', label: 'Phase profiles' },
    { id: 'batteries', label: 'Batteries' },
  ]);
  // chips is kept while the module list is still loading, so a link to it doesn't jump to Controllers first
  const current = $derived(TABS.some((t) => t.id === tab) || (tab === 'chips' && !bus.modulesKnown) ? tab! : 'controllers');
</script>

<div class="page">
  <div class="head">
    <h1>Library</h1>
    <p class="muted">Shared by every project. Projects pick from here; nothing in here belongs to one project.</p>
  </div>
  <nav class="ltabs" aria-label="Library">
    {#each TABS as t (t.id)}<a href="#/library/{t.id}" aria-current={current === t.id ? 'page' : undefined}>{t.label}</a>{/each}
  </nav>
  <div class="body settings">
    {#if current === 'chips'}{#if chips}<ChipsTab />{/if}
    {:else if current === 'phase-profiles'}<ProfilesTab />
    {:else if current === 'batteries'}<BatteriesTab />
    {:else}<ControllersTab />{/if}
  </div>
  {#if current === 'controllers'}<p class="muted small">Your real boards are in their projects, on the Hardware tab: <a href="#/projects">All projects</a>.</p>{/if}
</div>

<style>
  .page { max-width: 1400px; margin: 0 auto; padding: 16px 24px 32px; display: flex; flex-direction: column; gap: 16px; }
  .head { display: flex; flex-direction: column; gap: 4px; }
  h1 { margin: 0; font-size: var(--fs-title); }
  p { margin: 0; font-size: var(--fs-body); }
  .small { font-size: var(--fs-small); }
  .ltabs { display: flex; gap: 4px 24px; border-bottom: 1px solid var(--line); overflow-x: auto; scrollbar-width: none; }
  .ltabs a { display: inline-flex; align-items: center; min-height: 36px; border-bottom: 2px solid transparent; color: var(--muted); font-size: var(--fs-body); text-decoration: none; white-space: nowrap; }
  .ltabs a:hover { color: var(--text); }
  .ltabs a[aria-current='page'] { border-bottom-color: var(--accent); color: var(--text); font-weight: 600; }
  .body { min-width: 0; }
  @media (pointer: coarse) { .ltabs a { min-height: 44px; } }
  @media (max-width: 720px) { .page { padding: 12px; } .ltabs { gap: 4px 12px; } }
</style>
