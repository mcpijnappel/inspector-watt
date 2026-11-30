<script lang="ts">
  // Library › Batteries: the saved sizes (settings key 'batteries'). A project's "Add a battery" and a session's what-if
  // offer them; the marked one is picked first. A project keeps its own list (Hardware), so removing a size here
  // changes no project.
  import { parseNum } from '../../lib/projects';
  import { settings } from '../../lib/settings.svelte';
  import SectionHead from '../settings/SectionHead.svelte';

  let size = $state('');
  let busy = $state(false);
  let error = $state('');
  $effect(() => void settings.load().catch((e) => (error = (e as Error).message)));

  const b = $derived(settings.batteries);

  async function act(fn: () => Promise<void>) {
    busy = true;
    error = '';
    try {
      await fn();
    } catch (e) {
      error = (e as Error).message;
    } finally {
      busy = false;
    }
  }
  function add(e: SubmitEvent) {
    e.preventDefault();
    const mah = Math.round(parseNum(size));
    if (!(mah > 0 && mah <= 1_000_000)) return void (error = 'Give its size in mAh, for example 2500.');
    if (b.sizes_mah.includes(mah)) return void (error = `${mah} mAh is in the list already.`);
    void act(async () => {
      await settings.addBattery(mah);
      size = '';
    });
  }
</script>

<div class="s-section">
  <SectionHead title="Batteries" intro="Battery sizes to pick from: in a project's “Add a battery” (Hardware) and in a session's what-if. A project keeps its own batteries, so a change here changes no project." />
  {#if error}<div class="s-banner">{error}</div>{/if}
  <section class="panel list" aria-label="Battery sizes">
    {#each b.sizes_mah as m (m)}
      <div class="row">
        <span class="mono size">{m} mAh</span>
        {#if b.selected_mah === m}<span class="pill">picked first</span>
        {:else}<button class="linkbtn" type="button" disabled={busy} onclick={() => act(() => settings.selectBattery(m))}>Pick first</button>{/if}
        <span class="spacer"></span>
        <button class="btn small ghost" type="button" disabled={busy || b.sizes_mah.length < 2} title={b.sizes_mah.length < 2 ? 'The last size stays' : ''}
          aria-label="Remove {m} mAh" onclick={() => act(() => settings.removeBattery(m))}>Remove</button>
      </div>
    {/each}
    <form class="row" onsubmit={add}>
      <span class="input-unit"><input type="text" inputmode="decimal" bind:value={size} placeholder="2500" aria-label="New battery size in mAh" size="8" /><span class="muted">mAh</span></span>
      <button class="btn" type="submit" disabled={busy || !size.trim()}>Add a size</button>
    </form>
  </section>
</div>

<style>
  .list { display: flex; flex-direction: column; max-width: 560px; }
  .row { display: flex; flex-wrap: wrap; align-items: center; gap: 8px 12px; padding: 8px 16px; min-height: 48px; }
  .row + .row { border-top: 1px solid var(--line); }
  .size { font-weight: 600; min-width: 88px; }
  .pill { font-size: var(--fs-small); padding: 3px 8px; border-radius: var(--r-pill); background: var(--raised); color: var(--muted); }
  @media (pointer: coarse) { .linkbtn { min-height: 44px; } }
</style>
