<script lang="ts">
  import AgentBanner from './components/AgentBanner.svelte';
  import AgentDeletions from './components/AgentDeletions.svelte';
  import ComputerBanner from './components/ComputerBanner.svelte';
  import BenchStrip from './components/BenchStrip.svelte';
  import FlashBanner from './components/FlashBanner.svelte';
  import PowerDialog from './components/PowerDialog.svelte';
  import PowerScreen from './components/PowerScreen.svelte';
  import ScratchBench from './components/ScratchBench.svelte';
  import TopBar from './components/TopBar.svelte';
  import Landing from './routes/Landing.svelte';
  import Library from './routes/Library.svelte';
  import Project from './routes/Project.svelte';
  import Projects from './routes/Projects.svelte';
  import Settings from './routes/Settings.svelte';
  import { agents } from './lib/agents.svelte';
  import { hostPower } from './lib/hostpower.svelte';
  import { live } from './lib/live.svelte';
  import { router } from './lib/router.svelte';
  import { scratchDialog } from './lib/scratch.svelte';
  import { theme } from './lib/theme.svelte';

  $effect(() => theme.apply());
  $effect(() => {
    live.start();
    agents.start();
    return () => {
      live.stop();
      agents.stop();
    };
  });
  const r = $derived(router.route);
</script>

<TopBar />
<ComputerBanner />
<BenchStrip />
<AgentBanner />
<AgentDeletions />
<FlashBanner />
{#if 'id' in r}
  {#key r.id}<Project id={r.id} />{/key}
{:else if r.name === 'library'}
  <Library tab={r.tab} />
{:else if r.name === 'settings'}
  <Settings section={r.section} item={r.item} />
{:else if r.name === 'projects'}
  {#key r.query.toString()}<Projects />{/key}
{:else}
  <Landing />
{/if}
{#if scratchDialog.open}<ScratchBench />{/if}
{#if hostPower.asking}<PowerDialog action={hostPower.asking} />{/if}
{#if hostPower.after}<PowerScreen />{/if}
<!-- room for the phone's tab bar at the bottom (TopBar) -->
<div class="tabroom" aria-hidden="true"></div>

<style>
  .tabroom { display: none; }
  @media (max-width: 720px) { .tabroom { display: block; height: 72px; } }
</style>
