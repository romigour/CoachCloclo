"""Service du générateur de parcours : de bout en bout sur une zone réelle (fixture
Fontainebleau, aucun accès réseau) et tâche de fond annulable."""

import gc
import gzip
import json
import math
import re
import shutil
import threading
import time
import weakref

import pytest

from coach.analysis.gpx import analyze_gpx
from coach.parcours.geo import LocalProjection, haversine_m
from coach.parcours.graph_cache import GraphCache
from coach.parcours.models import (
    ClimbRef,
    ClimbsRequest,
    ElevationGoal,
    ZoneUnavailable,
    LatLon,
    ParcoursError,
    RouteProposal,
    RouteRequest,
    TerrainPrefs,
)
from coach.parcours.osm import OsmData, classify
from coach.parcours.zone import JobCancelled, ZoneStore, request_bbox
from coach.services import CoachError
from coach.parcours import ways as ways_mod
from coach.services import parcours as svc
from coach.services.parcours import (
    JobState,
    ParcoursRunner,
    d_plus_notice,
    find_climbs,
    generate_routes,
)
from tests.fixtures.parcours.make_fixture import FIXTURE_DIR, FIXTURE_NOW, FIXTURE_START
from tests.parcours.factories import FlatGrid, HillGrid, grid_node, grid_osm, make_poi, pt, way
from tests.parcours.helpers import mk_check

# Hors de la fixture : aucun chemin de la zone synthétique à moins de 300 m.
FAR_POINT = pt(-2000, -2000)
# Arrivée d'un A→B dans la fixture (~ 700 m au nord-est du départ).
FIXTURE_END = (48.4500, 2.6550)


class FixtureDownloader:
    """La fixture doit tout contenir : tout téléchargement est une erreur."""

    def overpass(self, query, cancelled=None, progress=None):
        raise AssertionError("Téléchargement Overpass inattendu")

    def elevation_tile(self, z, x, y):
        raise AssertionError(f"Téléchargement de tuile inattendu : {z}/{x}/{y}")


@pytest.fixture
def fixture_store(tmp_path):
    """Fabrique de ZoneStore sur une copie du cache de la fixture (jamais écrit dans le dépôt)."""

    def make():
        root = tmp_path / "cache"
        if not root.exists():
            shutil.copytree(FIXTURE_DIR, root)
        return ZoneStore(root, FixtureDownloader(), now=lambda: FIXTURE_NOW)

    return make


class SyntheticStore:
    """Zone synthétique (grille 20 × 20 de pas 200 m depuis factories.ORIGIN, soit
    152 km de chemins), altitude plate."""

    def __init__(self, osm: OsmData | None = None):
        self.osm = osm or grid_osm()
        self.cleared = 0
        self.closed = 0

    def load(self, bbox, progress=None, cancelled=lambda: False):
        return self.osm, FlatGrid(100.0)

    def clear(self):
        self.cleared += 1

    def close(self):
        self.closed += 1


class SlowStore(SyntheticStore):
    """Le chargement attend `release` ou l'annulation du job."""

    def __init__(self):
        super().__init__()
        self.release = threading.Event()

    def load(self, bbox, progress=None, cancelled=lambda: False):
        while not self.release.wait(0.01):
            if cancelled():
                raise JobCancelled()
        return super().load(bbox, progress, cancelled)


class FailingStore(SyntheticStore):
    def __init__(self, exc: Exception):
        super().__init__()
        self.exc = exc

    def load(self, bbox, progress=None, cancelled=lambda: False):
        raise self.exc


def loop_req(km=5.0, start=FIXTURE_START, car_free=True, pois=False) -> RouteRequest:
    return RouteRequest(
        kind="loop",
        start=LatLon(lat=start[0], lon=start[1]),
        distance_km=km,
        terrain=TerrainPrefs(car_free=car_free),
        pois=pois,
    )


def a_to_b_req(start, end) -> RouteRequest:
    return RouteRequest(
        kind="a_to_b",
        start=LatLon(lat=start[0], lon=start[1]),
        end=LatLon(lat=end[0], lon=end[1]),
    )


def _wait(runner: ParcoursRunner, jid: str, timeout: float = 60.0) -> JobState:
    t0 = time.monotonic()
    while time.monotonic() - t0 < timeout:
        s = runner.state(jid)
        if s is not None and s.status != "running":
            return s
        time.sleep(0.01)
    raise AssertionError(f"job {jid} toujours en cours")


# -- points d'intérêt ----------------------------------------------------------------

NOTICE_NO_OBJECTIVE = "Aucun point d'intérêt à portée de cette distance"
NOTICE_OBJECTIVE_NOT_KEPT = (
    "Points d'intérêt à portée, mais aucune boucle qui les rejoint ne respecte la demande"
)
NOTICE_OLD_MAPS = "Cartes anciennes utilisées : points d'intérêt indisponibles"
SYNTH_START = pt(2000, 2000)


def _synth_req(pois: bool, km: float = 5.0) -> RouteRequest:
    return loop_req(km=km, start=SYNTH_START, car_free=False, pois=pois)


def _synth_osm(complete: bool = True, with_poi: bool = False) -> OsmData:
    osm = grid_osm()
    osm.complete = complete
    if with_poi:
        osm.pois = [make_poi("n1", "viewpoint", 3000, 2000, name="Belvédère du test")]
    return osm


def test_fixture_with_pois_gives_an_objective(fixture_store):
    res, gpx = generate_routes(loop_req(km=5, pois=True), store=fixture_store(), seed=1)
    assert res.proposals
    assert any(p.objective for p in res.proposals)
    assert all(len(p.pois) <= 6 for p in res.proposals)
    first = next(p for p in res.proposals if p.objective)
    assert first.objective.objective and first.objective in first.pois
    assert [p.km for p in first.pois] == sorted(p.km for p in first.pois)
    assert first.objective.name in first.name
    assert "<wpt" in gpx[first.id]
    assert res.notice is None


def test_pois_off_shows_no_poi(fixture_store):
    res, gpx = generate_routes(loop_req(km=5), store=fixture_store(), seed=1)
    assert res.proposals
    assert all(p.objective is None and p.pois == [] for p in res.proposals)
    assert all("<wpt" not in g for g in gpx.values())
    assert res.notice is None


def test_a_to_b_ignores_pois(fixture_store):
    req = a_to_b_req(FIXTURE_START, FIXTURE_END).model_copy(update={"pois": True})
    res, gpx = generate_routes(req, store=fixture_store(), seed=1)
    assert res.proposals
    assert all(p.objective is None and p.pois == [] for p in res.proposals)
    assert all("<wpt" not in g for g in gpx.values())
    assert res.notice is None


def test_no_objective_in_range_gives_notice():
    res, _ = generate_routes(_synth_req(True), store=SyntheticStore(_synth_osm()), seed=1)
    assert res.proposals
    assert res.notice == NOTICE_NO_OBJECTIVE
    assert res.message is None


def _objectives_never_kept(monkeypatch) -> None:
    """Un objectif à portée, mais aucune boucle qui le rejoint n'est retenue."""
    real = svc.find_loops

    def without_objective(graph, start, req, deadline, cancelled, rng, pois=None, stats=None):
        out = real(graph, start, req, deadline, cancelled, rng)
        stats["objective_targets"] = 1
        return out

    monkeypatch.setattr(svc, "find_loops", without_objective)


def test_objectives_in_range_but_none_kept_gives_second_notice(monkeypatch):
    _objectives_never_kept(monkeypatch)
    store = SyntheticStore(_synth_osm(with_poi=True))
    res, _ = generate_routes(_synth_req(True), store=store, seed=1)
    assert res.proposals and not any(p.objective for p in res.proposals)
    assert res.notice == NOTICE_OBJECTIVE_NOT_KEPT


def test_old_maps_notice_wins_over_objective_notices(monkeypatch):
    _objectives_never_kept(monkeypatch)
    store = SyntheticStore(_synth_osm(complete=False, with_poi=True))
    res, _ = generate_routes(_synth_req(True), store=store, seed=1)
    assert res.notice == NOTICE_OLD_MAPS


def test_no_notice_without_proposal(monkeypatch):
    monkeypatch.setattr(svc, "find_loops", lambda *a, **k: [])
    res, _ = generate_routes(_synth_req(True), store=SyntheticStore(_synth_osm()), seed=1)
    assert not res.proposals and res.notice is None


def test_notice_absent_when_option_off():
    res, _ = generate_routes(_synth_req(False), store=SyntheticStore(_synth_osm()), seed=1)
    assert res.proposals and res.notice is None


def test_synthetic_poi_becomes_objective():
    store = SyntheticStore(_synth_osm(with_poi=True))
    res, gpx = generate_routes(_synth_req(True), store=store, seed=1)
    obj = next(p.objective for p in res.proposals if p.objective)
    assert obj.name == "Belvédère du test" and obj.label == "Belvédère"
    assert obj.category == "viewpoint" and obj.objective
    assert res.notice is None


