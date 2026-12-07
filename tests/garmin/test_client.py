import json
from datetime import date
from pathlib import Path

import pytest
from garminconnect import (
    GarminConnectAuthenticationError,
    GarminConnectConnectionError,
    GarminConnectNotFoundError,
    GarminConnectTooManyRequestsError,
)

from coach.garmin.client import GarminClient
from coach.garmin.port import (
    ActivitySummary,
    FakeGarminClient,
    GarminAuthRequired,
    GarminRateLimited,
    GarminRejected,
    GarminUnavailable,
    Metrics,
    NightRest,
    ShoeActivitySummary,
)

FIXTURES = Path(__file__).parent.parent / "fixtures" / "garmin"
FIXTURE_EXPECTED_THRESHOLD = 286  # round(1000 / 3.5)
FIXTURE_EXPECTED_REST = 49


def load(name):
    """Charge une fixture ; les listes sont enveloppées dans {"data": [...]}."""
    d = json.loads((FIXTURES / f"{name}.json").read_text(encoding="utf-8"))
    return d["data"] if "data" in d else d


class FakeLib:
    """Imite `garminconnect.Garmin` : réponses fixes, ou exception à lever."""

    def __init__(self, responses=None, error=None):
        self.responses = responses if responses is not None else {}
        self.error = error
        self.calls = 0
        self.seen: list[tuple] = []

    def _answer(self, name, *args, **kwargs):
        self.calls += 1
        self.seen.append((name, args, kwargs))
        if self.error is not None:
            raise self.error
        return self.responses.get(name, {})

    def __getattr__(self, name):
        if name.startswith("_"):
            raise AttributeError(name)
        def method(*a, **k):
            return self._answer(name, *a, **k)

        method.__name__ = name  # comme une vraie méthode liée (nom repris par le journal)
        return method

    def today(self):
        return date(2026, 10, 27)


def full_lib():
    return FakeLib(
        {
            "get_max_metrics_latest": load("max_metrics_latest"),
            "get_lactate_threshold": load("lactate_threshold"),
            "get_heart_rates": load("heart_rates"),
            "get_heart_rate_zones_v2": load("heart_rate_zones_v2"),
            "get_race_predictions": load("race_predictions"),
            "get_activities_by_date": load("activities"),
            "upload_workout": load("workout_response"),
            "schedule_workout": load("schedule_response"),
        }
    )


def test_metrics_parsing_from_fixtures():
    m = GarminClient(full_lib()).metrics()
    assert m.threshold_pace_s_km == FIXTURE_EXPECTED_THRESHOLD
    assert m.hr_rest == FIXTURE_EXPECTED_REST
    assert m.vo2max == 52.3
    assert m.threshold_hr == 168
    assert m.hr_max == 187
    assert m.pred_10k_s == 2880
    assert (m.pred_5k_s, m.pred_10k_s, m.pred_half_s, m.pred_marathon_s) == (1380, 2880, 6400, 13500)
    assert not hasattr(m, "hr_zones")


def test_metrics_pace_with_speed_in_m_per_s():
    lib = full_lib()
    lib.responses["get_lactate_threshold"] = {"speed_and_heart_rate": {"speed": 4.0}}
    assert GarminClient(lib).metrics().threshold_pace_s_km == 250


def test_metrics_tolerates_missing_data():
    m = GarminClient(FakeLib()).metrics()
    assert m == Metrics()
    assert m.threshold_pace_s_km is None


def test_metrics_tolerates_odd_shapes():
    lib = FakeLib(
        {
            "get_max_metrics_latest": [],
            "get_lactate_threshold": {"speed_and_heart_rate": {"speed": None}},
            "get_heart_rates": None,
            "get_heart_rate_zones_v2": [{"sport": "RUNNING", "zone1Floor": 100}],
            "get_race_predictions": [{"time10K": "x"}],
        }
    )
    m = GarminClient(lib).metrics()
    assert m.hr_rest is None and m.threshold_pace_s_km is None and m.pred_10k_s is None


