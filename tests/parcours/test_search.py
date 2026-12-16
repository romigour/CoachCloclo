import time
from itertools import combinations
from random import Random

import pytest

from coach.parcours.appeal import NO_APPEAL_MALUS, node_scores
from coach.parcours.graph import build_graph
from coach.parcours.models import ElevationGoal, LatLon, RouteRequest, TerrainPrefs
from coach.parcours import search
from coach.parcours.osm import PROFILES, OsmData
from coach.parcours.objectives import objective_candidates
from coach.parcours.search import (
    SEARCH_BUDGET_S,
    SPUR_MAX_M,
    CostParams,
    _good_node,
    _nearest_node,
    astar,
    edge_cost,
    cut_lollipops,
    overlap,
    rank,
    search_a_to_b,
    search_loops,
    spur_length,
)
from coach.parcours.trace import Check
from coach.parcours.zone import JobCancelled
from tests.parcours.factories import (
    FlatGrid,
    HillGrid,
    RampGrid,
    grid_node,
    grid_osm,
    make_poi,
    mixed_grid_osm,
    pt,
    rect_osm,
    shortcut_osm,
    straight_osm,
    way,
)

CENTER = grid_node(10, 10)
APPEAL = 1 + NO_APPEAL_MALUS  # facteur d'attrait d'un tronçon sans attrait


def never() -> bool:
    return False


def params(car_free: bool = True, **kw) -> CostParams:
    base = dict(
        profile=PROFILES["car_free" if car_free else "soft"],
        forest=False,
        relief_mode="neutral",
        k=0.0,
        used={},
    )
    base.update(kw)
    return CostParams(**base)


def loop_req(
    km: float, d_plus: int | None = None, mode: str | None = None, count: int = 5
) -> RouteRequest:
    if d_plus is not None:
        elevation = ElevationGoal(mode="target", d_plus_m=d_plus)
    else:
        elevation = ElevationGoal(mode=mode or "flat")
    return RouteRequest(
        kind="loop",
        start=LatLon(lat=45.0, lon=5.0),
        distance_km=km,
        elevation=elevation,
        count=count,
    )


def a_to_b_req(car_free: bool = True) -> RouteRequest:
    return RouteRequest(
        kind="a_to_b",
        start=LatLon(lat=45.0, lon=5.0),
        end=LatLon(lat=45.01, lon=5.0),
        terrain=TerrainPrefs(car_free=car_free),
    )


def grid(n: int = 20, step: float = 200, elevation=None):
    return build_graph(grid_osm(n, step), elevation or FlatGrid(200))


def hilly_grid():
    return build_graph(grid_osm(20, 200), HillGrid(amplitude=40, wavelength_m=1600))


def tiny_grid(total_km: float = 3):
    # Grille 3 × 3 : 12 côtés ; pas = total / 12.
    return build_graph(grid_osm(3, total_km * 1000 / 12), FlatGrid(200))


def mk_check(**kw) -> Check:
    base = dict(
        distance_km=6.0,
        d_plus_m=100,
        d_minus_m=100,
        reused_share=0.0,
        car_free_share=1.0,
        forest_share=0.0,
        u_turns=0,
        forbidden=0,
        conforming=True,
        rejected=False,
        issues=[],
    )
    base.update(kw)
    return Check(**base)


# -- coût ------------------------------------------------------------------------


def test_edge_cost_formula():
    g = build_graph(straight_osm(1000, {"highway": "residential"}), RampGrid(0.05))
    # 1 km à 5 % : 50 m de montée vers l'est.
    assert edge_cost(g, 0, True, params()) == pytest.approx(1000 * 2.5 * APPEAL)
    p = params(relief_mode="climb", k=6.0)
    assert edge_cost(g, 0, True, p) == pytest.approx(1000 * 2.5 * APPEAL * (1 - 6 * 0.05), rel=1e-3)
    assert edge_cost(g, 0, False, p) == pytest.approx(1000 * 2.5 * APPEAL)  # descente
    p = params(relief_mode="climb", k=100.0)
    assert edge_cost(g, 0, True, p) == pytest.approx(1000 * 2.5 * APPEAL * 0.3)
    p = params(relief_mode="flat", k=12.0)
    assert edge_cost(g, 0, True, p) == pytest.approx(1000 * 2.5 * APPEAL * (1 + 12 * 0.05), rel=1e-3)
    p = params(forest=True, used={0: 4.0})
    assert edge_cost(g, 0, True, p) == pytest.approx(1000 * 2.5 * APPEAL * 1.5 * 5)


def test_riverside_trail_beats_equal_plain_trail():
    # Deux sentiers A → B de même longueur : celui du haut est longé par une rivière.
    osm = OsmData(
        [
            way(1, [1, 3, 2], [(0, 0), (500, 100), (1000, 0)]),
            way(2, [1, 4, 2], [(0, 0), (500, -100), (1000, 0)]),
        ],
        [],
        water_lines=[[pt(-100, 120), pt(1100, 120)]],
    )
    g = build_graph(osm, FlatGrid(0))
    path = astar(g, 1, 2, params())
    assert path and {g.edges[e].way_id for e, _ in path} == {1}


