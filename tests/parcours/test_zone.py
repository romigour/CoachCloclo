import gzip
import io
import json
import re
from datetime import datetime, timedelta, timezone

import httpx
import pytest
from PIL import Image

from coach.parcours.elevation import tiles_for_bbox
from coach.parcours.geo import LocalProjection, haversine_m
from coach.parcours.models import ClimbRef, ClimbsRequest, LatLon, RouteRequest, ZoneUnavailable
from coach.parcours.osm import OsmData
from coach.parcours.poi import Poi
from coach.parcours.zone import (
    OSM_FORMAT,
    OSM_MAX_AGE,
    OVERPASS_URLS,
    TILE_DEG,
    HttpDownloader,
    JobCancelled,
    ZoneStore,
    carreaux,
    _fusionner,
    climbs_bbox,
    request_bbox,
)
from coach.version import app_version

BBOX = (45.01, 5.01, 45.02, 5.02)  # un seul carreau OSM
BBOX_TWO_TILES = (45.05, 5.01, 45.15, 5.02)  # deux carreaux OSM (450 et 451)
T0 = datetime(2026, 11, 30, 12, 0, tzinfo=timezone.utc)
SATURE = "Le service de cartes est saturé, réessaie dans une minute"
HORS_LIGNE = "Pas de connexion Internet : impossible de télécharger la zone"


def _png(alt=100.0):
    v = int(round((alt + 32768) * 256))
    rgb = (v >> 16, (v >> 8) & 255, v & 255)
    buf = io.BytesIO()
    Image.new("RGB", (256, 256), rgb).save(buf, format="PNG")
    return buf.getvalue()


PNG = _png()


def _way(wid, lat, lon):
    return {
        "type": "way", "id": wid, "nodes": [wid * 10, wid * 10 + 1],
        "tags": {"highway": "path"},
        "geometry": [{"lat": lat, "lon": lon}, {"lat": lat + 0.001, "lon": lon + 0.001}],
    }


class FakeDownloader:
    """Sert des réponses figées et compte les appels."""

    def __init__(self, payload=None, missing_tiles=()):
        self.overpass_calls = 0
        self.tile_calls = 0
        self.queries = []
        self.payload = payload
        self.missing_tiles = set(missing_tiles)

    def overpass(self, query, cancelled=None, progress=None):
        self.overpass_calls += 1
        self.queries.append(query)
        if self.payload is not None:
            return self.payload
        # Une voie propre au carreau + la voie 42 partagée par tous les carreaux.
        south, west = map(float, re.search(r"\(([-\d.]+),([-\d.]+),", query).groups())
        return {"elements": [_way(self.overpass_calls, south + 0.01, west + 0.01),
                             _way(42, 45.1, 5.015)]}

    def elevation_tile(self, z, x, y):
        self.tile_calls += 1
        if (x, y) in self.missing_tiles:
            return None
        return PNG


class Clock:
    def __init__(self, t):
        self.t = t

    def __call__(self):
        return self.t


def loop(d):
    return RouteRequest(kind="loop", start={"lat": 45.0, "lon": 5.0}, distance_km=d)


def _side_km(b):
    s, w, n, e = b
    mid = (s + n) / 2
    ns = haversine_m((s, w), (n, w)) / 1000
    ew = haversine_m((mid, w), (mid, e)) / 1000
    assert ns == pytest.approx(ew, rel=0.02)
    return ns


def test_constants():
    assert TILE_DEG == 0.1
    assert OSM_MAX_AGE == timedelta(days=90)


def test_request_bbox_loop_side_is_clamped():
    assert _side_km(request_bbox(loop(4))) == pytest.approx(6, rel=0.02)
    assert _side_km(request_bbox(loop(24))) == pytest.approx(12, rel=0.02)
    assert _side_km(request_bbox(loop(60))) == pytest.approx(30, rel=0.02)


def test_request_bbox_loop_centred_on_start():
    s, w, n, e = request_bbox(loop(24))
    assert (s + n) / 2 == pytest.approx(45.0)
    assert (w + e) / 2 == pytest.approx(5.0)


def test_request_bbox_a_to_b_margin_2km():
    req = RouteRequest(kind="a_to_b", start={"lat": 45.0, "lon": 5.0},
                       end={"lat": 45.1, "lon": 4.9})
    s, w, n, e = request_bbox(req)
    assert haversine_m((s, 5.0), (45.0, 5.0)) == pytest.approx(2000, rel=0.02)
    assert haversine_m((n, 5.0), (45.1, 5.0)) == pytest.approx(2000, rel=0.02)
    assert haversine_m((45.1, w), (45.1, 4.9)) >= 1990
    assert haversine_m((45.0, e), (45.0, 5.0)) >= 1990