def test_hr_rest_falls_back_to_daily_value():
    lib = full_lib()
    lib.responses["get_heart_rates"] = {"restingHeartRate": 48, "lastSevenDaysAvgRestingHeartRate": None}
    assert GarminClient(lib).metrics().hr_rest == 48


def test_hr_rest_ignores_odd_seven_day_average():
    lib = full_lib()
    lib.responses["get_heart_rates"] = {"restingHeartRate": 48, "lastSevenDaysAvgRestingHeartRate": "x"}
    assert GarminClient(lib).metrics().hr_rest == 48


def test_metrics_missing_endpoint_gives_none():
    class NotFoundLib(FakeLib):
        def get_lactate_threshold(self, **kw):
            raise GarminConnectNotFoundError("404")

    m = GarminClient(NotFoundLib(full_lib().responses)).metrics()
    assert m.threshold_hr is None and m.hr_rest == FIXTURE_EXPECTED_REST


def test_activities_parsing():
    lib = full_lib()
    acts = GarminClient(lib).activities(date(2026, 10, 1), date(2026, 10, 27))
    a = acts[0]
    assert a.type_key == "running" and a.duration_s > 0
    assert a.garmin_id == 20000000002
    assert a.date == date(2026, 10, 25)
    assert (a.duration_s, a.distance_m, a.d_plus_m, a.avg_hr) == (5433, 16050, 212, 148)
    assert acts[1].d_plus_m is None and acts[1].avg_hr is None
    assert lib.seen[0][1] == ("2026-10-01", "2026-10-27")


def test_activities_skips_malformed_entries():
    lib = FakeLib({"get_activities_by_date": [{"activityId": 1}, "x", {"startTimeLocal": "2026-10-01 10:00:00"}]})
    assert GarminClient(lib).activities(date(2026, 10, 1), date(2026, 10, 2)) == []


def test_rate_limit_retries_once_then_raises():
    lib = FakeLib(error=GarminConnectTooManyRequestsError("429"))
    sleeps = []
    with pytest.raises(GarminRateLimited):
        GarminClient(lib, sleep=sleeps.append).activities(date(2026, 10, 1), date(2026, 10, 27))
    assert lib.calls == 2
    assert sleeps == [5]


def test_rate_limit_then_success():
    lib = full_lib()
    original = lib.get_activities_by_date
    state = {"n": 0}

    def flaky(*a, **k):
        state["n"] += 1
        if state["n"] == 1:
            raise GarminConnectTooManyRequestsError("429")
        return original(*a, **k)

    lib.get_activities_by_date = flaky
    assert GarminClient(lib, sleep=lambda s: None).activities(date(2026, 10, 1), date(2026, 10, 2))


def test_auth_error_mapped():
    lib = FakeLib(error=GarminConnectAuthenticationError("401"))
    with pytest.raises(GarminAuthRequired):
        GarminClient(lib).metrics()
    assert lib.calls == 1


def test_connection_error_mapped():
    lib = FakeLib(error=GarminConnectConnectionError("500"))
    with pytest.raises(GarminUnavailable):
        GarminClient(lib).activities(date(2026, 10, 1), date(2026, 10, 2))


def test_today_uses_api_then_falls_back():
    assert GarminClient(FakeLib()).today() == date(2026, 10, 27)

    class NoToday:
        pass

    assert GarminClient(NoToday()).today() == date.today()


def test_write_calls_and_ids():
    lib = full_lib()
    c = GarminClient(lib)
    assert c.upload_workout({"workoutName": "x"}) == 900001
    assert c.schedule(900001, date(2026, 11, 26)) == 700001
    c.reschedule(700001, date(2026, 11, 27))
    c.unschedule(700001)
    c.delete_workout(900001)
    assert [s[0] for s in lib.seen] == [
        "upload_workout", "schedule_workout", "reschedule_workout",
        "unschedule_workout", "delete_workout",
    ]
    assert lib.seen[1][1] == (900001, "2026-11-26")
    assert lib.seen[2][1] == (700001, "2026-11-27")


