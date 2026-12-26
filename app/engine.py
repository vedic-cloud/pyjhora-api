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
    from jhora.horoscope.chart import charts, strength
    from jhora.horoscope.dhasa.annual import mudda
    from jhora.horoscope.dhasa.graha import vimsottari
    from jhora.horoscope.transit import tajaka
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
    """A request that is well-formed but asks for something invalid.

    `reason` is the machine-readable ErrorInfo reason (UPPER_SNAKE_CASE), `metadata` its details.
    """

    def __init__(self, message: str, reason: str, metadata: dict[str, str] | None = None):
        super().__init__(message)
        self.reason = reason
        self.metadata = metadata or {}


class TimezoneError(InputError):
    """An unknown IANA time zone name."""

    def __init__(self, timezone: str):
        super().__init__(f"Unknown time zone: {timezone!r}", "TIME_ZONE_UNKNOWN", {"timeZone": timezone})


@dataclasses.dataclass(frozen=True)
class Query:
    """A validated calculation request. Built by the HTTP layer from the request body."""

    date: dt.date
    time: dt.time
    latitude: float
    longitude: float
    timezone: str | None = None
    utc_offset: float | None = None  # hours
    place_name: str = ""
    ayanamsa: str = "LAHIRI"  # PyJHora's spelling, e.g. "KP-SENTHIL"
    node_type: str = "TRUE_NODE"  # or "MEAN_NODE"
    divisional_charts: tuple[int, ...] = (1, 9)
    levels: int = 2
    on_date: dt.date | None = None
    year: int | None = None  # annual charts: the year of the birthday


def engine_info() -> dict:
    return {
        "apiVersion": API_VERSION,
        "pyjhoraVersion": PYJHORA_VERSION,
        "ephemeris": "SWISS_EPHEMERIS_FILES" if HAS_EPHEMERIS_FILES else "MOSHIER",
        "sourceCodeUri": SOURCE_URL,
    }


def ayanamsa_enum(mode: str) -> str:
    """API enum for a PyJHora ayanamsa mode: `KP-SENTHIL` -> `KP_SENTHIL`."""
    return names.enum_value(mode)


def duration(seconds: float) -> str:
    """google.protobuf.Duration JSON: `19800s`, `19270.08s`."""
    text = f"{round(seconds, 6):.6f}".rstrip("0").rstrip(".")
    return f"{text}s"


# ------------------------------------------------------------------ helpers


def resolve_utc_offset(date: dt.date, time: dt.time, timezone: str | None, utc_offset: float | None) -> float:
    """Return the UTC offset in hours in force at that local date and time."""
    if utc_offset is not None:
        return float(utc_offset)
    try:
        tz = ZoneInfo(timezone)  # type: ignore[arg-type]
    except (ZoneInfoNotFoundError, ValueError, OSError) as exc:
        raise TimezoneError(str(timezone)) from exc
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
        "sign": names.SIGN_ENUMS[sign],
        "signIndex": sign,
        "degreeInSign": round(longitude - sign * 30, 6),
        "siderealLongitude": round(longitude, 6),
        "nakshatra": names.NAKSHATRA_ENUMS[nak],
        "nakshatraIndex": nak,
        "pada": pada,
    }


def _tithi(number: int) -> dict:
    if number <= 15:
        paksha, n = "SHUKLA", number
        day = "PURNIMA" if n == 15 else names.TITHIS[n - 1]
    else:
        paksha, n = "KRISHNA", number - 15
        day = "AMAVASYA" if n == 15 else names.TITHIS[n - 1]
    return {"number": number, "paksha": paksha, "day": names.enum_value(day)}


def _tuple_to_datetime(t) -> dt.datetime:
    """PyJHora date tuples are (year, month, day, fractional_hours)."""
    year, month, day, hours = t
    value = dt.datetime(int(year), int(month), int(day)) + dt.timedelta(hours=float(hours))
    return value.replace(microsecond=0) + dt.timedelta(seconds=round(value.microsecond / 1e6))


