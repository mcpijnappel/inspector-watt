from api.resets import classify, find_resets, group, said, summary

SLEEP = "rst:0x5 (SLEEP_WAKEUP),boot:0x7e (SPI_FAST_FLASH_BOOT)"
POWERON = "rst:0x1 (POWERON),boot:0x7e (SPI_FAST_FLASH_BOOT)"


def test_classify():
    assert classify(SLEEP) is None
    assert classify("[I] nothing to see") is None
    assert classify(POWERON)[0] == "power_on"
    assert classify("rst:0xf (BROWN_OUT_RST),boot:0x7e")[0] == "brownout"
    assert classify("rst:0x7 (TG0WDT_HPSYS),boot:0x7e")[0] == "watchdog"
    assert classify("rst:0xc (SW_CPU),boot:0x7e")[:2] == ("software", "0xc")
    assert classify("rst:0x15 (USB_UART_HPSYS),boot:0x7e") == ("other", "0x15", "USB_UART_HPSYS")


def test_tracker_power_on_is_not_flagged():
    lines = [(0.05, POWERON), (60.0, SLEEP), (893.85, POWERON), (2000.0, "[I] Going to deep sleep"), (2001.0, POWERON)]
    # the tracker switched the DUT on at 0 and 893.83 (session start, restore after a gap); 2001 is a supply drop
    rs = find_resets(lines, [0.0, 893.83])
    assert [(r["t"], r["kind"], r["label"]) for r in rs] == [(2001.0, "power_lost", "power lost")]
    assert rs[0]["explanation"] == "[I] Going to deep sleep"


def test_crash_and_explanation():
    lines = [
        (10.0, "[I] Polling"), (11.0, "Guru Meditation Error: Core  0 panic'ed (Load access fault)"),
        (11.1, "Backtrace: 0x4200 0x4201"), (11.5, "rst:0xc (SW_CPU),boot:0x7e"),
        (30.0, "[I] FW Update: Verified and applied successfully. Rebooting..."), (30.4, "rst:0xc (SW_CPU),boot:0x7e"),
        (50.0, "[I] old line"), (75.0, "rst:0x7 (TG1WDT_HPSYS),boot:0x7e"),  # nothing in the 10 s before
    ]
    rs = find_resets(lines, [])
    assert [r["kind"] for r in rs] == ["crash", "software", "watchdog"]
    assert rs[0]["panic"].startswith("Guru Meditation") and rs[0]["explanation"].startswith("Backtrace")
    assert rs[1]["explanation"].endswith("Rebooting...") and rs[1]["panic"] is None
    assert rs[2]["explanation"] is None


def test_group_by_kind_and_cause():
    rs = [{"t": t, "kind": k, "label": k, "chip": "X", "explanation": e, "panic": None} for t, k, e in [
        (1, "watchdog", "[I] tick 12"), (5, "watchdog", "[I] other"), (9, "brownout", None),
        (12, "software", "FW Update: Rebooting..."), (20, "software", "Factory reset 404"), (30, "software", "FW Update: Rebooting...")]]
    g = group(rs)
    # watchdogs together whatever came before; software resets by their reason line
    assert [(x["kind"], x["count"], x["first_t"]) for x in g] == [
        ("watchdog", 2, 1), ("software", 2, 12), ("brownout", 1, 9), ("software", 1, 20)]
    assert g[0]["times"] == [1, 5] and g[1]["times"] == [12, 30]
    assert summary(rs)["count"] == 6


def test_explanation_stops_at_the_previous_reset():
    lines = [(1.0, "Guru Meditation Error: Core 0 panic'ed"), (1.5, "rst:0xc (SW_CPU),boot:0x7e"),
             (5.0, "FW Update: Verified and applied successfully. Rebooting..."), (5.3, "rst:0xc (SW_CPU),boot:0x7e"),
             (8.0, "rst:0x5 (SLEEP_WAKEUP),boot:0x7e"), (9.0, "rst:0x7 (TG1WDT_HPSYS),boot:0x7e")]
    rs = find_resets(lines, [])
    assert [r["kind"] for r in rs] == ["crash", "software", "watchdog"]  # the panic belongs to the first only
    assert rs[2]["explanation"] is None  # nothing since the deep-sleep wake before it