# -- A* --------------------------------------------------------------------------


def test_astar_prefers_trails_over_road():
    g = build_graph(shortcut_osm(1.2, {"highway": "residential"}), FlatGrid(200))
    path = astar(g, 1, 2, params(car_free=True))
    assert path and all(g.edges[e].cls == "car_free" for e, _ in path)


def test_soft_profile_takes_short_road_but_not_major_road():
    g = build_graph(shortcut_osm(1.5, {"highway": "residential"}), FlatGrid(200))
    assert [g.edges[e].cls for e, _ in astar(g, 1, 2, params(car_free=False))] == [
        "small_road"
    ]
    assert all(g.edges[e].cls == "car_free" for e, _ in astar(g, 1, 2, params()))
    g = build_graph(shortcut_osm(1.5, {"highway": "primary"}), FlatGrid(200))
    assert all(
        g.edges[e].cls == "car_free" for e, _ in astar(g, 1, 2, params(car_free=False))
    )


def test_astar_is_optimal_on_grid_and_continuous():
    g = grid()
    path = astar(g, grid_node(0, 0), grid_node(5, 7), params())
    assert sum(g.edges[e].length_m for e, _ in path) == pytest.approx(12 * 200, rel=1e-3)
    nodes = [g.edges[e].u if f else g.edges[e].v for e, f in path]
    assert nodes[0] == grid_node(0, 0)
    last_e, last_f = path[-1]
    assert (g.edges[last_e].v if last_f else g.edges[last_e].u) == grid_node(5, 7)


def test_astar_unreachable_returns_none():
    g = build_graph(grid_osm(3, 200), FlatGrid(200))
    other = build_graph(straight_osm(100), FlatGrid(200))
    for e in other.edges:  # île isolée ajoutée telle quelle
        e.id = len(g.edges)
        e.u, e.v = 1, 2
        g.add_edge(e)
    assert astar(g, grid_node(0, 0, 3), 2, params()) is None


# -- boucles ---------------------------------------------------------------------


def test_loop_hits_distance_and_has_no_reuse():
    res = search_loops(
        grid(), CENTER, loop_req(km=6), time.monotonic() + 5, never, Random(1)
    )
    assert 3 <= len(res) <= 5
    for _, c in res:
        assert c.conforming and c.reused_share <= 0.10 and c.u_turns == 0
        assert c.distance_km == pytest.approx(6, rel=0.05)


def test_loops_are_diverse():
    g = grid()
    res = search_loops(g, CENTER, loop_req(km=6), time.monotonic() + 5, never, Random(2))
    assert len(res) >= 3
    for (a, _), (b, _) in combinations(res, 2):
        assert overlap(g, a, b) <= 0.5


def test_loop_search_is_deterministic():
    runs = [
        [p for p, _ in search_loops(grid(), CENTER, loop_req(km=6), time.monotonic() + 5,
                                    never, Random(7))]
        for _ in range(2)
    ]
    assert runs[0] == runs[1]


def test_target_d_plus_on_hilly_grid():
    res = search_loops(
        hilly_grid(),
        CENTER,
        loop_req(km=6, d_plus=150),
        time.monotonic() + 8,
        never,
        Random(1),
    )
    assert any(c.conforming for _, c in res)
    assert all(abs(c.d_plus_m - 150) <= 30 for _, c in res if c.conforming)


def test_flat_and_max_steer_d_plus_on_hilly_grid():
    g = hilly_grid()
    flat = search_loops(g, CENTER, loop_req(km=6, mode="flat", count=3),
                        time.monotonic() + 5, never, Random(3))
    g = hilly_grid()
    climb = search_loops(g, CENTER, loop_req(km=6, mode="max", count=3),
                         time.monotonic() + 5, never, Random(3))
    assert flat and climb
    assert max(c.d_plus_m for _, c in flat) < min(c.d_plus_m for _, c in climb)


def test_flat_ranks_lowest_d_plus_first():
    a = ([(0, True)], mk_check(d_plus_m=80, car_free_share=0.5))
    b = ([(1, True)], mk_check(d_plus_m=20))
    c = ([(2, True)], mk_check(d_plus_m=20, car_free_share=0.2))
    d = ([(3, True)], mk_check(d_plus_m=5, conforming=False, issues=["x"]))
    e = ([(4, True)], mk_check(d_plus_m=0, rejected=True, conforming=False))
    assert rank([a, b, c, d, e], loop_req(6)) == [b, c, a, d]
    assert rank([a, b, c, d, e], loop_req(6, mode="max")) == [a, b, c, d]


def test_target_conforming_ranked_by_interest():
    # Les deux sont conformes : l'écart à la cible ne compte plus, l'intérêt décide.
    near = ([(0, True)], mk_check(d_plus_m=150, appeal_share=0.1, car_free_share=0.0))
    far = ([(1, True)], mk_check(d_plus_m=170, appeal_share=0.9, car_free_share=0.0))
    assert rank([near, far], loop_req(6, d_plus=150)) == [far, near]


