"""Recherche de boucles par le relief : ordre des étapes et recours."""

import time
from random import Random

import pytest

from coach.parcours import relief
from coach.parcours.chain import ChainResult
from coach.parcours.geo import Sector
from coach.parcours.models import JobCancelled
from coach.parcours.relief import find_loops
from coach.parcours.search import keeps_side, overlap, search_loops, visits_all
from coach.parcours.via import Vias, find_vias
from tests.parcours.factories import grid_node
from tests.parcours.helpers import (
    BIG_CENTER,
    CENTER,
    VIEW,
    big_grid,
    climb_along,
    hills,
    loop_req,
    mk_check,
    never,
    one_hill,
    tiny_grid,
)


def find(g, start, req, seconds: float = 12, **kw):
    return find_loops(g, start, req, time.monotonic() + seconds, never, Random(1), **kw)


# -- ordre des étapes --------------------------------------------------------------


def fakes(n: int, first: int = 0, **kw):
    """`n` boucles factices, chacune faite d'un tronçon différent de la grille."""
    return [([(first + i, True)], mk_check(**kw)) for i in range(n)]


class Steps:
    """Étapes remplacées par des doublures qui notent leur appel."""

    def __init__(
        self, monkeypatch, chain=0, circle=0, again=0, near=0, circle_off=0, tours=0, tours_off=0
    ):
        self.calls: list[str] = []
        self.deadlines: dict[str, float] = {}
        self.kept: list = []

        def network(graph, start, req, deadline, *a, **k):
            self.network = k
            self.calls.append("network")
            self.deadlines["network"] = deadline

        def chain_loops(graph, net, req, targets, pois, rng, deadline, *a, kept=(), redo=False, **k):
            self.calls.append("chain")
            self.deadlines.setdefault("chain", deadline)
            self.targets, self.pois = targets, pois
            if redo:
                self.kept = list(kept)
                return ChainResult(fakes(again, 60, repeated_climbs=[("X", 2)]), [])
            return ChainResult(fakes(chain), fakes(near, 40, conforming=False, d_plus_m=70))

        def search_loops(graph, start, req, deadline, *a, **k):
            self.calls.append("circle")
            self.deadlines["circle"] = deadline
            return fakes(circle, 20) + fakes(circle_off, 30, conforming=False, distance_km=5.5)

        def tour_loops(graph, start, req, deadline, *a, **k):
            self.calls.append("tours")
            self.deadlines["tours"] = deadline
            self.tours = k
            return fakes(tours, 80) + fakes(tours_off, 90, conforming=False, d_plus_m=60)

        def add_repeats(*a, **k):
            self.calls.append("repeats")
            return 1

        for f in (chain_loops, search_loops, add_repeats, tour_loops):
            monkeypatch.setattr(relief, f.__name__, f)
        monkeypatch.setattr(relief, "build_network", network)


def steps_run(steps, req):
    out = find(hills(), CENTER, req)
    return steps.calls, out


def test_enough_loops_stops_there(monkeypatch):
    calls, out = steps_run(Steps(monkeypatch, chain=3), loop_req(6, d_plus=100))
    assert calls == ["network", "chain"] and len(out) == 3


def test_circle_runs_before_repeats(monkeypatch):
    steps = Steps(monkeypatch, chain=1, circle=0, again=2)
    calls, out = steps_run(steps, loop_req(6, d_plus=100))
    assert calls == ["network", "chain", "circle", "repeats", "chain"]
    assert [len(c.repeated_climbs) for _, c in out] == [0, 1, 1]
    assert len(steps.kept) == 1  # l'enchaînement sait ce qui est déjà trouvé


def test_circle_enough_skips_repeats(monkeypatch):
    calls, out = steps_run(Steps(monkeypatch, chain=1, circle=2), loop_req(6, d_plus=100))
    assert calls == ["network", "chain", "circle"] and len(out) == 3


def test_circle_loop_like_a_chained_one_is_not_shown_twice(monkeypatch):
    Steps(monkeypatch, chain=1)
    monkeypatch.setattr(relief, "search_loops", lambda *a, **k: fakes(2))  # la 1re est la même
    out = find(hills(), CENTER, loop_req(6, d_plus=100))
    assert sorted(p for p, _ in out) == [[(0, True)], [(1, True)]]


def test_flat_never_repeats(monkeypatch):
    calls, out = steps_run(Steps(monkeypatch, again=3), loop_req(6))
    assert calls == ["network", "chain", "circle"] and out == []


def test_max_repeats_too(monkeypatch):
    calls, _ = steps_run(Steps(monkeypatch), loop_req(6, mode="max"))
    assert calls == ["network", "chain", "circle", "repeats", "chain"]


def test_count_below_three_is_enough(monkeypatch):
    calls, out = steps_run(Steps(monkeypatch, chain=1), loop_req(6, d_plus=100, count=1))
    assert calls == ["network", "chain"] and len(out) == 1


