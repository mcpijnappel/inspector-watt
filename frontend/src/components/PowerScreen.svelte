<script lang="ts">
  // The full screen after Restart or Shut down: what is happening, when it's safe to unplug, and (restarting) how long
  // it has been waiting. The page reloads by itself once the computer is back (hostpower.svelte.ts).
  import { hostPower } from '../lib/hostpower.svelte';
  import { afterWords, waited } from '../lib/powerwords';

  const a = $derived(hostPower.after!);
  const w = $derived(afterWords(a.action, a.name, a.pi, hostPower.gone));
  /** The Pi's text, around a green dot after "green light". */
  const parts = $derived(w.body.split('green light'));
  const slow = $derived(a.action === 'reboot' && hostPower.elapsed > 180);
  let head = $state<HTMLHeadingElement | null>(null);
  $effect(() => head?.focus());
</script>

<div class="screen" role="alertdialog" aria-modal="true" aria-labelledby="power-t" aria-describedby="power-d">
  <div class="box">
    <svg class="icon" width="28" height="28" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" aria-hidden="true">
      {#if a.action === 'reboot'}<path d="M21 12a9 9 0 1 1-3-6.7"></path><path d="M21 4v5h-5"></path>
      {:else}<path d="M12 2v10"></path><path d="M18.4 6.6a9 9 0 1 1-12.8 0"></path>{/if}
    </svg>
    <h1 id="power-t" tabindex="-1" bind:this={head}>{w.title}</h1>
    <p id="power-d">{#if parts.length === 2}{parts[0]}green light <span class="led" aria-hidden="true"></span>{parts[1]}{:else}{w.body}{/if}</p>
    <p class="foot" aria-live="polite">
      {#if a.action === 'reboot'}
        <span class="mono">{hostPower.gone ? 'waiting' : 'stopping'} · {waited(hostPower.elapsed)}</span>
      {:else}{w.foot}{/if}
    </p>
    {#if slow}
      <p class="muted small">Taking longer than usual. Is it still plugged in? <button class="btn small" type="button" onclick={() => location.reload()}>Reload</button></p>
    {/if}
  </div>
</div>

<style>
  .screen { position: fixed; inset: 0; z-index: 200; display: flex; align-items: center; justify-content: center; padding: 24px 16px; background: var(--bg); overflow: auto; }
  .box { max-width: 440px; display: flex; flex-direction: column; align-items: center; gap: 12px; text-align: center; }
  .icon { color: var(--muted); }
  h1 { margin: 0; font-family: var(--display); font-size: var(--fs-title); font-weight: 600; }
  p { margin: 0; }
  .foot { color: var(--faint); font-size: var(--fs-small); min-height: 1.4em; }
  .small { font-size: var(--fs-small); display: flex; flex-wrap: wrap; align-items: center; justify-content: center; gap: 8px; }
  .led { display: inline-block; width: 10px; height: 10px; border-radius: 50%; background: var(--ok); vertical-align: middle; }
</style>
