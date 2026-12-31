<script lang="ts">
  // The bench and whatever needs you, as chips (docs/design.md, Layout): at the bottom of the second column next to a
  // session, else at the right of the top row. The bench chip opens the board, its power and the instruments (BenchMenu); an
  // instrument that needs you has a chip of its own (red only when offline or failing), and so have the computer's
  // warnings and the agents that may control the hardware.
  import type { Snippet } from 'svelte';
  import AgentChip from '../AgentChip.svelte';
  import ArchiveOldest from '../ArchiveOldest.svelte';
  import BenchMenu from '../BenchMenu.svelte';
  import { bench } from '../../lib/bench.svelte';
  import { bus } from '../../lib/bus.svelte';
  import { computer } from '../../lib/computer.svelte';
  import { warningDetail, warningTitle } from '../../lib/computerwords';
  import { instruments, overall } from '../../lib/instruments';
  import { live } from '../../lib/live.svelte';
  import { outside } from '../../lib/outside';
  import { place } from '../../lib/place';
  import { router } from '../../lib/router.svelte';
  import { usb } from '../../lib/usb.svelte';

  /** Which edge of its chip a popup lines up with. */
  let { align = 'right', all = false, children }: { align?: 'left' | 'right'; /** Every instrument has a chip, not only those that need you (Live's column). */ all?: boolean; /** Comes after the bench chip, before the warnings. */ children?: Snippet } = $props();

  let deviceOpen = $state(false);
  let benchEl = $state<HTMLElement>();
  /** A press on the chip itself is left to its click: that closes the menu too. */
  function closeBench(e?: Event) {
    if (e?.type !== 'pointerdown' || !benchEl?.contains(e.target as Node)) deviceOpen = false;
  }
  $effect(() => bench.ensure());
  $effect(() => bus.watch());
  $effect(() => computer.ensure());
  /** The computer warning whose details are open (its id). */
  let warnOpen = $state<string | null>(null);
  const warns = $derived(computer.warnings);
  const openWarn = $derived(warns.find((w) => w.id === warnOpen) ?? null);

  const st = $derived(live.status);
  /** The bench project's Live tab is open (it shows the USB console). */
  const onLive = $derived(router.route.name === 'project' && router.route.tab === 'live' && router.route.id === bench.projectId);
  const list = $derived(instruments({ list: live.instruments ?? [], status: st, consoleShown: onLive && usb.tab === 'usb' }));
  const health = $derived(overall(list));
  const alerts = $derived(list.filter((i) => i.alert));
  /** What feeds the board, in the chip: its voltage or off, or what powers it when that's nothing here. */
  const showPower = $derived(bench.canSwitch || bench.now != null);
  /** The bench chip names the bench project only when another project is open. */
  const otherBench = $derived(bench.now != null && router.inProject && bench.projectId !== router.projectId);
</script>

<div class="chips">
  <div class="devices">
    {#if live.statusError}
      <span class="chip"><span class="dot bad"></span>API unreachable</span>
    {:else if st}
      <div class="anchor" bind:this={benchEl}>
        <button class="chip bench" type="button" aria-expanded={deviceOpen} onclick={() => (deviceOpen = !deviceOpen)}
          title={`On the bench${bench.now ? `: ${bench.now.label} (${bench.now.revision.name}, ${bench.now.controller.type.name})` : ''}. ${health === 'bad' ? 'An instrument is offline or failing.' : health === 'ok' ? 'All instruments fine.' : ''}`}>
          <span class="dot" class:ok={health === 'ok'} class:bad={health === 'bad'}></span><span class="dname">{#if bench.now}{#if otherBench}<span class="proj">{`${bench.now.project.name} · `}</span>{/if}{bench.now.controller.name}{:else}No board{/if}</span>
          {#if showPower}<span class="pw">· {bench.powerText}</span><span class="pwshort">· {bench.powerShort}</span>{/if}
          <svg width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.5" aria-hidden="true"><path d="M6 9l6 6 6-6"></path></svg>
        </button>
        {#if deviceOpen}<BenchMenu {align} {list} {onLive} onclose={closeBench} />{/if}
      </div>
    {/if}
  </div>
  {@render children?.()}
  {#if all && !live.statusError}
    {#each list.filter((i) => !i.alert) as i (i.id)}
      <button class="chip one" type="button" title={i.detail ?? `${i.name}, ${i.text}`} onclick={() => (deviceOpen = true)}><span class="dot" class:ok={i.tone === 'ok'}></span><span class="dname">{i.name}, {i.text}</span></button>
    {/each}
  {/if}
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
        <div class="popover wpop" role="dialog" aria-label={warningTitle(w)} use:place={align} use:outside={(e) => { if (e instanceof KeyboardEvent || !(e?.target as Element | null)?.closest?.('.wchip')) warnOpen = null; }}>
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

  <AgentChip {align} />
</div>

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

<style>
  .chips, .devices, .alerts { display: flex; flex-wrap: wrap; align-items: center; gap: 8px; min-width: 0; }
  .anchor { position: relative; min-width: 0; max-width: 100%; }
  .bench { color: var(--text); max-width: 100%; }
  .alert { border-color: transparent; }
  .alert.bad { background: var(--rec-bg); color: var(--rec); }
  .alert.warn { background: var(--warn-bg); color: var(--warn); }
  .alert.flash { background: var(--firmware-bg); color: var(--firmware); }
  .alerts { position: relative; }
  .wpop { width: min(360px, calc(100vw - 24px)); padding: 12px 14px; display: flex; flex-direction: column; gap: 8px; font-size: var(--fs-body); }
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
  .dname { min-width: 0; max-width: 240px; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
  .pwshort, .pw { flex: none; }
  .pwshort { display: none; }
  .one { max-width: 100%; }
  .one .dot { flex: none; }
  .bench svg { flex: none; }
  @media (max-width: 720px) { .chips, .devices, .alerts { gap: 6px; } .alert { padding: 0 9px; font-size: var(--fs-caption); } .pw, .proj { display: none; } .pwshort { display: inline; } .dname { max-width: 130px; } }
</style>