def test_circle_leaves_time_for_repeats(monkeypatch):
    steps = Steps(monkeypatch)
    end = time.monotonic() + 12
    find_loops(hills(), CENTER, loop_req(6, d_plus=100), end, never, Random(1))
    assert steps.deadlines["circle"] <= end - 1.9
    assert steps.deadlines["network"] < steps.deadlines["circle"]


def test_off_tolerance_places(monkeypatch):
    # Cible : jusqu'à 3 propositions en tout, les plus proches de la demande d'abord.
    _, out = steps_run(Steps(monkeypatch, chain=1, near=4, circle_off=1), loop_req(6, d_plus=100))
    assert [c.conforming for _, c in out] == [True, False, False]
    # Max et Plat : une seule, comme avant.
    _, out = steps_run(Steps(monkeypatch, chain=1, near=4, circle_off=1), loop_req(6, mode="max"))
    assert [c.conforming for _, c in out] == [True, False]


def test_very_large_zone_uses_the_circle_alone(monkeypatch):
    """Préparer les liaisons d'une zone de 30 km dense prend plus que tout le temps admis."""
    monkeypatch.setattr(relief, "RELIEF_MAX_NODES", 100)  # la grille en a 400
    steps = Steps(monkeypatch, circle=2)
    begin = time.monotonic()
    calls, out = steps_run(steps, loop_req(6, d_plus=100))
    assert calls == ["circle"] and len(out) == 2
    assert steps.deadlines["circle"] - begin == pytest.approx(10, abs=0.2)  # comme avant


def test_flat_gives_the_rest_of_the_time_to_the_circle(monkeypatch):
    steps = Steps(monkeypatch)
    end = time.monotonic() + 12
    find_loops(hills(), CENTER, loop_req(6), end, never, Random(1))
    assert end - 1.1 <= steps.deadlines["circle"] < end


# -- résultats ---------------------------------------------------------------------


def test_off_tolerance_fills_up_to_three():
    g = hills(40, 1600)
    out = find(g, CENTER, loop_req(8, d_plus=600))
    assert 1 <= len(out) <= 3 and not any(c.conforming for _, c in out)
    ups = [c.d_plus_m for _, c in out]
    assert ups == sorted(ups, reverse=True)
    assert all(overlap(g, out[0][0], p) <= 0.5 for p, _ in out[1:])


def test_small_zone_falls_back_to_circle():
    """Trop peu de chemins pour 20 km : la meilleure boucle est marquée, comme avant."""
    g, req = tiny_grid(3), loop_req(20)
    start = next(iter(g.nodes))
    circle = search_loops(g, start, req, time.monotonic() + 9, never, Random(1))
    assert [c.conforming for _, c in find(g, start, req)] == [c.conforming for _, c in circle]


def test_repeated_climb_serves_when_nothing_else_conforms():
    out = find(one_hill(), 1, loop_req(10.5, d_plus=200))
    assert out and out[0][1].conforming
    assert out[0][1].repeated_climbs == [("Chemin du Mont", 2)]


def test_same_seed_same_result():
    g, req = hills(60, 1600), loop_req(8, d_plus=500)
    a, b = (find(g, CENTER, req) for _ in range(2))
    assert a and [p for p, _ in a] == [p for p, _ in b]


def test_objective_takes_the_first_place():
    stats: dict = {}
    out = find(big_grid(), BIG_CENTER, loop_req(8), pois=[VIEW], stats=stats)
    assert stats["objective_targets"] == 1
    assert out[0][1].objective == VIEW and out[0][1].conforming


def test_stats_count_no_target_without_pois():
    stats: dict = {}
    find(hills(), CENTER, loop_req(6), stats=stats)
    assert stats["objective_targets"] == 0


def test_enough_loops_are_found_quickly():
    start = time.monotonic()
    assert len(find(hills(60, 1600), CENTER, loop_req(6, d_plus=250))) >= 3
    assert time.monotonic() - start < 5


def test_never_past_the_deadline():
    start = time.monotonic()
    find(hills(40, 1600), CENTER, loop_req(8, d_plus=600), seconds=3)
    assert time.monotonic() - start < 4


def test_cancelled():
    with pytest.raises(JobCancelled):
        find_loops(
            hills(), CENTER, loop_req(6), time.monotonic() + 9, lambda: True, Random(1)
        )


# -- points imposés et côté choisi ---------------------------------------------------

VIAS = Vias((grid_node(10, 15),), frozenset())
CLIMB = climb_along(hills(), [grid_node(i, 6) for i in range(10, 15)])
UP = Vias((CLIMB.bottom, CLIMB.top), frozenset(), CLIMB)  # une côte seule, sans autre point
EAST = Sector(90, 300)


