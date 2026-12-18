"""Contract tests: requests generated from spec/openapi.yaml must get spec-conformant responses.

Schemathesis builds valid and invalid requests for every operation and checks that the server
never returns a 5xx, uses only documented status codes and content types, returns bodies that
match the response schemas, and rejects schema-invalid input.

One check is left out: `positive_data_acceptance` ("every schema-valid request succeeds").
Some rules are semantic and live in the operation descriptions rather than the schema, and
are answered with a documented 400 INVALID_ARGUMENT:
- exactly one of `dateTime.timeZone` / `dateTime.utcOffset` (as in google.type.DateTime),
- `timeZone.id` must be a real IANA zone, `utcOffset` within ±14 hours,
- `dateTime` / `referenceDate` must be real calendar dates (no 30 February),
- `TRUE_*` ayanamsas need Swiss Ephemeris data files on the deployment.
"""

import schemathesis
from hypothesis import HealthCheck, settings
from schemathesis.specs.openapi.checks import positive_data_acceptance

from app.main import create_app

schema = schemathesis.openapi.from_asgi("/openapi.json", create_app())


@schema.parametrize()
@settings(max_examples=60, deadline=None, suppress_health_check=list(HealthCheck))
def test_api_conforms_to_spec(case):
    case.call_and_validate(excluded_checks=[positive_data_acceptance])