def _sides_km(bbox, start=(45.0, 5.0)):
    """Distances (nord, est, sud, ouest) du départ aux bords de l'emprise."""
    s, w, n, e = bbox
    lat, lon = start
    return tuple(
        round(haversine_m(start, p) / 1000, 2) for p in ((n, lon), (lat, e), (s, lon), (lat, w))
    )


def _at(east_km, north_km):
    lat, lon = LocalProjection((45.0, 5.0)).to_latlon(east_km * 1000, north_km * 1000)
    return {"lat": lat, "lon": lon}


def test_bbox_contains_vias_with_two_km_margin():
    req = loop(6).model_copy(update={"via": [LatLon(**_at(6, 0))]})
    assert _sides_km(request_bbox(req)) == pytest.approx((3, 8, 3, 3), abs=0.03)


def test_bbox_is_unchanged_by_a_via_already_inside():
    req = loop(24).model_copy(update={"via": [LatLon(**_at(3, -3))]})
    assert request_bbox(req) == request_bbox(loop(24))


@pytest.mark.parametrize(
    "direction, sides",
    [
        ("e", (5, 8, 5, 5)),
        ("s", (5, 5, 8, 5)),
        ("ne", (5.66, 5.66, 5, 5)),
        ("so", (5, 5, 5.66, 5.66)),
    ],
)
def test_direction_extends_the_chosen_side(direction, sides):
    req = loop(20).model_copy(update={"direction": direction})
    assert _sides_km(request_bbox(req)) == pytest.approx(sides, abs=0.03)


def test_direction_never_shrinks_a_small_zone():
    req = loop(4).model_copy(update={"direction": "n"})  # 0,4 × 4 km < 3 km
    assert request_bbox(req) == request_bbox(loop(4))


def test_a_to_b_bbox_contains_vias():
    req = RouteRequest(kind="a_to_b", start=_at(0, 0), end=_at(4, 0), via=[_at(2, 5)])
    assert _sides_km(request_bbox(req)) == pytest.approx((7, 6, 2, 2), abs=0.03)


@pytest.mark.parametrize("lat", [48.0, 60.0])
def test_climbs_bbox_has_a_margin(lat):
    south, west, north, east = climbs_bbox(ClimbsRequest(center=LatLon(lat=lat, lon=6.0), radius_km=5))
    center = (lat, 6.0)
    for edge in ((south, 6.0), (north, 6.0), (lat, west), (lat, east)):
        assert 7000 - 1 <= haversine_m(center, edge) <= 7000 + 25  # un peu plus large en longitude


def _climb(bottom, top):
    return ClimbRef(bottom=LatLon(**_at(*bottom)), top=LatLon(**_at(*top)), length_m=1200)


def test_request_bbox_holds_the_whole_climb():
    req = loop(6).model_copy(update={"climb": _climb((5, 0), (6, 4))})
    assert _sides_km(request_bbox(req)) == pytest.approx((6, 8, 3, 3), abs=0.03)


def test_a_to_b_bbox_holds_the_whole_climb():
    req = RouteRequest(kind="a_to_b", start=_at(0, 0), end=_at(4, 0), climb=_climb((2, 4), (2, 5)))
    assert _sides_km(request_bbox(req)) == pytest.approx((7, 6, 2, 2), abs=0.03)


def test_carreaux_cover_bbox():
    assert carreaux((45.05, 1.95, 45.15, 2.05)) == [(450, 19), (450, 20), (451, 19), (451, 20)]


def test_carreaux_float_boundary_and_negative():
    assert carreaux((45.3, -0.05, 45.35, -0.01)) == [(453, -1)]


def test_only_missing_tiles_downloaded(tmp_path):
    fake = FakeDownloader()
    store = ZoneStore(tmp_path, fake, now=Clock(T0))
    osm, grid = store.load(BBOX)
    n, t = fake.overpass_calls, fake.tile_calls
    assert n == 1 and t > 0
    assert (tmp_path / "osm" / "450_50.json.gz").exists()
    assert grid.covers(45.015, 5.015)
    assert grid.sample(45.015, 5.015) == pytest.approx(100.0, abs=0.01)
    store.load(BBOX)
    assert fake.overpass_calls == n  # tout en cache
    assert fake.tile_calls == t


