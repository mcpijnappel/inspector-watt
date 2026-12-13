<script lang="ts">
  // A power or I2C tree as text rows (voltages.py power_tree / i2c_tree): the branch lines, the name with its tags and
  // why ("TLV755P · your PCB", "port 2"), and on the right the voltage with ✓ or ⚠; a part without voltages in the
  // library says "no data". A row with a warning is tinted.
  import type { PowerNode } from '../../lib/api';

  let { nodes }: { nodes: PowerNode[] } = $props();

  type Row = { n: PowerNode; br: string };
  function flat(list: PowerNode[], pre: string | null): Row[] {
    return list.flatMap((n, i) => {
      const last = i === list.length - 1;
      const br = pre == null ? '' : `${pre}${last ? '└ ' : '├ '}`;
      return [{ n, br }, ...flat(n.children, pre == null ? '' : `${pre}${last ? '   ' : '│  '}`)];
    });
  }
  const rows = $derived(flat(nodes, null));
  const TAG_WARN = new Set(['VDDIO', 'parts side']);
</script>

<div class="tree" role="list">
  {#each rows as r, i (i)}
    <div class="row" class:warn={r.n.state === 'warn'} class:top={r.n.kind === 'rail' || r.n.kind === 'bus'} role="listitem">
      <span class="nm">
        {#if r.br}<span class="br" aria-hidden="true">{r.br}</span>{/if}
        <span class="txt">
          <span class="lb">{r.n.label}</span>
          {#each r.n.tags as t (t)}<span class="tag" class:w={r.n.state === 'warn' && TAG_WARN.has(t)} class:new={t === 'added' || t === 'moved' || t === 'changed' || t === 'replaced'}>{t}</span>{/each}
          {#if r.n.why}<span class="why">{r.n.why}</span>{/if}
        </span>
      </span>
      <span class="v" class:bad={r.n.state === 'warn'}>
        {r.n.value}
        {#if r.n.state === 'ok'}<span class="ok" aria-label="fits">✓</span>
        {:else if r.n.state === 'warn'}<span aria-label="warning">⚠</span>
        {:else if r.n.state === 'none'}<span class="tag">no data</span>{/if}
      </span>
    </div>
  {/each}
</div>

<style>
  .tree { display: flex; flex-direction: column; font-size: var(--fs-small); min-width: 0; }
  .row { display: grid; grid-template-columns: minmax(0, 1fr) auto; gap: 8px; align-items: baseline; padding: 3px 0; }
  .row.warn { background: var(--warn-bg); border-radius: 4px; padding-inline: 4px; margin-inline: -4px; }
  /* the branch lines keep their column: a long name or why wraps under itself, not under the lines */
  .nm { display: flex; align-items: baseline; min-width: 0; }
  .txt { display: flex; flex-wrap: wrap; gap: 0 6px; align-items: baseline; min-width: 0; }
  .br { color: var(--faint); font-family: var(--mono); white-space: pre; }
  .lb { overflow-wrap: anywhere; }
  .row.top .lb { font-weight: 600; }
  .why { color: var(--faint); }
  .v { font-family: var(--mono); font-variant-numeric: tabular-nums; color: var(--muted); white-space: nowrap; display: inline-flex; gap: 6px; align-items: baseline; }
  .v.bad { color: var(--warn); }
  .ok { color: var(--ok); }
  .tag { font-family: var(--font); font-size: var(--fs-caption); padding: 0 6px; border-radius: var(--r-pill); background: var(--raised); color: var(--muted); white-space: nowrap; }
  .tag.w { background: var(--warn-bg); color: var(--warn); }
  .tag.new { color: var(--accent); background: var(--sel); }
</style>
