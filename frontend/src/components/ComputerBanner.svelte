<script lang="ts">
  // Under the top bar, on every page: an urgent problem with the computer the tracker runs on (under-voltage now, the
  // CPU at its heat limit, the disk margin reached). It stays until the problem is gone; the top bar's chip has more.
  import { computer } from '../lib/computer.svelte';

  const urgent = $derived(computer.warnings.filter((w) => w.level === 'urgent' && w.banner));
</script>

{#each urgent as w (w.id)}
  <div class="banner" role="status">
    <svg class="ic" width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">
      <path d="M12 9v4M12 17h.01"></path><path d="M10.3 3.9 1.8 18a2 2 0 0 0 1.7 3h17a2 2 0 0 0 1.7-3L13.7 3.9a2 2 0 0 0-3.4 0z"></path></svg>
    <strong>{w.banner}</strong>
    <span class="act">{w.todo}</span>
    <a href="#/settings/health">Details</a>
  </div>
{/each}

<style>
  .banner { display: flex; flex-wrap: wrap; align-items: center; gap: 4px 10px; padding: 9px 24px; border-bottom: 1px solid var(--line); font-size: var(--fs-body); background: var(--rec-bg); }
  .ic { flex: 0 0 auto; color: var(--rec); }
  strong { color: var(--rec); font-weight: 600; }
  .act { min-width: 0; }
  a { color: var(--accent); text-decoration: none; white-space: nowrap; display: inline-flex; align-items: center; min-height: 24px; }
  a:hover { text-decoration: underline; }
  @media (pointer: coarse) { a { min-height: 44px; } }
  @media (max-width: 720px) { .banner { padding: 9px 12px; } }
</style>