def test_old_maps_notice_when_osm_incomplete():
    store = SyntheticStore(_synth_osm(complete=False))
    res, _ = generate_routes(_synth_req(True), store=store, seed=1)
    assert res.proposals
    assert res.notice == NOTICE_OLD_MAPS


def test_old_maps_notice_absent_when_option_off():
    store = SyntheticStore(_synth_osm(complete=False))
    res, _ = generate_routes(_synth_req(False), store=store, seed=1)
    assert res.notice is None


def test_old_maps_keep_available_pois():
    store = SyntheticStore(_synth_osm(complete=False, with_poi=True))
    res, _ = generate_routes(_synth_req(True), store=store, seed=1)
    assert any(p.objective for p in res.proposals)
    assert res.notice == NOTICE_OLD_MAPS


# -- generate_routes sur données réelles -------------------------------------------


# -- D+ hors d'atteinte --------------------------------------------------------------


def _target_req(km: float, d_plus: int) -> RouteRequest:
    req = loop_req(km=km, start=pt(2000, 2000))
    return req.model_copy(update={"elevation": ElevationGoal(mode="target", d_plus_m=d_plus)})


def _prop(d_plus: int, km: float = 20.0, conforming: bool = False) -> RouteProposal:
    return RouteProposal(
        id="p", name="n", distance_km=km, d_plus_m=d_plus, d_minus_m=d_plus, car_free_share=1,
        reused_share=0, forest_share=0, conforming=conforming, issues=[], geometry=[], profile=[],
    )


@pytest.mark.parametrize(
    ("target", "ups", "expected"),
    [
        (800, [590, 640], "800 m visés : 640 m au mieux depuis ce départ"),
        # Trop de relief pour la demande : le plus proche, pas le plus haut.
        (50, [180, 130], "50 m visés : 130 m au mieux depuis ce départ"),
        (800, [], None),
    ],
)
def test_d_plus_notice(target, ups, expected):
    assert d_plus_notice(_target_req(20, target), [_prop(u) for u in ups]) == expected


def test_no_d_plus_notice_when_one_conforms():
    assert d_plus_notice(_target_req(20, 800), [_prop(700, conforming=True), _prop(500)]) is None


def test_no_d_plus_notice_when_distance_is_the_problem():
    assert d_plus_notice(_target_req(20, 800), [_prop(640, km=15)]) is None
    # La boucle trop courte ne compte pas, même si son D+ est plus proche.
    assert "590 m au mieux" in d_plus_notice(
        _target_req(20, 800), [_prop(700, km=15), _prop(590)]
    )


def test_d_plus_notice_counts_a_loop_right_at_the_distance_limit():
    assert "640 m au mieux" in d_plus_notice(_target_req(8, 800), [_prop(640, km=8.4)])


def test_no_d_plus_notice_in_flat():
    assert d_plus_notice(loop_req(km=20), [_prop(640)]) is None


class HillyStore(SyntheticStore):
    def load(self, bbox, progress=None, cancelled=lambda: False):
        return self.osm, HillGrid(40, 1600)


def test_unreachable_target_gives_proposals_and_notice():
    res, gpx = generate_routes(_target_req(8, 600), store=HillyStore(), seed=1)
    assert 1 <= len(res.proposals) <= 3 and len(gpx) == len(res.proposals)
    assert not any(p.conforming for p in res.proposals)
    best = max(p.d_plus_m for p in res.proposals)
    assert res.notice == f"600 m visés : {best} m au mieux depuis ce départ"
    assert res.message is None


def test_d_plus_notice_wins_over_objective_notice():
    req = _target_req(8, 600).model_copy(update={"pois": True})
    res, _ = generate_routes(req, store=HillyStore(_synth_osm()), seed=1)
    assert "au mieux depuis ce départ" in res.notice


def test_loop_search_can_be_replaced():
    calls = []

    def search(graph, start, req, deadline, cancelled, rng, pois=None, stats=None):
        calls.append(req.distance_km)
        return []

    res, _ = generate_routes(
        loop_req(km=5, start=pt(0, 0)), store=SyntheticStore(), loop_search=search
    )
    assert calls == [5] and res.proposals == []


def test_generate_loop_end_to_end_on_fixture(fixture_store):
    res, gpx = generate_routes(loop_req(km=5), store=fixture_store(), seed=1)
    assert 3 <= len(res.proposals) <= 5
    assert res.message is None
    assert len({p.id for p in res.proposals}) == len(res.proposals)
    for p in res.proposals:
        assert p.conforming and p.car_free_share > 0.5 and p.id in gpx
        assert analyze_gpx(gpx[p.id].encode()).distance_km == pytest.approx(p.distance_km, abs=0.01)
    assert set(gpx) == {p.id for p in res.proposals}


def _forbidden_way_ids() -> set[int]:
    with gzip.open(FIXTURE_DIR / "osm" / "484_26.json.gz", "rt", encoding="utf-8") as f:
        payload = json.load(f)["payload"]
    return {
        el["id"]
        for el in payload["elements"]
        if el.get("type") == "way"
        and "highway" in el.get("tags", {})
        and classify(el["tags"]) is None
    }


def test_no_forbidden_way_used(fixture_store, monkeypatch):
    forbidden = _forbidden_way_ids()
    assert forbidden  # la fixture contient bien des voies exclues (privées, foot=no…)
    used: set[int] = set()
    real = svc.to_proposal

    def spy(graph, path, check, pid, kind):
        used.update(graph.edge(eid).way_id for eid, _ in path)
        return real(graph, path, check, pid, kind)

    monkeypatch.setattr(svc, "to_proposal", spy)
    res, _ = generate_routes(loop_req(km=5), store=fixture_store(), seed=1)
    assert res.proposals and used
    assert not used & forbidden


def test_progress_stages_in_order(fixture_store):
    stages = []
    generate_routes(loop_req(km=5), store=fixture_store(), progress=stages.append, seed=1)
    assert stages == ["zone", "graphe", "recherche"]


def test_generate_a_to_b_on_fixture(fixture_store):
    res, gpx = generate_routes(a_to_b_req(FIXTURE_START, FIXTURE_END), store=fixture_store())
    assert 1 <= len(res.proposals) <= 3
    for p in res.proposals:
        assert p.conforming and p.id in gpx


def test_cancelled_before_start_raises(fixture_store):
    with pytest.raises(JobCancelled):
        generate_routes(loop_req(km=5), store=fixture_store(), cancelled=lambda: True)


# -- generate_routes : erreurs et messages (zone synthétique) ------------------------


def test_start_too_far_from_paths():
    with pytest.raises(ParcoursError) as e:
        generate_routes(loop_req(km=5, start=FAR_POINT), store=SyntheticStore())
    assert str(e.value) == "Aucun chemin praticable près du départ"


def test_end_too_far_from_paths():
    with pytest.raises(ParcoursError) as e:
        generate_routes(a_to_b_req(pt(-200, 0), FAR_POINT), store=SyntheticStore())
    assert str(e.value) == "Aucun chemin praticable près de l'arrivée"


def _islet_osm(gap_m: float) -> OsmData:
    """La grille (152 km) et, à `gap_m` à l'ouest de son bord, un îlot de 200 m."""
    return OsmData(
        grid_osm().ways + [way(900, [9001, 9002], [(-gap_m - 200, 1000), (-gap_m, 1000)])],
        [],
    )


def test_start_on_islet_moves_to_larger_component(monkeypatch):
    seen = {}

    def spy(graph, start, req, *a, **k):
        seen["start"] = start
        seen["nodes"] = len(graph.nodes)
        return []

    monkeypatch.setattr(svc, "find_loops", spy)
    # Départ à 20 m de l'îlot, à 220 m de la grille.
    generate_routes(loop_req(km=5, start=pt(-20, 1000)), store=SyntheticStore(_islet_osm(200)))
    assert seen["nodes"] == 400  # la grille, pas l'îlot
    assert seen["start"] == grid_node(5, 0)  # (0, 1000) : bord ouest de la grille


def test_start_on_islet_without_larger_component_nearby():
    with pytest.raises(ParcoursError) as e:
        generate_routes(loop_req(km=5, start=pt(-520, 1000)), store=SyntheticStore(_islet_osm(500)))
    assert str(e.value) == (
        "Le départ est sur un îlot de chemins isolé : déplace-le de quelques centaines de mètres"
    )


def test_large_enough_component_is_kept(monkeypatch):
    seen = {}

    def spy(graph, start, *a, **k):
        seen["start"] = start
        return []

    monkeypatch.setattr(svc, "find_loops", spy)
    # La grille (152 km) suffit : le départ reste au nœud où il est accroché.
    generate_routes(loop_req(km=5, start=pt(0, 0)), store=SyntheticStore())
    assert seen["start"] == 10_000  # coin (0, 0) de la grille


