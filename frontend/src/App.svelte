<script lang="ts">
  import AgentBanner from './components/AgentBanner.svelte';
  import AgentDeletions from './components/AgentDeletions.svelte';
  import ComputerBanner from './components/ComputerBanner.svelte';
  import BenchStrip from './components/BenchStrip.svelte';
  import FlashBanner from './components/FlashBanner.svelte';
  import PowerDialog from './components/PowerDialog.svelte';
  import PowerScreen from './components/PowerScreen.svelte';
  import ScratchBench from './components/ScratchBench.svelte';
  import Column from './components/frame/Column.svelte';
  import Menu from './components/frame/Menu.svelte';
  import TopRow from './components/frame/TopRow.svelte';
  import Landing from './routes/Landing.svelte';
  import Library from './routes/Library.svelte';
  import Project from './routes/Project.svelte';
  import Projects from './routes/Projects.svelte';
  import Settings from './routes/Settings.svelte';
  import { agents } from './lib/agents.svelte';
  import { frame } from './lib/frame.svelte';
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

  let main: HTMLElement;
</script>

<button class="skip" type="button" onclick={() => main.focus()}>Skip to the page</button>
<div class="app">
  <Menu />
  {#if frame.shown.column}<Column onclose={() => frame.closeList()} />{/if}
  <div class="view" inert={frame.drawer}>
    {#if !frame.shown.column}<TopRow />{/if}
    <ComputerBanner />
    <BenchStrip />
    <AgentBanner />
    <AgentDeletions />
    <FlashBanner />
    <main bind:this={main} tabindex="-1">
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
    </main>
  </div>
</div>
{#if frame.drawer && frame.kind && !frame.shown.column}
  <!-- a click next to it closes it; the keyboard has Escape and its own button -->
  <div class="shade" role="presentation" onclick={() => frame.closeList()}></div>
  <Column over onclose={() => frame.closeList()} />
{/if}
{#if scratchDialog.open}<ScratchBench />{/if}
{#if hostPower.asking}<PowerDialog action={hostPower.asking} />{/if}
{#if hostPower.after}<PowerScreen />{/if}

<style>
  .app { display: flex; align-items: flex-start; }
  .view { flex: 1 1 0; min-width: 0; padding-bottom: var(--bottom-h); /* room for the phone's bar */ }
  main { outline: none; }
  .shade { position: fixed; inset: 0 0 0 var(--rail-w); z-index: 45; background: var(--backdrop); }
  .skip { position: fixed; left: 12px; top: -60px; z-index: 120; min-height: 44px; padding: 0 16px; border: 1px solid var(--line); border-radius: var(--r-control); background: var(--panel); color: var(--text); font-weight: 600; cursor: pointer; }
  .skip:focus { top: 12px; }
</style>
