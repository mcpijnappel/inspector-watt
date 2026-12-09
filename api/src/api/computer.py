"""Warnings about the computer the tracker runs on: the problems a person has to fix by hand (a better power supply,
air, a fuller disk). Shown in Settings → Health → This computer, as chips in the top bar while they last, and as a
mark on a recording they happened during.

Read about once a second from inside the api container, without devices or privileges:

- Under-voltage (Raspberry Pi): hwmon `rpi_volt`, in0_lcrit_alarm. The kernel driver asks the firmware every 2 s
  whether the supply dropped below 4.63 V since its last question, and clears the firmware's sticky bit when it asks,
  so polling the alarm every second catches every dip. "Since boot" is therefore what the api saw since it started:
  `vcgencmd get_throttled` would need /dev/vcio, which only root may open, and its sticky bit is the one that same
  driver keeps clearing.
- CPU slowed: x86 counts it itself (thermal_throttle/package_throttle_count; Docker hides those folders inside a
  container, so compose mounts the host's /sys/devices/system/cpu read-only at /host-sys/cpu). Without such a counter
  (the Pi) the kernel's clock is compared with the policy's maximum while the busiest core is busy: an idle CPU clocks
  down on purpose.
- Temperature: hwmon coretemp (the package) / k10temp (Tdie, Tctl) / cpu_thermal, else the thermal zones. The Pi warns
  at 75 °C and is urgent at 80 °C, where it slows itself down. x86 warns 10 °C below the CPU's own limit (coretemp's
  max, else crit) and is urgent at it; 85 / 95 °C when it reports none.
- Disk: hours of detail recording left above capture's margin (min_free_gb), at the rate recent recordings wrote.

Anything a computer doesn't offer is None: "not readable on this computer".
"""

from __future__ import annotations

import platform
import re
import shutil
import time
from collections import deque
from datetime import datetime, timedelta, timezone
from pathlib import Path

from .resources import host_memory

PI_HEAT = (75.0, 80.0)  # warning, urgent: the Pi 4 slows itself down from 80 °C
X86_HEAT = (85.0, 95.0)  # when the CPU reports no limit of its own
BELOW_LIMIT_C = 10.0  # x86: warn this far below the CPU's limit
HEAT_HYST_C = 2.0  # a level clears only this far below where it started, so it doesn't flicker
BUSY = 0.9  # the busiest core at least this busy over the last second: the clock should be at its maximum
SLOW_FRAC = 0.95  # below this share of the maximum while busy: slowed
SLOW_ON = 3  # busy seconds in a row below the maximum before it counts
SLOW_OFF = 3  # busy seconds in a row at the maximum to clear it
HOLD_S = 60.0  # slowed clears this long after the last sign of it (x86: the last rise of the throttle count)
DISK_WARN_H = 5.0
DETAIL_BYTES_PER_H = 0.7e9  # until a recording measured it: about what the PPK2's detail data takes
DISK_EVERY = 10  # ticks between disk reads

UV_TODO = "Use a 5.1 V / 3 A supply and a short, thick cable. Check HATs and USB devices that draw from the Pi."
DISK_TODO = "Delete old sessions, lower the margin in Settings, or use a bigger disk."
HEAT_TODO = "Move it out of a closed space, add a heatsink or fan."


def _read(p: Path) -> str | None:
    try:
        return p.read_text().strip()
    except OSError:
        return None


def _num(p: Path) -> float | None:
    try:
        return float(_read(p) or "")
    except ValueError:
        return None


def hwmons(sys_root: Path) -> dict[str, list[Path]]:
    """{driver name: [hwmon dirs]}."""
    out: dict[str, list[Path]] = {}
    base = sys_root / "class" / "hwmon"
    try:
        dirs = sorted(base.iterdir())
    except OSError:
        return out
    for d in dirs:
        name = _read(d / "name")
        if name:
            out.setdefault(name, []).append(d)
    return out