def test_resets_during_a_flash_are_expected():
    lines = [(10.0, "rst:0x15 (USB_UART_HPSYS),boot:0x0 (DOWNLOAD(USB/UART0))"),
             (14.0, "rst:0x15 (USB_UART_HPSYS),boot:0x7e (SPI_FAST_FLASH_BOOT)"),
             (30.0, "rst:0xc (SW_CPU),boot:0x7e (SPI_FAST_FLASH_BOOT)")]
    rs = find_resets(lines, [], [(9.5, 12.0)])
    assert [r["t"] for r in rs] == [30.0]  # the boot 2 s after the flash is the new firmware


# What an ESP32-C6 prints itself around a reset (the numbers made up)
BEFORE = ["ESP-ROM:esp32c6-20220919", "Build:Sep 19 2022"]
AFTER = ["Saved PC:0x4001975a", "SPIWP:0xee", "mode:DIO, clock div:2", "load:0x40875720,len:0x1260", "load:0x4086c110,len:0xdc4",
         "load:0x4086e610,len:0x3018", "entry 0x4086c110"]
SW = "rst:0xc (SW_CPU),boot:0x7e (SPI_FAST_FLASH_BOOT)"


def boots(*parts: list[str]) -> list[tuple[float, str]]:
    """Starts after each other, 1 s apart: what the firmware logged, then the chip's lines and a reset."""
    out, t = [], 3.0
    for said_ in parts:
        for k, x in enumerate([*said_, *BEFORE, SW, *AFTER]):
            out.append((round(t + k * 0.01, 3), x))
        t += 1.0
    return out


def test_the_chips_own_lines_are_never_the_explanation():
    rs = find_resets(boots(["[I] WiFi 6 (802.11ax) enabled."], [], ["[I] Connected", ""]), [])
    # the second restarted before its firmware logged anything: only the chip's lines are in between
    assert [r["explanation"] for r in rs] == ["[I] WiFi 6 (802.11ax) enabled.", None, "[I] Connected"]
    assert [(g["count"], g["explanation"]) for g in group(rs)] == [(1, "[I] WiFi 6 (802.11ax) enabled."), (1, None), (1, "[I] Connected")]
    # the first ESP32 and newer chips say it a little differently
    for x in (*BEFORE, *AFTER, "ets Jul 29 2019 12:21:46", "configsip: 0, SPIWP:0xee", "SPI mode:DIO, clock div:1", "Core0 Saved PC:0x4fc00b9a",
              "clk_drv:0x00,q_drv:0x00,d_drv:0x00,cs0_drv:0x00,hd_drv:0x00,wp_drv:0x00", "load:0x3fff0030,len:1344", "\x00\ufffdESP-ROM:esp32s3-20210327\r"):
        assert said(x) == "", x
    # the firmware's own stay, also cut off in front of the chip's, and when they only look like them
    assert said("Rebooting...ESP-ROM:esp32c6-20220919") == "Rebooting..."
    for x in ("mode: sleep", "load: 12 mA", "entry 0x12 not found", "Build:dev", "[I] Saved PC settings", "invalid header: 0xffffffff"):
        assert said(x) == x


def test_a_panic_is_still_found_between_the_chips_lines():
    rs = find_resets(boots(["Guru Meditation Error: Core  0 panic'ed (Load access fault)", "Backtrace: 0x4200 0x4201"]), [])
    assert (rs[0]["kind"], rs[0]["explanation"]) == ("crash", "Backtrace: 0x4200 0x4201")


def test_a_groups_line_holds_for_all_of_them():
    rs = find_resets(boots(["[W] WiFi 6: try 3 of 5"], ["[W] WiFi 6: try 4 of 5"], ["[W] WiFi 6: try 12 of 5"], ["Rebooting"]), [])
    assert [(g["count"], g["explanation"]) for g in group(rs)] == [(3, "[W] WiFi 6: try # of 5"), (1, "Rebooting")]
    assert rs[0]["explanation"] == "[W] WiFi 6: try 3 of 5"  # each keeps its own
