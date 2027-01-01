<script lang="ts">
  // The bench chip's menu: the board on the bench (Change board), its power (Turn on / off, or what powers it when nothing
  // here does), and the bench's instruments (lib/instruments.ts: only the ones this bench has), with the board USB's console actions and a link to
  // System health. When the board (or its pin map) puts a signal elsewhere than its analyzer clip sat: which clips to move.
  // Changing the board while it is powered switches it off first (the next board may not take the same voltage); not
  // possible while a session records. The new board's voltage limit applies at once.
  import ClipMoves from './ClipMoves.svelte';
  import { api } from '../lib/api';
  import { bench } from '../lib/bench.svelte';
  import { volts } from '../lib/controllers';
  import { fmtClock } from '../lib/format';
  import { canSwitchOff, powerNote, type Instrument } from '../lib/instruments';
  import { live } from '../lib/live.svelte';
  import { logview } from '../lib/logview.svelte';
  import { outside } from '../lib/outside';
  import { place } from '../lib/place';
  import { router, tabHref } from '../lib/router.svelte';
  import { scratchDialog } from '../lib/scratch.svelte';
  import { usb } from '../lib/usb.svelte';

  let { onclose, list, onLive, align = 'right' }: { onclose: (e?: Event) => void; list: Instrument[]; onLive: boolean; align?: 'left' | 'right' } = $props();

  type Pick = { id: number; label: string };
  let view = $state<'main' | 'pick'>('main');
  let confirm = $state<Pick | null>(null);
  let confirmOff = $state(false);
  let busy = $state(false);
  let error = $state('');

  $effect(() => bench.refresh());
  const st = $derived(live.status);
  const p = $derived(st?.power);
  const session = $derived(st?.session?.active ? st.session.session : undefined);
  const recording = $derived(!!session);
  const powered = $derived(!!p?.on);
  const note = $derived(powerNote(p));
  const onMv = $derived(bench.onMv());
  const u = $derived(st?.sources.usb);
  const f = $derived(st?.flash);
  const last = $derived(f && f.finished ? f : null);
  // "Garden node" alone when it has one revision in the menu, else "Garden node · Rev B"
  const multi = $derived(new Set(bench.choices.filter((g, i, a) => a.findIndex((x) => x.project_id === g.project_id) !== i).map((g) => g.project_id)));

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

  async function pick(c: Pick, switchOff = false) {
    if (c.id === bench.controllerId) return void (view = 'main');
    if (powered && !switchOff) return void (confirm = c);
    if (await run(() => bench.switchTo(c.id, switchOff))) {
      confirm = null;
      view = 'main';
    }
  }

  function askOff() {
    if (recording) confirmOff = true;
    else void run(() => api.power({ on: false }));
  }

  async function off(stopRecording: boolean) {
    confirmOff = false;
    await run(() => (stopRecording ? api.stopSession(true) : api.power({ on: false })));
  }

  function showConsole() {
    usb.setTab('usb');
    logview.set('list'); // the console is one of the list's tabs
    onclose();
    const pid = bench.projectId ?? router.projectId;
    if (!onLive && pid != null) location.hash = tabHref(pid, 'live');
  }
</script>