def undervoltage(sys_root: Path) -> bool | None:
    """The Pi's under-voltage alarm (True: the supply dropped below 4.63 V in the last ~2 s), None without one."""
    for d in hwmons(sys_root).get("rpi_volt", []):
        v = _num(d / "in0_lcrit_alarm")
        if v is not None:
            return v > 0
    return None


def _sensors(d: Path) -> list[tuple[str, float, float | None]]:
    """(label, °C, limit °C) of each temp*_input of a hwmon dir."""
    out = []
    for f in sorted(d.glob("temp*_input")):
        n = f.name[:-len("_input")]
        v = _num(f)
        if v is None:
            continue
        lim = _num(d / f"{n}_max") or _num(d / f"{n}_crit")
        out.append((_read(d / f"{n}_label") or n, v / 1000, lim / 1000 if lim else None))
    return out


ZONES = ("x86_pkg_temp", "cpu-thermal", "cpu_thermal", "soc_thermal", "soc-thermal")


def temperature(sys_root: Path) -> dict | None:
    """{c, source, limit_c}: the CPU's temperature where the computer reports it."""
    hw = hwmons(sys_root)
    for d in hw.get("coretemp", []):
        s = _sensors(d)
        pkg = [x for x in s if x[0].lower().startswith("package")]
        if pkg:
            label, c, lim = max(pkg, key=lambda x: x[1])
            return {"c": c, "source": "package sensor (coretemp)", "limit_c": lim}
        if s:
            label, c, lim = max(s, key=lambda x: x[1])
            return {"c": c, "source": "hottest core (coretemp)", "limit_c": lim}
    for d in hw.get("k10temp", []):
        s = {x[0]: x for x in _sensors(d)}
        for label in ("Tdie", "Tctl", "temp1"):
            if label in s:
                return {"c": s[label][1], "source": f"{label} (k10temp)", "limit_c": None}
    for name in ("cpu_thermal", "cpu-thermal"):
        for d in hw.get(name, []):
            s = _sensors(d)
            if s:
                return {"c": max(x[1] for x in s), "source": "CPU sensor", "limit_c": None}
    zones: dict[str, float] = {}
    try:
        for z in sorted((sys_root / "class" / "thermal").glob("thermal_zone*")):
            t, v = _read(z / "type"), _num(z / "temp")
            if t and v is not None:
                zones.setdefault(t, v / 1000)
    except OSError:
        pass
    for t in (*ZONES, *(z for z in zones if z != "acpitz"), "acpitz"):
        if t in zones:
            return {"c": zones[t], "source": f"thermal zone {t}", "limit_c": None}
    return None


def cpu_clock(cpu_root: Path) -> dict | None:
    """{mhz, max_mhz (the policy's), hw_max_mhz, governor} of the fastest cpufreq policy (a big core)."""
    best = None
    for p in sorted((cpu_root / "cpufreq").glob("policy*")):
        cur, mx, hw = _num(p / "scaling_cur_freq"), _num(p / "scaling_max_freq"), _num(p / "cpuinfo_max_freq")
        if cur is None or not (mx or hw):
            continue
        c = {"mhz": round(cur / 1000), "max_mhz": round((mx or hw) / 1000), "hw_max_mhz": round((hw or mx) / 1000),
             "governor": _read(p / "scaling_governor")}
        if best is None or c["hw_max_mhz"] > best["hw_max_mhz"]:
            best = c
    return best


def throttle_count(cpu_root: Path) -> int | None:
    """How often the CPU slowed itself down because of heat since the computer started (x86): the package counters,
    one per physical package. None where the kernel keeps none."""
    per_pkg: dict[str, int] = {}
    cores = 0
    found = False
    for d in cpu_root.glob("cpu[0-9]*"):
        t = d / "thermal_throttle"
        pkg, core = _num(t / "package_throttle_count"), _num(t / "core_throttle_count")
        if pkg is None and core is None:
            continue
        found = True
        if pkg is not None:
            key = _read(d / "topology" / "physical_package_id") or "0"
            per_pkg[key] = max(per_pkg.get(key, 0), int(pkg))
        elif core is not None:
            cores = max(cores, int(core))
    if not found:
        return None
    return sum(per_pkg.values()) if per_pkg else cores


