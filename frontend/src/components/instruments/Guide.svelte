<script lang="ts">
  // The guide of one instrument (#/settings/instruments/<id>): its live state on top, then the steps, one open at a time.
  // The page checks what it can itself (plugged in, access); the others are ticked off. It stays useful after setup: the
  // red chip and errors lead here. It never runs anything on the PC.
  import { api } from '../../lib/api';
  import { bus } from '../../lib/bus.svelte';
  import { fmtBytes, fmtClock } from '../../lib/format';
  import { live } from '../../lib/live.svelte';
  import { sinceText } from '../../lib/lost';
  import { guideHref, setup } from '../../lib/setup.svelte';
  import AccessStep from './AccessStep.svelte';
  import AnalyzerCheck from './AnalyzerCheck.svelte';
  import AnalyzerWiring from './AnalyzerWiring.svelte';
  import Command from './Command.svelte';
  import PlugStep from './PlugStep.svelte';
  import Ppk2Check from './Ppk2Check.svelte';
  import UartCheck from './UartCheck.svelte';
  import WireWarnings from '../WireWarnings.svelte';
  import Wiring from './Wiring.svelte';

  let { id }: { id: string } = $props();

  const TITLES: Record<string, Record<string, string>> = {
    ppk2: { plug: 'Plug it in', access: 'Give Inspector Watt access', wire: 'Wire it', check: 'Check it' },
    uart: { plug: 'Plug it in, and pick it', access: 'Give Inspector Watt access', wire: 'Wire it', check: 'Check it' },
    usb: { plug: 'Plug it in', access: 'Give Inspector Watt access', sleep: 'Deep sleep', uploads: 'Uploads' },
    analyzer: { module: 'Switch the module on', plug: 'Plug it in', wire: 'Wire it', check: 'Check it' },
  };
  /** Checked by the page; the others are ticked off by a person. */
  const CHECKED = ['module', 'plug', 'access'];

  const i = $derived(setup.byId(id)!);
  const s = $derived(i.setting);
  const st = $derived(live.status);
  const now = $derived(i.steps.findIndex((x) => !x.ok));
  let picked = $state<string | null>(null); // a step opened by hand ('' = all closed)
  const open = $derived(picked ?? i.steps[now]?.id ?? '');
  let busy = $state(false);
  let error = $state('');
  let checkOk = $state(false);

  async function run(fn: () => Promise<unknown>): Promise<boolean> {
    busy = true;
    error = '';
    try {
      await fn();
      return true;
    } catch (e) {
      error = (e as Error).message;
      return false;
    } finally {
      busy = false;
    }
  }
  const put = (on: boolean) => run(() => setup.change(() => api.setInstrument(id, { on_bench: on })));
  const ticked = $derived(i.begun ? i.steps.filter((x) => x.ok && !CHECKED.includes(x.id)).map((x) => x.id) : null);
  async function done(step: string) {
    checkOk = false; // before the change: the next step's check says it again
    // Not begun (it worked before there was a guide): everything counts as done already.
    if (ticked && !ticked.includes(step)) {
      const seen = i.id === 'usb' ? i.steps.filter((x) => x.ok && CHECKED.includes(x.id)).map((x) => x.id) : [];
      if (!(await run(() => setup.change(() => api.setSetupSteps(id, [...seen, ...ticked, step]))))) return;
    }
    picked = null;
    if (i.finished) picked = '';
  }
  function skip(step: string) {
    const at = i.steps.findIndex((x) => x.id === step);
    picked = i.steps[at + 1]?.id ?? '';
  }
  const next = $derived(setup.nextAfter(id));
  const STATE_TONE = { ok: 'ok', warn: 'warn', bad: 'bad', idle: '' };

  type Tile = [string, string, string?];
  const tiles = $derived.by<Tile[]>(() => {
    const p = i.setting?.now ?? (i.module ? i.choices[0] : null);
    const word = i.steps[now]?.why ?? (i.state !== 'ok' ? i.detail : ({ ppk2: 'measuring', uart: 'connected', analyzer: 'streaming' } as Record<string, string>)[id] ?? i.detail);
    const state: Tile = ['State', i.on_bench ? word : 'not on this bench', STATE_TONE[!i.on_bench ? 'idle' : i.state === 'ok' ? 'ok' : i.tone]];
    const found: Tile = ['Found', p ? p.ids : 'no'];
    const port: Tile = ['Port', p?.node ?? (s?.there ? (s.env.split('/').pop() ?? '') : '–')];
    const stream = st?.meter?.stream;
    const u = st?.sources.uart, usb = st?.sources.usb, f = st?.flash;
    if (!i.on_bench) return [state, found];
    if (id === 'ppk2')
      return [state, ['Mode', st?.power.mode === 'source' ? 'powers the board' : st?.power.mode ?? '–'],
        ['Rate', stream?.rate_sps && st?.meter?.streaming ? `${Math.round(stream.rate_sps / 1000)} kS/s` : '–'],
        ['Lost samples', stream ? `${stream.lost} ${sinceText(stream)}`.trim() : '–'],
        ['Clock', stream?.clock_drift_ppm != null ? `${stream.clock_drift_ppm.toFixed(1)} ppm` : '–']];
    if (id === 'uart')
      return [state, found, port, ['Speed', u ? `${u.baud} baud` : '–'], ['Received', !u ? '–' : u.bytes_read < 1000 ? `${u.bytes_read} B` : fmtBytes(u.bytes_read)],
        ['Readable text', u?.readable == null ? '–' : `${Math.round(u.readable * 100)} %`, u?.readable == null ? '' : u.readable > 0.9 ? 'ok' : 'warn']];
    if (id === 'usb')
      return [state, port, ['Board', usb?.present ? 'there' : 'asleep, off or unplugged'],
        ['Console', !usb ? '–' : usb.held ? 'flashing' : usb.wanted ? 'open' : 'closed'],
        ['Last upload', f?.finished ? `${f.status} ${fmtClock(f.finished).slice(0, 5)}` : 'none since start', f?.status === 'failed' ? 'bad' : '']];
    return [state, ['Found', p ? p.ids : i.state === 'ok' ? 'yes' : 'no'], ['Reads', i.state === 'ok' ? i.detail : '–'],
      ['Health', bus.analyzer?.module?.health.detail?.split(', last ')[0] ?? i.error ?? '–']];
  });