def test_write_response_without_id_is_unavailable():
    with pytest.raises(GarminUnavailable):
        GarminClient(FakeLib({"upload_workout": {}})).upload_workout({})


# --- authentification -----------------------------------------------------


class FakeGarminCtor:
    """Remplace `coach.garmin.client.Garmin` : consigne les constructions."""

    instances: list = []
    login_result = (None, None)
    login_error = None

    def __init__(self, *a, **kw):
        self.args, self.kw = a, kw
        self.dumped = []
        self.resumed = None
        self.client = self
        FakeGarminCtor.instances.append(self)

    def login(self, tokenstore=None):
        self.login_tokenstore = tokenstore
        if FakeGarminCtor.login_error:
            raise FakeGarminCtor.login_error
        return FakeGarminCtor.login_result

    def resume_login(self, state, code):
        self.resumed = (state, code)
        return None, None

    def dump(self, path):
        self.dumped.append(path)


@pytest.fixture
def ctor(monkeypatch):
    FakeGarminCtor.instances = []
    FakeGarminCtor.login_result = (None, None)
    FakeGarminCtor.login_error = None
    monkeypatch.setattr("coach.garmin.client.Garmin", FakeGarminCtor)
    return FakeGarminCtor


def test_start_login_needs_mfa(ctor, tmp_path):
    ctor.login_result = ("needs_mfa", {"flow": "ios"})
    status, state = GarminClient.start_login("a@b.c", "pw", tmp_path)
    assert status == "needs_mfa" and state == {"flow": "ios"}
    assert ctor.instances[0].kw == {"return_on_mfa": True}
    assert ctor.instances[0].args == ("a@b.c", "pw")


def test_start_login_ok_persists_tokens(ctor, tmp_path):
    status, client = GarminClient.start_login("a@b.c", "pw", tmp_path)
    assert status == "ok" and isinstance(client, GarminClient)
    assert ctor.instances[0].dumped == [str(tmp_path)]


def test_start_login_ignores_saved_tokens(ctor, tmp_path):
    """Les identifiants saisis priment : des tokens enregistrés (périmés ou d'un
    autre compte) ne doivent pas court-circuiter la connexion par mot de passe."""
    GarminClient.start_login("a@b.c", "pw", tmp_path)
    assert ctor.instances[0].login_tokenstore is None
    assert ctor.instances[0].dumped == [str(tmp_path)]


def test_start_login_bad_password(ctor, tmp_path):
    ctor.login_error = GarminConnectAuthenticationError("401")
    with pytest.raises(GarminAuthRequired):
        GarminClient.start_login("a@b.c", "bad", tmp_path)


def test_finish_login(ctor, tmp_path):
    client = GarminClient.finish_login({"flow": "ios"}, "123456", tmp_path)
    assert isinstance(client, GarminClient)
    inst = ctor.instances[0]
    assert inst.resumed == ({"flow": "ios"}, "123456")
    assert inst.dumped == [str(tmp_path)]


def test_from_tokens_requires_auth(ctor, tmp_path):
    ctor.login_error = GarminConnectAuthenticationError("no tokens")
    with pytest.raises(GarminAuthRequired):
        GarminClient.from_tokens(tmp_path)


def test_from_tokens_ok(ctor, tmp_path):
    assert isinstance(GarminClient.from_tokens(tmp_path), GarminClient)


# --- fake -------------------------------------------------------------------


def _act(d):
    return ActivitySummary(
        garmin_id=1, date=d, type_key="running", duration_s=60, distance_m=100, raw={}
    )


