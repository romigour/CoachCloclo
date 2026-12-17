import httpx
import pytest

from coach.api.deps import hash_pin
from coach.config import load_settings, save_settings
from coach.parcours import geocode
from coach.parcours.models import (
    BuildRequest,
    ClimbsRequest,
    ClimbsResult,
    ParcoursError,
    RouteRequest,
    RouteResult,
)
from coach.parcours.trace import to_gpx
from coach.parcours.ways import PathSection, WaysLayer
from coach.services.packs import PackJob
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

    def start_climbs(self, req):
        self.requests.append(req)
        return "c1"

    def state(self, job_id):
        return self.states.get(job_id)

    def gpx_file(self, job_id, proposal_id):
        if (job_id, proposal_id) == ("j1", "p1"):
            return "boucle-12-3km-dplus-240m.gpx", GPX
        return None

    def ways(self, job_id):
        if job_id != "j1":
            return None
        return WaysLayer(sections=[PathSection(geometry=[(48.0, 6.0), (48.001, 6.0)], cls="car_free", forest_share=0.5, linked=True)])

    def ways_compact(self, job_id):
        layer = self.ways(job_id)
        return None if layer is None else layer.compact()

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


def test_job_request_accepts_pois(make_client, runner):
    c = make_client(parcours_runner=runner)
    r = c.post("/api/parcours/jobs", json={**LOOP, "pois": True})
    assert r.status_code == 202
    assert runner.requests[0].pois is True
    c.post("/api/parcours/jobs", json=LOOP)
    assert runner.requests[1].pois is False


def test_job_request_accepts_points_and_direction(make_client, runner):
    c = make_client(parcours_runner=runner)
    points = [{"lat": 45.91, "lon": 6.1}, {"lat": 45.9, "lon": 6.12}]
    r = c.post("/api/parcours/jobs", json={**LOOP, "via": points, "direction": "no"})
    assert r.status_code == 202
    assert [p.model_dump() for p in runner.requests[0].via] == points
    assert runner.requests[0].direction == "no"
    # Corps envoyé par la version précédente.
    assert c.post("/api/parcours/jobs", json=LOOP).status_code == 202
    assert runner.requests[1].via == [] and runner.requests[1].direction is None
    assert c.post("/api/parcours/jobs", json={**LOOP, "via": points * 6}).status_code == 422


def test_job_request_accepts_a_climb(make_client, runner):
    c = make_client(parcours_runner=runner)
    climb = {
        "bottom": {"lat": 45.91, "lon": 6.1}, "top": {"lat": 45.92, "lon": 6.1}, "length_m": 1200,
    }
    assert c.post("/api/parcours/jobs", json={**LOOP, "climb": climb}).status_code == 202
    assert runner.requests[0].climb.model_dump() == climb


def test_post_climbs(make_client, runner):
    c = make_client(parcours_runner=runner)
    r = c.post("/api/parcours/climbs", json={"center": {"lat": 45.9, "lon": 6.1}, "radius_km": 8})
    assert r.status_code == 202 and r.json() == {"id": "c1"}
    assert isinstance(runner.requests[0], ClimbsRequest) and runner.requests[0].radius_km == 8
    c.post("/api/parcours/climbs", json={"center": {"lat": 45.9, "lon": 6.1}})
    assert runner.requests[1].radius_km == 5


@pytest.mark.parametrize("radius", [1, 11, "loin"])
def test_climbs_radius_is_checked(make_client, runner, radius):
    c = make_client(parcours_runner=runner)
    body = {"center": {"lat": 45.9, "lon": 6.1}, "radius_km": radius}
    r = c.post("/api/parcours/climbs", json=body)
    assert r.status_code == 422 and r.json()["code"] == "invalid" and runner.requests == []


def test_job_state_has_its_kind(make_client, runner):
    result = ClimbsResult(climbs=[], message="Aucune côte à 5 km")
    runner.states["c1"] = JobState(id="c1", kind="climbs", status="done", result=result)
    c = make_client(parcours_runner=runner)
    body = c.get("/api/parcours/jobs/c1").json()
    assert body["kind"] == "climbs"
    assert body["result"] == {"climbs": [], "message": "Aucune côte à 5 km"}
    assert c.get("/api/parcours/jobs/j1").json()["kind"] == "routes"