def test_target_out_of_tolerance_ranked_by_relative_gap():
    near = ([(0, True)], mk_check(distance_km=6.1, d_plus_m=150, conforming=False,
                                  issues=["x"]))
    far = ([(1, True)], mk_check(distance_km=5.8, d_plus_m=170, conforming=False,
                                 issues=["x"], appeal_share=1.0))
    ok = ([(2, True)], mk_check(d_plus_m=300))
    assert rank([far, near, ok], loop_req(6, d_plus=150)) == [ok, near, far]


def test_flat_band_then_interest():
    # D+ 20 / 25 m dans le même palier (10 m) : l'intérêt départage ; 60 m passe après.
    a = ([(0, True)], mk_check(d_plus_m=20, appeal_share=0.2, car_free_share=0.0))
    b = ([(1, True)], mk_check(d_plus_m=25, appeal_share=0.9, car_free_share=0.0))
    c = ([(2, True)], mk_check(d_plus_m=60, appeal_share=1.0, car_free_share=0.0))
    assert rank([c, a, b], loop_req(6)) == [b, a, c]


def test_max_band_then_interest():
    a = ([(0, True)], mk_check(d_plus_m=300, appeal_share=0.2, car_free_share=0.0))
    b = ([(1, True)], mk_check(d_plus_m=295, appeal_share=0.9, car_free_share=0.0))
    c = ([(2, True)], mk_check(d_plus_m=100, appeal_share=1.0, car_free_share=0.0))
    assert rank([c, a, b], loop_req(6, mode="max")) == [b, a, c]


def test_band_reference_is_best_conforming():
    # Le D+ très bas d'un non conforme ne sert pas de référence aux conformes.
    low = ([(0, True)], mk_check(d_plus_m=0, conforming=False, issues=["x"]))
    a = ([(1, True)], mk_check(d_plus_m=200, appeal_share=0.1, car_free_share=0.0))
    b = ([(2, True)], mk_check(d_plus_m=205, appeal_share=0.9, car_free_share=0.0))
    assert rank([low, a, b], loop_req(6)) == [b, a, low]


def test_a_to_b_ranked_by_interest():
    # Même D+ : la variante la plus attrayante d'abord.
    plain = ([(0, True)], mk_check(d_plus_m=50, appeal_share=0.1, car_free_share=0.0))
    nice = ([(1, True)], mk_check(d_plus_m=50, appeal_share=0.8, car_free_share=0.0))
    assert rank([plain, nice], a_to_b_req()) == [nice, plain]


def test_loop_search_returns_best_interest_among_pool():
    # Rivière à 420 m à l'est du départ : count = 1, la boucle rendue la longe.
    osm = grid_osm(20, 200)
    osm.water_lines = [[pt(2420, -100), pt(2420, 4100)]]
    g = build_graph(osm, FlatGrid(200))
    res = search_loops(g, CENTER, loop_req(km=6, count=1), time.monotonic() + 5,
                       never, Random(1))
    assert len(res) == 1
    assert res[0][1].water_share > 0


def test_loop_no_conforming_returns_flagged_best():
    res = search_loops(
        tiny_grid(total_km=3),
        grid_node(1, 1, 3),
        loop_req(km=20),
        time.monotonic() + 5,
        never,
        Random(1),
    )
    assert len(res) == 1
    _, c = res[0]
    assert not c.conforming and not c.rejected and c.issues


def test_cancelled_returns_early():
    with pytest.raises(JobCancelled):
        search_loops(grid(), CENTER, loop_req(km=6), time.monotonic() + 5,
                     lambda: True, Random(1))


class _TickClock:
    """Horloge déterministe : chaque lecture avance de `tick` secondes."""

    def __init__(self, tick: float):
        self.t = 0.0
        self.tick = tick
        self.reads = 0

    def monotonic(self) -> float:
        self.t += self.tick
        self.reads += 1
        return self.t


def test_deadline_is_respected(monkeypatch):
    clock = _TickClock(0.01)
    monkeypatch.setattr(search, "time", clock)
    deadline = 0.3  # dépassée à la 30e lecture de l'horloge
    search_loops(grid(), CENTER, loop_req(km=6, d_plus=150), deadline, never, Random(1))
    # La recherche s'arrête dès qu'elle constate l'échéance : peu de lectures au-delà.
    assert clock.reads >= 30
    assert clock.reads - 30 <= 5


def test_six_km_loop_well_within_budget():
    t0 = time.monotonic()
    res = search_loops(grid(), CENTER, loop_req(km=6), t0 + SEARCH_BUDGET_S, never,
                       Random(4))
    assert res and time.monotonic() - t0 < SEARCH_BUDGET_S / 2


# -- A→B -------------------------------------------------------------------------


def test_a_to_b_variants_limited_to_3_and_distinct():
    g = grid()
    res = search_a_to_b(
        g, grid_node(2, 2), grid_node(15, 12), a_to_b_req(), time.monotonic() + 5
    )
    assert 2 <= len(res) <= 3
    for _, c in res:
        assert not c.rejected and c.reused_share == 0 and c.u_turns == 0
    for (a, _), (b, _) in combinations(res, 2):
        assert overlap(g, a, b) <= 0.7
    first = sum(g.edges[e].length_m for e, _ in res[0][0])
    assert first == pytest.approx((13 + 10) * 200, rel=1e-3)