def _nominal_years(lords) -> float:
    """Length of a Vimshottari (sub-)period in dasha years: 16 for Jupiter, 16 * 10 / 120 for Jupiter-Moon."""
    years = 1.0
    for i, lord in enumerate(lords):
        years *= vimsottari.vimsottari_dict[lord] / (120 if i else 1)
    return years


def _lords(t) -> list[str]:
    return [names.PLANET_ENUMS[i] for i in t]


def _periods(ctx: _Context, rows, year_days: float) -> list[dict]:
    """PyJHora dasha rows (lords, start tuple, length in years) as DashaPeriod dicts."""
    periods = []
    for i, (lords, start, length) in enumerate(rows):
        begin = _tuple_to_datetime(start)
        if i + 1 < len(rows):
            end = _tuple_to_datetime(rows[i + 1][1])
        else:
            end = (begin + dt.timedelta(days=float(length) * year_days)).replace(microsecond=0)
        periods.append(
            {
                "lords": _lords(lords),
                "startTime": ctx.to_utc(begin),
                "endTime": ctx.to_utc(end),
                "durationYears": round(float(length), 6),
            }
        )
    return periods


class _Context:
    def __init__(self, date, time, latitude, longitude, offset, place_name, ayanamsa, node_type="TRUE_NODE"):
        self.date = date
        self.time = time
        self.offset = offset
        self.place = drik.Place(place_name or "place", latitude, longitude, offset)
        self.jd = utils.julian_day_number((date.year, date.month, date.day), (time.hour, time.minute, time.second))
        self.ayanamsa = ayanamsa
        self.node_type = node_type
        # Completed by the HTTP layer with the echoed request fields.
        self.resolved = {"utcOffset": duration(offset * 3600), "julianDay": self.jd}

    def to_utc(self, local: dt.datetime) -> str:
        """A local date-time at the place, as a UTC RFC 3339 timestamp."""
        utc = local - dt.timedelta(hours=self.offset)
        return utc.replace(microsecond=0).isoformat() + "Z"


def _context(req: Query) -> _Context:
    offset = resolve_utc_offset(req.date, req.time, req.timezone, req.utc_offset)
    return _Context(
        req.date, req.time, req.latitude, req.longitude, offset, req.place_name, req.ayanamsa, req.node_type
    )


def _set_ayanamsa(ctx: _Context) -> dict:
    drik.set_ayanamsa_mode(ctx.ayanamsa, jd=ctx.jd)
    return {"ayanamsa": ayanamsa_enum(ctx.ayanamsa), "degrees": round(drik.get_ayanamsa_value(ctx.jd), 6)}


# Combustion orbs in degrees from the Sun (Surya Siddhanta, as in Phaladeepika): Moon, Mars, Mercury,
# Jupiter, Venus, Saturn. Mercury and Venus get the smaller orb when retrograde.
_COMBUSTION_ORBS = {1: 12.0, 2: 17.0, 3: 14.0, 4: 11.0, 5: 10.0, 6: 15.0}
_COMBUSTION_ORBS_RETROGRADE = {3: 12.0, 5: 8.0}


def _combust(d1, retro: set[int]) -> set[int]:
    """Planets within their combustion orb of the Sun.

    Not PyJHora's `charts.planets_in_combustion` (5.0.6): it takes the retrograde list from the Sun-distance
    shortcut, reads its orb table one planet out (Mercury gets Mars's orb), and misses the wrap at 0 Aries.
    """
    longitude = {body: sign * 30 + deg for body, (sign, deg) in d1[1:] if body in range(len(names.PLANETS))}
    sun = longitude[0]
    combust = set()
    for body, orb in _COMBUSTION_ORBS.items():
        if body in retro:
            orb = _COMBUSTION_ORBS_RETROGRADE.get(body, orb)
        if abs((longitude[body] - sun + 180) % 360 - 180) <= orb:
            combust.add(body)
    return combust


