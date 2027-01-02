// Typed access to the api service (/api/...) and, through it, the capture service (/api/device/...).

import type { Newer } from './days';
import type { Finding, Findings } from './findings';
import type { ImportResult } from './bundlewords';

/** A signal an instrument provides; power also says whether it can be switched and its voltage set. */
export type Provided = { kind: 'serial' | 'bus' | 'pins' | 'current' | 'voltage' | 'power'; id: string; label: string; can_switch?: boolean; can_set?: boolean };

/** One instrument (GET /api/instruments): the PPK2, the UART adapter, the board's USB, a module's. */
export type InstrumentInfo = {
  id: string;
  label: string;
  /** The module it is (null: capture's own). */
  module: string | null;
  on_bench: boolean;
  /** failing: set up for this bench, and not working. none: not on this bench. */
  state: 'ok' | 'idle' | 'failing' | 'none';
  /** Its state in a few words: "100 kS/s", "offline". */
  detail: string;
  error: string | null;
  port: string | null;
  provides: Provided[];
};

/** The current meter (a bench without one: null). */
export type MeterStatus = {
  id: string;
  /** The instrument's name: "PPK2". */
  label: string;
  port: string;
  connected: boolean;
  streaming: boolean;
  error: string | null;
  spike_filter: boolean;
  stream: {
    samples: number;
    lost: number;
    gaps: number;
    stalls: number;
    reconnects: number;
    elapsed_s: number | null;
    rate_sps: number | null;
    nominal_rate_sps?: number;
    corrupt?: number;
    dropped_bytes?: number;
    decode_load: number | null;
    clock_drift_ppm: number | null;
    /** Samples the meter never sent (it dropped them: the PC didn't read them in time); their time is a gap. */
    missed?: number;
    missed_gaps?: number;
    /** When someone reset the lost count (unix s): lost, gaps, missed, … count from then. null: from when measuring started. */
    lost_since?: number | null;
  };
};

/** The board's power. by "other": something else powers it (USB, a battery, …) and nothing here can switch it. */
export type PowerStatus = {
  by: 'ppk2' | 'other';
  can_switch: boolean;
  can_set: boolean;
  /** What powers it answers. */
  connected: boolean;
  /** null: unknown until it's switched from here. */
  on: boolean | null;
  /** Last power change: who did it (user, session start/stop, idle auto-off, …) and when (unix s). */
  changed: { on: boolean; by: 'user' | 'session' | 'idle' | 'limit' | 'flash' | 'agent'; at: number } | null;
  voltage_mv: number | null;
  /** set: by the tracker; reported: what the instrument says it has. */
  voltage_from: 'set' | 'reported' | null;
  /** Effective limit: the board's maximum, capped by the tracker's limit (hard_max_mv, a setting). */
  max_mv: number;
  hard_max_mv: number;
  board: { id: number; name: string; max_mv: number } | null;
  mode: 'source' | 'ampere' | null;
  /** The running recording couldn't give the board back the power it had. Until it's set, or the recording stops. */
  not_restored: { after: 'dropout' | 'restart'; reason: string } | null;
  /** While the PPK2 is away during a recording: what the board gets when it's back (on null: nothing, and why). */
  after_dropout: { on: boolean | null; voltage_mv: number | null; reason: string | null } | null;
};

/** What a serial source is for: the main log (phases, resets, markers), an extra log, a bus, or live only. */
export type SourceUse = 'main' | 'extra' | 'bus' | 'off';
/** One serial source (the UART adapter, the board's USB, a module's), as capture has it now. */
export type SourceStatus = { id: string; kind: 'serial'; label: string; use: SourceUse; lines: number };
/** A serial port read all the time (the UART adapter). readable: the share of the last 10 s' bytes that is text (null: none came). */
export type SerialPortStatus = SourceStatus & { port: string; connected: boolean; error: string | null; baud: number; bytes_read: number;
  recent_bytes: number; readable: number | null };

/** One of the signals a recording stores: current (id: the meter), voltage, serial (a log: its source), bus. */
export type Signal = { kind: 'current' | 'voltage' | 'serial' | 'bus'; id: string; label: string };
/** How much of the current is kept; null: a recording without current. */
export type SessionKind = 'detail' | 'soak' | null;

export type ActiveSession = {
  id: number;
  name: string;
  kind: SessionKind;
  /** What it records, fixed at its start (lib/signals.ts). */
  signals: Signal[];
  started_at: string;
  config: Record<string, unknown>;
  s0: number;
  processed_samples: number;
  duration_s: number;
  /** Seconds with current (the duration also counts gaps): averages divide by this. */
  measured_s: number;
  lag_s: number;
  /** null: it records no current. */
  charge_c: number | null;
  awake: boolean;
  wakes: number;
  segments: number;
  raw_bytes: number;
  low_disk: boolean;
  gaps: number;
  pending_rows: number;
  battery?: BatteryStatus | null;
};

export type SessionStatus = { active: boolean; db_ok: boolean; error: string | null; session?: ActiveSession };

/** The board's own USB port (console + flashing). Closed unless someone opens the console (or its use keeps it open). */
export type UsbStatus = SourceStatus & {
  port: string;
  /** The port exists: the board is awake (it disappears in deep sleep). */
  present: boolean;
  /** Someone has the console open (the board can't deep-sleep then). */
  wanted: boolean;
  connected: boolean;
  /** Flashing: esptool has the port. */
  held: boolean;
  error: string | null;
  opened_at: number | null;
  /** A key menu the firmware printed (e.g. its debug menu), waiting for a key. */
  menu: { title: string; options: { key: string; label: string }[]; at: number; prompt: string } | null;
};

/** waiting_choice: what to do with the running recording (switching: the upload is for another board, so the
 * recording can't keep running). waiting_bench: switch the bench to the board the upload is for? (auto: the upload
 * said yes, the tracker does it by itself). */
export type FlashQuestion =
  | { kind: 'recording'; session_id: number; session_name: string; switching?: boolean; options: { choice: FlashChoice; label: string }[] }
  | { kind: 'bench'; controller_id: number; to: string; from: string | null; auto: boolean; options: { choice: FlashChoice; label: string }[] };
export type FlashChoice = 'keep' | 'stop' | 'after' | 'cancel' | 'switch';
/** The board an upload is for, found by its upload token. */
export type FlashJobBoard = { controller_id: number; label: string; name: string; mcu: string | null; family: string | null; chip: string };
/** What the tracker last flashed on a board (a controller), stamped on the sessions recorded on it. */
export type Firmware = { project?: string | null; env?: string | null; version?: string | null; git?: string | null; source?: string | null;
  host?: string | null; at: string; chip?: string | null; mac?: string | null; job?: number };
/** A board with its upload token, for Settings → Firmware upload and the controller cards. */
export type FlashBoard = { controller_id: number; name: string; label: string; token: string; firmware: Firmware | null; project_id: number; project: string;
  revision_id: number; revision: string; retired: boolean; type: string; mcu: string | null; flash_family: 'esp32' | 'rp2' | null;
  default_power: 'ppk2' | 'usb' | null; on_bench: boolean };
export type FlashJob = {
  id: number;
  status: 'queued' | 'waiting_choice' | 'waiting_recording' | 'waiting_bench' | 'waiting_wake' | 'preparing' | 'waking' | 'flashing' | 'done' | 'failed' | 'cancelled';
  created: number;
  finished: number | null;
  progress: number;
  error: string | null;
  question: FlashQuestion | null;
  choice: FlashChoice | null;
  /** waiting_bench's answer: switch or cancel. */
  bench_choice: 'switch' | 'cancel' | null;
  /** The board it's for (by its upload token); bench: not the board on the bench (switch: yes | ask). */
  board: FlashJobBoard | null;
  bench: { switch: 'yes' | 'ask'; from: string | null } | null;
  /** The recording that got a 'flash' event. */
  session_id: number | null;
  power_cycled: boolean;
  meta: { project?: string; env?: string; version?: string; git?: string; host?: string; source?: string };
  chip: string;
  /** Which backend flashed it: esp32 (esptool) or rp2 (picotool). */
  family: 'esp32' | 'rp2' | string;
  /** What powers the board: the PPK2 (woken / power-cycled for the flash) or its own USB (just plugged in). */
  power: 'ppk2' | 'usb';
  /** The chip's MAC as esptool read it (hex, no colons): which board got flashed. */
  mac: string | null;
  /** Written even if already on the board (no --skip-flashed). */
  full_flash: boolean;
  /** skipped: already on the board, not written (null: not flashed yet). */
  images: { offset: number | null; bytes: number; skipped: boolean | null }[];
  bytes: number;
  /** Stream indices of the flash (live chart shading). */
  start_idx: number | null;
  end_idx: number | null;
  /** waiting_wake: when it power-cycles the board instead (unix time). */
  wait_until: number | null;
  /** waiting_recording: the recording it waits for. */
  waiting_for: string | null;
  when_asleep: 'wait' | 'always' | 'cycle' | null;
  log_total: number;
  log?: string[];
};

export type Status = {
  /** The instruments capture itself knows; GET /api/instruments adds the modules'. */
  instruments: InstrumentInfo[];
  meter: MeterStatus | null;
  power: PowerStatus;
  /** What runs the timeline: the current meter's samples, or the PC's clock. */
  timeline: { clock: 'meter' | 'pc'; since_idx: number; reason: string | null; suspends: number };
  /** The serial sources by id: `uart` (the UART adapter, if this bench has one), `usb` (the board's own), modules'. */
  sources: Record<string, SourceStatus> & { uart?: SerialPortStatus; usb?: UsbStatus };
  /** The id of the source that is the main log, or null. */
  main_log: string | null;
  /** The running or last flash job, without its log. */
  flash?: FlashJob | null;
  buffer: { generation: number; start_idx: number; end_idx: number; end_wall: number | null; sample_period_s: number; capacity: number };
  session: SessionStatus | null;
  /** Board switches off after `after_s` without a viewer while nothing records; in_s = null: it won't. */
  idle_power_off: { after_s: number; in_s: number | null };
  time: number;
};

export type SessionForm = {
  name: string;
  kind: 'detail' | 'soak';
  notes: string;
  voltage_mv: number | null;
  dut_power: boolean;
  wake_threshold_ua: number;
  hold_ms: number;
  pre_ms: number;
  post_ms: number;
  raw_buffer_hours: number;
  auto_restore: boolean;
  uart_baud: number | null;
  max_duration_s: number | null;
  /** Battery emulation instead of a fixed voltage (null = fixed). */
  battery?: BatteryForm | null;
};

/** A recording without current: only what applies. without_current: this bench has a meter, but it isn't connected. */
export type PlainForm = { name: string; notes: string; max_duration_s: number | null; without_current?: boolean };
/** What a recording started now would store (GET /api/record/signals); recorded: in words. */
export type RecordSignals = { meter: 'ready' | 'offline' | 'none'; signals: Signal[]; recorded: string[] };
/** The phases and cycles in the live buffer, in stream seconds (GET /api/live/cycles). phases: [rule, t, end_t]. */
export type LiveCycles = {
  profile: { id: number; name: string } | null; rules: { name: string; color: string }[];
  cycles: { t: number; end_t: number; closed: boolean; wake: string | null; phases: [number, number, number][] }[];
  last_cycle_s: number | null; lines_per_min: number; end_s: number;
};

