import re

import pytest

from coach.analysis.gpx import analyze_gpx
from coach.parcours.graph import build_graph
from coach.parcours.osm import OsmData
from coach.parcours.models import ElevationGoal, LatLon, RouteRequest
from coach.parcours.models import RepeatedClimb, RoutePoi
from coach.parcours.trace import (
    NAME_MAX,
    Check,
    check,
    gpx_filename,
    points_of,
    route_name,
    to_gpx,
    to_proposal,
)
from tests.parcours.factories import FlatGrid, RampGrid, pt, rect_osm, way, xy

ROAD = {"highway": "residential"}
# Le carré de 1 km : arêtes 0 (sud, vers l'est), 1 (est), 2 (nord), 3 (ouest).
SQUARE = [(0, True), (1, True), (2, True), (3, True)]


def loop_req(km: float, d_plus: int | None = None) -> RouteRequest:
    elevation = (
        ElevationGoal(mode="flat")
        if d_plus is None
        else ElevationGoal(mode="target", d_plus_m=d_plus)
    )
    return RouteRequest(
        kind="loop", start=LatLon(lat=45.0, lon=5.0), distance_km=km, elevation=elevation
    )


def a_to_b_req(d_plus: int | None = None) -> RouteRequest:
    elevation = (
        ElevationGoal(mode="flat")
        if d_plus is None
        else ElevationGoal(mode="target", d_plus_m=d_plus)
    )
    return RouteRequest(
        kind="a_to_b",
        start=LatLon(lat=45.0, lon=5.0),
        end=LatLon(lat=45.01, lon=5.0),
        elevation=elevation,
    )


def square(**kw):
    return build_graph(rect_osm(1000, 1000, **kw), FlatGrid(200))


def lollipop(trunk_m: float):
    """Carré de 1 km avec un tronc de `trunk_m` vers l'ouest depuis le nœud 1 (arête 4)."""
    trunk = way(5, [10, 1], [(-trunk_m, 0), (0, 0)])
    g = build_graph(rect_osm(1000, 1000, extra=[trunk]), FlatGrid(200))
    return g, [(4, True), *SQUARE, (4, False)]


# -- points et GPX -------------------------------------------------------------


def test_points_of_has_no_duplicate_at_junctions():
    g = square()
    pts = points_of(g, SQUARE)
    assert len(pts) == sum(len(g.edge(e).points) for e, _ in SQUARE) - 3
    assert all(a != b for a, b in zip(pts, pts[1:]))
    assert pts[0] == pts[-1]


def test_points_of_follows_reverse_direction():
    g = square()
    pts = points_of(g, [(3, False), (2, False)])  # 1 → 4 → 3
    x, y = xy(*pts[0][:2])
    assert (x, y) == pytest.approx((0, 0), abs=0.01)
    assert xy(*pts[-1][:2]) == pytest.approx((1000, 1000), abs=0.01)


def test_gpx_round_trip_through_analyze_gpx():
    g = square()
    s = analyze_gpx(to_gpx(points_of(g, SQUARE), "Boucle").encode())
    assert s.distance_km == pytest.approx(4.0, abs=0.05) and s.warnings == []


def test_gpx_has_osm_attribution_and_no_time():
    text = to_gpx([(*pt(0, 0), 212.345), (*pt(100, 0), 213.06)], "Ma boucle")
    assert "<metadata>" in text and "<desc>© contributeurs OpenStreetMap</desc>" in text
    assert "Ma boucle" in text
    assert "<time>" not in text
    eles = re.findall(r"<ele>([^<]+)</ele>", text)
    assert [float(e) for e in eles] == [212.3, 213.1]


# -- contrôle --------------------------------------------------------------------


def test_square_loop_is_conforming():
    c = check(square(), SQUARE, loop_req(km=4))
    assert isinstance(c, Check)
    assert c.conforming and not c.rejected and c.issues == []
    assert c.reused_share == 0 and c.u_turns == 0 and c.forbidden == 0
    assert c.distance_km == pytest.approx(4.0, abs=0.05)
    assert c.d_plus_m == 0 and c.d_minus_m == 0


def test_out_and_back_rejected():
    c = check(square(), [(0, True), (1, True), (1, False), (0, False)], loop_req(km=4))
    assert c.rejected and c.u_turns == 1
    assert "Demi-tour sur le parcours" in c.issues