def test_fake_workout_lifecycle():
    f = FakeGarminClient()
    assert f.today() == date(2026, 11, 4)
    wid = f.upload_workout({"workoutName": "x"})
    sid = f.schedule(wid, date(2026, 11, 10))
    assert f.calendar == {date(2026, 11, 10): [sid]}
    assert f.schedules[sid] == (wid, date(2026, 11, 10))
    f.reschedule(sid, date(2026, 11, 12))
    assert f.calendar == {date(2026, 11, 12): [sid]}
    f.unschedule(sid)
    f.delete_workout(wid)
    assert f.calendar == {} and f.schedules == {} and f.workouts == {}
    assert f.calls == [
        "upload_workout", "schedule", "reschedule", "unschedule", "delete_workout",
    ]


def test_fake_fail_on_and_reads():
    f = FakeGarminClient(
        activities=[_act(date(2026, 10, 1)), _act(date(2026, 9, 1))],
        fail_on={"schedule", "metrics"},
    )
    wid = f.upload_workout({})
    with pytest.raises(GarminUnavailable):
        f.schedule(wid, date(2026, 11, 10))
    with pytest.raises(GarminUnavailable):
        f.metrics()
    assert f.calls == ["upload_workout"]  # écritures réussies seulement
    assert len(f.activities(date(2026, 10, 1), date(2026, 10, 27))) == 1


@pytest.mark.parametrize("speed,expected", [(0.35, 286), (4.0, 250), (16.0, None), (0.005, None), (0.05, None), (1.0, None)])
def test_pace_plausibility_guard(speed, expected):
    lib = full_lib()
    lib.responses["get_lactate_threshold"] = {"speed_and_heart_rate": {"speed": speed}}
    assert GarminClient(lib).metrics().threshold_pace_s_km == expected


def test_pace_guard_bounds_values():
    from coach.garmin.client import _pace_s_km

    assert _pace_s_km(1000 / 60) is None  # 60 s/km
    assert _pace_s_km(0.05) is None  # 0,5 m/s apres x10 = 2000 s/km


@pytest.mark.parametrize("method,arg", [("unschedule", 7), ("delete_workout", 9)])
def test_write_404_is_noop(method, arg):
    lib = FakeLib(error=GarminConnectNotFoundError("404"))
    getattr(GarminClient(lib), method)(arg)
    assert lib.calls == 1


@pytest.mark.parametrize("method", ["unschedule", "delete_workout"])
def test_write_other_errors_still_mapped(method):
    with pytest.raises(GarminUnavailable):
        getattr(GarminClient(FakeLib(error=GarminConnectConnectionError("500"))), method)(1)
    with pytest.raises(GarminAuthRequired):
        getattr(GarminClient(FakeLib(error=GarminConnectAuthenticationError("401"))), method)(1)


def test_activities_page_parses_like_activities():
    lib = FakeLib({"get_activities": load("activities"), "get_activities_by_date": load("activities")})
    client = GarminClient(lib)
    page = client.activities_page(0, 100)
    assert len(page) == 2
    assert page == client.activities(date(2026, 10, 1), date(2026, 10, 31))
    assert ("get_activities", (0, 100), {}) in lib.seen


def test_activities_page_empty_end():
    assert GarminClient(FakeLib({"get_activities": []})).activities_page(500, 100) == []


def test_personal_records_maps_known_types():
    lib = FakeLib({"get_personal_record": load("personal_records")})
    records = GarminClient(lib).personal_records()
    assert [r.kind for r in records] == ["1k", "5k", "10k", "longest_run"]
    assert all(r.date == date(2025, 5, 4) for r in records)
    by_kind = {r.kind: r for r in records}
    assert by_kind["5k"].garmin_activity_id is None
    assert by_kind["1k"].garmin_activity_id == 20000000010
    assert by_kind["longest_run"].value == 21500.0


def test_fake_activities_page_paginates_newest_first():
    def act(gid, d):
        return ActivitySummary(
            garmin_id=gid, date=d, type_key="running", duration_s=1, distance_m=1, raw={}
        )

    fake = FakeGarminClient(
        activities=[
            act(1, date(2026, 10, 1)),
            act(3, date(2026, 10, 3)),
            act(2, date(2026, 10, 2)),
        ]
    )
    assert [a.garmin_id for a in fake.activities_page(0, 2)] == [3, 2]
    assert [a.garmin_id for a in fake.activities_page(2, 2)] == [1]
    assert fake.activities_page(4, 2) == []


