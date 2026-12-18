"""Google-style errors (AIP-193): every error is a google.rpc.Status with an ErrorInfo.

{"error": {"code": 400, "message": "...", "status": "INVALID_ARGUMENT",
           "details": [{"@type": "type.googleapis.com/google.rpc.ErrorInfo",
                        "reason": "TIME_ZONE_UNKNOWN", "domain": "...", "metadata": {...}}]}}
"""

from __future__ import annotations

import json
import logging

from connexion.exceptions import ProblemException
from connexion.lifecycle import ConnexionRequest, ConnexionResponse
from starlette.exceptions import HTTPException

from .engine import EngineError, InputError

log = logging.getLogger(__name__)

DOMAIN = "pyjhora-api.vedic-cloud.github.io"

# HTTP status -> (canonical status, ErrorInfo reason) for errors raised by the framework.
_FRAMEWORK = {
    400: ("INVALID_ARGUMENT", "INVALID_REQUEST"),
    404: ("NOT_FOUND", "NOT_FOUND"),
    405: ("UNIMPLEMENTED", "METHOD_NOT_ALLOWED"),
    406: ("INVALID_ARGUMENT", "NOT_ACCEPTABLE"),
    413: ("INVALID_ARGUMENT", "REQUEST_TOO_LARGE"),
    415: ("INVALID_ARGUMENT", "UNSUPPORTED_MEDIA_TYPE"),
}


def error_response(
    code: int,
    status: str,
    reason: str,
    message: str,
    metadata: dict[str, str] | None = None,
    headers: dict[str, str] | None = None,
) -> ConnexionResponse:
    body = {
        "error": {
            "code": code,
            "message": message,
            "status": status,
            "details": [
                {
                    "@type": "type.googleapis.com/google.rpc.ErrorInfo",
                    "reason": reason,
                    "domain": DOMAIN,
                    "metadata": metadata or {},
                }
            ],
        }
    }
    return ConnexionResponse(
        status_code=code, body=json.dumps(body), content_type="application/json", headers=headers or {}
    )


def _framework(code: int, message: str, headers: dict[str, str] | None = None) -> ConnexionResponse:
    if code >= 500:
        return error_response(code, "INTERNAL", "INTERNAL", "Internal error")
    status, reason = _FRAMEWORK.get(code, ("INVALID_ARGUMENT", "INVALID_REQUEST"))
    return error_response(code, status, reason, message, headers=headers)


async def _input_error(_: ConnexionRequest, exc: InputError) -> ConnexionResponse:
    return error_response(400, "INVALID_ARGUMENT", exc.reason, str(exc), exc.metadata)


async def _engine_error(_: ConnexionRequest, exc: EngineError) -> ConnexionResponse:
    return error_response(400, "OUT_OF_RANGE", "CALCULATION_FAILED", str(exc))


async def _problem(_: ConnexionRequest, exc: ProblemException) -> ConnexionResponse:
    if exc.status >= 500:
        log.error("Server error: %s", exc.detail)
    return _framework(exc.status, str(exc.detail or exc.title))


async def _http(_: ConnexionRequest, exc: HTTPException) -> ConnexionResponse:
    # Keep headers such as `Allow` on 405 responses.
    return _framework(exc.status_code, str(exc.detail), dict(exc.headers or {}))


async def _undecodable_body(_: ConnexionRequest, __: Exception) -> ConnexionResponse:
    # Connexion does not catch request bodies that are not valid UTF-8.
    return _framework(400, "Request body is not valid UTF-8 JSON")


async def _unexpected(_: ConnexionRequest, exc: Exception) -> ConnexionResponse:
    log.exception("Unhandled error", exc_info=exc)
    return _framework(500, "Internal error")


def register(app) -> None:
    app.add_error_handler(InputError, _input_error)
    app.add_error_handler(EngineError, _engine_error)
    app.add_error_handler(ProblemException, _problem)
    app.add_error_handler(HTTPException, _http)
    app.add_error_handler(UnicodeDecodeError, _undecodable_body)
    app.add_error_handler(Exception, _unexpected)
