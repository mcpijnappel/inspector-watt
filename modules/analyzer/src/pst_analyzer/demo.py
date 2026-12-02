"""A made-up board on some channels of the stream, for the simulator: sigrok's demo device gives no UART and no I2C.

ANALYZER_DEMO_UART=D7:115200 overwrites that channel of every chunk sigrok-cli sends with a UART signal (8N1) carrying a
line every second. ANALYZER_DEMO_I2C=D0:D1 does the same with an I2C bus (SDA:SCL): a switch and two sensors, read every
second. So the decoders, the check of the wires (swap the two in the settings) and the whole path to the tracker can be
tried without an analyzer or a board. Real analyzers never use it.
"""

from __future__ import annotations

import os

import numpy as np

LINE_EVERY_S = 1.0
I2C_HZ = 100_000


def uart_wave(data: bytes, rate: int, baud: int) -> np.ndarray:
    """8N1 levels (0/1, one per sample) for these bytes, back to back."""
    if not data:
        return np.empty(0, dtype=np.uint8)
    b = np.frombuffer(data, dtype=np.uint8)
    bits = np.zeros((len(b), 10), dtype=np.uint8)
    bits[:, 1:9] = (b[:, None] >> np.arange(8)) & 1
    bits[:, 9] = 1
    edges = np.round(np.arange(len(b) * 10 + 1) * rate / baud).astype(np.int64)
    return np.repeat(bits.ravel(), np.diff(edges))


class Demo:
    """One second of made-up levels after the other, written onto its channels."""

    channels: tuple[int, ...]

    def __init__(self, rate: int):
        self.rate = rate
        self.n = 0
        self._wave = np.empty(0, dtype=np.uint8)

    def second(self) -> np.ndarray:
        """The next one: a byte per sample, with only its channels in it."""
        raise NotImplementedError

    def __call__(self, chunk: bytes) -> bytes:
        while len(self._wave) < len(chunk):
            self.n += 1
            self._wave = np.concatenate([self._wave, self.second()])
        wave, self._wave = self._wave[:len(chunk)], self._wave[len(chunk):]
        mask = np.uint8(sum(1 << c for c in self.channels))
        return ((np.frombuffer(chunk, dtype=np.uint8) & ~mask) | wave).astype(np.uint8).tobytes()

    def idle_to(self, wave: np.ndarray, every_s: float) -> np.ndarray:
        rest = max(0, int(every_s * self.rate) - len(wave))
        return np.concatenate([wave, np.full(rest, sum(1 << c for c in self.channels), dtype=np.uint8)])


class DemoUart(Demo):
    def __init__(self, channel: int, baud: int, rate: int):
        super().__init__(rate)
        self.channels, self.baud = (channel,), baud

    def second(self) -> np.ndarray:
        text = f"[analyzer demo] t={self.n * LINE_EVERY_S:.1f}s tick {self.n} vbat=3.70V\r\n".encode()
        return self.idle_to(uart_wave(text, self.rate, self.baud) << self.channels[0], LINE_EVERY_S)


def i2c_wave(messages: list[list[tuple[int, bytes]]], sda: int, scl: int, rate: int, hz: int = I2C_HZ) -> np.ndarray:
    """Messages -> samples with those two channels. One: its parts (address byte with the R/W bit, data), a repeated start
    between them. Every byte is acknowledged, but the last one read."""
    out: list[tuple[int, int, float]] = [(1, 1, 50)]  # SDA, SCL, for so many half bits

    def byte(v: int, ack: bool) -> None:
        for bit in [*((v >> i) & 1 for i in range(7, -1, -1)), 0 if ack else 1]:
            out.extend([(bit, 0, 1), (bit, 1, 1), (bit, 0, 0.1)])

    for m in messages:
        for k, (addr, data) in enumerate(m):
            if k:
                out.extend([(1, 0, 1), (1, 1, 1)])
            out.extend([(0, 1, 1), (0, 0, 0.1)])  # start
            byte(addr, True)
            for j, v in enumerate(data):
                byte(v, not (addr & 1 and j == len(data) - 1))
        out.extend([(0, 0, 1), (0, 1, 1), (1, 1, 50)])  # stop, and a while before the next
    a = np.array(out)
    levels = (a[:, 0].astype(np.uint8) << sda) | (a[:, 1].astype(np.uint8) << scl)
    at = np.round(np.cumsum(a[:, 2]) * rate / (2 * hz)).astype(np.int64)
    return np.repeat(levels.astype(np.uint8), np.maximum(1, np.diff(at, prepend=0)))


class DemoI2c(Demo):
    def __init__(self, sda: int, scl: int, rate: int):
        super().__init__(rate)
        self.sda, self.scl, self.channels = sda, scl, (sda, scl)

    def second(self) -> np.ndarray:
        t = (self.n * 37) & 0xFF
        return self.idle_to(i2c_wave([
            [(0xE0, b"\x01")],  # the switch at 0x70: its port 0
            [(0x88, b"\xfd")],  # a humidity sensor at 0x44: measure
            [(0x89, bytes([0x66, t, 0x93, 0x5A, 255 - t, 0x1C]))],
            [(0xE0, b"\x00")],
            [(0x72, b"\x93"), (0x73, b"\x00")],  # a light sensor at 0x39: its status, then a channel
            [(0x72, b"\x93"), (0x73, b"\x80")],
            [(0x72, b"\x95"), (0x73, bytes([t, 0x01]))],
        ], self.sda, self.scl, self.rate), 1.0)


def _pin(text: str, what: str) -> int:
    if not (len(text) == 2 and text[0] == "D" and text[1] in "01234567"):
        raise ValueError(f"{what}: not a channel: {text!r} (D0-D7)")
    return int(text[1])


def from_env(rate: int, uart: str | None = None, i2c: str | None = None):
    """What to write onto every chunk (None: nothing): uart "D7:115200", i2c "D0:D1" (SDA:SCL)."""
    uart = os.environ.get("ANALYZER_DEMO_UART", "") if uart is None else uart
    i2c = os.environ.get("ANALYZER_DEMO_I2C", "") if i2c is None else i2c
    demos: list[Demo] = []
    if uart:
        pin, _, baud = uart.partition(":")
        demos.append(DemoUart(_pin(pin, "ANALYZER_DEMO_UART"), int(baud or 115200), rate))
    if i2c:
        sda, _, scl = i2c.partition(":")
        demos.append(DemoI2c(_pin(sda, "ANALYZER_DEMO_I2C"), _pin(scl, "ANALYZER_DEMO_I2C"), rate))

    def both(chunk: bytes) -> bytes:
        for d in demos:
            chunk = d(chunk)
        return chunk

    return both if demos else None
