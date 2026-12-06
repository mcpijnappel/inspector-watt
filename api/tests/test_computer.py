"""The computer's warnings (computer.py) on fake /sys and /proc trees: a Raspberry Pi 4 and an x86 PC."""

import asyncio
from datetime import datetime, timezone
from pathlib import Path

from api.computer import (DETAIL_BYTES_PER_H, Computer, Marker, core_stat, cpu_clock, machine, temperature,
                          throttle_count, undervoltage)


def w(p: Path, text) -> None:
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(f"{text}\n")


class Tree:
    """/sys, /proc and a data dir under tmp; `busy(core_fracs)` moves /proc/stat on by one second of jiffies."""

    def __init__(self, tmp: Path, kind: str):
        self.sys, self.proc, self.data = tmp / "sys", tmp / "proc", tmp / "data"
        self.cpu = self.sys / "devices" / "system" / "cpu"
        self.data.mkdir()
        self.jiffies = [[0, 0] for _ in range(4)]  # busy, idle per core
        w(self.proc / "meminfo", "MemTotal:  4000000 kB\nMemAvailable:  2500000 kB")
        if kind == "pi":
            w(self.proc / "cpuinfo", "processor\t: 0\nBogoMIPS\t: 108.00\n\nRevision\t: c03115\nModel\t\t: Raspberry Pi 4 Model B Rev 1.5")
            self.hwmon("hwmon0", "cpu_thermal", temp1_input=59000)
            self.hwmon("hwmon1", "rpi_volt", in0_lcrit_alarm=0)
            w(self.sys / "class/thermal/thermal_zone0/type", "cpu-thermal")
            w(self.sys / "class/thermal/thermal_zone0/temp", 59000)
            self.freq(1800000, 1800000, "ondemand")
        else:
            w(self.proc / "cpuinfo", "processor\t: 0\nvendor_id\t: GenuineIntel\nmodel name\t: Intel(R) N150")
            self.hwmon("hwmon0", "acpitz", temp1_input=27800)
            self.hwmon("hwmon1", "coretemp", temp1_input=52000, temp1_label="Package id 0", temp1_max=105000,
                       temp1_crit=105000, temp2_input=50000, temp2_label="Core 0")
            for i in range(4):
                w(self.cpu / f"cpu{i}/thermal_throttle/package_throttle_count", 89)
                w(self.cpu / f"cpu{i}/thermal_throttle/core_throttle_count", 7)
                w(self.cpu / f"cpu{i}/topology/physical_package_id", 0)
            self.freq(2365599, 3600000, "powersave")
        self.stat()

    def hwmon(self, d: str, name: str, **files) -> None:
        w(self.sys / "class/hwmon" / d / "name", name)
        for k, v in files.items():
            w(self.sys / "class/hwmon" / d / k, v)

    def freq(self, cur: int, mx: int, governor: str) -> None:
        p = self.cpu / "cpufreq/policy0"
        w(p / "scaling_cur_freq", cur)
        w(p / "scaling_max_freq", mx)
        w(p / "cpuinfo_max_freq", mx)
        w(p / "scaling_governor", governor)

    def stat(self) -> None:
        tb, ti = sum(j[0] for j in self.jiffies), sum(j[1] for j in self.jiffies)
        lines = [f"cpu  {tb} 0 0 {ti} 0 0 0 0 0 0"] + [f"cpu{i} {b} 0 0 {i_} 0 0 0 0 0 0" for i, (b, i_) in enumerate(self.jiffies)]
        w(self.proc / "stat", "\n".join(lines))

    def busy(self, *fracs: float) -> None:
        for j, f in zip(self.jiffies, fracs):
            j[0] += int(100 * f)
            j[1] += 100 - int(100 * f)
        self.stat()

    def computer(self, t: list[float]) -> Computer:
        return Computer(sys_root=str(self.sys), cpu_root=str(self.cpu), proc=str(self.proc), data_dir=str(self.data),
                        clock=lambda: t[0])


def ids(c: Computer) -> list[tuple[str, str]]:
    return [(x["id"], x["level"]) for x in c.warnings()]


def run(c: Computer, t: list[float], seconds: int, each=None) -> None:
    for _ in range(seconds):
        t[0] += 1
        if each:
            each()
        c.tick()


