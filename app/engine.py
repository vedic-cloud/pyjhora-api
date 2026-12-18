"""Thin, thread-safe wrapper around PyJHora.

PyJHora keeps the ayanamsa in global Swiss Ephemeris state, so every
calculation runs under one process-wide lock: set the ayanamsa, calculate,
release. Scale by running more processes or containers, not threads.

PyJHora conventions used here:
- A Julian day is built from the *local* date and time; PyJHora applies the
  place's UTC offset itself.
- Planet indexes 0..8 = Sun..Ketu; sign indexes 0..11 = Aries..Pisces.
"""

from __future__ import annotations

import contextlib
import dataclasses
import datetime as dt
import io
import logging
import os
import threading
from importlib.metadata import version
from pathlib import Path
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import swisseph as swe
import yaml

from . import names

# PyJHora prints sys.path changes on import; keep server logs clean.
with contextlib.redirect_stdout(io.StringIO()):
    from jhora import const, utils
    from jhora.horoscope.chart import charts
    from jhora.horoscope.dhasa.graha import vimsottari
    from jhora.panchanga import drik

log = logging.getLogger(__name__)

# The OpenAPI document is the source of truth for the API, including its version.
SPEC_PATH = Path(__file__).resolve().parent.parent / "spec" / "openapi.yaml"
API_VERSION = yaml.safe_load(SPEC_PATH.read_text())["info"]["version"]
PYJHORA_VERSION = version("PyJHora")

# AGPL-3.0 section 13: users interacting over a network must be offered the
# source. Forks that modify the service should point this at their own code.
SOURCE_URL = os.environ.get("SOURCE_URL", "https://github.com/vedic-cloud/pyjhora-api")

# Swiss Ephemeris data files (*.se1). PyJHora's wheel ships only the fixed-star
# catalogue, so without these files Swiss Ephemeris falls back to its built-in
# Moshier model: slightly less precise, and the TRUE_* (star-based) ayanamsas fail.
EPHE_PATH = os.environ.get("SWISSEPH_PATH", str(Path(__file__).resolve().parent.parent / "ephe"))
HAS_EPHEMERIS_FILES = any(Path(EPHE_PATH).glob("*.se1"))
_SWE_SEARCH_PATH = os.pathsep.join([EPHE_PATH, const._ephe_path])
swe.set_ephe_path(_SWE_SEARCH_PATH)
if not HAS_EPHEMERIS_FILES:
    log.warning(
        "No Swiss Ephemeris files in %s; using the Moshier fallback and disabling TRUE_* ayanamsas. "
        "Run scripts/fetch-ephemeris.sh to install them.",
        EPHE_PATH,
    )

# SIDM_USER needs a caller-supplied ayanamsa value; not exposed in v1.
SUPPORTED_AYANAMSAS = [
    m for m in const.available_ayanamsa_modes if m != "SIDM_USER" and (HAS_EPHEMERIS_FILES or not m.startswith("TRUE_"))
]
DEFAULT_AYANAMSA = "LAHIRI"
DIVISIONAL_FACTORS = list(const.division_chart_factors)

_NAKSHATRA_SPAN = 360.0 / 27
_PADA_SPAN = _NAKSHATRA_SPAN / 4
_LOCK = threading.Lock()

# Some Swiss Ephemeris builds (e.g. the Linux wheels) keep their settings in
# thread-local storage. A thread that never called set_ephe_path silently falls
# back to the Moshier model, so each worker thread sets the path once.
_thread_state = threading.local()


def _ensure_thread_ephemeris() -> None:
    if getattr(_thread_state, "ephe_path", None) != _SWE_SEARCH_PATH:
        swe.set_ephe_path(_SWE_SEARCH_PATH)
        _thread_state.ephe_path = _SWE_SEARCH_PATH


class EngineError(Exception):
    """A request PyJHora could not calculate."""


class InputError(ValueError):
    """A request that is well-formed but asks for something invalid."""


class TimezoneError(InputError):
    """An unknown IANA time zone name."""


@dataclasses.dataclass(frozen=True)
class Query:
    """A validated calculation request. Built by the HTTP layer from the request body."""

    date: dt.date
    time: dt.time
    latitude: float
    longitude: float
    timezone: str | None = None
    utc_offset: float | None = None
    place_name: str = ""
    ayanamsa: str = "LAHIRI"
    divisional_charts: tuple[int, ...] = (1, 9)
    levels: int = 2
    on_date: dt.date | None = None