def test_osm_cache_file_format(tmp_path):
    ZoneStore(tmp_path, FakeDownloader(), now=Clock(T0)).load(BBOX)
    with gzip.open(tmp_path / "osm" / "450_50.json.gz", "rt", encoding="utf-8") as f:
        doc = json.load(f)
    assert datetime.fromisoformat(doc["fetched_at"]) == T0
    assert "elements" in doc["payload"]
    assert doc["format"] == 2
    assert list((tmp_path / "elevation" / "13").glob("*/*.png"))


def test_overpass_query_covers_the_tile(tmp_path):
    fake = FakeDownloader()
    ZoneStore(tmp_path, fake, now=Clock(T0)).load(BBOX)
    assert "(45.000000,5.000000,45.100000,5.100000)" in fake.queries[0]


def test_osm_tile_refreshed_after_90_days(tmp_path):
    fake = FakeDownloader()
    clock = Clock(T0)
    store = ZoneStore(tmp_path, fake, now=clock)
    store.load(BBOX)
    clock.t = T0 + timedelta(days=89)
    store.load(BBOX)
    assert fake.overpass_calls == 1
    t = fake.tile_calls
    clock.t = T0 + timedelta(days=91)
    store.load(BBOX)
    assert fake.overpass_calls == 2
    assert fake.tile_calls == t  # l'altitude n'est jamais périmée


def test_way_across_tiles_is_stitched(tmp_path):
    fake_two_tiles = FakeDownloader()
    osm, _ = ZoneStore(tmp_path, fake_two_tiles, now=Clock(T0)).load(BBOX_TWO_TILES)
    assert fake_two_tiles.overpass_calls == 2
    ids = [w.id for w in osm.ways]
    assert ids.count(42) == 1
    assert len(ids) == 3


def test_elevation_grid_has_one_tile_margin(tmp_path):
    fake = FakeDownloader()
    ZoneStore(tmp_path, fake, now=Clock(T0)).load(BBOX)
    inner = tiles_for_bbox(*BBOX)
    xs = {x for x, _ in inner}
    ys = {y for _, y in inner}
    expected = (max(xs) - min(xs) + 3) * (max(ys) - min(ys) + 3)
    assert fake.tile_calls == expected


def test_missing_elevation_tile_is_skipped_and_remembered(tmp_path):
    inner = tiles_for_bbox(*BBOX)
    x0 = min(x for x, _ in inner) - 1
    y0 = min(y for _, y in inner) - 1
    fake = FakeDownloader(missing_tiles={(x0, y0)})  # coin de la marge : mer
    store = ZoneStore(tmp_path, fake, now=Clock(T0))
    _, grid = store.load(BBOX)
    assert grid.covers(45.015, 5.015)
    t = fake.tile_calls
    store.load(BBOX)
    assert fake.tile_calls == t


def test_no_elevation_at_all_is_unavailable(tmp_path):
    inner = tiles_for_bbox(*BBOX)
    xs = range(min(x for x, _ in inner) - 1, max(x for x, _ in inner) + 2)
    ys = range(min(y for _, y in inner) - 1, max(y for _, y in inner) + 2)
    fake = FakeDownloader(missing_tiles={(x, y) for x in xs for y in ys})
    with pytest.raises(ZoneUnavailable):
        ZoneStore(tmp_path, fake, now=Clock(T0)).load(BBOX)


def test_runtime_error_payload_is_not_cached(tmp_path):
    fake = FakeDownloader(payload={"remark": "runtime error: out of memory", "elements": []})
    store = ZoneStore(tmp_path, fake, now=Clock(T0))
    with pytest.raises(ZoneUnavailable, match="saturé"):
        store.load(BBOX)
    assert not (tmp_path / "osm" / "450_50.json.gz").exists()
    assert not list(tmp_path.rglob("*.json.gz*"))  # ni cache ni fichier temporaire
    assert not list(tmp_path.rglob(".tmp-*"))
    fake.payload = None
    store.load(BBOX)
    assert fake.overpass_calls == 2


def test_corrupt_cache_file_is_redownloaded(tmp_path):
    fake = FakeDownloader()
    store = ZoneStore(tmp_path, fake, now=Clock(T0))
    store.load(BBOX)
    (tmp_path / "osm" / "450_50.json.gz").write_bytes(b"pas du gzip")
    store.load(BBOX)
    assert fake.overpass_calls == 2


def test_progress_reported(tmp_path):
    messages = []
    ZoneStore(tmp_path, FakeDownloader(), now=Clock(T0)).load(BBOX, progress=messages.append)
    assert messages
    assert all(isinstance(m, str) for m in messages)