# readings ------------------------------------------------------------------------------------------------------
def test_pi_readings(tmp_path):
    tr = Tree(tmp_path, "pi")
    assert machine(tr.proc, tr.sys) == {"kind": "pi", "model": "Raspberry Pi 4 Model B Rev 1.5"}
    assert undervoltage(tr.sys) is False
    assert temperature(tr.sys) == {"c": 59.0, "source": "CPU sensor", "limit_c": None}
    assert cpu_clock(tr.cpu) == {"mhz": 1800, "max_mhz": 1800, "hw_max_mhz": 1800, "governor": "ondemand"}
    assert throttle_count(tr.cpu) is None


def test_x86_readings(tmp_path):
    tr = Tree(tmp_path, "x86")
    assert machine(tr.proc, tr.sys) == {"kind": "x86", "model": "Intel N150"}
    assert undervoltage(tr.sys) is None  # no under-voltage reading on x86
    assert temperature(tr.sys) == {"c": 52.0, "source": "package sensor (coretemp)", "limit_c": 105.0}
    assert throttle_count(tr.cpu) == 89  # one package: its counter once, not once per CPU


def test_temperature_falls_back_to_k10temp_and_thermal_zones(tmp_path):
    s = tmp_path / "sys"
    w(s / "class/thermal/thermal_zone0/type", "acpitz")
    w(s / "class/thermal/thermal_zone0/temp", 30000)
    assert temperature(s)["source"] == "thermal zone acpitz"
    w(s / "class/thermal/thermal_zone1/type", "x86_pkg_temp")
    w(s / "class/thermal/thermal_zone1/temp", 61000)
    assert temperature(s) == {"c": 61.0, "source": "thermal zone x86_pkg_temp", "limit_c": None}
    w(s / "class/hwmon/hwmon3/name", "k10temp")
    w(s / "class/hwmon/hwmon3/temp1_input", 70000)
    w(s / "class/hwmon/hwmon3/temp1_label", "Tctl")
    assert temperature(s)["source"] == "Tctl (k10temp)"
    assert temperature(tmp_path / "nothing") is None


def test_core_stat():
    st = core_stat("cpu  10 0 5 80 5 0 0 0 0 0\ncpu0 3 0 2 40 5 0 0 0\nintr 1 2 3\n")
    assert st == {"cpu": (15, 100), "cpu0": (5, 50)}


def test_nothing_readable_says_so(tmp_path):
    t = [0.0]
    c = Computer(sys_root=str(tmp_path / "s"), cpu_root=str(tmp_path / "c"), proc=str(tmp_path / "p"),
                 data_dir=str(tmp_path / "d"), clock=lambda: t[0])
    c.tick()
    r = c.report()
    assert r["power"] is None and r["temperature"] is None and r["memory"] is None and r["disk"] is None
    assert r["cpu"]["check"] is None and r["warnings"] == []


# under-voltage -------------------------------------------------------------------------------------------------
def test_undervoltage_now_is_urgent_then_a_warning_since_start(tmp_path):
    tr, t = Tree(tmp_path, "pi"), [1000.0]
    c = tr.computer(t)
    run(c, t, 2)
    assert ids(c) == [] and c.report()["power"] == {"now": False, "dips": 0, "last": None}
    w(tr.sys / "class/hwmon/hwmon1/in0_lcrit_alarm", 1)
    run(c, t, 3)
    assert ids(c) == [("undervoltage", "urgent")]
    u = c.warnings()[0]
    assert u["banner"] == "Under-voltage now." and "5.1 V / 3 A" in u["todo"] and u["chip"] == "Under-voltage"
    assert set(c.marks()) == {"undervoltage"} and c.marks()["undervoltage"]["since"] == 1003.0
    w(tr.sys / "class/hwmon/hwmon1/in0_lcrit_alarm", 0)
    run(c, t, 1)
    assert ids(c) == [("undervoltage_seen", "warning")]
    seen = c.warnings()[0]
    assert seen["since"] == 1000.0 and seen["last"] == 1003.0 and seen["banner"] is None
    assert c.report()["power"] == {"now": False, "dips": 1, "last": {"at": 1003.0, "s": 3.0}}
    assert c.marks() == {}


