<script lang="ts">
  // "Give Inspector Watt access": the setup script, with the exact command for this device. Never piped into a shell: it's
  // downloaded, read, then run by a person.
  import type { FoundPort } from '../../lib/api';
  import { GITHUB } from '../../lib/setup.svelte';
  import Command from './Command.svelte';

  let { port, what, there = true }: { port: FoundPort | null; what: string; there?: boolean } = $props();
  const thing = $derived(({ ppk2: 'The PPK2', usb: "The board's port", adapter: 'This adapter', analyzer: 'The analyzer' } as Record<string, string>)[what] ?? 'It');
</script>

{#if !port && !there}
  <p>Plug it in first: then this page can see whether Inspector Watt may open it.</p>
{:else if !port || port.access === 'ok'}
  <p>Inspector Watt may open it{#if port} <span class="mono">({port.node})</span>{/if}.</p>
{:else if port.access === 'blocked'}
  <p>{thing} (<span class="mono">{port.ids}</span>) is there, but the container may not open this kind of port. Your <code>compose.yaml</code> is older than this version: get the new one, then run this in its folder.</p>
  <div class="dl"><a class="btn small" href="/downloads/compose.yaml" download="compose.yaml">Download compose.yaml</a><span class="muted small">A clone of the repository has it after <code>git pull</code>.</span></div>
  <Command text="docker compose up -d" />
{:else}
  <p>{thing} (<span class="mono">{port.ids}</span>) is there, but Inspector Watt may not open it.
    {#if port.kind === 'unknown'}It isn't one of the devices the setup script knows, so name it. {/if}Download the setup script, read it (it runs as root), then run it once on the bench PC:</p>
  <div class="dl"><a class="btn small" href="/downloads/setup.sh" download="setup.sh">Download setup.sh</a><a href={GITHUB} target="_blank" rel="noreferrer">On GitHub</a></div>
  <Command text="less setup.sh" />
  <Command text={port.kind === 'unknown' ? `sudo sh setup.sh add ${port.ids}` : 'sudo sh setup.sh'} />
  <p class="muted">Then unplug it and plug it in again. This step turns green by itself. Did you run it before? <code>sh setup.sh check</code> says what it sees.</p>
{/if}

<style>
  p { margin: 0; }
  .small { font-size: var(--fs-small); }
  .dl { display: flex; gap: 8px 12px; align-items: center; flex-wrap: wrap; }
  code { font-family: var(--mono); font-size: var(--fs-small); }
</style>