def test_a_to_b_single_corridor_gives_one_variant():
    g = build_graph(straight_osm(1000), FlatGrid(200))
    res = search_a_to_b(g, 1, 2, a_to_b_req(), time.monotonic() + 5)
    assert len(res) == 1


# -- préférence sans voiture à l'échelle de la boucle ------------------------------


def test_car_free_loops_prefer_trails_over_roads():
    shares = {}
    for car_free in (True, False):
        g = build_graph(mixed_grid_osm(20, 200, trail_detour=1.4), FlatGrid(200))
        req = loop_req(km=6).model_copy(update={"terrain": TerrainPrefs(car_free=car_free)})
        res = search_loops(g, CENTER, req, time.monotonic() + 5, never, Random(1))
        assert res
        if car_free:
            assert len(res) >= 3 and all(c.conforming for _, c in res)
        shares[car_free] = sum(c.car_free_share for _, c in res) / len(res)
    # L'intérêt classe aussi sur la part sans voiture : même sans préférence, les boucles
    # rendues en comptent davantage, d'où un écart moindre qu'avant le classement.
    assert shares[True] >= shares[False] + 0.1


# -- échéance et annulation pendant A* ---------------------------------------------


def _calls_true_from(n: int):
    calls = {"n": 0}

    def cancelled() -> bool:
        calls["n"] += 1
        return calls["n"] >= n

    return cancelled


def test_cancellation_is_polled_inside_astar(monkeypatch):
    monkeypatch.setattr(search, "ASTAR_POLL", 1)
    # Appels 1 à 3 : entrée, tour de directions, dichotomie ; le 4ᵉ est dans A*.
    with pytest.raises(JobCancelled) as exc:
        search_loops(grid(), CENTER, loop_req(km=6), time.monotonic() + 5,
                     _calls_true_from(4), Random(1))
    assert exc.traceback[-1].name == "_astar"


def test_a_to_b_cancellation_is_polled_inside_astar(monkeypatch):
    monkeypatch.setattr(search, "ASTAR_POLL", 1)
    with pytest.raises(JobCancelled) as exc:
        search_a_to_b(grid(), grid_node(2, 2), grid_node(15, 12), a_to_b_req(),
                      time.monotonic() + 5, _calls_true_from(2))
    assert exc.traceback[-1].name == "_astar"


def test_astar_gives_up_at_deadline(monkeypatch):
    monkeypatch.setattr(search, "ASTAR_POLL", 1)
    g = grid()
    p = params()
    costs = search._Costs(g)
    src, dst = grid_node(0, 0), grid_node(19, 19)
    assert search._astar(g, src, dst, p, costs, time.monotonic() - 1) is None
    assert search._astar(g, src, dst, p, costs, time.monotonic() + 5) is not None


# -- points de passage ---------------------------------------------------------------


def _aisle_graph():
    """Sentier 1 → 5 → 2 d'ouest en est ; allée de parking 5 → 6 de 200 m vers le nord."""
    return build_graph(
        OsmData(
            [
                way(1, [1, 5, 2], [(0, 0), (500, 0), (1000, 0)]),
                way(
                    2,
                    [5, 6],
                    [(500, 0), (500, 200)],
                    {"highway": "service", "service": "parking_aisle"},
                ),
            ],
            [],
        ),
        FlatGrid(200),
    )


def test_nearest_node_skips_parking_aisle():
    g = _aisle_graph()
    assert search._nearest_node(g, search._reachable(g, 1), pt(500, 200)) == 5


def test_nearest_node_none_when_only_parking_aisle():
    # 450 m au nord du sentier : seule l'allée (bout à 250 m) est à moins de 300 m.
    g = _aisle_graph()
    assert search._nearest_node(g, search._reachable(g, 1), pt(500, 450)) is None


def _trail_scene():
    """Route résidentielle 1 → 2 → 3 le long de y = 0 ; sentier 3 → 4 → 5 dont le nœud 4
    (sentier seul) est à 120 m au nord du nœud 2 (route seule)."""
    road = {"highway": "residential"}
    g = build_graph(
        OsmData(
            [
                way(1, [1, 2], [(0, 0), (300, 0)], road),
                way(2, [2, 3], [(300, 0), (1000, 0)], road),
                way(3, [3, 4], [(1000, 0), (300, 120)]),
                way(4, [4, 5], [(300, 120), (300, 600)]),
            ],
            [],
        ),
        FlatGrid(200),
    )
    return g, search._reachable(g, 1)


def test_good_node_prefers_trail_in_window_over_nearest_road(monkeypatch):
    monkeypatch.setattr(search, "WP_TOP_K", 1)
    g, reach = _trail_scene()
    assert _good_node(g, reach, pt(300, 0), 200, node_scores(g), True, Random(0)) == 4


