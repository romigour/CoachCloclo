import httpx
import pytest

from coach.api.deps import hash_pin
from coach.config import load_settings, save_settings
from coach.parcours import geocode
from coach.parcours.models import ParcoursError, RouteRequest, RouteResult
from coach.parcours.trace import to_gpx
from coach.services.parcours import JobState
from tests.api.test_app import make_client  # noqa: F401  (fixture)
from tests.api.test_app import _history_done, _home, fake_garmin  # noqa: F401

GPX = to_gpx([(48.0, 6.0, 200.0), (48.001, 6.0, 210.0), (48.002, 6.001, 205.0)], "x")
LOOP = {"kind": "loop", "start": {"lat": 45.9, "lon": 6.1}, "distance_km": 10}


class FakeRunner:
    def __init__(self):
        self.requests = []
        self.cleared = 0
        self.clear_error = None
        self.states = {"j1": JobState(id="j1", status="done", stage=None, result=RouteResult(proposals=[], message="rien"))}

    def start(self, req):
        self.requests.append(req)
        return "j1"

    def state(self, job_id):
        return self.states.get(job_id)

    def gpx_file(self, job_id, proposal_id):
        if (job_id, proposal_id) == ("j1", "p1"):
            return "boucle-12-3km-dplus-240m.gpx", GPX
        return None

    def clear_cache(self):
        if self.clear_error:
            raise self.clear_error
        self.cleared += 1


@pytest.fixture
def runner():
    return FakeRunner()


def test_post_job_returns_id(make_client, runner):
    c = make_client(parcours_runner=runner)
    r = c.post("/api/parcours/jobs", json=LOOP)
    assert r.status_code == 202 and r.json() == {"id": "j1"}
    assert isinstance(runner.requests[0], RouteRequest) and runner.requests[0].distance_km == 10


def test_post_job_validation_422(make_client, runner):
    c = make_client(parcours_runner=runner)
    r = c.post("/api/parcours/jobs", json={**LOOP, "distance_km": 2})
    assert r.status_code == 422 and r.json()["code"] == "invalid"
    assert runner.requests == []


def test_get_job_state(make_client, runner):
    c = make_client(parcours_runner=runner)
    r = c.get("/api/parcours/jobs/j1")
    assert r.status_code == 200
    assert r.json() == {
        "id": "j1", "status": "done", "stage": None, "detail": None, "error": None,
        "result": {"proposals": [], "message": "rien"},
    }


def test_unknown_job_404(make_client, runner):
    c = make_client(parcours_runner=runner)
    r = c.get("/api/parcours/jobs/zzz")
    assert r.status_code == 404 and r.json()["code"] == "not_found"
    assert r.json()["detail"] == "Génération introuvable"


def test_download_gpx_headers(make_client, runner):
    c = make_client(parcours_runner=runner)
    r = c.get("/api/parcours/jobs/j1/proposals/p1.gpx")
    assert r.status_code == 200 and r.text == GPX
    assert r.headers["content-type"].startswith("application/gpx+xml")
    assert r.headers["content-disposition"] == 'attachment; filename="boucle-12-3km-dplus-240m.gpx"'
    missing = c.get("/api/parcours/jobs/j1/proposals/p9.gpx")
    assert missing.status_code == 404 and missing.json()["detail"] == "Parcours introuvable"


def test_clear_cache(make_client, runner):
    c = make_client(parcours_runner=runner)
    r = c.delete("/api/parcours/cache")
    assert r.status_code == 200 and r.json() == {"status": "cleared"} and runner.cleared == 1


def test_clear_cache_refused_while_running(make_client, runner):
    runner.clear_error = ParcoursError("Une génération est en cours")
    r = make_client(parcours_runner=runner).delete("/api/parcours/cache")
    assert r.status_code == 422 and r.json()["code"] == "invalid"