def test_job_state_gives_the_minimum_distance(make_client, runner):
    result = RouteResult(proposals=[], message="Il faut au moins 14 km", min_distance_km=14)
    runner.states["j2"] = JobState(id="j2", status="done", result=result)
    c = make_client(parcours_runner=runner)
    assert c.get("/api/parcours/jobs/j2").json()["result"]["min_distance_km"] == 14
    assert c.get("/api/parcours/jobs/j1").json()["result"]["min_distance_km"] is None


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
        "id": "j1", "kind": "routes", "status": "done", "stage": None, "detail": None,
        "error": None,
        "result": {
            "proposals": [], "message": "rien", "notice": None, "min_distance_km": None,
            "too_far": False,
        },
        "ways": False,
    }


def test_get_ways(make_client, runner):
    r = make_client(parcours_runner=runner).get("/api/parcours/jobs/j1/ways")
    assert r.status_code == 200
    assert r.json() == {
        "classes": ["car_free", "quasi_car_free", "small_road", "road", "major_road", "steps"],
        "sections": [[0, 1, 50, [4800000, 600000, 100, 0]]],
    }


def test_get_ways_is_compressed(make_client, runner):
    big = [PathSection(geometry=[(48.0 + i * 1e-4, 6.0), (48.0 + i * 1e-4, 6.001)], cls="road", forest_share=0, linked=True) for i in range(300)]
    runner.ways = lambda job_id: WaysLayer(sections=big)
    r = make_client(parcours_runner=runner).get("/api/parcours/jobs/j1/ways", headers={"Accept-Encoding": "gzip"})
    assert r.status_code == 200 and r.headers["content-encoding"] == "gzip"
    assert len(r.json()["sections"]) == 300


def test_get_ways_unknown_404(make_client, runner):
    r = make_client(parcours_runner=runner).get("/api/parcours/jobs/zzz/ways")
    assert r.status_code == 404 and r.json()["code"] == "not_found"
    assert r.json()["detail"] == "Chemins introuvables"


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
    runner.clear_error = ParcoursError("Une génération ou une opération sur les cartes est en cours")
    r = make_client(parcours_runner=runner).delete("/api/parcours/cache")
    assert r.status_code == 422 and r.json()["code"] == "invalid"


def test_parcours_requires_pin_in_lan(make_client, runner):
    save_settings(load_settings().model_copy(update={"pin_hash": hash_pin("1234")}))
    c = make_client(lan=True, parcours_runner=runner)
    assert c.get("/api/parcours/jobs/j1").json()["code"] == "pin_required"
    assert c.post("/api/parcours/jobs", json=LOOP).status_code == 401
    assert c.post("/api/parcours/climbs", json={"center": LOOP["start"]}).status_code == 401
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


class FakePacksService:
    def __init__(self):
        self.calls = []
        self.current = None

    def view(self, refresh=False):
        self.calls.append(("view", refresh))
        return {
            "packs": [{"id": "nancy-2026-12", "nom": "Nancy", "status": "installed"}],
            "catalogue_at": "2026-12-02T10:00:00+00:00",
            "job": self.current,
        }

    def start_install(self, pack_id):
        self.calls.append(("install", pack_id))
        return "k1"

    def start_build(self, req):
        self.calls.append(("build", req))
        return "k2"

    def job(self):
        return self.current

    def cancel(self):
        self.calls.append(("cancel",))

    def remove(self, pack_id, refuser):
        if pack_id == "inconnu":
            raise ParcoursError("Le pack « inconnu » n'est pas installé.")
        self.calls.append(("remove", pack_id, refuser))

    def proposal(self, pack_id):
        return {"url": "https://github.com/x", "toml": 'nom = "epinal"\n'}


BUILD = {"nom": "epinal", "lat": 48.1724, "lon": 6.4496, "cote_km": 20}


@pytest.fixture
def packs_svc():
    return FakePacksService()


def test_packs_view(make_client, packs_svc):
    c = make_client(packs_service=packs_svc)
    r = c.get("/api/parcours/packs")
    assert r.status_code == 200
    assert r.json() == {
        "packs": [{"id": "nancy-2026-12", "nom": "Nancy", "status": "installed"}],
        "catalogue_at": "2026-12-02T10:00:00+00:00",
        "job": None,
    }
    c.get("/api/parcours/packs?refresh=1")
    assert packs_svc.calls == [("view", False), ("view", True)]