def test_activities_page_ignores_non_finite_values():
    """NaN/Infinity d'une seule activité ne doivent pas faire échouer toute la page."""
    raw = [
        {"activityId": 1, "startTimeLocal": "2026-10-01 10:00:00", "activityType": {"typeKey": "running"},
         "duration": float("nan"), "distance": float("inf"), "elevationGain": float("-inf"),
         "averageHR": float("nan")},
        {"activityId": 2, "startTimeLocal": "2026-10-02 10:00:00", "duration": 3600, "distance": 10000,
         "averageHR": "n/a"},
    ]
    page = GarminClient(FakeLib({"get_activities": raw})).activities_page(0, 100)
    assert [a.garmin_id for a in page] == [1, 2]
    a = page[0]
    assert (a.duration_s, a.distance_m, a.d_plus_m, a.avg_hr) == (0, 0, None, None)
    assert page[1].avg_hr is None


def test_activities_page_skips_non_finite_id():
    raw = [{"activityId": float("nan"), "startTimeLocal": "2026-10-01 10:00:00"}]
    assert GarminClient(FakeLib({"get_activities": raw})).activities_page(0, 100) == []


SPLITS = load("activity_splits")


def client_with(splits):
    return GarminClient(FakeLib({"get_activity_splits": splits}))


def test_activity_laps_workout_maps_step_orders():
    laps = client_with(SPLITS["workout"]).activity_laps(1)
    assert [l.index for l in laps] == list(range(len(laps)))
    assert all(l.step_order is not None for l in laps)
    assert laps[0].avg_pace_s_km == pytest.approx(1000 / SPLITS["workout"]["lapDTOs"][0]["averageSpeed"])


def test_activity_laps_workout_step_order_is_index_plus_one():
    laps = client_with(SPLITS["workout"]).activity_laps(1)
    assert [l.step_order for l in laps] == [1, 2, 3, 2, 3, 5]


def test_activity_laps_free_run_has_no_step_order():
    assert all(l.step_order is None for l in client_with(SPLITS["free"]).activity_laps(2))


def test_activity_laps_zero_distance_has_no_pace():
    laps = client_with({"lapDTOs": [{"duration": 60, "distance": 0, "averageSpeed": 0}]}).activity_laps(3)
    assert laps[0].distance_m == 0 and laps[0].avg_pace_s_km is None


def test_activity_laps_skips_malformed_laps():
    splits = {"lapDTOs": [{"duration": "x"}, None, {"duration": 120, "distance": 400, "averageSpeed": 3.5}]}
    laps = client_with(splits).activity_laps(4)
    assert len(laps) == 1 and laps[0].index == 0


def test_activity_laps_passes_id_as_string_and_tolerates_missing_list():
    lib = FakeLib({"get_activity_splits": {"lapDTOs": "x"}})
    assert GarminClient(lib).activity_laps(5) == []
    assert lib.seen[0] == ("get_activity_splits", ("5",), {})


def test_fake_activity_laps():
    from coach.garmin.port import LapSummary

    lap = LapSummary(index=0, duration_s=60, distance_m=200)
    fake = FakeGarminClient(laps={7: [lap]})
    assert fake.activity_laps(7) == [lap] and fake.activity_laps(8) == []
    with pytest.raises(GarminUnavailable):
        FakeGarminClient(fail_on={"activity_laps"}).activity_laps(7)


# --- journal de diagnostic --------------------------------------------------


def garmin_log(home):
    return (home / "logs" / "garmin.log").read_text(encoding="utf-8")


def _trace_on():
    from coach.config import Settings, save_settings

    save_settings(Settings(trace_garmin=True))


def test_call_traces_method_params_and_response(coach_home):
    _trace_on()
    GarminClient(FakeLib({"get_activities": load("activities")})).activities_page(0, 20)
    log = garmin_log(coach_home)
    assert '"method": "get_activities"' in log and "20" in log and "réponse" in log


