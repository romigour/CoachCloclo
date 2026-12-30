import json
import logging
import sqlite3
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import event, func
from sqlalchemy import select as sa_select
from sqlalchemy.exc import OperationalError

from coach.api.app import create_app
from coach.analysis.zones import Zones, compute_zones, hr_zones
from coach.api.deps import hash_pin, valid_pin, verify_pin
from coach.config import db_path, load_settings, save_settings
from coach.version import app_version
from coach.garmin.port import (
    FakeGarminClient,
    GarminAuthRequired,
    GarminRateLimited,
    GarminUnavailable,
    LapSummary,
    Metrics,
    NightRest,
    PersonalRecordSummary,
    ShoeActivitySummary,
    ShoeSummary,
)
from coach.llm.provider import FakeLLMProvider, LLMError, LLMUsageLimit
from coach.plan import calendar
from coach.plan.models import Activity, AthleteSnapshot, LlmUsage, Race
from coach.services.history import HistoryState, save_state
from coach.services.shoes import refresh_shoes
from coach.services.sync import add_pending_done, load_sync_state
from tests.llm.factories import make_plan, valid_plan_json
from coach.plan.repo import Repo, SchemaTooNew, make_engine, prepare_engine
from coach.storage import switch as switch_mod
from coach.storage.cloud_errors import INVALID_ADDRESS_MSG, CloudUnreachable
from coach.storage.hrana import CloudNetworkError
from coach.storage.libsql_dialect import remote_engine
from coach.storage.source import LocalSource, source_from_settings
from tests.plan.factories import make_activity, make_cycle, make_db_session, zones_rest
from tests.services.test_sync import adjustment_json
from tests.sql_writes import recorded_writes
from tests.storage.fake_hrana import FakeHrana

FIXTURES = Path(__file__).parent.parent / "fixtures" / "gpx"
METRICS = Metrics(hr_max=190, hr_rest=50, threshold_pace_s_km=300)
GOAL_FORM = {
    "type": "trail",
    "distance_km": "42",
    "d_plus_m": "2000",
    "race_date": "2027-02-07",
    "sessions_per_week": "3",
}


class FakeLogin:
    """Remplace GarminClient pour la connexion (MFA obligatoire si demandé)."""

    def __init__(self, mfa: bool):
        self.mfa = mfa
        self.bad = False
        self.seen: list[tuple] = []

    def start_login(self, email, password, tokenstore):
        self.seen.append(("start", email, password))
        if self.bad:
            raise GarminAuthRequired("refusé")
        return ("needs_mfa", {"secret": "state"}) if self.mfa else ("ok", object())

    def finish_login(self, state, code, tokenstore):
        self.seen.append(("finish", state, code))
        return object()


class LimitedLLM:
    def complete(self, system, prompt):
        raise LLMUsageLimit("limite")


class BrokenLLM:
    """Erreur LLM générique (ex. jeton OAuth du CLI expiré, réponse illisible)."""

    def complete(self, system, prompt):
        raise LLMError("Réponse illisible du CLI claude (code 1) : OAuth token has expired")


@pytest.fixture(autouse=True)
def _home(coach_home):
    return coach_home


@pytest.fixture(autouse=True)
def _history_done(_home, repo):
    """Historique déjà importé : POST /api/sync ne lance pas d'import en arrière-plan."""
    save_state(repo, HistoryState(status="done"))


@pytest.fixture
def fake_garmin():
    return FakeGarminClient(metrics=METRICS)


@pytest.fixture
def make_client(repo, fake_garmin):
    def build(*, lan=False, garmin=None, llm=None, login=None, db=None, **kw):
        def garmin_factory():
            if garmin == "auth":
                raise GarminAuthRequired("pas de jetons")
            if garmin == "down":
                raise GarminUnavailable("hors ligne")
            return garmin or fake_garmin

        app = create_app(
            lan=lan,
            garmin_factory=garmin_factory,
            llm_factory=lambda: llm or FakeLLMProvider([]),
            repo=db or repo,
            login_client=login or FakeLogin(False),
            extra_hosts={"testserver"},
            today=lambda: (garmin if isinstance(garmin, FakeGarminClient) else fake_garmin).today(),
            **kw,
        )
        return TestClient(app, headers={"X-Coach": "1"})

    return build


def _create_goal(client, **over):
    return client.post("/api/goals", data={**GOAL_FORM, **over})


def test_post_goal_with_target_time(make_client):
    r = _create_goal(make_client(), target_time="1:50")
    assert r.status_code == 200
    assert (r.json()["proposal_id"], r.json()["needs_generation"]) == (None, True)
    assert (r.json()["goal"]["target_time_s"], r.json()["goal"]["target_source"]) == (6600, "user")


def test_post_goal_empty_target_time_is_claude_mode(make_client):
    r = _create_goal(make_client(), target_time="")
    assert (r.json()["goal"]["target_time_s"], r.json()["goal"]["target_source"]) == (None, "claude")


def test_post_goal_bad_target_time(make_client):
    assert _create_goal(make_client(), target_time="abc").status_code == 422


def _count_garmin(client) -> list[int]:
    """Compte les constructions de client Garmin par l'app."""
    calls: list[int] = []
    inner = client.app.state.garmin_factory

    def factory():
        calls.append(1)
        return inner()

    client.app.state.garmin_factory = factory
    return calls


def test_status_does_not_build_garmin(make_client):
    client = make_client(garmin="down")
    calls = _count_garmin(client)
    r = client.get("/api/status")
    assert r.status_code == 200
    body = r.json()
    assert calls == [] and "garmin" not in body
    assert body["cycle"] is None and body["next_goal"] is None and body["goals"] == []
    assert body["pending_proposal_id"] is None
    assert body["llm_mode"] == "cli"


def test_login_mfa_flow(make_client):
    login = FakeLogin(True)
    client = make_client(login=login)
    r = client.post("/api/garmin/login", json={"email": "a@b.c", "password": "pw"})
    assert r.json()["status"] == "needs_mfa"
    login_id = r.json()["login_id"]
    assert "state" not in r.text and "secret" not in r.text
    r = client.post("/api/garmin/mfa", json={"login_id": login_id, "code": "123456"})
    assert r.json() == {"status": "ok"}
    assert login.seen[-1] == ("finish", {"secret": "state"}, "123456")
    # l'identifiant est à usage unique
    assert client.post("/api/garmin/mfa", json={"login_id": login_id, "code": "1"}).status_code == 422


def test_login_ok_without_mfa(make_client):
    r = make_client().post("/api/garmin/login", json={"email": "a@b.c", "password": "pw"})
    assert r.json() == {"status": "ok"}


def test_mfa_state_expires(make_client):
    now = [0.0]
    client = make_client(login=FakeLogin(True), clock=lambda: now[0])
    login_id = client.post("/api/garmin/login", json={"email": "a", "password": "p"}).json()["login_id"]
    now[0] = 601
    r = client.post("/api/garmin/mfa", json={"login_id": login_id, "code": "1"})
    assert r.status_code == 422 and r.json()["code"] == "mfa_expired"


def test_goal_too_close_returns_422(make_client):
    r = _create_goal(make_client(), race_date="2026-11-10")
    assert r.status_code == 422
    assert "14 jours" in r.json()["detail"]


def test_broken_gpx_returns_422(make_client):
    gpx = (FIXTURES / "broken.gpx").read_bytes()
    r = make_client().post(
        "/api/goals", data=GOAL_FORM, files={"gpx": ("route.gpx", gpx, "application/gpx+xml")}
    )
    assert r.status_code == 422
    assert r.json()["detail"]


def test_goal_with_gpx_created(make_client):
    gpx = (FIXTURES / "climb.gpx").read_bytes()
    r = make_client().post(
        "/api/goals",
        data={**GOAL_FORM, "d_plus_m": "0"},
        files={"gpx": ("route.gpx", gpx, "application/gpx+xml")},
    )
    assert r.status_code == 200
    assert r.json()["goal"]["gpx_summary"] is not None


def test_generate_accept_and_plan(make_client):
    client = make_client(llm=FakeLLMProvider([valid_plan_json(14, 3)]))
    assert client.get("/api/plan").json() == {
        "cycle": None, "goals": [], "horizon": [], "open_injury": None, "weeks": []
    }
    goal = _create_goal(client).json()["goal"]
    assert client.post("/api/cycle/generate").status_code == 200
    assert client.post("/api/cycle/accept").json() == {"status": "ok"}

    plan = client.get("/api/plan").json()
    assert [g["id"] for g in plan["goals"]] == [goal["id"]] and plan["horizon"] == []
    assert plan["cycle"]["plan_accepted"] is True and plan["cycle"]["end_date"] == goal["race_date"]
    assert len(plan["weeks"]) == 14
    week1 = plan["weeks"][0]
    assert week1["week_index"] == 1 and week1["week_monday"] == "2026-11-02"
    assert [s["order"] for s in week1["sessions"]] == [1, 2, 3]
    s = week1["sessions"][0]
    assert s["status"] == "todo" and isinstance(s["steps"], list) and s["steps"][0]["kind"] == "warmup"
    assert s["suggested_day"] and s["scheduled_date"] is None and s["sync_error"] is None
    status = client.get("/api/status").json()
    assert status["next_goal"]["id"] == goal["id"] and status["next_goal"]["priority"] == "principal"
    assert [g["id"] for g in status["goals"]] == [goal["id"]] and status["cycle"]["id"] == plan["cycle"]["id"]


def _accepted_goal(client) -> dict:
    goal = _create_goal(client).json()["goal"]
    client.post("/api/cycle/generate")
    client.post("/api/cycle/accept")
    return goal


def test_patch_goal(make_client):
    client = make_client(llm=FakeLLMProvider([valid_plan_json(14, 3), adjustment_json()]))
    goal = _accepted_goal(client)
    # course avancée au samedi, même semaine : la semaine de la course garde ses 2 séances
    r = client.patch(f"/api/goals/{goal['id']}", json={"race_date": "2027-02-06", "target_time": "5:15"})
    assert r.status_code == 200
    body = r.json()
    assert body["goal"]["target_time_s"] == 18900 and body["goal"]["target_source"] == "user"
    assert body["goal"]["race_date"] == "2027-02-06"
    # plus d'appel à Claude : le plan est marqué à mettre à jour, la mise à jour se lance à la demande
    assert (body["proposal_id"], body["needs_generation"], body["adjust_due"]) == (None, False, True)
    assert client.get("/api/proposals/pending").json() is None
    assert client.get("/api/status").json()["cycle"]["adjust_due"] is True
    assert client.get("/api/plan").json()["cycle"]["adjust_due"] is True
    proposal_id = client.post("/api/cycle/adjust").json()["proposal_id"]
    assert client.get("/api/proposals/pending").json()["id"] == proposal_id
    assert client.get("/api/status").json()["cycle"]["adjust_due"] is False


def test_post_goal_with_notes(make_client):
    r = _create_goal(make_client(), notes="Escaliers")
    assert r.status_code == 200 and r.json()["goal"]["notes"] == "Escaliers"


def test_post_goal_notes_too_long(make_client):
    r = _create_goal(make_client(), notes="x" * 281)
    assert r.status_code == 422


def test_patch_goal_notes(make_client):
    client = make_client(llm=FakeLLMProvider([valid_plan_json(14, 3)]))
    goal = _accepted_goal(client)
    r = client.patch(f"/api/goals/{goal['id']}", json={"notes": "Neige"})
    assert r.status_code == 200
    assert r.json()["goal"]["notes"] == "Neige" and r.json()["adjust_due"] is True


def test_patch_goal_invalid(make_client):
    client = make_client(llm=FakeLLMProvider([valid_plan_json(14, 3)]))
    goal = _accepted_goal(client)
    for body in ({"race_date": "2020-01-01"}, {}, {"target_time": "abc"}, {"race_date": "pas une date"}):
        r = client.patch(f"/api/goals/{goal['id']}", json=body)
        assert r.status_code == 422 and r.json()["code"] == "invalid"


def test_export_check_returns_warnings(make_client):
    client = make_client(llm=FakeLLMProvider([valid_plan_json(14, 3)]))
    goal = _create_goal(client).json()["goal"]
    client.post("/api/cycle/generate")
    client.post("/api/cycle/accept")
    sid = client.get("/api/plan").json()["weeks"][0]["sessions"][0]["id"]
    r = client.get(f"/api/sessions/{sid}/export-check", params={"date": "2026-11-03"})
    assert r.status_code == 200 and r.json() == {"warnings": []}
    r = client.get("/api/sessions/9999/export-check", params={"date": "2026-11-03"})
    assert r.status_code == 422


def test_post_goal_available_days(make_client):
    client = make_client()
    r = _create_goal(client, available_days="mardi,jeudi,dimanche", long_run_day="dimanche")
    assert r.status_code == 200
    first_id = r.json()["goal"]["id"]
    cycle = client.get("/api/status").json()["cycle"]
    assert cycle["available_days"] == ["mardi", "jeudi", "dimanche"]
    assert cycle["long_run_day"] == "dimanche"
    client.delete(f"/api/goals/{first_id}")  # ferme le cycle : le suivant repart de zéro
    _create_goal(client)
    assert client.get("/api/status").json()["cycle"]["available_days"][0] == "lundi"  # absent : 7 jours


def test_post_goal_priority(make_client):
    client = make_client()
    assert _create_goal(client).json()["goal"]["priority"] == "principal"  # absent : principal
    assert _create_goal(client, priority="plaisir").json()["goal"]["priority"] == "plaisir"
    r = _create_goal(client, priority="inconnue")
    assert r.status_code == 422 and r.json()["code"] == "invalid"


def test_post_goal_invalid_available_day(make_client):
    r = _create_goal(make_client(), available_days="mardi,lunid,dimanche")
    assert r.status_code == 422 and r.json()["code"] == "invalid"


def test_post_goal_too_few_available_days(make_client):
    r = _create_goal(make_client(), available_days="mardi,jeudi")
    assert r.status_code == 422


def test_plan_exposes_available_days(make_client):
    client = make_client(llm=FakeLLMProvider([valid_plan_json(14, 3)]))
    goal = _create_goal(client, available_days="mardi,jeudi,dimanche").json()["goal"]
    client.post("/api/cycle/generate")
    client.post("/api/cycle/accept")
    assert client.get("/api/plan").json()["cycle"]["available_days"] == ["mardi", "jeudi", "dimanche"]


def test_patch_cycle_available_days(make_client):
    client = make_client(llm=FakeLLMProvider([valid_plan_json(14, 3), adjustment_json(), adjustment_json()]))
    _accepted_goal(client)
    r = client.patch(
        "/api/cycle",
        json={"available_days": ["mardi", "jeudi", "dimanche"], "long_run_day": "dimanche"},
    )
    assert r.status_code == 200
    assert r.json()["cycle"]["available_days"] == ["mardi", "jeudi", "dimanche"]
    assert r.json()["cycle"]["long_run_day"] == "dimanche"
    r = client.patch("/api/cycle", json={"long_run_day": ""})
    assert r.status_code == 200 and r.json()["cycle"]["long_run_day"] is None


def test_patch_goal_ignores_plan_settings(make_client):
    client = make_client(llm=FakeLLMProvider([valid_plan_json(14, 3)]))
    goal = _accepted_goal(client)
    r = client.patch(f"/api/goals/{goal['id']}", json={"include_bike": True})
    assert r.status_code == 422 and r.json()["detail"] == "Aucune modification"


def test_patch_cycle_settings_asks_adjustment(make_client):
    client = make_client(llm=FakeLLMProvider([valid_plan_json(14, 3), adjustment_json()]))
    _accepted_goal(client)
    r = client.patch("/api/cycle", json={"include_bike": True})
    assert r.status_code == 200
    body = r.json()
    assert body["cycle"]["include_bike"] is True and isinstance(body["proposal_id"], int)
    assert body["regenerated"] is False
    assert client.get("/api/proposals/pending").json()["id"] == body["proposal_id"]
    assert client.get("/api/status").json()["cycle"]["include_bike"] is True