def test_good_node_never_all_road_when_car_free_available():
    # Le nœud 2 est posé sur le point (distance nulle) mais n'a que des routes.
    g, reach = _trail_scene()
    s = node_scores(g)
    picks = {_good_node(g, reach, pt(300, 0), 200, s, True, Random(i)) for i in range(20)}
    assert picks <= {3, 4, 5}


def test_good_node_may_pick_road_when_not_car_free(monkeypatch):
    monkeypatch.setattr(search, "WP_TOP_K", 1)
    g, reach = _trail_scene()
    assert _good_node(g, reach, pt(300, 0), 200, node_scores(g), False, Random(0)) == 2


def test_good_node_falls_back_to_nearest_when_window_empty():
    g, reach = _trail_scene()
    p = pt(300, -250)  # à 250 m de la route : hors fenêtre de 150 m, dans les 300 m
    assert _nearest_node(g, reach, p) is not None
    assert _good_node(g, reach, p, 150, node_scores(g), True, Random(0)) == _nearest_node(
        g, reach, p
    )


def test_good_node_none_when_nothing_in_reach():
    g, reach = _trail_scene()
    assert _good_node(g, reach, pt(300, 5000), 150, node_scores(g), True, Random(0)) is None


def test_good_node_is_deterministic_with_seed():
    g, reach = _trail_scene()
    s = node_scores(g)
    a = [_good_node(g, reach, pt(300, 0), 400, s, True, Random(7)) for _ in range(3)]
    assert len(set(a)) == 1


def test_waypoints_touch_car_free_edges_on_mixed_grid():
    g = build_graph(mixed_grid_osm(20, 200, trail_detour=1.4), FlatGrid(200))
    ls = search._LoopSearch(
        g, CENTER, loop_req(km=6), time.monotonic() + 5, never, Random(1)
    )
    for bearing in range(0, 360, 30):
        node = ls._waypoint(float(bearing), ls.base_r)
        assert node is not None
        assert any(
            g.edges[eid].cls in ("car_free", "quasi_car_free", "steps")
            for eid, _ in g.adj[node]
        ), (bearing, node)


# -- raquettes ------------------------------------------------------------------------


def _pocket(base: int, at: int, x0: float, c: float) -> list:
    """Tige `at` → base (100 m vers l'est depuis x0) puis poche carrée de côté c."""
    a, b, d, e = base, base + 1, base + 2, base + 3
    x = x0 + 100
    return [
        way(base, [at, a], [(x0, 0), (x, 0)]),
        way(base + 1, [a, b], [(x, 0), (x + c, 0)]),
        way(base + 2, [b, d], [(x + c, 0), (x + c, c)]),
        way(base + 3, [d, e], [(x + c, c), (x, c)]),
        way(base + 4, [e, a], [(x, c), (x, 0)]),
    ]


def pocket_graph(c: float, second: bool = False):
    """Boucle de 4 km 1 → 2 → 3 → 4 ; poche (nœuds 20-23) accrochée au nœud 2,
    et, avec `second`, une autre (nœuds 30-33) accrochée au nœud 3 (vers le nord)."""
    extra = _pocket(20, 2, 1000, c)
    if second:
        extra += [
            way(30, [3, 30], [(1000, 1000), (1000, 1100)]),
            way(31, [30, 31], [(1000, 1100), (1000, 1100 + c)]),
            way(32, [31, 32], [(1000, 1100 + c), (1000 - c, 1100 + c)]),
            way(33, [32, 33], [(1000 - c, 1100 + c), (1000 - c, 1100)]),
            way(34, [33, 30], [(1000 - c, 1100), (1000, 1100)]),
        ]
    return build_graph(rect_osm(1000, 1000, extra=extra), FlatGrid(200))


def step(g, a: int, b: int):
    for e in g.edges:
        if (e.u, e.v) == (a, b):
            return (e.id, True)
        if (e.u, e.v) == (b, a):
            return (e.id, False)
    raise AssertionError(f"pas d'arête {a}-{b}")


def walk(g, nodes: list[int]):
    return [step(g, a, b) for a, b in zip(nodes, nodes[1:])]


OUTER = [1, 2, 3, 4, 1]
POCKET = [1, 2, 20, 21, 22, 23, 20, 2, 3, 4, 1]


def test_cut_lollipops_removes_pocket_and_stem():
    g = pocket_graph(100)
    assert cut_lollipops(g, walk(g, POCKET), 1) == walk(g, OUTER)


def test_cut_lollipops_keeps_forest_pocket():
    g = pocket_graph(100)
    for e, _ in walk(g, [20, 21, 22, 23, 20]):
        g.edges[e].forest_share = 1.0
    path = walk(g, POCKET)
    assert cut_lollipops(g, path, 1) == path


def test_cut_lollipops_keeps_long_pocket():
    g = pocket_graph(250)  # poche de 1000 m
    path = walk(g, POCKET)
    assert cut_lollipops(g, path, 1) == path


def test_cut_lollipops_keeps_whole_short_loop():
    g = build_graph(rect_osm(150, 150), FlatGrid(200))
    path = walk(g, OUTER)
    assert cut_lollipops(g, path, 1) == path


