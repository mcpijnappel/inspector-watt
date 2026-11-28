"""A made-up board log on one channel of the stream, for the simulator: sigrok's demo device gives no UART.

ANALYZER_DEMO_UART=D7:115200 overwrites that channel of every chunk sigrok-cli sends with a UART signal (8N1)
carrying a line every second, so the UART decoder, its lines and the whole path to the tracker can be tried
without an analyzer or a board. Real analyzers never use it.
"""

from __future__ import annotations

import os

import numpy as np

LINE_EVERY_S = 1.0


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


class DemoUart:
    def __init__(self, channel: int, baud: int, rate: int):
        self.channel, self.baud, self.rate = channel, baud, rate
        self.n = 0
        self._wave = np.empty(0, dtype=np.uint8)

    def _next_line(self) -> np.ndarray:
        self.n += 1
        text = f"[analyzer demo] t={self.n * LINE_EVERY_S:.1f}s tick {self.n} vbat=3.70V\r\n".encode()
        w = uart_wave(text, self.rate, self.baud)
        idle = max(0, int(LINE_EVERY_S * self.rate) - len(w))
        return np.concatenate([w, np.ones(idle, dtype=np.uint8)])

    def __call__(self, chunk: bytes) -> bytes:
        while len(self._wave) < len(chunk):
            self._wave = np.concatenate([self._wave, self._next_line()])
        wave, self._wave = self._wave[:len(chunk)], self._wave[len(chunk):]
        mask = np.uint8(1 << self.channel)
        s = np.frombuffer(chunk, dtype=np.uint8)
        return ((s & ~mask) | (wave << self.channel)).astype(np.uint8).tobytes()


def from_env(rate: int, value: str | None = None) -> DemoUart | None:
    """"D7:115200" -> a DemoUart on D7 at 115200 baud (None: not set)."""
    value = os.environ.get("ANALYZER_DEMO_UART", "") if value is None else value
    if not value:
        return None
    pin, _, baud = value.partition(":")
    if not (len(pin) == 2 and pin[0] == "D" and pin[1] in "01234567"):
        raise ValueError(f"ANALYZER_DEMO_UART: not a channel: {pin!r} (D0-D7)")
    return DemoUart(int(pin[1]), int(baud or 115200), rate)