def test_cancelled_stops_download(tmp_path):
    fake = FakeDownloader()
    store = ZoneStore(tmp_path, fake, now=Clock(T0))
    with pytest.raises(JobCancelled):
        store.load(BBOX_TWO_TILES, cancelled=lambda: fake.overpass_calls >= 1)
    assert fake.overpass_calls == 1
    assert fake.tile_calls == 0


def test_job_cancelled_is_not_a_coach_error():
    from coach.services import CoachError

    assert not issubclass(JobCancelled, CoachError)


def test_clear_empties_cache(tmp_path):
    root = tmp_path / "parcours"
    fake = FakeDownloader()
    store = ZoneStore(root, fake, now=Clock(T0))
    store.load(BBOX)
    store.clear()
    assert root.exists() and not list(root.iterdir())
    store.load(BBOX)
    assert fake.overpass_calls == 2


def test_clear_keeps_user_pack_state(tmp_path):
    # Refus et packs construits ici : choix de l'utilisateur, gardés ; le reste part.
    root = tmp_path / "parcours"
    store = ZoneStore(root, FakeDownloader(), now=Clock(T0))
    store.load(BBOX)
    d = root / "packs"
    (d / "locaux").mkdir(parents=True)
    (d / "fiches").mkdir()
    for f in ("refuses.json", "locaux.json", "installes.json", "catalogue.json",
              "locaux/epinal-2026-12.zip", "fiches/epinal-2026-12.json"):
        (d / f).write_text("[]", encoding="utf-8")
    store.clear()
    assert sorted(p.relative_to(root).as_posix() for p in root.rglob("*")) == [
        "packs", "packs/locaux", "packs/locaux.json", "packs/locaux/epinal-2026-12.zip",
        "packs/refuses.json",
    ]


def test_default_store(monkeypatch, tmp_path):
    from coach.parcours.zone import default_store

    monkeypatch.setenv("COACH_HOME", str(tmp_path))
    store = default_store()
    assert store.root == tmp_path / "parcours"
    assert isinstance(store.downloader, HttpDownloader)


# --- HttpDownloader (httpx.MockTransport, jamais de réseau) ---

PRIMARY = "overpass-api.de"
FALLBACK = "maps.mail.ru"
LAST = "overpass.kumi.systems"


def _transport(handler, log):
    def wrapped(request):
        log.append(request)
        return handler(request)

    return httpx.MockTransport(wrapped)


def test_overpass_fallback_then_error():
    log = []

    def primary_429(request):
        if request.url.host == PRIMARY:
            return httpx.Response(429)
        return httpx.Response(200, json={"elements": [{"type": "way", "id": 1}]})

    dl = HttpDownloader(transport=_transport(primary_429, log), pauses=())
    assert dl.overpass("[out:json];") == {"elements": [{"type": "way", "id": 1}]}
    assert [r.url.host for r in log] == [PRIMARY, FALLBACK]
    assert log[0].method == "POST"
    assert log[0].headers["User-Agent"] == f"CoachCloclo/{app_version()}"
    assert b"data=" in log[0].content

    log.clear()
    dl = HttpDownloader(transport=_transport(lambda r: httpx.Response(504), log), pauses=())
    with pytest.raises(ZoneUnavailable) as exc:
        dl.overpass("[out:json];")
    assert str(exc.value) == SATURE
    assert len(log) == 3  # une tentative par serveur, sans pause : pas de nouveau tour


def test_overpass_primary_ok_no_fallback():
    log = []
    dl = HttpDownloader(transport=_transport(lambda r: httpx.Response(200, json={"elements": []}), log), pauses=())
    assert dl.overpass("q") == {"elements": []}
    assert len(log) == 1


def test_overpass_timeout_then_fallback():
    log = []

    def handler(request):
        if request.url.host == PRIMARY:
            raise httpx.ReadTimeout("trop long", request=request)
        return httpx.Response(200, json={"elements": []})

    assert HttpDownloader(transport=_transport(handler, log), pauses=()).overpass("q") == {"elements": []}
    assert len(log) == 2


def test_overpass_no_connection():
    def handler(request):
        raise httpx.ConnectError("pas de réseau", request=request)

    with pytest.raises(ZoneUnavailable) as exc:
        HttpDownloader(transport=httpx.MockTransport(handler), pauses=()).overpass("q")
    assert str(exc.value) == HORS_LIGNE


def test_overpass_invalid_json_is_saturated():
    dl = HttpDownloader(transport=httpx.MockTransport(lambda r: httpx.Response(200, text="<html>")), pauses=())
    with pytest.raises(ZoneUnavailable, match="saturé"):
        dl.overpass("q")


