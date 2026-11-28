"""Test signals: bit-banged I2C (SDA=D0, SCL=D1), SPI (CLK=D2, MOSI=D3, MISO=D4, CS=D5) and UART (8N1, any pin) as raw
samples (1 byte each)."""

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