def test_default_store_is_used_and_closed(monkeypatch):
    store = SyntheticStore()
    monkeypatch.setattr(svc, "default_store", lambda: store)
    monkeypatch.setattr(svc, "find_loops", lambda *a, **k: [])
    res, _ = generate_routes(loop_req(km=5, start=pt(0, 0)))
    assert res.message and store.closed == 1


def test_download_detail_forwarded_and_cleared():
    class Chatty(SyntheticStore):
        def load(self, bbox, progress=None, cancelled=lambda: False):
            progress("Téléchargement des chemins (1/2)")
            progress("Téléchargement des chemins (2/2)")
            return super().load(bbox, progress, cancelled)

    events = []
    generate_routes(
        loop_req(km=5, start=pt(0, 0)),
        store=Chatty(),
        progress=lambda s: events.append(("stage", s)),
        detail=lambda d: events.append(("detail", d)),
        seed=1,
    )
    assert events[:4] == [
        ("stage", "zone"),
        ("detail", None),
        ("detail", "Téléchargement des chemins (1/2)"),
        ("detail", "Téléchargement des chemins (2/2)"),
    ]
    assert events[4:6] == [("stage", "graphe"), ("detail", None)]


def test_build_graph_receives_cancellation(monkeypatch):
    seen = {}
    real = svc.build_graph

    def spy(*a, cancelled=None, **k):
        seen["cancelled"] = cancelled
        return real(*a, cancelled=cancelled, **k)

    monkeypatch.setattr(svc, "build_graph", spy)
    monkeypatch.setattr(svc, "find_loops", lambda *a, **k: [])
    flag = lambda: False  # noqa: E731
    generate_routes(loop_req(km=5, start=pt(0, 0)), store=SyntheticStore(), cancelled=flag)
    assert seen["cancelled"] is flag


def test_a_to_b_ignores_d_plus_target(fixture_store):
    req = RouteRequest(
        kind="a_to_b",
        start=LatLon(lat=FIXTURE_START[0], lon=FIXTURE_START[1]),
        end=LatLon(lat=FIXTURE_END[0], lon=FIXTURE_END[1]),
        elevation=ElevationGoal(mode="target", d_plus_m=2000),
    )
    res, _ = generate_routes(req, store=fixture_store())
    assert res.proposals
    assert all(p.conforming and not p.issues for p in res.proposals)


def test_end_not_connected_to_start():
    osm = OsmData(
        [
            way(1, [1, 2], [(0, 0), (400, 0)]),
            way(2, [3, 4], [(0, 2000), (400, 2000)]),  # îlot sans lien avec le départ
        ],
        [],
    )
    with pytest.raises(ParcoursError) as e:
        generate_routes(a_to_b_req(pt(0, 0), pt(400, 2000)), store=SyntheticStore(osm))
    assert str(e.value) == "L'arrivée n'est pas reliée au départ par des chemins praticables"


@pytest.mark.parametrize(
    ("km", "car_free", "message"),
    [
        (12, True, "Aucune boucle de 12 km ici ; essaie une autre distance ou décoche Sans voiture"),
        (12.5, True, "Aucune boucle de 12,5 km ici ; essaie une autre distance ou décoche Sans voiture"),
        (12, False, "Aucune boucle de 12 km ici ; essaie une autre distance"),
    ],
)
def test_no_loop_message(monkeypatch, km, car_free, message):
    monkeypatch.setattr(svc, "find_loops", lambda *a, **k: [])
    res, gpx = generate_routes(loop_req(km=km, start=pt(0, 0), car_free=car_free), store=SyntheticStore())
    assert res.proposals == [] and gpx == {}
    assert res.message == message


def test_no_a_to_b_message(monkeypatch):
    monkeypatch.setattr(svc, "search_a_to_b", lambda *a, **k: [])
    res, _ = generate_routes(a_to_b_req(pt(-200, 0), pt(200, 0)), store=SyntheticStore())
    assert res.proposals == []
    assert res.message == "Aucun itinéraire praticable entre ces deux points"


# -- points de passage et direction --------------------------------------------------


class NoStore(SyntheticStore):
    def load(self, bbox, progress=None, cancelled=lambda: False):
        raise AssertionError("Rien ne doit être téléchargé")


def via_req(km: float, *points, end=None, **kw) -> RouteRequest:
    """Demande depuis le centre de la grille, par des points en mètres."""
    via = [LatLon(lat=lat, lon=lon) for lat, lon in (pt(x, y) for x, y in points)]
    lat, lon = SYNTH_START
    start = LatLon(lat=lat, lon=lon)
    if end is not None:
        lat, lon = pt(*end)
        return RouteRequest(kind="a_to_b", start=start, end=LatLon(lat=lat, lon=lon), via=via, **kw)
    return RouteRequest(kind="loop", start=start, distance_km=km, via=via, **kw)


def error_of(req, store=None) -> str:
    with pytest.raises(ParcoursError) as e:
        generate_routes(req, store=store or SyntheticStore(), seed=1)
    return str(e.value)


def passes_by(proposal, x: float, y: float) -> bool:
    return any(haversine_m(p, pt(x, y)) < 15 for p in proposal.geometry) or any(
        haversine_m((a[0] + (b[0] - a[0]) * t, a[1] + (b[1] - a[1]) * t), pt(x, y)) < 15
        for a, b in zip(proposal.geometry, proposal.geometry[1:])
        for t in (i / 100 for i in range(101))
    )


def test_loops_pass_by_every_point():
    res, gpx = generate_routes(via_req(6, (2600, 2400), (1400, 2600)), store=SyntheticStore(), seed=1)
    assert len(res.proposals) >= 3 and len(gpx) == len(res.proposals)
    assert res.message is None and res.notice is None and res.min_distance_km is None
    for p in res.proposals:
        assert p.conforming and passes_by(p, 2600, 2400) and passes_by(p, 1400, 2600)


def test_point_on_the_start_is_ignored():
    res, _ = generate_routes(via_req(5, (2000, 2000)), store=SyntheticStore(), seed=1)
    assert len(res.proposals) >= 3


def test_far_point_is_named_before_loading():
    req = via_req(10, (2600, 2400), (2000, 8200), (2000, 9000))  # 14 km au moins
    assert error_of(req, NoStore()) == "Le point 3 est trop loin : il faut plus de 14 km"


def test_points_too_spread_out_before_loading():
    req = via_req(10, (2000, 6000), (2000, -2000))  # 8 km chacun, 16 km ensemble
    assert error_of(req, NoStore()) == (
        "Tes points sont trop éloignés les uns des autres : il faut plus de 16 km"
    )


def test_point_out_of_reach_of_any_loop():
    assert error_of(via_req(60, (2000, 40_000)), NoStore()) == (
        "Ce point est trop loin de ton départ pour une boucle"
    )
    far = [(2000, 18_000), (18_000, 2000), (2000, -14_000), (-14_000, 2000)]
    assert error_of(via_req(60, *far), NoStore()) == (
        "Ces points sont trop loin de ton départ pour une boucle"
    )


def test_point_without_any_path_nearby():
    assert error_of(via_req(10, (2600, 2400), (4300, 2000))) == (
        "Aucun chemin praticable près du point 2"
    )


def island(gap_m: float) -> OsmData:
    """La grille et, à `gap_m` à l'est de son bord, un sentier sans lien avec elle."""
    x = 3800 + gap_m
    return OsmData(grid_osm().ways + [way(900, [9001, 9002], [(x, 1900), (x, 2100)])], [])


def test_point_not_connected_to_the_start():
    assert error_of(via_req(10, (4250, 2000)), SyntheticStore(island(450))) == (
        "Le point 1 n'est pas relié au départ par des chemins praticables"
    )


def test_point_is_moved_to_the_connected_path_nearby():
    res, _ = generate_routes(
        via_req(8, (3900, 2000)), store=SyntheticStore(island(120)), seed=1
    )
    assert res.proposals and all(passes_by(p, 3800, 2000) for p in res.proposals)


def test_too_short_distance_gives_the_minimum():
    req = via_req(5, (3000, 2000), (2000, 3000), (1000, 2000))
    res, _ = generate_routes(req, store=SyntheticStore(), seed=1)
    assert res.proposals == [] and res.min_distance_km == 6
    assert res.message == "Il faut au moins 6 km pour passer par tes 3 points"
    again, _ = generate_routes(
        req.model_copy(update={"distance_km": res.min_distance_km}), store=SyntheticStore(), seed=1
    )
    assert again.proposals and again.min_distance_km is None