def test_start_trunk_up_to_500m_allowed():
    g, path = lollipop(400)
    c = check(g, path, loop_req(km=4.8))
    assert c.reused_share == 0
    assert c.u_turns == 0  # pas de demi-tour sur une sucette
    assert c.conforming and c.issues == []


def test_trunk_over_500m_counts():
    g, path = lollipop(800)
    c = check(g, path, loop_req(km=5.6))
    assert c.reused_share == pytest.approx(300 / 5600, rel=1e-3)
    assert not c.rejected and c.conforming


def test_reuse_beyond_trunk_counts_fully():
    # Sucette dont le carré est parcouru deux fois : tronc exempté, carré compté.
    g, _ = lollipop(400)
    c = check(g, [(4, True), *SQUARE, *SQUARE, (4, False)], loop_req(km=8.8))
    assert c.reused_share == pytest.approx(4000 / 8800, rel=1e-3)
    assert c.rejected and c.issues == ["45 % du parcours repris"]


def test_reuse_max_can_be_raised():
    g, path = lollipop(2000)  # 1 500 m repris au-delà du tronc, sur 8 000
    assert check(g, path, loop_req(km=8)).rejected
    c = check(g, path, loop_req(km=8), reuse_max=0.25)
    assert c.conforming and c.reused_share == pytest.approx(1500 / 8000, rel=1e-3)


def test_reuse_share_issue_string():
    # Carré parcouru deux fois : 4 / 8 km repris, sans tronc (le dernier pas n'est pas
    # le premier à rebours) ni demi-tour.
    g = square()
    c = check(g, [*SQUARE, *SQUARE], loop_req(km=8))
    assert c.reused_share == pytest.approx(0.5, rel=1e-3)
    assert c.u_turns == 0 and c.forbidden == 0
    assert c.rejected and c.issues == ["50 % du parcours repris"]


def test_dead_end_u_turn_allowed():
    spur = way(5, [2, 20], [(1000, 0), (1200, 0)])
    g = build_graph(rect_osm(1000, 1000, extra=[spur]), FlatGrid(200))
    path = [(0, True), (4, True), (4, False), (1, True), (2, True), (3, True)]
    c = check(g, path, loop_req(km=4.4))
    assert c.u_turns == 0
    assert c.reused_share == pytest.approx(200 / 4400, rel=1e-3)
    assert not c.rejected and c.conforming


def _spur_square(second: bool = False):
    """Carré de 1 km ; sentier 2 → 20 (200 m, arête 4) prolongé par 20 → 21 (arête 5),
    donc 20 n'est pas un cul-de-sac ; avec `second`, même branche 3 → 30 → 31 (arêtes 6, 7)."""
    extra = [
        way(5, [2, 20], [(1000, 0), (1200, 0)]),
        way(6, [20, 21], [(1200, 0), (1400, 0)]),
    ]
    if second:
        extra += [
            way(7, [3, 30], [(1000, 1000), (1200, 1000)]),
            way(8, [30, 31], [(1200, 1000), (1400, 1000)]),
        ]
    return build_graph(rect_osm(1000, 1000, extra=extra), FlatGrid(200))


def test_u_turn_accepted_only_at_objective_node():
    g = _spur_square()
    out_and_back = [(0, True), (4, True), (4, False), (1, True), (2, True), (3, True)]
    c_ok = check(g, out_and_back, loop_req(km=4.4), objective_node=20)
    c_ko = check(g, out_and_back, loop_req(km=4.4))
    assert not c_ok.rejected and c_ok.conforming and c_ok.u_turns == 0
    # L'aller-retour reste compté dans la part reprise.
    assert c_ok.reused_share == pytest.approx(200 / 4400, rel=1e-3)
    assert c_ko.rejected and c_ko.u_turns == 1 and "Demi-tour sur le parcours" in c_ko.issues


def test_other_u_turn_still_rejected_with_objective_node():
    g = _spur_square(second=True)
    path = [(0, True), (4, True), (4, False), (1, True), (6, True), (6, False), (2, True),
            (3, True)]  # fmt: skip
    c = check(g, path, loop_req(km=4.8), objective_node=20)
    assert c.reused_share < 0.10  # rejet dû au seul demi-tour en 30
    assert c.rejected and c.u_turns == 1