def test_long_response_truncated(coach_home):
    _trace_on()
    GarminClient(FakeLib({"get_activities": [{"x": "a" * 30_000}]})).activities_page(0, 1)
    assert "tronqué" in garmin_log(coach_home)


def test_rate_limit_retry_and_error_traced(coach_home):
    _trace_on()
    lib = FakeLib(error=GarminConnectTooManyRequestsError("429"))
    with pytest.raises(GarminRateLimited):
        GarminClient(lib, sleep=lambda s: None).activities_page(0, 1)
    log = garmin_log(coach_home)
    assert "nouvelle tentative" in log and "erreur" in log


def test_login_never_logs_credentials(ctor, coach_home):
    _trace_on()
    ctor.login_error = GarminConnectAuthenticationError("401")
    with pytest.raises(GarminAuthRequired):
        GarminClient.start_login("moi@exemple.fr", "MotDePasse!", coach_home / "tok")
    GarminClient.finish_login({"flow": "ios"}, "987654", coach_home / "tok")
    log = garmin_log(coach_home)
    assert "connexion" in log
    for secret in ("MotDePasse!", "moi@exemple.fr", "987654", "ios", str(coach_home / "tok")):
        assert secret not in log


def test_course_points_summarized_in_trace(coach_home):
    _trace_on()
    points = [{"latitude": 48.0, "longitude": 6.0, "elevation": 200.0, "distance": i} for i in range(2700)]
    course = {"courseName": "Ma boucle", "geoPoints": points}
    GarminClient(FakeLib({"create_course": {"courseId": 1}})).create_course(course)
    log = garmin_log(coach_home)
    assert '"Ma boucle"' in log and "[2700 éléments]" in log
    assert log.count('"latitude"') == 0 and len(log.splitlines()) < 50
    assert len(course["geoPoints"]) == 2700  # l'appel lui-même reçoit le parcours complet


def test_no_garmin_trace_when_disabled(coach_home):
    GarminClient(FakeLib({"get_activities": []})).activities_page(0, 1)
    assert not (coach_home / "logs" / "garmin.log").exists()


def test_response_body_keys_are_masked(coach_home):
    _trace_on()
    GarminClient(FakeLib({"get_activities": [{"oauth2_token": "SECRET-TOK", "ok": 1}]})).activities_page(0, 1)
    log = garmin_log(coach_home)
    assert "SECRET-TOK" not in log and "oauth2_token" in log


def test_night_rest_worn_night():
    lib = FakeLib({"get_heart_rates": {"restingHeartRate": 46},
                   "get_sleep_data": {"dailySleepDTO": {"sleepTimeSeconds": 27000}}})
    assert GarminClient(lib).night_rest(date(2026, 11, 20)) == NightRest(hr_rest=46, slept=True)
    assert ("get_heart_rates", ("2026-11-20",), {}) in lib.seen


def test_night_rest_no_sleep():
    lib = FakeLib({"get_heart_rates": {"restingHeartRate": 58},
                   "get_sleep_data": {"dailySleepDTO": {"sleepTimeSeconds": None}}})
    assert GarminClient(lib).night_rest(date(2026, 11, 20)) == NightRest(hr_rest=58, slept=False)


def test_night_rest_missing_data():
    lib = FakeLib({"get_heart_rates": None, "get_sleep_data": None})
    assert GarminClient(lib).night_rest(date(2026, 11, 20)) == NightRest()


# --- parcours (course) ------------------------------------------------------


def test_create_course_returns_course_id():
    lib = FakeLib({"create_course": {"courseId": 533096206}})
    assert GarminClient(lib).create_course({"courseName": "x"}) == 533096206
    assert lib.seen[-1][0] == "create_course" and lib.seen[-1][1] == ({"courseName": "x"},)


def test_create_course_without_id_is_unavailable():
    with pytest.raises(GarminUnavailable):
        GarminClient(FakeLib({"create_course": {}})).create_course({})