def test_elevation_tile_ok_404_and_errors():
    log = []

    def handler(request):
        path = request.url.path
        if path.endswith("/13/1/2.png"):
            return httpx.Response(200, content=PNG)
        if path.endswith("/13/1/3.png"):
            return httpx.Response(404)
        return httpx.Response(503)

    dl = HttpDownloader(transport=_transport(handler, log), pauses=())
    assert dl.elevation_tile(13, 1, 2) == PNG
    assert str(log[0].url) == "https://s3.amazonaws.com/elevation-tiles-prod/terrarium/13/1/2.png"
    assert log[0].headers["User-Agent"] == f"CoachCloclo/{app_version()}"
    assert dl.elevation_tile(13, 1, 3) is None
    with pytest.raises(ZoneUnavailable):
        dl.elevation_tile(13, 1, 4)


def test_elevation_tile_no_connection():
    def handler(request):
        raise httpx.ConnectError("pas de réseau", request=request)

    with pytest.raises(ZoneUnavailable) as exc:
        HttpDownloader(transport=httpx.MockTransport(handler), pauses=()).elevation_tile(13, 1, 2)
    assert str(exc.value) == HORS_LIGNE


def test_interrupted_write_leaves_no_cache_file(tmp_path, monkeypatch):
    import coach.parcours.zone as zone

    def boom(src, dst):
        raise OSError("disque plein")

    monkeypatch.setattr(zone.os, "replace", boom)
    with pytest.raises(OSError):
        ZoneStore(tmp_path, FakeDownloader(), now=Clock(T0)).load(BBOX)
    assert not [p for p in tmp_path.rglob("*") if p.is_file()]


# --- Correctifs de revue ---


def test_overpass_runtime_error_remark_tries_fallback():
    log = []
    tronque = {"remark": "runtime error: Query timed out", "elements": []}

    def handler(request):
        if request.url.host == PRIMARY:
            return httpx.Response(200, json=tronque)
        return httpx.Response(200, json={"elements": [{"type": "way", "id": 7}]})

    dl = HttpDownloader(transport=_transport(handler, log), pauses=())
    assert dl.overpass("q") == {"elements": [{"type": "way", "id": 7}]}
    assert [r.url.host for r in log] == [PRIMARY, FALLBACK]

    log.clear()
    dl = HttpDownloader(transport=_transport(lambda r: httpx.Response(200, json=tronque), log), pauses=())
    with pytest.raises(ZoneUnavailable) as exc:
        dl.overpass("q")
    assert str(exc.value) == SATURE
    assert len(log) == 3


@pytest.mark.parametrize("body", [{}, {"error": "proxy"}, {"elements": None}, [1, 2]])
def test_overpass_reply_without_elements_list_is_a_failure(body):
    log = []

    def handler(request):
        if request.url.host == PRIMARY:
            return httpx.Response(200, json=body)
        return httpx.Response(200, json={"elements": []})

    assert HttpDownloader(transport=_transport(handler, log), pauses=()).overpass("q") == {"elements": []}
    assert len(log) == 2

    dl = HttpDownloader(transport=httpx.MockTransport(lambda r: httpx.Response(200, json=body)), pauses=())
    with pytest.raises(ZoneUnavailable) as exc:
        dl.overpass("q")
    assert str(exc.value) == SATURE


def test_reply_without_elements_never_cached(tmp_path):
    dl = HttpDownloader(transport=httpx.MockTransport(lambda r: httpx.Response(200, json={})), pauses=())
    with pytest.raises(ZoneUnavailable):
        ZoneStore(tmp_path, dl, now=Clock(T0)).load(BBOX)
    assert not list(tmp_path.rglob("*.json.gz*"))


class FailingOverpass(FakeDownloader):
    def __init__(self):
        super().__init__()
        self.fail = False

    def overpass(self, query, cancelled=None, progress=None):
        if self.fail:
            self.overpass_calls += 1
            raise ZoneUnavailable(SATURE)
        return super().overpass(query)


def test_stale_tile_used_when_refresh_fails(tmp_path):
    fake = FailingOverpass()
    clock = Clock(T0)
    store = ZoneStore(tmp_path, fake, now=clock)
    osm1, _ = store.load(BBOX)
    fake.fail = True
    clock.t = T0 + timedelta(days=91)
    osm2, _ = store.load(BBOX)
    assert fake.overpass_calls == 2  # le rafraîchissement a bien été tenté
    assert [w.id for w in osm2.ways] == [w.id for w in osm1.ways]
    # le fichier périmé est conservé tel quel : nouvel essai au prochain chargement
    store.load(BBOX)
    assert fake.overpass_calls == 3