def _rasi(ctx: _Context, jd: float | None = None) -> tuple[dict, list[dict], list]:
    """Ascendant and planets in the rasi (D1) chart at `jd` (default: the request's moment). Caller holds the lock."""
    jd = ctx.jd if jd is None else jd
    d1 = charts.divisional_chart(jd, ctx.place, divisional_chart_factor=1)
    retro = set(drik.planets_in_retrograde(jd, ctx.place))
    combust = _combust(d1, retro)
    asc_sign, asc_deg = d1[0][1]
    ascendant = _position(asc_sign * 30 + asc_deg)
    planets = []
    for body, (sign, deg) in d1[1:]:
        if body not in range(len(names.PLANETS)):
            continue
        pos = _position(sign * 30 + deg)
        planets.append(
            {
                "planet": names.PLANET_ENUMS[body],
                "planetIndex": body,
                **pos,
                "house": (sign - asc_sign) % 12 + 1,
                "retrograde": body in retro,
                "combust": body in combust,
            }
        )
    return ascendant, planets, d1


def _varga(factor: int, d) -> dict:
    def placement(sign, deg) -> dict:
        return {"sign": names.SIGN_ENUMS[sign], "signIndex": sign, "degreeInSign": round(deg, 6)}

    chart = {"factor": factor, "ascendant": None, "planets": []}
    for body, (sign, deg) in d:
        if body == "L":
            chart["ascendant"] = placement(sign, deg)
        elif body in range(len(names.PLANETS)):
            chart["planets"].append({"planet": names.PLANET_ENUMS[body], **placement(sign, deg)})
    return chart


def _divisional(jd: float, place, factor: int):
    """A divisional chart from PyJHora. D2 (hora) uses the traditional Parashara method, where every
    placement is Cancer or Leo; PyJHora's default is the parivritti variation."""
    if factor == 2:
        return charts.divisional_chart(
            jd, place, divisional_chart_factor=2, chart_method=const.D2_CHART_METHOD.TRADITIONA_PARASARA_WITH_Le_Cn_ONLY
        )
    return charts.divisional_chart(jd, place, divisional_chart_factor=factor)


def _set_node_type(node_type: str) -> None:
    """Rahu and Ketu as true or mean nodes. PyJHora keeps this in module globals: set it per calculation."""
    use_true = node_type != "MEAN_NODE"
    const.set_node_mode(use_true)
    drik.set_planet_list(set_rahu_ketu_as_true_nodes=use_true)


@contextlib.contextmanager
def _calculating(node_type: str = "TRUE_NODE"):
    with _LOCK:
        try:
            _ensure_thread_ephemeris()
            _set_node_type(node_type)
            yield
        except (InputError, EngineError):
            raise
        except Exception as exc:  # PyJHora raises assorted errors on out-of-range input
            raise EngineError(f"Calculation failed: {exc}") from exc


# ---------------------------------------------------------------- public API


def chart(req: Query) -> dict:
    ctx = _context(req)
    with _calculating(ctx.node_type):
        ayanamsa = _set_ayanamsa(ctx)
        ascendant, planets, d1 = _rasi(ctx)
        vargas = []
        for factor in req.divisional_charts:
            d = d1 if factor == 1 else _divisional(ctx.jd, ctx.place, factor)
            vargas.append(_varga(factor, d))
        tithi_number = int(drik.tithi(ctx.jd, ctx.place)[0])
    moon = planets[1]
    return {
        "input": ctx.resolved,
        "ayanamsa": ayanamsa,
        "nodeType": ctx.node_type,
        "ascendant": ascendant,
        "planets": planets,
        "divisionalCharts": vargas,
        "panchanga": {
            "tithi": _tithi(tithi_number),
            "moonNakshatra": moon["nakshatra"],
            "moonNakshatraPada": moon["pada"],
        },
        "engine": engine_info(),
    }


def transits(req: Query) -> dict:
    ctx = _context(req)
    with _calculating(ctx.node_type):
        ayanamsa = _set_ayanamsa(ctx)
        ascendant, planets, _ = _rasi(ctx)
    return {
        "input": ctx.resolved,
        "ayanamsa": ayanamsa,
        "nodeType": ctx.node_type,
        "ascendant": ascendant,
        "planets": planets,
        "engine": engine_info(),
    }


