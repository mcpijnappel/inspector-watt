<script lang="ts">
  // A wiring drawing: two boxes, and a line per wire between their pins.
  export type Wire = { from: string; to: string; kind?: 'power' | 'signal' | 'ground' | 'none' };
  let { left, right, wires }: { left: string; right: string; wires: Wire[] } = $props();
  const H = $derived(58 + wires.length * 28);
  const STROKE = { power: 'var(--rec)', signal: 'var(--cat-1)', ground: 'var(--faint)', none: 'none' };
</script>

<div>
  <svg viewBox="0 0 340 {H}" role="img" aria-label="{left} to {right}: {wires.map((w) => `${w.from} to ${w.to}`).join(', ')}">
    <rect x="1" y="1" width="110" height={H - 2} rx="8"></rect>
    <rect x="189" y="1" width="150" height={H - 2} rx="8"></rect>
    <text class="t" x="12" y="26">{left}</text>
    <text class="t" x="201" y="26">{right}</text>
    {#each wires as w, n (n)}
      {@const y = 56 + n * 28}
      <text x="102" y={y} text-anchor="end">{w.from}</text>
      <text x="198" y={y}>{w.to}</text>
      <path d="M111 {y - 4}H189" stroke={STROKE[w.kind ?? 'signal']} stroke-width="2"></path>
    {/each}
  </svg>
</div>

<style>
  svg { display: block; width: 100%; max-width: 408px; height: auto; }
  rect { fill: var(--raised); stroke: var(--line); }
  text { fill: var(--text); font-family: var(--mono); font-size: var(--fs-small); }
  text.t { font-family: var(--font); font-weight: 600; font-size: var(--fs-body); }
</style>
