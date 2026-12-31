<script lang="ts">
  // One second of samples: they come in at the right rate, none lost. Doesn't touch the board's power.
  import { api } from '../../lib/api';
  import { fmtAmps } from '../../lib/format';
  import { lostBetween } from '../../lib/lost';
  import { live } from '../../lib/live.svelte';

  let { onok }: { onok: () => void } = $props();
  let busy = $state(false);
  let result = $state<{ ok: boolean; text: string } | null>(null);
  const m = $derived(live.status?.meter);

  async function test() {
    busy = true;
    result = null;
    try {
      const a = await api.status();
      await new Promise((r) => setTimeout(r, 1200));
      const b = await api.status();
      if (!a.meter?.streaming || !b.meter) throw new Error("it isn't measuring");
      const end = b.buffer.end_idx;
      const lost = lostBetween(a.meter.stream, b.meter.stream);
      const n = b.meter.stream.samples - a.meter.stream.samples;
      const s = await api.rangeStats(end - 100_000, end);
      const rate = n / (b.time - a.time);
      const ok = rate > 90_000 && rate < 110_000 && lost === 0;
      result = { ok, text: `1 second: ${Math.round(rate / 1000)} kS/s, ${lost} samples lost, ${fmtAmps(s.mean_a)} on average${live.status?.power.on ? '' : ' (the board is off)'}` };
      if (ok) onok();
    } catch (e) {
      result = { ok: false, text: (e as Error).message };
    } finally {
      busy = false;
    }
  }
</script>

{#if m && m.connected && !m.streaming}
  <p>Measuring is off. <button class="btn small" type="button" onclick={() => api.setStream(true).then(() => live.pollStatus()).catch((e) => (result = { ok: false, text: e.message }))}>Start measuring</button></p>
{/if}
<div class="row">
  <button class="btn small" type="button" disabled={busy || !m?.streaming} onclick={test}>{busy ? 'Testing…' : result ? 'Test again' : 'Test for 1 second'}</button>
  {#if result}<span class:ok={result.ok} class:bad={!result.ok} role="status">{result.ok ? '✓ ' : ''}{result.text}</span>{/if}
</div>
<p class="muted">This doesn't switch the board's power.</p>

<style>
  p { margin: 0; }
  .row { display: flex; gap: 8px 12px; align-items: center; flex-wrap: wrap; }
  .ok { color: var(--ok); }
  .bad { color: var(--rec); }
</style>
