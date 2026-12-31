<script lang="ts">
  // Settings: the bench and the system, one section at a time (#/settings/<section>), picked from the list on the left
  // (a dropdown on phones). It opens on Measurement & safety. What projects pick from is in the Library.
  import AgentsSection from '../components/settings/AgentsSection.svelte';
  import BackupsSection from '../components/settings/BackupsSection.svelte';
  import FirmwareSection from '../components/settings/FirmwareSection.svelte';
  import InstrumentsSection from '../components/settings/InstrumentsSection.svelte';
  import HealthSection from '../components/settings/HealthSection.svelte';
  import MeasurementSection from '../components/settings/MeasurementSection.svelte';
  import ModulesSection from '../components/settings/ModulesSection.svelte';
  import StorageSection from '../components/settings/StorageSection.svelte';
  import '../components/settings/settings.css';

  let { section, item }: { section?: string; item?: string } = $props();

  const GROUPS = [
    { label: 'Bench', sections: [
      { id: 'measurement', label: 'Measurement & safety', hint: 'Idle power-off, spike filter, record presets' },
      { id: 'instruments', label: 'Instruments', hint: 'What is on this bench, its ports, a guide each' },
      { id: 'firmware', label: 'Firmware upload', hint: 'Uploads, a token per board, build setup' },
      { id: 'modules', label: 'Modules', hint: 'Logic analyzer and other extras' },
    ] },
    { label: 'System', sections: [
      { id: 'storage', label: 'Storage', hint: 'Disk space and data per session' },
      { id: 'backups', label: 'Backups', hint: 'Where backups and the archive go' },
      { id: 'agents', label: 'Agents (MCP)', hint: 'Connect AI agents, hardware control' },
      { id: 'health', label: 'System health', hint: 'Services, instruments, live buffer' },
    ] },
  ];
  const current = $derived(GROUPS.some((g) => g.sections.some((s) => s.id === section)) ? section! : 'measurement');
</script>

<div class="page">
  <h1>Settings</h1>
  <div class="layout">
    <nav aria-label="Settings sections">
      <select class="input phone" value={current} onchange={(e) => (location.hash = `#/settings/${(e.target as HTMLSelectElement).value}`)} aria-label="Section">
        {#each GROUPS as g (g.label)}
          <optgroup label={g.label}>{#each g.sections as s (s.id)}<option value={s.id}>{s.label}</option>{/each}</optgroup>
        {/each}
      </select>
      <div class="wide panel">
        {#each GROUPS as g (g.label)}
          <h2 id="set-{g.label}">{g.label}</h2>
          <ul aria-labelledby="set-{g.label}">
            {#each g.sections as s (s.id)}
              <li><a href="#/settings/{s.id}" class:on={current === s.id} aria-current={current === s.id ? 'page' : undefined}>
                <span class="lbl">{s.label}</span><span class="hint">{s.hint}</span></a></li>
            {/each}
          </ul>
        {/each}
      </div>
    </nav>
    <div class="content settings">
      {#if current === 'firmware'}<FirmwareSection />
      {:else if current === 'instruments'}<InstrumentsSection {item} />
      {:else if current === 'modules'}<ModulesSection />
      {:else if current === 'storage'}<StorageSection />
      {:else if current === 'backups'}<BackupsSection />
      {:else if current === 'agents'}<AgentsSection />
      {:else if current === 'health'}<HealthSection />
      {:else}<MeasurementSection />{/if}
    </div>
  </div>
</div>

<style>
  .page { max-width: 1400px; margin: 0 auto; padding: 16px 24px 32px; display: flex; flex-direction: column; gap: 16px; }
  h1 { margin: 0; font-size: var(--fs-title); }
  .layout { display: grid; grid-template-columns: 280px minmax(0, 1fr); gap: 16px; align-items: start; }
  nav { position: sticky; top: calc(var(--topbar-h) + 16px); }
  .wide { padding: 8px; border-radius: var(--r-panel); }
  h2 { margin: 0; padding: 8px 12px 4px; font-size: var(--fs-caption); font-weight: 600; letter-spacing: 0.06em; text-transform: uppercase; color: var(--muted); }
  ul + h2 { padding-top: 16px; }
  ul { list-style: none; margin: 0; padding: 0; display: flex; flex-direction: column; gap: 2px; }
  a { display: flex; flex-direction: column; gap: 2px; padding: 8px 12px; border-radius: var(--r-control); color: var(--text); text-decoration: none; }
  a:hover { background: var(--raised); }
  a.on { background: var(--sel); }
  .lbl { font-weight: 500; font-size: var(--fs-body); }
  a.on .lbl { font-weight: 600; }
  .phone { display: none; width: 100%; }
  .content { min-width: 0; }
  @media (max-width: 760px) {
    .page { padding: 12px; }
    .layout { grid-template-columns: minmax(0, 1fr); }
    nav { position: static; }
    .wide { display: none; }
    .phone { display: block; }
  }
</style>
