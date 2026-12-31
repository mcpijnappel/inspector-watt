<script lang="ts">
  // The rest of the menu: the theme, the health of the computer the tracker runs on, restart and shut down. On a phone
  // (row) the Library and Settings are in it too.
  import { computer } from '../../lib/computer.svelte';
  import { hostPower } from '../../lib/hostpower.svelte';
  import { menuKeys } from '../../lib/menukeys';
  import { outside } from '../../lib/outside';
  import { place } from '../../lib/place';
  import { machineName, menuLabel, type PowerAction } from '../../lib/powerwords';
  import { theme } from '../../lib/theme.svelte';
  import Icon from './Icon.svelte';

  let { row = false }: { row?: boolean } = $props();

  let open = $state(false);
  let root: HTMLElement;
  const close = () => (open = false);
  const pcName = $derived(machineName(computer.now?.machine.kind));
  const themeLabel = $derived(theme.mode === 'system' ? 'Theme: system' : theme.mode === 'dark' ? 'Theme: dark' : 'Theme: light');
  function power(a: PowerAction) {
    close();
    hostPower.open(a);
  }
</script>

<div class="anchor" bind:this={root}>
  <button class={row ? 'btn ghost icon' : 'railbtn'} type="button" aria-label="More" aria-haspopup="menu" aria-expanded={open} onclick={() => (open = !open)}><Icon name="more" />{#if !row}More{/if}</button>
  {#if open}
    <div class="popover menu" role="menu" aria-label="More" use:place={row ? 'right' : 'left'} use:menuKeys
      use:outside={(e) => { if (e instanceof KeyboardEvent || !root.contains(e?.target as Node)) close(); }}>
      {#if row}
        <a role="menuitem" href="#/library" onclick={close}><Icon name="library" size={16} />Library</a>
        <a role="menuitem" href="#/settings" onclick={close}><Icon name="settings" size={16} />Settings</a>
        <span class="sep" role="separator"></span>
      {/if}
      <button role="menuitem" type="button" onclick={() => theme.cycle()}>
        <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" aria-hidden="true">
          {#if theme.mode === 'system'}<rect x="3" y="4" width="18" height="12" rx="2"></rect><path d="M8 20h8M12 16v4"></path>
          {:else if theme.mode === 'dark'}<path d="M21 12.8A9 9 0 1111.2 3a7 7 0 009.8 9.8z"></path>
          {:else}<circle cx="12" cy="12" r="4"></circle><path d="M12 2v2M12 20v2M4.9 4.9l1.4 1.4M17.7 17.7l1.4 1.4M2 12h2M20 12h2M4.9 19.1l1.4-1.4M17.7 6.3l1.4-1.4"></path>{/if}
        </svg>{themeLabel}</button>
      <a role="menuitem" href="#/settings/health" onclick={close}><Icon name="live" size={16} />System health</a>
      <span class="sep" role="separator"></span>
      <button role="menuitem" type="button" aria-haspopup="dialog" onclick={() => power('reboot')}>
        <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" aria-hidden="true"><path d="M21 12a9 9 0 1 1-3-6.7"></path><path d="M21 4v5h-5"></path></svg>{menuLabel('reboot', pcName)}</button>
      <button class="off" role="menuitem" type="button" aria-haspopup="dialog" onclick={() => power('poweroff')}>
        <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" aria-hidden="true"><path d="M12 2v10"></path><path d="M18.4 6.6a9 9 0 1 1-12.8 0"></path></svg>{menuLabel('poweroff', pcName)}</button>
    </div>
  {/if}
</div>

<style>
  .anchor { position: relative; }
  .railbtn { width: 100%; padding: 0; border: 0; background: transparent; cursor: pointer; }
  .menu { width: max-content; min-width: 220px; padding: 6px 0; display: flex; flex-direction: column; }
  .menu a, .menu button { display: flex; align-items: center; gap: 10px; min-height: 44px; padding: 0 14px; border: 0; background: transparent; color: var(--text); text-decoration: none; text-align: left; cursor: pointer; }
  .menu a:hover, .menu button:hover { background: var(--raised); }
  .menu :focus-visible { outline-offset: -2px; }
  .menu .off { color: var(--rec); }
  .sep { flex: none; height: 1px; margin: 6px 0; background: var(--line); }
</style>