export type BatteryForm = {
  mode: 'charge' | 'time';
  chemistry: string;
  cells: number;
  capacity_mah: number;
  speedup: number;
  start_soc: number;
  start_mv: number;
  sweep_min: number;
  cutoff_mv: number;
  on_cutoff: 'protect' | 'hunt';
  floor_mv: number;
};

/** Settings a revision or a controller may set over its project's. */
export type Overrides = { wake_threshold_ua?: number | null; log_baud?: number | null; streams?: Record<string, StreamUse> | null;
  /** A revision only: one of the project's batteries (its id); none: the project's default. */
  battery?: string | null };
/** One of a project's batteries. */
export type ProjectBattery = { id?: string; name: string; capacity_mah: number; default: boolean };
/** The battery a revision's estimates use, and who picked it. */
export type BatteryUsed = { id: string; name: string; capacity_mah: number; from: 'project' | 'revision' };
export type StreamUse = { use: SourceUse; baud?: number };
/** A stream use as a level sets it: a revision or controller may change only the use, or only the speed. */
export type StreamSet = { use?: SourceUse; baud?: number };
export type Level = 'project' | 'revision' | 'controller';
/** The settings that apply to a controller, and where each comes from. */
export type Resolved = { profile_id: number | null; wake_threshold_ua: number; log_baud: number; streams: Record<string, StreamUse> };
export type ResolvedFrom = { profile_id: Level; wake_threshold_ua: Level; log_baud: Level; streams: Record<string, Level>; stream_baud: Record<string, Level> };
/** One row of Hardware › Logs & buses: a serial source or a bus this bench has (or that a level names). */
export type StreamSource = {
  id: string; kind: 'serial' | 'bus'; label: string; module: string | null;
  /** Where it comes from: the UART adapter's port, the analyzer's pins, … */
  comes_from: string;
  /** On this bench now (a module installed, a port set up). */
  present: boolean;
  /** It has a speed to set (a UART). */
  speed: boolean;
  /** Capture's status of a serial source (null: not there now); a bus: its module's health and whether it's wired. */
  status: (SourceStatus & Record<string, unknown>) | { health: { ok: boolean; detail: string } | null; wired: boolean } | null;
};
/** One level of Hardware › Logs & buses: what it sets, and what applies there (with where each value comes from). */
export type StreamLevel = {
  level: Level; id: number; name: string; on_bench: boolean;
  set: Record<string, StreamSet>; log_baud_set: number | null;
  log_baud: number; log_baud_from: Level;
  streams: Record<string, StreamUse>;
  /** Where each use comes from ("default": the tracker's own). */
  from: Record<string, Level | 'default'>;
  /** Where each speed comes from ("log": the log speed; "default": none, the module's own). */
  baud_from: Record<string, Level | 'log' | 'default'>;
};
export type StreamsView = { project: { id: number; name: string }; revision: { id: number; name: string; status: Revision['status'] };
  levels: StreamLevel[]; sources: StreamSource[] };
export type StreamsIn = { level: Level; id?: number; streams: Record<string, StreamSet>; log_baud: number | null };
export type PowerOption = { name: string; min_mv: number | null; max_mv: number | null; charger: boolean };
/** A controller library entry as a project's controller shows it. */
/** kind generic: a Generic board (Scratch only), no library entry (id null). */
export type CtlType = { id: number | null; kind: 'mcu' | 'module' | 'board' | 'generic'; name: string; vendor: string; mcu: string | null; family: string | null;
  flash_family: string | null; footprint: string; usb: CtlUsb[]; default_power: 'ppk2' | 'usb' | null };
export type ControllerForm = { revision_id: number; name: string; type_id: number | null; power_input: string; voltage_mv: number; max_mv: number | null; notes: string; overrides: Overrides };
/** A project's controller: one real board ("C6 #1"). */
export type ProjectController = ControllerForm & {
  id: number; type: CtlType; inputs: PowerOption[]; limit_mv: number | null; settings: Resolved; from: ResolvedFrom;
  sessions: number; /** finished ones with a current: the Overview has a headline when there are any */ measured: number;
  last_session: { id: number; name: string; started_at: string } | null; on_bench: boolean;
  /** What the tracker last flashed on it (null: never). */
  firmware: Firmware | null;
};
/** One part of a revision: a sensor (or switch, memory, ...) from the sensor library, or a plain part. */
export type Sensor = {
  id?: string; role: string; name: string; chip?: string; bus: 'i2c' | 'spi' | 'none'; port?: number; address?: number; switch?: boolean; notes: string;
  /** I2C: which of the pin map's I2C buses it's on (none: 1) */
  bus_no?: number;
  /** Voltages (#102): the rail its supply is on (a level shifter: its bus side; none: assumed on the controller's 3V3),
   *  its I/O supply's (a level shifter: its parts side), the shifter it's behind (a part id), a breakout's ranges. */
  rail?: string; io_rail?: string; behind?: string; breakout?: Breakout;
};
/** A part on a breakout: its ranges replace the chip's ({}: on a breakout, ranges not known: not checked). */
export type Breakout = { vin?: VRange; pins_max_mv?: number; high_from_mv?: number };
/** A rail your PCB makes (power_design.rails), as stored. */
export type DesignRail = {
  id?: string; name: string; from: string; part?: string; mv?: number; notes?: string;
  source?: 'you' | 'agent'; agent?: string; checked?: boolean;
  /** against the revision before */
  status?: 'same' | 'changed' | 'added';
};
/** Where an I2C bus (or one switch port with its own) is pulled up to. */
export type PullUp = { bus_no: number; port?: number; rail: string };
/** A row of a power or I2C tree. state: ok ✓, warn ⚠, none (no data), '' nothing to say. */
export type PowerNode = { label: string; why: string; value: string; tags: string[]; state: '' | 'ok' | 'warn' | 'none';
  kind: 'rail' | 'part' | 'bus' | 'port' | 'shifter'; ref: string | null; children: PowerNode[] };
/** A voltage check. ref/on: what a "fine" mark is for; fix: where it's mended. */
export type VoltCheck = { code: string; level: 'warn' | 'note'; message: string; ref: string | null; on: string;
  fix: 'sensors' | 'power' | null; fine: string | null };
export type PowerRail = { name: string; lo: number | null; hi: number | null; where: 'board' | 'pcb'; kind: 'input' | 'output' | 'pcb'; what: string };
export type PowerBoard = { type_id: number | null; name: string; kind: CtlType['kind']; controllers: string[]; mcu: string | null;
  io: string | null; rails: PowerRail[]; power: PowerNode[]; i2c: PowerNode[]; checks: VoltCheck[] };
/** GET /api/revisions/{id}/power: the design and, per library entry of its controllers, rails, trees and checks. */
export type PowerView = {
  revision: { id: number; name: string }; before: string | null; rails: DesignRail[];
  gone: { name: string; mv: number | null; part: string | null }[]; pullups: PullUp[]; boards: PowerBoard[];
  parts: { id: string; label: string; chip: string | null; bus: Sensor['bus']; bus_no?: number; port?: number; rail?: string;
    io_rail?: string; behind?: string; breakout?: Breakout }[];
};
/** As the project shows it: where it sits, and how it changed against the revision before. */
export type SensorView = Sensor & { id: string; place: string; status?: 'same' | 'moved' | 'replaced' | 'added'; was?: string };
export type PowerIn = { name: string; min_mv: number | null; max_mv: number };
/** What a pin does in a revision's pin map (api pins.py KINDS). */
export const PIN_KINDS = ['i2c_sda', 'i2c_scl', 'spi_clk', 'spi_mosi', 'spi_miso', 'spi_cs', 'uart_tx', 'uart_rx', 'output', 'input', 'interrupt', 'analog', 'other',
  'pwm_out', 'pulse_in', 'i2s_clk', 'i2s_ws', 'i2s_din', 'i2s_dout', 'can_tx', 'can_rx'] as const;
export type PinKind = (typeof PIN_KINDS)[number];
/** A warning a person marked fine: holds while the use stays on `pin`. */
export type PinFine = { check: string; reason: string; pin?: string | null };
/** One use in a revision's pin map: what a pin does in this hardware design. `for`: the parts (sensor ids) it serves. */
export type PinUse = {
  id?: string; pin: string; name: string; kind: PinKind; for: string[]; wake?: boolean; notes: string;
  /** I2C, SPI, UART: which bus (none: 1) */
  bus_no?: number;
  /** who wrote it; an agent's entry is not checked until a person ticks it */
  source?: 'you' | 'agent'; agent?: string; checked?: boolean; fine?: PinFine[];
};
export type PinUseView = PinUse & { id: string; status?: 'same' | 'moved' | 'added'; was?: string };
export type PinCheck = { code: string; level: 'warn' | 'note'; use: string | null; pin: string | null; message: string; fine: string | null; point?: string };
/** An outside point of the design (level 2): a connector's pin or a test point you can clip on. `signal`: a use's id
 *  (it carries what that pin does), 3v3, gnd, or another name (5V, EN). */
export type PinPoint = {
  id?: string; at: string; group: string; signal: string; notes: string;
  source?: 'you' | 'agent'; agent?: string; checked?: boolean;
};
/** As the map shows it: what it carries (a use's name, 3V3, GND or the name) and the pin behind it. */
export type PinPointView = PinPoint & { id: string; label: string; use: string | null; pin: string | null; kind: PinKind | null };
/** A library entry's pin with what its GPIO can do (and the board's own parts on it). */
export type PinPin = CtlPin & { can: CtlCan[]; adc?: string; options?: string[]; gpio_notes?: string; onboard?: string[] };
/** The controllers of a revision on one library entry: its pins, its drawing and the design checks on it. */
export type PinBoard = {
  type_id: number | null; name: string; kind: CtlKind | 'generic'; mcu: string | null; footprint?: string; controllers: string[];
  layout: PinLayout | null; pins: PinPin[]; checks: PinCheck[];
  /** per kind of use, the pins that can't do it (the pin picker greys them; the checks say why) */
  cant?: Partial<Record<PinKind, string[]>>;
  /** its chip's features and all its GPIOs (to light up the pins that can do a feature) */
  features: CtlFeature[]; gpios: CtlGpio[];
};
export type PinMapView = {
  revision: { id: number; name: string }; before: string | null; uses: PinUseView[]; gone: { name: string; pin: string; kind: PinKind }[];
  points: PinPointView[]; sensors: { id: string; label: string; bus: string; bus_no?: number }[]; boards: PinBoard[];
  /** checks that hold whatever the board (a pin used twice, I2C parts without SDA / SCL) */
  checks: PinCheck[];
};
/** One channel of the logic analyzer, for the board on the bench (GET /api/bench/wiring). */
export type Clip = {
  /** stored D0-D7; name: "ch 0".."ch 7" */
  channel: string; name: string; signal: string; label: string; short: string;
  use: { id: string; name: string; pin: string } | null;
  /** where its clip goes: the outside point that carries the signal, else the pin; null: not known */
  at: string | null; on: 'point' | 'pin' | null;
  /** what the check of the wires says (its bus's state), null: nothing checks it */
  reads: string | null;
  move: { from: string; to: string } | null;
};
export type ClipMove = { channel: string; name: string; from: string; to: string };
export type BenchWiring = {
  analyzer: boolean; board: string | null; revision: string | null; clips: Clip[]; ground: string | null; moves: ClipMove[];
  checks: { code: string; level: 'warn' | 'note'; channel: string | null; message: string }[];
  check: import('./buswords').WiringCheck;
};
export type RevisionForm = { name: string; status: 'current' | 'old' | 'retired'; notes: string; overrides: Overrides; power: PowerIn | null };
/** The guided setup's steps (#104, api guide.py), in order. */
export const GUIDE_STEPS = ['project', 'board', 'sensors', 'power', 'pins', 'logs', 'phases', 'upload', 'bench'] as const;
export type GuideStepId = (typeof GUIDE_STEPS)[number];
/** What a new revision changed against the one before; picks the steps of its guide. */
export const GUIDE_CHANGES = ['board', 'sensors', 'pins', 'power', 'firmware'] as const;
export type GuideChange = (typeof GUIDE_CHANGES)[number];
/** A step: done (from the data, or Done pressed), open, or skipped; missing: what is lost while it's open. */
export type GuideStep = { id: GuideStepId; state: 'done' | 'open' | 'skipped'; summary: string; missing: string | null; mark: 'done' | 'skipped' | null };
/** GET /api/revisions/{id}/guide. kind revision: made with + New revision, its steps from `changes` once `asked`.
 *  open counts the steps still open (and "what changed?" until it's answered). */