def engine_info() -> dict:
    return {
        "api_version": API_VERSION,
        "pyjhora_version": PYJHORA_VERSION,
        "ephemeris": "swiss-ephemeris-files" if HAS_EPHEMERIS_FILES else "moshier",
        "source_code": SOURCE_URL,
    }


# ------------------------------------------------------------------ helpers


def resolve_utc_offset(date: dt.date, time: dt.time, timezone: str | None, utc_offset: float | None) -> float:
    """Return the UTC offset in hours in force at that local date and time."""
    if utc_offset is not None:
        return float(utc_offset)
    try:
        tz = ZoneInfo(timezone)  # type: ignore[arg-type]
    except (ZoneInfoNotFoundError, ValueError) as exc:
        raise TimezoneError(f"Unknown time zone: {timezone!r}") from exc
    local = dt.datetime.combine(date, time.replace(tzinfo=None)).replace(tzinfo=tz)
    offset = local.utcoffset()
    assert offset is not None
    return offset.total_seconds() / 3600


def _position(longitude: float) -> dict:
    longitude %= 360.0
    sign = int(longitude // 30)
    nak = min(int(longitude // _NAKSHATRA_SPAN), 26)
    pada = min(int((longitude - nak * _NAKSHATRA_SPAN) // _PADA_SPAN) + 1, 4)
    return {
        "sign": names.SIGNS[sign],
        "sign_index": sign,
        "degree_in_sign": round(longitude - sign * 30, 6),
        "longitude": round(longitude, 6),
        "nakshatra": names.NAKSHATRAS[nak],
        "nakshatra_index": nak,
        "pada": pada,
    }


def _tithi(number: int) -> dict:
    if number <= 15:
        paksha, n = "Shukla", number
        name = "Purnima" if n == 15 else names.TITHIS[n - 1]
    else:
        paksha, n = "Krishna", number - 15
        name = "Amavasya" if n == 15 else names.TITHIS[n - 1]
    return {"number": number, "name": name, "paksha": paksha}


def _tuple_to_datetime(t) -> dt.datetime:
    """PyJHora date tuples are (year, month, day, fractional_hours)."""
    year, month, day, hours = t
    value = dt.datetime(int(year), int(month), int(day)) + dt.timedelta(hours=float(hours))
    return value.replace(microsecond=0) + dt.timedelta(seconds=round(value.microsecond / 1e6))


def _lords(t) -> list[str]:
    return [names.PLANETS[i] for i in t]


class _Context:
    def __init__(self, date, time, latitude, longitude, offset, place_name, ayanamsa):
        self.date = date
        self.time = time
        self.offset = offset
        self.place = drik.Place(place_name or "place", latitude, longitude, offset)
        self.jd = utils.julian_day_number((date.year, date.month, date.day), (time.hour, time.minute, time.second))
        self.ayanamsa = ayanamsa
        self.resolved = {
            "date": date.isoformat(),
            "time": time.replace(tzinfo=None).isoformat(timespec="seconds"),
            "latitude": latitude,
            "longitude": longitude,
            "utc_offset": offset,
            "julian_day": self.jd,
            "place_name": place_name,
        }


def _context(req: Query) -> _Context:
    offset = resolve_utc_offset(req.date, req.time, req.timezone, req.utc_offset)
    return _Context(req.date, req.time, req.latitude, req.longitude, offset, req.place_name, req.ayanamsa)


def _set_ayanamsa(ctx: _Context) -> dict:
    drik.set_ayanamsa_mode(ctx.ayanamsa, jd=ctx.jd)
    return {"mode": ctx.ayanamsa, "value": round(drik.get_ayanamsa_value(ctx.jd), 6)}


def _rasi(ctx: _Context) -> tuple[dict, list[dict], list]:
    """Ascendant and planets in the rasi (D1) chart. Caller holds the lock."""
    d1 = charts.divisional_chart(ctx.jd, ctx.place, divisional_chart_factor=1)
    retro = set(charts.planets_in_retrograde(d1))
    combust = set(charts.planets_in_combustion(d1))
    asc_sign, asc_deg = d1[0][1]
    ascendant = _position(asc_sign * 30 + asc_deg)
    planets = []
    for body, (sign, deg) in d1[1:]:
        if body not in range(len(names.PLANETS)):
            continue
        pos = _position(sign * 30 + deg)
        planets.append(
            {
                "name": names.PLANETS[body],
                "index": body,
                **pos,
                "house": (sign - asc_sign) % 12 + 1,
                "retrograde": body in retro,
                "combust": body in combust,
            }
        )
    return ascendant, planets, d1


def _varga(d) -> list[dict]:
    out = []
    for body, (sign, deg) in d:
        label = "Ascendant" if body == "L" else names.PLANETS[body]
        out.append({"body": label, "sign": names.SIGNS[sign], "sign_index": sign, "degree_in_sign": round(deg, 6)})
    return out


@contextlib.contextmanager
def _calculating():
    with _LOCK:
        try:
            _ensure_thread_ephemeris()
            yield
        except (InputError, EngineError):
            raise
        except Exception as exc:  # PyJHora raises assorted errors on out-of-range input
            raise EngineError(f"Calculation failed: {exc}") from exc


# ---------------------------------------------------------------- public API


def chart(req: Query) -> dict:
    ctx = _context(req)
    with _calculating():
        ayanamsa = _set_ayanamsa(ctx)
        ascendant, planets, d1 = _rasi(ctx)
        vargas = {}
        for factor in req.divisional_charts:
            d = d1 if factor == 1 else charts.divisional_chart(ctx.jd, ctx.place, divisional_chart_factor=factor)
            vargas[f"D{factor}"] = _varga(d)
        tithi_number = int(drik.tithi(ctx.jd, ctx.place)[0])
    moon = planets[1]
    return {
        "input": ctx.resolved,
        "ayanamsa": ayanamsa,
        "ascendant": ascendant,
        "planets": planets,
        "divisional_charts": vargas,
        "panchanga": {
            "tithi": _tithi(tithi_number),
            "moon_nakshatra": moon["nakshatra"],
            "moon_nakshatra_pada": moon["pada"],
        },
        "engine": engine_info(),
    }


def transits(req: Query) -> dict:
    ctx = _context(req)
    with _calculating():
        ayanamsa = _set_ayanamsa(ctx)
        ascendant, planets, _ = _rasi(ctx)
    return {
        "input": ctx.resolved,
        "ayanamsa": ayanamsa,
        "ascendant": ascendant,
        "planets": planets,
        "engine": engine_info(),
    }


def vimshottari(req: Query) -> dict:
    ctx = _context(req)
    depth = const.MAHA_DHASA_DEPTH(req.levels)
    dob = (req.date.year, req.date.month, req.date.day)
    tob = (req.time.hour, req.time.minute, req.time.second)
    with _calculating():
        ayanamsa = _set_ayanamsa(ctx)
        balance, rows = vimsottari.get_dhasa_antardhasa(dob, tob, ctx.place, dhasa_level_index=depth)
        running_rows = None
        if req.on_date is not None:
            on = req.on_date
            jd_on = utils.julian_day_number((on.year, on.month, on.day), (12, 0, 0))
            running_rows = vimsottari.get_running_dhasa_for_given_date(
                jd_on, ctx.jd, ctx.place, dhasa_level_index=req.levels
            )

    periods = []
    for i, (lords, start, duration) in enumerate(rows):
        begin = _tuple_to_datetime(start)
        if i + 1 < len(rows):
            end = _tuple_to_datetime(rows[i + 1][1])
        else:
            end = begin + dt.timedelta(days=float(duration) * vimsottari.year_duration)
            end = end.replace(microsecond=0)
        periods.append(
            {
                "lords": _lords(lords),
                "start": begin.isoformat(),
                "end": end.isoformat(),
                "duration_years": round(float(duration), 6),
            }
        )

    running = None
    if running_rows is not None:
        running = [
            {
                "lords": _lords(lords),
                "start": _tuple_to_datetime(start).isoformat(),
                "end": _tuple_to_datetime(end).isoformat(),
                "duration_years": None,
            }
            for lords, start, end in running_rows[: req.levels]
        ]

    years, months, days = balance
    return {
        "input": ctx.resolved,
        "ayanamsa": ayanamsa,
        "balance_at_birth": {"years": int(years), "months": int(months), "days": int(days)},
        "periods": periods,
        "system": "vimshottari",
        "running": running,
        "engine": engine_info(),
    }
