<script lang="ts">
  // Live's controls: Board power + voltage (or what powers it, when nothing here does), record, live/pause, save. In the
  // second column (column) as blocks under each other, else as a strip above the chart. In the strip REC and Stop aren't
  // repeated: the top row has them.
  import { api } from '../lib/api';
  import { fmtAmps, fmtCharge, fmtClock } from '../lib/format';
  import { frame } from '../lib/frame.svelte';
  import { bench, VOLTS_KEY } from '../lib/bench.svelte';
  import { live } from '../lib/live.svelte';
  import { canSwitchOff, powerNote } from '../lib/instruments';
  import RecordMenu from './RecordMenu.svelte';
  import SaveMenu from './SaveMenu.svelte';
  import RecNow from './frame/RecNow.svelte';

  let { column = false }: { column?: boolean } = $props();
  const align = $derived(column ? 'left' : 'right');

  const st = $derived(live.status);
  const p = $derived(st?.power);
  const session = $derived(st?.session?.active ? st.session.session : undefined);
  const on = $derived(p?.on);
  const maxV = $derived((p?.max_mv ?? 4200) / 1000);

  let volts = $state(initialVolts());
  let voltsTouched = false;
  let busy = $state(false);
  let error = $state('');
  let recordOpen = $state(false);
  /** Asked before switching off while a session records. */
  let confirmOff = $state(false);
  /** Shown after switching off: live was paused for you. */
  let offNotice = $state(false);

  function initialVolts(): string {
    const s = live.status?.power;
    if (s?.on && s.voltage_from === 'set' && s.voltage_mv) return (s.voltage_mv / 1000).toFixed(2);
    return rememberedVolts();
  }

  /** The bench board's default voltage; without one the one you last switched on at (default 3.70 V). */
  function rememberedVolts(): string {
    return (bench.onMv() / 1000).toFixed(2);
  }

  // While powered: follow the device's voltage (a session start, battery emulation, another browser).
  // While off: show the voltage "Turn on" will use, your remembered one, not whatever a battery
  // emulation left on the PPK2 (that could be 2.8 V). Typing in the field stops both until it's applied.
  $effect(() => {
    const powered = p?.on;
    const mv = p?.voltage_from === 'set' ? p.voltage_mv : null;
    if (voltsTouched) return;
    if (powered && mv) volts = (mv / 1000).toFixed(2);
    else if (!powered) volts = rememberedVolts(); // off or unknown: what Turn on will use
  });

  // Nothing comes in while the board is off or measuring is off: the live view is paused then, also when you
  // open the page or something else switches it off (idle timer, battery cutoff, another browser). It goes
  // back to live when power comes back, unless you paused it yourself.
  let prevIdle: boolean | null = null;
  $effect(() => {
    if (!p) return;
    const idle = live.idle;
    if (idle === prevIdle) return;
    prevIdle = idle;
    if (idle) live.pause('off');
    else if (live.pausedBy === 'off') live.resume();
  });
  // Back to live, from here or from the chart
  $effect(() => { if (!live.paused) offNotice = false; });

  const wantMv = $derived.by(() => {
    const v = parseFloat(volts.replace(',', '.'));
    return Number.isFinite(v) ? Math.round(v * 1000) : null;
  });
  const voltsValid = $derived(wantMv != null && wantMv >= 800 && wantMv <= maxV * 1000);
  /** Powered, but the field says another voltage: offer "Set". */
  const voltsChanged = $derived(!!on && voltsValid && p?.voltage_mv !== wantMv);

  async function run(fn: () => Promise<unknown>) {
    busy = true;
    error = '';
    try {
      await fn();
      await live.pollStatus();
      return true;
    } catch (e) {
      error = (e as Error).message;
      return false;
    } finally {
      busy = false;
    }
  }

  function rememberVolts() {
    voltsTouched = false;
    try {
      localStorage.setItem(VOLTS_KEY, volts);
    } catch { /* storage blocked */ }
  }

  async function powerOn() {
    if (!voltsValid || wantMv == null) {
      error = `Voltage must be 0.80 – ${maxV.toFixed(2)} V`;
      return;
    }
    offNotice = false;
    const ok = await run(async () => {
      await bench.powerOn(wantMv);
    });
    if (ok) {
      rememberVolts();
      if (live.paused) live.resume();
    }
  }

  async function applyVolts() {
    if (wantMv == null || !voltsValid) return;
    if (await run(() => api.power({ voltage_mv: wantMv }))) rememberVolts();
  }

  function askPowerOff() {
    if (session) confirmOff = true;
    else void powerOff(false);
  }

  async function powerOff(stopRecording: boolean) {
    confirmOff = false;
    const ok = await run(async () => {
      if (stopRecording) await api.stopSession(true);
      else await api.power({ on: false });
    });
    if (ok) {
      live.pause(live.idle ? 'off' : 'user');
      offNotice = true;
    }
  }

  async function stopMeasuring() {
    offNotice = false;
    await run(() => api.setStream(false));
  }

  // Why it's off, when the app (not you) switched it off.
  const offReason = $derived.by(() => {
    const c = p?.changed;
    if (on !== false || !c || c.on) return '';
    if (c.by === 'idle') return `Switched off at ${fmtClock(c.at).slice(0, 5)}: nobody was watching and nothing recorded.`;
    if (c.by === 'session') return `Switched off at ${fmtClock(c.at).slice(0, 5)} when the session stopped.`;
    if (c.by === 'agent') return `Switched off at ${fmtClock(c.at).slice(0, 5)} by an agent (MCP).`;
    return '';
  });
  const note = $derived(powerNote(p));
  /** What the recording measured so far. */
  const recSum = $derived(session?.charge_c != null && session.measured_s > 0 ? `${fmtAmps(session.charge_c / session.measured_s)} average, ${fmtCharge(session.charge_c)}` : '');
  /** The column says the state above the button, the strip in it. */
  const offWord = $derived(on == null ? 'Power ?' : 'Off');
  $effect(() => () => { frame.saveOpen = false; });
  const idleMin = $derived(Math.round((st?.idle_power_off.after_s ?? 0) / 60));