def test_parcours_requires_pin_in_lan(make_client, runner):
    save_settings(load_settings().model_copy(update={"pin_hash": hash_pin("1234")}))
    c = make_client(lan=True, parcours_runner=runner)
    assert c.get("/api/parcours/jobs/j1").json()["code"] == "pin_required"
    assert c.post("/api/parcours/jobs", json=LOOP).status_code == 401
    assert c.get("/api/parcours/geocode?q=Annecy").status_code == 401
    c.post("/api/auth/pin", json={"pin": "1234"})
    assert c.get("/api/parcours/jobs/j1").status_code == 200


@pytest.fixture
def nominatim(monkeypatch):
    seen = []

    def install(handler):
        def handler_spy(request):
            seen.append(request)
            return handler(request)

        real = httpx.Client
        monkeypatch.setattr(
            geocode.httpx, "Client", lambda *a, **k: real(transport=httpx.MockTransport(handler_spy))
        )
        monkeypatch.setattr(geocode, "_last_call", None)
        monkeypatch.setattr(geocode.time, "sleep", lambda s: None)
        return seen

    return install


def test_geocode_proxies_nominatim(make_client, runner, nominatim):
    seen = nominatim(lambda r: httpx.Response(200, json=[{"display_name": "Annecy, Savoie", "lat": "45.9", "lon": "6.12"}]))
    c = make_client(parcours_runner=runner)
    r = c.get("/api/parcours/geocode", params={"q": "Annecy"}, headers={"Authorization": "x", "Cookie": "a=b"})
    assert r.status_code == 200 and r.json() == [{"name": "Annecy, Savoie", "lat": 45.9, "lon": 6.12}]
    req = seen[0]
    assert set(req.url.params) == {"q", "format", "limit", "accept-language"}
    assert not {"cookie", "authorization", "x-coach", "referer", "origin"} & set(req.headers)
    assert req.headers["user-agent"].startswith("CoachCloclo/")


def test_geocode_unavailable_503(make_client, runner, nominatim):
    nominatim(lambda r: httpx.Response(503))
    r = make_client(parcours_runner=runner).get("/api/parcours/geocode?q=Annecy")
    assert r.status_code == 503 and r.json()["code"] == "parcours_unavailable"


@pytest.mark.parametrize("q", ["a", "x" * 201])
def test_geocode_validates_q_length(make_client, runner, q):
    r = make_client(parcours_runner=runner).get("/api/parcours/geocode", params={"q": q})
    assert r.status_code == 422


def test_job_state_exposes_download_detail(make_client, runner):
    runner.states["j2"] = JobState(
        id="j2", status="running", stage="zone", detail="Téléchargement des chemins (2/6)"
    )
    c = make_client(parcours_runner=runner)
    body = c.get("/api/parcours/jobs/j2").json()
    assert body["stage"] == "zone" and body["detail"] == "Téléchargement des chemins (2/6)"


# --- envoi sur la montre ---------------------------------------------------------------


def test_send_course_to_garmin(make_client, runner, fake_garmin):
    c = make_client(parcours_runner=runner)
    r = c.post("/api/parcours/jobs/j1/proposals/p1/garmin", json={"name": "  Ma boucle  "})
    assert r.status_code == 200
    cid = r.json()["course_id"]
    assert fake_garmin.courses[cid]["courseName"] == "Ma boucle"
    assert len(fake_garmin.courses[cid]["geoPoints"]) == 3


def test_send_course_unknown_404(make_client, runner, fake_garmin):
    r = make_client(parcours_runner=runner).post("/api/parcours/jobs/j1/proposals/p9/garmin", json={"name": "x"})
    assert r.status_code == 404 and r.json()["detail"] == "Parcours introuvable"
    assert fake_garmin.courses == {}


@pytest.mark.parametrize("name", ["", "   ", "x" * 61])
def test_send_course_invalid_name_422(make_client, runner, fake_garmin, name):
    r = make_client(parcours_runner=runner).post("/api/parcours/jobs/j1/proposals/p1/garmin", json={"name": name})
    assert r.status_code == 422 and fake_garmin.courses == {}


def test_send_course_garmin_auth_401(make_client, runner):
    r = make_client(parcours_runner=runner, garmin="auth").post(
        "/api/parcours/jobs/j1/proposals/p1/garmin", json={"name": "x"}
    )
    assert r.status_code == 401
