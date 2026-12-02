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
on the timeline. When the api isn't there, what couldn't be sent waits (up to MAX_PENDING) and goes next time. Lines are
numbered per run of the module, so capture doesn't add them twice when only its answer got lost.

Lines that are lost are said so (a log, not a bus: that has bus_window): the stream stopped (the analyzer dropped off
USB), decoding fell behind the ring, too many were waiting. That is a gap among the lines, from where it was decoded
up to to where it goes on; while it lasts, `away`. Not when it's switched off, unwired or given another use or speed.
The module can't say so when it's the one that was away: every few seconds it says how far it has read (`reading`), so
capture knows what a restart of it missed.
"""

from __future__ import annotations

import logging
import time
import uuid

import httpx

from . import uart
from .check import TextCheck
from .decode import channel

log = logging.getLogger("analyzer.uart")

SOURCE = "uart0"  # its id in the module's provides; capture's source is "analyzer:uart0"
POLL_S = 0.25  # decode this often: the live log's delay
USE_EVERY_S = 2.0  # ask the api what the stream is for this often
MAX_CHUNK_S = 1.0  # decode at most this much at once (after a stall: catch up in steps)
BEAT_S = 2.0  # say how far it has read at least this often (a log)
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
        self.text = TextCheck()  # is it readable (a log)?
        self.clock = time.monotonic
        self._pending: list[dict] = []  # lines (main/extra) or events (bus) not sent yet
        self._pending_use: str | None = None
        self.counts = {"lines": 0, "frames": 0, "dropped": 0}
        self.last_t: float | None = None  # unix time of the newest line or frame
        self.run = uuid.uuid4().hex  # this run of the module, and the number of the first line that's waiting
        self._first = 0
        self.upto: float | None = None  # decoded up to this unix time (None: it wasn't being read before)
        self._away: dict | None = None  # {since, reason} while the stream is away
        self._told: dict | None = None  # and what capture was told
        self._since: float | None = None  # it's being read since this unix time (None: not read, on purpose)
        self._beat: float | None = None  # when capture was told last how far it's read (None: that it isn't)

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
        self.text.clear()

    def step(self) -> None:
        self.ask()
        self._send()
        s = self.a.streamer
        if self.pin == "off" or self.use == "off" or not self.a.values.get("enabled", True):
            self._stop()
            self.error = self.upto = self._away = self._since = None
            self._send()
            return
        wiring = (self.pin, self.baud, self.use)
        if self._key is not None and wiring != self._wiring:
            self._stop()
            self.upto = self._away = self._since = None  # another use, on purpose
        if s is None or not s.running:
            if self._key is not None:
                self._queue(self.framer.cut(), self._timing)
            self._stop()
            self.error = None
            if self.upto is not None and self._away is None and self.use in STORED:
                why = s.error if s is not None else self.a.error
                self._away = {"since": self.upto, "reason": ("the analyzer stopped streaming" + (f" ({why})" if why else ""))[:300]}
                self._send()
            return
        key = (id(s), getattr(s, "restarts", 0), s.rate, self.pin, self.baud, self.use)
        if key != self._key:
            if self._key is not None:  # it was streaming again before we looked: the rest of the old run is gone
                self._queue(self.framer.cut(), self._timing)
            try:
                self.decoder = uart.Decoder(s.rate, self.baud, int(self.pin[1:]))
            except uart.UartError as e:
                self._stop()
                self.error = str(e)
                self.upto = self._away = self._since = None  # it can't be read at this speed: nothing of it is lost
                return
            self.text.clear()
            self.framer = uart.Framer.for_bus(s.rate, self.baud) if self.use == "bus" else uart.Framer.for_log(s.rate)
            # a new use or speed: from now on (what came before isn't ours). The stream is back: all of it.
            self.decoder.reset(s.ring.end if self.upto is None else s.ring.start)
            self._key, self.error, self._wiring, self._timing = key, None, wiring, s.timing
            self._lost(s.timing.wall(self.decoder.end), (self._away or {}).get("reason") or "the analyzer's stream was interrupted")
            self._away = None
            if self._since is None:
                self._since = self.upto
            log.info("UART on %s at %d baud: %s", self.pin, self.baud, self.use)
        d, fr = self.decoder, self.framer
        end = s.ring.end
        chunk = int(MAX_CHUNK_S * s.rate)
        while d.end < end:
            first, data = s.ring.read(d.end, min(end, d.end + chunk))
            if not data:
                break
            if first > d.end:
                self._queue(fr.cut(), s.timing)  # the ring overran us: the rest of that line is gone
                self._lost(s.timing.wall(first), "decoding the analyzer's UART fell behind")
            broken = d.counts["framing"]
            got = d.feed(first, data)
            self.text.feed(bytes(b.value for b in got), d.counts["framing"] - broken, self.clock())
            self._queue(fr.feed(got, d.pos), s.timing)
            # an unfinished line waits for the next chunk: up to its first byte everything is here
            self.upto = s.timing.wall(fr.start if fr.pending else d.pos)
        self._send()

    def _lost(self, until: float | None, why: str) -> None:
        """What came from where it was decoded up to until `until` (unix times) is lost: a gap among the lines."""
        since, self.upto = self.upto, until
        if since is not None and until is not None and until > since and self.use in STORED:
            log.warning("UART: %.2f s lost: %s", until - since, why)
            self._add([{"t": since, "end_t": until, "gap": why}])

    def _queue(self, frames: list[uart.Frame], timing) -> None:
        if not frames:
            return
        wall = timing.wall
        self.upto = wall(frames[-1].end)
        if self.use == "bus":
            items = [frame_event(f, wall) for f in frames]
        else:
            items = [{"t": wall(f.start), "text": uart.line_text(f.data)} for f in frames]
        self._add([i for i in items if i["t"] is not None])

    def _add(self, items: list[dict]) -> None:
        if self._pending_use != self.use:
            self._first += len(self._pending)
            self._pending = []  # what was left for another use isn't wanted now
            self._pending_use = self.use
        self._pending.extend(items)
        if len(self._pending) > MAX_PENDING:
            n = len(self._pending) - MAX_PENDING + 1
            gone, self._pending = self._pending[:n], self._pending[n:]
            self.counts["dropped"] += n - bool(gone[0].get("gap"))
            self._first += n - 1
            # (a gap they begin with goes on: it's one stretch)
            self._pending.insert(0, {"t": gone[0]["t"], "end_t": self._pending[0]["t"],
                                     "gap": "the tracker couldn't be reached for too long"})
        if items:
            self.last_t = items[-1]["t"]

    def _due(self) -> bool:
        """Something to tell besides lines: it's away or back, how far it has read, or that it isn't read any more."""
        if self._since is None:
            return self._beat is not None
        return self.use in STORED and (self._away != self._told or self._beat is None or time.monotonic() - self._beat >= BEAT_S)

    def _send(self) -> None:
        while self._pending or self._due():
            batch, away = self._pending[:POST_BATCH], self._away
            since, all_of_it = self._since, len(batch) == len(self._pending)
            if self._pending_use == "bus" and batch:
                if self.a.post_events(batch, live=True, record=True) is None:
                    return
                self.counts["frames"] += len(batch)
            else:
                try:
                    r = self.post(f"{self.a.api_url}/api/modules/analyzer/lines",
                                  json={"source": SOURCE, "lines": batch, "run": self.run, "first": self._first,
                                        "away": away, "reading": None if since is None else
                                        {"since": since, "upto": self.upto if all_of_it else None}}, timeout=10)
                    r.raise_for_status()
                    self._told, self._beat = away, None if since is None else time.monotonic()
                except httpx.HTTPError as e:
                    log.warning("UART lines not delivered: %s", e)
                    return
                self.counts["lines"] += sum("gap" not in i for i in batch)
            del self._pending[:len(batch)]
            self._first += len(batch)

    # what it tells the tracker ------------------------------------------------------------------------------
    def brief(self) -> str:
        if self.pin == "off":
            return ""
        if self.error:
            return f"UART on {channel(self.pin)}: {self.error}"
        if self.use == "off":
            return f"UART on {channel(self.pin)}: not used"
        return f"UART on {channel(self.pin)} at {self.baud} baud ({self.use})"

    def status(self) -> dict:
        d = self.decoder
        return {"pin": self.pin, "use": self.use, "baud": self.baud, "running": d is not None, "error": self.error,
                "pending": len(self._pending), "last_t": self.last_t, **self.counts,
                **(d.counts if d else {})}
