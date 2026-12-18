"""HTTP API over PyJHora, driven by spec/openapi.yaml (Connexion)."""

from __future__ import annotations

import os
import re

import connexion
from connexion.lifecycle import ConnexionRequest, ConnexionResponse
from connexion.options import SwaggerUIOptions
from connexion.problem import problem
from connexion.resolver import Resolver

from . import engine, handlers


def _handler_for(operation_id: str):
    """Map an operationId such as `calculateChart` to handlers.calculate_chart."""
    return getattr(handlers, re.sub(r"(?<!^)(?=[A-Z])", "_", operation_id).lower())


async def _bad_request(_: ConnexionRequest, exc: Exception) -> ConnexionResponse:
    return problem(status=400, title="Bad Request", detail=str(exc))


async def _undecodable_body(_: ConnexionRequest, __: Exception) -> ConnexionResponse:
    return problem(status=400, title="Bad Request", detail="Request body is not valid UTF-8 JSON")


async def _unprocessable(_: ConnexionRequest, exc: Exception) -> ConnexionResponse:
    return problem(status=422, title="Unprocessable Content", detail=str(exc))


def create_app(validate_responses: bool | None = None) -> connexion.AsyncApp:
    """Build the ASGI app. Response validation is on in tests, off by default in production."""
    if validate_responses is None:
        validate_responses = os.environ.get("VALIDATE_RESPONSES", "").lower() in {"1", "true", "yes"}

    app = connexion.AsyncApp(__name__, specification_dir=engine.SPEC_PATH.parent)
    app.add_api(
        engine.SPEC_PATH.name,
        resolver=Resolver(function_resolver=_handler_for),
        validate_responses=validate_responses,
        strict_validation=True,
        swagger_ui_options=SwaggerUIOptions(swagger_ui_path="/docs"),
    )
    app.add_error_handler(engine.InputError, _bad_request)
    # Connexion does not catch request bodies that are not valid UTF-8.
    app.add_error_handler(UnicodeDecodeError, _undecodable_body)
    app.add_error_handler(engine.EngineError, _unprocessable)
    return app


app = create_app()
