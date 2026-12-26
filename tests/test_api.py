"""API tests.

The reference chart (Chennai, 1996-12-07 10:34 IST) is PyJHora's own
documented example; its ascendant is Capricorn.
"""

import datetime as dt
import itertools
import threading
from concurrent.futures import ThreadPoolExecutor

import pytest

from app import engine
from app.main import create_app

# Response validation on: every test also checks responses against spec/openapi.yaml.
client = create_app(validate_responses=True).test_client()

CHART = "/v1/charts:calculate"
TRANSITS = "/v1/transits:calculate"
DASHAS = "/v1/dashas:calculate"
ANNUAL = "/v1/annualCharts:calculate"


def moment(year, month, day, hours, minutes, lat=13.0878, lng=80.2785, **zone):
    """A request body for a local moment at a place. Pass time_zone=... or utc_offset=..."""
    when = {"year": year, "month": month, "day": day, "hours": hours, "minutes": minutes}
    if "time_zone" in zone:
        when["timeZone"] = {"id": zone["time_zone"]}
    if "utc_offset" in zone:
        when["utcOffset"] = zone["utc_offset"]
    return {"dateTime": when, "location": {"latitude": lat, "longitude": lng}}


CHENNAI = {**moment(1996, 12, 7, 10, 34, time_zone="Asia/Kolkata"), "placeName": "Chennai"}
DELHI_2024 = {"lat": 28.61, "lng": 77.21, "utc_offset": "19800s"}


def post(path, body):
    response = client.post(path, json=body)
    assert response.status_code == 200, response.text
    return response.json()


def error(path, body):
    response = client.post(path, json=body)
    assert response.status_code == 400, response.text
    assert response.headers["content-type"].startswith("application/json")
    err = response.json()["error"]
    assert err["code"] == 400
    assert err["details"][0]["@type"] == "type.googleapis.com/google.rpc.ErrorInfo"
    return err


def reason(path, body):
    return error(path, body)["details"][0]["reason"]


def with_date_time(**changes):
    return {**CHENNAI, "dateTime": {**CHENNAI["dateTime"], **changes}}


def planet(chart, name):
    return next(p for p in chart["planets"] if p["planet"] == name)


# ------------------------------------------------------------------ service


def test_health():
    assert client.get("/health").json() == {"status": "ok"}


def test_capabilities_list_options():
    caps = client.get("/v1/capabilities").json()
    assert caps["defaultAyanamsa"] == "LAHIRI"
    assert "KP_SENTHIL" in caps["ayanamsas"]
    assert 9 in caps["divisionalChartFactors"]
    assert caps["dashaSystems"] == ["VIMSHOTTARI"]
    assert caps["nodeTypes"] == ["TRUE_NODE", "MEAN_NODE"] and caps["defaultNodeType"] == "TRUE_NODE"
    assert caps["planets"][0] == "SUN" and caps["signs"][11] == "PISCES"
    assert len(caps["nakshatras"]) == 27


# ------------------------------------------------------------------- charts


def test_reference_chart():
    chart = post(CHART, CHENNAI)

    assert chart["input"]["utcOffset"] == "19800s"
    assert chart["input"]["dateTime"] == CHENNAI["dateTime"]
    assert chart["input"]["placeName"] == "Chennai"
    assert chart["ayanamsa"]["ayanamsa"] == "LAHIRI"
    assert chart["ayanamsa"]["degrees"] == pytest.approx(23.814, abs=0.01)

    asc = chart["ascendant"]
    assert asc["sign"] == "CAPRICORN"
    assert asc["degreeInSign"] == pytest.approx(22.446, abs=0.01)

    expected = {
        "SUN": ("SCORPIO", 21.565, 11),
        "MOON": ("LIBRA", 6.960, 10),
        "MARS": ("LEO", 25.540, 8),
        "MERCURY": ("SAGITTARIUS", 9.936, 12),
        "JUPITER": ("SAGITTARIUS", 25.828, 12),
        "VENUS": ("LIBRA", 23.717, 10),
        "SATURN": ("PISCES", 6.807, 3),
        "RAHU": ("VIRGO", 11.701, 9),
        "KETU": ("PISCES", 11.701, 3),
    }
    assert [p["planet"] for p in chart["planets"]] == list(expected)
    for name, (sign, degree, house) in expected.items():
        p = planet(chart, name)
        assert p["sign"] == sign, name
        assert p["degreeInSign"] == pytest.approx(degree, abs=0.01), name
        assert p["house"] == house, name

    moon = planet(chart, "MOON")
    assert (moon["nakshatra"], moon["pada"]) == ("SWATI", 1)
    assert chart["panchanga"]["tithi"] == {"number": 27, "paksha": "KRISHNA", "day": "DWADASHI"}
    assert chart["panchanga"]["moonNakshatra"] == "SWATI"


