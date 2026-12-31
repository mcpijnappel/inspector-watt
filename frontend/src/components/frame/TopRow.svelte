<script lang="ts">
  // The row on top of a page without a second column (docs/design.md, Layout): the project's name, the bench and its
  // warnings, REC and Stop. It stays in sight. Next to a folded session list it starts with the button that brings the
  // list back. On a phone the logo and REC stay in sight, and the bench, the warnings and ⋯ are in a row that scrolls away.
  import { frame } from '../../lib/frame.svelte';
  import { router } from '../../lib/router.svelte';
  import ProjectSwitcher from '../ProjectSwitcher.svelte';
  import BenchChips from './BenchChips.svelte';
  import Icon from './Icon.svelte';
  import Logo from './Logo.svelte';
  import MoreMenu from './MoreMenu.svelte';
  import RecNow from './RecNow.svelte';

  /** Its height, for what sticks to just below it (0 without it). */
  let height = $state(0);
  $effect(() => {
    document.documentElement.style.setProperty('--topbar-h', `${height}px`);
    return () => document.documentElement.style.setProperty('--topbar-h', '0px');
  });
  const r = $derived(router.route);
  /** The phone's title where the page isn't about the project. */
  const title = $derived(!frame.phone ? undefined : r.name === 'library' ? 'Library' : r.name === 'settings' ? 'Settings' : r.name === 'project' && r.tab === 'live' ? 'Live' : undefined);
</script>

<header class="top" bind:offsetHeight={height}>
  {#if frame.phone}<Logo size={28} />{/if}
  {#if frame.shown.button}<button class="btn" type="button" data-unfold aria-expanded={frame.drawer} title={frame.kind === 'bench' ? 'The controls in a column of their own' : undefined} onclick={() => frame.openList()}><Icon name={frame.kind === 'bench' ? 'unfold' : 'sessions'} size={16} />{frame.kind === 'bench' ? 'Controls' : 'Sessions'}</button>{/if}
  {#if frame.phone && r.name === 'session'}<span class="name">{frame.sessionName || `#${r.session}`}</span>
  {:else}<div class="sw"><ProjectSwitcher row {title} /></div>{/if}
  <RecNow />
  <span class="spacer"></span>
  {#if !frame.phone}<BenchChips />{/if}
</header>
{#if frame.phone}<div class="second"><BenchChips align="left"><span class="spacer"></span><MoreMenu row /></BenchChips></div>{/if}

<style>
  .top { position: sticky; top: 0; z-index: 40; display: flex; flex-wrap: wrap; align-items: center; gap: 6px 12px; min-height: 57px; padding: 6px 24px; background: var(--panel); border-bottom: 1px solid var(--line); }
  .sw { min-width: 0; margin-left: -8px; }
  .btn + .sw { margin-left: 0; }
  .spacer { flex: 1 1 0; }
  .name { min-width: 0; font: 600 var(--fs-title)/1.2 var(--display); overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
  @media (max-width: 720px) {
    .top { flex-wrap: nowrap; gap: 8px; min-height: 53px; padding: 4px 12px; border-bottom: 0; }
    .top > :global(.logo) { min-width: 44px; margin: 0 -8px; } /* room for a finger */
    .top .spacer { display: none; }
    .sw, .name { flex: 1 1 0; }
    .top:has(:global(.rec)) :global(.rev) { display: none; } /* the name comes first */
    .sw { margin-left: -4px; }
    .second { padding: 2px 12px 8px; background: var(--panel); border-bottom: 1px solid var(--line); }
    .second > :global(.chips) { width: 100%; }
  }
</style>