def test_missing_tile_still_fails_when_download_fails(tmp_path):
    fake = FailingOverpass()
    fake.fail = True
    with pytest.raises(ZoneUnavailable):
        ZoneStore(tmp_path, fake, now=Clock(T0)).load(BBOX)


def test_connect_timeout_means_no_connection():
    def handler(request):
        raise httpx.ConnectTimeout("injoignable", request=request)

    dl = HttpDownloader(transport=httpx.MockTransport(handler), pauses=())
    with pytest.raises(ZoneUnavailable) as exc:
        dl.overpass("q")
    assert str(exc.value) == HORS_LIGNE
    with pytest.raises(ZoneUnavailable) as exc:
        dl.elevation_tile(13, 1, 2)
    assert str(exc.value) == HORS_LIGNE


# --- annulation entre serveurs, verrou par carreau, fermeture des connexions ---


def test_cancelled_job_does_not_try_fallback_server():
    log = []
    dl = HttpDownloader(transport=_transport(lambda r: httpx.Response(504), log), pauses=())
    calls = []

    def cancelled():
        calls.append(1)
        return len(calls) > 1  # annulé pendant la requête au serveur principal

    with pytest.raises(JobCancelled):
        dl.overpass("[out:json];", cancelled=cancelled)
    assert [r.url.host for r in log] == [PRIMARY]


def test_store_passes_cancellation_to_overpass(tmp_path):
    seen = []

    class Spy(FakeDownloader):
        def overpass(self, query, cancelled=None, progress=None):
            seen.append(cancelled)
            return super().overpass(query)

    flag = lambda: False  # noqa: E731
    ZoneStore(tmp_path, Spy(), now=Clock(T0)).load(BBOX, cancelled=flag)
    assert seen == [flag]


def test_http_downloader_closes_its_client():
    with HttpDownloader(transport=httpx.MockTransport(lambda r: httpx.Response(404))) as dl:
        assert not dl._client.is_closed
    assert dl._client.is_closed


def test_store_close_closes_downloader(tmp_path):
    dl = HttpDownloader(transport=httpx.MockTransport(lambda r: httpx.Response(404)), pauses=())
    ZoneStore(tmp_path, dl).close()
    assert dl._client.is_closed
    ZoneStore(tmp_path, FakeDownloader()).close()  # téléchargeur sans close : sans effet


def test_two_stores_never_download_the_same_tile_concurrently(tmp_path):
    import threading
    import time

    entered = threading.Event()
    release = threading.Event()
    active = []
    peak = []

    class Blocking(FakeDownloader):
        def overpass(self, query, cancelled=None, progress=None):
            active.append(1)
            peak.append(len(active))
            entered.set()
            release.wait(5)
            try:
                return super().overpass(query)
            finally:
                active.pop()

    fake = Blocking()
    errors = []

    def run():
        try:
            ZoneStore(tmp_path, fake, now=Clock(T0)).load(BBOX)
        except Exception as e:  # pragma: no cover - remonté par l'assertion
            errors.append(e)

    a = threading.Thread(target=run)
    a.start()
    assert entered.wait(5)
    b = threading.Thread(target=run)
    b.start()
    time.sleep(0.3)  # b attend le verrou du carreau
    release.set()
    a.join(10)
    b.join(10)
    assert not errors
    assert max(peak) == 1
    assert fake.overpass_calls == 1  # b relit le carreau écrit par a


def test_waiting_for_a_tile_lock_honours_cancellation(tmp_path):
    from coach.parcours.zone import _verrou

    store = ZoneStore(tmp_path, FakeDownloader(), now=Clock(T0))
    lock = _verrou(store._osm_path(*carreaux(BBOX)[0]))
    calls = []

    def cancelled():
        calls.append(1)
        return len(calls) > 2

    with lock:  # une autre génération télécharge ce carreau
        with pytest.raises(JobCancelled):
            store.load(BBOX, cancelled=cancelled)
    assert store.downloader.overpass_calls == 0


# --- Overpass patient (tours de réessai) ---


class Sleeps:
    def __init__(self, on_sleep=None):
        self.durations = []
        self.on_sleep = on_sleep

    def __call__(self, s):
        self.durations.append(s)
        if self.on_sleep:
            self.on_sleep()


def test_overpass_three_servers_in_order():
    log = []
    dl = HttpDownloader(transport=_transport(lambda r: httpx.Response(504), log), pauses=())
    with pytest.raises(ZoneUnavailable) as exc:
        dl.overpass("q")
    assert str(exc.value) == SATURE
    assert [str(r.url) for r in log] == list(OVERPASS_URLS)
    assert [r.url.host for r in log] == [PRIMARY, FALLBACK, LAST]


