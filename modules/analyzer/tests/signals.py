"""Test signals: bit-banged I2C (SDA=D0, SCL=D1), SPI (CLK=D2, MOSI=D3, MISO=D4, CS=D5) and UART (8N1, any pin) as raw
samples (1 byte each)."""

import numpy as np


def i2c(frames, half=5, idle=50):
    sda, scl, out = 1, 1, []
    def emit(n=half):
        out.extend([sda | (scl << 1)] * n)
    emit(idle)
    for addr, rw, data, nack_last in frames:
        sda = 0; emit(); scl = 0; emit()                     # start
        def byte(b, ack):
            nonlocal sda, scl
            for i in range(7, -1, -1):
                sda = (b >> i) & 1; emit(); scl = 1; emit(); scl = 0; emit()
            sda = 0 if ack else 1; emit(); scl = 1; emit(); scl = 0; emit()
        byte((addr << 1) | rw, True)
        for j, d in enumerate(data):
            byte(d, not (nack_last and j == len(data) - 1))
        sda = 0; emit(); scl = 1; emit(); sda = 1; emit(idle)  # stop
    return bytes(out)

def spi(transfers, half=5, idle=50):
    out = []
    clk, mosi, miso, cs = 0, 0, 0, 1
    def emit(n=half):
        out.extend([(clk << 2) | (mosi << 3) | (miso << 4) | (cs << 5)] * n)
    emit(idle)
    for tx, rx in transfers:
        cs = 0; emit()
        for a, b in zip(tx, rx):
            for i in range(7, -1, -1):
                mosi, miso = (a >> i) & 1, (b >> i) & 1; emit(); clk = 1; emit(); clk = 0
        emit(); cs = 1; emit(idle)
    return bytes(out)

def uart(data, rate, baud, pin=6, idle=200, gaps=None, rest=0xFF):
    """8N1 bytes on `pin`, idle high. Bit edges sit at round(k * rate / baud) from each start bit, like a real UART
    whose clock isn't a whole number of samples. gaps: {byte index: extra idle samples before it}. rest: the other
    pins' levels (they mustn't matter)."""
    w = rate / baud
    out = []
    def emit(level, n):
        out.extend([(rest & ~(1 << pin)) | (level << pin)] * n)
    emit(1, idle)
    for i, b in enumerate(data):
        if gaps and i in gaps:
            emit(1, gaps[i])
        levels = [0] + [(b >> j) & 1 for j in range(8)] + [1]
        for k, level in enumerate(levels):
            emit(level, round((k + 1) * w) - round(k * w))
    emit(1, idle)
    return bytes(out)


class Bus:
    """A made-up I2C bus with everything a real one does: several speeds, jitter, clock stretching, repeated starts. SDA on
    D0, SCL on D1; samples() gives what the analyzer would send."""

    def __init__(self, rate=4_000_000, hz=100_000, seed=0, stretch=0.0):
        self.half, self.rate, self.stretch = rate / hz / 2, rate, stretch
        self.rng = np.random.default_rng(seed)
        self.out, self.sda, self.scl = [], 1, 1

    def emit(self, n):
        self.out.append((self.sda | self.scl << 1, max(1, round(n + self.rng.uniform(-0.4, 0.4)))))

    def idle(self, seconds, level=3):
        self.out.append((level, max(1, round(seconds * self.rate))))

    def start(self):
        self.sda = 0
        self.emit(self.half)
        self.scl = 0

    def restart(self):
        self.emit(self.half * 0.1)
        self.sda = 1
        self.emit(self.half)
        self.scl = 1
        self.emit(self.half)
        self.start()

    def stop(self):
        self.emit(self.half * 0.1)
        self.sda = 0
        self.emit(self.half)
        self.scl = 1
        self.emit(self.half)
        self.sda = 1
        self.emit(self.half * 4)

    def byte(self, v, ack=True):
        for bit in [*((v >> i) & 1 for i in range(7, -1, -1)), int(not ack)]:
            self.emit(self.half * 0.1)
            self.sda = bit
            self.emit(self.half * 0.9)
            self.scl = 1
            self.emit(self.half)
            self.scl = 0
        if self.stretch and self.rng.random() < self.stretch:
            self.emit(self.half * self.rng.uniform(5, 100))

    def msg(self, addr, w=None, r=None, nack=False):
        self.start()
        if w is not None:
            self.byte(addr << 1, not nack)
            for d in w:
                self.byte(d)
            if r is not None:
                self.restart()
        if r is not None:
            self.byte(addr << 1 | 1)
            for j, d in enumerate(r):
                self.byte(d, j < len(r) - 1)
        self.stop()

    def board(self, n, gap=1e-3):
        """What a board of sensors behind a switch sends."""
        r = self.rng
        for k in r.integers(0, 6, n):
            if k == 0:
                self.msg(0x70, [1 << int(r.integers(0, 8))])
            elif k == 1:
                self.msg(0x44, [0xFD])
            elif k == 2:
                self.msg(0x44, None, [int(v) for v in r.integers(0, 256, 6)])
            elif k == 3:
                self.msg(0x10, [int(r.integers(0, 8))], [int(v) for v in r.integers(0, 256, 2)])
            elif k == 4:
                self.msg(0x39, [0x93], [0])
            else:
                self.msg(int(r.integers(8, 120)), [], nack=True)
            self.idle(gap)
        return self

    def samples(self):
        a = np.array(self.out)
        return np.repeat(a[:, 0].astype(np.uint8), a[:, 1])
