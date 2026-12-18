"""HTTP API over PyJHora, driven by spec/openapi.yaml (Connexion)."""

from __future__ import annotations

import os
import re

import connexion
from connexion.options import SwaggerUIOptions
from connexion.resolver import Resolver

from . import engine, errors, handlers


def _handler_for(operation_id: str):
    """Map an operationId such as `calculateChart` to handlers.calculate_chart."""
    return getattr(handlers, re.sub(r"(?<!^)(?=[A-Z])", "_", operation_id).lower())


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
    errors.register(app)
    return app


app = create_app()