def test_overpass_retries_rounds_with_pauses():
    log, messages = [], []

    def handler(request):
        if len(log) > 2 * len(OVERPASS_URLS):
            return httpx.Response(200, json={"elements": []})
        return httpx.Response(504)

    sleeps = Sleeps()
    dl = HttpDownloader(transport=_transport(handler, log), sleep=sleeps)
    assert dl.overpass("q", progress=messages.append) == {"elements": []}
    assert messages == [
        "Serveur de cartes saturé, nouvel essai dans 10 s",
        "Serveur de cartes saturé, nouvel essai dans 20 s",
    ]
    assert sum(sleeps.durations) == pytest.approx(30.0)
    assert max(sleeps.durations) <= 1.0
    assert len(log) == 2 * len(OVERPASS_URLS) + 1


def test_overpass_gives_up_after_last_round():
    log = []
    dl = HttpDownloader(
        transport=_transport(lambda r: httpx.Response(504), log), sleep=Sleeps()
    )
    with pytest.raises(ZoneUnavailable, match="saturé"):
        dl.overpass("q")
    assert len(log) == 3 * len(OVERPASS_URLS)


def test_overpass_cancel_during_pause():
    state = {"cancel": False}
    sleeps = Sleeps(on_sleep=lambda: state.update(cancel=True))
    dl = HttpDownloader(
        transport=httpx.MockTransport(lambda r: httpx.Response(504)), sleep=sleeps
    )
    with pytest.raises(JobCancelled):
        dl.overpass("q", cancelled=lambda: state["cancel"])
    assert len(sleeps.durations) == 1


def test_overpass_no_connection_no_retry():
    def handler(request):
        raise httpx.ConnectError("pas de réseau", request=request)

    sleeps = Sleeps()
    with pytest.raises(ZoneUnavailable) as exc:
        HttpDownloader(transport=httpx.MockTransport(handler), sleep=sleeps).overpass("q")
    assert str(exc.value) == HORS_LIGNE
    assert sleeps.durations == []


def test_store_forwards_overpass_progress(tmp_path):
    seen = []

    class Talkative(FakeDownloader):
        def overpass(self, query, cancelled=None, progress=None):
            progress("Serveur de cartes saturé, nouvel essai dans 10 s")
            return super().overpass(query, cancelled)

    store = ZoneStore(tmp_path, Talkative())
    store.load((45.01, 5.01, 45.02, 5.02), progress=seen.append)
    assert "Serveur de cartes saturé, nouvel essai dans 10 s" in seen


# --- Cache au format 2 ---


def _write_old_tile(root, fetched_at, pack=None, i=450, j=50):
    """Carreau à l'ancien format (sans « format »), écrit à la main."""
    doc = {"fetched_at": fetched_at.isoformat(),
           "payload": {"elements": [_way(7, 45.02, 5.02)]}}
    if pack:
        doc["pack"] = pack
    path = root / "osm" / f"{i}_{j}.json.gz"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(gzip.compress(json.dumps(doc).encode("utf-8")))


class FailingDownloader(FakeDownloader):
    def overpass(self, query, cancelled=None, progress=None):
        self.overpass_calls += 1
        raise ZoneUnavailable(SATURE)


class RecordingPacks:
    """Faux Packs : enregistre les appels d'ensure_for, n'installe rien."""

    def __init__(self):
        self.calls = []

    def ensure_for(self, tiles, progress=None, cancelled=lambda: False, force_catalogue=False):
        self.calls.append({"force_catalogue": force_catalogue})
        return False


def test_tile_without_format_is_refreshed(tmp_path):
    _write_old_tile(tmp_path, T0 - timedelta(days=1))
    fake = FakeDownloader()
    ZoneStore(tmp_path, fake, now=Clock(T0)).load(BBOX)
    assert fake.overpass_calls == 1


def test_old_format_tile_used_when_refresh_fails(tmp_path):
    _write_old_tile(tmp_path, T0 - timedelta(days=1))
    osm, _ = ZoneStore(tmp_path, FailingDownloader(), now=Clock(T0)).load(BBOX)
    assert osm.ways and osm.complete is False


def test_current_format_tile_stays_complete(tmp_path):
    osm, _ = ZoneStore(tmp_path, FakeDownloader(), now=Clock(T0)).load(BBOX)
    assert osm.complete is True