def test_patch_cycle_sessions_per_week_regenerates(make_client):
    client = make_client(llm=FakeLLMProvider([valid_plan_json(14, 3), valid_plan_json(14, 4)]))
    _accepted_goal(client)
    r = client.patch("/api/cycle", json={"sessions_per_week": 4})
    assert r.status_code == 200
    body = r.json()
    assert body["regenerated"] is True and body["proposal_id"] is None
    assert body["cycle"]["sessions_per_week"] == 4 and body["cycle"]["plan_accepted"] is False
    assert client.patch("/api/cycle", json={"sessions_per_week": 8}).status_code == 422


def test_patch_cycle_without_plan_is_422(make_client):
    r = make_client().patch("/api/cycle", json={"include_bike": True})
    assert r.status_code == 422 and r.json()["detail"] == "Aucun plan en cours"


def test_generate_without_cycle_is_422(make_client):
    client = make_client(llm=FakeLLMProvider([valid_plan_json(14, 3)]))
    for url in ("/api/cycle/generate", "/api/cycle/accept"):
        r = client.post(url)
        assert r.status_code == 422 and r.json() == {"code": "invalid", "detail": "Aucun plan en cours"}


def test_status_after_migration(make_client, tmp_path):
    from tests.plan.test_repo import _old_db_with_plan

    path = tmp_path / "old.db"
    _old_db_with_plan(path)
    body = make_client(db=Repo(make_engine(path))).get("/api/status").json()
    assert body["cycle"]["id"] == 7 and body["cycle"]["plan_accepted"] is True
    assert body["cycle"]["sessions_per_week"] == 4 and body["cycle"]["end_date"] == "2027-01-31"
    assert body["next_goal"]["id"] == 7 and body["next_goal"]["priority"] == "principal"
    assert [g["id"] for g in body["goals"]] == [7]


def test_export_check_warns_on_unavailable_day(make_client):
    client = make_client(llm=FakeLLMProvider([valid_plan_json(14, 3)]))
    goal = _create_goal(client, available_days="mardi,jeudi,dimanche").json()["goal"]
    client.post("/api/cycle/generate")
    client.post("/api/cycle/accept")
    sid = client.get("/api/plan").json()["weeks"][0]["sessions"][0]["id"]
    r = client.get(f"/api/sessions/{sid}/export-check", params={"date": "2026-11-02"})  # lundi
    assert "Jour hors de tes disponibilités" in r.json()["warnings"]
    r = client.get(f"/api/sessions/{sid}/export-check", params={"date": "2026-11-03"})  # mardi
    assert "Jour hors de tes disponibilités" not in r.json()["warnings"]


def test_export_and_unschedule(make_client, fake_garmin):
    client = make_client(llm=FakeLLMProvider([valid_plan_json(14, 3)]))
    goal = _create_goal(client).json()["goal"]
    client.post("/api/cycle/generate")
    client.post("/api/cycle/accept")
    # zones nécessaires à l'export : générées par la génération (snapshot)
    sid = client.get("/api/plan").json()["weeks"][0]["sessions"][0]["id"]
    r = client.post(f"/api/sessions/{sid}/export", json={"date": "2026-11-03"})  # avant aujourd'hui
    assert r.status_code == 422 and "passée" in r.json()["detail"]
    r = client.post(f"/api/sessions/{sid}/export", json={"date": "2026-11-05"})
    assert r.status_code == 200 and "warnings" in r.json()
    assert fake_garmin.schedules
    r = client.post(f"/api/sessions/{sid}/unschedule")
    assert r.status_code == 200 and not fake_garmin.schedules


class Together:
    """Fait se croiser deux appels : chacun attend l'autre, 1 s au plus."""

    def __init__(self):
        self.barrier = threading.Barrier(2)
        self.calls = 0

    def meet(self) -> None:
        self.calls += 1
        try:
            self.barrier.wait(timeout=1)
        except threading.BrokenBarrierError:
            pass


def _twice(call) -> list:
    """Lance `call` deux fois en même temps ; renvoie les deux réponses, la meilleure d'abord."""
    with ThreadPoolExecutor(2) as pool:
        replies = [f.result() for f in [pool.submit(call), pool.submit(call)]]
    return sorted(replies, key=lambda r: r.status_code)


def test_double_export_schedules_once(make_client):
    """Deux onglets (ou un double clic) : la séance n'est planifiée qu'une fois sur la montre."""
    together = Together()

    class SlowGarmin(FakeGarminClient):
        def upload_workout(self, workout):
            together.meet()
            return super().upload_workout(workout)

    garmin = SlowGarmin(metrics=METRICS)
    client = make_client(garmin=garmin, llm=FakeLLMProvider([valid_plan_json(14, 3)]))
    _accepted_goal(client)
    sid = client.get("/api/plan").json()["weeks"][0]["sessions"][0]["id"]
    ok, refused = _twice(lambda: client.post(f"/api/sessions/{sid}/export", json={"date": "2026-11-05"}))
    assert ok.status_code == 200 and refused.status_code == 422
    assert "déjà exportée" in refused.json()["detail"]
    assert len(garmin.schedules) == 1


def test_double_race_export_leaves_one_workout(make_client):
    together = Together()

    class SlowGarmin(FakeGarminClient):
        def upload_workout(self, workout):
            together.meet()
            return super().upload_workout(workout)

    garmin = SlowGarmin(metrics=METRICS)
    client = make_client(garmin=garmin)
    gid = _create_goal(client, target_time="5:00").json()["goal"]["id"]
    replies = _twice(lambda: client.post(f"/api/goals/{gid}/race-plan/export"))
    assert [r.status_code for r in replies] == [200, 200]
    assert len(garmin.schedules) == 1  # le second envoi remplace le premier


def test_simultaneous_generation_is_refused(make_client):
    together = Together()

    class SlowLLM(FakeLLMProvider):
        def complete(self, system, prompt):
            together.meet()
            return super().complete(system, prompt)

    client = make_client(llm=SlowLLM([valid_plan_json(14, 3), valid_plan_json(14, 3)]))
    _create_goal(client)
    ok, refused = _twice(lambda: client.post("/api/cycle/generate"))
    assert ok.status_code == 200
    assert refused.status_code == 409 and refused.json()["code"] == "generating"
    assert together.calls == 1  # un seul appel à Claude


def test_plan_settings_refused_while_generating(make_client):
    client = make_client(llm=FakeLLMProvider([valid_plan_json(14, 3)]))
    _accepted_goal(client)
    busy = client.app.state.generating
    assert busy.acquire(blocking=False)
    try:
        r = client.patch("/api/cycle", json={"sessions_per_week": 4})
    finally:
        busy.release()
    assert r.status_code == 409 and r.json()["code"] == "generating"
    assert client.get("/api/plan").json()["cycle"]["sessions_per_week"] == 3


def test_generation_possible_again_after_failure(make_client):
    client = make_client(llm=LimitedLLM())
    _create_goal(client)
    assert client.post("/api/cycle/generate").status_code == client.post("/api/cycle/generate").status_code == 429


def test_sync_returns_result(make_client):
    r = make_client().post("/api/sync")
    assert r.status_code == 200
    assert r.json() == {"new_activities": 0, "missed": 0, "proposal_id": None, "resent": 0, "hr_rest": 50, "changed": True}


def test_export_lap_manual_option(make_client, repo):
    client = make_client(llm=FakeLLMProvider([valid_plan_json(14, 3)]))
    _create_goal(client)
    client.post("/api/cycle/generate")
    client.post("/api/cycle/accept")
    first, second = client.get("/api/plan").json()["weeks"][0]["sessions"][:2]
    r = client.post(f"/api/sessions/{first['id']}/export", json={"date": "2026-11-05", "lap_manual": True})
    assert r.status_code == 200 and repo.session(first["id"]).lap_manual is True
    r = client.post(f"/api/sessions/{second['id']}/export", json={"date": "2026-11-06"})
    assert r.status_code == 200 and repo.session(second["id"]).lap_manual is False


def test_manual_match(make_client, repo):
    client = make_client(llm=FakeLLMProvider([valid_plan_json(14, 3)]))
    goal = _create_goal(client).json()["goal"]
    client.post("/api/cycle/generate")
    sid = client.get("/api/plan").json()["weeks"][0]["sessions"][0]["id"]
    from datetime import date

    act = repo.add(Activity(garmin_activity_id=1, date=date(2026, 11, 3), type_key="running"))
    assert client.post(f"/api/activities/{act.id}/match", json={"session_id": sid}).status_code == 200
    with repo.transaction() as db:
        a = db.get(Activity, act.id)
    assert a.session_id == sid and a.match_source == "manual"
    assert repo.session(sid).status == "done"
    assert client.post(f"/api/activities/{act.id}/match", json={"session_id": None}).status_code == 200
    assert repo.session(sid).status == "todo"
    assert client.post("/api/activities/999/match", json={"session_id": None}).status_code == 404


def _plan_and_activity(make_client, repo):
    """Client avec un plan généré, les ids des deux premières séances et une activité libre."""
    from datetime import date

    client = make_client(llm=FakeLLMProvider([valid_plan_json(14, 3)]))
    _create_goal(client)
    client.post("/api/cycle/generate")
    sessions = client.get("/api/plan").json()["weeks"][0]["sessions"]
    act = repo.add(Activity(garmin_activity_id=1, date=date(2026, 11, 3), type_key="running"))
    return client, sessions[0]["id"], sessions[1]["id"], act


def test_plan_and_status_count_pending_done(make_client, repo):
    client, sid, _, act = _plan_and_activity(make_client, repo)
    assert client.get("/api/plan").json()["cycle"]["pending_done"] == 0
    client.post(f"/api/activities/{act.id}/match", json={"session_id": sid})
    assert client.get("/api/plan").json()["cycle"]["pending_done"] == 1
    assert client.get("/api/status").json()["cycle"]["pending_done"] == 1
    client.post(f"/api/activities/{act.id}/match", json={"session_id": None})
    assert client.get("/api/plan").json()["cycle"]["pending_done"] == 0
    assert client.get("/api/status").json()["cycle"]["pending_done"] == 0


def test_pending_done_ignores_ids_outside_active_cycle(make_client, repo):
    client, sid, _, act = _plan_and_activity(make_client, repo)
    client.post(f"/api/activities/{act.id}/match", json={"session_id": sid})
    add_pending_done(repo, 999_999)  # séance inexistante ou d'un ancien cycle
    assert client.get("/api/plan").json()["cycle"]["pending_done"] == 1
    assert client.get("/api/status").json()["cycle"]["pending_done"] == 1


def test_adjust_clears_pending_done_count(make_client, repo):
    from datetime import date

    client = make_client(llm=FakeLLMProvider([valid_plan_json(14, 3), adjustment_json()]))
    _accepted_goal(client)
    sid = client.get("/api/plan").json()["weeks"][0]["sessions"][0]["id"]
    act = repo.add(Activity(garmin_activity_id=1, date=date(2026, 11, 3), type_key="running"))
    client.post(f"/api/activities/{act.id}/match", json={"session_id": sid})
    assert client.get("/api/plan").json()["cycle"]["pending_done"] == 1
    assert client.post("/api/cycle/adjust").status_code == 200
    assert client.get("/api/plan").json()["cycle"]["pending_done"] == 0


def test_manual_match_marks_pending_done(make_client, repo):
    client, sid, _, act = _plan_and_activity(make_client, repo)
    client.post(f"/api/activities/{act.id}/match", json={"session_id": sid})
    assert load_sync_state(repo).pending_done == [sid]
    client.post(f"/api/activities/{act.id}/match", json={"session_id": sid})  # pas de doublon
    assert load_sync_state(repo).pending_done == [sid]


def test_manual_detach_removes_pending_done(make_client, repo):
    client, sid, _, act = _plan_and_activity(make_client, repo)
    client.post(f"/api/activities/{act.id}/match", json={"session_id": sid})
    client.post(f"/api/activities/{act.id}/match", json={"session_id": None})
    assert load_sync_state(repo).pending_done == []


def test_manual_rematch_moves_pending_done(make_client, repo):
    client, first, second, act = _plan_and_activity(make_client, repo)
    client.post(f"/api/activities/{act.id}/match", json={"session_id": first})
    client.post(f"/api/activities/{act.id}/match", json={"session_id": second})
    assert load_sync_state(repo).pending_done == [second]


def test_manual_match_of_missed_session_is_pending(make_client, repo):
    client, sid, _, act = _plan_and_activity(make_client, repo)
    s = repo.session(sid)
    s.status = "missed"
    repo.update(s)
    client.post(f"/api/activities/{act.id}/match", json={"session_id": sid})
    assert repo.session(sid).status == "done" and load_sync_state(repo).pending_done == [sid]


def test_manual_match_on_sync_error_not_pending(make_client, repo):
    client, sid, _, act = _plan_and_activity(make_client, repo)
    s = repo.session(sid)
    s.status = "sync_error"
    repo.update(s)
    client.post(f"/api/activities/{act.id}/match", json={"session_id": sid})
    assert repo.session(sid).status == "sync_error" and load_sync_state(repo).pending_done == []


LAP = LapSummary(index=0, duration_s=600, distance_m=1800, avg_hr=140, step_order=1, raw={"x": 1})


def _db_session(repo, **kw):
    """Séance persistée (un échauffement Z2 de 10 min) sans activité."""
    cycle = repo.add(make_cycle())
    return repo.add(make_db_session(cycle.id, **kw))


def _zones() -> Zones:
    return compute_zones(threshold_pace_s_km=300, pred_10k_s=None, hr_max=190, hr_rest=50)


class CountingGarmin(FakeGarminClient):
    """FakeGarminClient qui note les identifiants dont on lit les tours."""

    def __init__(self, **kw):
        super().__init__(**kw)
        self.laps_calls: list[int] = []

    def activity_laps(self, garmin_id):
        self.laps_calls.append(garmin_id)
        return super().activity_laps(garmin_id)


def test_comparison_reasons_and_payload(make_client, repo):
    session = _db_session(repo)
    client = make_client()
    url = f"/api/sessions/{session.id}/comparison"
    assert client.get(url).json() == {"available": False, "reason": "no_activity"}

    act = repo.add(make_activity(session_id=session.id))
    assert client.get(url).json() == {"available": False, "reason": "no_laps"}

    repo.save_laps(act.id, [LAP])
    repo.add(AthleteSnapshot(date=date(2026, 11, 1), zones_json=_zones().model_dump_json()))
    r = client.get(url)
    assert r.status_code == 200
    body = r.json()
    assert body["available"] is True and body["followed_workout"] is True
    assert body["steps"][0]["verdict"] is not None
    assert len(body["laps"]) == 1 and "raw" not in body["laps"][0]


def test_comparison_unknown_session_is_404(make_client):
    r = make_client().get("/api/sessions/999/comparison")
    assert r.status_code == 404 and r.json()["code"] == "not_found"


def test_comparison_without_snapshot_has_no_verdicts(make_client, repo):
    session = _db_session(repo)
    act = repo.add(make_activity(session_id=session.id))
    repo.save_laps(act.id, [LAP])
    r = make_client().get(f"/api/sessions/{session.id}/comparison")
    assert r.status_code == 200
    body = r.json()
    assert body["available"] is True and body["followed_workout"] is True
    assert body["steps"][0]["verdict"] is None


def test_zones_null_without_snapshot(make_client):
    assert make_client().get("/api/zones").json() is None


def test_zones_from_latest_snapshot(make_client, repo):
    repo.add(AthleteSnapshot(date=date(2026, 11, 1), zones_json=_zones().model_dump_json()))
    body = make_client().get("/api/zones").json()
    assert body["pace"]["VMA"] == [264, 279]
    assert body["hr"]["Z2"] == [134, 148]


