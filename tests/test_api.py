"""API tests.

The reference chart (Chennai, 1996-12-07 10:34 IST) is PyJHora's own
documented example; its ascendant is Capricorn.
"""

import datetime as dt
import threading
from concurrent.futures import ThreadPoolExecutor

import pytest

from app import engine
from app.main import create_app

# Response validation on: every test also checks responses against spec/openapi.yaml.
client = create_app(validate_responses=True).test_client()

CHENNAI = {
    "date": "1996-12-07",
    "time": "10:34",
    "latitude": 13.0878,
    "longitude": 80.2785,
    "timezone": "Asia/Kolkata",
    "place_name": "Chennai",
}


def post(path, body):
    response = client.post(path, json=body)
    assert response.status_code == 200, response.text
    return response.json()


def planet(chart, name):
    return next(p for p in chart["planets"] if p["name"] == name)


# ------------------------------------------------------------------ service


def test_health():
    assert client.get("/health").json() == {"status": "ok"}


def test_meta_lists_options():
    meta = client.get("/v1/meta").json()
    assert meta["default_ayanamsa"] == "LAHIRI"
    assert "LAHIRI" in meta["ayanamsas"]
    assert 9 in meta["divisional_chart_factors"]
    assert len(meta["nakshatras"]) == 27


# ------------------------------------------------------------------- charts


def test_reference_chart():
    chart = post("/v1/chart", CHENNAI)

    assert chart["input"]["utc_offset"] == 5.5
    assert chart["ayanamsa"]["mode"] == "LAHIRI"
    assert chart["ayanamsa"]["value"] == pytest.approx(23.814, abs=0.01)

    asc = chart["ascendant"]
    assert asc["sign"] == "Capricorn"
    assert asc["degree_in_sign"] == pytest.approx(22.446, abs=0.01)

    expected = {
        "Sun": ("Scorpio", 21.565, 11),
        "Moon": ("Libra", 6.960, 10),
        "Mars": ("Leo", 25.540, 8),
        "Mercury": ("Sagittarius", 9.936, 12),
        "Jupiter": ("Sagittarius", 25.828, 12),
        "Venus": ("Libra", 23.717, 10),
        "Saturn": ("Pisces", 6.807, 3),
        "Rahu": ("Virgo", 11.701, 9),
        "Ketu": ("Pisces", 11.701, 3),
    }
    assert [p["name"] for p in chart["planets"]] == list(expected)
    for name, (sign, degree, house) in expected.items():
        p = planet(chart, name)
        assert p["sign"] == sign, name
        assert p["degree_in_sign"] == pytest.approx(degree, abs=0.01), name
        assert p["house"] == house, name

    moon = planet(chart, "Moon")
    assert (moon["nakshatra"], moon["pada"]) == ("Swati", 1)
    assert chart["panchanga"]["tithi"] == {"number": 27, "name": "Dwadashi", "paksha": "Krishna"}


def test_navamsa():
    chart = post("/v1/chart", {**CHENNAI, "divisional_charts": [9]})
    d9 = {row["body"]: row["sign"] for row in chart["divisional_charts"]["D9"]}
    assert d9["Ascendant"] == "Cancer"
    assert d9["Sun"] == "Capricorn"
    assert d9["Moon"] == "Sagittarius"