def vimshottari(req: Query) -> dict:
    ctx = _context(req)
    depth = const.MAHA_DHASA_DEPTH(req.levels)
    dob = (req.date.year, req.date.month, req.date.day)
    tob = (req.time.hour, req.time.minute, req.time.second)
    with _calculating(ctx.node_type):
        ayanamsa = _set_ayanamsa(ctx)
        balance, rows = vimsottari.get_dhasa_antardhasa(dob, tob, ctx.place, dhasa_level_index=depth)
        running_rows = None
        if req.on_date is not None:
            on = req.on_date
            jd_on = utils.julian_day_number((on.year, on.month, on.day), (12, 0, 0))
            running_rows = vimsottari.get_running_dhasa_for_given_date(
                jd_on, ctx.jd, ctx.place, dhasa_level_index=req.levels
            )
        # PyJHora sets its dasha-year length (days) during the calculation; read it under the lock.
        year_days = vimsottari.year_duration

    periods = _periods(ctx, rows, year_days)

    active = []
    for lords, start, end in (running_rows or [])[: req.levels]:
        active.append(
            {
                "lords": _lords(lords),
                "startTime": ctx.to_utc(_tuple_to_datetime(start)),
                "endTime": ctx.to_utc(_tuple_to_datetime(end)),
                "durationYears": round(_nominal_years(lords), 6),
            }
        )

    years, months, days = balance
    return {
        "input": ctx.resolved,
        "ayanamsa": ayanamsa,
        "system": "VIMSHOTTARI",
        "balanceAtBirth": {"years": int(years), "months": int(months), "days": int(days)},
        "periods": periods,
        "activePeriods": active,
        "engine": engine_info(),
    }


# ------------------------------------------------------- annual (Tajaka) charts

# Tajaka uses the classical sign lords only (Mars for Scorpio, Saturn for Aquarius; never Rahu/Ketu).
_SIGN_LORDS = (2, 5, 3, 1, 0, 3, 5, 2, 4, 6, 6, 4)
_OFFICIAL_ROLES = (
    "MUNTHA_LORD",
    "BIRTH_ASCENDANT_LORD",
    "YEAR_ASCENDANT_LORD",
    "TRI_RASI_LORD",
    "SUN_MOON_SIGN_LORD",
)


def _local_hours(jd: float) -> float:
    return utils.jd_to_gregorian(jd)[3]