export type Guide = { revision: { id: number; name: string }; kind: 'project' | 'revision'; asked: boolean; changes: GuideChange[];
  hidden: boolean; steps: GuideStep[]; done: number; open: number; total: number };
export type GuideIn = { marks?: Partial<Record<GuideStepId, 'done' | 'skipped' | null>>; hidden?: boolean; changes?: GuideChange[] };
export type Revision = RevisionForm & {
  id: number; project_id: number; created_at: string;
  /** Its own phase rules; null: it follows the project's. */
  profile_id: number | null; sensors: SensorView[];
  /** its pin map as stored (the parts editor asks for an I2C part's bus once it has two) */
  pins?: { uses?: PinUse[] };
  /** its PCB's own rails and pull-ups as stored (the guide of the next revision lists them) */
  power_design?: { rails?: DesignRail[]; pullups?: PullUp[] };
  removed: { label: string; role: string; chip: string | null; place: string }[];
  clashes: { address: number; ids: string[]; message: string }[]; before: string | null; single: boolean; controllers: ProjectController[]; sessions: number;
  /** null: the project has no batteries yet. */
  battery: BatteryUsed | null;
};
export type ProjectForm = { name: string; notes: string; wake_threshold_ua: number; log_baud: number; streams: Record<string, StreamUse> };
/** A project: one sensor node across its hardware revisions (current first). scratch: the built-in Scratch project.
 *  profile_id: its own phase rules (phases: their names). */
export type Project = ProjectForm & { id: number; scratch: boolean; profile_id: number; phases: string[]; batteries: ProjectBattery[]; revisions: Revision[]; sessions: number; updated_at: string };
export type ProjectSummary = ProjectForm & {
  id: number; scratch: boolean; profile_id: number; batteries: ProjectBattery[]; revisions: { id: number; name: string; status: Revision['status'] }[]; current: string | null;
  controllers: { id: number; revision_id: number; name: string; type_id: number | null; type_name: string }[]; all_controllers: number;
  sessions: number; last_session_at: string | null;
};
/** The board on the bench: a project's controller, the settings that apply, its limit; label "Project · controller". */
export type Bench = {
  controller: { id: number; name: string; power_input: string; voltage_mv: number; max_mv: number | null; limit_mv: number | null; notes: string; inputs: PowerOption[]; type: CtlType };
  revision: { id: number; name: string; status: Revision['status'] };
  project: { id: number; name: string; scratch: boolean };
  settings: Resolved; from: ResolvedFrom; battery: BatteryUsed | null; label: string;
};
/** A group of the bench menu: one project revision that isn't retired. */
export type BenchChoice = { project_id: number; project: string; revision_id: number; revision: string; status: Revision['status']; scratch: boolean;
  controllers: { id: number; name: string; type: string; kind: CtlType['kind']; power_input: string; voltage_mv: number; limit_mv: number | null; on_bench: boolean }[] };
/** A phase as a block of the Overview: what one of them used; rule is its key in the shares. */
export type LifeBlock = { rule: number; phase: string; color: string | null; sleep: boolean; charge_c: number; duration_s: number; mean_a: number | null;
  in_wakes: number; /** one that used a typical amount, in session time */ span: [number, number] | null };
/** The average (and the days) if it woke this often, with each phase's share of the charge. */
export type LifeOption = { every_s: number; mean_a: number; shares: Record<string, number>; days: number | null };
/** The session a controller's days count on (the one picked, else the newest with a complete wake in which the board slept, else the newest with a complete wake): from its complete
 *  wakes, or its whole average when it has none. */
export type CountedSession = { id: number; name: string; started_at: string; duration_s: number; status: string; voltage_mv?: number | null; profile?: string | null;
  how: 'wakes' | 'whole'; pinned: boolean; version: string | null; avg_a: number | null; battery_days: number | null;
  /** false: it didn't sleep, or in under half of its wakes (sleep_wakes); null: no complete wakes to tell. */
  slept: boolean | null; sleep_wakes: number | null;
  /** None of the newest this many had sleep, and there are more; null: all were looked through, or not needed. */
  looked: number | null;
  sleep_a: number | null; sleep_phase: string | null; wake_c: number | null; wakes: number | null; every_s: number | null; blocks: LifeBlock[]; options: LifeOption[]; findings: Finding[] };
/** The project's home: per controller, the numbers of the session its days count on. */
export type OverviewRow = { id: number; name: string; type: string; on_bench: boolean; sessions: number; firmware: Firmware | null; session: CountedSession | null;
  /** Its newest session, when that's another one, and why it doesn't count. */
  newer: ({ id: number; name: string; started_at: string } & Newer) | null };
/** A controller's firmware versions, the oldest first, each with the days of the session that would count for it alone. */
export type FirmwareLife = { version: string; sessions: number; mean_a: number | null; days: number | null; wakes: number | null; slept: boolean | null; sleep_wakes: number | null; looked: number | null; current: boolean;
  session: { id: number; name: string; started_at: string } | null };
export type FirmwareLives = { capacity_mah: number | null; versions: FirmwareLife[]; /** sessions that don't say their version */ unknown: number };
export type PartSeen = { state: 'answered' | 'no_answer' | 'not_seen'; values?: Record<string, string> };
export type Overview = { project: { id: number; name: string }; revision: { id: number; name: string }; capacity_mah: number | null; controllers: OverviewRow[];
  /** The revision's bus parts as its newest recording with decoded I2C saw them (null: no bus module or no such recording). */
  sensors: { session: { id: number; name: string; controller: string | null }; parts: Record<string, PartSeen> } | null };

/** A battery type the emulation knows: curve per cell as [state of charge %, mV], empty to full. */
export type Chemistry = { id: string; label: string; note: string; cells: number[]; cutoff_mv: number; floor_mv: number; curve: [number, number][] };

/** A running battery-emulation session: its settings plus where the battery is now. */
export type BatteryStatus = BatteryForm & { voltage_mv: number; soc: number | null; eta_s: number | null; below_cutoff: boolean };

export type Preset = { id: number; name: string; config: Partial<SessionForm> };

/** gap: not a line; from sample_idx to end_idx lines were lost (lib/loggaps.ts). */
export type LogLine = { source: string; seq: number; wall: number; sample_idx: number | null; text: string; gap?: { end_idx: number; reason: string } };

export type BufferWindow = {
  generation: number;
  start: number;
  bin_samples: number;
  current?: (number | null)[];
  min?: (number | null)[];
  max?: (number | null)[];
  mean?: (number | null)[];
};

export type RangeStats = {
  start: number;
  end: number;
  duration_s: number;
  mean_a: number | null;
  min_a: number | null;
  max_a: number | null;
  charge_c: number;
  lost: number;
};

export type Batteries = { sizes_mah: number[]; selected_mah: number };

export type SessionSummary = {
  id: number;
  name: string;
  kind: SessionKind;
  /** What it recorded, and that in words (["current", "log", "I2C"]). */
  signals: Signal[];
  recorded: string[];
  status: 'running' | 'stopped' | 'interrupted';
  started_at: string;
  stopped_at: string | null;
  n_samples: number;
  sample_period_s?: number;
  /** null: it has no current. */
  charge_c: number | null;
  config: Record<string, unknown>;
  notes: string;
  duration_s: number;
  avg_current_a: number | null;
  profile_id?: number | null;
  project_id?: number | null;
  revision_id?: number | null;
  controller_id?: number | null;
  project_name?: string | null;
  revision_name?: string | null;
  controller_name?: string | null;
  /** null: no current to find them in (cycles then: how many its log has). */
  wakes?: number | null;
  /** Its first finding; null: none, or not worked out yet. */
  finding?: Finding | null;
  cycles?: number;
  raw_bytes?: number;
  /** Modules that added to the session (analyzer: its decoded bus messages and stretches); null: none. */
  modules?: Record<string, ModuleUse> | null;
};
export type ModuleUse = { messages: number; windows: number; missed: number };
/** How a module shows on a session: "Bus 1 240" and what it did. */
export function moduleBadges(m: Record<string, ModuleUse> | null | undefined): { label: string; title: string }[] {
  return Object.entries(m ?? {}).map(([name, u]) => {
    const what = name === 'analyzer' ? 'Bus' : name;
    const n = u.messages.toLocaleString('en-US').replace(/,/g, ' ');
    const parts = [`${n} message${u.messages === 1 ? '' : 's'}`];
    if (u.windows || u.missed) parts.push(`${u.windows} stretch${u.windows === 1 ? '' : 'es'} decoded${u.missed ? `, ${u.missed} missed` : ''}`);
    return { label: `${what} · ${n}`, title: `${name === 'analyzer' ? 'Logic analyzer: decoded I2C/SPI' : name}: ${parts.join(', ')}` };
  });
}

/** Unexpected board resets of one kind with the same log line before them (numbers ignored). */
export type ResetGroup = {
  kind: string;
  /** "brownout", "watchdog", "crash", "software reset", "power lost", or the chip's own name. */
  label: string;
  chip: string;
  /** The last log line in the 10 s before the reset (why it restarted, e.g. "Rebooting..." after an update), never one the
   *  chip prints itself at every start. # stands for a number that differs within the group. */
  explanation: string | null;
  panic: string | null;
  count: number;
  first_t: number;
  times: number[];
};
export type SessionDetail = SessionSummary & {
  /** Its revision's battery now (the project's default without a revision). */
  battery: BatteryUsed | null;
  events: Record<string, number>;
  raw: Record<string, { files: number; bytes: number; seconds: number }>;
  /** The serial logs stored with it, the main log first. */
  log_sources: { id: string; label: string; lines: number; main: boolean }[];
  resets: { count: number; groups: ResetGroup[] };
};

export type Trace = {
  tier: 'raw' | '10ms' | '1s' | '1m' | '1h' | 'none';
  bucket_s: number;
  source: 'parquet' | 'live' | 'db' | 'none' | 'share';
  raw_available?: boolean;
  /** An archived recording (archive.py): below 10 ms its minutes come from the share; "away" when it can't be read now. */
  archived?: boolean;
  share?: 'ok' | 'away';
  share_message?: string;
  coverage?: number;
  start_s: number;
  end_s: number;
  x: number[];
  min: (number | null)[];
  max: (number | null)[];
  mean: (number | null)[];
};

