"""Operation handlers.

Routing, request validation and serialisation come from spec/openapi.yaml.
Each function here implements one `operationId` (camelCase in the spec,
snake_case here) and receives the already-validated JSON body.
"""

from __future__ import annotations

import datetime as dt

from . import engine, names
from .engine import InputError, Query

# Operations declare both application/json (success) and application/problem+json
# (errors), so successful responses name their content type explicitly.
_JSON = {"Content-Type": "application/json"}


def _ok(data: dict) -> tuple[dict, int, dict]:
    return data, 200, _JSON


def _query(body: dict, **extra) -> Query:
    timezone = body.get("timezone")
    utc_offset = body.get("utc_offset")
    if (timezone is None) == (utc_offset is None):
        raise InputError("Provide exactly one of `timezone` or `utc_offset`")

    ayanamsa = body.get("ayanamsa", engine.DEFAULT_AYANAMSA)
    if ayanamsa not in engine.SUPPORTED_AYANAMSAS:
        raise InputError(f"Ayanamsa {ayanamsa!r} is not available on this deployment; see /v1/meta")

    try:
        date = dt.date.fromisoformat(body["date"])
        time = dt.time.fromisoformat(body["time"])
    except ValueError as exc:
        raise InputError(f"Invalid date or time: {exc}") from exc

    return Query(
        date=date,
        time=time,
        latitude=float(body["latitude"]),
        longitude=float(body["longitude"]),
        timezone=timezone,
        utc_offset=None if utc_offset is None else float(utc_offset),
        place_name=body.get("place_name", ""),
        ayanamsa=ayanamsa,
        **extra,
    )


def get_health() -> dict:
    return {"status": "ok"}


def get_meta() -> dict:
    return {
        "engine": engine.engine_info(),
        "ayanamsas": engine.SUPPORTED_AYANAMSAS,
        "default_ayanamsa": engine.DEFAULT_AYANAMSA,
        "divisional_chart_factors": engine.DIVISIONAL_FACTORS,
        "planets": names.PLANETS,
        "signs": names.SIGNS,
        "nakshatras": names.NAKSHATRAS,
    }


def calculate_chart(body: dict) -> tuple[dict, int, dict]:
    factors = tuple(sorted(set(body.get("divisional_charts", [1, 9]))))
    return _ok(engine.chart(_query(body, divisional_charts=factors)))


def calculate_transits(body: dict) -> tuple[dict, int, dict]:
    return _ok(engine.transits(_query(body)))


def calculate_vimshottari_dasha(body: dict) -> tuple[dict, int, dict]:
    on_date = body.get("on_date")
    try:
        on = None if on_date is None else dt.date.fromisoformat(on_date)
    except ValueError as exc:
        raise InputError(f"Invalid on_date: {exc}") from exc
    return _ok(engine.vimshottari(_query(body, levels=int(body.get("levels", 2)), on_date=on)))