# CPU slowed ----------------------------------------------------------------------------------------------------
def test_pi_slowed_only_while_busy_and_below_the_maximum(tmp_path):
    tr, t = Tree(tmp_path, "pi"), [0.0]
    c = tr.computer(t)
    c.tick()
    tr.freq(600000, 1800000, "ondemand")
    run(c, t, 10, lambda: tr.busy(0.1, 0.1, 0.1, 0.1))  # idle at 600 MHz: on purpose
    assert ids(c) == []
    tr.freq(1000000, 1800000, "ondemand")
    run(c, t, 2, lambda: tr.busy(1.0, 0.2, 0.1, 0.1))  # one busy core is enough, but not for two seconds only
    assert ids(c) == []
    run(c, t, 1, lambda: tr.busy(1.0, 0.2, 0.1, 0.1))
    assert ids(c) == [("slowed", "warning")]
    assert c.warnings()[0]["title"] == "The CPU runs at 1000 of 1800 MHz while busy, because of heat or power"
    assert c.marks()["slowed"]["reason"] == "CPU slowed to 1000 of 1800 MHz"
    tr.freq(1800000, 1800000, "ondemand")
    run(c, t, 3, lambda: tr.busy(1.0, 0.2, 0.1, 0.1))
    assert ids(c) == []


def test_pi_slowed_ignores_powersave(tmp_path):
    tr, t = Tree(tmp_path, "pi"), [0.0]
    c = tr.computer(t)
    tr.freq(600000, 1800000, "powersave")
    run(c, t, 10, lambda: tr.busy(1, 1, 1, 1))
    assert ids(c) == []


def test_x86_slowed_by_heat_from_the_throttle_count(tmp_path):
    tr, t = Tree(tmp_path, "x86"), [0.0]
    c = tr.computer(t)
    run(c, t, 5, lambda: tr.busy(1, 1, 1, 1))  # 89 since boot, but no rise while the tracker watched
    assert ids(c) == [] and c.report()["cpu"]["throttle_count"] == 89 and c.report()["cpu"]["check"] == "throttle_count"
    for i in range(4):
        w(tr.cpu / f"cpu{i}/thermal_throttle/package_throttle_count", 92)
    run(c, t, 1)
    assert ids(c) == [("slowed", "warning")]
    assert "3 times in the last minute (92 since the computer started)" in c.warnings()[0]["detail"]
    assert "slowed" in c.marks()
    run(c, t, 61)
    assert ids(c) == []


# heat ----------------------------------------------------------------------------------------------------------
def test_pi_heat_levels(tmp_path):
    tr, t = Tree(tmp_path, "pi"), [0.0]
    c = tr.computer(t)

    def temp(mc):
        w(tr.sys / "class/hwmon/hwmon0/temp1_input", mc)
        run(c, t, 1)

    temp(74000)
    assert ids(c) == []
    temp(75000)
    assert ids(c) == [("hot", "warning")] and c.marks() == {}
    temp(81000)
    h = c.warnings()[0]
    assert ids(c) == [("hot", "urgent")] and h["banner"] == "CPU at 81 °C." and h["detail"] == "From 80 °C the Pi slows itself down."
    assert c.marks()["hot"] == {"since": 3.0, "peak_c": 81.0, "reason": "CPU at 81 °C"}
    temp(79000)  # within 2 °C: still urgent (no flicker)
    assert ids(c) == [("hot", "urgent")]
    temp(77000)
    assert ids(c) == [("hot", "warning")]
    temp(72000)
    assert ids(c) == []


def test_x86_heat_follows_the_cpus_own_limit(tmp_path):
    tr, t = Tree(tmp_path, "x86"), [0.0]
    c = tr.computer(t)
    w(tr.sys / "class/hwmon/hwmon1/temp1_input", 82000)  # a Pi would be urgent; this CPU's limit is 105 °C
    run(c, t, 1)
    assert ids(c) == [] and c.report()["temperature"]["warn_c"] == 95.0
    w(tr.sys / "class/hwmon/hwmon1/temp1_input", 96000)
    run(c, t, 1)
    assert ids(c) == [("hot", "warning")]
    w(tr.sys / "class/hwmon/hwmon1/temp1_input", 105000)
    run(c, t, 1)
    assert ids(c) == [("hot", "urgent")] and "limit is 105 °C" in c.warnings()[0]["detail"]


def test_x86_heat_without_a_limit_uses_85_95(tmp_path):
    tr, t = Tree(tmp_path, "x86"), [0.0]
    for f in ("temp1_max", "temp1_crit"):
        (tr.sys / "class/hwmon/hwmon1" / f).unlink()
    c = tr.computer(t)
    run(c, t, 1)
    assert c.heat_levels() == (85.0, 95.0)