def test_distance_out_of_tolerance_flagged():
    g = build_graph(rect_osm(1160, 1000), FlatGrid(200))  # 4,32 km : +8 %
    c = check(g, SQUARE, loop_req(km=4))
    assert not c.conforming and not c.rejected
    assert c.issues == ["Distance 4,3 km pour 4 km demandés (+8 %)"]


def test_distance_exactly_at_5_percent_is_conforming():
    g = build_graph(rect_osm(1100, 1000), FlatGrid(200))  # 4,20 km : +5 % pile
    c = check(g, SQUARE, loop_req(km=4))
    assert c.distance_km == 4.2 and c.conforming and c.issues == []
    g = build_graph(rect_osm(1105, 1000), FlatGrid(200))  # 4,21 km
    c = check(g, SQUARE, loop_req(km=4))
    assert c.distance_km == 4.21 and not c.conforming
    assert c.issues == ["Distance 4,2 km pour 4 km demandés (+5 %)"]


def test_d_plus_exactly_at_bands_is_conforming():
    g, path = _ramp_loop(0.125)  # 125 m
    assert check(g, path, loop_req(km=3, d_plus=95)).conforming  # +30 m pile
    g, path = _ramp_loop(0.5)  # 500 m ; 500 / 1,15 n'est pas entier : bornes voisines
    assert check(g, path, loop_req(km=3, d_plus=435)).conforming  # +14,9 %
    assert not check(g, path, loop_req(km=3, d_plus=434)).conforming  # +15,2 %


def test_distance_issue_formats_decimal_request_and_negative_gap():
    c = check(square(), SQUARE, loop_req(km=4.5))  # 4 km pour 4,5 : −11 %
    assert c.issues == ["Distance 4,0 km pour 4,5 km demandés (-11 %)"]


def _ramp_loop(slope: float):
    """Rectangle 1000 × 500 m, altitude = slope × x ; départ au nœud 4 (ouest, alt 0)."""
    g = build_graph(rect_osm(1000, 500), RampGrid(slope))
    return g, [(3, True), (0, True), (1, True), (2, True)]


def test_small_target_uses_30m_band():
    g, path = _ramp_loop(0.125)
    ok = check(g, path, loop_req(km=3, d_plus=100))
    assert ok.d_plus_m == 125
    # Le lissage d'analyze_gpx rogne la descente qui finit sur le dernier point.
    assert ok.d_minus_m == pytest.approx(125, abs=5)
    assert ok.conforming and ok.issues == []
    ko = check(g, path, loop_req(km=3, d_plus=90))
    assert not ko.conforming and not ko.rejected
    assert ko.issues == ["D+ 125 m pour 90 m demandés (+39 %)"]


def test_large_target_uses_15_percent_band():
    g, path = _ramp_loop(0.5)
    assert check(g, path, loop_req(km=3, d_plus=440)).conforming  # +13,6 %
    ko = check(g, path, loop_req(km=3, d_plus=430))  # +16,3 %
    assert not ko.conforming
    assert ko.issues == ["D+ 500 m pour 430 m demandés (+16 %)"]


def test_flat_mode_ignores_d_plus():
    g, path = _ramp_loop(0.5)
    assert check(g, path, loop_req(km=3)).conforming


def test_car_free_share():
    g = square(side_tags=[None, None, ROAD, ROAD])
    c = check(g, SQUARE, loop_req(km=4))
    assert c.car_free_share == pytest.approx(0.5, rel=1e-3)


def test_forest_share_is_length_weighted():
    g = square()
    g.edge(0).forest_share = 1.0
    g.edge(1).forest_share = 0.5
    c = check(g, SQUARE, loop_req(km=4))
    assert c.forest_share == pytest.approx(1.5 / 4, rel=1e-3)


def test_check_reports_appeal_water_park_shares():
    g = square()
    g.edge(0).water_share = 1.0
    g.edge(1).park_share = 0.5
    g.edge(2).hiking = True
    g.edge(3).forest_share = 1.0
    c = check(g, SQUARE, loop_req(km=4))
    assert c.water_share == pytest.approx(0.25, rel=1e-3)
    assert c.park_share == pytest.approx(0.125, rel=1e-3)
    # attrait : eau 1, parc 0,5, randonnée 0,7, forêt 0,6 (moyenne pondérée par la longueur)
    assert c.appeal_share == pytest.approx((1 + 0.5 + 0.7 + 0.6) / 4, rel=1e-3)