def test_cut_lollipops_keeps_stem_only_path():
    g = pocket_graph(100)
    path = walk(g, [2, 20, 21, 22, 23, 20, 2])
    assert cut_lollipops(g, path, 2) == path


def test_cut_lollipops_removes_two_pockets():
    g = pocket_graph(100, second=True)
    path = walk(g, [1, 2, 20, 21, 22, 23, 20, 2, 3, 30, 31, 32, 33, 30, 3, 4, 1])
    assert cut_lollipops(g, path, 1) == walk(g, OUTER)


def spur_graph():
    """Boucle de 4 km 1 → 2 → 3 → 4 ; sentier en cul-de-sac 2 → 40 (200 m vers l'est)."""
    spur = way(40, [2, 40], [(1000, 0), (1200, 0)])
    return build_graph(rect_osm(1000, 1000, extra=[spur]), FlatGrid(200))


def nodes_of(g, path, start: int) -> list[int]:
    return [start] + [g.edges[e].v if f else g.edges[e].u for e, f in path]


def test_cut_lollipops_keeps_spur_to_objective():
    g = spur_graph()
    path = walk(g, [1, 2, 40, 2, 3, 4, 1])
    assert cut_lollipops(g, path, 1) == walk(g, OUTER)  # sans objectif : retiré
    kept = cut_lollipops(g, path, 1, keep=40)
    assert kept == path and 40 in nodes_of(g, kept, 1)


def test_cut_lollipops_keeps_pocket_holding_objective():
    g = pocket_graph(100)
    path = walk(g, POCKET)
    assert cut_lollipops(g, path, 1, keep=22) == path
    # Objectif hors de la poche : elle est coupée comme avant.
    assert cut_lollipops(g, path, 1, keep=3) == walk(g, OUTER)


def test_spur_length_measures_one_way_out_and_back():
    g = pocket_graph(100)  # tige 2 → 20 et côté 20 → 21 : 100 m chacun
    path = walk(g, [1, 2, 20, 21, 20, 2, 3, 4, 1])
    assert spur_length(g, path, 21) == pytest.approx(200, rel=1e-3)
    assert spur_length(g, path, 20) == 0
    assert spur_length(g, walk(g, OUTER), 2) == 0


# -- boucles à objectif ----------------------------------------------------------------

BIG = 30
BIG_CENTER = grid_node(15, 15, BIG)  # (3000, 3000)
VIEW = make_poi("n1", "viewpoint", 4220, 4610)  # à 2 km au nord-est, près de (4200, 4600)


def big_grid(extra=()):
    osm = grid_osm(BIG, 200)
    osm.ways.extend(extra)
    return build_graph(osm, FlatGrid(200))


def dead_end(length_m: float, stub: bool = False):
    """Grille 30 × 30 et sentier en cul-de-sac (nœud 99) de `length_m` vers l'est depuis le
    bord (5800, 3000) ; belvédère au bout. `stub` : bout de sentier de 60 m au-delà
    (nœud 98), le nœud 99 n'est plus un cul-de-sac."""
    edge = grid_node(15, BIG - 1, BIG)
    end = 5800 + length_m
    ways = [way(9999, [edge, 99], [(5800, 3000), (end, 3000)])]
    if stub:
        ways.append(way(9998, [99, 98], [(end, 3000), (end, 3060)]))
    return big_grid(ways), make_poi("n99", "viewpoint", end, 3000)


def first_target(ls, pois):
    return objective_candidates(ls.g, ls.start, ls.reach, pois, ls.goal_m, ls.scores)[0]


def test_objective_loop_built_and_conforming():
    g = big_grid()
    out = search_loops(g, BIG_CENTER, loop_req(8), time.monotonic() + 30, never, Random(0),
                       pois=[VIEW])
    assert out[0][1].objective == VIEW and out[0][1].conforming
    assert VIEW.osm_id in [p.poi.osm_id for p in out[0][1].pois]
    assert [p.objective for p in out[0][1].pois if p.poi == VIEW] == [True]


def test_objective_at_dead_end_reached_with_short_spur():
    g, view = dead_end(200)
    out = search_loops(g, BIG_CENTER, loop_req(9), time.monotonic() + 30, never, Random(0),
                       pois=[view])
    path, c = out[0]
    assert c.objective == view and c.conforming and c.u_turns == 0
    assert 99 in nodes_of(g, path, BIG_CENTER)
    assert spur_length(g, path, 99) == pytest.approx(200, rel=1e-3)
    # Le seul aller-retour du chemin est celui qui mène à l'objectif.
    turns = [i for i, (a, b) in enumerate(zip(path, path[1:])) if a[0] == b[0] and a[1] != b[1]]
    assert len(turns) == 1 and nodes_of(g, path, BIG_CENTER)[turns[0] + 1] == 99


def test_u_turn_at_objective_off_dead_end_accepted():
    # Le nœud d'approche a deux tronçons : le demi-tour n'y est admis que parce que c'est
    # celui de l'objectif.
    g, view = dead_end(200, stub=True)
    assert g.degree(99) == 2
    out = search_loops(g, BIG_CENTER, loop_req(9), time.monotonic() + 30, never, Random(0),
                       pois=[view])
    path, c = out[0]
    assert c.objective == view and c.conforming and c.u_turns == 0
    assert spur_length(g, path, 99) == pytest.approx(200, rel=1e-3)