# disk ----------------------------------------------------------------------------------------------------------
def test_disk_hours_left_and_the_margin(tmp_path):
    tr, t = Tree(tmp_path, "x86"), [0.0]
    c = tr.computer(t)
    run(c, t, 1)
    c.min_free_bytes = 10 * 2**30
    c.disk = (10 * 2**30 + int(100 * DETAIL_BYTES_PER_H), 500e9)  # 100 h at the estimate
    assert ids(c) == [] and c.disk_left()["measured"] is False
    c.rate_bph = 25 * DETAIL_BYTES_PER_H  # measured: 4 h left
    assert ids(c) == [("disk_low", "warning")]
    d = c.warnings()[0]
    assert d["chip"] == "Disk: 4 h left" and "(10 GB margin)" in d["title"] and d["todo"].startswith("Delete old sessions")
    c.disk = (9 * 2**30, 500e9)
    assert ids(c) == [("disk_full", "urgent")] and c.warnings()[0]["banner"] == "Disk margin reached."
    assert c.marks() == {}  # disk doesn't go on a recording


def test_urgent_comes_first(tmp_path):
    tr, t = Tree(tmp_path, "pi"), [0.0]
    c = tr.computer(t)
    w(tr.sys / "class/hwmon/hwmon0/temp1_input", 76000)
    w(tr.sys / "class/hwmon/hwmon1/in0_lcrit_alarm", 1)
    run(c, t, 1)
    assert ids(c) == [("undervoltage", "urgent"), ("hot", "warning")]


# recording marks -----------------------------------------------------------------------------------------------
class FakeDb:
    def __init__(self):
        self.session: dict | None = None
        self.calls: list[tuple[str, dict | None]] = []
        self.next_id = 1

    async def q_one(self, sql, params=None):
        self.calls.append((" ".join(sql.split())[:40], params))
        if sql.startswith("SELECT id, started_at FROM sessions"):
            return self.session
        if "INSERT INTO events" in sql:
            self.next_id += 1
            return {"id": self.next_id - 1}
        return {"id": params["id"]} if params else None


def test_marker_opens_and_closes_a_mark_on_the_running_recording():
    db = FakeDb()
    m = Marker(db.q_one, lambda d: d)
    t0 = datetime(2026, 12, 6, 14, 0, tzinfo=timezone.utc)

    async def go():
        await m.step({}, t0.timestamp())
        assert db.calls == []  # nothing wrong: no query at all
        await m.step({"undervoltage": {"since": t0.timestamp() + 5, "reason": "under-voltage"}}, t0.timestamp() + 6)
        assert m.open == {}  # not recording: no mark
        db.session = {"id": 7, "started_at": t0.replace(minute=1)}
        await m.step({"undervoltage": {"since": t0.timestamp() + 5, "reason": "under-voltage"}}, t0.timestamp() + 70)
        ins = db.calls[-1][1]
        assert ins["sid"] == 7 and ins["idx"] == 0 and ins["ts"] == t0.replace(minute=1)  # began before it: from its start
        assert ins["data"] == {"what": "undervoltage", "reason": "under-voltage"}
        await m.step({"undervoltage": {"since": t0.timestamp() + 5, "reason": "under-voltage"}}, t0.timestamp() + 71)
        assert len([c for c in db.calls if "INSERT" in c[0]]) == 1
        await m.step({}, t0.timestamp() + 72)
        close = db.calls[-1]
        assert close[0].startswith("UPDATE events") and close[1]["id"] == 1 and m.open == {}
        # a mark ends when its recording does, and a new one starts on the next recording
        await m.step({"hot": {"since": t0.timestamp() + 80, "peak_c": 81.0, "reason": "CPU at 81 °C"}}, t0.timestamp() + 80)
        assert m.open["hot"]["sid"] == 7
        db.session = {"id": 8, "started_at": t0.replace(minute=2)}
        await m.step({"hot": {"since": t0.timestamp() + 80, "peak_c": 83.0, "reason": "CPU at 83 °C"}}, t0.timestamp() + 130)
        assert m.open["hot"]["sid"] == 8
        closed = [c for c in db.calls if c[0].startswith("UPDATE")][-1][1]
        assert closed["data"]["peak_c"] == 81.0  # the first recording keeps what it saw

    asyncio.run(go())