def core_stat(text: str) -> dict[str, tuple[int, int]]:
    """{"cpu": (busy, total), "cpu0": …} jiffies from /proc/stat."""
    out = {}
    for line in text.splitlines():
        if not line.startswith("cpu"):
            continue
        name, *vals = line.split()
        try:
            v = [int(x) for x in vals]
        except ValueError:
            continue
        if len(v) < 4:
            continue
        idle = v[3] + (v[4] if len(v) > 4 else 0)
        total = sum(v[:8])
        out[name] = (total - idle, total)
    return out


def booted_at(proc: Path) -> float | None:
    """When the computer started (unix time, /proc/stat's btime: the host's, also inside a container)."""
    m = re.search(r"^btime\s+(\d+)$", _read(proc / "stat") or "", re.M)
    return float(m.group(1)) if m else None


def machine(proc: Path, sys_root: Path) -> dict:
    """{kind: pi | x86 | other, model}."""
    info = _read(proc / "cpuinfo") or ""
    m = re.search(r"^Model\s*:\s*(.+)$", info, re.M)
    if (m and "Raspberry Pi" in m.group(1)) or "rpi_volt" in hwmons(sys_root):
        return {"kind": "pi", "model": m.group(1).strip() if m else "Raspberry Pi"}
    name = re.search(r"^model name\s*:\s*(.+)$", info, re.M)
    vendor = re.search(r"^vendor_id\s*:\s*(\S+)", info, re.M)
    if (vendor and vendor.group(1) in ("GenuineIntel", "AuthenticAMD")) or platform.machine() in ("x86_64", "i686", "AMD64"):
        model = re.sub(r"\((R|TM|tm)\)|\bCPU\b|@.*$|\s\d+-Core Processor", "", name.group(1)).strip() if name else ""
        return {"kind": "x86", "model": re.sub(r"\s+", " ", model) or "x86 PC"}
    return {"kind": "other", "model": (m.group(1).strip() if m else "") or platform.machine() or "unknown"}