def test_spur_longer_than_300_m_drops_objective():
    g, view = dead_end(450)
    assert 450 > SPUR_MAX_M
    ls = search._LoopSearch(g, BIG_CENTER, loop_req(9), time.monotonic() + 30, never,
                            Random(0), pois=[view])
    target = first_target(ls, [view])
    assert target.node == 99
    assert ls.objective(target) is None
    out = search_loops(g, BIG_CENTER, loop_req(9), time.monotonic() + 30, never, Random(0),
                       pois=[view])
    assert out and all(c.objective is None for _, c in out)


def test_one_objective_per_proposal():
    g = big_grid()
    views = [
        make_poi("n10", "viewpoint", 3000, 5000),  # nord
        make_poi("n11", "viewpoint", 4732, 2000),  # sud-est
        make_poi("n12", "viewpoint", 1268, 2000),  # sud-ouest
    ]
    out = search_loops(g, BIG_CENTER, loop_req(8, count=3), time.monotonic() + 30, never,
                       Random(0), pois=views)
    assert len(out) == 3
    assert {c.objective.osm_id for _, c in out if c.objective} == {"n10", "n11", "n12"}


def tried_objectives(monkeypatch, pois, count: int, scores=None) -> list[str]:
    """Objectifs essayés par la phase 1 (aucune boucle construite), dans l'ordre."""
    tried: list[str] = []
    monkeypatch.setattr(search._LoopSearch, "objective",
                        lambda self, target: tried.append(target.poi.osm_id))
    ls = search._LoopSearch(big_grid(), BIG_CENTER, loop_req(8, count=count),
                            time.monotonic() + 30, never, Random(0), pois=pois)
    if scores is not None:
        ls.scores = scores
    ls._objectives([], [], pool=10)
    return tried


def test_objective_tries_vary_bearings(monkeypatch):
    # Quatre belvédères sans nom au nord-est, mieux notés, et un château nommé à l'opposé.
    offsets = [(2000, 1000), (2000, 200), (1200, 800), (2800, 1200)]
    views = [
        make_poi(f"v{i}", "viewpoint", 3000 + dx, 3000 + dy, name=None)
        for i, (dx, dy) in enumerate(offsets)
    ]
    castle = make_poi("castle", "castle", 1000, 2000, name="Château de Fléville")
    scores = {grid_node(i, j, BIG): 1.0 for i in range(BIG) for j in range(BIG) if j > 15}
    tried = tried_objectives(monkeypatch, [*views, castle], count=1, scores=scores)
    assert tried == ["v0", "castle"]


def test_objectives_at_same_approach_node_tried_once(monkeypatch):
    near = make_poi("n2", "castle", 4180, 4590, name="Château")  # même nœud que VIEW
    assert tried_objectives(monkeypatch, [VIEW, near], count=5) == ["n1"]


def test_no_pois_keeps_plain_behavior():
    g = grid()
    runs = [
        search_loops(g, CENTER, loop_req(km=6), time.monotonic() + 30, never, Random(5), **kw)
        for kw in ({}, {"pois": None}, {"pois": []})
    ]
    paths = [[p for p, _ in r] for r in runs]
    assert paths[0] and paths[0] == paths[1] == paths[2]
    assert all(c.objective is None and c.pois == [] for r in runs for _, c in r)


def test_car_free_guard_demotes_road_objective_loop():
    road = ([(0, True)], mk_check(car_free_share=0.5, objective=VIEW))
    plain = ([(1, True)], mk_check(car_free_share=0.9, appeal_share=0.9))
    req = loop_req(6)  # « Sans voiture » coché par défaut
    assert rank([road, plain], req) == [plain, road]
    soft = req.model_copy(update={"terrain": TerrainPrefs(car_free=False)})
    assert rank([road, plain], soft) == [road, plain]
    # Pile 10 points sous la meilleure sans objectif : la garde la laisse passer devant.
    near = ([(2, True)], mk_check(car_free_share=0.8, objective=VIEW))
    assert rank([plain, near], req) == [near, plain]


def test_car_free_guard_reference_is_best_conforming_plain_loop():
    # La boucle non conforme, entièrement sans voiture, ne sert pas de référence.
    road = ([(0, True)], mk_check(car_free_share=0.5, objective=VIEW))
    plain = ([(1, True)], mk_check(car_free_share=0.55, appeal_share=0.9))
    off = ([(2, True)], mk_check(car_free_share=1.0, conforming=False, issues=["x"]))
    assert rank([off, plain, road], loop_req(6)) == [road, plain, off]


def test_flat_band_beats_objective():
    plain = ([(0, True)], mk_check(d_plus_m=20, appeal_share=0.9))
    hilly = ([(1, True)], mk_check(d_plus_m=80, objective=VIEW))
    assert rank([hilly, plain], loop_req(6)) == [plain, hilly]
    # Même palier de D+ : l'objectif passe devant malgré une note d'intérêt moindre.
    level = ([(2, True)], mk_check(d_plus_m=25, objective=VIEW, car_free_share=0.9))
    assert rank([plain, level], loop_req(6)) == [level, plain]


