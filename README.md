# PyJHora API

A small, stateless HTTP API for Vedic (sidereal) astrology calculations, powered by
[PyJHora](https://github.com/naturalstupid/PyJHora) and the Swiss Ephemeris.

Send a date, time and place; get back JSON with the ascendant, planets, divisional charts
(vargas), basic panchanga, transits and Vimshottari dasha periods.

- **Stateless**: no database, no accounts, nothing stored.
- **Stable JSON**: plain English names and documented indexes, independent of PyJHora's display strings.
- **Correct time zones**: pass an IANA zone such as `Asia/Kolkata`, and historical offsets
  (e.g. India's +06:30 war time in 1942–45) and daylight saving are applied automatically.
- **Accurate**: uses Swiss Ephemeris data files when present, with tests against PyJHora's reference chart.
- **Spec-first**: [`spec/openapi.yaml`](spec/openapi.yaml) defines the API. The server routes and validates
  from it, and you can generate a client from it in any language.

## API docs and spec

**New to Vedic astrology?** The docs start with a plain-language guide: the concepts in five minutes,
how to read a chart and a dasha timeline field by field, and how to use the output in an application.
Start at [Astrology in five minutes](https://vedic-cloud.github.io/pyjhora-api/#section/astrology-in-five-minutes).
The guide lives in `info.description` of the spec, so it ships with every copy of the spec.


| | URL |
|---|---|
| Docs (latest release) | <https://vedic-cloud.github.io/pyjhora-api/> |
| Spec, latest release | <https://vedic-cloud.github.io/pyjhora-api/openapi.yaml> (also `.json`) |
| Spec, a given release | `https://vedic-cloud.github.io/pyjhora-api/v/<version>/openapi.yaml` |
| Spec, `main` branch | <https://vedic-cloud.github.io/pyjhora-api/main/openapi.yaml> |
| Release list | <https://vedic-cloud.github.io/pyjhora-api/versions.json> and [GitHub Releases](https://github.com/vedic-cloud/pyjhora-api/releases) |

A running server also serves its own spec at `/openapi.json` and Swagger UI at `/docs`.

### Generate a client

Use any OpenAPI 3.0 generator, and pin a release URL so your client doesn't change under you:

```sh
npx @openapitools/openapi-generator-cli generate \
  -g python \
  -i https://vedic-cloud.github.io/pyjhora-api/v/0.5.0/openapi.yaml \
  -o pyjhora-client
# or -g typescript-fetch, go, java, csharp, kotlin, rust, ...
```

```python
import pyjhora_client as pc

with pc.ApiClient(pc.Configuration(host="http://localhost:8000")) as api:
    chart = pc.ChartsApi(api).calculate_chart(
        pc.CalculateChartRequest(
            date_time=pc.CivilDateTime(
                year=1996, month=12, day=7, hours=10, minutes=34, time_zone=pc.TimeZone(id="Asia/Kolkata")
            ),
            location=pc.LatLng(latitude=13.0878, longitude=80.2785),
        )
    )
    print(chart.ascendant.sign)  # Sign.CAPRICORN
```

The API follows [Google's API design guide](https://google.aip.dev/): custom methods such as
`POST /v1/charts:calculate`, camelCase JSON, `UPPER_SNAKE_CASE` enums, Google's common types for dates,
times and places, and Google's error format (`{"error": {"code", "message", "status", "details"}}`, with a
machine-readable `ErrorInfo.reason`). See **API conventions** in the docs.

## Quick start

### Docker

Each release tag publishes an image to `ghcr.io/vedic-cloud/pyjhora-api:<version>` (amd64 and arm64).
`latest` points to the highest release.

```sh
docker run --rm -p 8000:8000 ghcr.io/vedic-cloud/pyjhora-api:0.5.0
```

The image is AGPL-3.0. Its source is this repo at the matching tag (`v0.5.0` for `0.5.0`).

To build it yourself:

```sh
docker build -t pyjhora-api .
docker run --rm -p 8000:8000 pyjhora-api
```

Interactive docs: <http://localhost:8000/docs>

### Local development

Requires Python 3.12+.

```sh
python -m venv .venv
.venv/bin/pip install -r requirements-dev.txt
.venv/bin/pip install --no-deps -r requirements-pyjhora.txt   # skips PyJHora's desktop GUI dependencies
sh scripts/fetch-ephemeris.sh                                 # Swiss Ephemeris data into ./ephe
.venv/bin/uvicorn app.main:app --reload
.venv/bin/pytest                                              # unit + Schemathesis contract tests
```

### Changing the API

1. Edit `spec/openapi.yaml` first: paths, schemas, examples.
2. Implement each `operationId` in `app/handlers.py` (`calculateChart` → `calculate_chart`). Connexion
   routes requests and validates them against the spec. Tests also validate every response against it.
3. Lint: `docker run --rm -v "$PWD":/w -w /w redocly/cli:2.96.0 lint` (or `npx @redocly/cli@2.96.0 lint`).
4. Preview the docs site: `REDOCLY="docker run --rm -v $PWD:/w -w /w redocly/cli:2.96.0" sh scripts/build-site.sh`.

### Releasing the spec

Bump `info.version` in `spec/openapi.yaml` (semver; breaking changes bump the major version), merge to
`main`, then tag that commit `v<version>` and push the tag. The *Publish API spec* workflow checks that the
tag matches the spec, publishes the docs and versioned spec to GitHub Pages, and creates a GitHub release
with `openapi.yaml` and `openapi.json` attached. Every push to `main` refreshes `/main/`.
The *Publish Docker image* workflow builds the image at the tag and pushes it to GitHub Container
Registry. To rebuild an existing tag, run `gh workflow run publish-image.yml -f tag=v<version>`.

## Endpoints

| Method | Path | Returns |
|---|---|---|
| `POST` | `/v1/charts:calculate` | Birth chart: ascendant, planets (sign, degree, nakshatra, pada, house, retrograde, combust), requested divisional charts, tithi |
| `POST` | `/v1/transits:calculate` | Planet positions and ascendant at any moment and place |
| `POST` | `/v1/annualCharts:calculate` | Tajaka annual chart (varshaphal) for one birthday: solar-return moment, chart, muntha, the five officials and the lord of the year, Mudda dasha |
| `POST` | `/v1/dashas:calculate` | A dasha timeline (`system: VIMSHOTTARI`) to 1–3 levels, plus the periods active on a given date |
| `GET` | `/v1/capabilities` | Supported ayanamsas, divisional charts and dasha systems, and enum values in index order |
| `GET` | `/health` | Liveness check |

### Example

```sh
curl -s 'localhost:8000/v1/charts:calculate' -H 'Content-Type: application/json' -d '{
  "dateTime": { "year": 1996, "month": 12, "day": 7, "hours": 10, "minutes": 34,
                "timeZone": { "id": "Asia/Kolkata" } },
  "location": { "latitude": 13.0878, "longitude": 80.2785 },
  "ayanamsa": "LAHIRI",
  "divisionalChartFactors": [1, 9, 10]
}'
```

Abridged response:

```json
{
  "input": { "utcOffset": "19800s", "julianDay": 2450424.94028, "...": "..." },
  "ayanamsa": { "ayanamsa": "LAHIRI", "degrees": 23.814256 },
  "nodeType": "TRUE_NODE",
  "ascendant": { "sign": "CAPRICORN", "degreeInSign": 22.445759, "nakshatra": "SHRAVANA", "pada": 4, "...": "..." },
  "planets": [
    { "planet": "SUN", "sign": "SCORPIO", "degreeInSign": 21.565282, "nakshatra": "JYESHTHA", "pada": 2,
      "house": 11, "retrograde": false, "combust": false, "...": "..." }
  ],
  "divisionalCharts": [ { "factor": 1, "...": "..." }, { "factor": 9, "...": "..." }, { "factor": 10, "...": "..." } ],
  "panchanga": { "tithi": { "number": 27, "paksha": "KRISHNA", "day": "DWADASHI" }, "moonNakshatra": "SWATI", "moonNakshatraPada": 1 },
  "engine": { "apiVersion": "0.3.0", "pyjhoraVersion": "5.0.6", "ephemeris": "SWISS_EPHEMERIS_FILES", "sourceCodeUri": "https://github.com/vedic-cloud/pyjhora-api" }
}
```

### Input

Every calculation takes a `dateTime` (`google.type.DateTime`: local clock time at the place) and a
`location` (`google.type.LatLng`). `dateTime` needs **exactly one** of:

- `timeZone.id`: an IANA zone name (recommended; historical offsets and daylight saving handled), or
- `utcOffset`: a fixed offset as a duration, e.g. `"19800s"` for +5:30.

Optional: `ayanamsa` (default `LAHIRI`; see `/v1/capabilities`), `placeName` (label only). Unknown
fields are rejected. The full schema of every request and response is in the [spec](spec/openapi.yaml)
and the docs.

### Conventions

- Positions are **sidereal**, using the requested ayanamsa.
- Indexes: planets `0 = Sun … 8 = Ketu`; signs `0 = Aries … 11 = Pisces`; nakshatras `0 = Ashwini … 26 = Revati`.
- `house` is the whole-sign house counted from the ascendant.
- Dasha `startTime` and `endTime` are UTC timestamps.
- Rahu and Ketu are true nodes by default; send `"nodeType": "MEAN_NODE"` for mean nodes (what many Indian
  almanacs use). Rahu and Ketu share one `retrograde` value: always `true` for mean nodes, almost always for true.
- D2 (hora) uses the traditional Parashara rule (every placement is Cancer or Leo), not PyJHora's default
  parivritti method.
- `retrograde` comes from each planet's daily motion (`drik.planets_in_retrograde`), and `combust` uses the
  classical orbs, not PyJHora's `charts.planets_in_*` helpers (see the pitfall in `CLAUDE.md`).

## Future scope

Planned additions, in priority order. Each follows the existing design: a spec-first
`POST /v1/<collection>:calculate` custom method (or an option on an existing one), typed responses,
Google's API design guide. PyJHora already provides the calculation for all of them, fully or in part.

| # | Change | What it returns | PyJHora |
|---|---|---|---|
| 1 | `yogas:calculate`, `doshas:calculate` | Planetary combinations (yogas) and doshas (Manglik, Kala Sarpa, Pitru and others) present in a chart, with the planets and houses that form each | Yes (about 290 yogas, 8 doshas) |
| 2 | `compatibility:calculate` | Ashtakoota marriage matching (36 points), north and south Indian variants; from two birth charts or just two birth stars | Yes |
| 3 | `skyEvents:calculate` | Events in a date range: planets changing sign, retrograde stations, a planet crossing a given longitude | Partly: entry dates and stations; the crossing search is new |
| 4 | `strengths:calculate` | Ashtakavarga, shadbala, bhava bala, vimshopaka bala | Yes |
| 5 | More `system` values on `dashas:calculate` | `YOGINI`, `ASHTOTTARI`, `NARAYANA` | Yes |
| 6 | `panchangas:calculate` | Panchanga for any moment and place, no birth needed: tithi, nakshatra, yoga, karana, weekday, sunrise and sunset, Rahu kalam, Abhijit | Yes |
| 7 | `extras` option on `charts:calculate` | Optional sections: aspects, Jaimini (karakas, argala, arudhas), special ascendants, upagrahas, Sripati houses, Sudarshana chakra | Yes (Sudarshana partly) |

Smaller improvements:
- Annual charts: the start of the year in local time as well as UTC; sahams (sensitive points); name
  the Mudda dasha convention, since programs differ on how it lines up with the year's start.
- State the supported date range (the ephemeris files cover 1800–2399) and reject dates outside it.

Later, if there is demand: monthly and 60-hour Tajaka charts (`annualCharts` becomes `tajakaCharts`
with a period), birth-time rectification, KP (cusps, sub-lords, significators), muhurta rules for
activities, festival and fasting-day calendars, eclipses.

Out of scope by design: interpretation, readings, forecasts and remedies (that is the caller's job),
and chart images (callers draw them from the JSON).

## Swiss Ephemeris data

PyJHora's package ships only the fixed-star catalogue. `scripts/fetch-ephemeris.sh` downloads the
official planet, moon and asteroid files (years 1800–2399, about 2.4 MB) from a pinned commit of
[aloistr/swisseph](https://github.com/aloistr/swisseph) and verifies their SHA-256 checksums. The Docker
image does this at build time.

Without the files the API still runs, using Swiss Ephemeris's built-in Moshier model (differences of a
few arcseconds), but the star-based `TRUE_*` ayanamsas are disabled. `engine.ephemeris` in every
response says which mode is active. Set `SWISSEPH_PATH` to use files from another directory.

## Operations

- **Concurrency.** PyJHora keeps the ayanamsa in global state, so each process runs one calculation
  at a time behind a lock. Scale with processes (`WORKERS`, default 2 in Docker) or more containers.
- **Configuration.**

  | Variable | Default | Purpose |
  |---|---|---|
  | `WORKERS` | `2` | Uvicorn worker processes (Docker) |
  | `SWISSEPH_PATH` | `./ephe` (`/opt/ephe` in Docker) | Directory with `*.se1` files |
  | `SOURCE_URL` | this repository | Source link returned by the API (see License) |
  | `VALIDATE_RESPONSES` | off | Also validate responses against the spec (on in tests) |

- **Security.** The API has no authentication. Run it on a private network behind your own
  application, or put an authenticating gateway in front of it.

## License

**AGPL-3.0-or-later**, the same license as PyJHora and the AGPL edition of the Swiss Ephemeris.
See [LICENSE](LICENSE).

If you run a **modified** version of this service for users over a network, the AGPL requires you to
offer them its source code. Set `SOURCE_URL` to your fork; the API reports it in every response.

PyJHora is by Sundar Sundaresan. The Swiss Ephemeris is by Astrodienst AG.
This project is not affiliated with either.