def test_too_short_distance_for_one_point():
    res, _ = generate_routes(via_req(3, (3400, 2000)), store=SyntheticStore(), seed=1)
    assert res.message == "Il faut au moins 3,2 km pour passer par ton point de passage"
    assert res.min_distance_km == 3.2


@pytest.mark.parametrize("km, point", [
    (3.8, 10608470266), (3.9, 7566118799), (3.7, 2004490502),
])
def test_feasible_distance_is_not_refused_on_a_real_map(fixture_store, km, point):
    """Points pris à Fontainebleau, où un minimum surestimé refusait ces distances."""
    osm, _ = fixture_store().load(request_bbox(loop_req(5)), lambda _: None)
    lat, lon = next(p for w in osm.ways for n, p in zip(w.nodes, w.coords) if n == point)
    req = loop_req(km).model_copy(update={"via": [LatLon(lat=lat, lon=lon)]})
    res, _ = generate_routes(req, store=fixture_store(), seed=1)
    assert res.min_distance_km is None
    assert any(p.conforming for p in res.proposals)


def test_uncertain_minimum_does_not_prevent_the_search(monkeypatch):
    """Le plus court tour est une estimation, au plus trop longue de quelques pour cent."""
    tour = ([], mk_check(distance_km=6.5))
    monkeypatch.setattr(svc, "shortest_tour", lambda *a, **k: tour)
    res, _ = generate_routes(via_req(6, (2600, 2400)), store=SyntheticStore(), seed=1)
    assert res.proposals and res.min_distance_km is None and res.message is None


def test_certain_minimum_is_given_without_search(monkeypatch):
    searched = []
    monkeypatch.setattr(svc, "find_loops", lambda *a, **k: searched.append(1) or [])
    res, _ = generate_routes(via_req(4, (3400, 3000)), store=SyntheticStore(), seed=1)
    assert res.min_distance_km and not searched


def test_minimum_beyond_the_longest_loop(monkeypatch):
    tour = ([], mk_check(distance_km=63.4))
    monkeypatch.setattr(svc, "shortest_tour", lambda *a, **k: tour)
    res, _ = generate_routes(via_req(6, (2600, 2400), (1400, 2600)), store=SyntheticStore())
    assert res.message == "Ces points sont trop loin de ton départ pour une boucle"
    assert res.min_distance_km is None and res.proposals == []


def test_search_goes_on_without_a_known_minimum(monkeypatch):
    monkeypatch.setattr(svc, "shortest_tour", lambda *a, **k: None)
    res, _ = generate_routes(via_req(6, (2600, 2400)), store=SyntheticStore(), seed=1)
    assert res.proposals


@pytest.mark.parametrize(
    ("kw", "message"),
    [
        ({"direction": "e", "elevation": ElevationGoal(mode="target", d_plus_m=600)},
         "Aucune boucle de 6 km avec 600 m de D+ vers l'est ; "
         "essaie une autre direction ou un D+ plus bas"),
        ({"direction": "no"},
         "Aucune boucle de 6 km vers le nord-ouest ; "
         "essaie une autre direction ou une autre distance"),
        ({"points": [(2600, 2400), (1400, 2600)]},
         "Aucune boucle de 6 km par tes 2 points ; essaie une autre distance ou retire un point"),
        ({"points": [(2600, 2400)], "direction": "e"},
         "Aucune boucle de 6 km par ton point de passage ; essaie une autre distance ou retire-le"),
    ],
)
def test_no_loop_by_points_or_direction(monkeypatch, kw, message):
    monkeypatch.setattr(svc, "find_loops", lambda *a, **k: [])
    res, _ = generate_routes(via_req(6, *kw.pop("points", ()), **kw), store=SyntheticStore())
    assert res.message == message


def test_search_receives_points_and_side(monkeypatch):
    seen = {}

    def spy(graph, start, req, deadline, cancelled, rng, pois=None, stats=None, **k):
        seen.update(k)
        return []

    monkeypatch.setattr(svc, "find_loops", spy)
    generate_routes(via_req(6, (2600, 2400), direction="n"), store=SyntheticStore())
    assert seen["vias"].nodes == (grid_node(12, 13),) and seen["sector"].bearing_deg == 0
    seen.clear()
    # Demande simple : la recherche garde la signature que connaît l'évaluation.
    generate_routes(via_req(6), store=SyntheticStore())
    assert seen == {}


def test_direction_is_kept():
    res, _ = generate_routes(via_req(6, direction="o"), store=SyntheticStore(), seed=1)
    assert len(res.proposals) >= 3
    for p in res.proposals:
        lat, lon = max(p.geometry, key=lambda q: haversine_m(q, SYNTH_START))
        x, y = LocalProjection(SYNTH_START).to_xy(lat, lon)
        assert x < 0 and abs(y) <= math.tan(math.radians(61)) * -x


def test_poi_on_the_way_is_listed_with_points():
    store = SyntheticStore(_synth_osm(with_poi=True))
    poi = store.osm.pois[0]
    res, _ = generate_routes(
        via_req(6, (2600, 2400)).model_copy(
            update={"pois": True, "via": [LatLon(lat=poi.lat, lon=poi.lon)]}
        ),
        store=store, seed=1,
    )
    assert res.proposals and res.notice is None
    for p in res.proposals:
        assert p.objective is None and [x.category for x in p.pois] == [poi.category]


def test_d_plus_notice_says_where():
    req = via_req(20, (2600, 2400), elevation=ElevationGoal(mode="target", d_plus_m=600))
    assert d_plus_notice(req, [_prop(400)]) == "600 m visés : 400 m au mieux par ton point de passage"
    req = via_req(20, direction="e", elevation=ElevationGoal(mode="target", d_plus_m=600))
    assert d_plus_notice(req, [_prop(400)]) == "600 m visés : 400 m au mieux vers l'est"


def test_a_to_b_by_points():
    req = via_req(0, (2400, 3000), end=(3400, 2200))
    res, _ = generate_routes(req, store=SyntheticStore(), seed=1)
    assert res.proposals and all(passes_by(p, 2400, 3000) for p in res.proposals)


def test_no_a_to_b_by_points_message(monkeypatch):
    monkeypatch.setattr(svc, "via_routes", lambda *a, **k: [])
    req = via_req(0, (2400, 3000), (2600, 2400), end=(3400, 2200))
    res, _ = generate_routes(req, store=SyntheticStore())
    assert res.message == "Aucun itinéraire praticable par tes 2 points"


# -- côte choisie --------------------------------------------------------------------

# Sur les collines de HillyStore : 800 m du creux au sommet, à 800 m du départ.
UP = (1200, 2000), (1200, 2800)
# La même, plus loin : le plus court tour fait 4,8 km.
FARTHER = (1200, 3600), (1200, 2800)


def climb_req(km: float, climb, *points, length_m: float | None = None, **kw) -> RouteRequest:
    """Demande depuis le centre de la grille, par une côte (bas, haut) en mètres."""
    bottom, top = (LatLon(lat=lat, lon=lon) for lat, lon in (pt(*end) for end in climb))
    ref = ClimbRef(bottom=bottom, top=top, length_m=length_m or math.dist(*climb))
    return via_req(km, *points, climb=ref, **kw)


@pytest.fixture
def imposed(monkeypatch):
    """Points et côte reçus par chaque recherche de boucles, et ce qu'elle a rendu."""
    seen = []
    real = svc.find_loops

    def spy(*a, vias=None, **k):
        out = real(*a, vias=vias, **k)
        seen.append((vias, [path for path, _ in out]))
        return out

    monkeypatch.setattr(svc, "find_loops", spy)
    return seen


def test_loops_go_up_the_climb(imposed):
    res, gpx = generate_routes(climb_req(8, UP), store=HillyStore(), seed=1)
    assert len(res.proposals) >= 3 and len(gpx) == len(res.proposals)
    assert (res.message, res.notice, res.min_distance_km, res.too_far) == (None, None, None, False)
    [(vias, paths)] = imposed
    assert vias.climb.length_m == pytest.approx(800, rel=0.01)
    assert all(vias.climbs_it(path) for path in paths)


def test_found_climbs_can_be_imposed(imposed):
    lat, lon = SYNTH_START
    center = LatLon(lat=lat, lon=lon)
    found = find_climbs(ClimbsRequest(center=center, radius_km=2), store=HillyStore()).climbs
    assert len(found) >= 5
    for view in found[:3]:
        ref = ClimbRef(bottom=view.bottom, top=view.top, length_m=view.length_m)
        req = via_req(8).model_copy(update={"climb": ref})
        assert generate_routes(req, store=HillyStore(), seed=1)[0].proposals
        vias, paths = imposed[-1]
        assert vias.climb.length_m == pytest.approx(view.length_m, abs=2)
        assert paths and all(vias.climbs_it(path) for path in paths)