def _year_officials(ctx: _Context, jd_year: float, d1, natal_asc: int, age: int) -> tuple[dict, bool, list[dict], str]:
    """Muntha, day/night, the five officials (pancha-adhikari) and the lord of the year. Caller holds the lock.

    Follows PyJHora's Tajaka rule (`tajaka.lord_of_the_year`) with fixes for PyJHora 5.0.6: the muntha
    counts from the *birth* ascendant; sign lords are classical (never Rahu/Ketu); the strongest
    candidate is returned as a planet rather than a list position, and is chosen among the officials
    that aspect the ascendant; and everything is judged at the exact solar return rather than at
    birth + n sidereal years.
    """
    p_to_h = utils.get_planet_house_dictionary_from_planet_positions(d1)
    h_to_p = utils.get_house_to_planet_dict_from_planet_to_house_dict(p_to_h)
    year_asc = p_to_h[const._ascendant_symbol]
    muntha_sign = (natal_asc + age) % 12

    hours = _local_hours(jd_year)
    daytime = drik.sunrise(jd_year, ctx.place)[0] <= hours < drik.sunset(jd_year, ctx.place)[0]
    luminary = 0 if daytime else 1  # Sun by day, Moon by night
    tri_rasi = const.tri_rasi_daytime_lords if daytime else const.tri_rasi_nighttime_lords
    lords = (
        _SIGN_LORDS[muntha_sign],
        _SIGN_LORDS[natal_asc],
        _SIGN_LORDS[year_asc],
        tri_rasi[year_asc],
        _SIGN_LORDS[p_to_h[luminary]],
    )

    bala = strength.pancha_vargeeya_bala(jd_year, ctx.place)
    officials = []
    for role, planet in zip(_OFFICIAL_ROLES, lords, strict=True):
        if tajaka.planet_has_benefic_aspect_on_house(h_to_p, planet, year_asc):
            aspect = "BENEFIC"
        elif tajaka.planet_has_malefic_aspect_on_house(h_to_p, planet, year_asc):
            aspect = "MALEFIC"
        else:
            aspect = "NONE"
        officials.append(
            {
                "role": role,
                "planet": names.PLANET_ENUMS[planet],
                "aspectOnAscendant": aspect,
                "strength": round(float(bala[planet]), 2),
            }
        )

    # Lord of the year: the official aspecting the year's ascendant (benefic aspects first, then
    # malefic); if none or several qualify, the strongest of them by pancha-vargeeya bala.
    distinct = list(dict.fromkeys(lords))
    shortlist = [p for p in distinct if tajaka.planet_has_benefic_aspect_on_house(h_to_p, p, year_asc)]
    if not shortlist:
        shortlist = [p for p in distinct if tajaka.planet_has_malefic_aspect_on_house(h_to_p, p, year_asc)]
    if not shortlist:
        shortlist = distinct
    year_lord = max(shortlist, key=lambda p: (bala[p], -distinct.index(p)))

    muntha = {
        "sign": names.SIGN_ENUMS[muntha_sign],
        "signIndex": muntha_sign,
        "house": (muntha_sign - year_asc) % 12 + 1,
    }
    return muntha, daytime, officials, names.PLANET_ENUMS[year_lord]


def annual_chart(req: Query) -> dict:
    """Tajaka annual chart (varshaphal) for the birthday in `req.year`."""
    ctx = _context(req)
    assert req.year is not None
    age = req.year - req.date.year
    index = age + 1  # PyJHora counts years of life from 1 (the birth year)
    dob = (req.date.year, req.date.month, req.date.day)
    tob = (req.time.hour, req.time.minute, req.time.second)
    with _calculating(ctx.node_type):
        _set_ayanamsa(ctx)
        natal_asc = charts.divisional_chart(ctx.jd, ctx.place, divisional_chart_factor=1)[0][1][0]
        jd_year = drik.next_solar_date(ctx.jd, ctx.place, years=index)
        jd_next = drik.next_solar_date(ctx.jd, ctx.place, years=index + 1)
        ayanamsa = {"ayanamsa": ayanamsa_enum(ctx.ayanamsa), "degrees": round(drik.get_ayanamsa_value(jd_year), 6)}
        ascendant, planets, d1 = _rasi(ctx, jd_year)
        vargas = []
        for factor in req.divisional_charts:
            d = d1 if factor == 1 else _divisional(jd_year, ctx.place, factor)
            vargas.append(_varga(factor, d))
        muntha, daytime, officials, year_lord = _year_officials(ctx, jd_year, d1, natal_asc, age)
        rows = mudda.get_dhasa_antardhasa(
            dob, tob, ctx.place, years=index, dhasa_level_index=const.MAHA_DHASA_DEPTH(req.levels), round_duration=False
        )
        year_days = vimsottari.year_duration  # set by the Mudda calculation; read under the lock

    def utc(jd: float) -> str:
        return ctx.to_utc(_tuple_to_datetime(utils.jd_to_gregorian(jd)))

    return {
        "input": ctx.resolved,
        "ayanamsa": ayanamsa,
        "nodeType": ctx.node_type,
        "year": req.year,
        "age": age,
        "startTime": utc(jd_year),
        "endTime": utc(jd_next),
        "daytime": daytime,
        "ascendant": ascendant,
        "planets": planets,
        "divisionalCharts": vargas,
        "muntha": muntha,
        "officials": officials,
        "yearLord": year_lord,
        "muddaDashaPeriods": _periods(ctx, rows, year_days),
        "engine": engine_info(),
    }