class _Response:
    def __init__(self, status_code):
        self.status_code = status_code


def _http_error(status: int) -> GarminConnectConnectionError:
    """Erreur HTTP telle que la lève la bibliothèque : réponse jointe."""
    e = GarminConnectConnectionError(f"Create course client error ({status}): API Error {status}")
    e.response = _Response(status)
    return e


@pytest.mark.parametrize("status", [400, 422])
def test_create_course_client_error_is_rejected(status):
    lib = FakeLib(error=_http_error(status))
    with pytest.raises(GarminRejected):
        GarminClient(lib).create_course({})
    assert lib.calls == 1


@pytest.mark.parametrize(
    "error",
    [GarminConnectConnectionError("Connection timed out"), _http_error(500), _http_error(403)],
    ids=["reseau", "500", "403"],
)
def test_create_course_other_errors_are_not_rejections(error):
    with pytest.raises(GarminUnavailable) as e:
        GarminClient(FakeLib(error=error)).create_course({})
    assert not isinstance(e.value, GarminRejected)


def test_fake_create_course():
    g = FakeGarminClient()
    cid = g.create_course({"courseName": "x"})
    assert g.courses[cid] == {"courseName": "x"} and g.calls == ["create_course"]
    g.fail_on.add("create_course")
    with pytest.raises(GarminUnavailable):
        g.create_course({})


def test_shoes_parses_real_capture():
    lib = FakeLib({"get_gear_list": load("gear_list")})
    shoes = GarminClient(lib).shoes()
    assert [(s.name, s.status, s.distance_m, s.max_distance_m, s.first_use) for s in shoes] == [
        ("ASICS Novablast 6", "active", 17088.5703125, 650000.0, date(2026, 12, 4)),
        ("Hoka Speedgoat", "active", 318696.728515625, 344600.0, date(2026, 8, 25)),
    ]
    # un appel par statut (même réponse renvoyée deux fois par FakeLib : dédoublonnée par uuid)
    assert [k.get("gear_statuses") for n, _, k in lib.seen if n == "get_gear_list"] == [["ACTIVE"], ["RETIRED"]]


def test_shoes_filters_and_normalizes():
    base = {"uuid": "u", "gearType": "SHOES", "status": "ACTIVE", "brand": "B", "model": "M",
            "usageType": "DISTANCE", "maxUsageDistanceMeters": 500000.0, "distanceUsedMeters": 1000.0}
    lib = FakeLib({"get_gear_list": [
        {**base, "uuid": "bike", "gearType": "BIKE"},
        {**base, "uuid": "ret", "status": "RETIRED"},
        {**base, "uuid": "dur", "usageType": "DURATION"},
        {**base, "uuid": "zero", "maxUsageDistanceMeters": 0},
        {**base, "uuid": "named", "name": "Mes rouges"},
        {k: v for k, v in base.items() if k != "uuid"},
    ]})
    by = {s.uuid: s for s in GarminClient(lib).shoes()}
    assert set(by) == {"ret", "dur", "zero", "named"}
    assert by["ret"].status == "retired"
    assert by["dur"].max_distance_m is None and by["zero"].max_distance_m is None
    assert by["named"].name == "Mes rouges" and by["ret"].name == "B M"


def test_shoe_activities_parses_capture():
    lib = FakeLib({"get_gear_activities": load("gear_activities")})
    acts = GarminClient(lib).shoe_activities("9baa738d-927d-4e35-a0a4-fe0fe663974e")
    assert acts == [ShoeActivitySummary(garmin_activity_id=25312620105, date=date(2026, 12, 6),
                                        distance_m=17088.5703125)]
    assert lib.seen[-1][1][0] == "9baa738d-927d-4e35-a0a4-fe0fe663974e"


def test_shoes_maps_connection_errors():
    with pytest.raises(GarminUnavailable):
        GarminClient(FakeLib(error=GarminConnectConnectionError("boom"))).shoes()