def test_a_to_b_goes_up_the_climb():
    req = climb_req(0, UP, end=(2600, 3000))
    res, _ = generate_routes(req, store=HillyStore(), seed=1)
    assert res.proposals
    assert all(passes_by(p, *UP[0]) and passes_by(p, *UP[1]) for p in res.proposals)


def test_climb_not_found():
    assert error_of(climb_req(8, UP)) == "Cette côte n'a pas été retrouvée"  # terrain plat


def test_climb_not_linked_to_the_start():
    """Un sentier sans lien avec la grille, sur une pente semblable 3,2 km plus à l'est."""
    apart = (4400, 2000), (4400, 2800)
    osm = OsmData(grid_osm().ways + [way(900, [9001, 9002], list(apart))], [])
    assert error_of(climb_req(10, apart), HillyStore(osm)) == (
        "Cette côte n'est pas reliée au départ par des chemins praticables"
    )


@pytest.mark.parametrize(("points", "message"), [
    ([], "Cette côte est trop loin : il faut plus de 24 km"),
    ([(2600, 2400)], "Cette côte est trop loin : il faut plus de 24 km"),
    ([(2600, 2400), (2000, 1000)], "Cette côte est trop loin : il faut plus de 24 km"),
])
def test_far_climb_before_loading(points, message):
    req = climb_req(10, ((2000, 12_000), (2000, 14_000)), *points)
    res, gpx = generate_routes(req, store=NoStore())
    assert (res.proposals, gpx, res.message) == ([], {}, message)
    assert res.too_far and res.min_distance_km is None


@pytest.mark.parametrize(("points", "message"), [
    ([(2000, -1000), (2000, -2000)],
     "Cette côte et tes points sont trop éloignés les uns des autres : il faut plus de 16 km"),
    ([(2000, -2000)],
     "Cette côte et ton point de passage sont trop éloignés l'un de l'autre : "
     "il faut plus de 16 km"),
])
def test_climb_and_points_too_spread_out_before_loading(points, message):
    req = climb_req(10, ((2000, 5000), (2000, 6000)), *points)
    res, _ = generate_routes(req, store=NoStore())
    assert res.proposals == [] and res.message == message and res.too_far


def test_point_farther_than_the_climb_is_named():
    req = climb_req(10, UP, (2600, 2400), (2000, 9000))
    assert error_of(req, NoStore()) == "Le point 2 est trop loin : il faut plus de 14 km"


@pytest.mark.parametrize(("points", "message"), [
    ([], "Cette côte est trop loin de ton départ pour une boucle"),
    ([(2600, 2400)],
     "Cette côte et ton point de passage sont trop loin de ton départ pour une boucle"),
    ([(2600, 2400), (2000, 1000)],
     "Cette côte et tes points sont trop loin de ton départ pour une boucle"),
])
def test_climb_out_of_reach_of_any_loop(monkeypatch, points, message):
    far = (2000, 40_000), (2000, 41_000)
    res, _ = generate_routes(climb_req(60, far, *points), store=NoStore())
    assert res.proposals == [] and res.message == message and res.too_far
    # Même réponse quand c'est le plus court tour, et non le vol d'oiseau, qui le dit.
    tour = ([], mk_check(distance_km=63.4))
    monkeypatch.setattr(svc, "shortest_tour", lambda *a, **k: tour)
    res, _ = generate_routes(climb_req(8, UP, *points), store=HillyStore())
    assert res.proposals == [] and res.message == message and res.too_far


def test_too_short_distance_for_a_climb(imposed):
    req = climb_req(4, FARTHER)
    res, _ = generate_routes(req, store=HillyStore(), seed=1)
    assert res.proposals == [] and res.min_distance_km == 5 and res.too_far and not imposed
    assert res.message == "Il faut au moins 5 km pour passer par cette côte"
    req = req.model_copy(update={"distance_km": res.min_distance_km})
    again, _ = generate_routes(req, store=HillyStore(), seed=1)
    assert again.proposals and again.min_distance_km is None and not again.too_far
    vias, paths = imposed[-1]
    assert all(vias.climbs_it(path) for path in paths)


def test_too_short_distance_for_points_and_a_climb():
    req = climb_req(5.5, FARTHER, (2600, 2400), (2600, 1400))
    res, _ = generate_routes(req, store=HillyStore(), seed=1)
    assert res.min_distance_km > 6 and res.too_far
    assert re.fullmatch(
        r"Il faut au moins [\d,]+ km pour passer par tes 2 points et cette côte", res.message
    )


def test_too_short_distance_for_points_is_too_far_as_well():
    res, _ = generate_routes(via_req(3, (3400, 2000)), store=SyntheticStore(), seed=1)
    assert res.min_distance_km and res.too_far


@pytest.mark.parametrize(("points", "message"), [
    ([], "Aucune boucle de 8 km par cette côte ; essaie une autre distance ou retire-la"),
    ([(2600, 2400)],
     "Aucune boucle de 8 km par ton point de passage et cette côte ; "
     "essaie une autre distance ou retire un point"),
    ([(2600, 2400), (2000, 1000)],
     "Aucune boucle de 8 km par tes 2 points et cette côte ; "
     "essaie une autre distance ou retire un point"),
])
def test_no_loop_by_a_climb(monkeypatch, points, message):
    monkeypatch.setattr(svc, "find_loops", lambda *a, **k: [])
    res, _ = generate_routes(climb_req(8, UP, *points), store=HillyStore())
    assert res.message == message and not res.too_far


def test_no_a_to_b_by_a_climb(monkeypatch):
    monkeypatch.setattr(svc, "via_routes", lambda *a, **k: [])
    res, _ = generate_routes(climb_req(0, UP, end=(2600, 3000)), store=HillyStore())
    assert res.message == "Aucun itinéraire praticable par cette côte"


def test_d_plus_notice_by_a_climb():
    req = climb_req(20, UP, elevation=ElevationGoal(mode="target", d_plus_m=600))
    assert d_plus_notice(req, [_prop(400)]) == "600 m visés : 400 m au mieux par cette côte"


def test_climb_replaces_points_of_interest():
    req = climb_req(8, UP).model_copy(update={"pois": True})
    res, _ = generate_routes(req, store=HillyStore(_synth_osm(complete=False)), seed=1)
    assert res.proposals and res.notice is None


@pytest.mark.parametrize(("req", "tight"), [
    (climb_req(5, UP), True),  # 3,2 km sur 5
    (climb_req(8, UP), False),
    (via_req(5, (1200, 2000), (1200, 2800)), False),  # des points, sans côte
], ids=["courte", "longue", "points"])
def test_tight_only_with_a_climb_and_a_short_distance(imposed, req, tight):
    generate_routes(req, store=HillyStore(), seed=1)
    assert imposed[0][0].tight is tight


def test_finding_the_climb_counts_in_the_search_time(monkeypatch):
    """Retrouver la côte ne rallonge pas la recherche : l'échéance part avant."""
    real, times = svc.find_climb, {}

    def slow(*a):
        times["begin"] = time.monotonic()
        time.sleep(0.3)
        return real(*a)

    def spy(graph, start, req, deadline, *a, **k):
        times["deadline"] = deadline
        return []

    monkeypatch.setattr(svc, "find_climb", slow)
    monkeypatch.setattr(svc, "find_loops", spy)
    generate_routes(climb_req(8, UP), store=HillyStore())
    assert times["deadline"] <= times["begin"] + svc.SEARCH_LIMIT_S


# -- recherche de côtes --------------------------------------------------------------


def climbs_req(radius_km: float = 5, at=SYNTH_START) -> ClimbsRequest:
    return ClimbsRequest(center=LatLon(lat=at[0], lon=at[1]), radius_km=radius_km)


def test_climbs_are_found_near_the_center():
    res = find_climbs(climbs_req(2), store=HillyStore())
    assert res.message is None and len(res.climbs) >= 5
    assert all(c.distance_km <= 2 and c.length_m >= 150 for c in res.climbs)
    assert [c.distance_km for c in res.climbs] == sorted(c.distance_km for c in res.climbs)


@pytest.mark.parametrize(("radius", "message"), [
    (5, "Aucune côte à 5 km"), (2.5, "Aucune côte à 2,5 km"),
])
def test_no_climb_around(radius, message):
    res = find_climbs(climbs_req(radius), store=SyntheticStore())
    assert res.climbs == [] and res.message == message


def test_climb_stages_in_order():
    stages, details = [], []
    find_climbs(climbs_req(), store=HillyStore(), progress=stages.append, detail=details.append)
    assert stages == ["zone", "graphe", "cotes"] and details == [None] * 3


