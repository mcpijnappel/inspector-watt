<script lang="ts">
  // Drawing | Table, for a board's pins (lib/pinview: remembered per browser, opens on the drawing). Show it only
  // when the board has a layout: without one there is only the table.
  import { pinView } from '../lib/pinview.svelte';
</script>

<div class="seg" role="group" aria-label="Show the pins as">
  <button type="button" aria-pressed={pinView.mode === 'drawing'} onclick={() => pinView.set('drawing')}>Drawing</button>
  <button type="button" aria-pressed={pinView.mode === 'table'} onclick={() => pinView.set('table')}>Table</button>
</div>