def test_check_reports_zigzags_and_defaults_for_search_fields():
    c = check(square(), SQUARE, loop_req(km=4))
    assert c.zigzags_per_km == 0.0  # les coins du carré sont de degré 2
    assert c.objective is None and c.pois == []


def test_forbidden_edge_rejects():
    g = square()
    g.edge(2).cls = None
    c = check(g, SQUARE, loop_req(km=4))
    assert c.forbidden == 1 and c.rejected


def test_discontinuous_path_is_rejected():
    g = square()
    c = check(g, [(0, True), (2, True), (3, True)], loop_req(km=3))  # saut 2 → 3
    assert c.forbidden == 1 and c.rejected
    assert c.issues[-1] == "Parcours discontinu"


def test_loop_that_does_not_close_is_rejected():
    g = square()
    c = check(g, [(0, True), (1, True), (2, True)], loop_req(km=3))
    assert c.forbidden == 1 and c.rejected and "Parcours discontinu" in c.issues
    # Le même chemin est continu pour un A→B.
    assert check(g, [(0, True), (1, True), (2, True)], a_to_b_req()).forbidden == 0


def test_loop_entirely_trunk_to_dead_end():
    osm = OsmData(
        [way(1, [1, 2], [(0, 0), (400, 0)]), way(2, [2, 3], [(400, 0), (800, 0)])], []
    )
    g = build_graph(osm, FlatGrid(200))
    c = check(g, [(0, True), (1, True), (1, False), (0, False)], loop_req(km=3))
    assert c.u_turns == 0  # demi-tour au cul-de-sac (nœud 3, degré 1)
    assert c.reused_share == pytest.approx(300 / 1600, rel=1e-3)
    assert c.rejected and "19 % du parcours repris" in c.issues


def test_edge_used_three_times_counts_twice():
    g = square()
    # A→B (arrivée au nœud 2, pas de tronc) : côté sud 2 × 1 km repris, trois autres
    # côtés 1 km chacun.
    c = check(g, [*SQUARE, *SQUARE, (0, True)], a_to_b_req())
    assert c.forbidden == 0
    assert c.reused_share == pytest.approx(5000 / 9000, rel=1e-3)


def test_a_to_b_ignores_distance_and_rejects_any_reuse():
    g = square()
    ok = check(g, [(0, True), (1, True)], a_to_b_req())
    assert ok.conforming and ok.issues == []
    ko = check(g, [*SQUARE, (0, True)], a_to_b_req())
    assert ko.rejected and ko.issues == ["Tronçon emprunté deux fois"]


def test_a_to_b_has_no_start_trunk():
    g, path = lollipop(400)
    c = check(g, path, a_to_b_req())
    assert c.reused_share > 0 and c.rejected


# -- proposition -------------------------------------------------------------------


def test_to_proposal_simplifies_geometry_and_builds_profile():
    g, path = _ramp_loop(0.125)
    c = check(g, path, loop_req(km=3, d_plus=100))
    prop, gpx_text = to_proposal(g, path, c, "p1", "loop")
    assert prop.id == "p1"
    assert prop.distance_km == c.distance_km and prop.d_plus_m == 125
    assert prop.conforming and prop.issues == []
    assert len(prop.geometry) == 5  # les quatre coins + retour au départ
    assert xy(*prop.geometry[1]) == pytest.approx((0, 0), abs=0.5)
    assert prop.profile and prop.profile[0].km == 0
    assert max(p.ele_m for p in prop.profile) == pytest.approx(125, abs=0.5)
    assert analyze_gpx(gpx_text.encode()).d_plus_m == 125


def test_gpx_track_named_after_the_check():
    g, path = _ramp_loop(0.125)
    c = check(g, path, loop_req(km=3, d_plus=100))
    _, gpx_text = to_proposal(g, path, c, "p1", "loop")
    assert f"<name>Boucle {c.distance_km:.1f} km · D+ 125 m</name>".replace(".", ",") in gpx_text
    _, gpx_ab = to_proposal(g, path, c, "p1", "a_to_b")
    assert "<name>Trajet A→B " in gpx_ab


def test_route_name_and_filename():
    assert route_name("loop", 12.34, 240) == "Boucle 12,3 km · D+ 240 m"
    assert route_name("a_to_b", 8.36, 120) == "Trajet A→B 8,4 km · D+ 120 m"
    assert gpx_filename("loop", 12.34, 240) == "boucle-12-3km-dplus-240m.gpx"
    assert gpx_filename("a_to_b", 8.36, 120) == "trajet-8-4km-dplus-120m.gpx"
    assert gpx_filename("loop", 5.0, 0) == "boucle-5-0km-dplus-0m.gpx"


