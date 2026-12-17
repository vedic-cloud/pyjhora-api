"""Request and response models."""

from __future__ import annotations

import datetime as dt
from typing import Literal

from pydantic import BaseModel, Field, model_validator

from .engine import DIVISIONAL_FACTORS, SUPPORTED_AYANAMSAS

AyanamsaMode = Literal[tuple(SUPPORTED_AYANAMSAS)]  # type: ignore[valid-type]


class Moment(BaseModel):
    """A local date and time at a place on Earth."""

    date: dt.date = Field(description="Local date, YYYY-MM-DD", examples=["1996-12-07"])
    time: dt.time = Field(description="Local time, HH:MM or HH:MM:SS", examples=["10:34:00"])
    latitude: float = Field(ge=-90, le=90, description="Degrees, north positive", examples=[13.0878])
    longitude: float = Field(ge=-180, le=180, description="Degrees, east positive", examples=[80.2785])
    timezone: str | None = Field(
        default=None,
        description="IANA time zone, e.g. Asia/Kolkata. Historical offsets and daylight saving are applied.",
        examples=["Asia/Kolkata"],
    )
    utc_offset: float | None = Field(
        default=None,
        ge=-14,
        le=14,
        description="Fixed offset from UTC in hours, e.g. 5.5. Use instead of `timezone`.",
    )
    place_name: str = Field(default="", max_length=100, description="Optional label; not used in calculations")

    @model_validator(mode="after")
    def _one_timezone(self) -> Moment:
        if (self.timezone is None) == (self.utc_offset is None):
            raise ValueError("Provide exactly one of `timezone` or `utc_offset`")
        return self


class ChartRequest(Moment):
    ayanamsa: AyanamsaMode = Field(default="LAHIRI", description="Sidereal zodiac mode")
    divisional_charts: list[int] = Field(
        default=[1, 9],
        max_length=len(DIVISIONAL_FACTORS),
        description=f"Varga factors to include. Supported: {DIVISIONAL_FACTORS}",
    )

    @model_validator(mode="after")
    def _check_factors(self) -> ChartRequest:
        bad = [f for f in self.divisional_charts if f not in DIVISIONAL_FACTORS]
        if bad:
            raise ValueError(f"Unsupported divisional chart factors {bad}; supported: {DIVISIONAL_FACTORS}")
        self.divisional_charts = sorted(set(self.divisional_charts))
        return self


class TransitRequest(Moment):
    ayanamsa: AyanamsaMode = Field(default="LAHIRI", description="Sidereal zodiac mode")


class DashaRequest(Moment):
    ayanamsa: AyanamsaMode = Field(default="LAHIRI", description="Sidereal zodiac mode")
    levels: int = Field(
        default=2,
        ge=1,
        le=3,
        description="1 = maha dasha, 2 = + antardasha, 3 = + pratyantardasha",
    )
    on_date: dt.date | None = Field(
        default=None,
        description="Also return the dasha periods running on this date (noon local time at the birth place)",
    )


# ---------------------------------------------------------------- responses


class Position(BaseModel):
    sign: str
    sign_index: int = Field(description="0 = Aries ... 11 = Pisces")
    degree_in_sign: float
    longitude: float = Field(description="Sidereal longitude, 0-360 degrees")
    nakshatra: str
    nakshatra_index: int = Field(description="0 = Ashwini ... 26 = Revati")
    pada: int = Field(ge=1, le=4)


class Planet(Position):
    name: str
    index: int = Field(description="0 = Sun ... 8 = Ketu")
    house: int = Field(description="Whole-sign house counted from the ascendant (1-12)")
    retrograde: bool
    combust: bool


class VargaPlacement(BaseModel):
    body: str = Field(description="'Ascendant' or a planet name")
    sign: str
    sign_index: int
    degree_in_sign: float


class Ayanamsa(BaseModel):
    mode: str
    value: float = Field(description="Ayanamsa in degrees at the given moment")


class ResolvedInput(BaseModel):
    date: dt.date
    time: dt.time
    latitude: float
    longitude: float
    utc_offset: float = Field(description="Offset actually used, in hours")
    julian_day: float = Field(description="Julian day of the local date-time (PyJHora convention)")
    place_name: str


class Engine(BaseModel):
    api_version: str
    pyjhora_version: str
    ephemeris: Literal["swiss-ephemeris-files", "moshier"] = Field(
        description="Planet data source: Swiss Ephemeris files, or the built-in Moshier fallback"
    )
    source_code: str = Field(description="Where to get the source of this service (AGPL-3.0)")


class Tithi(BaseModel):
    number: int = Field(ge=1, le=30, description="1-15 bright half, 16-30 dark half")
    name: str
    paksha: Literal["Shukla", "Krishna"]


class Panchanga(BaseModel):
    tithi: Tithi
    moon_nakshatra: str
    moon_nakshatra_pada: int


class ChartResponse(BaseModel):
    input: ResolvedInput
    ayanamsa: Ayanamsa
    ascendant: Position
    planets: list[Planet]
    divisional_charts: dict[str, list[VargaPlacement]]
    panchanga: Panchanga
    engine: Engine


class TransitResponse(BaseModel):
    input: ResolvedInput
    ayanamsa: Ayanamsa
    ascendant: Position
    planets: list[Planet]
    engine: Engine


class DashaPeriod(BaseModel):
    lords: list[str] = Field(description="Maha dasha lord first, then sub-period lords")
    start: dt.datetime = Field(description="Local time at the birth place")
    end: dt.datetime | None = Field(default=None, description="Local time at the birth place")
    duration_years: float | None = None


class DashaBalance(BaseModel):
    years: int
    months: int
    days: int


class DashaResponse(BaseModel):
    input: ResolvedInput
    ayanamsa: Ayanamsa
    system: Literal["vimshottari"] = "vimshottari"
    balance_at_birth: DashaBalance
    periods: list[DashaPeriod]
    running: list[DashaPeriod] | None = Field(
        default=None, description="Periods running on `on_date`, from maha dasha down to the requested level"
    )
    engine: Engine


class Meta(BaseModel):
    engine: Engine
    ayanamsas: list[str]
    default_ayanamsa: str
    divisional_chart_factors: list[int]
    planets: list[str]
    signs: list[str]
    nakshatras: list[str]