# -- places des boucles à objectif (spec 6.6, « places ») ---------------------------


def objective_poi(i: int):
    return make_poi(f"n{50 + i}", "castle", 0, 0, name=f"Château {i}")


@pytest.mark.parametrize("req", [loop_req(6, d_plus=100), loop_req(6, mode="max")])
def test_repeated_climb_ranks_between_conforming_and_off_tolerance(req):
    twice = ([(0, True)], mk_check(repeated_climbs=[("X", 2)], appeal_share=0.9))
    plain = ([(1, True)], mk_check(appeal_share=0.1))
    off = ([(2, True)], mk_check(conforming=False, issues=["x"]))
    assert rank([twice, off, plain], req) == [plain, twice, off]


def test_repeated_climb_with_objective_is_not_ahead():
    twice = ([(0, True)], mk_check(repeated_climbs=[("X", 2)], objective=objective_poi(0)))
    plain = ([(1, True)], mk_check())
    req = loop_req(6, d_plus=100)
    assert rank([twice, plain], req) == [plain, twice]
    # Une seule place : elle va à la boucle sans montée refaite.
    one = loop_req(6, d_plus=100, count=1)
    assert search._select(rank([twice, plain], one), one) == [plain]


def test_objective_loops_take_places_but_stay_behind_flatter_ones():
    # Plat : sept boucles plates (D+ 20 à 26 m) et trois à objectif plus vallonnées.
    plains = [([(i, True)], mk_check(d_plus_m=20 + i)) for i in range(7)]
    hills = [([(10 + i, True)], mk_check(d_plus_m=120, objective=objective_poi(i)))
             for i in range(3)]
    out = search._select(rank([*hills, *plains], loop_req(6)), loop_req(6))
    assert out == [plains[0], plains[1], *hills]


def test_objective_places_capped_at_count():
    plains = [([(i, True)], mk_check(d_plus_m=20 + i)) for i in range(5)]
    hills = [([(10 + i, True)], mk_check(d_plus_m=120, objective=objective_poi(i)))
             for i in range(4)]
    req = loop_req(6, count=3)
    assert search._select(rank([*hills, *plains], req), req) == hills[:3]


def test_objective_loop_failing_car_free_guard_gets_no_place():
    plains = [([(i, True)], mk_check(d_plus_m=20 + i)) for i in range(6)]
    road = ([(10, True)], mk_check(d_plus_m=120, car_free_share=0.5, objective=VIEW))
    out = search._select(rank([road, *plains], loop_req(6)), loop_req(6))
    assert out == plains[:5]
    # Sans l'option « Sans voiture », la garde ne joue pas : la boucle a sa place.
    soft = loop_req(6).model_copy(update={"terrain": TerrainPrefs(car_free=False)})
    assert search._select(rank([road, *plains], soft), soft) == [*plains[:4], road]


def test_run_gives_places_to_hilly_objective_loops(monkeypatch):
    plains = iter([([(i, True)], mk_check(d_plus_m=20 + i)) for i in range(20)])
    hills = iter([([(100 + i, True)], mk_check(d_plus_m=120, objective=objective_poi(i)))
                  for i in range(3)])
    monkeypatch.setattr(search._LoopSearch, "objective", lambda self, t: next(hills, None))
    monkeypatch.setattr(search._LoopSearch, "direction", lambda self, th: next(plains, None))
    views = [
        make_poi("n10", "viewpoint", 3000, 5000),  # nord
        make_poi("n11", "viewpoint", 4732, 2000),  # sud-est
        make_poi("n12", "viewpoint", 1268, 2000),  # sud-ouest
    ]
    stats: dict = {}
    out = search_loops(big_grid(), BIG_CENTER, loop_req(8), time.monotonic() + 30, never,
                       Random(0), pois=views, stats=stats)
    assert stats["objective_targets"] == 3
    assert [c.d_plus_m for _, c in out] == [20, 21, 120, 120, 120]
    assert [c.objective is not None for _, c in out] == [False, False, True, True, True]


def test_stats_count_no_target_without_pois():
    stats: dict = {}
    search_loops(grid(), CENTER, loop_req(km=6), time.monotonic() + 30, never, Random(5),
                 stats=stats)
    assert stats["objective_targets"] == 0


def test_objective_lost_in_cleanup_becomes_plain_loop(monkeypatch):
    real = search.cut_lollipops

    def ignore_keep(graph, path, start, keep=None):  # coupe l'aller-retour vers l'objectif
        return real(graph, path, start)

    monkeypatch.setattr(search, "cut_lollipops", ignore_keep)
    g, view = dead_end(200)
    ls = search._LoopSearch(g, BIG_CENTER, loop_req(9), time.monotonic() + 30, never,
                            Random(0), pois=[view])
    cand = ls.objective(first_target(ls, [view]))
    assert cand is not None
    path, c = cand
    assert 99 not in nodes_of(g, path, BIG_CENTER)
    assert c.objective is None and not c.rejected