</script>

{#snippet power()}
  <div class="group">
    {#if p && !p.can_switch}
      <span class="muted">Powered over USB</span>
    {:else if on}
      <button class="btn power on" type="button" disabled={busy || !p?.connected} onclick={askPowerOff} title="Switch the board off">
        <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.5" stroke-linecap="round" aria-hidden="true"><path d="M12 3v9M6.3 6.3a8 8 0 1011.4 0"></path></svg>
        On{#if !column} · {((p?.voltage_mv ?? 0) / 1000).toFixed(2)} V{/if}
      </button>
    {:else}
      <button class="btn power" type="button" disabled={busy || !p?.connected || !voltsValid} onclick={powerOn} title="Set the voltage and power the board">
        <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.5" stroke-linecap="round" aria-hidden="true"><path d="M12 3v9M6.3 6.3a8 8 0 1011.4 0"></path></svg>
        {column ? '' : `${offWord} · `}Turn on
      </button>
      {#if on == null && p?.after_dropout?.on !== false}
        <button class="btn ghost" type="button" disabled={busy || !canSwitchOff(p)} onclick={askPowerOff} title={p?.after_dropout ? "Leave the board off when the PPK2 is back" : 'State unknown after a restart: make sure the board is off'}>Off</button>
      {/if}
    {/if}
    {#if p?.can_set ?? true}<form class="volts" onsubmit={(e) => { e.preventDefault(); if (on) applyVolts(); else powerOn(); }}>
      <span class="input-unit" class:bad={!voltsValid}>
        <input type="text" inputmode="decimal" bind:value={volts} oninput={() => (voltsTouched = true)} aria-label="Board voltage in volts" size="4"
          disabled={!!session?.battery} title={session?.battery ? 'Battery emulation sets the voltage while this session records' : undefined} />
        <span class="muted">V</span>
      </span>
      {#if voltsChanged}<button class="btn small" type="submit" disabled={busy}>Set</button>{/if}
    </form>{/if}
  </div>

{/snippet}

{#snippet view()}
    {#if live.paused}
      <button class="btn" type="button" onclick={() => live.resume()}><span class="dot ok"></span>Back to live</button>
    {:else}
      <button class="btn ghost" type="button" onclick={() => live.pause()}>
        <span class="dot" class:ok={live.wsOpen}></span>{live.wsOpen ? 'Live · Pause' : 'Connecting…'}
      </button>
    {/if}
{/snippet}

{#snippet record()}
      <div class="anchor">
        <button class="btn record" type="button" aria-expanded={recordOpen} onclick={() => (recordOpen = !recordOpen)}>
          <span class="dot" style="background:#fff"></span>Record
          <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.5" aria-hidden="true"><path d="M6 9l6 6 6-6"></path></svg>
        </button>
        {#if recordOpen}<RecordMenu {align} onclose={() => (recordOpen = false)} />{/if}
      </div>
{/snippet}

{#snippet save()}
    <div class="anchor">
      <button class="btn ghost" type="button" aria-expanded={frame.saveOpen} onclick={() => (frame.saveOpen = !frame.saveOpen)}>Save…</button>
      {#if frame.saveOpen}<SaveMenu {align} onclose={() => (frame.saveOpen = false)} />{/if}
    </div>
{/snippet}

{#snippet notes()}
  {#if confirmOff}
    <div class="note warn" role="alertdialog" aria-label="Power off while recording">
      <span>Session <strong>{session?.name}</strong> is recording. Stop it too?</span>
      <span class="spacer"></span>
      <button class="btn small" type="button" onclick={() => powerOff(true)}>Stop recording + power off</button>
      <button class="btn small ghost" type="button" onclick={() => powerOff(false)}>Power off, keep recording</button>
      <button class="btn small ghost" type="button" onclick={() => (confirmOff = false)}>Cancel</button>
    </div>
  {:else if offNotice && on === false}
    <div class="note" aria-live="polite">
      <span>Board off · live view paused.</span>
      <span class="spacer"></span>
      <button class="btn small ghost" type="button" disabled={busy} onclick={stopMeasuring}>Stop measuring too</button>
      <button class="btn small ghost" type="button" onclick={() => live.resume()}>Back to live</button>
      <button class="btn small ghost icon" type="button" aria-label="Close" onclick={() => (offNotice = false)}>×</button>
    </div>
  {:else if offReason}
    <div class="note faint">{offReason}</div>
  {:else if on && idleMin && !session}
    <div class="note faint">Switches off by itself after {idleMin} min with no browser open and nothing recording.</div>
  {/if}
  {#if note}<div class="note" class:alert={note.warn} role="status">{note.text}</div>{/if}
  {#if error}<div class="note error">{error}</div>{/if}
{/snippet}

{#if column}
  <section class="column" aria-label="Controls">
    <div class="block">
      <div class="label">Board power{p?.can_switch !== false && !on ? (on == null ? ' · unknown' : ' · off') : ''}</div>
      {@render power()}
      {@render notes()}
    </div>
    <div class="block">
      {#if session}
        <div class="label recname" title={session.name}>Recording “{session.name}”</div>
        <RecNow />
        {#if recSum}<div class="muted small">{recSum}</div>{/if}
      {:else}
        <div class="label">Recording</div>
        {@render record()}
      {/if}
    </div>
    <div class="block wide">
      <div class="label">View</div>
      {@render view()}
      {@render save()}
    </div>
  </section>
{:else}
  <section class="strip panel" aria-label="Controls">
    {@render power()}
    <span class="sep" aria-hidden="true"></span>
    <div class="group">{@render view()}</div>
    <span class="sep" aria-hidden="true"></span>
    <div class="group">
      {#if session}<span class="recname muted" title={session.name}>Recording “{session.name}”</span>{:else}{@render record()}{/if}
      {@render save()}
    </div>
    {@render notes()}
  </section>
{/if}

<style>
  .strip { display: flex; flex-wrap: wrap; align-items: center; gap: 10px 14px; padding: 10px 14px; }
  .group { display: flex; flex-wrap: wrap; align-items: center; gap: 8px; }
  .sep { width: 1px; align-self: stretch; background: var(--line); }
  .anchor { position: relative; }
  .power { gap: 8px; font-weight: 600; min-width: 150px; justify-content: center; }
  .power.on { background: var(--ok); border-color: var(--ok); color: var(--on-accent); }
  .volts { display: flex; align-items: center; gap: 6px; }
  .volts .input-unit { width: 92px; min-height: 36px; }
  .input-unit.bad { border-color: var(--rec); }
  .strip .recname { max-width: 260px; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
  .note { flex-basis: 100%; display: flex; flex-wrap: wrap; align-items: center; gap: 6px 10px; font-size: var(--fs-body); }
  .note.warn { padding: 8px 10px; border-radius: var(--r-control); background: var(--rec-bg); }
  .note:not(.warn):not(.faint):not(.error) { padding: 6px 10px; border-radius: var(--r-control); background: var(--raised); }
  .note.alert:not(.warn):not(.faint):not(.error) { background: var(--warn-bg); color: var(--warn); }
  .spacer { flex: 1 1 auto; }
  .block { display: flex; flex-direction: column; align-items: flex-start; gap: 10px; padding: 14px; border-top: 1px solid var(--line); }
  .column .block:last-child { border-bottom: 1px solid var(--line); }
  .label { font-size: var(--fs-small); color: var(--muted); overflow-wrap: anywhere; }
  .column .label.recname { display: -webkit-box; -webkit-box-orient: vertical; -webkit-line-clamp: 2; line-clamp: 2; overflow: hidden; }
  .column .group { width: 100%; }
  .column .power { flex: 1 1 100px; min-width: 0; }
  .column .power.on { background: var(--raised); border-color: var(--line); color: var(--text); }
  .column .power.on svg { color: var(--ok); }
  .column .volts .input-unit { width: 84px; }
  .column .note { flex-basis: auto; width: 100%; font-size: var(--fs-small); }
  .column .note .spacer { display: none; }
  .wide > :global(.btn), .wide .anchor, .wide .anchor > :global(.btn) { width: 100%; }
  .small { font-size: var(--fs-small); }
  @media (max-width: 720px) {
    .sep { display: none; }
    .power { min-width: 0; }
  }
</style>