@pytest.mark.parametrize(
    "asked",
    [{"vias": VIAS}, {"sector": EAST}, {"vias": VIAS, "sector": EAST}, {"vias": UP}],
    ids=["point", "direction", "point et direction", "côte"],
)
def test_circle_is_never_used_with_vias_or_a_direction(monkeypatch, asked):
    """La recherche en cercle ne sait ni passer par un point ou une côte, ni tenir une
    direction."""
    steps = Steps(monkeypatch, again=1)
    out = find(hills(), CENTER, loop_req(6, d_plus=100), **asked)
    assert steps.calls == ["network", "chain", "tours", "repeats", "chain"] and len(out) == 1
    for k in (steps.network, steps.tours):
        assert (k["vias"], k["sector"]) == (asked.get("vias"), asked.get("sector"))


def test_tours_complete_a_short_chain(monkeypatch):
    steps = Steps(monkeypatch, chain=1, tours=2)
    out = find(hills(), CENTER, loop_req(6, d_plus=100), vias=VIAS)
    assert steps.calls == ["network", "chain", "tours"] and len(out) == 3
    assert len(steps.tours["kept"]) == 1 and steps.tours["want"] == 3


@pytest.mark.parametrize(("goal", "chain", "tours"), [({"d_plus": 100}, 3, 2), ({"mode": "flat"}, 4, 1)])
def test_tours_have_their_share_of_the_time(monkeypatch, goal, chain, tours):
    """Secondes laissées après l'enchaînement, puis après les tours, sur 12."""
    steps = Steps(monkeypatch)
    end = time.monotonic() + 12
    find_loops(hills(), CENTER, loop_req(6, **goal), end, never, Random(1), vias=VIAS)
    assert steps.deadlines["chain"] == pytest.approx(end - chain, abs=0.2)
    assert steps.deadlines["tours"] == pytest.approx(end - tours, abs=0.2)


def test_tours_off_tolerance_fill_up_to_three(monkeypatch):
    steps = Steps(monkeypatch, chain=1, tours_off=4)
    out = find(hills(), CENTER, loop_req(6, d_plus=100), vias=VIAS)
    assert "tours" in steps.calls
    assert [c.conforming for _, c in out] == [True, False, False]


def test_tour_like_a_chained_loop_is_not_shown_twice(monkeypatch):
    Steps(monkeypatch, chain=1)
    monkeypatch.setattr(relief, "tour_loops", lambda *a, **k: fakes(2))  # la 1re est la même
    out = find(hills(), CENTER, loop_req(6, d_plus=100), vias=VIAS)
    assert sorted(p for p, _ in out) == [[(0, True)], [(1, True)]]


def test_very_large_zone_uses_tours(monkeypatch):
    monkeypatch.setattr(relief, "RELIEF_MAX_NODES", 100)
    steps = Steps(monkeypatch, tours=2, tours_off=3)
    out = find(hills(), CENTER, loop_req(6, d_plus=100), sector=EAST)
    assert steps.calls == ["tours"] and [c.conforming for _, c in out] == [True, True, False]


def test_vias_replace_objectives(monkeypatch):
    steps, stats = Steps(monkeypatch, chain=3), {}
    vias = find_vias(big_grid(), BIG_CENTER, [grid_node(15, 20, 30)])
    find(big_grid(), BIG_CENTER, loop_req(8), pois=[VIEW], stats=stats, vias=vias)
    assert steps.targets == {} and stats["objective_targets"] == 0
    assert steps.pois == [VIEW]  # pour les indiquer sur le parcours


def test_objectives_are_on_the_chosen_side(monkeypatch):
    """Le belvédère est au nord-est."""
    steps = Steps(monkeypatch, chain=3)
    find(big_grid(), BIG_CENTER, loop_req(8), pois=[VIEW], sector=Sector(90, 300))
    assert len(steps.targets) == 1
    find(big_grid(), BIG_CENTER, loop_req(8), pois=[VIEW], sector=Sector(270, 300))
    assert steps.targets == {}


def test_three_vias_allow_closer_loops(monkeypatch):
    """Boucles communes à 60 % : admises dès 3 points, pas avant."""

    def alike(n):  # 10 tronçons de même longueur chacune, dont 6 communs à toutes
        return [([(e, True) for e in (*range(6), *range(10 * i + 10, 10 * i + 14))],
                 mk_check(conforming=False)) for i in range(n)]

    Steps(monkeypatch)
    monkeypatch.setattr(relief, "tour_loops", lambda *a, **k: alike(3))
    three = Vias((1, 2, 3), frozenset())
    assert len(find(big_grid(), BIG_CENTER, loop_req(6, d_plus=100), vias=three)) == 3
    assert len(find(big_grid(), BIG_CENTER, loop_req(6, d_plus=100), vias=VIAS)) == 1


def test_loops_by_vias_towards_a_side():
    g = hills()
    vias = find_vias(g, CENTER, [grid_node(13, 12)])
    out = find(g, CENTER, loop_req(7, d_plus=250), vias=vias, sector=Sector(0, 400))
    assert len(out) >= 3
    for path, c in out:
        assert c.conforming and visits_all(g, path, CENTER, vias)
        assert keeps_side(g, path, CENTER, Sector(0, 400))
