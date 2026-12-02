<script lang="ts">
  // One board's upload token: hidden until Show, Copy, and New (asks first: its PlatformIO env needs the new one).
  // Used on the controller cards and in Settings → Firmware upload.
  import { copyText } from '../lib/copy';
  import { maskToken } from '../lib/firmware';
  import { uploads } from '../lib/uploads.svelte';

  let { controllerId, name, compact = false, onrenew }: { controllerId: number; name: string; compact?: boolean; onrenew?: () => void } = $props();

  const b = $derived(uploads.of(controllerId));
  let show = $state(false);
  let confirm = $state(false);
  let copied = $state(false);
  let busy = $state(false);
  let error = $state('');

  async function copy() {
    if (!b) return;
    copied = await copyText(b.token);
    if (copied) setTimeout(() => (copied = false), 2000);
  }
  async function renew() {
    busy = true;
    error = '';
    try {
      await uploads.renew(controllerId);
      confirm = false;
      show = true;
      onrenew?.();
    } catch (e) {
      error = (e as Error).message;
    } finally {
      busy = false;
    }
  }
</script>

{#if b}
  <span class="row" class:compact>
    <code class="tok" title={show ? '' : 'Hidden: Show or Copy'}>{show ? b.token : maskToken(b.token)}</code>
    {#if confirm}
      <span class="confirm small">The env for {name} then needs the new token.
        <button class="btn small" type="button" disabled={busy} onclick={renew}>New token</button>
        <button class="btn small ghost" type="button" onclick={() => (confirm = false)}>Cancel</button>
      </span>
    {:else}
      <button class="btn small ghost" type="button" onclick={() => (show = !show)}>{show ? 'Hide' : 'Show'}</button>
      <button class="btn small ghost" type="button" onclick={copy}>{copied ? 'Copied' : 'Copy'}</button>
      <button class="btn small ghost" type="button" onclick={() => (confirm = true)}>New…</button>
    {/if}
    {#if error}<span class="err small">{error}</span>{/if}
  </span>
{:else if uploads.loaded}
  <span class="faint small">–</span>
{:else}
  <span class="faint small">Loading…</span>
{/if}

<style>
  .row { display: inline-flex; flex-wrap: wrap; align-items: center; gap: 4px 6px; min-width: 0; }
  .tok { font-family: var(--mono); font-size: var(--fs-small); background: var(--raised); border-radius: var(--r-tag); padding: 2px 6px; overflow-wrap: anywhere; }
  .compact .tok { font-size: var(--fs-small); }
  .compact .btn { padding-inline: 6px; }
  .confirm { display: inline-flex; flex-wrap: wrap; align-items: center; gap: 6px; }
  .err { color: var(--rec); flex-basis: 100%; }
  .faint { color: var(--faint); }
</style>
