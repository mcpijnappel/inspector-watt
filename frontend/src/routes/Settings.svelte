<script lang="ts">
  // Settings: one section at a time (#/settings/<section>), picked from the list on the left (a dropdown on phones).
  import AgentsSection from '../components/settings/AgentsSection.svelte';
  import ControllersSection from '../components/settings/ControllersSection.svelte';
  import FirmwareSection from '../components/settings/FirmwareSection.svelte';
  import HealthSection from '../components/settings/HealthSection.svelte';
  import LibrarySection from '../components/settings/LibrarySection.svelte';
  import MeasurementSection from '../components/settings/MeasurementSection.svelte';
  import ModulesSection from '../components/settings/ModulesSection.svelte';
  import ProfilesSection from '../components/settings/ProfilesSection.svelte';
  import StorageSection from '../components/settings/StorageSection.svelte';
  import { bus } from '../lib/bus.svelte';
  import '../components/settings/settings.css';

  let { section }: { section?: string } = $props();

  // The Library: the controller library (MCUs, modules, dev boards), and the chips and sensors (those only with a
  // module that decodes buses: the logic analyzer). The real boards live in their projects (Projects in the top bar).
  $effect(() => bus.watch());
  const library = $derived(bus.analyzer != null);
  const SECTIONS = $derived([
    { id: 'devices', label: 'Library', hint: library ? 'Controllers, chips and sensors' : 'Controllers: MCUs, modules, dev boards' },
    { id: 'profiles', label: 'Phase profiles', hint: 'Phase rules, cycle types, record presets' },
    { id: 'measurement', label: 'Measurement & safety', hint: 'Idle power-off, spike filter, batteries' },
    { id: 'firmware', label: 'Firmware upload', hint: 'Uploads, a token per board, build setup' },
    { id: 'storage', label: 'Storage', hint: 'Disk space and data per session' },
    { id: 'modules', label: 'Modules', hint: 'Logic analyzer and other extras' },
    { id: 'agents', label: 'Agents (MCP)', hint: 'Connect AI agents, hardware control' },
    { id: 'health', label: 'System health', hint: 'PPK2 stream, UART, services' },
  ]);
  const KEY = 'pst.settings.section';
  // Sub-pages of the Library: #/settings/controllers (also #/settings/devices), and #/settings/library for chips and
  // sensors (kept while the module list is still loading, so a link to it doesn't jump to Controllers first)
  const SUB: Record<string, string> = { library: 'devices', controllers: 'devices' };
  const known = (id: string | null | undefined) =>
    !!id && (SECTIONS.some((s) => s.id === id) || id === 'controllers' || (id === 'library' && (library || !bus.modulesKnown)));

  function remembered(): string {
    try {
      return localStorage.getItem(KEY) ?? 'devices';
    } catch {
      return 'devices';
    }
  }
  const page = $derived(known(section) ? section! : known(remembered()) ? remembered() : 'devices');
  const current = $derived(SUB[page] ?? page);
  $effect(() => {
    try {
      localStorage.setItem(KEY, page);
    } catch { /* storage blocked */ }
  });
</script>

<div class="page">
  <h1>Settings</h1>
  <div class="layout">
    <nav aria-label="Settings sections">
      <select class="input phone" value={current} onchange={(e) => (location.hash = `#/settings/${(e.target as HTMLSelectElement).value}`)} aria-label="Section">
        {#each SECTIONS as s (s.id)}<option value={s.id}>{s.label}</option>{/each}
      </select>
      <ul class="wide">
        {#each SECTIONS as s (s.id)}
          <li><a href="#/settings/{s.id}" class:on={current === s.id} aria-current={current === s.id ? 'page' : undefined}>
            <span class="lbl">{s.label}</span><span class="hint">{s.hint}</span></a></li>
        {/each}
      </ul>
    </nav>
    <main class="content settings">
      {#if current === 'devices'}
        <div class="subtabs" role="tablist" aria-label="Library">
          <a role="tab" href="#/settings/controllers" aria-selected={page !== 'library'}>Controllers</a>
          {#if library}<a role="tab" href="#/settings/library" aria-selected={page === 'library'}>Chips and sensors</a>{/if}
        </div>
        {#if page === 'library'}{#if library}<LibrarySection />{/if}{:else}<ControllersSection />{/if}
        <p class="muted small boards">Your real boards are in their projects: <a class="inline" href="#/projects">Projects</a>.</p>
      {:else if current === 'profiles'}<ProfilesSection />
      {:else if current === 'measurement'}<MeasurementSection />
      {:else if current === 'firmware'}<FirmwareSection />
      {:else if current === 'storage'}<StorageSection />
      {:else if current === 'modules'}<ModulesSection />
      {:else if current === 'agents'}<AgentsSection />
      {:else}<HealthSection />{/if}
    </main>
  </div>
</div>

<style>
  .page { max-width: 1180px; margin: 0 auto; padding: 16px 24px 32px; display: flex; flex-direction: column; gap: 14px; }
  h1 { margin: 0; font-size: var(--fs-title); }
  .layout { display: grid; grid-template-columns: 230px minmax(0, 1fr); gap: 24px; align-items: start; }
  nav { position: sticky; top: 76px; }
  ul { list-style: none; margin: 0; padding: 0; display: flex; flex-direction: column; gap: 2px; }
  a { display: flex; flex-direction: column; gap: 1px; padding: 8px 12px; border-radius: var(--r-control); color: var(--text); text-decoration: none; }
  a:hover { background: var(--raised); }
  a.on { background: var(--sel); }
  a.on .lbl { color: var(--accent); }
  .lbl { font-weight: 600; font-size: var(--fs-heading); }
  .phone { display: none; width: 100%; }
  .subtabs { display: flex; gap: 4px 20px; border-bottom: 1px solid var(--line); margin-bottom: 14px; }
  .subtabs a { flex-direction: row; padding: 6px 0 8px; border-radius: 0; border-bottom: 2px solid transparent; margin-bottom: -1px; color: var(--muted); font-size: var(--fs-body); }
  .subtabs a:hover { background: none; color: var(--text); }
  .subtabs a[aria-selected='true'] { border-bottom-color: var(--accent); color: var(--text); font-weight: 600; }
  .content { min-width: 0; }
  .boards { margin: 16px 0 0; font-size: var(--fs-small); }
  .boards a.inline { display: inline; padding: 0; color: var(--accent); }
  .boards a.inline:hover { background: none; text-decoration: underline; }
  @media (max-width: 760px) {
    .page { padding: 12px; }
    .layout { grid-template-columns: minmax(0, 1fr); gap: 14px; }
    nav { position: static; }
    .wide { display: none; }
    .phone { display: block; }
  }
</style>