def test_climb_search_loads_a_margin_and_closes_its_store(monkeypatch):
    store, boxes = HillyStore(), []
    real = store.load
    store.load = lambda bbox, **k: boxes.append(bbox) or real(bbox)
    monkeypatch.setattr(svc, "default_store", lambda: store)
    find_climbs(climbs_req(5))
    south, _, north, _ = boxes[0]
    assert haversine_m((south, 5.0), (north, 5.0)) == pytest.approx(14_000, rel=0.01)
    assert store.closed == 1


def test_climb_search_is_cancelled():
    with pytest.raises(JobCancelled):
        find_climbs(climbs_req(), store=HillyStore(), cancelled=lambda: True)


# -- generate_routes : couche des chemins ----------------------------------------------


def test_ways_reported_on_success(monkeypatch):
    monkeypatch.setattr(svc, "find_loops", lambda *a, **k: [])
    got = []
    generate_routes(loop_req(km=5, start=pt(1800, 1800)), store=SyntheticStore(), ways=got.append)
    assert len(got) == 1
    assert len(got[0].layer().sections) == 760  # grille 20 × 20 : 2 × 20 × 19 arêtes, toutes dans la zone
    assert all(s.linked for s in got[0].layer().sections)


def test_ways_cropped_to_request_zone(monkeypatch):
    monkeypatch.setattr(svc, "find_loops", lambda *a, **k: [])
    # Boucle de 5 km au centre de la grille : carré de 6 km, élargi de 500 m (jusqu'à x = 5,4 km) ;
    # la voie à x = 7 km en sort.
    osm = OsmData(grid_osm().ways + [way(900, [9001, 9002], [(7000, 1900), (7200, 1900)])], [])
    got = []
    generate_routes(loop_req(km=5, start=pt(1900, 1900)), store=SyntheticStore(osm), ways=got.append)
    assert len(got[0].layer().sections) == 761  # la grille, dont une arête scindée par l'accroche du départ


def test_layer_not_built_during_generation(monkeypatch):
    """La couche n'est construite qu'à la demande : son échec ne touche pas la génération."""
    monkeypatch.setattr(svc, "find_loops", lambda *a, **k: [])

    def boom(*a, **k):
        raise RuntimeError("simplification impossible")

    monkeypatch.setattr(ways_mod, "simplify_line", boom)
    got = []
    res, _ = generate_routes(loop_req(km=5, start=pt(1800, 1800)), store=SyntheticStore(), ways=got.append)
    assert res.message is not None and len(got) == 1
    with pytest.raises(RuntimeError):
        got[0].layer()


def test_runner_ways_none_when_build_fails(monkeypatch, caplog):
    monkeypatch.setattr(svc, "find_loops", lambda *a, **k: [])
    monkeypatch.setattr(ways_mod, "simplify_line", lambda *a, **k: 1 / 0)
    runner = ParcoursRunner(lambda: SyntheticStore())
    jid = runner.start(loop_req(km=5, start=pt(1800, 1800)))
    assert _wait(runner, jid).status == "done"
    assert runner.ways(jid) is None
    assert "Couche des chemins" in caplog.text


def test_layer_built_once(monkeypatch):
    monkeypatch.setattr(svc, "find_loops", lambda *a, **k: [])
    calls = []
    real = ways_mod.simplify_line
    monkeypatch.setattr(ways_mod, "simplify_line", lambda pts: calls.append(1) or real(pts))
    got = []
    generate_routes(loop_req(km=5, start=pt(1800, 1800)), store=SyntheticStore(), ways=got.append)
    assert calls == []
    first = got[0].layer()
    assert got[0].layer() is first and len(calls) == 760
    assert got[0].compact() is got[0].compact()


def test_ways_reported_when_start_too_far():
    got = []
    with pytest.raises(ParcoursError):
        generate_routes(loop_req(km=5, start=FAR_POINT), store=SyntheticStore(), ways=got.append)
    # zone centrée sur le départ (à 2 km du coin de la grille) : seule une partie de la grille y entre
    assert len(got) == 1 and 0 < len(got[0].layer().sections) < 760
    assert all(s.linked for s in got[0].layer().sections)


def test_ways_reported_when_end_not_connected():
    osm = OsmData(
        [
            way(1, [1, 2], [(0, 0), (400, 0)]),
            way(2, [3, 4], [(0, 2000), (400, 2000)]),
        ],
        [],
    )
    got = []
    with pytest.raises(ParcoursError):
        generate_routes(a_to_b_req(pt(0, 0), pt(400, 2000)), store=SyntheticStore(osm), ways=got.append)
    layer = got[0].layer()
    north = pt(0, 1000)[0]
    assert {s.linked for s in layer.sections if s.geometry[0][0] > north} == {False}
    assert {s.linked for s in layer.sections if s.geometry[0][0] < north} == {True}


def test_ways_after_leaving_islet(monkeypatch):
    monkeypatch.setattr(svc, "find_loops", lambda *a, **k: [])
    got = []
    generate_routes(
        loop_req(km=5, start=pt(-20, 1000)), store=SyntheticStore(_islet_osm(200)), ways=got.append
    )
    layer = got[0].layer()
    west = pt(-100, 0)[1]
    assert {s.linked for s in layer.sections if s.geometry[0][1] < west} == {False}
    assert {s.linked for s in layer.sections if s.geometry[0][1] >= west} == {True}


def test_no_ways_when_cancelled_before_graph():
    got = []
    with pytest.raises(JobCancelled):
        generate_routes(loop_req(km=5), store=SyntheticStore(), cancelled=lambda: True, ways=got.append)
    assert got == []


# -- ParcoursRunner ------------------------------------------------------------------


def test_job_done_and_gpx_lookup(fixture_store):
    runner = ParcoursRunner(fixture_store)
    jid = runner.start(loop_req(km=5))
    s = _wait(runner, jid)
    assert s.status == "done" and s.error is None and s.stage == "recherche"
    assert s.detail is None
    assert s.result is not None and len(s.result.proposals) >= 3
    p = s.result.proposals[0]
    pid = p.id
    assert runner.gpx(jid, pid).startswith("<?xml")
    name, text = runner.gpx_file(jid, pid)
    assert re.fullmatch(r"boucle-\d+-\dkm-dplus-\d+m\.gpx", name)
    assert name == f"boucle-{p.distance_km:.1f}km-dplus-{p.d_plus_m}m.gpx".replace(".", "-", 1)
    assert "<name>Boucle " in text
    assert runner.gpx_file(jid, "inconnu") is None
    assert runner.gpx(jid, "inconnu") is None
    assert runner.gpx("inconnu", pid) is None
    assert runner.state("inconnu") is None


def test_job_error_message():
    runner = ParcoursRunner(lambda: SyntheticStore())
    jid = runner.start(loop_req(km=5, start=FAR_POINT))
    s = _wait(runner, jid)
    assert s.status == "error" and s.error == "Aucun chemin praticable près du départ"
    assert s.result is None


def test_job_coach_error_message():
    runner = ParcoursRunner(lambda: FailingStore(CoachError("Zone indisponible")))
    s = _wait(runner, runner.start(loop_req(km=5, start=pt(0, 0))))
    assert s.status == "error" and s.error == "Zone indisponible"


def test_job_unexpected_error_is_logged(caplog):
    runner = ParcoursRunner(lambda: FailingStore(RuntimeError("boum")))
    s = _wait(runner, runner.start(loop_req(km=5, start=pt(0, 0))))
    assert s.status == "error" and s.error == "Erreur inattendue pendant la génération"
    assert "boum" in caplog.text


class _Abort(BaseException):
    """Hors de la hiérarchie Exception (comme SystemExit / KeyboardInterrupt)."""


def test_base_exception_still_closes_job(monkeypatch):
    relayed = threading.Event()  # l'exception est relayée hors du thread, pas avalée
    monkeypatch.setattr(
        threading, "excepthook", lambda a: relayed.set() if a.exc_type is _Abort else None
    )
    store = FailingStore(_Abort())  # type: ignore[arg-type]
    runner = ParcoursRunner(lambda: store)
    s = _wait(runner, runner.start(loop_req(km=5, start=pt(0, 0))))
    assert s.status == "error" and s.error == "Erreur inattendue pendant la génération"
    runner.clear_cache()  # le job est bien compté comme terminé
    assert store.cleared == 1
    assert relayed.wait(5)


def test_new_job_cancels_previous():
    slow = SlowStore()
    runner = ParcoursRunner(lambda: slow)
    req = loop_req(km=5, start=pt(0, 0))
    a = runner.start(req)
    assert runner.state(a).status == "running"
    b = runner.start(req)
    slow.release.set()
    assert _wait(runner, b).status == "done"
    assert _wait(runner, a).status == "cancelled"


def test_only_last_two_jobs_are_known():
    store = SyntheticStore()
    runner = ParcoursRunner(lambda: store)
    req = loop_req(km=5, start=pt(0, 0))
    ids = []
    for _ in range(3):
        ids.append(runner.start(req))
        _wait(runner, ids[-1])
    assert runner.state(ids[0]) is None
    assert runner.state(ids[1]) is not None and runner.state(ids[2]) is not None