def test_nakshatra_boundaries_are_consistent():
    chart = post("/v1/chart", CHENNAI)
    for p in chart["planets"]:
        span = 360 / 27
        assert p["nakshatra_index"] == int(p["longitude"] // span)
        assert 1 <= p["pada"] <= 4


def test_fixed_offset_matches_iana_zone():
    by_zone = post("/v1/chart", CHENNAI)
    by_offset = post("/v1/chart", {**{k: v for k, v in CHENNAI.items() if k != "timezone"}, "utc_offset": 5.5})
    assert by_zone["planets"] == by_offset["planets"]


def test_historical_india_offset_applied():
    # India used +06:30 war time in 1943.
    chart = post("/v1/chart", {**CHENNAI, "date": "1943-06-01"})
    assert chart["input"]["utc_offset"] == 6.5


@pytest.mark.parametrize("mode", engine.SUPPORTED_AYANAMSAS)
def test_every_supported_ayanamsa_calculates(mode):
    chart = post("/v1/chart", {**CHENNAI, "ayanamsa": mode})
    assert chart["ayanamsa"]["mode"] == mode
    assert 15 < chart["ayanamsa"]["value"] < 30


def test_transits_show_saturn_retrograde_in_august_2024():
    body = {"date": "2024-08-01", "time": "12:00", "latitude": 28.61, "longitude": 77.21, "utc_offset": 5.5}
    sky = post("/v1/transits", body)
    assert planet(sky, "Saturn")["retrograde"] is True
    assert planet(sky, "Saturn")["sign"] == "Aquarius"


def test_combustion_near_conjunction():
    # Mercury was within a degree of the Sun around 30 Sep 2024.
    body = {"date": "2024-09-30", "time": "12:00", "latitude": 28.61, "longitude": 77.21, "utc_offset": 5.5}
    assert planet(post("/v1/transits", body), "Mercury")["combust"] is True


@pytest.mark.skipif(not engine.HAS_EPHEMERIS_FILES, reason="needs Swiss Ephemeris files")
def test_new_threads_use_ephemeris_files():
    # Linux Swiss Ephemeris builds keep settings per thread, and the server
    # calculates on worker threads. A thread without the ephemeris path falls
    # back to Moshier and the TRUE_* ayanamsas fail.
    import swisseph as swe

    result = {}

    def work():
        with engine._calculating():
            result["flags"] = swe.calc_ut(2450424.7, 1, swe.FLG_SWIEPH)[1]
        query = engine.Query(
            date=dt.date(1996, 12, 7),
            time=dt.time(10, 34),
            latitude=CHENNAI["latitude"],
            longitude=CHENNAI["longitude"],
            timezone=CHENNAI["timezone"],
            ayanamsa="TRUE_PUSHYA",
        )
        result["chart"] = engine.chart(query)

    thread = threading.Thread(target=work)
    thread.start()
    thread.join()
    assert result["flags"] & swe.FLG_SWIEPH and not result["flags"] & swe.FLG_MOSEPH
    assert result["chart"]["ascendant"]["sign"] == "Capricorn"


def test_parallel_requests_with_different_ayanamsas_do_not_interfere():
    modes = ["LAHIRI", "KP", "RAMAN", "FAGAN", "YUKTESHWAR"] * 8
    serial = {m: planet(post("/v1/chart", {**CHENNAI, "ayanamsa": m}), "Sun")["longitude"] for m in set(modes)}

    def sun(mode):
        return mode, planet(post("/v1/chart", {**CHENNAI, "ayanamsa": mode}), "Sun")["longitude"]

    with ThreadPoolExecutor(max_workers=10) as pool:
        for mode, value in pool.map(sun, modes):
            assert value == serial[mode], mode


# -------------------------------------------------------------------- dasha


def test_vimshottari_maha_dashas_span_120_years():
    dasha = post("/v1/dasha/vimshottari", {**CHENNAI, "levels": 1})
    lords = [p["lords"][0] for p in dasha["periods"]]
    assert lords == ["Rahu", "Jupiter", "Saturn", "Mercury", "Ketu", "Venus", "Sun", "Moon", "Mars"]
    assert sum(p["duration_years"] for p in dasha["periods"]) == pytest.approx(120)
    assert dasha["balance_at_birth"] == {"years": 17, "months": 7, "days": 7}
    for earlier, later in zip(dasha["periods"], dasha["periods"][1:]):
        assert earlier["end"] == later["start"]


def test_vimshottari_levels():
    assert len(post("/v1/dasha/vimshottari", {**CHENNAI, "levels": 2})["periods"]) == 81
    assert len(post("/v1/dasha/vimshottari", {**CHENNAI, "levels": 3})["periods"]) == 729


def test_running_dasha_contains_the_date():
    dasha = post("/v1/dasha/vimshottari", {**CHENNAI, "levels": 3, "on_date": "2026-12-14"})
    running = dasha["running"]
    assert [len(p["lords"]) for p in running] == [1, 2, 3]
    assert running[0]["lords"] == ["Jupiter"]
    for period in running:
        assert period["start"] <= "2026-12-14T12:00:00" <= period["end"]


# --------------------------------------------------------------- validation


@pytest.mark.parametrize(
    "change",
    [
        {"timezone": None},  # neither timezone nor offset
        {"utc_offset": 5.5},  # both
        {"latitude": 91},
        {"divisional_charts": [13]},
        {"ayanamsa": "NOT_A_MODE"},
        {"time": "25:00"},
        {"date": "07-12-1996"},
        {"levels": 2, "divisional_charts": "D9"},
    ],
)
def test_invalid_input_is_rejected(change):
    body = {**CHENNAI, **change}
    body = {k: v for k, v in body.items() if v is not None}
    response = client.post("/v1/chart", json=body)
    assert response.status_code == 400
    assert response.headers["content-type"] == "application/problem+json"
    assert response.json()["status"] == 400


def test_unknown_timezone_is_rejected():
    response = client.post("/v1/chart", json={**CHENNAI, "timezone": "Mars/Olympus"})
    assert response.status_code == 400
    assert "Unknown time zone" in response.json()["detail"]


def test_impossible_date_is_rejected():
    response = client.post("/v1/chart", json={**CHENNAI, "date": "2023-02-30"})
    assert response.status_code == 400


def test_docs_and_spec_are_served():
    assert client.get("/docs/").status_code == 200
    spec = client.get("/openapi.json").json()
    assert spec["info"]["version"] == engine.API_VERSION
    assert "/v1/chart" in spec["paths"]


def test_body_that_is_not_utf8_is_rejected():
    # Found by the contract tests: Connexion raised a 500 for undecodable bodies.
    response = client.post("/v1/chart", content=b"\xff", headers={"Content-Type": "application/json"})
    assert response.status_code == 400


def test_empty_on_date_is_rejected():
    # Found by the contract tests: "" used to be treated as "no date".
    response = client.post("/v1/dasha/vimshottari", json={**CHENNAI, "on_date": ""})
    assert response.status_code == 400
