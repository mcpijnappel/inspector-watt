<script lang="ts" module>
  export type IconName = 'overview' | 'live' | 'sessions' | 'hardware' | 'phases' | 'library' | 'settings' | 'more' | 'fold' | 'unfold' | 'close';
</script>

<script lang="ts">
  // The frame's icons (docs/design.md, Icons).
  let { name, size = 20 }: { name: IconName; size?: number } = $props();
</script>

<svg width={size} height={size} viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">
  {#if name === 'overview'}<path d="M4 11l8-7 8 7v9H4z"></path>
  {:else if name === 'live'}<path d="M2 12h5l3-8 4 16 3-8h5"></path>
  {:else if name === 'sessions'}<path d="M4 6h16M4 12h16M4 18h16"></path>
  {:else if name === 'hardware'}<path d="M7 7h10v10H7zM10 3v4M14 3v4M10 17v4M14 17v4M3 10h4M3 14h4M17 10h4M17 14h4"></path>
  {:else if name === 'phases'}<path d="M3 5h6v14H3zM9 9h6v10H9zM15 13h6v6h-6z"></path>
  {:else if name === 'library'}<path d="M4 19.5A2.5 2.5 0 016.5 17H20"></path><path d="M6.5 2H20v20H6.5A2.5 2.5 0 014 19.5v-15A2.5 2.5 0 016.5 2z"></path>
  {:else if name === 'settings'}<circle cx="12" cy="12" r="3.4"></circle><path d="M12 2v4M12 18v4M2 12h4M18 12h4M5 5l2.8 2.8M16.2 16.2L19 19M19 5l-2.8 2.8M7.8 16.2L5 19"></path>
  {:else if name === 'more'}<path d="M5 12v.01M12 12v.01M19 12v.01" stroke-width="3"></path>
  {:else if name === 'fold'}<path d="M12 6l-6 6 6 6M19 6l-6 6 6 6"></path>
  {:else if name === 'unfold'}<path d="M12 6l6 6-6 6M5 6l6 6-6 6"></path>
  {:else}<path d="M6 6l12 12M18 6L6 18"></path>{/if}
</svg>
