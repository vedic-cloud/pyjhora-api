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

## Quick start

### Docker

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
.venv/bin/pytest
```

## Endpoints

| Method | Path | Returns |
|---|---|---|
| `GET` | `/health` | Liveness check |
| `GET` | `/v1/meta` | Supported ayanamsas, varga factors and the name lists used in responses |
| `POST` | `/v1/chart` | Birth chart: ascendant, planets (sign, degree, nakshatra, pada, house, retrograde, combust), requested divisional charts, tithi |
| `POST` | `/v1/transits` | Planet positions and ascendant at any moment and place |
| `POST` | `/v1/dasha/vimshottari` | Vimshottari periods to 1–3 levels, plus the periods running on a given date |

### Example

```sh
curl -s localhost:8000/v1/chart -H 'Content-Type: application/json' -d '{
  "date": "1996-12-07",
  "time": "10:34",
  "latitude": 13.0878,
  "longitude": 80.2785,
  "timezone": "Asia/Kolkata",
  "ayanamsa": "LAHIRI",
  "divisional_charts": [1, 9, 10]
}'
```

Abridged response:

```json
{
  "input": { "utc_offset": 5.5, "julian_day": 2450424.94028, "...": "..." },
  "ayanamsa": { "mode": "LAHIRI", "value": 23.814256 },
  "ascendant": { "sign": "Capricorn", "degree_in_sign": 22.445759, "nakshatra": "Shravana", "pada": 4, "...": "..." },
  "planets": [
    { "name": "Sun", "sign": "Scorpio", "degree_in_sign": 21.565, "nakshatra": "Jyeshtha", "pada": 2,
      "house": 11, "retrograde": false, "combust": false, "...": "..." }
  ],
  "divisional_charts": { "D1": ["..."], "D9": ["..."], "D10": ["..."] },
  "panchanga": { "tithi": { "number": 27, "name": "Dwadashi", "paksha": "Krishna" }, "moon_nakshatra": "Swati", "moon_nakshatra_pada": 1 },
  "engine": { "api_version": "0.1.0", "pyjhora_version": "5.0.6", "ephemeris": "swiss-ephemeris-files", "source_code": "https://github.com/vedic-cloud/pyjhora-api" }
}
```

### Input

Every request needs `date`, `time`, `latitude`, `longitude`, and **exactly one** of:

- `timezone`: an IANA zone name (recommended; historical offsets and daylight saving handled), or
- `utc_offset`: a fixed offset in hours, e.g. `5.5`.

Optional: `ayanamsa` (default `LAHIRI`; see `/v1/meta`), `place_name` (label only).

### Conventions

- Positions are **sidereal**, using the requested ayanamsa.
- Indexes: planets `0 = Sun … 8 = Ketu`; signs `0 = Aries … 11 = Pisces`; nakshatras `0 = Ashwini … 26 = Revati`.
- `house` is the whole-sign house counted from the ascendant.
- Dasha start and end times are local time at the birth place.
- Rahu and Ketu are true nodes (PyJHora's default); their `retrograde` flag is not set.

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

- **Security.** The API has no authentication. Run it on a private network behind your own
  application, or put an authenticating gateway in front of it.

## License

**AGPL-3.0-or-later**, the same license as PyJHora and the AGPL edition of the Swiss Ephemeris.
See [LICENSE](LICENSE).

If you run a **modified** version of this service for users over a network, the AGPL requires you to
offer them its source code. Set `SOURCE_URL` to your fork; the API reports it in every response and in
its OpenAPI description.

PyJHora is by Sundar Sundaresan. The Swiss Ephemeris is by Astrodienst AG.
This project is not affiliated with either.