class Computer:
    def __init__(self, sys_root: str = "/sys", cpu_root: str | None = None, proc: str = "/proc", data_dir: str = "/data",
                 clock=time.time):
        self.sys, self.proc, self.data_dir, self.clock = Path(sys_root), Path(proc), Path(data_dir), clock
        if cpu_root is None:
            host = Path("/host-sys/cpu")
            cpu_root = str(host if host.is_dir() else self.sys / "devices" / "system" / "cpu")
        self.cpu = Path(cpu_root)
        self.machine = machine(self.proc, self.sys)
        self.started = clock()
        self.ticks = 0
        # under-voltage: None = no such alarm here
        self.uv_now: bool | None = None
        self.uv: deque[list] = deque(maxlen=200)  # [start, end or None] of each dip seen
        self.uv_total = 0
        # CPU
        self._stat: dict[str, tuple[int, int]] | None = None
        self.busy: float | None = None  # the busiest core over the last tick, 0–1
        self.cpu_busy: float | None = None  # the whole machine
        self.clock_info: dict | None = None
        self.throttle: int | None = None
        self._throttle_prev: int | None = None
        self._rises: deque[tuple[float, int]] = deque()
        self._slow_n = self._fine_n = 0
        self._last_slow: float | None = None
        self.slow_mhz: int | None = None  # the clock the last time it was slowed while busy
        self.slowed_since: float | None = None
        self.slow_low_mhz: int | None = None  # the lowest clock while slowed
        # temperature
        self.temp: dict | None = None
        self.hot: str | None = None  # None, "warning", "urgent"
        self.hot_since: float | None = None  # urgent since
        self.hot_peak: float | None = None
        # disk: capture's margin and the measured rate come from main.py (capture's settings, the database)
        self.disk: tuple[int, int] | None = None  # free, total
        self.min_free_bytes: int | None = None
        self.rate_bph: float | None = None
        self.archivable_bytes: int | None = None  # with the archive on: what could still be archived (archive.py)

    # readings ---------------------------------------------------------------------------------------------------
    def tick(self) -> None:
        """Read everything that changes quickly (about once a second)."""
        now = self.clock()
        a = undervoltage(self.sys)
        if a is not None:
            if a and not self.uv_now:
                self.uv.append([now, None])
                self.uv_total += 1
            elif not a and self.uv_now and self.uv and self.uv[-1][1] is None:
                self.uv[-1][1] = now
            self.uv_now = a
        st = core_stat(_read(self.proc / "stat") or "")
        if st and self._stat:
            frac = {k: (b - self._stat[k][0]) / (t - self._stat[k][1]) for k, (b, t) in st.items()
                    if k in self._stat and t > self._stat[k][1]}
            self.cpu_busy = frac.get("cpu")
            cores = [v for k, v in frac.items() if k != "cpu"]
            self.busy = max(cores) if cores else self.cpu_busy
        if st:
            self._stat = st
        self.clock_info = cpu_clock(self.cpu)
        self.throttle = throttle_count(self.cpu)
        self._slowed(now)
        self.temp = temperature(self.sys)
        self._heat(now)
        if self.ticks % DISK_EVERY == 0:
            self.read_disk()
        self.ticks += 1

    def read_disk(self) -> None:
        try:
            du = shutil.disk_usage(self.data_dir)
            self.disk = (du.free, du.total)
        except OSError:
            self.disk = None

    def _slowed(self, now: float) -> None:
        slowed = self.slowed_since is not None
        if self.throttle is not None:  # x86: the CPU counts it
            if self._throttle_prev is not None and self.throttle > self._throttle_prev:
                self._rises.append((now, self.throttle - self._throttle_prev))
                self._last_slow = now
            self._throttle_prev = self.throttle
            while self._rises and now - self._rises[0][0] > HOLD_S:
                self._rises.popleft()
            slowed = bool(self._rises)
        elif self.clock_info and self.busy is not None and self.clock_info["governor"] not in ("powersave", "userspace"):
            c = self.clock_info
            if self.busy >= BUSY:
                if c["mhz"] < SLOW_FRAC * c["max_mhz"]:
                    self._slow_n, self._fine_n = self._slow_n + 1, 0
                    self._last_slow, self.slow_mhz = now, c["mhz"]
                else:
                    self._slow_n, self._fine_n = 0, self._fine_n + 1
            if not slowed and self._slow_n >= SLOW_ON:
                slowed = True
            elif slowed and (self._fine_n >= SLOW_OFF or self._last_slow is None or now - self._last_slow > HOLD_S):
                slowed = False
        else:
            slowed = False
        if slowed and self.slowed_since is None:
            self.slowed_since = now
            self.slow_low_mhz = None
        elif not slowed and self.slowed_since is not None:
            self.slowed_since = None
            self._slow_n = 0
        if slowed and self.slow_mhz is not None and self.throttle is None:
            self.slow_low_mhz = min(self.slow_low_mhz or self.slow_mhz, self.slow_mhz)

    def heat_levels(self) -> tuple[float, float]:
        """(warning, urgent) °C for this computer."""
        if self.machine["kind"] == "x86":
            lim = (self.temp or {}).get("limit_c")
            return (lim - BELOW_LIMIT_C, lim) if lim else X86_HEAT
        return PI_HEAT

    def _heat(self, now: float) -> None:
        if not self.temp:
            self.hot = self.hot_since = self.hot_peak = None
            return
        c = self.temp["c"]
        warn, urgent = self.heat_levels()
        if c >= urgent or (self.hot == "urgent" and c > urgent - HEAT_HYST_C):
            level = "urgent"
        elif c >= warn or (self.hot is not None and c > warn - HEAT_HYST_C):
            level = "warning"
        else:
            level = None
        if level == "urgent":
            if self.hot != "urgent":
                self.hot_since, self.hot_peak = now, c
            self.hot_peak = max(self.hot_peak or c, c)
        else:
            self.hot_since = self.hot_peak = None
        self.hot = level

    def disk_left(self) -> dict | None:
        """{free, total, min_free, hours_left, rate_bph, measured, archivable, hours_free}: hours of detail recording left
        above the margin. With the archive on, hours_left counts what can still be archived (it would make that room
        before capture stops writing); hours_free is the free disk alone."""
        if not self.disk:
            return None
        free, total = self.disk
        rate = self.rate_bph or DETAIL_BYTES_PER_H
        hours = None if self.min_free_bytes is None else (free - self.min_free_bytes) / rate
        more = self.archivable_bytes or 0
        return {"free": free, "total": total, "min_free": self.min_free_bytes,
                "hours_left": None if hours is None else hours + more / rate, "hours_free": hours, "rate_bph": rate,
                "measured": self.rate_bph is not None, "archivable": self.archivable_bytes}

    # what to tell ----------------------------------------------------------------------------------------------
    def warnings(self) -> list[dict]:
        """The warnings that are active now, urgent first: {id, level, chip, title, detail, todo, banner, since}.
        `since` (Unix time) is part of the title where it's set ("… since 14:02")."""
        out: list[dict] = []
        pi = self.machine["kind"] == "pi"
        if self.uv_now:
            out.append({"id": "undervoltage", "level": "urgent", "chip": "Under-voltage",
                        "title": "The Pi's power is too low right now",
                        "detail": "Below 4.63 V. The Pi can freeze, lose USB devices or slow down, and a recording can be wrong.",
                        "todo": UV_TODO, "banner": "Under-voltage now.", "since": None})
        elif self.uv_total:
            last = self.uv[-1]
            out.append({"id": "undervoltage_seen", "level": "warning", "chip": "Power dropped",
                        "title": "The Pi's power dropped too low at least once",
                        "detail": f"{self.uv_total} {'time' if self.uv_total == 1 else 'times'}. It clears when the tracker restarts.",
                        "todo": UV_TODO, "banner": None, "since": self.started, "last": last[0]})
        h = self.disk_left()
        if h and h["hours_left"] is not None:
            margin = f"{h['min_free'] / 2**30:g} GB margin"
            if h["hours_free"] <= 0:
                out.append({"id": "disk_full", "level": "urgent", "chip": "Disk full",
                            "title": f"Less than the {margin} is free: capture stops writing raw data",
                            "detail": f"{h['free'] / 1e9:.1f} GB free. Recordings keep their summaries but lose the detail.",
                            "todo": DISK_TODO, "banner": "Disk margin reached.", "since": None})
            elif h["hours_left"] < DISK_WARN_H:
                left = _hours(h["hours_left"])
                out.append({"id": "disk_low", "level": "warning", "chip": f"Disk: {left} left",
                            "title": f"About {left} of detail recording left before capture stops writing raw data ({margin})",
                            "detail": f"{h['free'] / 1e9:.1f} GB free, about {h['rate_bph'] / 1e9:.2g} GB per hour of detail recording"
                                      f"{'' if h['measured'] else ' (estimated)'}"
                                      + (f"; counting the {h['archivable'] / 1e9:.1f} GB that can still be archived"
                                         if h["archivable"] else "") + ".",
                            "todo": DISK_TODO, "banner": None, "since": None})
        if self.hot and self.temp:
            c = round(self.temp["c"])
            warn, urgent = self.heat_levels()
            why = (f"From {urgent:.0f} °C the Pi slows itself down." if pi
                   else f"Its limit is {urgent:.0f} °C; near it the CPU slows itself down." if self.temp.get("limit_c")
                   else f"Above {urgent:.0f} °C most CPUs slow themselves down.")
            out.append({"id": "hot", "level": self.hot, "chip": f"Hot: {c} °C", "title": f"The CPU is at {c} °C",
                        "detail": why, "todo": HEAT_TODO, "banner": f"CPU at {c} °C." if self.hot == "urgent" else None,
                        "since": None})
        if self.slowed_since is not None:
            if self.throttle is not None:
                n = sum(r[1] for r in self._rises)
                out.append({"id": "slowed", "level": "warning", "chip": "CPU slowed",
                            "title": "The CPU slowed itself down because of heat",
                            "detail": f"It did so {n} {'time' if n == 1 else 'times'} in the last minute "
                                      f"({self.throttle} since the computer started).",
                            "todo": "Give it air, a heatsink or a fan.", "banner": None, "since": None})
            else:
                c = self.clock_info or {}
                out.append({"id": "slowed", "level": "warning", "chip": "CPU slowed",
                            "title": f"The CPU runs at {self.slow_mhz} of {c.get('max_mhz')} MHz while busy, because of heat or power",
                            "detail": "Timing and how fast the tracker keeps up can suffer.",
                            "todo": "Give it air or a heatsink; check the power warning." if pi else "Give it air or a heatsink.",
                            "banner": None, "since": None})
        return sorted(out, key=lambda w: w["level"] != "urgent")

    def marks(self) -> dict[str, dict]:
        """What a recording keeps a mark of, while it lasts: {kind: {since, reason, …}}. Disk doesn't count (capture
        marks what it couldn't write)."""
        out: dict[str, dict] = {}
        if self.uv_now and self.uv:
            out["undervoltage"] = {"since": self.uv[-1][0], "reason": "under-voltage"}
        if self.slowed_since is not None:
            if self.throttle is None and self.clock_info:
                out["slowed"] = {"since": self.slowed_since, "low_mhz": self.slow_low_mhz, "max_mhz": self.clock_info["max_mhz"],
                                 "reason": f"CPU slowed to {self.slow_low_mhz} of {self.clock_info['max_mhz']} MHz"}
            else:
                out["slowed"] = {"since": self.slowed_since, "reason": "CPU slowed by heat"}
        if self.hot == "urgent" and self.hot_since is not None:
            out["hot"] = {"since": self.hot_since, "peak_c": round(self.hot_peak or 0, 1),
                          "reason": f"CPU at {self.hot_peak:.0f} °C"}
        return out

    def report(self) -> dict:
        """Settings → Health → This computer: the readings (None: not readable here) and the warnings."""
        pi = self.machine["kind"] == "pi"
        mem = host_memory(self.proc / "meminfo")
        warn, urgent = self.heat_levels()
        power = None
        if self.uv_now is not None:
            power = {"now": self.uv_now, "dips": self.uv_total,
                     "last": ({"at": self.uv[-1][0], "s": (self.uv[-1][1] or self.clock()) - self.uv[-1][0]} if self.uv else None)}
        return {
            "machine": {**self.machine, "cores": len([k for k in (self._stat or {}) if k != "cpu"]) or None,
                        "mem_total": mem[0] if mem else None},
            "watching_since": self.started,
            "booted_at": booted_at(self.proc),  # None: not readable; a restart shows as a new value
            "power": power,  # None: no under-voltage reading on this computer (only a Raspberry Pi has one)
            "cpu": {"busy": self.cpu_busy, "busiest_core": self.busy, "clock": self.clock_info,
                    "throttle_count": self.throttle, "slowed": self.slowed_since is not None,
                    "check": "throttle_count" if self.throttle is not None else "clock" if self.clock_info else None},
            "temperature": None if not self.temp else {**self.temp, "warn_c": warn, "urgent_c": urgent, "level": self.hot},
            "memory": None if not mem else {"total": mem[0], "used": mem[1]},
            "disk": self.disk_left(),
            "warnings": self.warnings(),
            "pi": pi,
        }


