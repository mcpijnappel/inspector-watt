<script lang="ts">
  // The menu: a narrow rail with icons and words at the left (docs/design.md, Layout), on a phone a bar at the bottom.
  // The project's five tabs on top; Library, Settings and More (theme, computer health, restart, shut down) below them.
  // On a phone those three are in the top's ⋯ menu (TopRow).
  import { bench } from '../../lib/bench.svelte';
  import { frame } from '../../lib/frame.svelte';
  import { router, TABS, tabHref, tabOf, type Tab } from '../../lib/router.svelte';
  import Icon from './Icon.svelte';
  import Logo from './Logo.svelte';
  import MoreMenu from './MoreMenu.svelte';

  const pid = $derived(frame.projectId);
  const tab = $derived(tabOf(router.route));
  /** Keep the picked revision across the tabs that show one. */
  const rev = $derived(router.inProject ? Number(router.route.query.get('rev')) || null : null);
  const href = (t: Tab) => tabHref(pid!, t, t === 'live' ? null : rev);
  const notHere = $derived(bench.loaded && pid != null && bench.projectId !== pid);
</script>

{#snippet tabs()}
  {#if pid != null}
    {#each TABS as t (t.id)}
      {@const away = t.id === 'live' && notHere}
      <a href={href(t.id)} class:on={tab === t.id} class:away aria-current={tab === t.id ? 'page' : undefined} title={away ? "This project's board is not on the bench" : undefined}>
        <Icon name={t.id} />{t.label}{#if away}<span class="sr-only">, not on the bench</span>{/if}</a>
    {/each}
  {/if}
{/snippet}

{#if frame.phone}
  {#if pid != null}<nav class="bottom" aria-label="Project">{@render tabs()}</nav>{/if}
{:else}
  <div class="rail">
    <Logo />
    <nav aria-label="Project">{@render tabs()}</nav>
    <span class="gap"></span>
    <nav aria-label="Inspector Watt">
      {#each [['library', 'Library'], ['settings', 'Settings']] as const as [id, label] (id)}
        <a href="#/{id}" class:on={router.route.name === id} aria-current={router.route.name === id ? 'page' : undefined}><Icon name={id} />{label}</a>
      {/each}
      <MoreMenu />
    </nav>
  </div>
{/if}

<style>
  .rail { position: sticky; top: 0; z-index: 41; display: flex; flex-direction: column; gap: 6px; width: var(--rail-w); height: 100vh; height: 100dvh; padding: 12px 6px; overflow-y: auto; scrollbar-width: none; background: var(--panel); border-right: 1px solid var(--line); }
  .rail nav { display: flex; flex-direction: column; gap: 6px; }
  .gap { flex: 1 0 8px; }
  a, .rail :global(.railbtn) { display: flex; flex-direction: column; align-items: center; justify-content: center; gap: 4px; min-height: 56px; border-radius: var(--r-control); font-size: var(--fs-small); font-weight: 500; line-height: 1.2; color: var(--muted); text-decoration: none; }
  .rail a:hover, .rail :global(.railbtn:hover) { color: var(--text); background: var(--raised); }
  .rail a.on { background: var(--accent); color: var(--on-accent); font-weight: 600; }
  a.away:not(.on) { color: var(--faint); font-style: italic; }
  @media (max-width: 1000px) { .rail { padding: 12px 3px; } }
  /* a short window: closer together before it has to scroll */
  @media (max-height: 660px) { .rail { padding: 6px 3px; gap: 2px; } .rail nav { gap: 2px; } .rail a, .rail :global(.railbtn) { min-height: 46px; gap: 2px; } }
  .bottom { position: fixed; left: 0; right: 0; bottom: 0; z-index: 40; display: grid; grid-template-columns: repeat(5, minmax(0, 1fr)); height: var(--bottom-h); padding-bottom: env(safe-area-inset-bottom); background: var(--panel); border-top: 1px solid var(--line); }
  .bottom a { border-radius: 0; gap: 3px; }
  .bottom a.on { color: var(--accent); font-weight: 600; }
</style>