def test_old_format_pack_tile_forces_catalogue_refresh(tmp_path):
    _write_old_tile(tmp_path, T0 - timedelta(days=1), pack="nancy-2026-12")
    packs = RecordingPacks()
    ZoneStore(tmp_path, FakeDownloader(), now=Clock(T0), packs=packs).load(BBOX)
    assert packs.calls == [{"force_catalogue": True}]


def test_missing_tile_does_not_force_catalogue(tmp_path):
    packs = RecordingPacks()
    ZoneStore(tmp_path, FakeDownloader(), now=Clock(T0), packs=packs).load(BBOX)
    assert packs.calls == [{"force_catalogue": False}]


def test_old_local_pack_tile_redownloaded(tmp_path):
    # Pack construit sur le poste : absent du catalogue, le carreau est retéléchargé.
    _write_old_tile(tmp_path, T0 - timedelta(days=1), pack="epinal-2026-12")
    fake = FakeDownloader()
    ZoneStore(tmp_path, fake, now=Clock(T0), packs=RecordingPacks()).load(BBOX)
    assert fake.overpass_calls == 1


class InstallingPacks(RecordingPacks):
    """Faux Packs : installe un pack plus récent (carreaux au format 2) à chaque appel."""

    def __init__(self, root):
        super().__init__()
        self.root = root

    def ensure_for(self, tiles, progress=None, cancelled=lambda: False, force_catalogue=False):
        super().ensure_for(tiles, progress, cancelled, force_catalogue)
        for i, j in tiles:
            doc = {"format": OSM_FORMAT, "fetched_at": T0.isoformat(), "pack": "nancy-2026-12-07",
                   "payload": {"elements": [_way(8, 45.02, 5.02)]}}
            path = self.root / "osm" / f"{i}_{j}.json.gz"
            path.write_bytes(gzip.compress(json.dumps(doc).encode("utf-8")))
        return True


def test_old_pack_tile_replaced_by_newer_pack(tmp_path):
    # Migration : le pack plus récent remplace le carreau, sans aucun appel Overpass.
    _write_old_tile(tmp_path, T0 - timedelta(days=1), pack="nancy-2026-12")
    fake = FailingDownloader()
    packs = InstallingPacks(tmp_path)
    osm, _ = ZoneStore(tmp_path, fake, now=Clock(T0), packs=packs).load(BBOX)
    assert packs.calls == [{"force_catalogue": True}]
    assert fake.overpass_calls == 0
    assert [w.id for w in osm.ways] == [8] and osm.complete is True


def test_old_pack_tile_kept_incomplete_when_overpass_fails(tmp_path):
    # Pas de pack plus récent et Overpass en échec : l'ancien carreau sert, marqué incomplet.
    _write_old_tile(tmp_path, T0 - timedelta(days=1), pack="nancy-2026-12")
    fake = FailingDownloader()
    packs = RecordingPacks()
    osm, _ = ZoneStore(tmp_path, fake, now=Clock(T0), packs=packs).load(BBOX)
    assert packs.calls == [{"force_catalogue": True}]
    assert fake.overpass_calls == 1
    assert [w.id for w in osm.ways] == [7] and osm.complete is False


def _poi(osm_id="n1"):
    return Poi(osm_id, "viewpoint", "Belvédère", 45.0, 5.0, False, False)


def test_fusion_dedupes_pois_by_osm_id():
    p = _poi()
    merged = _fusionner([OsmData([], [], pois=[p]), OsmData([], [], pois=[p])])
    assert merged.pois == [p]


RING_A = [(45.0, 5.0), (45.0, 5.1), (45.1, 5.1), (45.0, 5.0)]
RING_B = [(46.0, 5.0), (46.0, 5.1), (46.1, 5.1), (46.0, 5.0)]
LINE = [(45.0, 5.0), (45.1, 5.1)]


def test_fusion_merges_water_parks_hiking():
    a = OsmData([], [], parks=[RING_A], water_lines=[LINE], streams=[LINE],
                water_rings=[RING_A], hiking_ways={1})
    b = OsmData([], [], parks=[RING_A, RING_B], water_lines=[LINE], streams=[],
                water_rings=[RING_B], hiking_ways={2})
    merged = _fusionner([a, b])
    assert merged.hiking_ways == {1, 2}
    assert merged.parks == [RING_A, RING_B]  # anneau commun dédoublonné
    assert merged.water_lines == [LINE] and merged.streams == [LINE]
    assert merged.water_rings == [RING_A, RING_B]


def test_fusion_complete_is_logical_and():
    assert _fusionner([OsmData([], []), OsmData([], [])]).complete is True
    assert _fusionner([OsmData([], []), OsmData([], [], complete=False)]).complete is False