</script>

<div class="guide">
  <div class="head">
    <p class="crumb"><a href="#/settings/instruments">Instruments</a> › <strong>{i.label}</strong></p>
    <span class="spacer"></span>
    <span class="tag" class:on={i.on_bench}>{i.on_bench ? 'On this bench' : 'Not on this bench'}</span>
    {#if i.on_bench}<button class="btn small ghost" type="button" disabled={busy} onclick={() => put(false)}>Take it off this bench</button>{/if}
  </div>
  {#if error || setup.error}<div class="s-banner" role="alert">{error || setup.error}</div>{/if}

  <div class="tiles">
    {#each tiles as [k, v, tone] (k)}
      <div class="tile"><span class="k">{k}</span><span class="v" class:ok={tone === 'ok'} class:warn={tone === 'warn'} class:bad={tone === 'bad'}>{v}</span></div>
    {/each}
  </div>
  {#if id === 'analyzer' && i.on_bench}<WireWarnings />{/if}
  {#if i.on_bench && i.error && i.state === 'failing' && i.steps[now]?.why !== 'no access'}<p class="why">{i.error}</p>{/if}

  {#if !i.on_bench}
    <section class="panel s-card">
      <p>{i.label === 'PPK2' ? 'Powers the board and measures its current, 100 000 times a second. Without one you get the logs and buses, and no current.'
        : id === 'uart' ? "Reads the board's log from its TX pin. Without one the log can come from the logic analyzer or the board's USB."
        : id === 'usb' ? "The board's own USB: its console, firmware uploads, or its log." : "Decodes I2C, SPI and a UART on the board's pins."}</p>
      <div><button class="btn primary" type="button" disabled={busy} onclick={() => put(true)}>Put it on this bench</button></div>
    </section>
  {:else}
    <ol class="panel steps">
      {#each i.steps as x, n (x.id)}
        <li class:done={x.ok} class:now={open === x.id}>
          <button class="title" type="button" aria-expanded={open === x.id} onclick={() => { picked = open === x.id ? '' : x.id; checkOk = false; }}>
            <span class="mark" aria-hidden="true">{x.ok ? '✓' : ''}</span>{n + 1}. {TITLES[id][x.id]}
            <span class="sr-only">{x.ok ? '(done)' : ''}</span>
            {#if x.id === 'plug' && x.ok && i.setting?.now}<span class="mono faint small">{i.setting.now.ids} · {i.setting.now.node}</span>{/if}
            {#if !x.ok && x.why && open !== x.id}<span class="faint small">{x.why}</span>{/if}
          </button>
          {#if open === x.id}
            <div class="body">
              {#if x.id === 'module'}
                {#if x.ok}<p>The module's container runs.</p>{:else}
                  <p>The logic analyzer is a module: a container of its own, which runs when it's named in <code>.env</code>. In the folder with your <code>compose.yaml</code>, add this line to the file <code>.env</code> (make it if there is none):</p>
                  <Command text="COMPOSE_PROFILES=analyzer" />
                  <p>Then start it there (in a clone of the repository: <code>./dc up -d</code>). This step turns green by itself, in up to half a minute.</p>
                  <Command text="docker compose up -d" />
                {/if}
              {:else if x.id === 'plug'}
                <PlugStep {i} {busy} {run} />
                {#if id === 'analyzer' && x.why === 'no access'}<AccessStep port={i.choices[0] ?? null} what="analyzer" />{/if}
              {:else if x.id === 'access'}
                <AccessStep port={s?.now ?? null} what={id === 'uart' ? 'adapter' : id} there={s?.there ?? false} />
                {#if id === 'usb'}<p class="muted">The rules also keep ModemManager off the board's port: its probing opens it, and the firmware counts an open port as "USB connected" (no deep sleep).</p>{/if}
              {:else if id === 'ppk2' && x.id === 'wire'}
                <p>The PPK2 takes the place of the board's battery or supply:</p>
                <Wiring left="PPK2" right="Board" wires={[{ from: 'VOUT', to: 'battery + or 3V3', kind: 'power' }, { from: 'GND', to: 'GND', kind: 'ground' }]} />
                <div class="s-banner warn"><strong>Take the board's own battery off first.</strong> The PPK2 would push current into a LiPo. No 5 V from USB either: use an adapter that blocks it.</div>
                <p class="muted">Its USB goes into the port marked USB DATA/POWER, and its power switch is on. Nothing powers the board until you turn it on, and never above the voltage limit (Settings › Measurement & safety, and the board's own).</p>
              {:else if id === 'uart' && x.id === 'wire'}
                <Wiring left="UART adapter" right="Board" wires={[{ from: 'RX', to: 'TX (log output)' }, { from: 'GND', to: 'GND', kind: 'ground' }, { from: 'VCC', to: 'leave it open', kind: 'none' }]} />
                <div class="s-banner warn"><strong>3.3 V levels only.</strong> Many adapters have a 3.3 V / 5 V jumper: 5 V on a pin can break the board. Leave VCC unconnected, or it powers the board next to the PPK2.</div>
              {:else if id === 'usb' && x.id === 'sleep'}
                <p>The board's USB port is kept closed: the firmware then sees nothing plugged in, and deep-sleeps as it would. It's opened for the console, for an upload, or when its lines are used as a log.</p>
                <p>A board that the PPK2 powers needs an adapter that <strong>blocks the 5 V</strong> (data lines and ground only), or USB would power it instead. The same goes for a LiPo board that charges over USB. A board that runs on USB needs none.</p>
                <p class="muted">In deep sleep the port goes away. That's normal, and not shown as an error.</p>
              {:else if id === 'usb' && x.id === 'uploads'}
                <p>Firmware can be flashed over this port from PlatformIO, ESP-IDF or a script, from any PC on your network. Each board has its own upload token.</p>
                <p><a href="#/settings/firmware">Settings › Firmware upload</a> has <code>pst_flash.py</code>, the tokens and the build setup.</p>
              {:else if id === 'analyzer' && x.id === 'wire'}
                <AnalyzerWiring {run} {busy} />
              {:else if id === 'ppk2'}<Ppk2Check onok={() => (checkOk = true)} />
              {:else if id === 'uart'}<UartCheck onok={(v) => (checkOk = v)} {run} {busy} />
              {:else if id === 'analyzer'}<AnalyzerCheck onok={() => (checkOk = true)} />
              {/if}
              <div class="acts">
                <a class="btn small ghost" href="#/settings/instruments">Back</a>
                <span class="spacer"></span>
                {#if CHECKED.includes(x.id)}
                  {#if !x.ok}<button class="btn small ghost" type="button" onclick={() => skip(x.id)}>Skip this step</button>{/if}
                  <button class="btn small" type="button" disabled={busy} onclick={() => run(() => setup.load())}>Check again</button>
                {:else if !x.ok}
                  {#if x.id === 'check' && !checkOk}<button class="btn small ghost" type="button" disabled={busy} onclick={() => done(x.id)}>Finish without it</button>
                  {:else}<button class="btn small primary" type="button" disabled={busy} onclick={() => done(x.id)}>Done</button>{/if}
                {/if}
              </div>
            </div>
          {/if}
        </li>
      {/each}
    </ol>
    {#if i.finished}
      <div class="acts end">
        {#if next}<a class="btn primary" href={guideHref(next.id)}>Next: {next.label}</a>{:else if i.begun}<a class="btn primary" href="#/">All set</a>{/if}
        <a class="btn ghost" href="#/settings/instruments">Instruments</a>
      </div>
    {/if}
  {/if}
</div>

<style>
  .guide { display: flex; flex-direction: column; gap: 14px; }
  .head { display: flex; align-items: center; gap: 8px 10px; flex-wrap: wrap; }
  .crumb { margin: 0; font-size: var(--fs-heading); color: var(--muted); }
  .crumb strong { color: var(--text); font-weight: 600; }
  .tag { font-size: var(--fs-small); padding: 3px 10px; border-radius: var(--r-pill); background: var(--raised); color: var(--muted); white-space: nowrap; }
  .tag.on { background: var(--sel); color: var(--accent); }
  .tiles { display: grid; grid-template-columns: repeat(auto-fit, minmax(128px, 1fr)); gap: 8px; }
  .tile { padding: 8px 12px; background: var(--panel); border: 1px solid var(--line); border-radius: var(--r-panel); display: flex; flex-direction: column; gap: 2px; min-width: 0; }
  .k { font-size: var(--fs-small); color: var(--muted); }
  .v { font-family: var(--mono); font-weight: 600; font-size: var(--fs-body); overflow-wrap: anywhere; font-variant-numeric: tabular-nums; }
  .v.ok { color: var(--ok); }
  .v.warn { color: var(--warn); }
  .v.bad { color: var(--rec); }
  .why { color: var(--rec); font-size: var(--fs-small); }
  .steps { list-style: none; margin: 0; padding: 0; }
  li + li { border-top: 1px solid var(--line); }
  .title { display: flex; align-items: baseline; gap: 4px 8px; flex-wrap: wrap; width: 100%; padding: 12px 16px; border: 0; background: none; text-align: left; font-weight: 600; cursor: pointer; color: var(--muted); min-height: 44px; }
  li.now .title { color: var(--text); }
  li.done .title { color: var(--ok); }
  .title .small { font-weight: 400; }
  .mark { width: 12px; flex: none; }
  .body { padding: 0 16px 16px 36px; display: flex; flex-direction: column; gap: 12px; min-width: 0; }
  .body p { max-width: 75ch; }
  .small { font-size: var(--fs-small); }
  code { font-family: var(--mono); font-size: var(--fs-small); }
  .acts { display: flex; gap: 8px; flex-wrap: wrap; align-items: center; }
  .guide :global(.s-banner) { font-size: var(--fs-body); }
  .guide :global(.s-cmd) { max-width: 75ch; }
  @media (max-width: 560px) { .body { padding-left: 16px; } }
</style>
