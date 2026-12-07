<script lang="ts">
  // "Shut down the Pi?" / "Restart this computer?": the one confirmation for Settings → Health → This computer and the
  // top bar's ⋯ menu. While a recording runs it names it and offers to stop it first; while firmware is flashing it
  // only says so; when the helper isn't set up on the computer it shows the one command that sets it up.
  import { api, type ComputerPower } from '../lib/api';
  import { hostPower } from '../lib/hostpower.svelte';
  import { live } from '../lib/live.svelte';
  import { dialogWords, type PowerAction } from '../lib/powerwords';
  import Dialog from './Dialog.svelte';
  import Command from './instruments/Command.svelte';

  let { action }: { action: PowerAction } = $props();

  let st = $state<ComputerPower | null>(null);
  let error = $state('');
  let busy = $state(false);

  async function load() {
    try {
      st = await api.computerPower();
      if (!busy) error = '';
    } catch (e) {
      error = (e as Error).message;
    }
  }
  // a recording that starts or a flash that ends while it's open
  $effect(() => {
    void load();
    const t = setInterval(() => void load(), 3000);
    return () => clearInterval(t);
  });

  const p = $derived(live.status?.power);
  const w = $derived(st ? dialogWords({ action, name: st.name, ready: st.ready, recording: st.recording, flashing: st.flashing,
                                        boardOn: !!(p?.can_switch && p.on) }) : null);

  async function go() {
    if (!st) return;
    busy = true;
    error = '';
    try {
      await hostPower.ask(action, st.recording != null, st.name, st.kind === 'pi');
    } catch (e) {
      error = (e as Error).message;
      void load();
    } finally {
      busy = false;
    }
  }
</script>

<Dialog title={w?.title ?? (action === 'reboot' ? 'Restart' : 'Shut down')} {busy} onclose={() => hostPower.close()}>
  {#if !st}
    {#if !error}<p class="muted">Reading…</p>{/if}
  {:else if w}
    <p>{w.body}</p>
    {#if !st.ready}
      <div class="cmd"><Command text={st.setup} /></div>
      {#if st.why === 'no_write'}
        <p class="muted small">It's set up, but the app may not write in its folder: run the command as the user who starts the containers (the user id in <code>.env</code>).</p>
      {:else}
        <p class="muted small">It says what it writes and asks before it changes anything; it needs your sudo password once. No setup.sh there, or an older one: <a href="/downloads/setup.sh" download="setup.sh">download setup.sh</a>. Undo: <code class="nowrap">{st.undo}</code></p>
      {/if}
    {/if}
    {#if w.note}<p class="note">{w.note}</p>{/if}
  {/if}
  {#if error}<p class="error" role="alert">{error}</p>{/if}
  {#snippet foot()}
    <button class="btn ghost" type="button" disabled={busy} onclick={() => hostPower.close()}>{w?.button ? 'Cancel' : 'Close'}</button>
    {#if w?.button}
      <button class="btn" class:danger={action === 'poweroff' || st?.recording} class:primary={action === 'reboot' && !st?.recording}
        type="button" disabled={busy} onclick={go}>{busy ? (action === 'reboot' ? 'Restarting…' : 'Shutting down…') : w.button}</button>
    {/if}
  {/snippet}
</Dialog>

<style>
  p { margin: 0; }
  .small { font-size: var(--fs-small); }
  code { font-family: var(--mono); font-size: var(--fs-small); overflow-wrap: anywhere; }
  .nowrap { white-space: nowrap; }
  .note { font-size: var(--fs-small); padding: 8px 10px; border-radius: var(--r-control); background: var(--raised); }
  /* the command box as Settings shows it (settings.css styles it only inside .settings) */
  .cmd :global(.s-cmd) { display: flex; align-items: flex-start; gap: 8px; min-width: 0; }
  .cmd :global(.s-cmd pre) { flex: 1; min-width: 0; margin: 0; padding: 8px 10px; border-radius: var(--r-control); background: var(--raised); font-family: var(--mono); font-size: var(--fs-small); overflow-x: auto; white-space: pre; line-height: 1.55; }
  .btn.danger { background: var(--rec-strong); border-color: var(--rec-strong); color: #fff; }
</style>
