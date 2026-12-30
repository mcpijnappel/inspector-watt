<script lang="ts">
  import ArchiveOldest from './ArchiveOldest.svelte';
  import { api } from '../lib/api';
  import { fmtDuration } from '../lib/format';
  import { live } from '../lib/live.svelte';
  import { theme } from '../lib/theme.svelte';
  import { bench } from '../lib/bench.svelte';
  import { bus } from '../lib/bus.svelte';
  import { instruments, overall } from '../lib/instruments';
  import { outside } from '../lib/outside';
  import { place } from '../lib/place';
  import { projects } from '../lib/projectlist.svelte';
  import { router, TABS, tabHref, tabOf, type Tab } from '../lib/router.svelte';
  import BenchMenu from './BenchMenu.svelte';
  import AgentChip from './AgentChip.svelte';
  import ProjectSwitcher from './ProjectSwitcher.svelte';
  import { usb } from '../lib/usb.svelte';
  import { computer } from '../lib/computer.svelte';
  import { warningDetail, warningTitle } from '../lib/computerwords';
  import { hostPower } from '../lib/hostpower.svelte';
  import { machineName, menuLabel, type PowerAction } from '../lib/powerwords';

  // The frame (docs/design.md, plan "project workspace"): logo (the landing page), the project switcher and the
  // project's five tabs on the left; the instruments, REC and the Agent chip, then Library, Settings and the theme on
  // the right. The bench chip holds the board, its power and the instruments; an instrument that needs you gets a chip
  // of its own next to it (red only when offline or failing). The ⋯ menu restarts or shuts down the computer the tracker
  // runs on. On phones: the switcher, the bench chip and ⋯ (with Library, Settings, theme too) on top, the tabs in a bar at
  // the bottom.
  let deviceOpen = $state(false);
  let moreOpen = $state(false);
  /** Its height, for what sticks or scrolls to just below it: the bar is one row or two, by its chips. */
  let height = $state(0);
  $effect(() => { if (height) document.documentElement.style.setProperty('--topbar-h', `${height}px`); });
  $effect(() => bench.ensure());
  $effect(() => projects.ensure());
  $effect(() => bus.watch());
  $effect(() => computer.ensure());
  /** The computer warning whose details are open (its id). */
  let warnOpen = $state<string | null>(null);
  const warns = $derived(computer.warnings);
  const openWarn = $derived(warns.find((w) => w.id === warnOpen) ?? null);

  let stopping = $state(false);
  let error = $state('');

  const st = $derived(live.status);
  /** The bench project's Live tab is open (it shows the USB console). */
  const onLive = $derived(router.route.name === 'project' && router.route.tab === 'live' && router.route.id === bench.projectId);
  const list = $derived(instruments({ list: live.instruments ?? [], status: st, consoleShown: onLive && usb.tab === 'usb' }));
  const health = $derived(overall(list));
  const alerts = $derived(list.filter((i) => i.alert));
  /** What feeds the board, in the chip: its voltage or off, or what powers it when that's nothing here. */
  const showPower = $derived(bench.canSwitch || bench.now != null);
  const session = $derived(st?.session?.active ? st.session.session : undefined);
  /** The project the tabs belong to: the open one, or outside a project the one opened last (if it still exists). */
  const pid = $derived(router.inProject ? router.projectId : projects.byId(router.projectId)?.id ?? null);
  const tab = $derived(tabOf(router.route));
  /** Keep the picked revision across the tabs that show one. */
  const rev = $derived(router.inProject ? Number(router.route.query.get('rev')) || null : null);
  const href = (t: Tab) => (pid == null ? '#/' : tabHref(pid, t, t === 'live' ? null : rev));
  /** The bench chip names the bench project only when another project is open. */
  const otherBench = $derived(bench.now != null && router.inProject && bench.projectId !== router.projectId);
  const notHere = $derived(bench.loaded && pid != null && bench.projectId !== pid);
  const inLibrary = $derived(router.route.name === 'library');
  const inSettings = $derived(router.route.name === 'settings');
  const pcName = $derived(machineName(computer.now?.machine.kind));
  function power(a: PowerAction) {
    moreOpen = false;
    hostPower.open(a);
  }
  const themeLabel = $derived(theme.mode === 'system' ? 'Theme: system' : theme.mode === 'dark' ? 'Theme: dark' : 'Theme: light');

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

