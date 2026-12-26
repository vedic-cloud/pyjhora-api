# pyjhora-api

Stateless HTTP API for Vedic astrology calculations (charts, divisional charts, transits, Vimshottari
dasha, Tajaka annual charts), wrapping [PyJHora](https://github.com/naturalstupid/PyJHora). Public repo, **AGPL-3.0**. It is
the chart service for LumiVidya (`vedic-cloud/lumividya`), but must stay a general-purpose API: no
LumiVidya accounts, billing or interpretation here.

## Commands

```sh
python -m venv .venv
.venv/bin/pip install -r requirements-dev.txt
.venv/bin/pip install --no-deps -r requirements-pyjhora.txt   # --no-deps: PyJHora's deps pull in PyQt6
sh scripts/fetch-ephemeris.sh                                 # Swiss Ephemeris files into ./ephe (gitignored)

.venv/bin/uvicorn app.main:app --reload                       # http://localhost:8000/docs
.venv/bin/pytest -q                                           # unit + Schemathesis contract tests
SWISSEPH_PATH=/nonexistent .venv/bin/pytest -q                # also run without ephemeris files (CI does both)
.venv/bin/ruff check . && .venv/bin/ruff format .

# Node is not needed locally; run Redocly through Docker
docker run --rm -v "$PWD":/w -w /w redocly/cli:2.96.0 lint
REDOCLY="docker run --rm -v $PWD:/w -w /w redocly/cli:2.96.0" sh scripts/build-site.sh   # docs site into ./site
docker build -t pyjhora-api . && docker run --rm -p 8000:8000 pyjhora-api
```

Before finishing any change: ruff check, ruff format, pytest in **both** ephemeris modes, Redocly lint
if the spec changed.

## Architecture

- `spec/openapi.yaml`: **the source of truth** (OpenAPI 3.0.3). Routing, request validation, docs,
  the plain-language guide (in `info.description`) and `API_VERSION` all come from it.
- `app/main.py`: Connexion 3 app factory. Maps each camelCase `operationId` to a snake_case function
  in `app/handlers.py` (`calculateChart` -> `calculate_chart`).
- `app/handlers.py`: turns validated JSON into an `engine.Query`, enforces rules the schema can't
  express (exactly one of `timeZone`/`utcOffset`, real calendar dates, ayanamsa available on this
  deployment), raises `InputError(message, reason, metadata)`.
- `app/engine.py`: the only code that touches PyJHora. Returns JSON-ready dicts (camelCase keys, enum
  strings, ISO/UTC strings).
- `app/errors.py`: maps every error, including Connexion/Starlette ones, to Google's error format.
- `app/names.py`: fixed English names and their enum spellings, independent of PyJHora's display strings.
- `tests/test_api.py` (behaviour, runs with response validation on), `tests/test_contract.py`
  (Schemathesis generates requests from the spec).

## Changing the API

Spec first: edit `spec/openapi.yaml`, then the handler/engine, then tests. Never add routes in code.

The API follows Google's API design guide (https://google.aip.dev). Keep to it:
- Stateless calculations are custom methods on a collection: `POST /v1/<collection>:<verb>` (AIP-136).
  No verbs or unnamed segments in resource paths (`/v1/dasha/vimshottari` was wrong for this reason).
- JSON fields lowerCamelCase; enums UPPER_SNAKE_CASE; input enums start with `<NAME>_UNSPECIFIED`
  meaning "default". Don't use `name` as a field (reserved for resource names).
- Moments are `CivilDateTime` (google.type.DateTime: local time + exactly one of `timeZone {id}` or
  `utcOffset` duration like `"19800s"`), places `LatLng`, dates `CivilDate`, instants are UTC RFC 3339
  strings named `...Time`. Durations are `"<seconds>s"`.
- Errors: `{"error": {code, message, status, details: [ErrorInfo{reason, domain, metadata}]}}`.
  New failure modes get a new UPPER_SNAKE `reason`; list it in the `ErrorInfo` schema description.
  Invalid input is 400 `INVALID_ARGUMENT`, uncalculable input 400 `OUT_OF_RANGE`. No 422.
- Lists are never null (use `[]`). Request schemas have `additionalProperties: false`.
- Breaking changes bump the spec's minor version while < 1.0 (major after); update the guide in
  `info.description` and the README in the same change.

Write descriptions for readers who know no astrology; the guide's tone is the model.

## Pitfalls (each one has bitten us)

- **PyJHora keeps the ayanamsa in global state.** Every calculation runs inside `engine._calculating()`
  (one process-wide lock). Read any PyJHora module global you need (e.g. `vimsottari.year_duration`,
  which PyJHora resets per calculation to ~365.24 days) *inside* the lock. Scale with processes, not threads.
- **Swiss Ephemeris settings are thread-local on Linux.** `_ensure_thread_ephemeris()` runs per thread;
  without it worker threads silently fall back to Moshier and `TRUE_*` ayanamsas fail. macOS does not
  reproduce this; the Docker image and CI (Linux) do.
- Without `ephe/*.se1` files the API still works (Moshier), but `TRUE_*` ayanamsas are disabled and
  results shift slightly (a dasha start moved ~40 minutes). Tests that assert exact values must
  `skipif(not engine.HAS_EPHEMERIS_FILES)`.
- PyJHora takes a **local** Julian day plus `drik.Place(..., tz_hours)`, not UTC.
- Rahu/Ketu: true nodes by default, mean with `nodeType: MEAN_NODE`. PyJHora keeps the node type in module
  globals (`const.set_node_mode` + `drik.set_planet_list`), so `_calculating(node_type)` sets it on every
  calculation, inside the lock. The first Vimshottari period starts **before** birth.
- D2 uses the traditional Parashara hora (`engine._divisional`, PyJHora `chart_method` 2). PyJHora's default
  (parivritti, method 1) disagrees with most software on most placements.
- **Don't use PyJHora's `tajaka.lord_of_the_year`** (5.0.6): it counts the muntha from the annual
  ascendant instead of the birth ascendant, returns a list position instead of a planet when it falls
  back to strength, uses birth + n sidereal years instead of the real solar return, and can pick
  Rahu/Ketu as sign lords. `engine._year_officials` implements the rule; its docstring says how.
- **Don't use PyJHora's `charts.planets_in_retrograde` or `charts.planets_in_combustion`** (5.0.6). The
  first guesses from the distance to the Sun and misses real retrograde periods (Venus in March 1985);
  use `drik.planets_in_retrograde(jd, place)`, which reads the planet's speed. The second reuses that
  guess, reads its orb table one planet out and misses the wrap at 0° Aries; `engine._combust` replaces it.
- PyJHora's Tajaka `years` argument counts from 1 (= the birth year); the API's `year` is a calendar
  year, so `index = year - birthYear + 1`.
- **Client generators map schemas named `DateTime`/`Date`/`Timestamp` to built-in types** and break the
  generated Python client. Keep the names `CivilDateTime`/`CivilDate` and inline `format: date-time`
  fields. After schema changes, check a generated client still imports:
  `docker run --rm -v "$PWD/spec":/spec:ro -v /tmp/gen:/out openapitools/openapi-generator-cli generate -i /spec/openapi.yaml -g python -o /out/python`.
- Connexion: a body that isn't UTF-8 raises `UnicodeDecodeError` (handled in errors.py); keep the
  `Allow` header on 405s (Schemathesis checks it).
- `pyswisseph` needs a C compiler in the Docker build stage; the runtime image is non-root (uid 10001).

## Releases and publishing

- `.github/workflows/publish-spec.yml` rebuilds the docs site on every push to `main` and every `v*`
  tag: `/` and `/openapi.yaml` = latest release, `/v/<version>/` per tag, `/main/` = main branch.
  It force-pushes to the `gh-pages` branch: **never edit `gh-pages` by hand**.
- Release = bump `info.version` in the spec, merge, tag `v<version>` on main. The workflow fails if
  the tag and spec version differ, and attaches the spec to a GitHub Release. Tagging is public:
  only do it when the user asks.
- `.github/workflows/publish-image.yml` builds the Dockerfile at each `v*` tag (amd64 + arm64) and
  pushes `ghcr.io/vedic-cloud/pyjhora-api:<version>`, plus `latest` for the highest release.
  Rebuild an existing tag with `gh workflow run publish-image.yml -f tag=v<version>`.

## Repo conventions

- Commit as `i-aggarwal <41300543+i-aggarwal@users.noreply.github.com>` (GitHub no-reply; the repo
  is public, so never use a personal email). It is set in this repo's local git config.
- Pin every dependency exactly (`requirements*.txt`, Redocly `@2.96.0`, Docker base image tags).
- Every response carries `engine.sourceCodeUri` (AGPL section 13). Don't remove it; forks set `SOURCE_URL`.
- No authentication in this service; it runs behind the caller's own backend or gateway.
- `gh` may not be on PATH for Claude's shell: use `/opt/homebrew/bin/gh`.
