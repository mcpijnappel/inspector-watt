<script lang="ts">
  // Switches the magnifying glass over the current line (Session and Live).
  import { magnifier } from '../lib/magnifier.svelte';
</script>

<button class="btn small" type="button" aria-pressed={magnifier.on} title="Point at the line to see it 3 times larger. On a touch screen: hold a finger on it."
  onclick={() => magnifier.toggle()}>
  <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><circle cx="10.5" cy="10.5" r="7"></circle><path d="M21 21l-5.5-5.5M7.2 10.5h2l1.3-2.6 1.6 4.6 1-2h1"></path></svg>
  Magnifier
</button>

<style>
  .btn { font-size: var(--fs-body); }
  .btn[aria-pressed='false'] { background: transparent; color: var(--muted); }
  .btn[aria-pressed='true'] { background: var(--sel); border-color: var(--accent); }
</style>
