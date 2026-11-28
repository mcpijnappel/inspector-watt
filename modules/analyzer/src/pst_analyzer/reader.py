"""The analyzer's UART as a serial source (`analyzer:uart0`): decoded all the time while the analyzer streams.

Wiring (`uart0_rx`, a global setting like the bus pins) says which channel; the tracker says what the stream is
for and its speed (the api's resolve_streams(), asked every few seconds: GET /api/modules/analyzer/streams):

- main / extra  its lines go to the api (POST /api/modules/analyzer/lines), which hands them to capture: the live
                log and, in a recording, the session's log with source "analyzer:uart0" (phases, resets and markers
                read it when it's the main log)
- bus           frames (up to a newline or a quiet gap) go to the api as bus events of kind "uart", like I2C / SPI
                messages: onto the Live list and into a running recording
- off           nothing is decoded or sent

Every few hundred ms it decodes what came into the ring since last time (uart.py keeps bytes and partial lines across
these chunks). A line's time is its first start bit, on this machine's clock (the stream's Timing); capture puts it
on the PPK2 timeline. When the api isn't there, what couldn't be sent waits (up to MAX_PENDING) and goes next time.
"""

from __future__ import annotations

import logging
import time

import httpx

from . import uart

log = logging.getLogger("analyzer.uart")

SOURCE = "uart0"  # its id in the module's provides; capture's source is "analyzer:uart0"
POLL_S = 0.25  # decode this often: the live log's delay
USE_EVERY_S = 2.0  # ask the api what the stream is for this often
MAX_CHUNK_S = 1.0  # decode at most this much at once (after a stall: catch up in steps)
MAX_PENDING = 5000  # lines / frames kept while the api isn't there
POST_BATCH = 1000
DEFAULT_BAUD = 115200
STORED = ("main", "extra")


def frame_event(f: uart.Frame, wall) -> dict:
    """A bus frame -> a "uart" event: text when it's printable, else hex."""
    raw = f.data
    body = raw.rstrip(b"\r\n")
    text = body.decode("ascii", "replace")
    printable = body and all(32 <= c < 127 or c == 9 for c in body)
    data = {"len": len(raw)}
    if printable:
        data.update(text=text, label=text if len(text) <= 60 else text[:59] + "…")
    else:
        hx = " ".join(f"{c:02X}" for c in raw)
        data.update(hex=hx, label=f"UART {len(raw)} B: " + (hx if len(hx) <= 40 else hx[:39] + "…"))
    return {"kind": "uart", "t": wall(f.start), "end_t": wall(f.end), "data": data}


