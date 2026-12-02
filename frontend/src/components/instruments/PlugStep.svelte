<script lang="ts">
  // "Plug it in": what is plugged in, and which of it is this instrument. Kept by the adapter's serial number, or by its
  // USB socket when it has none. The page never opens a port to find out.
  import { api, type FoundPort, type SetupInstrument } from '../../lib/api';
  import { devPath } from '../../lib/format';
  import { setup } from '../../lib/setup.svelte';

  let { i, busy, run }: { i: SetupInstrument; busy: boolean; run: (fn: () => Promise<unknown>) => Promise<boolean> } = $props();

  const s = $derived(i.setting);
  type Option = { value: string | null; title: string; sub: string; note?: string; disabled?: boolean };
  const LABELS: Record<string, string> = { ppk2: 'PPK2', uart: 'UART adapter', usb: 'board USB' };
  const used = (p: FoundPort) => (p.used_by ? `It's the ${LABELS[p.used_by] ?? p.used_by} now.` : undefined);
  const options = $derived.by<Option[]>(() => {
    if (!s) return [];
    const out: Option[] = [];
    if (i.id !== 'uart') out.push({ value: 'auto', title: i.id === 'ppk2' ? 'The PPK2 that is plugged in' : 'Any ESP32, RP2040 or RP2350 board',
      sub: 'recognised by its USB ids', note: i.id === 'ppk2' ? 'Pick one below when you have two.' : undefined });
    for (const p of i.choices)
      out.push({ value: p.id, title: p.name, sub: [p.ids, p.serial, p.node].filter(Boolean).join(' · '), disabled: !!p.used_by,
        note: used(p) ?? (p.by === 'socket' ? `No serial number of its own: remembered by its USB socket (${p.socket}). In another socket, pick it again.` : undefined) });
    if (s.env) out.push({ value: null, title: 'As in .env', sub: `${s.env.startsWith('sim://') ? 'simulated' : devPath(s.env)}${s.env_there ? '' : ' · not there'}` });
    if (s.port && s.port !== 'auto' && !i.choices.some((p) => p.id === s.port)) {
      const [, v, p, who] = s.port.split(':');
      out.push({ value: s.port, title: 'The one picked before', sub: `${v}:${p} · ${decodeURIComponent(who).replace('@', 'USB socket ')} · not plugged in` });
    }
    return out;
  });
  const current = $derived(!s ? undefined : s.set ? s.port : s.env ? null : undefined);
  let choice = $state<string | null | undefined>(undefined);
  const selected = $derived(choice === undefined ? current : choice);
  const use = async () => {
    const port = selected ?? null;
    if (await run(() => setup.change(() => api.setInstrument(i.id, { port })))) choice = undefined;
  };
</script>

{#if i.module}
  <p>{i.choices.length ? `${i.choices[0].name} (${i.choices[0].ids}) is plugged in.` : 'No analyzer found. It works with FX2 ones: nanoDLA, and the 8-channel 24 MHz "Saleae" clones.'}</p>
  {#if !i.choices.length}<p class="muted">Not in the list? Unplug it, plug it in again, and it shows up here by itself.</p>{/if}
{:else}
  {#if i.id === 'ppk2'}<p>Into the port marked USB DATA/POWER, with its power switch on.</p>
  {:else if i.id === 'usb'}<p>The board's port only shows while it's awake. A board that the PPK2 powers: through an adapter that blocks the 5 V.</p>{/if}
  <div class="list" role="radiogroup" aria-label="Port">
    {#each options as o (String(o.value))}
      <label class="opt" class:off={o.disabled}>
        <input type="radio" name="port-{i.id}" checked={selected === o.value} disabled={o.disabled || busy} onchange={() => (choice = o.value)} />
        <span class="txt"><strong>{o.title}</strong><span class="mono muted small">{o.sub}</span>{#if o.note}<span class="small muted">{o.note}</span>{/if}</span>
      </label>
    {:else}
      <p class="none muted">No USB serial port found.</p>
    {/each}
  </div>
  <p class="muted small">Not in the list? Unplug it, plug it in again, and it shows up here by itself.</p>
  {#if choice !== undefined && choice !== current}
    <div><button class="btn small primary" type="button" disabled={busy} onclick={use}>Use this one</button></div>
  {/if}
{/if}

<style>
  p { margin: 0; }
  .small { font-size: var(--fs-small); }
  .list { border: 1px solid var(--line); border-radius: var(--r-control); max-width: 75ch; }
  .opt { display: flex; gap: 12px; padding: 10px 12px; align-items: flex-start; cursor: pointer; min-height: 44px; }
  .opt + .opt { border-top: 1px solid var(--line); }
  .opt.off { cursor: default; opacity: 0.65; }
  .opt input { accent-color: var(--accent); width: 16px; height: 16px; margin: 2px 0 0; flex: none; }
  .txt { display: flex; flex-direction: column; gap: 2px; min-width: 0; overflow-wrap: anywhere; }
  .txt strong { font-weight: 500; }
  .none { padding: 12px; }
</style>