export type SessionStats = {
  start_s: number;
  end_s: number;
  duration_s: number;
  mean_a: number | null;
  charge_c: number | null;
  min_a: number | null;
  max_a: number | null;
  coverage: number;
  exact: boolean;
  wakes: { n: number | null; avg_duration_s: number | null; avg_charge_c: number | null; max_peak_a: number | null; charge_c: number | null; charge_share: number | null };
};

export type SessionEvent = {
  /** A number, or "reset-<n>" for a reset found in the serial log. */
  id: number | string;
  kind: string;
  t: number;
  end_t: number | null;
  peak_a: number | null;
  mean_a: number | null;
  charge_c: number | null;
  data: Record<string, unknown>;
  /** The clock time (ISO). */
  wall?: string | null;
};

export type SessionLogLine = { t: number; sample_idx: number | null; wall: string; text: string; source: string };

/** Phase rules tried on a session (unsaved). A line is its index in the main log as sessionLines gives it from 0 s. */
export type RulesTest = {
  cycles: number;
  found: number[];
  woken_by: Record<string, number>;
  /** [line, rule]: the lines (of the first markLines) that start a phase, in order. */
  marks: [number, number][];
  /** Per rule, the cycles it wasn't found in (at most 200): [cycle number, line and time where the cycle starts]. */
  missing: [number, number, number][][];
};
export type Rule = { name: string; color: string; match: 'contains' | 'regex'; pattern: string; snap: boolean };
/** A cycle type: begins at a phase, optionally ends at one (before it or including it), must have / may not have
 *  some phases. Phases by name. */
export type CycleType = {
  name: string; begin: string; end: { phase: string; include: boolean } | null; must: string[]; exclude: string[];
  /** Only cycles that begin in a wake with one of these wake reasons. */
  woken_by?: string[];
};
/** Phase rules and cycle types: a preset in the Library (project_id null), a project's own rules, or a revision's own
 *  (named after them). wake_pattern: regex for the log line that says what woke the board (first group = the reason);
 *  null = default. */
export type Profile = { id: number; name: string; rules: Rule[]; types: CycleType[]; wake_pattern?: string | null; updated_at?: string;
  project_id: number | null; revision_id: number | null; project_name: string | null; revision_name: string | null };
/** A cycle type's cycles in a session: [start, end) indices into all phases of all cycles, in order. */
export type TypeResult = {
  name: string;
  kind: 'wake' | 'period' | 'stretch';
  instances: [number, number][];
  filtered: number;
  no_end: number;
  gaps: number;
  error: string | null;
};

/** [rule, t, end_t, charge_c, mean_a, peak_a, coverage]; charge null: the session has no current */
export type PhaseRow = [number, number, number, number | null, number | null, number | null, number];
export type CycleRow = { i: number; t: number; end_t: number; closed: boolean; complete: boolean; charge_c: number | null; mean_a: number | null; phases: PhaseRow[]; wake?: string | null };
/** One phase averaged over a type's usable cycles: duration and mean current over the cycles that have it
 *  (in_cycles), charge per cycle over all of them, so the rows add up. */
export type PhaseAvg = {
  phase: string; rule: number; in_cycles: number; duration_s: number | null; mean_a: number | null;
  charge_per_cycle_c: number | null; share: number | null; time_share: number | null; times_per_cycle?: number; peak_a: number | null;
};
type Spread = { mean: number | null; typical: number | null; p10: number | null; p90: number | null };
/** A cycle type's averages, worked out by the api (the same numbers the MCP tools give). */
export type TypeSummary = {
  type: string; kind: 'wake' | 'period' | 'stretch'; error: string | null;
  cycles: number; usable: number; duration_s: Spread; charge_c: Spread; mean_a: number | null;
  /** The cycle with the median charge, without current the median duration (index within the type). */
  typical_index: number | null;
  /** What woke its usable cycles: reason -> count, most first. */
  woken_by: Record<string, number>;
  phases: PhaseAvg[];
};
export type PhasesResult = {
  profile: { id: number; name: string; project_id: number | null; revision_id: number | null; rules: Rule[]; types: CycleType[]; wake_pattern?: string | null } | null;
  cycles: CycleRow[];
  types: TypeResult[];
  /** All wakes first, then the profile's types in order. */
  stats: TypeSummary[];
  /** The sleep phase (lowest average current over all wakes); -1 when there is none (always so without current). */
  sleep_rule: number;
};
/** Battery life from the measured mix of wakes, and a what-if. */
type Life = { mean_a: number; hours: number; days: number } | null;
export type Battery = {
  measured: Life;
  what_if: Life;
  mix: { type: string; wakes: number; one_in: number | null; charge_c: number | null }[];
  sleep: { phase: string | null; rule: number; mean_a: number; duration_s: number | null };
};
export type BatteryWhatIf = { sleep_s?: number | null; without?: string[]; type?: string | null; every?: number | null };

/** Capture settings: changeable while running, and the ones fixed in .env. */
export type Measurement = {
  idle_power_off_s: number;
  spike_filter: boolean;
  /** Start measuring when the PPK2 connects. */
  auto_stream: boolean;
  /** The tracker's voltage limit (mV): changed only through setMaxVoltage, never by agents. */
  max_voltage_mv: number;
  /** Stop writing raw data and bus messages below this much free disk. */
  min_free_gb: number;
  /** Raw precision of new recordings (23 = lossless). */
  raw_mantissa_bits: number;
  /** Uploads to a sleeping board: wait for its next wake (power-cycle after flash_wake_wait_s) or power-cycle now. */
  flash_when_asleep: 'wait' | 'always' | 'cycle';
  flash_wake_wait_s: number;
  fixed: { ring_seconds: number; ppk2_port: string; uart_port: string; usb_port: string };
};
/** A module's setting, as it describes it (the form is drawn from this). */
export type ModuleSetting = {
  key: string;
  type: 'choice' | 'number' | 'bool' | 'text';
  label: string;
  hint?: string;
  unit?: string;
  default: unknown;
  choices?: (number | string)[];
  /** What to call each choice, when not the value itself. */
  choice_labels?: Record<string, string>;
  /** Settings of one group (e.g. "wiring") are shown together on one row. */
  group?: string;
  min?: number;
  max?: number;
};
/** A stretch of a session the analyzer decoded, or missed (why). not_stored: it was decoded, but couldn't be stored. */
export type BusWindow = { start_idx: number; end_idx: number | null; messages: number; missed?: string; not_stored?: boolean };
/** A session's stored bus messages (GET /api/sessions/{id}/bus). */
export type SessionBus = {
  messages: import('./bus.svelte').BusEvent[];
  more: boolean;
  windows: BusWindow[];
  revision_id: number | null;
};
/** A module (modules/<name>/): installed or not, and what it says about itself. */
/** A port that's plugged in (capture's ports.py). access: may Inspector Watt open it (blocked: not by the container). */
export type FoundPort = {
  id: string; kind: 'ppk2' | 'board' | 'uart' | 'analyzer' | 'unknown'; name: string; ids: string; serial: string | null; socket: string;
  node: string; access: 'ok' | 'refused' | 'blocked' | 'gone'; by: 'serial' | 'socket'; used_by?: string | null;
};
/** set: it was set here (port null: .env's), else it's as .env has it. now: the port it means, if that's one that was found. */
export type PortSetting = { on: boolean; set: boolean; port: string | null; env: string; env_there: boolean; now: FoundPort | null; there: boolean };
export type SetupStep = { id: string; ok: boolean; why: string | null };
/** Settings › Instruments (GET /api/setup): an instrument, its port, and how far its guide is. */
export type SetupInstrument = InstrumentInfo & {
  tone: 'ok' | 'idle' | 'warn' | 'bad'; text: string; action: 'open' | 'continue' | 'setup';
  steps: SetupStep[]; begun: boolean; finished: boolean; installed?: boolean;
  /** Of one of capture's own (a module has none). */
  setting: PortSetting | null;
  choices: FoundPort[];
};
export type Setup = { first_start: boolean; sim: boolean; instruments: SetupInstrument[] };
export type AnalyzerEdges = { seconds: number; pins: Record<string, { edges: number; high: boolean }> };

export type ModuleInfo = {
  name: string;
  title: string;
  installed: boolean;
  error: string | null;
  module: {
    name: string; title: string; version: string; contract: number; description?: string;
    health: { ok: boolean; detail: string | null };
    settings: ModuleSetting[];
    events: { kind: string; label: string; draw: string; color: string }[];
    tools: { name: string; description: string; hardware: boolean }[];
  } | null;
  values: Record<string, unknown>;
};
export type StorageRow = { id: number; name: string; kind: string; status: string; started_at: string; duration_s: number; raw_bytes: number; raw_files: number; raw_seconds: number; raw_kinds: string[]; archived: boolean; only_1s: boolean };
export type Storage = { disk: { total_bytes: number; free_bytes: number; used_bytes: number }; database_bytes: number | null;
  /** Full-rate files on this computer (an archived recording's are on the share: `archived`). */
  raw_bytes: number; min_free_gb: number | null;
  archived: { recordings: number; bytes: number; only_1s: number; on: boolean };
  /** Deleted sessions whose data is still being removed. */
  removing: number; sessions: StorageRow[] };
export type AgentRequest = {
  id: number;
  /** Hash of the agent's MCP session id. */
  session: string;
  client: string;
  host: string;
  via: 'local' | 'lan';
  /** The hardware call it wants to make first. */
  tool: string;
  args: Record<string, unknown>;
  at: number;
  status: 'pending' | 'allowed' | 'denied' | 'expired';
  expires_at: number | null;
};
export type AgentGrant = { session: string; client: string; host: string; via: 'local' | 'lan'; since: number; until: number; actions: number; last_action: string | null };
export type AgentState = { hardware: boolean; lan: boolean; pending: AgentRequest[]; grants: AgentGrant[]; max_grant_s: number; ask_wait_s: number; deletions: AgentDeletion[] };
/** An agent asks to delete these sessions: a person says yes to exactly this list, or no. */
export type AgentDeletion = {
  id: number; client: string; host: string; via: 'local' | 'lan';
  sessions: { id: number; name: string; started_at: string; duration_s: number | null; bytes: number; project_id: number | null; project: string | null; scratch: boolean; kept: boolean; archived: boolean }[];
  refused: { id: number; name: string | null; why: string }[];
  status: 'pending' | 'deleting' | 'done' | 'denied' | 'expired'; expires_at: number | null;
  deleted: { id: number; name: string; bytes: number }[]; freed_bytes: number;
};
export type AgentAction = { id: number; at: string; session: string; client: string | null; host: string | null; tool: string; args: Record<string, unknown>; result: 'ok' | 'error' | 'denied'; detail: string | null };

export type McpToken = { id: number; name: string; token: string; created: string | null };
export type McpStatus = { lan: boolean; hardware: boolean; library: boolean; delete: boolean; tokens: McpToken[]; server: { up: boolean; error?: string; tools?: { name: string; description: string }[] } };
export type Health = { db: boolean; capture: boolean; mcp: boolean };

