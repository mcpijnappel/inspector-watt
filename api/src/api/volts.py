"""Voltage facts shared by the sensor library (chips) and the controller library (MCUs, boards), for the voltage
checks (#102). All in millivolts.

- A chip's `voltage`: the range its supply (VDD) runs on, an I/O supply (VDDIO) when it has its own, the most its bus
  pins take (`pins_max`) and the lowest voltage they read as high (`high_from`). Both pin limits are measured against
  the I/O supply when there is one, else against the supply.
- A power part's `converter` (LDO, buck, boost, buck-boost): its input range, its fixed output versions and/or the
  range of an adjustable one, its dropout and current.
- A level shifter's `shifter`: the range of its A side and its B side.
- An MCU's `io`: the same pin limits for its GPIOs. A board's `rails`: the voltages it puts out, like a XIAO's 3V3 pin.

Each carries a `source` (where in the datasheet or on the maker's page). Values a datasheet doesn't give are left out.
"""

from __future__ import annotations

from typing import Annotated, Literal

from pydantic import BaseModel, Field, model_validator

MV = Annotated[int, Field(ge=100, le=60000)]
SOURCE = Annotated[str, Field(max_length=300)]


class Range(BaseModel):
    min_mv: MV
    max_mv: MV

    @model_validator(mode="after")
    def _order(self):
        if self.min_mv > self.max_mv:
            raise ValueError("the lowest voltage is above the highest")
        return self


class PinsMax(BaseModel):
    """The most a pin takes (the datasheet's absolute maximum): its supply plus `mv` ("VDD + 0.3 V", never above
    `cap_mv` when the datasheet caps it), or a fixed voltage (`mv`; 5 V tolerant pins and up). On a chip with an I/O
    supply the margin is over the I/O supply, unless `of_supply` (MPU-6050, ICM-20948: "VDD + 0.5 V")."""
    kind: Literal["supply_plus", "fixed"]
    mv: Annotated[int, Field(ge=0, le=60000)]
    cap_mv: MV | None = None
    of_supply: bool = False

    @model_validator(mode="after")
    def _fit(self):
        if self.kind == "fixed" and (self.mv < 100 or self.cap_mv is not None or self.of_supply):
            raise ValueError("a fixed pin limit is one voltage (mv, at least 100), without a cap")
        if self.kind == "supply_plus" and self.mv > 5000:  # STM32 5 V tolerant pins: VDD + 4.0 V
            raise ValueError("supply_plus is what the datasheet adds to the supply, e.g. 300 for VDD + 0.3 V")
        return self

    def at(self, supply_mv: int) -> int:
        """The limit for a pin whose (I/O) supply is supply_mv."""
        if self.kind == "fixed":
            return self.mv
        v = supply_mv + self.mv
        return min(v, self.cap_mv) if self.cap_mv else v


class HighFrom(BaseModel):
    """The lowest voltage a pin reads as high (the datasheet's VIH min): a share of its supply ("0.7 × VDD") or a
    fixed voltage."""
    kind: Literal["ratio", "fixed"]
    ratio: Annotated[float, Field(gt=0, le=1)] | None = None
    mv: MV | None = None

    @model_validator(mode="after")
    def _fit(self):
        if self.kind == "ratio" and (self.ratio is None or self.mv is not None):
            raise ValueError("a high level as a share of the supply needs ratio (e.g. 0.7) and no mv")
        if self.kind == "fixed" and (self.mv is None or self.ratio is not None):
            raise ValueError("a fixed high level needs mv and no ratio")
        return self

    def at(self, supply_mv: int) -> int:
        return self.mv if self.kind == "fixed" else round(self.ratio * supply_mv)  # type: ignore[operator]


class ChipVoltage(BaseModel):
    supply: Range
    io_supply: Range | None = None  # VDDIO / VLOGIC, only when the chip has its own I/O supply pin
    io_over_supply_mv: Annotated[int, Field(ge=0, le=2000)] | None = None  # the I/O supply at most supply + this ("Vdd + 0.1 V")
    pins_max: PinsMax | None = None
    high_from: HighFrom | None = None
    source: SOURCE = ""
    notes: str = Field("", max_length=400)

    @model_validator(mode="after")
    def _io(self):
        if self.io_over_supply_mv is not None and self.io_supply is None:
            raise ValueError("io_over_supply_mv is for a chip with its own I/O supply")
        return self


CONVERTER_KINDS = ("ldo", "buck", "boost", "buck_boost")


class Converter(BaseModel):
    kind: Literal[CONVERTER_KINDS]  # type: ignore[valid-type]
    input: Range
    outputs_mv: list[MV] = Field(default_factory=list, max_length=24)  # the fixed versions the datasheet lists
    adjustable: Range | None = None  # the output range of an adjustable version (set by resistors)
    dropout_mv: Annotated[int, Field(ge=0, le=5000)] | None = None  # at the rated current (notes say typ or max)
    max_ma: Annotated[int, Field(ge=1, le=100000)] | None = None
    source: SOURCE = ""

    @model_validator(mode="after")
    def _outputs(self):
        if not self.outputs_mv and self.adjustable is None:
            raise ValueError("a converter needs its fixed output voltages, an adjustable range, or both")
        self.outputs_mv = sorted(set(self.outputs_mv))
        return self


class Shifter(BaseModel):
    a: Range  # VREF1 / VCCA
    b: Range  # VREF2 / VCCB
    a_below_b: bool = False  # the datasheet wants the A side's supply at or below the B side's
    gap_mv: Annotated[int, Field(ge=0, le=5000)] | None = None  # ... and the B side at least this much above (PCA9306: 600)
    source: SOURCE = ""


class IoVoltage(BaseModel):
    """An MCU's GPIOs: their own supply when they have one (RP2040 IOVDD), else they run on the chip's supply."""
    io_supply: Range | None = None
    pins_max: PinsMax | None = None
    high_from: HighFrom | None = None
    source: SOURCE = ""


class Rail(BaseModel):
    """A voltage a board puts out for your parts: its regulator's output on the 3V3 pin."""
    name: str = Field(min_length=1, max_length=24)  # how a revision names it: "3V3"
    pin: str = Field("", max_length=40)  # where it comes out
    mv: MV
    part: str = Field("", max_length=40)  # the regulator, when the maker names it
    fed_by: list[Annotated[str, Field(min_length=1, max_length=40)]] = Field(default_factory=list, max_length=8)  # power inputs
    max_ma: Annotated[int, Field(ge=1, le=100000)] | None = None
    dropout_mv: Annotated[int, Field(ge=0, le=5000)] | None = None
    source: SOURCE = ""
    notes: str = Field("", max_length=300)