def test_navamsa():
    chart = post(CHART, {**CHENNAI, "divisionalChartFactors": [9]})
    [d9] = chart["divisionalCharts"]
    assert d9["factor"] == 9
    assert d9["ascendant"]["sign"] == "CANCER"
    signs = {p["planet"]: p["sign"] for p in d9["planets"]}
    assert signs["SUN"] == "CAPRICORN"
    assert signs["MOON"] == "SAGITTARIUS"


def test_divisional_charts_default_sorted_and_deduplicated():
    assert [d["factor"] for d in post(CHART, CHENNAI)["divisionalCharts"]] == [1, 9]
    chart = post(CHART, {**CHENNAI, "divisionalChartFactors": [10, 1, 10]})
    assert [d["factor"] for d in chart["divisionalCharts"]] == [1, 10]


def test_unspecified_ayanamsa_means_default():
    chart = post(CHART, {**CHENNAI, "ayanamsa": "AYANAMSA_UNSPECIFIED"})
    assert chart["ayanamsa"]["ayanamsa"] == "LAHIRI"


def test_nakshatra_boundaries_are_consistent():
    chart = post(CHART, CHENNAI)
    for p in chart["planets"]:
        span = 360 / 27
        assert p["nakshatraIndex"] == int(p["siderealLongitude"] // span)
        assert p["signIndex"] * 30 + p["degreeInSign"] == pytest.approx(p["siderealLongitude"])
        assert 1 <= p["pada"] <= 4


def test_fixed_offset_matches_iana_zone():
    by_zone = post(CHART, CHENNAI)
    by_offset = post(CHART, moment(1996, 12, 7, 10, 34, utc_offset="19800s"))
    assert by_zone["planets"] == by_offset["planets"]
    assert by_offset["input"]["utcOffset"] == "19800s"


def test_historical_india_offset_applied():
    # India used +06:30 war time in 1943.
    chart = post(CHART, with_date_time(year=1943, month=6, day=1))
    assert chart["input"]["utcOffset"] == "23400s"


@pytest.mark.parametrize("mode", [engine.ayanamsa_enum(m) for m in engine.SUPPORTED_AYANAMSAS])
def test_every_supported_ayanamsa_calculates(mode):
    chart = post(CHART, {**CHENNAI, "ayanamsa": mode})
    assert chart["ayanamsa"]["ayanamsa"] == mode
    assert 15 < chart["ayanamsa"]["degrees"] < 30


def test_transits_show_saturn_retrograde_in_august_2024():
    sky = post(TRANSITS, moment(2024, 8, 1, 12, 0, **DELHI_2024))
    assert planet(sky, "SATURN")["retrograde"] is True
    assert planet(sky, "SATURN")["sign"] == "AQUARIUS"


@pytest.mark.parametrize(
    ("when", "body", "retrograde"),
    [
        # Retrograde stations from published ephemerides; each moment is well inside the period.
        (moment(1985, 3, 21, 6, 15, 51.5072, -0.1276, time_zone="Europe/London"), "VENUS", True),  # 9 Mar-21 Apr 1985
        (
            moment(2001, 7, 4, 23, 50, 40.7128, -74.006, time_zone="America/New_York"),
            "MARS",
            True,
        ),  # 11 May-19 Jul 2001
        (
            moment(1972, 10, 15, 4, 5, -33.8688, 151.2093, time_zone="Australia/Sydney"),
            "SATURN",
            True,
        ),  # Sep 1972-Jan 1973
        (moment(2010, 1, 15, 12, 0, **DELHI_2024), "MARS", True),  # 20 Dec 2009-10 Mar 2010
        (moment(2024, 8, 1, 12, 0, **DELHI_2024), "JUPITER", False),  # direct until 9 Oct 2024
        (moment(2024, 12, 1, 12, 0, **DELHI_2024), "SATURN", False),  # direct again from 15 Nov 2024
    ],
)
def test_retrograde_follows_the_planets_motion(when, body, retrograde):
    assert planet(post(CHART, when), body)["retrograde"] is retrograde


def test_nodes_move_together():
    for when in (CHENNAI, moment(2010, 1, 15, 12, 0, **DELHI_2024)):
        chart = post(CHART, when)
        assert planet(chart, "RAHU")["retrograde"] == planet(chart, "KETU")["retrograde"]
    assert planet(post(CHART, CHENNAI), "RAHU")["retrograde"] is True


def _d1(sun, **others):
    """A rasi chart as PyJHora lists it, from absolute longitudes."""
    rows = [["L", (0, 0.0)], [0, (int(sun // 30), sun % 30)]]
    for body in range(1, 9):
        lon = others.get(str(body), (sun + 90) % 360)
        rows.append([body, (int(lon // 30), lon % 30)])
    return rows


def test_combustion_orbs():
    # Mercury: 14 degrees (12 when retrograde); Mars 17; Venus 10 (8 when retrograde).
    assert engine._combust(_d1(100, **{"3": 113.5}), set()) == {3}
    assert engine._combust(_d1(100, **{"3": 113.5}), {3}) == set()
    assert engine._combust(_d1(100, **{"2": 116.5}), set()) == {2}
    assert engine._combust(_d1(100, **{"5": 109}), {5}) == set()
    # Across 0 degrees Aries.
    assert engine._combust(_d1(355, **{"5": 3}), set()) == {5}


def test_node_type_true_by_default_and_mean_on_request():
    true_chart = post(CHART, CHENNAI)
    mean_chart = post(CHART, {**CHENNAI, "nodeType": "MEAN_NODE"})
    assert true_chart["nodeType"] == "TRUE_NODE"
    assert post(CHART, {**CHENNAI, "nodeType": "NODE_TYPE_UNSPECIFIED"})["nodeType"] == "TRUE_NODE"
    assert mean_chart["nodeType"] == "MEAN_NODE"
    rahu_true, rahu_mean = planet(true_chart, "RAHU"), planet(mean_chart, "RAHU")
    # Mean node for 7 Dec 1996 (Lahiri), checked against the Swiss Ephemeris and freeastrologyapi.com.
    assert rahu_mean["siderealLongitude"] == pytest.approx(160.554, abs=0.01)
    assert 0.5 < abs(rahu_true["siderealLongitude"] - rahu_mean["siderealLongitude"]) < 2.5
    ketu = planet(mean_chart, "KETU")["siderealLongitude"]
    assert (ketu - rahu_mean["siderealLongitude"]) % 360 == pytest.approx(180, abs=1e-6)
    # The other planets don't change.
    assert planet(true_chart, "MOON") == planet(mean_chart, "MOON")


def test_mean_nodes_are_always_retrograde():
    # 15 Aug 1990: the true node was moving forward; the mean node never does.
    when = moment(1990, 8, 15, 15, 45, 27.7172, 85.324, time_zone="Asia/Kathmandu")
    assert planet(post(CHART, when), "RAHU")["retrograde"] is False
    mean = post(CHART, {**when, "nodeType": "MEAN_NODE"})
    assert planet(mean, "RAHU")["retrograde"] is planet(mean, "KETU")["retrograde"] is True


def test_node_type_does_not_leak_between_requests():
    post(CHART, {**CHENNAI, "nodeType": "MEAN_NODE"})
    assert planet(post(TRANSITS, CHENNAI), "RAHU") == planet(post(CHART, CHENNAI), "RAHU")
    assert post(TRANSITS, {**CHENNAI, "nodeType": "MEAN_NODE"})["nodeType"] == "MEAN_NODE"


def test_hora_is_traditional_parashara():
    chart = post(CHART, {**CHENNAI, "divisionalChartFactors": [1, 2]})
    d1 = {p["planet"]: p for p in chart["planets"]}
    d2 = chart["divisionalCharts"][1]
    assert d2["factor"] == 2
    for p in d2["planets"]:
        sign, deg = d1[p["planet"]]["signIndex"], d1[p["planet"]]["degreeInSign"]
        odd = sign % 2 == 0  # Aries (index 0) is an odd sign
        sun_half = (deg < 15) == odd
        assert p["sign"] == ("LEO" if sun_half else "CANCER"), p


def test_combustion_near_conjunction():
    # Mercury was within a degree of the Sun around 30 Sep 2024.
    assert planet(post(TRANSITS, moment(2024, 9, 30, 12, 0, **DELHI_2024)), "MERCURY")["combust"] is True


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
            latitude=13.0878,
            longitude=80.2785,
            timezone="Asia/Kolkata",
            ayanamsa="TRUE_PUSHYA",
        )
        result["chart"] = engine.chart(query)

    thread = threading.Thread(target=work)
    thread.start()
    thread.join()
    assert result["flags"] & swe.FLG_SWIEPH and not result["flags"] & swe.FLG_MOSEPH
    assert result["chart"]["ascendant"]["sign"] == "CAPRICORN"


def test_parallel_requests_with_different_ayanamsas_do_not_interfere():
    modes = ["LAHIRI", "KP", "RAMAN", "FAGAN", "YUKTESHWAR"] * 8
    serial = {m: planet(post(CHART, {**CHENNAI, "ayanamsa": m}), "SUN")["siderealLongitude"] for m in set(modes)}

    def sun(mode):
        return mode, planet(post(CHART, {**CHENNAI, "ayanamsa": mode}), "SUN")["siderealLongitude"]

    with ThreadPoolExecutor(max_workers=10) as pool:
        for mode, value in pool.map(sun, modes):
            assert value == serial[mode], mode


# -------------------------------------------------------------------- dasha

VIMSHOTTARI = {**CHENNAI, "system": "VIMSHOTTARI"}


def test_vimshottari_maha_dashas_span_120_years():
    dasha = post(DASHAS, {**VIMSHOTTARI, "levels": 1})
    assert dasha["system"] == "VIMSHOTTARI"
    lords = [p["lords"][0] for p in dasha["periods"]]
    assert lords == ["RAHU", "JUPITER", "SATURN", "MERCURY", "KETU", "VENUS", "SUN", "MOON", "MARS"]
    assert sum(p["durationYears"] for p in dasha["periods"]) == pytest.approx(120)
    assert dasha["balanceAtBirth"] == {"years": 17, "months": 7, "days": 7}
    for earlier, later in zip(dasha["periods"], dasha["periods"][1:]):
        assert earlier["endTime"] == later["startTime"]
    assert dasha["activePeriods"] == []


def test_period_times_are_utc():
    # The same instant as local India time and as UTC must give identical timestamps.
    by_zone = post(DASHAS, {**VIMSHOTTARI, "levels": 1})["periods"]
    as_utc = {**VIMSHOTTARI, **moment(1996, 12, 7, 5, 4, utc_offset="0s"), "levels": 1}
    assert post(DASHAS, as_utc)["periods"] == by_zone
    assert all(p["startTime"].endswith("Z") for p in by_zone)


@pytest.mark.skipif(not engine.HAS_EPHEMERIS_FILES, reason="exact times need Swiss Ephemeris files")
def test_period_start_time_value():
    # PyJHora's local start 1996-07-15 12:22:03 IST is 06:52:03 UTC.
    assert post(DASHAS, {**VIMSHOTTARI, "levels": 1})["periods"][0]["startTime"] == "1996-07-15T06:52:03Z"


def test_vimshottari_levels():
    assert len(post(DASHAS, {**VIMSHOTTARI, "levels": 2})["periods"]) == 81
    assert len(post(DASHAS, {**VIMSHOTTARI, "levels": 3})["periods"]) == 729
    assert len(post(DASHAS, VIMSHOTTARI)["periods"]) == 81  # default


def test_active_periods_contain_the_date_and_match_the_timeline():
    dasha = post(DASHAS, {**VIMSHOTTARI, "levels": 3, "referenceDate": {"year": 2026, "month": 12, "day": 14}})
    active = dasha["activePeriods"]
    assert [p["lords"] for p in active] == [["JUPITER"], ["JUPITER", "MOON"], ["JUPITER", "MOON", "VENUS"]]
    assert [p["durationYears"] for p in active] == pytest.approx([16, 16 * 10 / 120, 16 * 10 * 20 / 14400])
    for period in active:
        assert period["startTime"] <= "2026-12-14T06:30:00Z" <= period["endTime"]
    timeline = {tuple(p["lords"]): p for p in dasha["periods"]}
    assert active[2] == timeline[("JUPITER", "MOON", "VENUS")]


# ------------------------------------------------------------ annual charts


def utc(value):
    return dt.datetime.fromisoformat(value)


def test_annual_chart_2026():
    chart = post(ANNUAL, {**CHENNAI, "year": 2026})
    assert (chart["year"], chart["age"]) == (2026, 30)
    # The Sun is back at its birth longitude at the solar return.
    birth_sun = planet(post(CHART, CHENNAI), "SUN")["siderealLongitude"]
    assert abs(planet(chart, "SUN")["siderealLongitude"] - birth_sun) < 0.001
    # 8 Dec 2026, about 03:10 in Chennai: before sunrise.
    assert abs(utc(chart["startTime"]) - dt.datetime(2026, 12, 7, 21, 40, 10, tzinfo=dt.UTC)) < dt.timedelta(minutes=5)
    assert dt.timedelta(days=365) < utc(chart["endTime"]) - utc(chart["startTime"]) < dt.timedelta(days=366)
    assert chart["daytime"] is False
    assert chart["ascendant"]["sign"] == "LIBRA"
    # Muntha: birth ascendant (Capricorn) + 30 signs = Cancer, the 10th from Libra.
    assert chart["muntha"] == {"sign": "CANCER", "signIndex": 3, "house": 10}
    assert [o["role"] for o in chart["officials"]] == [
        "MUNTHA_LORD",
        "BIRTH_ASCENDANT_LORD",
        "YEAR_ASCENDANT_LORD",
        "TRI_RASI_LORD",
        "SUN_MOON_SIGN_LORD",
    ]
    assert [o["planet"] for o in chart["officials"]] == ["MOON", "SATURN", "VENUS", "SATURN", "MARS"]
    # Mars is the only official with a friendly aspect on the ascendant.
    assert chart["yearLord"] == "MARS"
    assert [p["house"] for p in chart["planets"]][:3] == [2, 2, 11]


def test_annual_chart_year_lord_is_an_official():
    for year in range(2020, 2031):
        chart = post(ANNUAL, {**CHENNAI, "year": year})
        assert chart["yearLord"] in {o["planet"] for o in chart["officials"]}
        assert chart["muntha"]["signIndex"] == (9 + year - 1996) % 12


def test_annual_chart_of_birth_year_is_the_birth_chart():
    annual = post(ANNUAL, {**CHENNAI, "year": 1996})
    birth = post(CHART, CHENNAI)
    assert annual["age"] == 0
    assert annual["ascendant"]["sign"] == birth["ascendant"]["sign"] == annual["muntha"]["sign"]
    assert utc(annual["startTime"]) == dt.datetime(1996, 12, 7, 5, 4, tzinfo=dt.UTC)


def test_consecutive_years_join_up():
    this_year = post(ANNUAL, {**CHENNAI, "year": 2026})
    next_year = post(ANNUAL, {**CHENNAI, "year": 2027})
    assert this_year["endTime"] == next_year["startTime"]


def test_mudda_dasha_covers_the_year():
    chart = post(ANNUAL, {**CHENNAI, "year": 2026})
    periods = chart["muddaDashaPeriods"]
    assert len(periods) == 9
    assert periods[0]["lords"] == ["MOON"]
    assert abs(sum(p["durationYears"] for p in periods) - 1) < 1e-5
    for a, b in itertools.pairwise(periods):
        assert a["endTime"] == b["startTime"]
    # Like a birth timeline, the first period starts with a balance, before the year starts.
    assert utc(periods[0]["startTime"]) <= utc(chart["startTime"]) <= utc(periods[0]["endTime"])
    deeper = post(ANNUAL, {**CHENNAI, "year": 2026, "dashaLevels": 2})["muddaDashaPeriods"]
    assert len(deeper) == 81 and deeper[0]["lords"] == ["MOON", "MOON"]


def test_annual_divisional_charts():
    chart = post(ANNUAL, {**CHENNAI, "year": 2026, "divisionalChartFactors": [9, 1, 9]})
    assert [d["factor"] for d in chart["divisionalCharts"]] == [1, 9]
    assert [d["factor"] for d in post(ANNUAL, {**CHENNAI, "year": 2026})["divisionalCharts"]] == [1]


# --------------------------------------------------------------- validation


@pytest.mark.parametrize(
    "body",
    [
        {**CHENNAI, "location": {"latitude": 91, "longitude": 0}},
        {**CHENNAI, "divisionalChartFactors": [13]},
        {**CHENNAI, "ayanamsa": "NOT_A_MODE"},
        {**CHENNAI, "ayanamsa": "KP-SENTHIL"},  # PyJHora's spelling, not the API enum
        {**CHENNAI, "unknownField": 1},
        with_date_time(hours=25),
        with_date_time(month=13),
        with_date_time(utcOffset="5.5"),
        {"location": CHENNAI["location"]},
    ],
)
def test_schema_violations_are_invalid_argument(body):
    err = error(CHART, body)
    assert err["status"] == "INVALID_ARGUMENT"
    assert err["details"][0]["reason"] == "INVALID_REQUEST"


@pytest.mark.parametrize(
    "path, body, expected",
    [
        (CHART, with_date_time(timeZone={"id": "Mars/Olympus"}), "TIME_ZONE_UNKNOWN"),
        (CHART, with_date_time(utcOffset="19800s"), "TIME_ZONE_CONFLICT"),
        (CHART, moment(1996, 12, 7, 10, 34), "TIME_ZONE_MISSING"),
        (CHART, moment(1996, 12, 7, 10, 34, utc_offset="54000s"), "UTC_OFFSET_OUT_OF_RANGE"),
        (CHART, with_date_time(month=2, day=30), "INVALID_DATE_TIME"),
        (DASHAS, {**VIMSHOTTARI, "referenceDate": {"year": 2026, "month": 2, "day": 30}}, "INVALID_DATE_TIME"),
        (DASHAS, {**CHENNAI, "system": "DASHA_SYSTEM_UNSPECIFIED"}, "DASHA_SYSTEM_MISSING"),
        (DASHAS, CHENNAI, "INVALID_REQUEST"),  # system is required
        (ANNUAL, CHENNAI, "INVALID_REQUEST"),  # year is required
        (ANNUAL, {**CHENNAI, "year": 1995}, "YEAR_OUT_OF_RANGE"),
        (ANNUAL, {**CHENNAI, "year": 2147}, "YEAR_OUT_OF_RANGE"),
    ],
)
def test_semantic_errors_have_reasons(path, body, expected):
    err = error(path, body)
    assert err["status"] == "INVALID_ARGUMENT"
    assert err["details"][0]["reason"] == expected
    assert err["details"][0]["domain"] == "pyjhora-api.vedic-cloud.github.io"


def test_unknown_time_zone_reports_it():
    err = error(CHART, with_date_time(timeZone={"id": "Mars/Olympus"}))
    assert err["message"] == "Unknown time zone: 'Mars/Olympus'"
    assert err["details"][0]["metadata"] == {"timeZone": "Mars/Olympus"}


@pytest.mark.skipif(engine.HAS_EPHEMERIS_FILES, reason="TRUE_* ayanamsas are available with ephemeris files")
def test_true_ayanamsa_unavailable_without_files():
    assert reason(CHART, {**CHENNAI, "ayanamsa": "TRUE_PUSHYA"}) == "AYANAMSA_UNAVAILABLE"


def test_framework_errors_use_google_format():
    missing = client.get("/v1/nowhere")
    assert missing.status_code == 404
    assert missing.json()["error"]["status"] == "NOT_FOUND"
    wrong_method = client.get(CHART)
    assert wrong_method.status_code == 405
    assert wrong_method.headers["allow"] == "POST"
    assert wrong_method.json()["error"]["details"][0]["reason"] == "METHOD_NOT_ALLOWED"
    not_json = client.post(CHART, content=b"x", headers={"Content-Type": "text/plain"})
    assert not_json.status_code == 415
    assert not_json.json()["error"]["details"][0]["reason"] == "UNSUPPORTED_MEDIA_TYPE"


def test_percent_encoded_colon_is_accepted():
    response = client.post("/v1/charts%3Acalculate", json=CHENNAI)
    assert response.status_code == 200


def test_docs_and_spec_are_served():
    assert client.get("/docs/").status_code == 200
    spec = client.get("/openapi.json").json()
    assert spec["info"]["version"] == engine.API_VERSION
    assert {"/v1/charts:calculate", "/v1/transits:calculate", "/v1/dashas:calculate"} <= set(spec["paths"])


def test_body_that_is_not_utf8_is_rejected():
    # Found by the contract tests: Connexion raised a 500 for undecodable bodies.
    response = client.post(CHART, content=b"\xff", headers={"Content-Type": "application/json"})
    assert response.status_code == 400
    assert response.json()["error"]["status"] == "INVALID_ARGUMENT"