/** Sensor library: how a chip talks on I2C and SPI (see api/src/api/chips.py) */
export type ChipValue = { name: string; unit?: string; expr: string };
export type ChipRegister = { addr: number; name: string; rw?: 'r' | 'w' | 'rw'; about?: string; fields?: string; bytes?: number; values?: ChipValue[] };
export type ChipCommand = { code: number; name: string; reply?: number; wait_ms?: number; about?: string; values?: ChipValue[] };
/** One bus a chip talks on, with that bus's settings and its own register or command table. */
export type ChipBus = {
  bus: 'i2c' | 'spi';
  addresses?: number[]; ports?: number; // I2C
  read_bit?: number; read_when_set?: boolean; inc_bit?: number; mode?: number; max_hz?: number; // SPI
  style?: 'registers' | 'commands' | 'switch' | 'basic'; reg_bytes?: 1 | 2; byte_order?: 'big' | 'little';
  registers?: ChipRegister[]; commands?: ChipCommand[]; bank?: { reg: number; mask: number; about?: string };
};
export const CHIP_CATEGORIES = ['sensor', 'switch', 'memory', 'clock', 'display', 'converter', 'gpio', 'power', 'shifter', 'other'] as const;
/** Voltages (see api/src/api/volts.py), all in millivolts. */
export type VRange = { min_mv: number; max_mv: number };
/** The most a pin takes: its (I/O) supply plus mv (never above cap_mv), or a fixed voltage. */
export type PinsMax = { kind: 'supply_plus' | 'fixed'; mv: number; cap_mv?: number; of_supply?: boolean };
/** The lowest voltage a pin reads as high: a share of its (I/O) supply, or a fixed voltage. */
export type HighFrom = { kind: 'ratio'; ratio: number } | { kind: 'fixed'; mv: number };
export type ChipVoltage = { supply: VRange; io_supply?: VRange; io_over_supply_mv?: number; pins_max?: PinsMax; high_from?: HighFrom; source?: string; notes?: string };
export const CONVERTER_KINDS = ['ldo', 'buck', 'boost', 'buck_boost'] as const;
export type Converter = { kind: (typeof CONVERTER_KINDS)[number]; input: VRange; outputs_mv?: number[]; adjustable?: VRange; dropout_mv?: number; max_ma?: number; source?: string };
export type Shifter = { a: VRange; b: VRange; a_below_b?: boolean; gap_mv?: number; source?: string };
/** An MCU's GPIOs: what they take and read as high. A board's rail: what its own regulator puts out. */
export type IoVoltage = { io_supply?: VRange; pins_max?: PinsMax; high_from?: HighFrom; source?: string };
export type Rail = { name: string; pin?: string; mv: number; part?: string; fed_by?: string[]; max_ma?: number; dropout_mv?: number; source?: string; notes?: string };
export type ChipCategory = (typeof CHIP_CATEGORIES)[number];
/** What a chip measures: a fixed list (the same as api chips.TAGS), several per chip. */
export const CHIP_TAGS = ['temperature', 'humidity', 'pressure', 'gas', 'co2', 'light', 'spectral', 'uv', 'infrared', 'acceleration',
  'rotation', 'magnetic', 'distance', 'current', 'voltage', 'power', 'battery', 'analog'] as const;
export type ChipTag = (typeof CHIP_TAGS)[number];
export type ChipTable = { name: string; vendor?: string; kind?: string; category?: ChipCategory; tags?: ChipTag[]; buses: ChipBus[]; voltage?: ChipVoltage; converter?: Converter; shifter?: Shifter; datasheet?: string; datasheet_url?: string; notes?: string };
/** built_in: the tracker ships a table by this name; with a source other than 'built-in', someone changed it. */
export type Chip = { id: number; name: string; body: ChipTable; source: 'built-in' | 'you' | 'agent'; agent: string | null; checked: boolean; built_in: boolean; updated_at: string; boards: string[] };
export type BoardChip = { name?: string; type?: string; switch?: boolean };

/** Controller library: MCUs, modules and dev boards (see api/src/api/controllers.py). */
export type CtlKind = 'mcu' | 'module' | 'board';
/** What a GPIO can do: a fixed list (the same as api controllers.CAN). */
export const CTL_CAN = ['adc', 'dac', 'touch', 'pwm', 'wake', 'strap', 'usb', 'jtag', 'swd', 'flash', 'input_only', 'nfc', 'xtal', 'reset'] as const;
export type CtlCan = (typeof CTL_CAN)[number];
/** The default bus functions a board marks on a pin (the same as api controllers.DEFAULTS). */
export const CTL_DEFAULTS = ['i2c_sda', 'i2c_scl', 'uart_tx', 'uart_rx', 'spi_sck', 'spi_miso', 'spi_mosi', 'spi_cs', 'usb_dp', 'usb_dm'] as const;
export type CtlDefault = (typeof CTL_DEFAULTS)[number];
export const CTL_BUSES = ['i2c', 'spi', 'qspi', 'pdm', 'i2s', 'dvp', 'uart', 'analog', 'gpio'] as const;
export type CtlBus = (typeof CTL_BUSES)[number];
/** On a chip where a peripheral goes on one of a few pins: what the GPIO can be ("I2C1 SDA", "TIM2_CH1 (AF1)"). */
export type CtlGpio = { name: string; can?: CtlCan[]; adc?: string; options?: string[]; notes?: string };
/** What a chip's feature (a peripheral) is (the same as api controllers.FEATURE_KINDS). */
export const CTL_FEATURE_KINDS = ['pwm', 'motor_pwm', 'pulse_counter', 'capture', 'timer', 'rtc', 'i2c', 'spi', 'uart', 'i2s', 'pdm',
  'can', 'usb', 'rmt', 'pio', 'adc', 'dac', 'touch', 'comparator', 'wake', 'sdio', 'ethernet', 'other'] as const;
export type CtlFeatureKind = (typeof CTL_FEATURE_KINDS)[number];
/** Where a feature goes: any GPIO, no pins of its own, the GPIOs' own flags (ADC, touch, wake, DAC), or per signal
 *  the GPIOs it can be on (one: fixed; more: pick one). */
export type CtlFeaturePins = 'any' | 'none' | 'per-gpio' | Record<string, string[]>;
export type CtlFeature = { kind: CtlFeatureKind; name: string; count?: string; pins: CtlFeaturePins; sleep?: boolean; notes?: string; source?: string };
export type CtlPin = { pin: string; gpio?: string | null; label?: string; default?: CtlDefault[]; notes?: string };
export type CtlPower = { name: string; pin?: string; min_mv?: number | null; max_mv?: number | null; charger?: boolean; notes?: string };
export type CtlUsb = { connector: string; kind?: 'native' | 'bridge' | ''; bridge?: string; needs_vbus?: boolean | null; notes?: string };
export type CtlPart = { name: string; gpio?: string[]; chip?: string; bus?: CtlBus | ''; address?: number | null; notes?: string };
export type CtlSide = 'left' | 'right' | 'top' | 'bottom' | 'back';
export type CtlUsbSide = 'top' | 'bottom' | 'left' | 'right' | '';
/** Where a board's pins sit, seen from the top: left / right top to bottom, top / bottom left to right, back underneath. */
export type CtlLayout = Partial<Record<CtlSide, string[]>> & { usb?: CtlUsbSide };
/** A board's drawing as the api resolves it (its own layout, else its footprint's): every side, and `other` = its
 *  pins that aren't on an edge (their place isn't known). Names that aren't pins of the board (GND, NC) are drawn as is. */
export type PinLayout = Record<CtlSide, string[]> & { usb: CtlUsbSide; other: string[]; from: 'entry' | 'footprint' | 'name'; source: string };
export type CtlBody = {
  kind: CtlKind; name: string; vendor?: string; url?: string; datasheet?: string; datasheet_url?: string; notes?: string;
  // mcu
  family?: string; flash_family?: 'esp32' | 'rp2' | null; core?: string; gpios?: CtlGpio[]; features?: CtlFeature[]; io?: IoVoltage;
  // mcu, module
  voltage?: { min_mv: number; max_mv: number } | null;
  // module, board
  based_on?: string; memory?: string; pins?: CtlPin[];
  // board
  footprint?: string; layout?: CtlLayout; power_inputs?: CtlPower[]; usb?: CtlUsb[]; flash?: { family?: 'esp32' | 'rp2' | 'none' | null; default_power?: 'ppk2' | 'usb' | null }; onboard?: CtlPart[]; rails?: Rail[];
};
/** A library entry as the list has it (no pin tables). */
export type CtlSummary = {
  id: number; kind: CtlKind; name: string; vendor: string; based_on: string | null; mcu: string | null; family: string | null;
  /** The flash family that applies (a board's own, else its MCU's), where it's set, and the MCU's. */
  flash_family: 'esp32' | 'rp2' | null; flash_from: 'board' | 'mcu' | null; mcu_flash_family: 'esp32' | 'rp2' | null;
  footprint: string; source: 'built-in' | 'you' | 'agent'; agent: string | null;
  /** A dev board's power inputs (none for an MCU or module). */
  power_inputs: PowerOption[];
  /** What a dev board's own regulator puts out (its 3V3 pin). */
  rails: Rail[];
  checked: boolean; built_in: boolean; used_by: string[]; updated_at: string;
};
/** One entry in full: its body, and for a module or board its MCU's GPIOs and features and (a board) its module. */
export type Ctl = CtlSummary & { body: CtlBody; gpios: CtlGpio[] | null; features: CtlFeature[] | null; io: IoVoltage | null; module: CtlBody | null; problems: string[]; layout: PinLayout | null };

/** now / min / avg / max over the chosen period */
export type Mmm = { now: number; min: number; avg: number; max: number };
export type ServiceUse = {
  name: string; running: boolean; peak: number | null; cpu_peak: number | null;
  mem: Mmm | null; cpu: Mmm | null; mem_line: number[]; cpu_line: number[];
};
export type Resources = {
  available: boolean; interval_s: number; period_s: number; kept_s: number; since_s: number;
  host: {
    cores: number; mem_total: number | null; mem: Mmm | null; cpu: Mmm | null; warn: ('memory' | 'cpu')[]; mem_line: number[]; cpu_line: number[];
    mem_peak: number | null; cpu_peak: number | null;
    uptime_s?: number; load?: [number, number, number]; swap_total?: number; swap_used?: number;
  };
  services: ServiceUse[];
};

/** A problem with the computer the tracker runs on that a person has to fix (GET /api/health/computer). */
export type ComputerWarning = {
  id: 'undervoltage' | 'undervoltage_seen' | 'disk_full' | 'disk_low' | 'hot' | 'slowed'
    | 'backup_overdue' | 'backup_share' | 'backup_full' | 'backup_failed';
  level: 'warning' | 'urgent';
  chip: string; title: string; detail: string; todo: string;
  /** Urgent ones: the bold start of the banner above the page. */
  banner: string | null;
  /** Unix time that ends the title ("… since 14:02"). */
  since: number | null;
  last?: number;
  /** Where its reason and the fix are (the backup warnings: Settings → Backups); none: Settings → Health. */
  link?: { href: string; label: string };
  /** The disk warnings: archiving the oldest n recordings would free `bytes` (on: is the archive switched on). */
  archive?: { on: boolean; n: number; bytes: number } | null;
};
export type Computer = {
  machine: { kind: 'pi' | 'x86' | 'other'; model: string; cores: number | null; mem_total: number | null };
  watching_since: number;
  /** When the computer started (unix s); null: not readable. A restart shows as a new value. */
  booted_at: number | null;
  /** null: no under-voltage reading on this computer (only a Raspberry Pi has one). */
  power: { now: boolean; dips: number; last: { at: number; s: number } | null } | null;
  cpu: {
    busy: number | null; busiest_core: number | null; slowed: boolean;
    clock: { mhz: number; max_mhz: number; hw_max_mhz: number; governor: string | null } | null;
    throttle_count: number | null;
    check: 'throttle_count' | 'clock' | null;
  };
  temperature: { c: number; source: string; limit_c: number | null; warn_c: number; urgent_c: number; level: 'warning' | 'urgent' | null } | null;
  memory: { total: number; used: number } | null;
  disk: { free: number; total: number; min_free: number | null; hours_left: number | null; rate_bph: number; measured: boolean } | null;
  warnings: ComputerWarning[];
  pi: boolean;
  /** Backing up to the share, for the Health line (its warnings are in `warnings`). */
  backup?: { enabled: boolean; phase: BackupPhase; last_good: number | null; failed: { code: string; message: string } | null; bin_days: number;
    /** The archive switch: a deleted archived recording's bundle goes to the bin too. */
    archive?: boolean };
};