<div class="popover menu" use:outside={onclose} use:place={align} role="dialog" aria-label="On the bench">
  {#if view === 'pick'}
    <div class="sec row"><button class="btn small ghost" type="button" onclick={() => { view = 'main'; confirm = null; }} aria-label="Back">
      <svg width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.5" aria-hidden="true"><path d="M15 18l-6-6 6-6"></path></svg></button>Change board</div>
    {#if confirm}
      <div class="confirm">
        <p>{bench.now?.controller.name ?? 'The board'} is powered. Switch it off and change to <strong>{confirm.label}</strong>?</p>
        <div class="acts">
          <button class="btn small" type="button" disabled={busy} onclick={() => confirm && pick(confirm, true)}>Switch off and change</button>
          <button class="btn small ghost" type="button" onclick={() => (confirm = null)}>Cancel</button>
        </div>
      </div>
    {:else}
      <div class="list" role="listbox" aria-label="Controllers">
        {#each bench.choices as g (g.revision_id)}
          {#if g.controllers.length}
            <div class="group">{g.project}{!g.scratch && (multi.has(g.project_id) || g.status !== 'current') ? ` · ${g.revision}` : ''}</div>
            {#each g.controllers as c (c.id)}
              {@const on = c.id === bench.controllerId}
              <button type="button" class="item" role="option" aria-selected={on} disabled={busy || (recording && !on)}
                onclick={() => pick({ id: c.id, label: `${g.project} · ${c.name}` })}>
                <span class="check" aria-hidden="true">{on ? '✓' : ''}</span>
                <span class="txt">
                  <span class="name">{c.name}</span>
                  <span class="hint">{[c.type, c.power_input, volts(c.voltage_mv), c.limit_mv ? `max ${volts(c.limit_mv)}` : ''].filter(Boolean).join(' · ')}</span>
                </span>
              </button>
            {/each}
          {/if}
        {/each}
        {#if bench.loaded && !bench.choices.some((g) => g.controllers.length)}
          <p class="hint pad">No controllers yet. Add a project and the boards it runs on, or try a board in Scratch.</p>
        {/if}
      </div>
      <button class="link line plain" type="button" disabled={busy || recording} onclick={() => { onclose(); scratchDialog.show(); }}>Another board, in Scratch…</button>
      {#if recording}<p class="hint pad">A session is recording: stop it to change the board.</p>{/if}
    {/if}
    <a class="link" href="#/projects" onclick={onclose}>All projects…</a>
  {:else}
    <div class="sec">On the bench</div>
    <div class="mrow">
      <span class="grow name">
        {#if bench.now}{bench.now.project.name} · {bench.now.controller.name} <span class="mono">{bench.now.revision.name}</span>{:else}<span class="muted">No board on the bench</span>{/if}
      </span>
      <button class="btn small" type="button" disabled={busy} onclick={() => (view = 'pick')}>{bench.now ? 'Change board' : 'Put a board on the bench'}</button>
    </div>
    <ClipMoves menu />
    {#if p && !p.can_switch}
      {#if bench.now}<div class="mrow"><span class="grow">Powered over USB</span></div>{/if}
      {#if live.noMeter}<p class="hint pad nometer">No current meter on this bench. <a href="#/settings/instruments" onclick={onclose}>Set up instruments</a></p>{/if}
    {:else if p}
      {#if confirmOff}
        <div class="confirm">
          <p>Session <strong>{session?.name}</strong> is recording. Stop it too?</p>
          <div class="acts">
            <button class="btn small" type="button" disabled={busy} onclick={() => off(true)}>Stop recording + power off</button>
            <button class="btn small ghost" type="button" disabled={busy} onclick={() => off(false)}>Power off, keep recording</button>
            <button class="btn small ghost" type="button" onclick={() => (confirmOff = false)}>Cancel</button>
          </div>
        </div>
      {:else}
        <div class="mrow">
          <span class="grow">Power <span class="mono">{bench.powerText}</span></span>
          {#if powered}
            <button class="btn small" type="button" disabled={busy || !p.connected} onclick={askOff}>Turn off</button>
          {:else}
            {#if p.on == null && p.after_dropout?.on !== false}
              <button class="btn small ghost" type="button" disabled={busy || !canSwitchOff(p)} onclick={askOff} title={p.after_dropout ? "Leave the board off when the PPK2 is back" : 'State unknown after a restart: make sure the board is off'}>Off</button>
            {/if}
            <button class="btn small" type="button" disabled={busy || !p.connected} onclick={() => run(() => bench.powerOn(onMv))}
              title="Set the voltage and power the board">Turn on at {volts(onMv)}</button>
          {/if}
        </div>
      {/if}
      {#if note}<p class="pad powernote" class:alert={note.warn}>{note.text}</p>{/if}
    {/if}

    <div class="hr"></div>
    <div class="sec">Instruments</div>
    {#each list as i (i.id)}
      <div class="mrow" title={i.detail ?? ''}>
        <span class="dot" class:ok={i.tone === 'ok'} class:bad={i.tone === 'bad'} class:warn={i.tone === 'warn'} class:flash={i.tone === 'flash'} class:pulse={i.pulse}></span>
        <span class="grow">{i.name}</span>
        <span class="mono state" class:bad={i.tone === 'bad'}>{i.text}</span>
      </div>
      {#if i.tone === 'bad'}<p class="why">{i.detail ? `${i.detail} · ` : ''}<a href="#/settings/instruments/{i.id}" onclick={onclose}>Open its guide</a></p>{/if}
      {#if i.id === 'usb' && u}
        <div class="sub">
          {#if !u.wanted && u.use !== 'off'}
            <span class="hint grow">Its lines are a log: the board sees USB and won't deep-sleep while it's open.</span>
            <button class="btn small ghost" type="button" onclick={showConsole}>Show</button>
          {:else if u.wanted}
            <span class="hint grow">The board sees USB and won't deep-sleep while the console is open.</span>
            <button class="btn small" type="button" disabled={usb.busy} onclick={() => { void usb.close(); }}>Close console</button>
            <button class="btn small ghost" type="button" onclick={showConsole}>Show</button>
          {:else}
            <span class="hint grow">Closed: the board deep-sleeps as usual.</span>
            <button class="btn small" type="button" disabled={usb.busy} onclick={() => { void usb.open(); showConsole(); }}>Open console</button>
          {/if}
        </div>
        {#if usb.error}<p class="error pad">{usb.error}</p>{/if}
        {#if last}
          <p class="hint pad">
            Last upload {fmtClock(last.finished ?? last.created).slice(0, 5)} · {last.meta.project ?? '?'} {last.meta.version ?? ''} ·
            <span class:okt={last.status === 'done'} class:bad={last.status === 'failed'}>{last.status === 'done' ? `flashed in ${Math.round((last.finished ?? last.created) - last.created)} s` : last.status === 'failed' ? `failed: ${last.error ?? ''}` : 'cancelled'}</span>
            · <a href="#/settings/firmware" onclick={onclose}>Firmware upload</a>
          </p>
        {/if}
      {/if}
    {:else}
      <p class="hint pad">{live.instruments ? 'None set up on this bench.' : 'No instruments reported yet.'}</p>
    {/each}
    <a class="link" href="#/settings/health" onclick={onclose}>System health →</a>
  {/if}
  {#if error}<p class="error pad">{error}</p>{/if}
</div>

<style>
  .menu { right: 0; top: calc(100% + 8px); width: 400px; max-height: min(75vh, 620px); overflow-y: auto; padding: 6px 0 8px; display: flex; flex-direction: column; font-size: var(--fs-body); }
  .sec { padding: 10px 16px 2px; font-size: var(--fs-caption); font-weight: 600; letter-spacing: 0.06em; text-transform: uppercase; color: var(--muted); }
  .sec.row { display: flex; align-items: center; gap: 8px; padding-left: 8px; }
  .mrow { display: flex; align-items: center; gap: 10px; min-height: 40px; padding: 2px 16px; }
  .grow { flex: 1 1 auto; min-width: 0; }
  .name { font-weight: 600; overflow: hidden; text-overflow: ellipsis; }
  .mono { font-family: var(--mono); font-size: var(--fs-small); color: var(--muted); font-weight: 400; font-variant-numeric: tabular-nums; }
  .state { white-space: nowrap; }
  .bad { color: var(--rec); }
  .okt { color: var(--ok); }
  .muted { color: var(--muted); font-weight: 400; }
  .why { margin: -4px 0 4px; padding: 0 16px 0 34px; font-size: var(--fs-small); color: var(--muted); overflow-wrap: anywhere; }
  .sub { display: flex; align-items: center; flex-wrap: wrap; gap: 6px; padding: 0 16px 6px 34px; }
  .hr { height: 1px; background: var(--line); margin: 6px 0; }
  .link { padding: 8px 16px 2px; text-decoration: none; }
  .link.line { border-top: 1px solid var(--line); margin-top: 4px; }
  .plain { all: unset; box-sizing: border-box; display: block; padding: 8px 16px 2px; color: var(--accent); cursor: pointer; font-weight: 500; }
  .plain:disabled { opacity: 0.55; cursor: default; }
  .plain:focus-visible { outline: 2px solid var(--accent); outline-offset: -2px; }
  .pad { padding: 2px 16px; margin: 0; }
  .nometer { margin-top: -6px; padding-bottom: 6px; }
  .sub .hint, p.hint { font-size: var(--fs-small); }
  .powernote { margin: 2px 16px 4px; padding: 6px 10px; border-radius: var(--r-control); background: var(--raised); font-size: var(--fs-small); }
  .powernote.alert { background: var(--warn-bg); color: var(--warn); }
  .confirm { padding: 4px 16px 8px; display: flex; flex-direction: column; gap: 8px; }
  .confirm p { margin: 0; }
  .acts { display: flex; gap: 6px; flex-wrap: wrap; }
  .group { font-size: var(--fs-small); font-weight: 600; color: var(--faint); padding: 8px 16px 2px; }
  .list { display: flex; flex-direction: column; gap: 2px; padding: 0 8px; }
  .item { display: flex; align-items: flex-start; gap: 8px; width: 100%; padding: 7px 8px; border: 0; border-radius: var(--r-control); background: transparent; color: var(--text); cursor: pointer; text-align: left; font: inherit; }
  .item:hover:not(:disabled), .item[aria-selected='true'] { background: var(--raised); }
  .item:disabled { opacity: 0.5; cursor: default; }
  .check { width: 14px; color: var(--accent); font-weight: 700; }
  .txt { display: flex; flex-direction: column; gap: 2px; min-width: 0; }
  .txt .name { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
</style>
