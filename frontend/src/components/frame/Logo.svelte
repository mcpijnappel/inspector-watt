<script lang="ts">
  // The mark (docs/img/logo.svg); a click goes to the landing page.
  let { size = 34 }: { size?: number } = $props();
</script>

<a class="logo" href="#/" aria-label="Inspector Watt, home" title="Inspector Watt">
  <svg width={size} height={size} viewBox="0 0 64 64" fill="none" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><circle cx="27" cy="27" r="18" stroke="var(--text)" stroke-width="5.5"></circle><line x1="40" y1="40" x2="55" y2="55" stroke="var(--text)" stroke-width="7.5"></line><path d="M13 28h5l3-9 4 16 3-12 3 5h7" stroke="var(--current)" stroke-width="3.5"></path></svg>
</a>

<style>
  a { display: inline-flex; align-items: center; justify-content: center; flex: none; min-height: 44px; }
</style>