def test_packs_install_and_build(make_client, packs_svc):
    c = make_client(packs_service=packs_svc)
    r = c.post("/api/parcours/packs/nancy-2026-12/install")
    assert r.status_code == 202 and r.json() == {"id": "k1"}
    r = c.post("/api/parcours/packs/build", json=BUILD)
    assert r.status_code == 202 and r.json() == {"id": "k2"}
    kind, req = packs_svc.calls[1]
    assert kind == "build" and isinstance(req, BuildRequest) and req.cote_km == 20


@pytest.mark.parametrize("change", [{"cote_km": 25}, {"nom": "Épinal"}, {"lat": 90}])
def test_packs_build_validation(make_client, packs_svc, change):
    r = make_client(packs_service=packs_svc).post("/api/parcours/packs/build", json={**BUILD, **change})
    assert r.status_code == 422 and r.json()["code"] == "invalid"
    assert packs_svc.calls == []


def test_packs_job(make_client, packs_svc):
    c = make_client(packs_service=packs_svc)
    r = c.get("/api/parcours/packs/job")
    assert r.status_code == 404 and r.json()["code"] == "not_found"
    packs_svc.current = PackJob(id="k1", kind="install", pack_nom="Nancy", status="running", detail="2 / 24 Mo")
    r = c.get("/api/parcours/packs/job")
    assert r.status_code == 200 and r.json() == {
        "id": "k1", "kind": "install", "pack_nom": "Nancy", "status": "running",
        "detail": "2 / 24 Mo", "error": None,
    }
    assert c.get("/api/parcours/packs").json()["job"]["id"] == "k1"
    r = c.delete("/api/parcours/packs/job")
    assert r.status_code == 200 and packs_svc.calls[-1] == ("cancel",)


def test_packs_remove(make_client, packs_svc):
    c = make_client(packs_service=packs_svc)
    r = c.delete("/api/parcours/packs/metz-2026-06?refuser=1")
    assert r.status_code == 200 and packs_svc.calls == [("remove", "metz-2026-06", True)]
    c.delete("/api/parcours/packs/metz-2026-06")
    assert packs_svc.calls[-1] == ("remove", "metz-2026-06", False)
    r = c.delete("/api/parcours/packs/inconnu")
    assert r.status_code == 422 and r.json()["code"] == "invalid"
    assert r.json()["detail"] == "Le pack « inconnu » n'est pas installé."


def test_packs_proposal(make_client, packs_svc):
    r = make_client(packs_service=packs_svc).get("/api/parcours/packs/epinal-2026-12/proposal")
    assert r.status_code == 200 and r.json() == {"url": "https://github.com/x", "toml": 'nom = "epinal"\n'}


def test_packs_require_pin_in_lan(make_client, packs_svc):
    save_settings(load_settings().model_copy(update={"pin_hash": hash_pin("1234")}))
    c = make_client(lan=True, packs_service=packs_svc)
    assert c.get("/api/parcours/packs").status_code == 401
    assert c.post("/api/parcours/packs/build", json=BUILD).status_code == 401


# --- envoi sur la montre ---------------------------------------------------------------


def test_send_course_to_garmin(make_client, runner, fake_garmin):
    c = make_client(parcours_runner=runner)
    r = c.post("/api/parcours/jobs/j1/proposals/p1/garmin", json={"name": "  Ma boucle  "})
    assert r.status_code == 200
    cid = r.json()["course_id"]
    assert fake_garmin.courses[cid]["courseName"] == "Ma boucle"
    assert len(fake_garmin.courses[cid]["geoPoints"]) == 3
    assert r.json()["points_sent"] is True


def test_send_course_reports_points_not_sent(make_client, runner, fake_garmin):
    from coach.garmin.port import GarminRejected
    from coach.parcours.models import RoutePoi

    poi = RoutePoi(name="Mont", category="peak", label="Sommet", lat=48.001, lon=6.0, km=0.1, objective=False)
    gpx = to_gpx([(48.0, 6.0, 200.0), (48.001, 6.0, 210.0), (48.002, 6.001, 205.0)], "x", [poi])
    runner.gpx_file = lambda job_id, proposal_id: ("a.gpx", gpx)
    original = fake_garmin.create_course

    def picky(course):
        if course["coursePoints"]:
            raise GarminRejected("400")
        return original(course)

    fake_garmin.create_course = picky
    r = make_client(parcours_runner=runner).post("/api/parcours/jobs/j1/proposals/p1/garmin", json={"name": "x"})
    assert r.status_code == 200 and r.json()["points_sent"] is False
    assert fake_garmin.courses[r.json()["course_id"]]["coursePoints"] == []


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
