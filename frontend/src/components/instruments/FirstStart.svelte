<script lang="ts">
  // "What is on your bench?": on a new install instead of the welcome page (routes/Landing.svelte), and from Settings ›
  // Instruments. Saved by the api, no restart; then the guides of what was ticked, one by one.
  import { api } from '../../lib/api';
  import { guideHref, setup } from '../../lib/setup.svelte';

  let { onskip }: { onskip: () => void } = $props();

  const WHAT: Record<string, string> = {
    ppk2: 'Powers the board and measures its current',
    uart: "Reads the log from the board's TX pin",
    usb: "The board's own USB: console, uploads, or its log",
    analyzer: "I2C, SPI and UART on the board's pins",
  };
  let ticked = $state<Record<string, boolean>>({});
  let busy = $state(false);
  let error = $state('');

  $effect(() => setup.watch());
  const first = $derived(setup.data?.first_start ?? false);
  /** A new install: what's plugged in. Else what's on this bench now. */
  const on = (id: string) => {
    const i = setup.byId(id);
    if (!i) return false;
    if (ticked[id] != null) return ticked[id];
    return first ? found(id) > 0 : i.on_bench;
  };
  function found(id: string): number {
    const i = setup.byId(id);
    const kinds = { ppk2: 'ppk2', uart: 'uart', usb: 'board', analyzer: 'analyzer' } as Record<string, string>;
    return i?.choices.filter((p) => p.kind === kinds[id]).length ?? 0;
  }
  function says(id: string): string {
    const n = found(id);
    if (id === 'uart' && n > 1) return `${n} found, pick yours next`;
    if (n) return 'found on USB';
    return id === 'usb' ? 'not seen now (normal while it sleeps)' : 'not found';
  }

  async function save() {
    const fresh = first; // the answer changes it
    busy = true;
    error = '';
    try {
      const ids = (setup.data?.instruments ?? []).map((i) => i.id);
      const want = ids.filter((id) => on(id));
      const s = await setup.change(() => api.firstStart({ on: want }));
      const next = s.instruments.find((i) => i.on_bench && !i.finished);
      if (next) location.hash = guideHref(next.id);
      else onskip();
    } catch (e) {
      error = (e as Error).message;
    } finally {
      busy = false;
    }
  }
  async function skip() {
    error = '';
    try {
      if (first) await setup.change(() => api.firstStart({ skip: true }));
      onskip();
    } catch (e) {
      error = (e as Error).message;
    }
  }
  const any = $derived((setup.data?.instruments ?? []).some((i) => on(i.id)));
</script>

<div class="first">
  <h1>What is on your bench?</h1>
  <p class="muted">Tick what you have. You can change it later in Settings › Instruments.</p>
  {#if setup.error || error}<div class="s-banner">{error || setup.error}</div>{/if}
  {#if setup.data}
    <div class="panel list">
      {#each setup.data.instruments as i (i.id)}
        <label class="row">
          <input type="checkbox" checked={on(i.id)} onchange={(e) => (ticked[i.id] = (e.target as HTMLInputElement).checked)} />
          <span class="txt"><strong>{i.label}</strong><span class="muted small">{WHAT[i.id] ?? ''}</span></span>
          <span class="small state" class:muted={!found(i.id)}>{#if found(i.id)}<span class="dot ok"></span>{/if}{says(i.id)}</span>
        </label>
      {/each}
    </div>
    <p class="muted small">No PPK2? That's fine: without one you get the logs and buses, with phases and cycle times, and no current.</p>
    <div class="acts">
      <button class="btn primary" type="button" disabled={busy || (first && !any)} onclick={save}>{first ? 'Set these up' : 'Save'}</button>
      <button class="btn ghost" type="button" disabled={busy} onclick={skip}>{first ? 'Skip for now' : 'Cancel'}</button>
    </div>
  {:else if !setup.error}
    <p class="faint">Loading…</p>
  {/if}
</div>

<style>
  .first { display: flex; flex-direction: column; gap: 14px; max-width: 760px; }
  h1 { margin: 0; font-size: var(--fs-title); }
  p { margin: 0; max-width: 72ch; }
  .small { font-size: var(--fs-small); }
  .list { padding: 0 16px; }
  .row { display: flex; align-items: center; gap: 6px 12px; padding: 12px 0; cursor: pointer; flex-wrap: wrap; }
  .row + .row { border-top: 1px solid var(--line); }
  .row input { width: 18px; height: 18px; accent-color: var(--accent); margin: 0; }
  .txt { flex: 1; min-width: min(200px, 70%); display: flex; flex-direction: column; gap: 2px; }
  .txt strong { font-weight: 600; }
  .state { display: inline-flex; gap: 6px; align-items: center; }
  .acts { display: flex; gap: 8px; flex-wrap: wrap; }
  @media (max-width: 560px) { .state { flex-basis: 100%; padding-left: 30px; } }
</style>