def _rest_hr_setup(repo) -> FakeGarminClient:
    """Garmin daté d'aujourd'hui (date lue par GET /api/rest-hr), instantané Garmin (FC max 182, repos 55),
    3 nuits portées en cache (47) et une séance FC exportée demain."""
    from coach.services.garmin_export import export_session
    from coach.services.rest_hr import NIGHTS_KEY

    today = date.today()
    g = FakeGarminClient(metrics=METRICS, today=today)
    repo.add(
        AthleteSnapshot(
            date=today, hr_max=182, hr_rest=55, hr_rest_source="garmin", zones_json=zones_rest(55).model_dump_json()
        )
    )
    repo.set_state(
        NIGHTS_KEY,
        {
            (today - timedelta(days=i)).isoformat(): {"hr_rest": hr, "slept": True}
            for i, hr in enumerate((46, 48, 47))
        },
    )
    cycle = repo.add(make_cycle(plan_start=today - timedelta(days=today.weekday()), end_date=today + timedelta(days=90)))
    tomorrow = today + timedelta(days=1)
    # le dimanche, demain est en semaine 2 : la séance doit être dans la semaine du jour d'export
    sid = repo.add(make_db_session(cycle.id, week_index=calendar.week_of(cycle, tomorrow), order=1)).id
    export_session(repo, g, sid, tomorrow)
    return g


def test_put_rest_hr_applies_and_resends(make_client, repo):
    client = make_client(garmin=_rest_hr_setup(repo))
    r = client.put("/api/rest-hr", json={"manual": 44})
    body = r.json()
    assert r.status_code == 200 and body["value"] == 44 and body["source"] == "manual" and body["resent"] == 1
    assert body["applied"] is True and body["failed"] == []
    assert client.get("/api/zones").json()["hr"]["Z2"] == list(hr_zones(182, 44)["Z2"])


def test_put_rest_hr_out_of_range(make_client):
    client = make_client()
    assert client.put("/api/rest-hr", json={"manual": 29}).status_code == 422
    assert client.put("/api/rest-hr", json={"manual": 101}).status_code == 422


def test_put_rest_hr_without_snapshot(make_client):
    r = make_client().put("/api/rest-hr", json={"manual": 44})
    assert r.status_code == 200 and r.json()["applied"] is False and r.json()["manual"] == 44


def test_clear_manual_returns_to_auto(make_client, repo):
    client = make_client(garmin=_rest_hr_setup(repo))
    client.put("/api/rest-hr", json={"manual": 44})
    r = client.put("/api/rest-hr", json={"manual": None})
    assert (r.json()["value"], r.json()["source"], r.json()["nights"]) == (47, "nights", 3)


def test_get_rest_hr_shows_auto_value_while_manual(make_client, repo):
    client = make_client(garmin=_rest_hr_setup(repo))
    client.put("/api/rest-hr", json={"manual": 44})
    body = client.get("/api/rest-hr").json()
    assert (body["value"], body["source"]) == (44, "manual")
    assert (body["manual"], body["auto_value"], body["auto_nights"]) == (44, 47, 3)


def test_get_rest_hr_without_garmin(make_client, repo):
    """La vue ne dépend pas de Garmin : ni connexion requise, ni Garmin indisponible ne la bloquent."""
    from coach.services.rest_hr import save_manual

    save_manual(repo, 44)
    for garmin in ("auth", "down"):
        r = make_client(garmin=garmin).get("/api/rest-hr")
        assert r.status_code == 200 and (r.json()["value"], r.json()["manual"]) == (None, 44)


def test_put_rest_hr_garmin_locked(make_client, repo):
    from coach.storage.lock import SYNC_TTL, garmin_lock

    with garmin_lock(repo, "autre-machine", SYNC_TTL):
        r = make_client().put("/api/rest-hr", json={"manual": 44})
    assert r.status_code == 409


def test_put_rest_hr_refused_while_sync_running(make_client, repo):
    """Saisie pendant une synchro (même PC) : 409, rien d'enregistré, verrou de la synchro intact."""
    from coach.services.rest_hr import load_manual

    client = make_client(garmin=_rest_hr_setup(repo))
    busy = client.app.state.garmin_work
    assert busy.acquire(blocking=False)
    try:
        r = client.put("/api/rest-hr", json={"manual": 44})
    finally:
        busy.release()
    assert r.status_code == 409 and r.json()["code"] == "sync_running"
    assert r.json()["detail"] == "Synchronisation en cours, réessaie dans un instant"
    assert load_manual(repo) is None
    assert client.put("/api/rest-hr", json={"manual": 44}).status_code == 200


def test_sync_refused_while_rest_hr_saving(make_client):
    client = make_client()
    busy = client.app.state.garmin_work
    assert busy.acquire(blocking=False)
    try:
        r = client.post("/api/sync")
    finally:
        busy.release()
    assert r.status_code == 409 and r.json()["code"] == "sync_running"


def test_accept_proposal_refused_while_sync_running(make_client):
    client = make_client()
    busy = client.app.state.garmin_work
    assert busy.acquire(blocking=False)
    try:
        r = client.post("/api/proposals/1/accept")
    finally:
        busy.release()
    assert r.status_code == 409 and r.json()["code"] == "sync_running"


def test_manual_match_refuses_other_sport(make_client, repo):
    from datetime import date

    run_session = _db_session(repo)
    bike_session = _db_session(repo, sport="bike")
    ride = repo.add(Activity(garmin_activity_id=41, date=date(2026, 11, 3), type_key="road_biking"))
    run = repo.add(Activity(garmin_activity_id=42, date=date(2026, 11, 3), type_key="running"))
    client = make_client()
    for act, session in ((run, bike_session), (ride, run_session)):
        r = client.post(f"/api/activities/{act.id}/match", json={"session_id": session.id})
        assert r.status_code == 422 and r.json()["code"] == "sport_mismatch"
        with repo.transaction() as db:
            assert db.get(Activity, act.id).session_id is None
        assert repo.session(session.id).status == "todo"
    ok = client.post(f"/api/activities/{ride.id}/match", json={"session_id": bike_session.id})
    assert ok.status_code == 200


def test_manual_match_fetches_laps(make_client, repo, fake_garmin):
    session = _db_session(repo)
    act = repo.add(make_activity(garmin_activity_id=7))
    fake_garmin._laps[7] = [LAP]
    r = make_client().post(f"/api/activities/{act.id}/match", json={"session_id": session.id})
    assert r.status_code == 200 and r.json() == {"status": "ok"}
    assert len(repo.laps(act.id)) == 1


def test_manual_match_ok_when_garmin_logged_out(make_client, repo):
    session = _db_session(repo)
    act = repo.add(make_activity(garmin_activity_id=7))
    r = make_client(garmin="auth").post(f"/api/activities/{act.id}/match", json={"session_id": session.id})
    assert r.status_code == 200 and r.json() == {"status": "ok"}
    assert repo.laps(act.id) is None


@pytest.mark.parametrize("error", [GarminUnavailable("hors ligne"), GarminRateLimited("trop de requêtes")])
def test_manual_match_ok_when_garmin_unreachable(make_client, repo, error):
    """Garmin en panne : le rattachement est déjà enregistré, la réponse ne doit pas annoncer un échec."""
    session = _db_session(repo)
    act = repo.add(make_activity(garmin_activity_id=7))
    client = make_client()

    def broken():
        raise error

    client.app.state.garmin_factory = broken
    r = client.post(f"/api/activities/{act.id}/match", json={"session_id": session.id})
    assert r.status_code == 200 and r.json() == {"status": "ok"}
    assert repo.session(session.id).status == "done"


def test_manual_match_ok_when_laps_fail(make_client, repo):
    session = _db_session(repo)
    act = repo.add(make_activity(garmin_activity_id=7))
    garmin = FakeGarminClient(laps={7: [LAP]}, fail_on={"activity_laps"})
    r = make_client(garmin=garmin).post(f"/api/activities/{act.id}/match", json={"session_id": session.id})
    assert r.status_code == 200 and r.json() == {"status": "ok"}
    assert repo.laps(act.id) is None


def test_rematched_activity_keeps_its_laps(make_client, repo):
    cycle = repo.add(make_cycle())
    first = repo.add(make_db_session(cycle.id))
    second = repo.add(make_db_session(cycle.id, order=2))
    act = repo.add(make_activity(garmin_activity_id=7, session_id=first.id))
    repo.save_laps(act.id, [LAP])
    garmin = CountingGarmin(laps={7: [LAP]})
    client = make_client(garmin=garmin)
    r = client.post(f"/api/activities/{act.id}/match", json={"session_id": second.id})
    assert r.status_code == 200
    assert garmin.laps_calls == []
    body = client.get(f"/api/sessions/{second.id}/comparison").json()
    assert body["available"] is True


def test_activities_of_plan_week(make_client, repo):
    from datetime import date

    client = make_client(llm=FakeLLMProvider([valid_plan_json(14, 3)]))
    assert client.get("/api/activities?week=1").json() == []  # pas de cycle
    goal = _create_goal(client).json()["goal"]
    monday = date.fromisoformat(client.get("/api/plan").json()["cycle"]["plan_start"])
    from datetime import timedelta

    inside = repo.add(Activity(garmin_activity_id=11, date=monday + timedelta(days=6), type_key="running",
                               duration_s=3100.0, distance_m=10200.0, d_plus_m=50.0, avg_hr=150.0))
    first = repo.add(Activity(garmin_activity_id=12, date=monday, type_key="running"))
    repo.add(Activity(garmin_activity_id=13, date=monday + timedelta(days=7), type_key="running"))
    repo.add(Activity(garmin_activity_id=14, date=monday - timedelta(days=1), type_key="running"))
    rows = client.get("/api/activities?week=1").json()
    assert [r["id"] for r in rows] == [first.id, inside.id]
    assert rows[1] == {
        "id": inside.id, "date": (monday + timedelta(days=6)).isoformat(), "type_key": "running",
        "duration_s": 3100.0, "distance_m": 10200.0, "d_plus_m": 50.0, "avg_hr": 150.0,
        "session_id": None, "match_source": None,
    }
    assert len(client.get("/api/activities?week=2").json()) == 1
    assert client.get("/api/activities").status_code == 422  # week obligatoire
    assert goal["id"]


def test_activities_of_plan_week_include_matched_from_other_weeks(make_client, repo):
    """Une sortie rattachée à une séance de la semaine reste visible, même datée d'une autre semaine."""
    from datetime import timedelta

    client = make_client(llm=FakeLLMProvider([valid_plan_json(14, 3)]))
    _accepted_goal(client)
    plan = client.get("/api/plan").json()
    monday = date.fromisoformat(plan["cycle"]["plan_start"])
    s1, s2 = (s["id"] for s in plan["weeks"][0]["sessions"][:2])
    # une activité par séance : `before` n'entre que par son rattachement, `inside` par sa date ET son rattachement
    before = repo.add(make_activity(garmin_activity_id=21, date=monday - timedelta(days=1), session_id=s1))
    inside = repo.add(make_activity(garmin_activity_id=22, date=monday + timedelta(days=2), session_id=s2))
    other = repo.add(make_db_session(plan["cycle"]["id"] + 999, week_index=1))
    repo.add(make_activity(garmin_activity_id=23, date=monday - timedelta(days=3), session_id=other.id))

    ids = [r["id"] for r in client.get("/api/activities?week=1").json()]
    assert ids == [before.id, inside.id]  # sans doublon, triées, autre cycle exclu
    assert client.get("/api/activities?week=2").json() == []


def test_free_activities_of_last_days(make_client, repo):
    from datetime import date, timedelta

    today = date.today()
    client = make_client()
    recent = repo.add(Activity(garmin_activity_id=21, date=today - timedelta(days=2), type_key="running",
                               duration_s=1800.0))
    oldest = repo.add(Activity(garmin_activity_id=22, date=today - timedelta(days=14), type_key="trail_running"))
    repo.add(Activity(garmin_activity_id=23, date=today - timedelta(days=15), type_key="running"))
    repo.add(Activity(garmin_activity_id=24, date=today, type_key="running", session_id=7))
    repo.add(Activity(garmin_activity_id=25, date=today, type_key="cycling"))
    rows = client.get("/api/activities/free?days=14").json()
    assert [r["id"] for r in rows] == [recent.id, oldest.id]
    assert rows[0]["duration_s"] == 1800.0 and rows[0]["session_id"] is None
    assert client.get("/api/activities/free?days=0").status_code == 422


def test_free_activities_of_bike_sport(make_client, repo):
    from datetime import date

    client = make_client()
    ride = repo.add(Activity(garmin_activity_id=31, date=date.today(), type_key="road_biking", duration_s=3600.0))
    repo.add(Activity(garmin_activity_id=32, date=date.today(), type_key="running"))
    assert [r["id"] for r in client.get("/api/activities/free?days=7&sport=bike").json()] == [ride.id]
    assert [r["type_key"] for r in client.get("/api/activities/free?days=7").json()] == ["running"]
    assert client.get("/api/activities/free?days=7&sport=swim").status_code == 422


def test_activities_respects_host_and_pin(make_client):
    client = make_client()
    assert client.get("/api/activities?week=1", headers={"Host": "evil.example"}).status_code == 400
    save_settings(load_settings().model_copy(update={"pin_hash": hash_pin("1234")}))
    lan = make_client(lan=True)
    assert lan.get("/api/activities?week=1").json()["code"] == "pin_required"
    lan.post("/api/auth/pin", json={"pin": "1234"})
    assert lan.get("/api/activities?week=1").status_code == 200


def test_llm_limit_maps_to_429_with_code(make_client):
    client = make_client(llm=LimitedLLM())
    goal = _create_goal(client).json()["goal"]
    r = client.post("/api/cycle/generate")
    assert r.status_code == 429
    assert r.json()["code"] == "llm_limit"


def test_generic_llm_error_maps_to_502_on_generate(make_client):
    client = make_client(llm=BrokenLLM())
    goal = _create_goal(client).json()["goal"]
    r = client.post("/api/cycle/generate")
    assert r.status_code == 502
    assert r.json() == {
        "code": "llm_error",
        "detail": "Réponse illisible du CLI claude (code 1) : OAuth token has expired",
    }


def test_generic_llm_error_maps_to_502_on_sync(make_client, fake_garmin):
    from datetime import date

    from coach.garmin.port import ActivitySummary

    client = make_client(llm=FakeLLMProvider([valid_plan_json(14, 3)]))
    goal = _create_goal(client).json()["goal"]
    client.post("/api/cycle/generate")
    client.post("/api/cycle/accept")
    session = client.get("/api/plan").json()["weeks"][0]["sessions"][0]
    assert client.post(f"/api/sessions/{session['id']}/export", json={"date": "2026-11-05"}).status_code == 200
    fake_garmin._activities = [
        ActivitySummary(garmin_id=1, date=date(2026, 11, 4), type_key="running",
                        duration_s=600, distance_m=2000, raw={})
    ]
    assert client.post("/api/sync").status_code == 200  # import seul : rien à analyser
    act = client.get("/api/activities/free?days=90").json()[0]
    assert client.post(f"/api/activities/{act['id']}/match", json={"session_id": session["id"]}).status_code == 200
    client.app.state.llm_factory = lambda: BrokenLLM()
    r = client.post("/api/sync")
    assert r.status_code == 502 and r.json()["code"] == "llm_error"


@pytest.mark.parametrize(
    "field,value", [("sessions_per_week", "1"), ("sessions_per_week", "8"), ("distance_km", "0")]
)
def test_invalid_goal_values_return_422(make_client, field, value):
    r = _create_goal(make_client(), **{field: value})
    assert r.status_code == 422
    body = r.json()
    assert body["code"] == "invalid"
    assert body["detail"] and all(set(e) == {"loc", "msg"} for e in body["detail"])
    assert any(field in e["loc"] for e in body["detail"])


def test_garmin_auth_maps_to_401(make_client):
    r = make_client(garmin="auth").post("/api/sync")
    assert r.status_code == 401 and r.json()["code"] == "garmin_auth"


