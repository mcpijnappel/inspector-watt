<script lang="ts">
  // While a session records, on every page: REC with its time, and Stop.
  import { api } from '../../lib/api';
  import { fmtDuration } from '../../lib/format';
  import { live } from '../../lib/live.svelte';

  const session = $derived(live.status?.session?.active ? live.status.session.session : undefined);
  let stopping = $state(false);
  let error = $state('');

  async function stop() {
    stopping = true;
    error = '';
    try {
      await api.stopSession();
      await live.pollStatus();
    } catch (e) {
      error = (e as Error).message;
    } finally {
      stopping = false;
    }
  }
</script>

{#if session}
  <div class="rec" role="group" aria-label="Recording {session.name}">
    <span class="recpill" title="Recording session #{session.id} {session.name}"><span class="dot"></span>REC {fmtDuration(session.duration_s)}</span>
    <button class="btn" type="button" disabled={stopping} onclick={stop}>Stop</button>
  </div>
{/if}
{#if error}<div class="error" role="alert">{error}</div>{/if}

<style>
  .rec { display: flex; align-items: center; gap: 8px; }
  .recpill { display: inline-flex; align-items: center; gap: 7px; min-height: 34px; padding: 0 13px; border-radius: var(--r-pill); background: var(--rec-strong); color: #fff; font-weight: 600; white-space: nowrap; font-variant-numeric: tabular-nums; }
  .dot { background: #fff; }
  @media (max-width: 720px) { .recpill { padding: 0 10px; } .btn { padding: 0 12px; } }
</style>