def test_route_name_with_objective():
    assert (
        route_name("loop", 12.34, 85, "Château de Fléville")
        == "Boucle · Château de Fléville · 12,3 km"
    )


def _route_poi(name="Tour <A> & co", **kw) -> RoutePoi:
    base = dict(
        name=name, category="tower", label="Tour d'observation",
        lat=45.0001, lon=5.0001, km=1.2, objective=True,
    )
    return RoutePoi(**{**base, **kw})


def test_long_poi_name_is_truncated_and_gpx_valid():
    long_name = "Abbaye " + "très " * 20 + "<ancienne> & co"
    name = route_name("loop", 12.3, 85, long_name)
    assert len(name) <= NAME_MAX and name.endswith(" · 12,3 km")
    assert name.startswith("Boucle · Abbaye très ") and "…" in name
    pts = [(*pt(0, 0), 100.0), (*pt(100, 0), 101.0), (*pt(200, 50), 102.0)]
    text = to_gpx(pts, name, [_route_poi(long_name)])
    assert analyze_gpx(text.encode()).distance_km == analyze_gpx(to_gpx(pts, name).encode()).distance_km


def test_gpx_waypoints_do_not_change_distance_or_d_plus():
    pts = [(*pt(0, 0), 100.0), (*pt(300, 0), 130.0), (*pt(600, 100), 150.0), (*pt(900, 0), 140.0)]
    wpts = [_route_poi("Tour & Cie"), _route_poi("Belvédère", category="viewpoint", label="Belvédère", objective=False)]
    with_w = analyze_gpx(to_gpx(pts, "x", wpts).encode())
    without = analyze_gpx(to_gpx(pts, "x").encode())
    assert (with_w.distance_km, with_w.d_plus_m) == (without.distance_km, without.d_plus_m)
    text = to_gpx(pts, "x", wpts)
    assert text.count("<wpt") == 2
    assert text.index("<wpt") < text.index("<trk")
    assert "Tour &amp; Cie" in text and "<type>Tour d'observation</type>" in text


def test_no_waypoint_without_pois():
    assert "<wpt" not in to_gpx([(*pt(0, 0), 1.0), (*pt(10, 0), 1.0)], "x")


# -- sens interdits et cible de D+ en A→B ----------------------------------------------


def test_oneway_edge_travelled_backwards_is_forbidden():
    g = build_graph(
        rect_osm(1000, 1000, side_tags=[{"highway": "path", "oneway:foot": "yes"}, None, None, None]),
        FlatGrid(200),
    )
    assert g.edge(0).oneway
    ok = check(g, SQUARE, loop_req(km=4))
    assert ok.forbidden == 0 and ok.conforming
    reverse = [(3, False), (2, False), (1, False), (0, False)]
    ko = check(g, reverse, loop_req(km=4))
    assert ko.forbidden == 1 and ko.rejected
    assert "Tronçon non autorisé sur le parcours" in ko.issues


def test_a_to_b_ignores_d_plus_target():
    g, path = _ramp_loop(0.5)  # 500 m de D+
    c = check(g, path[:2], a_to_b_req(d_plus=50))
    assert c.d_plus_m > 80
    assert c.conforming and c.issues == []


def test_proposal_carries_repeated_climbs():
    c = check(square(), SQUARE, loop_req(km=4))
    p, _ = to_proposal(square(), SQUARE, c, "p1", "loop")
    assert p.repeated_climbs == []
    c.repeated_climbs = [("Chemin d'Abron", 2)]
    p, _ = to_proposal(square(), SQUARE, c, "p1", "loop")
    assert p.repeated_climbs == [RepeatedClimb(name="Chemin d'Abron", times=2)]


def test_proposal_default_name_is_the_track_name():
    g, path = _ramp_loop(0.125)
    c = check(g, path, loop_req(km=3, d_plus=100))
    prop, gpx_text = to_proposal(g, path, c, "p1", "loop")
    assert prop.name == f"Boucle {c.distance_km:.1f} km · D+ 125 m".replace(".", ",")
    assert f"<name>{prop.name}</name>" in gpx_text
