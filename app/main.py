"""HTTP API over PyJHora."""

from __future__ import annotations

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

from . import engine, names
from .models import (
    ChartRequest,
    ChartResponse,
    DashaRequest,
    DashaResponse,
    Meta,
    TransitRequest,
    TransitResponse,
)

app = FastAPI(
    title="PyJHora API",
    version=engine.API_VERSION,
    summary="Vedic astrology calculations over HTTP, powered by PyJHora.",
    description=(
        "Stateless JSON API for sidereal charts, divisional charts, transits and Vimshottari dasha. "
        "Calculations by [PyJHora](https://github.com/naturalstupid/PyJHora) and the Swiss Ephemeris. "
        f"Licensed AGPL-3.0-or-later; source code: {engine.SOURCE_URL}"
    ),
    license_info={"name": "AGPL-3.0-or-later", "url": "https://www.gnu.org/licenses/agpl-3.0.html"},
)


@app.exception_handler(engine.TimezoneError)
async def _timezone_error(_: Request, exc: engine.TimezoneError) -> JSONResponse:
    return JSONResponse(status_code=422, content={"detail": str(exc)})


@app.exception_handler(engine.EngineError)
async def _engine_error(_: Request, exc: engine.EngineError) -> JSONResponse:
    return JSONResponse(status_code=422, content={"detail": str(exc)})


@app.get("/health", tags=["service"])
def health() -> dict:
    return {"status": "ok"}


@app.get("/v1/meta", response_model=Meta, tags=["service"])
def meta() -> dict:
    """Supported options and the name lists used in responses."""
    return {
        "engine": engine.engine_info(),
        "ayanamsas": engine.SUPPORTED_AYANAMSAS,
        "default_ayanamsa": engine.DEFAULT_AYANAMSA,
        "divisional_chart_factors": engine.DIVISIONAL_FACTORS,
        "planets": names.PLANETS,
        "signs": names.SIGNS,
        "nakshatras": names.NAKSHATRAS,
    }


@app.post("/v1/chart", response_model=ChartResponse, tags=["charts"])
def chart(req: ChartRequest) -> dict:
    """Birth chart: ascendant, planets, requested divisional charts and basic panchanga."""
    return engine.chart(req)


@app.post("/v1/transits", response_model=TransitResponse, tags=["charts"])
def transits(req: TransitRequest) -> dict:
    """Sidereal planet positions and ascendant at any moment and place."""
    return engine.transits(req)


@app.post("/v1/dasha/vimshottari", response_model=DashaResponse, tags=["dasha"])
def vimshottari(req: DashaRequest) -> dict:
    """Vimshottari dasha periods from birth, optionally with the periods running on a date."""
    return engine.vimshottari(req)