<header class="bar" bind:offsetHeight={height}>
  <a class="brand" href="#/" aria-label="Inspector Watt, home" title="Inspector Watt">
    <svg width="24" height="24" viewBox="0 0 64 64" fill="none" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><circle cx="27" cy="27" r="18" stroke="var(--text)" stroke-width="5.5"></circle><line x1="40" y1="40" x2="55" y2="55" stroke="var(--text)" stroke-width="7.5"></line><path d="M13 28h5l3-9 4 16 3-12 3 5h7" stroke="var(--current)" stroke-width="3.5"></path></svg>
    <span>Inspector Watt</span>
  </a>
  <div class="sw"><ProjectSwitcher /></div>
  {#if pid != null}
    <nav class="tabs" aria-label="Project">
      {#each TABS as t (t.id)}
        <a href={href(t.id)} class:active={tab === t.id} aria-current={tab === t.id ? 'page' : undefined}>{t.label}{#if t.id === 'live' && notHere}<span class="off">{' · not on bench'}</span>{/if}</a>
      {/each}
    </nav>
  {/if}
  <span class="spacer"></span>

  <div class="devices">
    {#if live.statusError}
      <span class="chip"><span class="dot bad"></span>API unreachable</span>
    {:else if st}
      <div class="anchor">
        <button class="chip bench" type="button" aria-expanded={deviceOpen} onclick={() => (deviceOpen = !deviceOpen)}
          title={`On the bench${bench.now ? `: ${bench.now.label} (${bench.now.revision.name}, ${bench.now.controller.type.name})` : ''}. ${health === 'bad' ? 'An instrument is offline or failing.' : health === 'ok' ? 'All instruments fine.' : ''}`}>
          <span class="dot" class:ok={health === 'ok'} class:bad={health === 'bad'}></span><span class="dname">{#if bench.now}{#if otherBench}<span class="proj">{`${bench.now.project.name} · `}</span>{/if}{bench.now.controller.name}{:else}No board{/if}</span>
          {#if showPower}<span class="pw">· {bench.powerText}</span><span class="pwshort">· {bench.powerShort}</span>{/if}
          <svg width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.5" aria-hidden="true"><path d="M6 9l6 6 6-6"></path></svg>
        </button>
        {#if deviceOpen}<BenchMenu {list} {onLive} onclose={() => (deviceOpen = false)} />{/if}
      </div>
    {/if}
  </div>
  {#if (alerts.length && !live.statusError) || warns.length}
    <div class="alerts">
      {#each live.statusError ? [] : alerts as i (i.id)}
        <button class="chip alert {i.tone}" type="button" title={i.detail ?? `${i.name}: ${i.text}`} onclick={() => (i.tone === 'bad' ? (location.hash = `#/settings/instruments/${i.id}`) : (deviceOpen = true))}>
          <span class="dot" class:bad={i.tone === 'bad'} class:warn={i.tone === 'warn'} class:flash={i.tone === 'flash'} class:pulse={i.pulse}></span>{i.alert}
          {#if i.progress != null}<span class="mini" aria-hidden="true"><i style:width="{i.progress}%"></i></span>{/if}
        </button>
      {/each}
      <!-- the computer's own problems (power, heat, disk): they stay while they last and can't be closed -->
      {#each warns as w (w.id)}
        <button class="chip alert wchip {w.level === 'urgent' ? 'bad' : 'warn'}" type="button" aria-expanded={warnOpen === w.id} aria-haspopup="dialog"
          title={`${w.level === 'urgent' ? 'Urgent' : 'Warning'}: ${warningTitle(w)}`} onclick={() => (warnOpen = warnOpen === w.id ? null : w.id)}>
          {@render warnIcon(w.id)}{w.chip}
        </button>
      {/each}
      {#if openWarn}
        {@const w = openWarn}
        <div class="popover wpop" role="dialog" aria-label={warningTitle(w)} use:place use:outside={(e) => { if (e instanceof KeyboardEvent || !(e?.target as Element | null)?.closest?.('.wchip')) warnOpen = null; }}>
          <span class="wlevel {w.level === 'urgent' ? 'bad' : 'warn'}">{@render warnIcon(w.id)}{w.level === 'urgent' ? 'Urgent' : 'Warning'}</span>
          <span class="wwhat">{warningTitle(w)}</span>
          <span class="wdetail">{warningDetail(w)}</span>
          <span class="wdo"><b>What to do:</b> {w.todo}</span>
          {#if w.archive}<ArchiveOldest offer={w.archive} />{/if}
          <a class="wlink" href={w.link?.href ?? '#/settings/health'} onclick={() => (warnOpen = null)}>{w.link?.label ?? 'Settings → Health → This computer'}</a>
        </div>
      {/if}
    </div>
  {/if}

  <div class="rec">
    <AgentChip />
    {#if session}
      <span class="recpill" title="Recording session #{session.id}"><span class="dot rec"></span>REC {fmtDuration(session.duration_s)} · {session.name}</span>
      <button class="btn" type="button" disabled={stopping} onclick={stop}>Stop</button>
    {/if}
  </div>
  <div class="icons">
    <a class="ib" class:active={inLibrary} href="#/library" aria-label="Library" title="Library: controllers, chips and sensors, phase profiles, batteries"
      aria-current={inLibrary ? 'page' : undefined}>
      <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M4 19.5A2.5 2.5 0 016.5 17H20"></path><path d="M6.5 2H20v20H6.5A2.5 2.5 0 014 19.5v-15A2.5 2.5 0 016.5 2z"></path></svg>
    </a>
    <a class="ib" class:active={inSettings} href="#/settings" aria-label="Settings" title="Settings" aria-current={inSettings ? 'page' : undefined}>
      {@render gear()}
    </a>
    <button class="ib" type="button" aria-label={themeLabel} title={themeLabel} onclick={() => theme.cycle()}>{@render themeIcon()}</button>
  </div>
  <div class="anchor more">
    <button class="ib" type="button" aria-label="More" title="More" aria-haspopup="menu" aria-expanded={moreOpen} onclick={() => (moreOpen = !moreOpen)}>
      <svg width="18" height="18" viewBox="0 0 24 24" fill="currentColor" aria-hidden="true"><circle cx="5" cy="12" r="1.8"></circle><circle cx="12" cy="12" r="1.8"></circle><circle cx="19" cy="12" r="1.8"></circle></svg>
    </button>
    {#if moreOpen}
      <div class="popover moremenu" role="menu" aria-label="More" use:outside={() => (moreOpen = false)}>
        <a class="mi phone" role="menuitem" href="#/library" onclick={() => (moreOpen = false)}>
          <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M4 19.5A2.5 2.5 0 016.5 17H20"></path><path d="M6.5 2H20v20H6.5A2.5 2.5 0 014 19.5v-15A2.5 2.5 0 016.5 2z"></path></svg>Library
        </a>
        <a class="mi phone" role="menuitem" href="#/settings" onclick={() => (moreOpen = false)}>{@render gear()}Settings</a>
        <button class="mi phone" role="menuitem" type="button" onclick={() => theme.cycle()}>{@render themeIcon()}{themeLabel}</button>
        <span class="sep phone" role="separator"></span>
        <button class="mi" role="menuitem" type="button" aria-haspopup="dialog" onclick={() => power('reboot')}>
          <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" aria-hidden="true"><path d="M21 12a9 9 0 1 1-3-6.7"></path><path d="M21 4v5h-5"></path></svg>{menuLabel('reboot', pcName)}
        </button>
        <button class="mi off" role="menuitem" type="button" aria-haspopup="dialog" onclick={() => power('poweroff')}>
          <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" aria-hidden="true"><path d="M12 2v10"></path><path d="M18.4 6.6a9 9 0 1 1-12.8 0"></path></svg>{menuLabel('poweroff', pcName)}
        </button>
      </div>
    {/if}
  </div>
  {#if error}<div class="error full">{error}</div>{/if}
</header>

{#if pid != null}
  <nav class="bottom" aria-label="Project tabs">
    {#each TABS as t (t.id)}
      <a href={href(t.id)} class:active={tab === t.id} aria-current={tab === t.id ? 'page' : undefined}>{t.label}</a>
    {/each}
  </nav>
{/if}

{#snippet warnIcon(id: string)}
  <svg width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">
    {#if id.startsWith('undervoltage')}<path d="M13 2 4 14h7l-1 8 9-12h-7z"></path>
    {:else if id === 'hot'}<path d="M14 14.76V3.5a2.5 2.5 0 0 0-5 0v11.26a4.5 4.5 0 1 0 5 0z"></path>
    {:else if id === 'slowed'}<path d="M12 14l4-4"></path><path d="M3.34 19a10 10 0 1 1 17.32 0"></path>
    {:else if id.startsWith('backup')}<path d="M7 18a5 5 0 1 1 .9-9.9A6 6 0 0 1 19 10a4 4 0 0 1 0 8z"></path><path d="M12 11v5M10 14l2 2 2-2"></path>
    {:else if id.startsWith('disk')}<path d="M22 12H2"></path><path d="M5.45 5.11 2 12v6a2 2 0 0 0 2 2h16a2 2 0 0 0 2-2v-6l-3.45-6.89A2 2 0 0 0 16.76 4H7.24a2 2 0 0 0-1.79 1.11z"></path><path d="M6 16h.01M10 16h.01"></path>
    {:else}<path d="M12 9v4M12 17h.01"></path><path d="M10.3 3.9 1.8 18a2 2 0 0 0 1.7 3h17a2 2 0 0 0 1.7-3L13.7 3.9a2 2 0 0 0-3.4 0z"></path>{/if}
  </svg>
{/snippet}
{#snippet gear()}
  <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" aria-hidden="true"><circle cx="12" cy="12" r="3"></circle><path d="M19.4 15a1.65 1.65 0 00.33 1.82l.06.06a2 2 0 01-2.83 2.83l-.06-.06a1.65 1.65 0 00-1.82-.33 1.65 1.65 0 00-1 1.51V21a2 2 0 01-4 0v-.09A1.65 1.65 0 009 19.4a1.65 1.65 0 00-1.82.33l-.06.06a2 2 0 01-2.83-2.83l.06-.06A1.65 1.65 0 004.6 15a1.65 1.65 0 00-1.51-1H3a2 2 0 010-4h.09A1.65 1.65 0 004.6 9a1.65 1.65 0 00-.33-1.82l-.06-.06a2 2 0 012.83-2.83l.06.06A1.65 1.65 0 009 4.6a1.65 1.65 0 001-1.51V3a2 2 0 014 0v.09a1.65 1.65 0 001 1.51 1.65 1.65 0 001.82-.33l.06-.06a2 2 0 012.83 2.83l-.06.06A1.65 1.65 0 0019.4 9a1.65 1.65 0 001.51 1H21a2 2 0 010 4h-.09a1.65 1.65 0 00-1.51 1z"></path></svg>
{/snippet}
{#snippet themeIcon()}
  {#if theme.mode === 'system'}
    <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" aria-hidden="true"><rect x="3" y="4" width="18" height="12" rx="2"></rect><path d="M8 20h8M12 16v4"></path></svg>
  {:else if theme.mode === 'dark'}
    <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" aria-hidden="true"><path d="M21 12.8A9 9 0 1111.2 3a7 7 0 009.8 9.8z"></path></svg>
  {:else}
    <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" aria-hidden="true"><circle cx="12" cy="12" r="4"></circle><path d="M12 2v2M12 20v2M4.9 4.9l1.4 1.4M17.7 17.7l1.4 1.4M2 12h2M20 12h2M4.9 19.1l1.4-1.4M17.7 6.3l1.4-1.4"></path></svg>
  {/if}
{/snippet}

<style>
  .bar { position: sticky; top: 0; z-index: 40; display: flex; flex-wrap: wrap; align-items: center; gap: 8px 12px; padding: 10px 24px; background: var(--panel); border-bottom: 1px solid var(--line); }
  .brand { display: flex; align-items: center; gap: 8px; height: 44px; font-family: var(--display); font-weight: 600; font-size: var(--fs-heading); color: var(--text); text-decoration: none; white-space: nowrap; }
  .tabs { display: flex; flex-wrap: wrap; gap: 2px; }
  .tabs a { padding: 8px 12px; border-radius: var(--r-control); color: var(--muted); text-decoration: none; font-weight: 500; white-space: nowrap; }
  .tabs a:hover { color: var(--text); }
  .tabs a.active { background: var(--raised); color: var(--text); font-weight: 600; }
  .off { font-weight: 400; color: var(--muted); }
  .devices, .alerts, .rec, .icons { display: flex; flex-wrap: wrap; align-items: center; gap: 8px; }
  .rec:empty { display: none; }
  .icons { gap: 6px; }
  .sw { min-width: 0; }
  .bench { color: var(--text); }
  .alert { border-color: transparent; }
  .alert.bad { background: var(--rec-bg); color: var(--rec); }
  .alert.warn { background: var(--warn-bg); color: var(--warn); }
  .alert.flash { background: var(--firmware-bg); color: var(--firmware); }
  .alerts { position: relative; }
  .wpop { top: calc(100% + 6px); right: 0; width: min(360px, calc(100vw - 24px)); padding: 12px 14px; display: flex; flex-direction: column; gap: 8px; font-size: var(--fs-body); }
  .wlevel { display: inline-flex; align-items: center; gap: 6px; align-self: flex-start; padding: 1px 8px; border-radius: var(--r-pill); font-size: var(--fs-small); font-weight: 600; }
  .wlevel.bad { background: var(--rec-bg); color: var(--rec); }
  .wlevel.warn { background: var(--warn-bg); color: var(--warn); }
  .wwhat { font-weight: 600; }
  .wdetail { color: var(--muted); font-size: var(--fs-small); }
  .wdo { font-size: var(--fs-small); }
  .wdo b { font-weight: 600; }
  .wlink { color: var(--accent); text-decoration: none; font-size: var(--fs-small); align-self: flex-start; min-height: 24px; display: inline-flex; align-items: center; }
  .wlink:hover { text-decoration: underline; }
  @media (pointer: coarse) { .wlink { min-height: 44px; } }
  .mini { width: 38px; height: 4px; border-radius: var(--r-pill); background: var(--raised); overflow: hidden; }
  .mini i { display: block; height: 100%; background: var(--firmware); }
  .anchor { position: relative; }
  .dname { max-width: 240px; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
  .recpill { display: inline-flex; align-items: center; gap: 8px; padding: 6px 12px; border-radius: var(--r-pill); background: var(--rec-bg); color: var(--rec); font-weight: 600; font-size: var(--fs-body); max-width: 360px; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
  .full { flex-basis: 100%; }
  .ib { display: inline-flex; align-items: center; justify-content: center; width: 36px; height: 36px; box-sizing: border-box; border: 1px solid var(--line); border-radius: var(--r-control); background: var(--panel); color: var(--text); text-decoration: none; cursor: pointer; }
  .ib:hover { border-color: var(--faint); }
  .ib.active { background: var(--raised); }
  .pwshort { display: none; }
  @media (pointer: coarse) { .ib { width: 44px; height: 44px; } }
  .moremenu { right: 0; top: calc(100% + 6px); width: max-content; min-width: 220px; max-width: calc(100vw - 24px); padding: 6px 0; display: flex; flex-direction: column; }
  .mi { display: flex; align-items: center; gap: 10px; min-height: 44px; padding: 0 14px; border: 0; background: transparent; color: var(--text); font: inherit; text-decoration: none; text-align: left; cursor: pointer; }
  .mi:hover { background: var(--raised); }
  .mi.off { color: var(--rec); }
  .sep { height: 1px; margin: 6px 0; background: var(--line); }
  /* Library, Settings and the theme have their own icons on a wide screen */
  .phone { display: none; }
  .bottom { display: none; }
  @media (max-width: 720px) {
    .bar { padding: 8px 12px; gap: 8px; }
    .brand span, .tabs, .icons, .spacer, .pw, .proj { display: none; }
    .pwshort { display: inline; }
    .brand { width: 32px; justify-content: center; }
    .sw { flex: 1 1 0; min-width: 96px; }
    /* the logo, the switcher and ⋯ keep their row: a long board name gets shorter */
    .devices { flex-wrap: nowrap; min-width: 0; max-width: calc(100vw - 236px); }
    .devices .anchor, .bench { min-width: 0; max-width: 100%; }
    /* a chip that needs you goes on a row of its own under the switcher and the bench chip */
    .alerts { order: 1; flex-basis: 100%; }
    .wpop { left: 0; right: auto; }
    .error.full { order: 2; }
    .ib { width: 44px; height: 44px; }
    .moremenu .phone { display: flex; }
    .moremenu .sep.phone { display: block; }
    .dname { flex: 0 1 auto; min-width: 0; max-width: 110px; }
    .pwshort { flex: none; }
    .bottom { position: fixed; left: 0; right: 0; bottom: 0; z-index: 40; display: grid; grid-template-columns: repeat(5, minmax(0, 1fr)); padding: 4px 4px max(8px, env(safe-area-inset-bottom)); background: var(--panel); border-top: 1px solid var(--line); }
    .bottom a { display: flex; align-items: center; justify-content: center; min-height: 48px; font-size: var(--fs-small); font-weight: 500; color: var(--muted); text-decoration: none; border-top: 2px solid transparent; }
    .bottom a.active { color: var(--text); font-weight: 600; border-top-color: var(--accent); }
  }
</style>