/** Can the app restart or shut down the computer (GET /api/computer/power)? */
export type ComputerPower = {
  /** The helper is set up on the computer (sudo sh setup.sh power). */
  ready: boolean;
  /** Why not: not set up, or set up but the app may not write in its folder. */
  why: 'missing' | 'no_write' | null;
  kind: 'pi' | 'x86' | 'other';
  /** "the Pi" or "this computer". */
  name: string;
  /** The one command that sets it up, and the one that undoes it. */
  setup: string;
  undo: string;
  recording: { id: number; name: string; duration_s: number | null } | null;
  /** A flash job's status while firmware is being flashed. */
  flashing: string | null;
};

export class ApiError extends Error {}

/** Upload a recording's zip (exported here or on another install); onSent follows the upload. */
export function importSession(file: File, onSent: (sent: number, total: number) => void, signal?: AbortSignal): Promise<ImportResult> {
  return new Promise((resolve, reject) => {
    const x = new XMLHttpRequest();
    x.open('POST', '/api/sessions/import');
    x.setRequestHeader('content-type', 'application/zip');
    x.upload.onprogress = (e) => onSent(e.loaded, e.lengthComputable ? e.total : file.size);
    x.onload = () => {
      let j: { detail?: unknown } | null = null;
      try {
        j = JSON.parse(x.responseText);
      } catch {
        /* not JSON */
      }
      if (x.status >= 200 && x.status < 300 && j) resolve(j as ImportResult);
      else reject(new ApiError(typeof j?.detail === 'string' ? j.detail : `${x.status} ${x.statusText || 'the import failed'}`));
    };
    x.onerror = () => reject(new ApiError('the upload was cut off: is the tracker still reachable?'));
    x.onabort = () => reject(new ApiError('cancelled'));
    signal?.addEventListener('abort', () => x.abort());
    x.send(file);
  });
}

/** Settings → Backups, the share (GET /api/backups/share). The password itself never comes back. */
export type ShareKind = 'none' | 'smb' | 'folder';
export type SmbFields = { server: string; share: string; folder: string; user: string; port: number };
export type BackupShare = {
  kind: ShareKind;
  smb: SmbFields & { password_saved: boolean };
  /** path: in the api container; host_path: the same folder on the computer (BACKUP_DIR). */
  folder: { path: string; host_path: string | null };
  install: { id: string; name: string };
  /** The saved target, for people: \\server\share\folder, or the folder's path. */
  where: string | null;
  /** The top folder on the share ("inspector-watt"), and the command that mounts a folder target. */
  base: string;
  setup: string;
  /** After a save that changed the name: true when this install's folder on the share was renamed with it. */
  renamed?: boolean | null;
};
export type ShareIn = { kind: ShareKind; smb?: SmbFields; password?: string | null; install_name?: string };
export type ShareStep = { step: 'connect' | 'space' | 'folder' | 'write' | 'read' | 'delete'; ok: boolean; ms: number; code?: string };
export type ShareInstall = { folder: string; id: string | null; name: string; version: string | null; last_run: string | null; mine: boolean };
export type ShareTest = {
  ok: boolean;
  kind: ShareKind;
  steps: ShareStep[];
  where: string | null;
  folder: string | null;
  /** SMB: dialect ("3.1.1"), encrypted, signed. A folder: path, fstype, source, same_disk. */
  info: { dialect?: string; encrypted?: boolean; signed?: boolean; path?: string; fstype?: string | null; source?: string | null; same_disk?: boolean | null } | null;
  free_bytes: number | null;
  total_bytes: number | null;
  write_mb_s: number | null;
  read_mb_s: number | null;
  installs: ShareInstall[];
  error: { code: string; message: string } | null;
};

/** Settings → Backups, backing up (GET /api/backups). Times are Unix seconds. */
export type BackupPhase = 'idle' | 'waiting' | 'running';
export type BackupSchedule = { on: boolean; every: 'daily' | 'weekly' | 'hours'; hours: number; weekday: number; at: string; tz: string };
export type BackupSettings = {
  enabled: boolean; enabled_at: number | null; after_recording: boolean; schedule: BackupSchedule; before_update: boolean;
  bin_days: number; overdue_days: number;
};
export type BackupRun = {
  id: string; started: number; finished: number | null;
  trigger: 'manual' | 'after_recording' | 'schedule' | 'retry' | 'before_update' | 'before_reboot' | 'before_poweroff' | string;
  result: 'ok' | 'partial' | 'failed' | null;
  bytes: number; written: number; small: number; binned: number; expired: number;
  /** The settings snapshot's folder, or null when the settings hadn't changed. */
  snapshot: string | null;
  waited_s: number;
  errors: { id: number; message: string }[];
  error: { code: string; message: string } | null;
};
export type BackupReport = {
  settings: BackupSettings;
  phase: BackupPhase;
  trigger: string | null;
  progress: { step?: 'snapshot' | 'bin' | 'small' | 'recordings'; n?: number; of?: number; id?: number; done?: number; total?: number };
  recording: boolean;
  next: { at: number; why: 'schedule' | 'after_recording' | 'retry' } | null;
  last_good: number | null;
  pending: { recordings: number; bytes: number };
  share: { free: number; total: number; at: number } | null;
  runs: BackupRun[];
  warnings: ComputerWarning[];
};
export type BackupSettingsIn = Omit<BackupSettings, 'enabled_at'>;

/** Settings → Backups, the archive (GET /api/archive, archive.py). Sizes in bytes, times Unix seconds. */
export type ArchiveSettings = { enabled: boolean; enabled_at: number | null; below_gb: number | null; step_down: boolean };
export type ArchiveSettingsIn = Omit<ArchiveSettings, 'enabled_at'>;
export type ArchiveOp = 'archive' | 'fetch' | 'step_down';
export type ArchiveBusy = { op: ArchiveOp; id: number; name: string; step: string; done: number; total: number };
export type ArchiveLogEntry = { at: number; op: ArchiveOp; id: number; name: string | null; result: 'ok' | 'failed' | 'skipped'; message: string;
  trigger: 'manual' | 'auto'; bytes: number };
export type ArchiveReport = {
  settings: ArchiveSettings;
  /** Free disk it starts at, and that by default (the space to keep plus 2 GB). */
  below: number; default_below: number; min_free: number; free: number;
  busy: ArchiveBusy | null;
  queue: { op: 'archive' | 'fetch'; id: number }[];
  archived: { recordings: number; bytes: number; only_1s: number };
  archivable: { recordings: number; bytes: number };
  /** Is backup on (then archiving is a rename on the share). */
  backup: boolean;
  log: ArchiveLogEntry[];
};
export type ArchiveQueued = { queued: number[]; refused: { id: number; why: string }[]; bytes: number };
/** An archived recording's mark in its config (config.archived). */
export type ArchivedMark = { at: string; bytes: number; only_1s: boolean | 'started' };

/** Settings → Backups → Restore and import (restore.py). Sizes in bytes, times ISO (job times Unix seconds). */
export type ShareWhere = 'recordings' | 'archive' | 'bin';
export type ShareSnapshot = { name: string; at: string; before_update: boolean; why: string | null; app: string | null; schema: string | null; rows: number | null };
export type ShareCount = { n: number; bytes: number; rows_bytes: number };
/** An install folder on the share, as Restore and import lists it. */
export type ShareFolder = ShareInstall & {
  snapshots: number; newest: ShareSnapshot | null; archive_only: boolean;
  recordings: ShareCount; archive: ShareCount; bin: ShareCount; unreadable: number;
};
export type ShareItem = {
  where: ShareWhere; name: string; id: number | null; title: string; kind: string | null; started_at: string | null; hours: number;
  bytes: number; raw_bytes: number; rows_bytes: number; board: import('./bundlewords').ImportBoard | null; deleted_at: string | null;
  /** a recording with the same start time is on this install */
  here?: boolean;
};
/** What this install has that a full restore would replace (empty: nothing but what every install comes with). */
export type RestoreHere = {
  empty: boolean; projects: number; recordings: number; library: number; removing: number; raw_bytes: number;
  /** room above the space to keep (Settings → Storage) */ free: number; recording: boolean;
};
export type ShareFolders = { where: string; base: string; installs: ShareFolder[]; here: RestoreHere; me: { id: string; name: string } };
export type ShareFolderDetail = ShareFolder & { snapshots_list: ShareSnapshot[]; items: ShareItem[]; unreadable_list: string[]; here: RestoreHere };
export type RestoreMode = 'everything' | 'settings' | 'missing';
export type RestoreItemNote = { name: string; where: ShareWhere; title: string; message: string | null };
export type RestoreJob = {
  id: string; kind: 'restore' | 'import'; mode: RestoreMode | 'import'; folder: string; snapshot: string | null; replace: boolean;
  started: number; finished: number | null; result: null | 'ok' | 'partial' | 'stopped' | 'failed'; error: string | null; stop: boolean;
  step: null | 'clearing' | 'settings' | 'recordings'; settings: { tables: Record<string, number>; to_scratch: number; app: string | null } | null;
  taken_over: boolean; cleared: boolean; n: number; done: number; failed: RestoreItemNote[]; skipped: RestoreItemNote[];
  total_bytes: number; done_bytes: number; archived: number;
  progress: { step?: string; name?: string; where?: ShareWhere; done?: number; total?: number; waiting?: boolean };
};
export type RestoreState = { job: RestoreJob | null; running: boolean; here?: RestoreHere };
export type RestoreIn = { folder: string; mode: RestoreMode; snapshot?: string | null; confirm?: string | null };

async function req<T>(method: string, path: string, body?: unknown, signal?: AbortSignal): Promise<T> {
  const r = await fetch(path, {
    method,
    signal,
    headers: body === undefined ? undefined : { 'content-type': 'application/json' },
    body: body === undefined ? undefined : JSON.stringify(body),
  });
  if (!r.ok) {
    let msg = `${r.status} ${r.statusText}`;
    try {
      const j = await r.json();
      if (typeof j.detail === 'string') msg = j.detail;
      else if (Array.isArray(j.detail)) msg = j.detail.map((d: { loc?: unknown[]; msg: string }) => `${d.loc?.at(-1) ?? ''}: ${d.msg}`).join(', ');
    } catch {
      /* not JSON */
    }
    throw new ApiError(msg);
  }
  return r.json() as Promise<T>;
}