def test_gpx_kept_only_for_last_job(fixture_store):
    runner = ParcoursRunner(fixture_store)
    first = runner.start(loop_req(km=5))
    pid = _wait(runner, first).result.proposals[0].id
    assert runner.gpx(first, pid) is not None
    second = runner.start(loop_req(km=5))
    _wait(runner, second)
    assert runner.state(first).status == "done"
    assert runner.gpx(first, pid) is None
    assert runner.gpx(second, "p1") is not None


def test_job_keeps_ways(monkeypatch):
    monkeypatch.setattr(svc, "find_loops", lambda *a, **k: [])
    runner = ParcoursRunner(lambda: SyntheticStore())
    jid = runner.start(loop_req(km=5, start=pt(1800, 1800)))
    s = _wait(runner, jid)
    assert s.status == "done" and s.ways is True
    assert len(runner.ways(jid).sections) == 760
    assert runner.ways("inconnu") is None


def test_job_error_keeps_ways():
    runner = ParcoursRunner(lambda: SyntheticStore())
    jid = runner.start(loop_req(km=5, start=FAR_POINT))
    s = _wait(runner, jid)
    assert s.status == "error" and s.ways is True
    assert runner.ways(jid) is not None


def test_job_error_before_graph_has_no_ways():
    runner = ParcoursRunner(lambda: FailingStore(ZoneUnavailable("Zone indisponible")))
    jid = runner.start(loop_req(km=5, start=pt(0, 0)))
    s = _wait(runner, jid)
    assert s.status == "error" and s.ways is False
    assert runner.ways(jid) is None


def test_ways_kept_only_for_last_job(monkeypatch):
    monkeypatch.setattr(svc, "find_loops", lambda *a, **k: [])
    runner = ParcoursRunner(lambda: SyntheticStore())
    first = runner.start(loop_req(km=5, start=pt(0, 0)))
    _wait(runner, first)
    assert runner.ways(first) is not None
    second = runner.start(loop_req(km=5, start=pt(0, 0)))
    _wait(runner, second)
    assert runner.ways(first) is None and runner.state(first).ways is False
    assert runner.ways(second) is not None


def test_cancelled_job_has_no_ways(monkeypatch):
    monkeypatch.setattr(svc, "find_loops", lambda *a, **k: [])
    slow = SlowStore()
    runner = ParcoursRunner(lambda: slow)
    req = loop_req(km=5, start=pt(0, 0))
    a = runner.start(req)
    b = runner.start(req)
    slow.release.set()
    _wait(runner, b)
    s = _wait(runner, a)
    assert s.status == "cancelled" and s.ways is False
    assert runner.ways(a) is None


# -- tâche de fond : recherche de côtes ----------------------------------------------


def test_climb_job():
    runner = ParcoursRunner(lambda: HillyStore())
    s = _wait(runner, runner.start_climbs(climbs_req()))
    assert (s.kind, s.status, s.stage, s.error, s.ways) == ("climbs", "done", "cotes", None, False)
    assert len(s.result.climbs) >= 5
    assert _wait(runner, runner.start(_synth_req(False))).kind == "routes"


def test_climb_search_keeps_the_loops_and_their_gpx():
    runner = ParcoursRunner(lambda: HillyStore())
    loops = runner.start(_synth_req(False))
    _wait(runner, loops)
    assert runner.ways(loops) is not None
    climbs = runner.start_climbs(climbs_req())
    assert _wait(runner, climbs).status == "done"
    assert runner.state(loops).status == "done" and runner.state(loops).result.proposals
    name, text = runner.gpx_file(loops, "p1")
    assert name.startswith("boucle-") and text.startswith("<?xml")


def test_paths_layer_is_kept_for_the_last_job_only():
    runner = ParcoursRunner(lambda: HillyStore())
    loops = runner.start(_synth_req(False))
    _wait(runner, loops)
    _wait(runner, runner.start_climbs(climbs_req()))
    assert runner.ways(loops) is None and runner.state(loops).ways is False


def test_new_generation_drops_the_previous_gpx_only(monkeypatch):
    runner = ParcoursRunner(lambda: HillyStore())
    first = runner.start(_synth_req(False))
    _wait(runner, first)
    climbs = runner.start_climbs(climbs_req())
    _wait(runner, climbs)
    second = runner.start(_synth_req(False))
    _wait(runner, second)
    assert runner.gpx(first, "p1") is None and runner.gpx(second, "p1") is not None
    assert runner.state(climbs).result.climbs


def test_two_jobs_of_each_kind_are_known(searched):
    runner = ParcoursRunner(lambda: SyntheticStore())
    loops = runner.start(loop_req(km=5, start=SYNTH_START))
    _wait(runner, loops)
    climbs = []
    for _ in range(3):
        climbs.append(runner.start_climbs(climbs_req()))
        _wait(runner, climbs[-1])
    assert [runner.state(j) is not None for j in (loops, *climbs)] == [True, False, True, True]


def test_climb_search_cancels_a_running_generation():
    slow = SlowStore()
    runner = ParcoursRunner(lambda: slow)
    loops = runner.start(loop_req(km=5, start=SYNTH_START))
    climbs = runner.start_climbs(climbs_req())
    slow.release.set()
    assert _wait(runner, climbs).status == "done"
    assert _wait(runner, loops).status == "cancelled"  # encore connu, pas oublié


def test_generation_cancels_a_running_climb_search(searched):
    slow = SlowStore()
    runner = ParcoursRunner(lambda: slow)
    climbs = runner.start_climbs(climbs_req())
    loops = runner.start(loop_req(km=5, start=SYNTH_START))
    slow.release.set()
    assert _wait(runner, loops).status == "done"
    assert _wait(runner, climbs).status == "cancelled"


def test_climb_search_errors():
    runner = ParcoursRunner(lambda: FailingStore(CoachError("Zone indisponible")))
    s = _wait(runner, runner.start_climbs(climbs_req()))
    assert (s.status, s.error) == ("error", "Zone indisponible")
    runner = ParcoursRunner(lambda: FailingStore(RuntimeError("boum")))
    s = _wait(runner, runner.start_climbs(climbs_req()))
    assert (s.status, s.error) == ("error", "Erreur inattendue pendant la recherche des côtes")


def test_climb_search_then_loop_reuses_the_zone(searched):
    store = CountingStore()
    runner = ParcoursRunner(lambda: store)
    _wait(runner, runner.start_climbs(climbs_req()))
    assert _wait(runner, runner.start(loop_req(km=20, start=SYNTH_START))).status == "done"
    _wait(runner, runner.start_climbs(climbs_req()))
    assert store.loads == 1


# -- graphe gardé entre deux générations ---------------------------------------------


class CountingStore(SyntheticStore):
    def __init__(self, osm: OsmData | None = None):
        super().__init__(osm)
        self.loads = 0

    def load(self, bbox, progress=None, cancelled=lambda: False):
        self.loads += 1
        return super().load(bbox, progress, cancelled)


@pytest.fixture
def searched(monkeypatch):
    """Recherche remplacée par une doublure qui note un tronçon du graphe et le départ."""
    seen = []

    def spy(graph, start, *a, **k):
        seen.append((graph.edges[0], start))
        return []

    monkeypatch.setattr(svc, "find_loops", spy)
    return seen


def test_second_generation_reuses_the_graph(searched):
    store = CountingStore()
    runner = ParcoursRunner(lambda: store)
    assert _wait(runner, runner.start(loop_req(km=20, start=pt(2000, 2000)))).status == "done"
    # Boucle plus courte, autre départ : la zone gardée contient celle-ci.
    job = _wait(runner, runner.start(loop_req(km=8, start=pt(1890, 2000))))
    assert job.status == "done" and job.ways
    assert store.loads == 1
    assert searched[0][0] is searched[1][0]
    assert searched[0][1] != searched[1][1]


def test_wider_zone_is_loaded_again(searched):
    store = CountingStore()
    runner = ParcoursRunner(lambda: store)
    _wait(runner, runner.start(loop_req(km=12, start=pt(2000, 2000))))
    _wait(runner, runner.start(loop_req(km=30, start=pt(2000, 2000))))
    assert store.loads == 2


def test_stages_are_the_same_with_a_kept_graph(searched):
    graphs, store = GraphCache(), CountingStore()
    runs = []
    for _ in range(2):
        stages: list[str] = []
        generate_routes(
            loop_req(km=8, start=pt(2000, 2000)), store=store, graphs=graphs,
            progress=stages.append,
        )
        runs.append(stages)
    assert runs == [["zone", "graphe", "recherche"]] * 2 and store.loads == 1


