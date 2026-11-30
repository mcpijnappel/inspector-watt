<script lang="ts">
  // Hardware › Project batteries: the list a project's revisions pick from, one of them the default. A row opens its
  // form (name, size, default, remove); "Add a battery" offers the saved sizes or any other.
  import { api, type Project, type ProjectBattery } from '../../lib/api';
  import { batteryText } from '../../lib/battery';
  import { parseNum } from '../../lib/projects';
  import { settings } from '../../lib/settings.svelte';

  let { project, onchange }: { project: Project; onchange: (p: Project) => void } = $props();

  let editing = $state<string | 'new' | null>(null);
  let name = $state('');
  let size = $state<number | 'other'>('other');
  let otherMah = $state('');
  let isDefault = $state(false);
  let busy = $state(false);
  let error = $state('');
  $effect(() => void settings.load());

  const mah = $derived(size === 'other' ? parseNum(otherMah) : size);
  const sizes = $derived(settings.batteries.sizes_mah);
  /** The revisions that picked the battery in the form: it can't go. */
  const usedBy = $derived(project.revisions.filter((r) => r.overrides.battery === editing).map((r) => r.name));

  function open(b?: ProjectBattery) {
    error = '';
    editing = b?.id ?? 'new';
    name = b?.name ?? '';
    const cap = b ? b.capacity_mah : (sizes.includes(settings.batteries.selected_mah) ? settings.batteries.selected_mah : sizes[0]);
    size = cap != null && sizes.includes(cap) ? cap : 'other';
    otherMah = b && size === 'other' ? String(b.capacity_mah) : '';
    isDefault = b ? b.default : !project.batteries.length;
  }
  async function put(list: ProjectBattery[]) {
    busy = true;
    error = '';
    try {
      onchange(await api.setBatteries(project.id, list));
      editing = null;
    } catch (e) {
      error = (e as Error).message;
    } finally {
      busy = false;
    }
  }
  function save(e: SubmitEvent) {
    e.preventDefault();
    if (!(mah > 0)) return void (error = 'Give its size in mAh, for example 2500.');
    const b: ProjectBattery = { ...(editing !== 'new' ? { id: editing! } : {}), name: name.trim() || `${mah} mAh`, capacity_mah: mah, default: isDefault };
    const rest = project.batteries.map((x) => (isDefault ? { ...x, default: false } : x));
    void put(editing === 'new' ? [...rest, b] : rest.map((x) => (x.id === editing ? b : x)));
  }
</script>

{#snippet form()}
  <form onsubmit={save}>
    <label class="field">Size
      <span class="row">
        <select class="input" bind:value={size} aria-label="Battery size">
          {#each sizes as m (m)}<option value={m}>{m} mAh</option>{/each}
          <option value="other">Another size…</option>
        </select>
        {#if size === 'other'}<span class="input-unit"><input type="text" inputmode="decimal" bind:value={otherMah} placeholder="2500" aria-label="Size in mAh" /><span class="muted">mAh</span></span>{/if}
      </span>
    </label>
    <label class="field">Name<input class="input" type="text" bind:value={name} maxlength="40" placeholder={mah > 0 ? `${mah} mAh LiPo` : '2× AA'} /></label>
    <label class="check"><input type="checkbox" bind:checked={isDefault} disabled={project.batteries.find((b) => b.id === editing)?.default || !project.batteries.length} />The project's default</label>
    {#if error}<div class="error">{error}</div>{/if}
    <div class="actions">
      {#if editing !== 'new'}<button class="btn small ghost" type="button" disabled={busy || usedBy.length > 0} title={usedBy.length ? `${usedBy.join(', ')} picked it: pick another one there first` : ''}
        onclick={() => put(project.batteries.filter((b) => b.id !== editing))}>Remove</button>{/if}
      <span class="spacer"></span>
      <button class="btn small ghost" type="button" onclick={() => (editing = null)}>Cancel</button>
      <button class="btn small primary" type="submit" disabled={busy}>{editing === 'new' ? 'Add' : 'Save'}</button>
    </div>
    {#if usedBy.length}<p class="cap">{usedBy.join(', ')} picked it, so it can't be removed.</p>{/if}
  </form>
{/snippet}

<section class="panel card" aria-labelledby="batteries-h">
  <h2 id="batteries-h">Project batteries</h2>
  {#each project.batteries as b (b.id)}
    {#if editing === b.id}{@render form()}
    {:else}
      <button class="bat" type="button" title="Edit {b.name}" onclick={() => open(b)}><span class="n">{batteryText(b)}</span>{#if b.default}<span class="pill">default</span>{/if}</button>
    {/if}
  {:else}
    {#if editing !== 'new'}<p class="cap">None yet, so there are no battery-life estimates.</p>{/if}
  {/each}
  {#if editing === 'new'}{@render form()}
  {:else}<button class="linkbtn" type="button" onclick={() => open()}>+ Add a battery</button>{/if}
  <p class="cap">{project.scratch ? 'Each estimate uses the default battery.' : "Each estimate uses the revision's battery: the default, unless the revision picks another."}</p>
</section>

<style>
  .card { padding: 12px 16px; display: flex; flex-direction: column; gap: 8px; }
  h2 { margin: 0; font-size: var(--fs-heading); font-weight: 600; }
  .bat { display: flex; align-items: center; gap: 8px; border: 0; background: none; color: var(--text); font: inherit; font-size: var(--fs-body); text-align: left; cursor: pointer; min-height: 32px; padding: 0 8px; margin: 0 -8px; border-radius: var(--r-control); }
  .bat:hover { background: var(--raised); }
  .n { flex: 1; min-width: 0; overflow-wrap: anywhere; }
  .pill { font-size: var(--fs-small); padding: 3px 8px; border-radius: var(--r-pill); background: var(--raised); color: var(--muted); }
  .cap { font-size: var(--fs-small); color: var(--muted); }
  .linkbtn { align-self: flex-start; }
  form { display: flex; flex-direction: column; gap: 8px; padding: 8px 0; }
  .row { display: flex; flex-direction: column; gap: 8px; }
  .actions { display: flex; gap: 8px; align-items: center; }
  @media (pointer: coarse) { .bat, .linkbtn { min-height: 44px; } }
</style>