export const api = {
  /** viewer: this poll comes from an open browser, which keeps the board from switching off when idle. */
  status: (viewer = false) => req<Status>('GET', `/api/device/status${viewer ? '?viewer=true' : ''}`),
  instruments: () => req<InstrumentInfo[]>('GET', '/api/instruments'),
  /** The board's power: its voltage, on or off, or both (the voltage is set first). */
  power: (change: { voltage_mv?: number; on?: boolean }) => req<PowerStatus>('POST', '/api/device/power', change),
  /** Count lost samples from now on; measuring and a recording go on. */
  resetLost: () => req<MeterStatus>('POST', '/api/device/meter/reset-lost'),
  setStream: (on: boolean) => req<MeterStatus>('POST', '/api/device/meter/stream', { on }),
  chemistries: () => req<Chemistry[]>('GET', '/api/device/battery/chemistries'),
  setBaud: (source: string, baud: number) => req<SerialPortStatus>('PUT', `/api/device/sources/${source}/config`, { baud }),
  window: (start: number, end: number, points: number, signal?: AbortSignal) =>
    req<BufferWindow>('GET', `/api/device/buffer/window?start=${start}&end=${end}&points=${points}`, undefined, signal),
  sourceLines: (source: string, afterSeq: number, limit = 1000) =>
    req<LogLine[]>('GET', `/api/device/sources/${source}/lines?after_seq=${afterSeq}&limit=${limit}`),
  rangeStats: (start: number, end: number) => req<RangeStats>('GET', `/api/device/buffer/stats?start=${start}&end=${end}`),
  saveBuffer: (name: string, start_idx: number, end_idx: number, notes = '', without_current = false) =>
    req<{ saved: number; duration_s: number }>('POST', '/api/device/sessions/save-buffer', { name, start_idx, end_idx, notes, ...(without_current ? { without_current } : {}) }),
  getSetting: <T>(key: string) => req<T | null>('GET', `/api/settings/${key}`),
  putSetting: <T>(key: string, value: T) => req<T>('PUT', `/api/settings/${key}`, { value }),

  recordSignals: () => req<RecordSignals>('GET', '/api/record/signals'),
  liveCycles: () => req<LiveCycles>('GET', '/api/live/cycles'),
  startSession: (form: SessionForm | PlainForm) => req<SessionStatus>('POST', '/api/sessions', form),
  stopSession: (dut_off = false) => req<{ stopped: number }>('POST', '/api/sessions/stop', { dut_off }),
  lastConfig: () => req<{ name: string | null; config: Partial<SessionForm> } | null>('GET', '/api/last-session-config'),

  sessions: () => req<SessionSummary[]>('GET', '/api/sessions'),
  session: (id: number) => req<SessionDetail>('GET', `/api/sessions/${id}`),
  patchSession: (id: number, patch: { name?: string; notes?: string }) => req<SessionSummary>('PATCH', `/api/sessions/${id}`, patch),
  deleteSession: (id: number) => req<{ deleted: number }>('DELETE', `/api/sessions/${id}`),
  /** The recording as one zip file (a plain link: the browser downloads it and shows the progress). */
  exportHref: (id: number) => `/api/sessions/${id}/export`,
  trace: (id: number, start: number, end: number, points: number, signal?: AbortSignal) =>
    req<Trace>('GET', `/api/sessions/${id}/trace?start_s=${start}&end_s=${end}&points=${points}`, undefined, signal),
  findings: (id: number) => req<Findings>('GET', `/api/sessions/${id}/findings`),
  addFinding: (id: number, f: { text: string; start_s: number; end_s: number }) => req<Findings & { id: number }>('POST', `/api/sessions/${id}/findings`, f),
  changeFinding: (id: number, fid: number, f: { text: string; start_s?: number; end_s?: number }) => req<Findings>('PATCH', `/api/sessions/${id}/findings/${fid}`, f),
  deleteFinding: (id: number, fid: number) => req<Findings>('DELETE', `/api/sessions/${id}/findings/${fid}`),
  hideFinding: (id: number, key: string, hidden: boolean) => req<Findings>('PUT', `/api/sessions/${id}/findings/hidden`, { key, hidden }),
  sessionStats: (id: number, start?: number, end?: number) =>
    req<SessionStats>('GET', `/api/sessions/${id}/stats${start == null ? '' : `?start_s=${start}&end_s=${end}`}`),
  events: (id: number, kind?: string) => req<SessionEvent[]>('GET', `/api/sessions/${id}/events?limit=20000${kind ? `&kind=${kind}` : ''}`),
  /** One serial log of a session; source: its id (default: the main log). */
  sessionLines: (id: number, start: number, end: number, limit = 2000, q = '', source?: string) =>
    req<SessionLogLine[]>('GET', `/api/sessions/${id}/lines?start_s=${start}&end_s=${end}&limit=${limit}${q ? `&q=${encodeURIComponent(q)}` : ''}${source ? `&source=${encodeURIComponent(source)}` : ''}`),

  phases: (id: number, profileId?: number) => req<PhasesResult>('GET', `/api/sessions/${id}/phases${profileId ? `?profile_id=${profileId}` : ''}`),
  battery: (id: number, w: BatteryWhatIf = {}, signal?: AbortSignal) => {
    const p = new URLSearchParams();
    if (w.sleep_s != null) p.set('sleep_s', String(w.sleep_s));
    for (const n of w.without ?? []) p.append('without', n);
    if (w.type != null && w.every != null) {
      p.set('type', w.type);
      p.set('every', String(w.every));
    }
    return req<Battery>('GET', `/api/sessions/${id}/battery?${p}`, undefined, signal);
  },
  /** Phase rules tried on a session; markLines: the log shows its first this many lines, mark which start a phase. */
  testRules: (id: number, rules: Rule[], wake_pattern?: string | null, markLines = 0) =>
    req<RulesTest>('POST', `/api/sessions/${id}/phases/test`, { rules, wake_pattern: wake_pattern || null, mark_lines: markLines }),
  /** Cycle types on a session, with phase rules that needn't be saved yet. */
  testTypes: (id: number, types: CycleType[], rules: Rule[], wake_pattern?: string | null) =>
    req<TypeResult[]>('POST', `/api/sessions/${id}/types/test`, { types, rules, wake_pattern: wake_pattern || null }),
  projects: () => req<ProjectSummary[]>('GET', '/api/projects'),
  project: (id: number) => req<Project>('GET', `/api/projects/${id}`),
  /** preset_id: the preset its phase rules start as a copy of (null: none). */
  createProject: (p: ProjectForm & { revision: string; preset_id: number | null }) => req<Project>('POST', '/api/projects', p),
  updateProject: (id: number, p: ProjectForm) => req<Project>('PUT', `/api/projects/${id}`, p),
  projectStreams: (id: number, rev?: number | null) => req<StreamsView>('GET', `/api/projects/${id}/streams${rev != null ? `?revision_id=${rev}` : ''}`),
  setProjectStreams: (id: number, body: StreamsIn, rev?: number | null) =>
    req<StreamsView>('PUT', `/api/projects/${id}/streams${rev != null ? `?revision_id=${rev}` : ''}`, body),
  /** Its sessions move to Scratch, or with 'delete' go too, for good. */
  deleteProject: (id: number, sessions: 'scratch' | 'delete' = 'scratch') =>
    req<{ deleted: number; sessions_deleted: number; sessions_moved: number; to: number | null }>('DELETE', `/api/projects/${id}?sessions=${sessions}`),
  /** Scratch's controller for a library entry (made the first time), or its Generic board (type_id null) with the
   *  voltage and max given: put it on the bench with bench.switchTo. */
  scratchBoard: (b: { type_id: number | null; voltage_mv?: number; max_mv?: number }) => req<ProjectController>('POST', '/api/scratch/board', b),
  /** Move a session to another project, revision (default: its current one) and controller (null: not known). */
  moveSession: (id: number, to: { project_id: number; revision_id?: number | null; controller_id?: number | null }) =>
    req<SessionSummary>('POST', `/api/sessions/${id}/move`, to),
  newRevision: (pid: number, name: string, copy_from: number | null) => req<Project>('POST', `/api/projects/${pid}/revisions`, { name, copy_from }),
  updateRevision: (rid: number, r: RevisionForm) => req<Project>('PUT', `/api/revisions/${rid}`, r),
  deleteRevision: (rid: number) => req<Project>('DELETE', `/api/revisions/${rid}`),
  guide: (rid: number) => req<Guide>('GET', `/api/revisions/${rid}/guide`),
  setGuide: (rid: number, body: GuideIn) => req<Guide>('PUT', `/api/revisions/${rid}/guide`, body),
  setSensors: (rid: number, s: Sensor[]) => req<Sensor[]>('PUT', `/api/revisions/${rid}/sensors`, s),
  pins: (rid: number) => req<PinMapView>('GET', `/api/revisions/${rid}/pins`),
  powerDesign: (rid: number) => req<PowerView>('GET', `/api/revisions/${rid}/power`),
  setPowerDesign: (rid: number, body: { rails: DesignRail[]; pullups: PullUp[] }) => req<PowerView>('PUT', `/api/revisions/${rid}/power`, body),
  /** reason null: take the mark off */
  setPowerFine: (rid: number, c: VoltCheck, reason: string | null) =>
    req<PowerView>('PUT', `/api/revisions/${rid}/power/fine`, { check: c.code, ref: c.ref, on: c.on, reason }),
  /** points left out: they stay as they are. */
  setPins: (rid: number, uses: PinUse[], points?: PinPoint[]) => req<PinMapView>('PUT', `/api/revisions/${rid}/pins`, { uses, ...(points ? { points } : {}) }),
  benchWiring: () => req<BenchWiring>('GET', '/api/bench/wiring'),
  clipsMoved: () => req<BenchWiring>('POST', '/api/bench/wiring/moved'),
  addController: (pid: number, c: ControllerForm) => req<Project>('POST', `/api/projects/${pid}/controllers`, c),
  updateProjectController: (pid: number, cid: number, c: ControllerForm) => req<Project>('PUT', `/api/projects/${pid}/controllers/${cid}`, c),
  deleteProjectController: (pid: number, cid: number) => req<Project>('DELETE', `/api/projects/${pid}/controllers/${cid}`),
  overview: (pid: number, revisionId: number | null) =>
    req<Overview>('GET', `/api/projects/${pid}/overview${revisionId != null ? `?revision_id=${revisionId}` : ''}`),
  firmwareLives: (pid: number, cid: number, capacityMah: number | null) =>
    req<FirmwareLives>('GET', `/api/projects/${pid}/controllers/${cid}/firmware${capacityMah != null ? `?capacity_mah=${capacityMah}` : ''}`),
  /** The session a controller's days count on; null: the newest one in which the board woke and slept. */
  setDaysSession: (pid: number, cid: number, sessionId: number | null) =>
    req<unknown>('PUT', `/api/projects/${pid}/controllers/${cid}/days-session`, { session_id: sessionId }),
  /** All of a project's batteries at once. */
  setBatteries: (pid: number, b: ProjectBattery[]) => req<Project>('PUT', `/api/projects/${pid}/batteries`, b),
  bench: () => req<Bench | null>('GET', '/api/bench'),
  benchChoices: () => req<BenchChoice[]>('GET', '/api/bench/choices'),
  setBench: (controllerId: number | null) => req<Bench | null>('PUT', '/api/bench', { controller_id: controllerId }),
  profiles: () => req<Profile[]>('GET', '/api/profiles'),
  createProfile: (name: string, rules: Rule[], types: CycleType[] = [], wake_pattern = '') => req<Profile>('POST', '/api/profiles', { name, rules, types, wake_pattern }),
  updateProfile: (id: number, patch: { name?: string; rules?: Rule[]; types?: CycleType[]; wake_pattern?: string }) => req<Profile>('PUT', `/api/profiles/${id}`, patch),
  deleteProfile: (id: number) => req<{ deleted: number }>('DELETE', `/api/profiles/${id}`),
  /** Give a revision its own phase rules (a copy of the project's), or let it follow the project again. */
  ownRules: (rid: number) => req<Project>('POST', `/api/revisions/${rid}/rules`),
  projectRules: (rid: number) => req<Project>('DELETE', `/api/revisions/${rid}/rules`),

  measurement: () => req<Measurement>('GET', '/api/measurement'),
  setMeasurement: (m: { idle_power_off_s?: number; spike_filter?: boolean; flash_when_asleep?: 'wait' | 'always' | 'cycle'; flash_wake_wait_s?: number;
    auto_stream?: boolean; min_free_gb?: number; raw_mantissa_bits?: number }) => req<Measurement>('PUT', '/api/measurement', m),
  /** The tracker's voltage limit: the UI asks for a confirmation first; the api refuses it to agents. */
  setMaxVoltage: (mv: number) => req<Measurement>('PUT', '/api/measurement/max-voltage', { max_voltage_mv: mv }),
  storage: () => req<Storage>('GET', '/api/storage'),
  backupShare: () => req<BackupShare>('GET', '/api/backups/share'),
  saveBackupShare: (body: ShareIn) => req<BackupShare>('PUT', '/api/backups/share', body),
  forgetSharePassword: () => req<BackupShare>('DELETE', '/api/backups/share/password'),
  /** Test the form as it is (not saved), or the saved target without a body. */
  testBackupShare: (body?: ShareIn) => req<ShareTest>('POST', '/api/backups/share/test', body),
  backups: () => req<BackupReport>('GET', '/api/backups'),
  saveBackupSettings: (body: BackupSettingsIn) => req<BackupReport>('PUT', '/api/backups/settings', body),
  backUpNow: () => req<{ requested: boolean }>('POST', '/api/backups/run'),
  archive: () => req<ArchiveReport>('GET', '/api/archive'),
  saveArchiveSettings: (body: ArchiveSettingsIn) => req<ArchiveReport>('PUT', '/api/archive/settings', body),
  archiveSessions: (ids: number[]) => req<ArchiveQueued>('POST', '/api/archive/sessions', { ids }),
  archiveOldest: (n: number) => req<ArchiveQueued>('POST', '/api/archive/oldest', { n }),
  fetchBack: (id: number) => req<{ queued: number[] }>('POST', `/api/sessions/${id}/fetch-back`),
  keepSession: (id: number, keep: boolean) => req<{ id: number; keep: boolean }>('PUT', `/api/sessions/${id}/keep`, { keep }),
  restoreState: () => req<RestoreState>('GET', '/api/restore'),
  shareInstalls: () => req<ShareFolders>('GET', '/api/restore/installs'),
  shareInstall: (folder: string) => req<ShareFolderDetail>('GET', `/api/restore/installs/${encodeURIComponent(folder)}`),
  restore: (body: RestoreIn) => req<RestoreState>('POST', '/api/restore', body),
  importFromShare: (folder: string, items: { where: ShareWhere; name: string }[]) => req<RestoreState>('POST', '/api/restore/import', { folder, items }),
  stopRestore: () => req<RestoreState>('POST', '/api/restore/stop'),
  goOnRestore: () => req<RestoreState>('POST', '/api/restore/go-on'),
  setup: () => req<Setup>('GET', '/api/setup'),
  setInstrument: (id: string, change: { on_bench?: boolean; port?: string | null }) => req<Setup>('PUT', `/api/setup/${id}`, change),
  setSetupSteps: (id: string, done: string[]) => req<Setup>('PUT', `/api/setup/${id}/steps`, { done }),
  firstStart: (body: { on: string[] } | { skip: true }) => req<Setup>('POST', '/api/setup/first-start', body),
  analyzerCheck: () => req<import('./buswords').WiringCheck>('GET', '/api/modules/analyzer/check'),
  analyzerEdges: () => req<AnalyzerEdges>('GET', '/api/modules/analyzer/edges'),
  modules: () => req<ModuleInfo[]>('GET', '/api/modules'),
  setModuleSettings: (name: string, values: Record<string, unknown>) => req<Record<string, unknown>>('PUT', `/api/modules/${name}/settings`, values),
  /** A module's latest events (Live), after the last one seen. */
  /** A revision's bus parts the way the Bus panel names chips ({"m:68": {name, type}}). */
  busChips: (revisionId: number) => req<Record<string, BoardChip>>('GET', `/api/revisions/${revisionId}/bus-chips`),
  setBusChips: (revisionId: number, chips: Record<string, BoardChip>) => req<Record<string, BoardChip>>('PUT', `/api/revisions/${revisionId}/bus-chips`, chips),
  chips: () => req<Chip[]>('GET', '/api/chips'),
  createChip: (t: ChipTable) => req<Chip>('POST', '/api/chips', t),
  updateChip: (id: number, t: ChipTable) => req<Chip>('PUT', `/api/chips/${id}`, t),
  checkChip: (id: number, checked: boolean) => req<Chip>('POST', `/api/chips/${id}/check?checked=${checked}`),
  restoreChip: (id: number) => req<Chip>('POST', `/api/chips/${id}/restore`),
  deleteChip: (id: number) => req<{ deleted: number; boards: string[] }>('DELETE', `/api/chips/${id}`),
  controllers: () => req<CtlSummary[]>('GET', '/api/controllers'),
  controller: (id: number) => req<Ctl>('GET', `/api/controllers/${id}`),
  createController: (b: CtlBody) => req<Ctl>('POST', '/api/controllers', b),
  updateController: (id: number, b: CtlBody) => req<Ctl>('PUT', `/api/controllers/${id}`, b),
  checkController: (id: number, checked: boolean) => req<Ctl>('POST', `/api/controllers/${id}/check?checked=${checked}`),
  restoreController: (id: number) => req<Ctl>('POST', `/api/controllers/${id}/restore`),
  deleteController: (id: number) => req<{ deleted: number }>('DELETE', `/api/controllers/${id}`),
  /** The logic analyzer's messages stored with a session (start_idx: the session's sample index), and the stretches
   *  it decoded or missed. */
  sessionBus: (id: number, startS?: number, endS?: number) =>
    req<SessionBus>('GET', `/api/sessions/${id}/bus?${new URLSearchParams({ ...(startS != null ? { start_s: String(startS) } : {}), ...(endS != null ? { end_s: String(endS) } : {}) })}`),
  moduleLiveEvents: <T>(name: string, afterSeq: number) => req<T[]>('GET', `/api/modules/${name}/events/live?after_seq=${afterSeq}&limit=2000`),
  /** The logic analyzer: decode the last seconds of its buffer (the transactions also land in the Live list). */
  /** The logic analyzer: decode live (the newest second, every second) for the next 30 s, or stop. */
  analyzerLive: (on: boolean) => req<{ live: boolean }>('POST', '/api/modules/analyzer/live', { on }),
  analyzerDecode: <T>(seconds: number) => req<T>('POST', '/api/modules/analyzer/decode', { seconds }),
  mcp: () => req<McpStatus>('GET', '/api/mcp'),
  setMcpLan: (lan: boolean) => req<McpStatus>('PUT', '/api/mcp', { lan }),
  setMcpHardware: (hardware: boolean) => req<McpStatus>('PUT', '/api/mcp', { hardware }),
  setMcpDelete: (on: boolean) => req<McpStatus>('PUT', '/api/mcp', { delete: on }),
  setMcpLibrary: (library: boolean) => req<McpStatus>('PUT', '/api/mcp', { library }),
  agents: () => req<AgentState>('GET', '/api/agents'),
  agentAnswer: (id: number, allow: boolean) => req<AgentRequest>('POST', `/api/agents/requests/${id}/answer`, { allow }),
  agentDeletionAnswer: (id: number, allow: boolean) => req<AgentDeletion>('POST', `/api/agents/deletions/${id}/answer`, { allow }),
  agentRevoke: (session: string | null = null) => req<{ revoked: number }>('POST', '/api/agents/revoke', { session }),
  agentActions: (limit = 50) => req<AgentAction[]>('GET', `/api/agents/actions?limit=${limit}`),
  addMcpToken: (name: string) => req<McpStatus>('POST', '/api/mcp/tokens', { name }),
  renewMcpToken: (id: number) => req<McpStatus>('POST', `/api/mcp/tokens/${id}/renew`),
  deleteMcpToken: (id: number) => req<McpStatus>('DELETE', `/api/mcp/tokens/${id}`),
  health: () => req<Health>('GET', '/api/health'),
  resources: (periodS: number) => req<Resources>('GET', `/api/health/resources?period=${periodS}`),
  computer: () => req<Computer>('GET', '/api/health/computer'),
  computerPower: () => req<ComputerPower>('GET', '/api/computer/power'),
  /** Restart (reboot) or shut down (poweroff) the computer; stop_recording: a running recording is stopped first. */
  askComputerPower: (action: 'poweroff' | 'reboot', stop_recording: boolean) =>
    req<{ action: string; name: string; stopped: number | null; board_off: boolean | null }>('POST', '/api/computer/power', { action, stop_recording }),
  analyzerStatus: () => req<{ stream: { running: boolean; rate: number; buffer_s: number; buffered_s: number; error: string | null; restarts: number } | null; devices: { driver: string; conn: string | null; description: string }[] }>('GET', '/api/modules/analyzer/status'),
  meterMetadata: () => req<{ raw: string; parsed: Record<string, unknown> }>('GET', '/api/device/meter/metadata'),

  usb: () => req<UsbStatus>('GET', '/api/device/usb'),
  usbOpen: (on: boolean) => req<UsbStatus>('POST', '/api/device/usb/open', { on }),
  usbSend: (text: string) => req<{ sent_bytes: number }>('POST', '/api/device/sources/usb/send', { text, eol: '\n' }),
  usbKey: (key: string) => req<{ sent_bytes: number }>('POST', '/api/device/usb/key', { key }),
  flashJob: (id: number, after = 0) => req<FlashJob>('GET', `/api/flash/${id}?after=${after}`),
  flashJobs: () => req<FlashJob[]>('GET', '/api/flash/jobs'),
  flashAnswer: (id: number, choice: FlashChoice) => req<FlashJob>('POST', `/api/flash/${id}/answer`, { choice }),
  flashCancel: (id: number) => req<FlashJob>('POST', `/api/flash/${id}/cancel`),
  flashNow: (id: number) => req<FlashJob>('POST', `/api/flash/${id}/now`),
  /** ota_port: the Arduino OTA endpoint's UDP port (null: switched off). */
  flashSettings: () => req<{ boards: FlashBoard[]; ota_port: number | null }>('GET', '/api/flash/settings'),
  newFlashToken: (controllerId: number) => req<FlashBoard>('POST', `/api/flash/boards/${controllerId}/token`),

  presets: () => req<Preset[]>('GET', '/api/presets'),
  savePreset: (name: string, config: Partial<SessionForm>) => req<Preset>('POST', '/api/presets', { name, config }),
  deletePreset: (id: number) => req<{ deleted: number }>('DELETE', `/api/presets/${id}`),
};