def test_objectives_survive_in_the_kept_zone():
    graphs, store = GraphCache(), CountingStore(_synth_osm(with_poi=True))
    for _ in range(2):
        res, _ = generate_routes(_synth_req(True), store=store, graphs=graphs, seed=1)
        assert any(p.objective for p in res.proposals)
    assert store.loads == 1


@pytest.mark.parametrize("error", [JobCancelled(), ParcoursError("raté")])
def test_graph_given_back_when_search_fails(monkeypatch, error):
    def fail(*a, **k):
        raise error

    monkeypatch.setattr(svc, "find_loops", fail)
    graphs, store = GraphCache(), CountingStore()
    req = loop_req(km=8, start=pt(2000, 2000))
    for _ in range(2):
        with pytest.raises(type(error)):
            generate_routes(req, store=store, graphs=graphs)
    assert store.loads == 1


def _timers() -> set[threading.Thread]:
    return {t for t in threading.enumerate() if isinstance(t, threading.Timer)}


@pytest.mark.parametrize(
    "call",
    [
        lambda: generate_routes(loop_req(km=8, start=pt(2000, 2000)), store=SyntheticStore()),
        lambda: find_climbs(climbs_req(2), store=SyntheticStore()),
    ],
    ids=["boucle", "cotes"],
)
def test_nothing_is_kept_without_graphs(monkeypatch, call):
    """Sans `graphs`, l'appelant ne pourra jamais réutiliser la zone : rien ne la garde, ni
    minuterie ni référence (l'évaluation en enchaîne des centaines)."""
    built, build = [], svc.build_graph

    def spy(*a, **k):
        graph = build(*a, **k)
        built.append(weakref.ref(graph))
        return graph

    monkeypatch.setattr(svc, "build_graph", spy)
    before = _timers()
    call()
    gc.collect()
    assert len(built) == 1 and built[0]() is None
    assert _timers() <= before


def test_concurrent_jobs_never_share_a_graph(monkeypatch):
    seen, entered, release = [], threading.Event(), threading.Event()

    def slow(graph, *a, **k):
        seen.append(graph.edges[0])
        if len(seen) == 2:  # 2e génération : elle a pris le graphe gardé et le retient
            entered.set()
            assert release.wait(10)
        return []

    monkeypatch.setattr(svc, "find_loops", slow)
    store = CountingStore()
    runner = ParcoursRunner(lambda: store)
    req = loop_req(km=8, start=pt(2000, 2000))
    _wait(runner, runner.start(req))
    runner.start(req)
    assert entered.wait(10)
    third = runner.start(req)  # annule la 2e, qui calcule encore
    assert _wait(runner, third).status == "done"
    release.set()
    assert seen[1] is seen[0] and seen[2] is not seen[1]
    assert store.loads == 2


def test_clear_cache_and_packs_forget_the_graph(searched):
    store = CountingStore()
    runner = ParcoursRunner(lambda: store)
    req = loop_req(km=8, start=pt(2000, 2000))

    def generate() -> int:
        _wait(runner, runner.start(req))
        return store.loads

    assert (generate(), generate()) == (1, 1)
    while runner.busy():
        time.sleep(0.01)
    runner.clear_cache()
    assert (generate(), generate()) == (2, 2)
    with runner.hold():
        assert generate() == 3  # cartes peut-être remplacées à tout moment
    assert generate() == 4


def test_job_started_before_packs_change_does_not_keep_its_graph(monkeypatch):
    entered, release = threading.Event(), threading.Event()

    def slow(*a, **k):
        entered.set()
        assert release.wait(10)
        return []

    monkeypatch.setattr(svc, "find_loops", slow)
    store = CountingStore()
    runner = ParcoursRunner(lambda: store)
    req = loop_req(km=8, start=pt(2000, 2000))
    job = runner.start(req)
    assert entered.wait(10)
    with runner.hold():
        pass
    release.set()
    _wait(runner, job)
    _wait(runner, runner.start(req))
    assert store.loads == 2


def test_clear_cache_refused_while_running():
    slow = SlowStore()
    runner = ParcoursRunner(lambda: slow)
    jid = runner.start(loop_req(km=5, start=pt(0, 0)))
    with pytest.raises(ParcoursError) as e:
        runner.clear_cache()
    assert str(e.value) == "Une génération ou une opération sur les cartes est en cours"
    assert slow.cleared == 0
    slow.release.set()
    _wait(runner, jid)
    runner.clear_cache()
    assert slow.cleared == 1


def test_job_detail_visible_while_downloading():
    class Downloading(SlowStore):
        def load(self, bbox, progress=None, cancelled=lambda: False):
            progress("Téléchargement des chemins (1/3)")
            return super().load(bbox, progress, cancelled)

    store = Downloading()
    runner = ParcoursRunner(lambda: store)
    jid = runner.start(loop_req(km=5, start=pt(0, 0)))
    t0 = time.monotonic()
    while runner.state(jid).detail is None and time.monotonic() - t0 < 10:
        time.sleep(0.01)
    s = runner.state(jid)
    assert s.stage == "zone" and s.detail == "Téléchargement des chemins (1/3)"
    store.release.set()
    done = _wait(runner, jid)
    assert done.status == "done" and done.detail is None


def test_runner_closes_its_stores():
    stores = []

    def factory():
        stores.append(SyntheticStore())
        return stores[-1]

    runner = ParcoursRunner(factory)
    _wait(runner, runner.start(loop_req(km=5, start=pt(0, 0))))
    runner.clear_cache()
    assert [s.closed for s in stores] == [1, 1]


# --- envoi sur la montre ---------------------------------------------------------------


class _Runner:
    def __init__(self, gpx):
        self.gpx = gpx

    def gpx_file(self, job_id, proposal_id):
        return ("x.gpx", self.gpx) if proposal_id == "p1" else None


class _PickyGarmin:
    """Refuse (comme Garmin sur un 400) tout parcours qui porte des points remarquables."""

    def __init__(self, error=None):
        self.error = error
        self.sent = []

    def create_course(self, course):
        self.sent.append(course)
        if course["coursePoints"]:
            raise self.error
        return 42


def _gpx_with_poi():
    from coach.parcours.models import RoutePoi
    from coach.parcours.trace import to_gpx

    poi = RoutePoi(name="Mont", category="peak", label="Sommet", lat=48.001, lon=6.0, km=0.1, objective=False)
    return to_gpx([(48.0, 6.0, 200.0), (48.001, 6.0, 210.0), (48.002, 6.001, 205.0)], "x", [poi])


def test_send_course_with_points():
    from coach.garmin.port import FakeGarminClient

    garmin = FakeGarminClient()
    cid, points_sent = svc.send_course(_Runner(_gpx_with_poi()), garmin, "j", "p1", "Boucle")
    assert points_sent is True and len(garmin.courses[cid]["coursePoints"]) == 1


def test_send_course_retries_without_points():
    from coach.garmin.port import GarminRejected

    garmin = _PickyGarmin(GarminRejected("400"))
    assert svc.send_course(_Runner(_gpx_with_poi()), garmin, "j", "p1", "Boucle") == (42, False)
    assert [len(c["coursePoints"]) for c in garmin.sent] == [1, 0]


def test_send_course_connection_error_does_not_retry():
    # Coupure ou délai dépassé : le parcours a pu être créé, un second envoi ferait doublon.
    from coach.garmin.port import GarminUnavailable

    garmin = _PickyGarmin(GarminUnavailable("Garmin indisponible : délai dépassé"))
    with pytest.raises(GarminUnavailable):
        svc.send_course(_Runner(_gpx_with_poi()), garmin, "j", "p1", "Boucle")
    assert len(garmin.sent) == 1


@pytest.mark.parametrize("error_name", ["GarminAuthRequired", "GarminRateLimited"])
def test_send_course_does_not_retry_on_auth_or_rate_limit(error_name):
    from coach.garmin import port

    error = getattr(port, error_name)("x")
    garmin = _PickyGarmin(error)
    with pytest.raises(getattr(port, error_name)):
        svc.send_course(_Runner(_gpx_with_poi()), garmin, "j", "p1", "Boucle")
    assert len(garmin.sent) == 1


def test_send_course_without_points_does_not_retry():
    from coach.garmin.port import GarminRejected

    class Down(_PickyGarmin):
        def create_course(self, course):
            self.sent.append(course)
            raise GarminRejected("400")

    garmin = Down()
    from coach.parcours.trace import to_gpx

    plain = to_gpx([(48.0, 6.0, 200.0), (48.001, 6.0, 210.0)], "x")
    with pytest.raises(GarminRejected):
        svc.send_course(_Runner(plain), garmin, "j", "p1", "Boucle")
    assert len(garmin.sent) == 1


def test_send_course_unknown_proposal():
    assert svc.send_course(_Runner(_gpx_with_poi()), _PickyGarmin(), "j", "p9", "x") is None