def test_proposals_pending_empty(make_client):
    assert make_client().get("/api/proposals/pending").json() is None
    assert make_client().post("/api/proposals/5/reject").status_code == 422


def test_lan_requires_pin(make_client):
    save_settings(load_settings().model_copy(update={"pin_hash": hash_pin("1234")}))
    client = make_client(lan=True)
    r = client.get("/api/status")
    assert r.status_code == 401 and r.json()["code"] == "pin_required"
    assert client.post("/api/auth/pin", json={"pin": "0000"}).status_code == 401
    r = client.post("/api/auth/pin", json={"pin": "1234"})
    assert r.status_code == 200
    cookie = r.headers["set-cookie"].lower()
    assert "coach_session=" in cookie and "httponly" in cookie and "samesite=strict" in cookie
    assert client.get("/api/status").status_code == 200


def test_pin_rate_limited_after_five_failures(make_client):
    save_settings(load_settings().model_copy(update={"pin_hash": hash_pin("1234")}))
    now = [0.0]
    client = make_client(lan=True, clock=lambda: now[0])
    for _ in range(5):
        assert client.post("/api/auth/pin", json={"pin": "bad"}).status_code == 401
    assert client.post("/api/auth/pin", json={"pin": "1234"}).status_code == 429
    now[0] = 61
    assert client.post("/api/auth/pin", json={"pin": "1234"}).status_code == 200


def test_lan_without_pin_refuses_to_start(make_client):
    with pytest.raises(ValueError, match="coach start --lan"):
        make_client(lan=True)


def test_local_mode_needs_no_pin(make_client):
    assert make_client().get("/api/status").status_code == 200


def test_pin_hash_format():
    h = hash_pin("1234")
    algo, iters, salt, digest = h.split("$")
    assert (algo, iters) == ("pbkdf2_sha256", "200000")
    assert len(bytes.fromhex(salt)) == 16 and bytes.fromhex(digest)
    assert verify_pin("1234", h) and not verify_pin("1235", h)
    assert not verify_pin("1234", "garbage")
    assert hash_pin("1234") != h


def test_settings_model_can_be_set_and_reset(make_client):
    client = make_client()
    put = lambda **body: client.put("/api/settings", json={"llm_mode": "cli", **body}).json()["anthropic_model"]  # noqa: E731
    assert put(anthropic_model="  claude-opus-5-6 ") == "claude-opus-5-6"
    assert put() == "claude-opus-5-6"  # non transmis : inchangé
    assert put(anthropic_model=" ") is None  # vidé : retour au modèle par défaut
    assert load_settings().model == "claude-sonnet-5-6"


def test_settings_never_returns_api_key(make_client):
    client = make_client()
    assert client.get("/api/settings").json() == {
        "llm_mode": "cli",
        "anthropic_model": None,
        "default_model": "claude-sonnet-5-6",
        "has_api_key": False,
    }
    r = client.put(
        "/api/settings",
        json={"llm_mode": "api", "anthropic_api_key": "sk-secret-123", "anthropic_model": "m1"},
    )
    assert r.json() == {
        "llm_mode": "api", "anthropic_model": "m1", "default_model": "claude-sonnet-5-6", "has_api_key": True
    }
    assert "sk-secret-123" not in r.text
    got = client.get("/api/settings")
    assert got.json()["has_api_key"] is True and "sk-secret-123" not in got.text
    assert load_settings().anthropic_api_key == "sk-secret-123"
    # sans clé dans la requête : inchangée ; chaîne vide : effacée
    client.put("/api/settings", json={"llm_mode": "api"})
    assert load_settings().anthropic_api_key == "sk-secret-123"
    r = client.put("/api/settings", json={"llm_mode": "cli", "anthropic_api_key": ""})
    assert r.json()["has_api_key"] is False and load_settings().anthropic_api_key is None


def test_password_not_logged(make_client, caplog):
    caplog.set_level(logging.DEBUG)
    login = FakeLogin(False)
    client = make_client(login=login)
    client.post("/api/garmin/login", json={"email": "a@b.c", "password": "S3cr3t-pw-xyz"})
    assert login.seen[0][2] == "S3cr3t-pw-xyz"
    assert "S3cr3t-pw-xyz" not in caplog.text
    assert all("S3cr3t-pw-xyz" not in r.getMessage() for r in caplog.records)


def test_csrf_requires_header(make_client):
    client = make_client()
    r = client.post("/api/proposals/1/accept", headers={"X-Coach": ""})
    assert r.status_code == 403 and r.json()["code"] == "csrf"
    assert client.get("/api/status", headers={"X-Coach": ""}).status_code == 200


def test_csrf_rejects_foreign_origin_and_fetch_site(make_client):
    client = make_client()
    r = client.post("/api/proposals/1/reject", headers={"Origin": "http://evil.example"})
    assert r.status_code == 403
    r = client.post("/api/proposals/1/reject", headers={"Sec-Fetch-Site": "cross-site"})
    assert r.status_code == 403
    r = client.post("/api/proposals/1/reject", headers={"Origin": "http://testserver"})
    assert r.status_code == 422  # passe le filtre, erreur métier


def test_host_check(make_client):
    client = make_client()
    assert client.get("/api/status", headers={"Host": "evil.example"}).status_code == 400
    assert client.get("/api/status", headers={"Host": "localhost:8765"}).status_code == 200
    assert client.get("/api/status", headers={"Host": "[::1]:8765"}).status_code == 200
    assert client.get("/api/status", headers={"Host": "192.168.1.5:8765"}).status_code == 400


def test_lan_host_allows_ip_literal(make_client):
    save_settings(load_settings().model_copy(update={"pin_hash": hash_pin("1234")}))
    client = make_client(lan=True)
    r = client.post("/api/auth/pin", json={"pin": "1234"}, headers={"Host": "192.168.1.5:8765"})
    assert r.status_code == 200
    assert client.get("/api/status", headers={"Host": "evil.example"}).status_code == 400


