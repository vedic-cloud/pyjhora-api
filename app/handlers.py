"""Operation handlers.

Routing, request validation and serialisation come from spec/openapi.yaml.
Each function here implements one `operationId` (camelCase in the spec,
snake_case here) and receives the already schema-validated JSON body.
Rules the schema cannot express are checked here and raised as InputError,
which becomes a Google-style INVALID_ARGUMENT error (see app/errors.py).
"""

from __future__ import annotations

import datetime as dt

from . import engine, names
from .engine import InputError, Query

# API enum value -> PyJHora mode name (they differ only for KP-SENTHIL).
AYANAMSAS = {engine.ayanamsa_enum(m): m for m in engine.SUPPORTED_AYANAMSAS}
DEFAULT_AYANAMSA = engine.ayanamsa_enum(engine.DEFAULT_AYANAMSA)
DASHA_SYSTEMS = ["VIMSHOTTARI"]
NODE_TYPES = ["TRUE_NODE", "MEAN_NODE"]
DEFAULT_NODE_TYPE = "TRUE_NODE"
DEFAULT_DIVISIONAL_CHARTS = (1, 9)
MAX_UTC_OFFSET_SECONDS = 14 * 3600


def _utc_offset_hours(value: str) -> float:
    seconds = float(value[:-1])
    if abs(seconds) > MAX_UTC_OFFSET_SECONDS:
        raise InputError(f"utcOffset {value} is outside ±14 hours", "UTC_OFFSET_OUT_OF_RANGE", {"utcOffset": value})
    return seconds / 3600


def _date(value: dict, field: str) -> dt.date:
    try:
        return dt.date(value["year"], value["month"], value["day"])
    except ValueError as exc:
        raise InputError(f"Invalid {field}: {exc}", "INVALID_DATE_TIME", {"field": field}) from exc


def _ayanamsa(body: dict) -> str:
    value = body.get("ayanamsa", "AYANAMSA_UNSPECIFIED")
    if value == "AYANAMSA_UNSPECIFIED":
        value = DEFAULT_AYANAMSA
    if value not in AYANAMSAS:
        raise InputError(
            f"Ayanamsa {value} is not available on this deployment; see GET /v1/capabilities",
            "AYANAMSA_UNAVAILABLE",
            {"ayanamsa": value},
        )
    return AYANAMSAS[value]


def _node_type(body: dict) -> str:
    value = body.get("nodeType", "NODE_TYPE_UNSPECIFIED")
    return DEFAULT_NODE_TYPE if value == "NODE_TYPE_UNSPECIFIED" else value


def _query(body: dict, **extra) -> Query:
    when = body["dateTime"]
    time_zone = when.get("timeZone")
    utc_offset = when.get("utcOffset")
    if time_zone is None and utc_offset is None:
        raise InputError("dateTime needs one of timeZone or utcOffset", "TIME_ZONE_MISSING")
    if time_zone is not None and utc_offset is not None:
        raise InputError("dateTime takes only one of timeZone or utcOffset", "TIME_ZONE_CONFLICT")

    return Query(
        date=_date(when, "dateTime"),
        time=dt.time(when["hours"], when["minutes"], when.get("seconds", 0)),
        latitude=float(body["location"]["latitude"]),
        longitude=float(body["location"]["longitude"]),
        timezone=None if time_zone is None else time_zone["id"],
        utc_offset=None if utc_offset is None else _utc_offset_hours(utc_offset),
        place_name=body.get("placeName", ""),
        ayanamsa=_ayanamsa(body),
        node_type=_node_type(body),
        **extra,
    )


def _with_input(result: dict, body: dict) -> dict:
    """Echo the request's moment and place next to what the engine resolved."""
    result["input"] = {
        "dateTime": body["dateTime"],
        "location": body["location"],
        "placeName": body.get("placeName", ""),
        **result["input"],
    }
    return result


# ----------------------------------------------------------------- operations


def get_health() -> dict:
    return {"status": "ok"}


def get_capabilities() -> dict:
    return {
        "engine": engine.engine_info(),
        "ayanamsas": list(AYANAMSAS),
        "defaultAyanamsa": DEFAULT_AYANAMSA,
        "divisionalChartFactors": engine.DIVISIONAL_FACTORS,
        "dashaSystems": DASHA_SYSTEMS,
        "nodeTypes": NODE_TYPES,
        "defaultNodeType": DEFAULT_NODE_TYPE,
        "planets": names.PLANET_ENUMS,
        "signs": names.SIGN_ENUMS,
        "nakshatras": names.NAKSHATRA_ENUMS,
    }


def calculate_chart(body: dict) -> dict:
    factors = tuple(sorted(set(body.get("divisionalChartFactors", DEFAULT_DIVISIONAL_CHARTS))))
    return _with_input(engine.chart(_query(body, divisional_charts=factors)), body)


def calculate_transits(body: dict) -> dict:
    return _with_input(engine.transits(_query(body)), body)


def calculate_dashas(body: dict) -> dict:
    if body["system"] not in DASHA_SYSTEMS:
        raise InputError("Set system, e.g. VIMSHOTTARI", "DASHA_SYSTEM_MISSING", {"system": body["system"]})
    reference = body.get("referenceDate")
    on_date = None if reference is None else _date(reference, "referenceDate")
    query = _query(body, levels=int(body.get("levels", 2)), on_date=on_date)
    return _with_input(engine.vimshottari(query), body)


MAX_ANNUAL_AGE = 150


def calculate_annual_chart(body: dict) -> dict:
    factors = tuple(sorted(set(body.get("divisionalChartFactors", (1,)))))
    query = _query(body, divisional_charts=factors, levels=int(body.get("dashaLevels", 1)), year=int(body["year"]))
    age = query.year - query.date.year
    if not 0 <= age <= MAX_ANNUAL_AGE:
        raise InputError(
            f"year must be between the birth year {query.date.year} and {query.date.year + MAX_ANNUAL_AGE}",
            "YEAR_OUT_OF_RANGE",
            {"year": str(query.year), "birthYear": str(query.date.year)},
        )
    return _with_input(engine.annual_chart(query), body)