class UartReader:
    def __init__(self, analyzer, get=None, post=None):
        self.a = analyzer
        self.get = get or httpx.get
        self.post = post or httpx.post
        self.poll_s = POLL_S
        self.stream: dict = {"use": "off"}  # what the api last said: {use, baud?}
        self.asked_at: float | None = None
        self.error: str | None = None
        self.decoder: uart.Decoder | None = None
        self.framer: uart.Framer | None = None
        self._key = None  # what the decoder was made for (streamer, pin, speed, use)
        self._pending: list[dict] = []  # lines (main/extra) or events (bus) not sent yet
        self._pending_use: str | None = None
        self.counts = {"lines": 0, "frames": 0, "dropped": 0}
        self.last_t: float | None = None  # unix time of the newest line or frame

    # what the tracker says ----------------------------------------------------------------------------------
    @property
    def pin(self) -> str:
        return self.a.values.get("uart0_rx", "off")

    @property
    def use(self) -> str:
        return self.stream.get("use", "off")

    @property
    def baud(self) -> int:
        return int(self.stream.get("baud") or DEFAULT_BAUD)

    def ask(self, now: float | None = None) -> None:
        now = time.monotonic() if now is None else now
        if self.asked_at is not None and now - self.asked_at < USE_EVERY_S:
            return
        self.asked_at = now
        try:
            r = self.get(f"{self.a.api_url}/api/modules/analyzer/streams", timeout=5)
            r.raise_for_status()
            self.stream = dict(r.json().get(SOURCE) or {"use": "off"})
        except (httpx.HTTPError, ValueError, AttributeError) as e:
            log.debug("stream use not known yet: %s", e)  # keep the last answer

    # decoding -----------------------------------------------------------------------------------------------
    def _stop(self) -> None:
        self.decoder = self.framer = self._key = None

    def step(self) -> None:
        self.ask()
        self._send()
        s = self.a.streamer
        if self.pin == "off" or self.use == "off" or not self.a.values.get("enabled", True) or s is None or not s.running:
            self._stop()
            self.error = None
            return
        key = (id(s), getattr(s, "restarts", 0), s.rate, self.pin, self.baud, self.use)
        if key != self._key:
            try:
                self.decoder = uart.Decoder(s.rate, self.baud, int(self.pin[1:]))
            except uart.UartError as e:
                self._stop()
                self.error = str(e)
                return
            self.framer = uart.Framer.for_bus(s.rate, self.baud) if self.use == "bus" else uart.Framer.for_log(s.rate)
            self.decoder.reset(s.ring.end)  # from now on (a new stream or speed: what came before isn't ours)
            self._key, self.error = key, None
            log.info("UART on %s at %d baud: %s", self.pin, self.baud, self.use)
        d, fr = self.decoder, self.framer
        end = s.ring.end
        chunk = int(MAX_CHUNK_S * s.rate)
        while d.end < end:
            first, data = s.ring.read(d.end, min(end, d.end + chunk))
            if not data:
                break
            if first > d.end:
                fr.clear()  # the ring overran us: a partial line before the gap is gone
            self._queue(fr.feed(d.feed(first, data), d.pos), s)
        self._send()

    def _queue(self, frames: list[uart.Frame], s) -> None:
        if not frames:
            return
        wall = s.timing.wall
        if self.use == "bus":
            items = [frame_event(f, wall) for f in frames]
        else:
            items = [{"t": wall(f.start), "text": uart.line_text(f.data)} for f in frames]
        items = [i for i in items if i["t"] is not None]
        if self._pending_use != self.use:
            self._pending = []  # what was left for another use isn't wanted now
            self._pending_use = self.use
        self._pending.extend(items)
        if len(self._pending) > MAX_PENDING:
            self.counts["dropped"] += len(self._pending) - MAX_PENDING
            self._pending = self._pending[-MAX_PENDING:]
        if items:
            self.last_t = items[-1]["t"]

    def _send(self) -> None:
        while self._pending:
            batch = self._pending[:POST_BATCH]
            if self._pending_use == "bus":
                if self.a.post_events(batch, live=True, record=True) is None:
                    return
                self.counts["frames"] += len(batch)
            else:
                try:
                    r = self.post(f"{self.a.api_url}/api/modules/analyzer/lines",
                                  json={"source": SOURCE, "lines": batch}, timeout=10)
                    r.raise_for_status()
                except httpx.HTTPError as e:
                    log.warning("UART lines not delivered: %s", e)
                    return
                self.counts["lines"] += len(batch)
            del self._pending[:len(batch)]

    # what it tells the tracker ------------------------------------------------------------------------------
    def brief(self) -> str:
        if self.pin == "off":
            return ""
        if self.error:
            return f"UART on {self.pin}: {self.error}"
        if self.use == "off":
            return f"UART on {self.pin}: not used"
        return f"UART on {self.pin} at {self.baud} baud ({self.use})"

    def status(self) -> dict:
        d = self.decoder
        return {"pin": self.pin, "use": self.use, "baud": self.baud, "running": d is not None, "error": self.error,
                "pending": len(self._pending), "last_t": self.last_t, **self.counts,
                **(d.counts if d else {})}