def test_pin_attempts_are_atomic(make_client):
    save_settings(load_settings().model_copy(update={"pin_hash": hash_pin("1234")}))
    client = make_client(lan=True, clock=lambda: 0.0)
    n = 16
    barrier = threading.Barrier(n)
    codes: list[int] = []

    def attempt():
        barrier.wait()
        codes.append(client.post("/api/auth/pin", json={"pin": "bad"}).status_code)

    threads = [threading.Thread(target=attempt) for _ in range(n)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert codes.count(401) == 5 and codes.count(429) == n - 5


def test_validation_error_does_not_echo_secrets(make_client):
    client = make_client()
    r = client.put("/api/settings", json={"llm_mode": "bogus", "anthropic_api_key": "sk-secret-123"})
    assert r.status_code == 422 and r.json()["code"] == "invalid"
    assert "sk-secret-123" not in r.text and "bogus" not in r.text
    r = client.post("/api/garmin/login", json={"email": 123, "password": "S3cr3t-pw"})
    assert r.status_code == 422 and "S3cr3t-pw" not in r.text
    r = client.post(
        "/api/garmin/login",
        content='{"password": "S3cr3t-pw", ',
        headers={"Content-Type": "application/json"},
    )
    assert r.status_code == 422 and "S3cr3t-pw" not in r.text


def test_gpx_too_large(make_client):
    big = b"x" * (10 * 1024 * 1024 + 1)
    r = make_client().post("/api/goals", data=GOAL_FORM, files={"gpx": ("r.gpx", big, "application/gpx+xml")})
    assert r.status_code == 413 and r.json()["code"] == "too_large"


@pytest.mark.parametrize("garmin,state", [(None, "ok"), ("auth", "auth_required"), ("down", "unavailable")])
def test_garmin_state_route(make_client, garmin, state):
    r = make_client(garmin=garmin).get("/api/garmin/state")
    assert r.status_code == 200 and r.json() == {"garmin": state}


# --- phase de la synchro -------------------------------------------------------------------------


def _phase(client):
    return client.get("/api/sync/phase").json()["phase"]


def test_phase_and_garmin_state_never_touch_db(make_client, repo):
    client = make_client()

    @event.listens_for(repo.engine, "before_cursor_execute")
    def interdit(*args):
        raise AssertionError("lecture de la base")

    try:
        assert client.get("/api/sync/phase").json() == {"phase": None}
        assert client.get("/api/garmin/state").json() == {"garmin": "ok"}
    finally:
        event.remove(repo.engine, "before_cursor_execute", interdit)


def test_phase_without_db(storage_client, cloud):
    _start_in_cloud_mode(cloud, CloudUnreachable("Base cloud injoignable"))
    client = storage_client()
    client.now[0] += 60  # un nouvel essai d'ouverture serait permis
    opened = len(cloud.opened)
    r = client.get("/api/sync/phase")
    assert r.status_code == 200 and r.json() == {"phase": None}
    assert client.get("/api/garmin/state").json() == {"garmin": "ok"}
    assert len(cloud.opened) == opened  # base ni lue ni rouverte
    # le préfixe de la phase ne dispense pas la synchro elle-même de la base
    assert client.post("/api/sync").status_code == 503
    status = client.get("/api/status").json()
    assert status["storage"]["code"] == "cloud_unreachable" and "garmin" not in status


class PhaseGarmin(FakeGarminClient):
    """Note la phase annoncée par l'API pendant la lecture des métriques, puis échoue si demandé."""

    def __init__(self, fail: bool = False):
        super().__init__(metrics=METRICS)
        self.client = None
        self.fail = fail
        self.seen: list = []

    def metrics(self):
        self.seen.append(_phase(self.client))
        if self.fail:
            raise GarminUnavailable("hors ligne")
        return super().metrics()


def test_phase_during_sync(make_client):
    garmin = PhaseGarmin()
    client = garmin.client = make_client(garmin=garmin)
    assert _phase(client) is None
    assert client.post("/api/sync").status_code == 200
    assert garmin.seen == ["garmin"] and _phase(client) is None


def test_phase_is_claude_during_proposal(make_client, repo):
    from tests.services.test_sync import _attach, _cycle_with_sessions

    seen = []

    class PhaseLLM:
        def complete(self, system, prompt):
            seen.append(_phase(client))
            return adjustment_json()

    _attach(repo, _cycle_with_sessions(repo, True))
    client = make_client(llm=PhaseLLM())
    assert client.post("/api/sync").json()["proposal_id"] is not None
    assert seen == ["claude"] and _phase(client) is None


def test_phase_reset_after_error(make_client):
    garmin = PhaseGarmin(fail=True)
    client = garmin.client = make_client(garmin=garmin)
    assert client.post("/api/sync").status_code == 502
    assert garmin.seen == ["garmin"] and _phase(client) is None


def test_rejected_sync_keeps_running_phase(make_client):
    """Une seconde synchro refusée (409) ne touche pas à la phase de celle en cours."""

    class Overlap(PhaseGarmin):
        def metrics(self):
            self.second = self.client.post("/api/sync").status_code
            return super().metrics()

    garmin = Overlap()
    client = garmin.client = make_client(garmin=garmin)
    assert client.post("/api/sync").status_code == 200
    assert garmin.second == 409
    assert garmin.seen == ["garmin"] and _phase(client) is None


def test_no_phase_while_other_garmin_work_runs(make_client):
    client = make_client()
    busy = client.app.state.garmin_work
    assert busy.acquire(blocking=False)
    try:
        assert client.post("/api/sync").status_code == 409
        assert _phase(client) is None
    finally:
        busy.release()


def test_second_sync_writes_only_state_and_lock(make_client, repo):
    from tests.services.test_sync import _attach, _cycle_with_sessions, run_summary

    garmin = FakeGarminClient(
        metrics=METRICS,
        activities=[run_summary()],
        personal_records=[
            PersonalRecordSummary(kind="5k", value=1200.0, garmin_activity_id=1, date=date(2024, 5, 1)),
            PersonalRecordSummary(kind="longest_run", value=21100.0),
        ],
        nights={date(2026, 11, d): NightRest(hr_rest=48, slept=True) for d in (1, 2, 3, 4)},
        laps={1: [LapSummary(index=0, duration_s=600, distance_m=1800)]},
    )
    _attach(repo, _cycle_with_sessions(repo, True))
    llm = FakeLLMProvider([adjustment_json()])
    client = make_client(garmin=garmin, llm=llm)
    assert client.post("/api/sync").json()["changed"] is True
    assert len(llm.calls) == 1
    with recorded_writes(repo.engine) as writes:
        r = client.post("/api/sync")
    assert r.json()["changed"] is False and len(llm.calls) == 1
    assert {t for t, _ in writes} == {"appstate", "garminlock"}
    state_writes = [p for t, p in writes if t == "appstate"]
    assert len(state_writes) == 1 and "sync" in state_writes[0]


def test_wrong_garmin_password(make_client):
    login = FakeLogin(False)
    login.bad = True
    r = make_client(login=login).post("/api/garmin/login", json={"email": "a", "password": "p"})
    assert r.status_code == 401
    assert r.json() == {"code": "garmin_login_failed", "detail": "Identifiants Garmin refusés"}


# --- statistiques, compétitions, import ---------------------------------------------------------


class FakeRunner:
    def __init__(self, result: bool = True, running: bool = False):
        self.result = result
        self.running = running
        self.calls = 0

    def start(self) -> bool:
        self.calls += 1
        return self.result


def _add_activity(repo, garmin_id: int, day: str, raw: str = "{}") -> int:
    from datetime import date

    with repo.transaction() as db:
        a = Activity(garmin_activity_id=garmin_id, date=date.fromisoformat(day),
                     type_key="running", raw_json=raw)
        db.add(a)
        db.flush()
        return a.id


def test_stats_activities_merges_races(make_client, repo):
    a1 = _add_activity(repo, 1, "2026-01-02")
    a2 = _add_activity(repo, 2, "2026-01-01")
    with repo.transaction() as db:
        db.add(Race(activity_id=a1, name="Marathon"))
    rows = make_client().get("/api/stats/activities").json()["activities"]
    assert [r["id"] for r in rows] == [a2, a1]
    assert rows[0]["race"] is None
    assert rows[1]["race"]["name"] == "Marathon"


def test_put_race_validates_rank(make_client, repo):
    a = _add_activity(repo, 1, "2026-01-01")
    client = make_client()
    r = client.put(f"/api/races/{a}", json={"overall_rank": 50, "overall_total": 10})
    assert r.status_code == 422 and r.json()["code"] == "invalid"
    r = client.put(f"/api/races/{a}", json={"official_time_s": 0})
    assert r.status_code == 422
    r = client.put(f"/api/races/{a}", json={"official_time_s": 3600, "name": "10 km"})
    assert r.status_code == 200
    assert r.json()["race"]["official_time_s"] == 3600


def test_put_race_unknown_activity_404(make_client):
    r = make_client().put("/api/races/999", json={"name": "x"})
    assert r.status_code == 404 and r.json()["code"] == "not_found"


def test_delete_race_unknown_activity_404(make_client):
    assert make_client().delete("/api/races/999").status_code == 404


def test_delete_race_excludes_detected_race(make_client, repo):
    a = _add_activity(repo, 1, "2026-01-01", '{"eventType": {"typeKey": "race"}}')
    client = make_client()
    assert client.get("/api/stats/activities").json()["activities"][0]["race"] is not None
    r = client.delete(f"/api/races/{a}")
    assert r.status_code == 200 and r.json() == {"status": "ok"}
    assert client.get("/api/stats/activities").json()["activities"][0]["race"] is None


def test_delete_race_requires_csrf_header(make_client, repo):
    a = _add_activity(repo, 1, "2026-01-01")
    client = make_client()
    r = client.delete(f"/api/races/{a}", headers={"X-Coach": "0"})
    assert r.status_code == 403


def test_history_import_conflict(make_client):
    client = make_client()
    client.app.state.history = FakeRunner(result=False)
    r = client.post("/api/history/import")
    assert r.status_code == 409 and r.json()["code"] == "history_running"


def test_history_import_started(make_client):
    client = make_client()
    client.app.state.history = FakeRunner(result=True)
    assert client.post("/api/history/import").json() == {"status": "started"}


def test_status_has_activities_and_history(make_client, repo):
    client = make_client()
    body = client.get("/api/status").json()
    assert body["has_activities"] is False
    assert body["history"] == {"status": "done", "imported": 0, "error": None, "total": 0, "finished_at": None}
    _add_activity(repo, 1, "2026-01-01")
    save_state(repo, HistoryState(status="error", imported=5, error="boum"))
    body = client.get("/api/status").json()
    assert body["has_activities"] is True
    assert body["history"] == {"status": "error", "imported": 5, "error": "boum", "total": 1, "finished_at": None}


def test_status_history_total_after_empty_reimport(make_client, repo):
    client = make_client()
    _add_activity(repo, 1, "2026-01-01")
    _add_activity(repo, 2, "2026-01-02")
    save_state(repo, HistoryState(status="done", imported=0,
                                  finished_at=datetime(2026, 11, 20, 10, 0, tzinfo=timezone.utc)))
    h = client.get("/api/status").json()["history"]
    assert h["imported"] == 0
    assert h["total"] == 2
    assert h["finished_at"] == repo.get_state("history")["finished_at"]


def test_status_reports_running_when_runner_running(make_client, repo):
    client = make_client()
    save_state(repo, HistoryState(status="idle"))
    client.app.state.history = FakeRunner(running=True)
    assert client.get("/api/status").json()["history"]["status"] == "running"


def test_sync_starts_history_import_once(make_client, repo):
    save_state(repo, HistoryState())  # idle
    client = make_client()
    runner = FakeRunner()
    client.app.state.history = runner
    assert client.post("/api/sync").status_code == 200
    assert runner.calls == 1
    save_state(repo, HistoryState(status="done"))
    client.post("/api/sync")
    assert runner.calls == 1


def test_records_endpoint(make_client, repo):
    from datetime import date

    from coach.plan.models import PersonalRecord

    repo.replace_records([PersonalRecord(kind="5k", value=1200.0, garmin_activity_id=7, date=date(2026, 1, 1))])
    r = make_client().get("/api/stats/records").json()
    assert r == {"records": [{"kind": "5k", "value": 1200.0, "garmin_activity_id": 7, "date": "2026-01-01"}]}


def _seed_shoes(repo):
    refresh_shoes(repo, FakeGarminClient(
        shoes=[ShoeSummary(uuid="a", name="Hoka Speedgoat", status="active", first_use=date(2026, 8, 25),
                           distance_m=318696.7, max_distance_m=344600.0),
               ShoeSummary(uuid="r", name="Asics Novablast 4", status="retired", distance_m=742000.0)],
        shoe_activities={"a": [ShoeActivitySummary(garmin_activity_id=1, date=date(2026, 12, 1), distance_m=10000.0)]}))


def test_stats_shoes_lists_pairs_with_activities(make_client, repo):
    _seed_shoes(repo)
    shoes = make_client().get("/api/stats/shoes").json()["shoes"]
    assert [s["uuid"] for s in shoes] == ["a", "r"]
    assert shoes[0] == {
        "uuid": "a", "name": "Hoka Speedgoat", "status": "active", "first_use": "2026-08-25",
        "distance_m": 318696.7, "max_distance_m": 344600.0, "alert_hidden_level": 0,
        "alert_hidden_max_m": None, "activities": [{"date": "2026-12-01", "distance_m": 10000.0}],
    }
    assert shoes[1]["max_distance_m"] is None and shoes[1]["first_use"] is None


def test_hide_shoe_alert(make_client, repo):
    _seed_shoes(repo)
    r = make_client().post("/api/shoes/a/hide", json={"level": 1})
    assert r.status_code == 200 and r.json()["alert_hidden_level"] == 1
    assert r.json()["alert_hidden_max_m"] == 344600.0
    assert make_client().post("/api/shoes/zz/hide", json={"level": 1}).status_code == 404
    assert make_client().post("/api/shoes/a/hide", json={"level": 3}).status_code == 422


def test_stats_activities_tolerates_nan_in_raw_json(make_client, repo):
    _add_activity(repo, 1, "2026-01-01", '{"maxHR": NaN, "vO2MaxValue": Infinity}')
    r = make_client().get("/api/stats/activities")
    assert r.status_code == 200
    assert r.json()["activities"][0]["max_hr"] is None


def test_put_race_rank_message_without_pydantic_prefix(make_client, repo):
    a = _add_activity(repo, 1, "2026-01-01")
    r = make_client().put(f"/api/races/{a}", json={"overall_rank": 50, "overall_total": 10})
    assert r.status_code == 422
    assert r.json()["detail"][0]["msg"].startswith("Le classement")


def _with_pin():
    save_settings(load_settings().model_copy(update={"pin_hash": hash_pin("1234")}))


def test_lan_loopback_needs_no_pin(make_client):
    _with_pin()
    app = make_client(lan=True).app
    pc = TestClient(app, client=("127.0.0.1", 50000), headers={"X-Coach": "1"})
    assert pc.get("/api/status").status_code == 200


def test_lan_other_client_needs_pin(make_client):
    _with_pin()
    r = make_client(lan=True).get("/api/status")
    assert r.status_code == 401 and r.json()["code"] == "pin_required"


def test_lan_toggle_at_runtime(make_client):
    _with_pin()
    client = make_client(lan=False)
    assert client.get("/api/status", headers={"Host": "192.168.1.12:8765"}).status_code == 400
    client.app.state.lan = True
    assert client.get("/api/status").status_code == 401
    assert client.get("/api/status", headers={"Host": "192.168.1.12:8765"}).status_code == 401


def test_lan_off_rejects_ip_host(make_client):
    _with_pin()
    client = make_client(lan=True)
    client.app.state.lan = False
    r = client.get("/api/status", headers={"Host": "192.168.1.12:8765"})
    assert r.status_code == 400 and r.json()["code"] == "bad_host"


def test_version_endpoint(make_client):
    _with_pin()
    r = make_client(lan=True).get("/api/version")
    assert r.status_code == 200 and r.json() == {"version": app_version()}


@pytest.mark.parametrize("pin,ok", [("1234", True), ("123456789012", True), ("123", False),
                                    ("1234567890123", False), ("12a4", False), ("", False)])
def test_valid_pin(pin, ok):
    assert valid_pin(pin) is ok


def _create_trail_goal(client) -> int:
    gpx = (FIXTURES / "climb.gpx").read_bytes()
    r = client.post("/api/goals", data=GOAL_FORM, files={"gpx": ("route.gpx", gpx, "application/gpx+xml")})
    assert r.status_code == 200, r.text
    return r.json()["goal"]["id"]


def test_race_plan_routes(make_client):
    client = make_client()
    gid = _create_trail_goal(client)
    url = f"/api/goals/{gid}/race-plan"

    r = client.get(url)
    assert r.status_code == 200
    assert r.json()["plan"]["segments"]

    r = client.put(url, json={"aid_stations": [{"name": "A", "km": 10, "kind": "eau", "cutoff": "8h"}]})
    assert r.status_code == 422
    assert any("cutoff" in e["loc"] for e in r.json()["detail"])

    r = client.put(url, json={"start_time": "07:30"})
    assert r.status_code == 200
    assert r.json()["settings"]["start_time"] == "07:30"
    assert r.json()["target_time_s"] is None

    assert client.post(f"{url}/refresh").status_code == 200
    assert client.post(f"{url}/reimport").status_code == 200

    r = client.post(f"{url}/export")
    assert r.status_code == 200
    assert r.json()["workout_id"] is not None


def _break_garmin(client, error: Exception) -> list[int]:
    """Garmin tombe en panne ; renvoie la liste, remplie à chaque essai de connexion."""
    tries: list[int] = []

    def broken():
        tries.append(1)
        raise error

    client.app.state.garmin_factory = broken
    return tries


@pytest.mark.parametrize(
    "error", [GarminUnavailable("hors ligne"), GarminAuthRequired("session expirée"), GarminRateLimited("trop")]
)
def test_goals_and_race_day_work_without_garmin(make_client, error):
    client = make_client()
    gid = _create_trail_goal(client)
    url = f"/api/goals/{gid}/race-plan"
    assert client.get(url).status_code == 200
    tries = _break_garmin(client, error)

    assert client.get(url).status_code == 200
    r = client.put(url, json={"start_time": "07:30"})
    assert r.status_code == 200 and r.json()["settings"]["start_time"] == "07:30"
    assert client.post(f"{url}/reimport").status_code == 200
    r = client.patch(f"/api/goals/{gid}", json={"priority": "secondaire"})
    assert r.status_code == 200 and r.json()["goal"]["priority"] == "secondaire"
    r = _create_goal(client, race_date="2027-03-07")
    assert r.status_code == 200
    assert client.delete(f"/api/goals/{r.json()['goal']['id']}").status_code == 200
    assert tries == []  # ces pages n'attendent plus la connexion à Garmin


def test_first_race_view_without_garmin_uses_last_known_data(make_client, repo):
    client = make_client()
    gid = _create_trail_goal(client)
    url = f"/api/goals/{gid}/race-plan"
    _break_garmin(client, GarminUnavailable("hors ligne"))
    assert client.get(url).status_code == 502  # jamais synchronisé : aucune zone connue
    repo.add(
        AthleteSnapshot(date=date(2026, 11, 1), threshold_pace_s_km=290, zones_json=_zones().model_dump_json())
    )
    r = client.get(url)
    assert r.status_code == 200 and r.json()["basis_date"] == "2026-11-01"
    assert client.post(f"{url}/refresh").status_code == 502  # « Actualiser » lit vraiment Garmin


def test_goal_on_the_watch_is_kept_when_garmin_is_down(make_client):
    """Le Jour J envoyé doit quitter la montre avant le retrait de l'objectif."""
    client = make_client()
    gid = _create_trail_goal(client)
    assert client.post(f"/api/goals/{gid}/race-plan/export").status_code == 200
    _break_garmin(client, GarminUnavailable("hors ligne"))
    assert client.delete(f"/api/goals/{gid}").status_code == 502
    assert client.get("/api/status").json()["next_goal"]["id"] == gid


_ADVICE = json.dumps({"tips": [{"title": f"Conseil {i}", "text": "Pars calmement."} for i in range(3)]})


def test_race_plan_advice_route(make_client):
    client = make_client(llm=FakeLLMProvider([_ADVICE]))
    gid = _create_trail_goal(client)
    assert client.get(f"/api/goals/{gid}/race-plan").json()["advice"] is None
    r = client.post(f"/api/goals/{gid}/race-plan/advice")
    assert r.status_code == 200, r.text
    body = r.json()
    assert len(body["advice"]["tips"]) == 3 and body["advice_at"] and body["advice_stale"] is False


def test_race_plan_advice_llm_errors(make_client):
    client = make_client(llm=BrokenLLM())
    gid = _create_trail_goal(client)
    r = client.post(f"/api/goals/{gid}/race-plan/advice")
    assert r.status_code == 502 and r.json()["code"] == "llm_error"
    client = make_client(llm=FakeLLMProvider(["pas de json", "toujours pas"]))
    r = client.post(f"/api/goals/{gid}/race-plan/advice")
    assert r.status_code == 502 and r.json()["code"] == "llm_invalid"
    assert client.get(f"/api/goals/{gid}/race-plan").status_code == 200  # la page reste lisible


def test_race_plan_archived_goal_422(make_client):
    client = make_client()
    first = _create_trail_goal(client)
    assert client.delete(f"/api/goals/{first}").status_code == 200
    r = client.get(f"/api/goals/{first}/race-plan")
    assert r.status_code == 422


# --- imprévus ---------------------------------------------------------------------------------


# avant le début du plan : aucune séance concernée, la réponse vide de Claude respecte les contraintes
UNAVAILABLE = {"kind": "unavailable", "start_date": "2026-10-10", "end_date": "2026-10-12"}


def _event_client(make_client, *extra):
    client = make_client(llm=FakeLLMProvider([valid_plan_json(14, 3), *extra]))
    return client, _accepted_goal(client)


def test_post_event_creates_it_and_proposal(make_client):
    client, goal = _event_client(make_client, adjustment_json())
    r = client.post("/api/cycle/events", json={**UNAVAILABLE, "note": "voyage"})
    assert r.status_code == 200
    body = r.json()
    assert isinstance(body["event_id"], int) and isinstance(body["proposal_id"], int) and body["error"] is None
    assert client.get("/api/proposals/pending").json()["id"] == body["proposal_id"]
    assert client.get("/api/cycle/events").json() == [
        {
            "id": body["event_id"], "kind": "unavailable", "start_date": "2026-10-10", "end_date": "2026-10-12",
            "max_sessions": None, "days": None, "session_id": None, "note": "voyage",
        }
    ]


def test_post_event_claude_failure_keeps_event(make_client):
    client, goal = _event_client(make_client, "pas du json")
    body = client.post("/api/cycle/events", json=UNAVAILABLE).json()
    assert body["proposal_id"] is None and body["error"]
    assert len(client.get("/api/cycle/events").json()) == 1


def test_post_event_invalid_returns_422(make_client):
    client, goal = _event_client(make_client)
    url = "/api/cycle/events"
    for body in (
        {"kind": "inconnu"},
        {"kind": "unavailable", "start_date": "2026-11-10"},  # fin manquante (service)
        {"kind": "unavailable", "start_date": "2026-10-12", "end_date": "2026-10-10"},
    ):
        r = client.post(url, json=body)
        assert r.status_code == 422 and r.json()["code"] == "invalid"


def test_post_event_without_cycle_returns_422(make_client):
    r = make_client().post("/api/cycle/events", json=UNAVAILABLE)
    assert r.status_code == 422 and r.json() == {"code": "invalid", "detail": "Aucun plan en cours"}


def test_post_event_on_draft_plan_returns_422(make_client):
    client = make_client(llm=FakeLLMProvider([valid_plan_json(14, 3)]))
    _create_goal(client)
    client.post("/api/cycle/generate")
    r = client.post("/api/cycle/events", json=UNAVAILABLE)
    assert r.status_code == 422 and r.json()["detail"] == "Le plan doit être validé"


def test_get_events_without_cycle_is_empty(make_client):
    r = make_client().get("/api/cycle/events")
    assert r.status_code == 200 and r.json() == []


def test_delete_event(make_client):
    client, goal = _event_client(make_client, adjustment_json())
    event_id = client.post("/api/cycle/events", json=UNAVAILABLE).json()["event_id"]
    assert client.delete(f"/api/events/{event_id}").json() == {"status": "ok"}
    assert client.get("/api/cycle/events").json() == []


def test_delete_event_unknown_is_404(make_client):
    r = make_client().delete("/api/events/999")
    assert r.status_code == 404 and r.json()["code"] == "not_found"


def test_resume_injury_and_open_injury_in_plan(make_client):
    # un arrêt ouvert bloque tout le plan : la réponse vide est refusée (2 essais) tant qu'il n'est pas clos
    client, goal = _event_client(make_client, adjustment_json(), adjustment_json(), adjustment_json())
    injury = {"kind": "injury", "start_date": "2026-10-01", "note": "genou"}
    event_id = client.post("/api/cycle/events", json=injury).json()["event_id"]
    open_injury = client.get("/api/plan").json()["open_injury"]
    assert open_injury["id"] == event_id and open_injury["end_date"] is None and open_injury["note"] == "genou"

    r = client.post(f"/api/events/{event_id}/resume", json={"date": "2026-10-10"})
    assert r.status_code == 200 and r.json()["event_id"] == event_id and r.json()["error"] is None
    assert client.get("/api/plan").json()["open_injury"] is None
    assert client.get("/api/cycle/events").json()[0]["end_date"] == "2026-10-09"


def test_resume_invalid_returns_422(make_client):
    client, goal = _event_client(make_client, adjustment_json())
    event_id = client.post("/api/cycle/events", json=UNAVAILABLE).json()["event_id"]
    r = client.post(f"/api/events/{event_id}/resume", json={"date": "2026-11-20"})  # pas un arrêt ouvert
    assert r.status_code == 422 and r.json()["code"] == "invalid"
    r = client.post(f"/api/events/{event_id}/resume", json={"date": "pas une date"})
    assert r.status_code == 422 and r.json()["code"] == "invalid"


def test_resume_unknown_event_is_404(make_client):
    r = make_client().post("/api/events/999/resume", json={"date": "2026-11-09"})
    assert r.status_code == 404 and r.json()["code"] == "not_found"


def test_plan_open_injury_is_null_without_injury(make_client):
    client, _ = _event_client(make_client)
    assert client.get("/api/plan").json()["open_injury"] is None


def test_post_adjust(make_client):
    client, goal = _event_client(make_client, adjustment_json())
    body = client.post("/api/cycle/adjust").json()
    assert isinstance(body["proposal_id"], int)
    assert client.get("/api/proposals/pending").json()["id"] == body["proposal_id"]


def test_post_adjust_without_cycle_returns_422(make_client):
    r = make_client().post("/api/cycle/adjust")
    assert r.status_code == 422 and r.json()["code"] == "invalid"


def test_post_adjust_llm_limit_maps_to_429(make_client):
    client = make_client(llm=FakeLLMProvider([valid_plan_json(14, 3)]))
    goal = _accepted_goal(client)
    limited = make_client(llm=LimitedLLM())
    r = limited.post("/api/cycle/adjust")
    assert r.status_code == 429 and r.json()["code"] == "llm_limit"


def test_cycle_include_bike_roundtrip(make_client):
    # le premier objectif est retiré : l'estimation porte sur le second (id 2)
    client = make_client(llm=FakeLLMProvider([valid_plan_json(14, 3, goal_id=2), adjustment_json()]))
    other = make_client()
    first = _create_goal(other).json()["goal"]
    assert other.get("/api/status").json()["cycle"]["include_bike"] is False
    other.delete(f"/api/goals/{first['id']}")
    _create_goal(client, include_bike="true")
    client.post("/api/cycle/generate")
    client.post("/api/cycle/accept")
    plan = client.get("/api/plan").json()
    assert plan["cycle"]["include_bike"] is True
    assert all(s["sport"] == "run" for w in plan["weeks"] for s in w["sessions"])
    r = client.patch("/api/cycle", json={"include_bike": False})
    assert r.status_code == 200 and r.json()["cycle"]["include_bike"] is False


def test_add_and_remove_goals(make_client):
    client = make_client(llm=FakeLLMProvider([valid_plan_json(14, 3)]))
    _accepted_goal(client)
    # après le Principal : simple ajout à l'horizon, sans réglages du plan ni appel à Claude
    form = {"type": "route", "distance_km": "10", "race_date": "2027-04-11", "priority": "secondaire"}
    r = client.post("/api/goals", data=form)
    assert r.status_code == 200, r.text
    body = r.json()
    assert (body["proposal_id"], body["needs_generation"]) == (None, False)
    later = body["goal"]
    assert [g["id"] for g in client.get("/api/plan").json()["horizon"]] == [later["id"]]
    r = client.post("/api/goals", data={**form, "race_date": "2027-04-18"})  # 7 jours après : accepté
    assert r.status_code == 200, r.text
    assert client.delete(f"/api/goals/{r.json()['goal']['id']}").status_code == 200
    r = client.patch(f"/api/goals/{later['id']}", json={"priority": "plaisir"})
    assert r.status_code == 200 and r.json()["goal"]["priority"] == "plaisir"
    r = client.delete(f"/api/goals/{later['id']}")
    assert r.status_code == 200 and r.json() == {"proposal_id": None, "needs_generation": False, "adjust_due": False, "notice": None}
    assert client.get("/api/plan").json()["horizon"] == []
    assert client.delete(f"/api/goals/{later['id']}").status_code == 422


def test_first_goal_without_sessions_per_week_is_422(make_client):
    form = {k: v for k, v in GOAL_FORM.items() if k != "sessions_per_week"}
    r = make_client().post("/api/goals", data=form)
    assert r.status_code == 422 and r.json()["detail"] == "Indique le nombre de séances par semaine"


# --- cycle suivant ------------------------------------------------------------------------------


def _finished_cycle(repo):
    """Cycle terminé au Principal du dimanche 01/11/2026 ; un objectif reste à venir."""
    from tests.plan.factories import make_goal

    repo.add(make_cycle(plan_start=date(2026, 8, 3), end_date=date(2026, 11, 1), status="done",
                        sessions_per_week=4, long_run_day="dimanche"))
    old = repo.add(make_goal(race_date=date(2026, 9, 6), status="done", priority="plaisir", distance_km=10))
    ran = repo.add(make_goal(race_date=date(2026, 11, 1), status="done"))
    repo.add(make_goal(race_date=date(2026, 8, 1), status="archived"))
    upcoming = repo.add(make_goal(race_date=date(2027, 2, 7)))
    return old, ran, upcoming


def test_status_reports_past_goals_and_cycle_to_prepare(make_client, repo):
    old, ran, upcoming = _finished_cycle(repo)
    body = make_client().get("/api/status").json()
    assert body["cycle"] is None
    assert [g["id"] for g in body["goals"]] == [upcoming.id]
    assert [g["id"] for g in body["past_goals"]] == [ran.id, old.id]
    assert body["past_goals"][0]["status"] == "done"
    assert body["last_cycle"]["sessions_per_week"] == 4 and body["last_cycle"]["long_run_day"] == "dimanche"


def test_post_next_cycle(make_client, repo):
    _, ran, upcoming = _finished_cycle(repo)
    client = make_client(llm=FakeLLMProvider([valid_plan_json(14, 4, estimated_time_s=None)]))
    assert client.post("/api/cycle/next", json={"sessions_per_week": 9}).status_code == 422
    r = client.post("/api/cycle/next", json={"include_bike": True, "sessions_per_week": 5})
    assert r.status_code == 200
    cycle = r.json()
    assert (cycle["plan_start"], cycle["end_date"]) == ("2026-11-02", "2027-02-07")
    assert cycle["sessions_per_week"] == 5 and cycle["include_bike"] is True and cycle["needs_generation"] is True
    status = client.get("/api/status").json()
    assert status["cycle"]["id"] == cycle["id"]
    # déjà un cycle en cours
    r = client.post("/api/cycle/next")
    assert r.status_code == 422 and r.json()["detail"] == "Un cycle est déjà en cours"


def test_post_next_cycle_without_body_or_goal(make_client, repo):
    client = make_client()
    r = client.post("/api/cycle/next")
    assert r.status_code == 422 and r.json()["detail"] == "Aucun objectif à venir"
    _finished_cycle(repo)
    assert client.post("/api/cycle/next").status_code == 200


# --- verrou Garmin entre PC ---------------------------------------------------------------------


def _lock_elsewhere(repo):
    from datetime import datetime, timedelta, timezone

    from coach.plan.models import GarminLock
    from coach.storage.lock import try_acquire

    with repo.transaction() as db:  # un verrou d'écriture de ce PC encore actif est écrasé
        lock = db.get(GarminLock, 1)
        if lock is not None:
            db.delete(lock)
    assert try_acquire(repo, "autre-pc", timedelta(minutes=15), datetime.now(timezone.utc))


def _assert_locked(r):
    from coach.storage.lock import LOCK_MSG

    assert r.status_code == 409
    assert r.json() == {"code": "garmin_locked", "detail": LOCK_MSG}


def test_business_export_with_lock_held_leaves_sync_error(make_client, repo):
    import json as _json

    from coach.plan.models import Proposal
    from coach.storage.lock import LOCK_MSG

    client = make_client(llm=FakeLLMProvider([valid_plan_json(14, 3)]))
    _accepted_goal(client)
    sid = client.get("/api/plan").json()["weeks"][0]["sessions"][0]["id"]
    assert client.post(f"/api/sessions/{sid}/export", json={"date": "2026-11-05"}).status_code == 200
    with repo.transaction() as db:
        p = Proposal(analysis="x", changes_json=_json.dumps([{"op": "remove", "session_id": sid, "reason": "r"}]))
        db.add(p)
        db.flush()
        pid = p.id
    _lock_elsewhere(repo)
    r = client.post(f"/api/proposals/{pid}/accept")
    assert r.status_code == 200 and r.json() == {"sync_error_ids": [sid]}
    s = repo.session(sid)
    assert s.status == "sync_error" and LOCK_MSG in s.sync_error and s.pending_removal


def test_sync_endpoint_409_when_locked(make_client, repo):
    client = make_client()
    _lock_elsewhere(repo)
    _assert_locked(client.post("/api/sync"))


def test_history_import_409_when_locked(make_client, repo):
    client = make_client()
    client.app.state.history = FakeRunner(result=True)
    _lock_elsewhere(repo)
    _assert_locked(client.post("/api/history/import"))
    assert client.app.state.history.calls == 0


def test_manual_export_409_when_locked(make_client, repo, fake_garmin):
    client = make_client(llm=FakeLLMProvider([valid_plan_json(14, 3)]))
    _accepted_goal(client)
    sid = client.get("/api/plan").json()["weeks"][0]["sessions"][0]["id"]
    _lock_elsewhere(repo)
    _assert_locked(client.post(f"/api/sessions/{sid}/export", json={"date": "2026-11-05"}))
    assert fake_garmin.calls == [] and repo.session(sid).status == "todo"


def test_sync_takes_and_releases_lock(make_client, repo):
    from datetime import datetime, timezone

    from coach.storage.lock import held_elsewhere

    seen = []

    class Spy(FakeGarminClient):
        def activities(self, start, end):
            seen.append(held_elsewhere(repo, "autre-pc", datetime.now(timezone.utc)))
            return super().activities(start, end)

    assert make_client(garmin=Spy(metrics=METRICS)).post("/api/sync").status_code == 200
    assert seen == [True]
    assert not held_elsewhere(repo, "autre-pc", datetime.now(timezone.utc))


# --- stockage cloud ---------------------------------------------------------------------------

STORAGE_TOKEN = "jeton-secret-turso"
LOCAL_PEER = ("127.0.0.1", 50000)
TURSO_SETTINGS = {"storage_mode": "turso", "turso_url": "libsql://base.turso.io", "turso_token": STORAGE_TOKEN}


class FakeCloud:
    """« Base cloud » de test : un second fichier SQLite ; `fail` simule une erreur à l'ouverture."""

    def __init__(self, path):
        self.path = path
        self.fail: Exception | None = None
        self.opened: list[tuple[str, str]] = []
        self.open = lambda: make_engine(path)

    def source_for(self, settings):
        if settings.storage_mode != "turso":
            return LocalSource(db_path())
        cloud = self

        class _Source:
            kind = "turso"

            def engine(self):
                cloud.opened.append((settings.turso_url, settings.turso_token))
                if cloud.fail is not None:
                    raise cloud.fail
                return cloud.open()

        return _Source()


def _activity_count(engine) -> int:
    with engine.connect() as c:
        return c.execute(sa_select(func.count()).select_from(Activity.__table__)).scalar()


def _seed_local(home: Path, n: int = 2) -> None:
    engine = make_engine(home / "coach.db")
    with Repo(engine).transaction() as db:
        cycle = make_cycle(status="active")
        db.add(cycle)
        db.flush()
        db.add(make_db_session(cycle.id, title="Séance locale"))
        for i in range(n):
            db.add(make_activity(garmin_activity_id=500 + i))
    engine.dispose()
    (home / "gpx").mkdir(exist_ok=True)
    (home / "gpx" / "1.gpx").write_text("<gpx/>")
    (home / "history.json").write_text('{"status": "done"}')


@pytest.fixture
def cloud(tmp_path):
    path = tmp_path / "cloud-db" / "cloud.db"
    path.parent.mkdir()
    return FakeCloud(path)


@pytest.fixture
def storage_client(_home, cloud, fake_garmin):
    _seed_local(_home)
    now = [0.0]

    def build(peer=LOCAL_PEER):
        app = create_app(
            lan=False,
            garmin_factory=lambda: fake_garmin,
            llm_factory=lambda: FakeLLMProvider([]),
            login_client=FakeLogin(False),
            extra_hosts={"testserver"},
            source_for=cloud.source_for,
            clock=lambda: now[0],
        )
        client = TestClient(app, client=peer, headers={"X-Coach": "1"})
        client.now = now
        return client

    return build


def _enable(client, replace_local=False):
    body = {"url": "libsql://base.turso.io", "token": STORAGE_TOKEN, "replace_local": replace_local}
    return client.post("/api/storage/cloud", json=body)


def _session_titles(client) -> list[str]:
    return [s["title"] for w in client.get("/api/plan").json()["weeks"] for s in w["sessions"]]


def _start_in_cloud_mode(cloud, fail: Exception) -> None:
    save_settings(load_settings().model_copy(update=TURSO_SETTINGS))
    cloud.fail = fail


def test_storage_default_is_local(storage_client):
    r = storage_client().get("/api/storage")
    assert r.status_code == 200
    assert r.json() == {"mode": "local", "turso_url": None, "has_turso_token": False}


def test_enable_on_empty_cloud_copies_and_deletes_local(storage_client, _home, cloud):
    client = storage_client()
    before = client.get("/api/plan").json()
    assert before["weeks"]
    r = _enable(client)
    assert r.status_code == 200, r.text
    assert r.json() == {"mode": "turso", "turso_url": "libsql://base.turso.io", "has_turso_token": True}
    assert not (_home / "coach.db").exists()
    assert not (_home / "gpx").exists() and not (_home / "history.json").exists()
    assert client.get("/api/storage").json()["mode"] == "turso"
    assert client.get("/api/plan").json() == before
    s = load_settings()
    assert (s.storage_mode, s.turso_url, s.turso_token) == ("turso", "libsql://base.turso.io", STORAGE_TOKEN)
    assert _activity_count(make_engine(cloud.path)) == 2


def test_enable_on_nonempty_cloud_needs_confirmation_then_adopts(storage_client, _home, cloud):
    other = _home / "autre-pc"
    other.mkdir()
    _seed_local(other, n=5)
    remote = make_engine(cloud.path)
    switch_mod.enable_cloud(make_engine(other / "coach.db"), switch_mod.OpenedSource("turso", remote), replace_local=False)
    client = storage_client()
    r = _enable(client)
    assert r.status_code == 409
    assert r.json() == {
        "code": "needs_confirmation",
        "detail": "Les données de ce PC seront remplacées par celles du cloud",
    }
    assert load_settings().storage_mode == "local" and (_home / "coach.db").exists()
    r = _enable(client, replace_local=True)
    assert r.status_code == 200
    assert not (_home / "coach.db").exists()
    assert _activity_count(remote) == 5  # rien de ce PC n'a été écrit dans le cloud
    assert len(client.get("/api/stats/activities").json()["activities"]) == 5


def test_enable_with_bad_token_changes_nothing(storage_client, _home, cloud):
    cloud.fail = CloudUnreachable("Jeton Turso refusé : vérifie-le")
    client = storage_client()
    r = _enable(client)
    assert r.status_code == 422
    assert r.json() == {"code": "cloud_unreachable", "detail": "Jeton Turso refusé : vérifie-le"}
    s = load_settings()
    assert (s.storage_mode, s.turso_url, s.turso_token) == ("local", None, None)
    assert (_home / "coach.db").exists() and (_home / "history.json").exists()
    assert _session_titles(client) == ["Séance locale"]


def test_enable_copy_failure_keeps_local(storage_client, _home, monkeypatch):
    def boom(src, dst):
        raise switch_mod.CopyMismatch("activity")

    monkeypatch.setattr(switch_mod, "verify_copy", boom)
    client = storage_client()
    r = _enable(client)
    assert r.status_code == 422
    assert r.json() == {
        "code": "cloud_copy_failed",
        "detail": "Le transfert vers le cloud a échoué : tes données locales sont intactes.",
    }
    assert load_settings().storage_mode == "local"
    assert (_home / "coach.db").exists() and (_home / "gpx" / "1.gpx").exists()
    assert _session_titles(client) == ["Séance locale"]


def test_schema_too_new_on_enable(storage_client, _home, cloud):
    cloud.fail = SchemaTooNew("schéma 2 > 1")
    client = storage_client()
    r = _enable(client)
    assert r.status_code == 409
    assert r.json() == {"code": "schema_too_new", "detail": "Mets à jour CoachCloclo sur ce PC"}
    assert load_settings().storage_mode == "local" and (_home / "coach.db").exists()


def test_enable_refused_while_history_import_runs(storage_client):
    client = storage_client()
    client.app.state.history = FakeRunner(running=True)
    r = _enable(client)
    assert r.status_code == 409 and r.json()["code"] == "history_running"
    assert load_settings().storage_mode == "local"


def test_enable_recreates_history_runner_on_new_repo(storage_client):
    client = storage_client()
    old = client.app.state.history
    assert _enable(client).status_code == 200
    assert client.app.state.history is not old
    assert client.app.state.history._repo is client.app.state.repo


def test_disable_copies_back_and_keeps_cloud(storage_client, _home, cloud):
    client = storage_client()
    assert _enable(client).status_code == 200
    remote = make_engine(cloud.path)
    with Repo(remote).transaction() as db:
        db.add(make_activity(garmin_activity_id=999))  # ajoutée depuis un autre PC
    r = client.delete("/api/storage/cloud")
    assert r.status_code == 200
    assert r.json() == {"mode": "local", "turso_url": None, "has_turso_token": False}
    s = load_settings()
    assert (s.storage_mode, s.turso_url, s.turso_token) == ("local", None, None)
    assert (_home / "coach.db").exists()
    assert _activity_count(client.app.state.repo.engine) == 3
    assert _activity_count(remote) == 3  # la désactivation n'efface jamais la base cloud
    assert _session_titles(client) == ["Séance locale"]


def test_wipe_cloud(storage_client, _home, cloud):
    client = storage_client()
    r = client.post("/api/storage/cloud/wipe")
    assert r.status_code == 409 and r.json()["code"] == "not_cloud"
    assert _enable(client).status_code == 200
    r = client.post("/api/storage/cloud/wipe")
    assert r.status_code == 200
    assert r.json()["mode"] == "local"
    remote = make_engine(cloud.path)
    assert _activity_count(remote) == 0 and switch_mod.is_empty(remote)
    assert _session_titles(client) == ["Séance locale"]  # ce PC garde ses données, en local


def test_cloud_unreachable_returns_503(storage_client):
    client = storage_client()
    assert _enable(client).status_code == 200

    @event.listens_for(client.app.state.repo.engine, "before_cursor_execute")
    def coupure(*args):
        raise sqlite3.OperationalError("unable to open database file")

    r = client.get("/api/plan")
    assert r.status_code == 503
    assert r.json() == {"code": "cloud_unreachable", "detail": "Base cloud injoignable : vérifie ta connexion"}


def test_libsql_network_error_returns_503(storage_client):
    client = storage_client()
    assert _enable(client).status_code == 200

    @event.listens_for(client.app.state.repo.engine, "before_cursor_execute")
    def coupure(*args):
        raise CloudNetworkError("Base distante injoignable")

    assert client.get("/api/plan").status_code == 503


def test_slow_read_does_not_block_version(storage_client, cloud, tmp_path):
    server = FakeHrana(tmp_path / "hrana.db")
    save_settings(load_settings().model_copy(update=TURSO_SETTINGS))
    cloud.open = lambda: prepare_engine(remote_engine("x.turso.io", STORAGE_TOKEN, transport=server.transport))
    with storage_client() as client:  # une seule boucle asyncio pour les deux appels
        client.get("/api/plan")
        sends = server.sends
        server.delay_s = 0.5
        statuses = []
        reader = threading.Thread(target=lambda: statuses.append(client.get("/api/plan").status_code))
        reader.start()
        while server.sends == sends:  # première lecture partie
            assert reader.is_alive()
            time.sleep(0.005)
        start = time.perf_counter()
        status = client.get("/api/version").status_code
        elapsed = time.perf_counter() - start
        assert reader.is_alive()  # la lecture lente était bien en cours
        server.delay_s = 0
        reader.join(30)
    assert (status, statuses) == (200, [200])
    assert elapsed < 0.2


def test_local_mode_db_error_is_not_cloud_unreachable(storage_client):
    client = storage_client()

    @event.listens_for(client.app.state.repo.engine, "before_cursor_execute")
    def coupure(*args):
        raise sqlite3.OperationalError("disk I/O error")

    with pytest.raises(OperationalError):
        client.get("/api/plan")


def test_startup_with_unreachable_cloud_then_recovers(storage_client, cloud):
    _start_in_cloud_mode(cloud, CloudUnreachable("Base cloud injoignable"))
    client = storage_client()  # ne plante pas
    assert client.get("/api/storage").json()["mode"] == "turso"
    status = client.get("/api/status")
    assert status.status_code == 200
    assert status.json()["storage"]["code"] == "cloud_unreachable"
    assert status.json()["history"] == {"status": "idle", "imported": 0, "error": None, "total": None, "finished_at": None}
    r = client.get("/api/plan")
    assert r.status_code == 503 and r.json()["code"] == "cloud_unreachable"
    cloud.fail = None
    client.now[0] += 60  # nouvel essai après le délai
    assert client.get("/api/plan").status_code == 200
    assert client.get("/api/status").json()["storage"] is None


@pytest.fixture
def real_source(cloud, monkeypatch):
    """Vraie source Turso ; rend les clients HTTP créés (aucun : l'adresse est refusée avant)."""
    made = []
    monkeypatch.setattr("coach.storage.hrana.make_client", lambda *a: made.append(a))
    cloud.source_for = source_from_settings
    return made


@pytest.mark.parametrize("url", ["https://", "x.turso.io:abc", "[::1]"])
def test_enable_with_invalid_address_changes_nothing(storage_client, real_source, url):
    client = storage_client()
    r = client.post("/api/storage/cloud", json={"url": url, "token": STORAGE_TOKEN})
    assert r.status_code == 422
    assert r.json() == {"code": "cloud_unreachable", "detail": INVALID_ADDRESS_MSG}
    assert client.get("/api/storage").json()["mode"] == "local"
    assert real_source == []


def test_startup_with_invalid_address(storage_client, real_source):
    save_settings(load_settings().model_copy(update=TURSO_SETTINGS | {"turso_url": "x.turso.io:abc"}))
    client = storage_client()  # ne plante pas
    assert client.get("/api/status").json()["storage"]["code"] == "cloud_unreachable"
    assert client.get("/api/plan").status_code == 503
    assert real_source == []


def test_startup_retry_is_throttled(storage_client, cloud):
    _start_in_cloud_mode(cloud, CloudUnreachable("Base cloud injoignable"))
    client = storage_client()
    tries = len(cloud.opened)
    client.get("/api/plan")
    client.get("/api/plan")
    assert len(cloud.opened) == tries  # pas de nouvel essai réseau à chaque requête


def test_startup_with_schema_too_new_cloud(storage_client, cloud):
    _start_in_cloud_mode(cloud, SchemaTooNew("schéma 2 > 1"))
    r = storage_client().get("/api/plan")
    assert r.status_code == 409
    assert r.json() == {"code": "schema_too_new", "detail": "Mets à jour CoachCloclo sur ce PC"}


def test_resaving_settings_recovers_unavailable_cloud(storage_client, _home, cloud):
    _start_in_cloud_mode(cloud, CloudUnreachable("Jeton Turso refusé : vérifie-le"))
    client = storage_client()
    cloud.fail = None
    assert _enable(client).status_code == 200
    assert load_settings().turso_token == STORAGE_TOKEN
    assert client.get("/api/plan").status_code == 200
    assert (_home / "coach.db").exists()  # pas de suppression : ce PC n'était pas en mode local


def test_storage_routes_loopback_only(storage_client):
    client = storage_client(peer=("192.168.1.20", 50000))
    for method, path in [
        ("get", "/api/storage"),
        ("post", "/api/storage/cloud"),
        ("delete", "/api/storage/cloud"),
        ("post", "/api/storage/cloud/wipe"),
    ]:
        kw = {"json": {"url": "u", "token": "t"}} if (method, path) == ("post", "/api/storage/cloud") else {}
        r = getattr(client, method)(path, **kw)
        assert r.status_code == 403 and r.json()["code"] == "local_only", (method, path)
    assert load_settings().storage_mode == "local"


def test_storage_view_never_returns_token(storage_client):
    client = storage_client()
    for r in (_enable(client), client.get("/api/storage"), client.get("/api/status")):
        assert r.status_code == 200
        assert STORAGE_TOKEN not in r.text


def test_cloud_mode_refuses_another_url(storage_client, cloud):
    client = storage_client()
    assert _enable(client).status_code == 200
    body = {"url": "libsql://autre-base.turso.io", "token": "autre", "replace_local": True}
    r = client.post("/api/storage/cloud", json=body)
    assert r.status_code == 409
    assert r.json() == {"code": "cloud_url_change", "detail": "Reviens d'abord au stockage local pour changer de base cloud."}
    s = load_settings()
    assert (s.turso_url, s.turso_token) == ("libsql://base.turso.io", STORAGE_TOKEN)


def test_cloud_mode_accepts_same_host_new_token(storage_client, cloud):
    client = storage_client()
    assert _enable(client).status_code == 200
    r = client.post("/api/storage/cloud", json={"url": "https://BASE.turso.io/", "token": "nouveau"})
    assert r.status_code == 200
    assert load_settings().turso_token == "nouveau"
    assert _session_titles(client) == ["Séance locale"]


@pytest.mark.parametrize("body", [{"url": "   ", "token": "t"}, {"url": "libsql://base.turso.io", "token": "  "}])
def test_enable_blank_fields_rejected(storage_client, body):
    client = storage_client()
    r = client.post("/api/storage/cloud", json=body)
    assert r.status_code == 422
    assert load_settings().storage_mode == "local"


def test_switch_recovers_orphan_import(storage_client, _home):
    client = storage_client()
    save_state(client.app.state.repo, HistoryState(status="running"))  # import interrompu, sans thread
    assert _enable(client).status_code == 200
    from coach.services.history import load_state

    assert load_state(client.app.state.repo).status == "error"


# --- bascule et requêtes en cours -------------------------------------------------------------


def _in_thread(fn) -> tuple[threading.Thread, list]:
    out: list = []
    t = threading.Thread(target=lambda: out.append(fn()), daemon=True)
    t.start()
    return t, out


def test_switch_refused_while_request_in_flight(storage_client, cloud, fake_garmin):
    entered, release = threading.Event(), threading.Event()
    real = fake_garmin.activities

    def slow_activities(start, end):
        entered.set()
        assert release.wait(10)
        return real(start, end)

    fake_garmin.activities = slow_activities
    client = storage_client()
    sync_thread, sync_out = _in_thread(lambda: client.post("/api/sync"))
    assert entered.wait(10)
    r = _enable(client)
    assert r.status_code == 409
    assert r.json() == {"code": "storage_busy", "detail": "Une opération est en cours, réessaie dans un instant."}
    release.set()
    sync_thread.join(10)
    assert sync_out[0].status_code == 200
    assert load_settings().storage_mode == "local"
    assert not cloud.opened and not cloud.path.exists()  # rien n'a été écrit dans le cloud
    assert _enable(client).status_code == 200  # base au repos : la bascule passe


def test_request_during_switch_is_busy(storage_client, cloud, monkeypatch):
    from coach.api import app as app_mod

    entered, release = threading.Event(), threading.Event()
    real = app_mod.enable_cloud

    def slow_enable(*args, **kwargs):
        entered.set()
        assert release.wait(10)
        return real(*args, **kwargs)

    monkeypatch.setattr(app_mod, "enable_cloud", slow_enable)
    client = storage_client()
    switch_thread, switch_out = _in_thread(lambda: _enable(client))
    assert entered.wait(10)
    for r in (client.get("/api/plan"), client.post("/api/sync"), client.get("/api/status")):
        assert r.status_code == 409 and r.json()["code"] == "storage_busy"
    assert client.get("/api/settings").status_code == 200  # sans base : toujours servie
    release.set()
    switch_thread.join(10)
    assert switch_out[0].status_code == 200
    assert client.get("/api/plan").status_code == 200


# --- adoption d'un cloud non vide ---------------------------------------------------------------


def _fill_other_pc_cloud(home: Path, cloud) -> None:
    other = home / "autre-pc"
    other.mkdir()
    _seed_local(other, n=5)
    remote = make_engine(cloud.path)
    switch_mod.enable_cloud(make_engine(other / "coach.db"), switch_mod.OpenedSource("turso", remote), replace_local=False)


def test_adoption_warns_about_sessions_on_watch(storage_client, _home, cloud):
    from coach.plan.models import Session

    _fill_other_pc_cloud(_home, cloud)
    client = storage_client()
    with client.app.state.repo.transaction() as db:
        session = db.exec(sa_select(Session)).scalars().first()
        session.status, session.garmin_workout_id, session.garmin_schedule_id = "exported", 11, 12
        db.add(session)
    r = _enable(client)
    assert r.status_code == 409
    assert r.json() == {
        "code": "needs_confirmation",
        "detail": "Les données de ce PC seront remplacées par celles du cloud. Attention : 1 séance(s) de ce PC "
        "sont sur ta montre ; elles n'y seront pas retirées. Retire d'abord ce plan de la montre si besoin.",
    }


def test_adoption_keeps_local_db_as_backup(storage_client, _home, cloud):
    _fill_other_pc_cloud(_home, cloud)
    (_home / "coach.db.bak").write_text("ancienne sauvegarde")
    client = storage_client()
    assert _enable(client, replace_local=True).status_code == 200
    assert not (_home / "coach.db").exists()
    assert not (_home / "gpx").exists() and not (_home / "history.json").exists()
    backup = make_engine(_home / "coach.db.bak")  # la base de ce PC, à la place de l'ancienne sauvegarde
    assert _activity_count(backup) == 2
    backup.dispose()


def test_copy_to_empty_cloud_leaves_no_backup(storage_client, _home):
    assert _enable(storage_client()).status_code == 200
    assert not (_home / "coach.db").exists() and not (_home / "coach.db.bak").exists()


# --- version du schéma relue en mode cloud ------------------------------------------------------


def test_cloud_schema_upgraded_elsewhere_is_detected(storage_client, cloud):
    import json

    from coach.plan.models import AppState

    client = storage_client()
    assert _enable(client).status_code == 200
    old_engine = client.app.state.repo.engine
    with Repo(make_engine(cloud.path)).transaction() as db:  # un autre PC, plus récent, a migré la base
        db.merge(AppState(key="schema_version", value_json=json.dumps({"v": 99})))
    client.now[0] += 30
    assert client.get("/api/plan").status_code == 200  # relu au plus une fois par minute
    client.now[0] += 31
    r = client.get("/api/plan")
    assert r.status_code == 409
    assert r.json() == {"code": "schema_too_new", "detail": "Mets à jour CoachCloclo sur ce PC"}
    assert client.app.state.repo is None
    assert old_engine.pool.checkedout() == 0
    assert client.get("/api/status").json()["storage"] == {
        "code": "schema_too_new",
        "detail": "Mets à jour CoachCloclo sur ce PC",
    }
    client.now[0] += 60
    assert client.get("/api/plan").status_code == 409  # la réouverture refuse toujours la base


def test_local_mode_never_rechecks_schema(storage_client, monkeypatch):
    client = storage_client()
    calls = []
    real = Repo.get_state
    monkeypatch.setattr(Repo, "get_state", lambda self, key: calls.append(key) or real(self, key))
    client.now[0] += 120
    client.get("/api/plan")
    assert "schema_version" not in calls


# --- réglages relus avant écriture --------------------------------------------------------------


def test_switch_keeps_settings_changed_meanwhile(storage_client, monkeypatch):
    from coach.api import app as app_mod

    real_enable, real_disable = app_mod.enable_cloud, app_mod.disable_cloud

    def enable_then_change(*a, **k):
        result = real_enable(*a, **k)
        # PUT /api/settings pendant la copie (route sans base, servie pendant la bascule)
        save_settings(load_settings().model_copy(update={"llm_mode": "api", "anthropic_api_key": "cle"}))
        return result

    def disable_then_change(*a, **k):
        result = real_disable(*a, **k)
        save_settings(load_settings().model_copy(update={"anthropic_model": "autre-modele"}))
        return result

    monkeypatch.setattr(app_mod, "enable_cloud", enable_then_change)
    monkeypatch.setattr(app_mod, "disable_cloud", disable_then_change)
    client = storage_client()
    assert _enable(client).status_code == 200
    s = load_settings()
    assert (s.storage_mode, s.llm_mode, s.anthropic_api_key) == ("turso", "api", "cle")
    assert client.delete("/api/storage/cloud").status_code == 200
    s = load_settings()
    assert (s.storage_mode, s.turso_token, s.llm_mode, s.anthropic_model) == ("local", None, "api", "autre-modele")


# --- fichiers locaux restants au démarrage en mode cloud ----------------------------------------


def test_cloud_startup_keeps_leftover_db_as_backup(storage_client, _home, cloud):
    (_home / "coach.db.bak").write_text("ancienne sauvegarde")
    _start_in_cloud_mode(cloud, fail=None)  # coach.db, gpx/ et history.json restés d'une bascule
    client = storage_client()
    assert client.get("/api/plan").status_code == 200
    assert not (_home / "coach.db").exists()
    assert not (_home / "gpx").exists() and not (_home / "history.json").exists()
    backup = make_engine(_home / "coach.db.bak")  # jamais supprimé : renommé, à la place de l'ancienne sauvegarde
    assert _activity_count(backup) == 2
    backup.dispose()


def test_failed_adoption_backup_survives_cloud_restart(storage_client, _home, cloud, monkeypatch):
    _fill_other_pc_cloud(_home, cloud)
    real_replace = switch_mod.os.replace
    blocked = [True]

    def replace(src, dst):
        if blocked[0] and str(dst).endswith("coach.db.bak"):
            raise PermissionError("coach.db tenu par l'antivirus")
        return real_replace(src, dst)

    monkeypatch.setattr(switch_mod.os, "replace", replace)
    client = storage_client()
    assert _enable(client, replace_local=True).status_code == 200
    assert (_home / "coach.db").exists() and load_settings().storage_mode == "turso"

    storage_client()  # redémarrage en mode cloud, renommage toujours impossible : coach.db reste
    assert (_home / "coach.db").exists()
    blocked[0] = False
    storage_client()  # redémarrage suivant : coach.db devient coach.db.bak
    assert not (_home / "coach.db").exists()
    backup = make_engine(_home / "coach.db.bak")
    assert _activity_count(backup) == 2  # les données de ce PC, jamais envoyées dans le cloud
    backup.dispose()


def test_cloud_startup_survives_undeletable_leftovers(storage_client, _home, cloud, monkeypatch):
    from coach.api import app as app_mod

    def locked(home, **kwargs):
        raise PermissionError("coach.db ouvert")

    monkeypatch.setattr(app_mod, "delete_local_files", locked)
    _start_in_cloud_mode(cloud, fail=None)
    assert storage_client().get("/api/plan").status_code == 200


def test_unreachable_cloud_startup_keeps_local_files(storage_client, _home, cloud):
    _start_in_cloud_mode(cloud, CloudUnreachable("Base cloud injoignable"))
    storage_client()
    assert (_home / "coach.db").exists() and (_home / "history.json").exists()


# --- mise à jour d'une installation existante ---------------------------------------------------


def test_upgrade_from_pre_cloud_install(_home, fake_garmin):
    import json

    from sqlalchemy import text

    from coach.plan.models import AppState, GarminLock, GpxFile
    from coach.services.sync import SYNC_KEY
    from tests.plan.factories import make_goal

    gpx = (FIXTURES / "climb.gpx").read_bytes()
    (_home / "gpx").mkdir()
    (_home / "gpx" / "1.gpx").write_bytes(gpx)
    engine = make_engine(_home / "coach.db")
    with Repo(engine).transaction() as db:
        db.add(make_goal(gpx_path=str(_home / "gpx" / "1.gpx")))
    with engine.begin() as c:  # schéma d'avant le stockage cloud : ni état, ni GPX, ni verrou en base
        for model in (AppState, GpxFile, GarminLock):
            c.execute(text(f"DROP TABLE {model.__tablename__}"))
    engine.dispose()
    (_home / "history.json").write_text(json.dumps({"status": "done", "imported": 42}), encoding="utf-8")
    (_home / "settings.json").write_text(
        json.dumps({"llm_mode": "cli", "last_sync_at": "2026-11-01T08:00:00+00:00", "proposal_due": True}),
        encoding="utf-8",
    )
    app = create_app(
        lan=False,
        garmin_factory=lambda: fake_garmin,
        llm_factory=lambda: FakeLLMProvider([adjustment_json()] * 3),
        login_client=FakeLogin(False),
        extra_hosts={"testserver"},
    )
    repo = app.state.repo
    assert repo.gpx(1) == gpx
    assert repo.get_state("history")["status"] == "done" and repo.get_state("history")["imported"] == 42
    assert repo.get_state(SYNC_KEY)["proposal_due"] is True
    assert repo.get_state(SYNC_KEY)["last_sync_at"].startswith("2026-11-01")
    runner = FakeRunner()
    app.state.history = runner
    client = TestClient(app, headers={"X-Coach": "1"})
    assert client.post("/api/sync").status_code == 200
    assert runner.calls == 0  # historique déjà importé : pas de nouvel import
    for name in ("coach.db", "history.json", "settings.json", "gpx/1.gpx"):
        assert (_home / name).exists(), name


def test_settings_repr_hides_secrets():
    from coach.config import Settings

    text = repr(Settings(anthropic_api_key="cle-secrete", turso_token="jeton-secret"))
    assert "cle-secrete" not in text and "jeton-secret" not in text


def test_llm_usage_empty(make_client):
    body = make_client().get("/api/llm-usage").json()
    assert body["recent"] == [] and body["avg_generation_eur"] is None


def test_llm_usage_lists_rows_with_timezone(make_client, repo):
    repo.add(LlmUsage(kind="generation", mode="cli", model="m", attempts=1, input_tokens=1,
                      output_tokens=1, cost_usd=0.5, duration_ms=1, status="ok"))
    body = make_client().get("/api/llm-usage").json()
    assert body["recent"][0]["cost_eur"] == pytest.approx(0.46)
    assert body["recent"][0]["created_at"].endswith("+00:00")
    assert body["month"]["generations"] == 1


# --- journaux de diagnostic -------------------------------------------------------------


def test_diagnostics_default_off_and_toggle(make_client):
    c = make_client()
    v = c.get("/api/diagnostics").json()
    assert v["trace_claude"] is False and v["trace_garmin"] is False
    assert v["logs_dir"].endswith("logs") and v["can_open"] is False
    v = c.put("/api/diagnostics", json={"trace_claude": True}).json()
    assert v["trace_claude"] is True and v["trace_garmin"] is False
    assert load_settings().trace_claude is True


def test_settings_put_keeps_trace_flags(make_client):
    c = make_client()
    c.put("/api/diagnostics", json={"trace_garmin": True})
    c.put("/api/settings", json={"llm_mode": "cli"})
    assert load_settings().trace_garmin is True


_HORIZON = {"type": "route", "distance_km": "10", "race_date": "2027-04-11", "priority": "secondaire"}


def test_post_goal_returns_block_notice(make_client):
    client = make_client(llm=FakeLLMProvider([valid_plan_json(14, 3)]))
    _accepted_goal(client)
    first = client.post("/api/goals", data=_HORIZON).json()
    assert first["notice"] is None and first["goal"]["proximity_label"] is None
    body = client.post("/api/goals", data={**_HORIZON, "race_date": "2027-04-12"}).json()
    assert body["notice"] == (
        "Course sur route de 10 km (11/04) + Course sur route de 10 km (12/04) seront préparés comme un seul bloc."
    )
    assert body["goal"]["proximity_label"] == "Bloc avec Course sur route de 10 km (11/04)"
    r = client.patch(f"/api/goals/{body['goal']['id']}", json={"target_time": "0:50"})
    assert r.json()["notice"] is not None


def test_status_goals_have_proximity_label(make_client):
    client = make_client(llm=FakeLLMProvider([valid_plan_json(14, 3)]))
    principal = _accepted_goal(client)
    client.post("/api/goals", data=_HORIZON)
    client.post("/api/goals", data={**_HORIZON, "race_date": "2027-04-12"})
    labels = {g["race_date"]: g["proximity_label"] for g in client.get("/api/status").json()["goals"]}
    assert labels[principal["race_date"]] is None
    assert labels["2027-04-11"] == "Bloc avec Course sur route de 10 km (12/04)"
    assert labels["2027-04-12"] == "Bloc avec Course sur route de 10 km (11/04)"
    horizon = client.get("/api/plan").json()["horizon"]
    assert [g["proximity_label"] for g in horizon] == [labels["2027-04-11"], labels["2027-04-12"]]


def test_delete_goal_from_block_clears_label(make_client):
    client = make_client(llm=FakeLLMProvider([valid_plan_json(14, 3)]))
    _accepted_goal(client)
    sat = client.post("/api/goals", data=_HORIZON).json()["goal"]
    client.post("/api/goals", data={**_HORIZON, "race_date": "2027-04-12"})
    assert client.delete(f"/api/goals/{sat['id']}").status_code == 200
    labels = {g["race_date"]: g["proximity_label"] for g in client.get("/api/status").json()["goals"]}
    assert labels["2027-04-12"] is None


# --- lectures groupées : envois vers la base distante ------------------------------------------------


def _seed_cloud(repo: Repo, *, with_cycle: bool = True) -> None:
    from coach.plan.models import Event, Goal
    from tests.plan.factories import make_db_session, make_goal

    repo.add(make_goal(race_date=date(2027, 1, 31)))
    repo.add(make_goal(race_date=date(2027, 6, 1), priority="secondaire"))
    repo.add(make_goal(race_date=date(2026, 6, 1), status="done"))
    repo.add(make_cycle(status="done", end_date=date(2026, 9, 1)))
    if with_cycle:
        cycle = repo.add(make_cycle())
        s1 = repo.add(make_db_session(cycle.id, week_index=1))
        repo.add(make_db_session(cycle.id, week_index=2))
        repo.add(Event(cycle_id=cycle.id, kind="injury", start_date=date(2026, 11, 1), end_date=None))
        repo.add(make_activity(garmin_activity_id=1, date=date(2026, 10, 27), session_id=s1.id))
        repo.add(make_activity(garmin_activity_id=2, date=date(2026, 10, 28)))
        repo.add(make_activity(garmin_activity_id=3, date=date(2026, 12, 20)))


@pytest.fixture
def cloud_pair(make_client, tmp_path):
    """(client sur base distante simulée, serveur, client sur SQLite local), même contenu, échauffés."""
    server = FakeHrana(tmp_path / "hrana.db")
    remote = Repo(prepare_engine(remote_engine("x.turso.io", STORAGE_TOKEN, transport=server.transport)))
    local = Repo(make_engine(tmp_path / "local.db"))
    for r in (remote, local):
        _seed_cloud(r)
        save_state(r, HistoryState(status="done"))
    remote.get_state("warmup")
    return make_client(db=remote), server, make_client(db=local)


def _sends_of(server: FakeHrana, client, url: str) -> int:
    before = server.sends
    assert client.get(url).status_code == 200
    return server.sends - before


def test_cloud_and_local_count_pending_done(make_client, tmp_path):
    """Séance réalisée en attente d'analyse : même compte sur base distante et en local."""
    from sqlmodel import select

    from coach.plan.models import Session

    server = FakeHrana(tmp_path / "hrana.db")
    remote = Repo(prepare_engine(remote_engine("x.turso.io", STORAGE_TOKEN, transport=server.transport)))
    local = Repo(make_engine(tmp_path / "local.db"))
    for r in (remote, local):
        _seed_cloud(r)
        save_state(r, HistoryState(status="done"))
        with r.transaction() as db:
            s = db.exec(select(Session).where(Session.week_index == 1)).one()
            s.status = "done"
            db.add(s)
            sid = s.id
        add_pending_done(r, sid)
    client, local_client = make_client(db=remote), make_client(db=local)
    for url in ("/api/status", "/api/plan"):
        got, expected = client.get(url), local_client.get(url)
        assert got.status_code == 200, url
        assert got.json()["cycle"]["pending_done"] == expected.json()["cycle"]["pending_done"] == 1


def test_plan_at_most_3_sends(cloud_pair):
    client, server, _ = cloud_pair
    assert _sends_of(server, client, "/api/plan") <= 3


def test_status_at_most_3_sends(cloud_pair, make_client, tmp_path):
    client, server, _ = cloud_pair
    assert _sends_of(server, client, "/api/status") <= 3
    # sans cycle actif : last_cycle est lu en plus
    server2 = FakeHrana(tmp_path / "h2.db")
    remote = Repo(prepare_engine(remote_engine("x.turso.io", STORAGE_TOKEN, transport=server2.transport)))
    _seed_cloud(remote, with_cycle=False)
    remote.get_state("warmup")
    client2 = make_client(db=remote)
    sends = _sends_of(server2, client2, "/api/status")
    assert sends <= 3
    assert client2.get("/api/status").json()["last_cycle"] is not None


def test_activities_at_most_3_sends(cloud_pair):
    client, server, _ = cloud_pair
    assert _sends_of(server, client, "/api/activities?week=1") <= 3


def test_cloud_and_local_json_identical(cloud_pair):
    client, _, local = cloud_pair
    for url in ("/api/plan", "/api/activities?week=1", "/api/status"):
        got, expected = client.get(url).json(), local.get(url).json()
        if url == "/api/status":  # l'état Garmin et les réglages ne dépendent pas de la base
            got.pop("history"), expected.pop("history")
        assert got == expected, url


def test_activities_do_not_load_raw_json(cloud_pair):
    client, server, _ = cloud_pair
    client.get("/api/activities?week=1")
    assert not any("raw_json" in sql for sql in server.statements()[-4:])
    assert client.get("/api/activities?week=1").json()


def test_trail_activities_since_without_raw_json(cloud_pair):
    """Sorties trail récentes seulement, sans le JSON brut."""
    client, server, _ = cloud_pair
    repo = client.app.state.repo
    today = date.today()
    for gid, type_key, days in [(71, "trail_running", 3), (72, "running", 3), (73, "trail_running", 60)]:
        repo.add(make_activity(garmin_activity_id=gid, type_key=type_key, date=today - timedelta(days=days)))
    before = len(server.statements())
    rows = client.get(f"/api/activities/trail?since={today - timedelta(days=56)}").json()
    assert [(r["type_key"], r["date"]) for r in rows] == [("trail_running", (today - timedelta(days=3)).isoformat())]
    assert not any("raw_json" in sql for sql in server.statements()[before:])


def test_plan_exposes_session_d_plus(make_client):
    plan = make_plan(14, [3] * 13 + [2], estimated_time_s=19800)
    plan.weeks[0].sessions[0].d_plus_m = 600
    client = make_client(llm=FakeLLMProvider([plan.model_dump_json()]))
    _create_goal(client)
    assert client.post("/api/cycle/generate").status_code == 200
    sessions = client.get("/api/plan").json()["weeks"][0]["sessions"]
    assert [s["d_plus_m"] for s in sessions] == [600, None, None]