class Marker:
    """Keeps a mark on the running recording for each problem while it lasts: an event of kind "computer" (data: what,
    reason, …), counted in event_counts like capture's own, closed when the problem or the recording ends."""

    def __init__(self, q_one, jsonb):
        self.q_one, self.jsonb = q_one, jsonb
        self.open: dict[str, dict] = {}  # what -> {id, sid, what, data}

    async def close_left_open(self) -> None:
        """At start: marks an earlier api left open end now (or when their recording stopped); how long they really
        lasted isn't known."""
        await self.q_one(
            """UPDATE events e SET end_ts = x.end_ts,
                      end_idx = (extract(epoch FROM x.end_ts - x.started_at) * 100000)::bigint,
                      data = e.data || '{"cut": true}'
               FROM (SELECT o.id, s.started_at, greatest(o.ts, least(now(), coalesce(s.stopped_at, now()))) AS end_ts
                     FROM events o JOIN sessions s ON s.id = o.session_id
                     WHERE o.kind = 'computer' AND o.end_ts IS NULL AND o.module IS NULL) x
               WHERE e.id = x.id RETURNING e.id""")

    async def step(self, marks: dict[str, dict], now: float) -> None:
        if not marks and not self.open:
            return
        sess = await self.q_one("SELECT id, started_at FROM sessions WHERE status = 'running'")
        for what, o in list(self.open.items()):
            if what in marks and sess is not None and sess["id"] == o["sid"]:
                o["data"] = marks[what]
                continue
            await self._close(o, now)
            del self.open[what]
        if sess is None:
            return
        for what, m in marks.items():
            if what in self.open:
                continue
            ts = max(datetime.fromtimestamp(m["since"], timezone.utc), sess["started_at"])
            idx = (ts - sess["started_at"]) // timedelta(microseconds=10)
            r = await self.q_one(
                """WITH e AS (INSERT INTO events (session_id, kind, start_idx, ts, data)
                              VALUES (%(sid)s, 'computer', %(idx)s, %(ts)s, %(data)s) RETURNING id),
                        c AS (INSERT INTO event_counts AS c (session_id, module, kind, n) VALUES (%(sid)s, '', 'computer', 1)
                              ON CONFLICT (session_id, module, kind) DO UPDATE SET n = c.n + 1)
                   SELECT id FROM e""",
                {"sid": sess["id"], "idx": idx, "ts": ts, "data": self.jsonb(_mark_data(what, m))})
            if r:
                self.open[what] = {"id": r["id"], "sid": sess["id"], "what": what, "data": m}

    async def _close(self, o: dict, now: float) -> None:
        """Ends at now, or when its recording stopped if that was earlier."""
        await self.q_one(
            """UPDATE events e SET end_ts = x.end_ts,
                      end_idx = (extract(epoch FROM x.end_ts - x.started_at) * 100000)::bigint, data = %(data)s
               FROM (SELECT o.id, s.started_at, greatest(o.ts, least(%(now)s, coalesce(s.stopped_at, %(now)s))) AS end_ts
                     FROM events o JOIN sessions s ON s.id = o.session_id WHERE o.id = %(id)s) x
               WHERE e.id = x.id RETURNING e.id""",
            {"id": o["id"], "now": datetime.fromtimestamp(now, timezone.utc),
             "data": self.jsonb(_mark_data(o["what"], o["data"]))})


def _mark_data(what: str, m: dict) -> dict:
    return {"what": what, **{k: v for k, v in m.items() if k != "since"}}


def _hours(h: float) -> str:
    return f"{h * 60:.0f} min" if h < 1 else f"{h:.0f} h" if h >= 1.5 else "1 h"
