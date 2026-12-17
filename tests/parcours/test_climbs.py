"""Relevé des côtes du graphe et leur nom."""

import pytest

from coach.parcours.climbs import SAME_CLIMB_M, Climb, climb_name, detect_climbs, find_climb
from coach.parcours.graph import build_graph, snap
from coach.parcours.models import ClimbRef, JobCancelled, LatLon
from coach.parcours.osm import OsmData
from tests.parcours.factories import (
    HillGrid,
    ProfileGrid,
    RampGrid,
    grid_osm,
    pt,
    straight_osm,
    way,
)


def ends(g) -> set[tuple[int, int]]:
    return {(c.bottom, c.top) for c in detect_climbs(g)}


def line(*xs: float, tags=None) -> OsmData:
    """Un way par intervalle d'ouest en est, nœuds 1, 2, 3… aux abscisses `xs`."""
    return OsmData(
        [way(i, [i, i + 1], [(a, 0), (b, 0)], tags) for i, (a, b) in enumerate(zip(xs, xs[1:]), 1)],
        [],
    )


# -- relevé ------------------------------------------------------------------------


def test_straight_ramp_is_one_climb():
    [c] = detect_climbs(build_graph(straight_osm(600), RampGrid(0.08)))
    assert (c.bottom, c.top, c.steps) == (1, 2, ((0, True),))
    assert c.length_m == pytest.approx(600, rel=1e-3)
    assert c.up_m == pytest.approx(48, rel=1e-2)
    assert c.grade == pytest.approx(0.08, rel=1e-2)
    assert c.car_free_share == 1 and c.forest_share == 0


def test_climb_goes_up_even_when_the_way_goes_down():
    osm = OsmData([way(1, [1, 2], [(600, 0), (0, 0)])], [])
    [c] = detect_climbs(build_graph(osm, RampGrid(0.08)))
    assert (c.bottom, c.top, c.steps) == (2, 1, ((0, False),))


def test_short_flat_does_not_split_but_long_flat_does():
    short = build_graph(line(0, 300, 330, 630), ProfileGrid([0, 300, 330, 630], [0, 24, 24, 48]))
    long = build_graph(line(0, 300, 500, 800), ProfileGrid([0, 300, 500, 800], [0, 24, 24, 48]))
    assert ends(short) == {(1, 4)}
    assert ends(long) == {(1, 2), (3, 4)}


def test_gentle_ends_are_trimmed():
    g = build_graph(line(0, 200, 500), ProfileGrid([0, 200, 500], [0, 5.4, 29.4]))  # 2,7 % puis 8 %
    assert ends(g) == {(2, 3)}


def test_oneway_is_not_climbed_backwards():
    g = build_graph(straight_osm(600, {"highway": "path", "oneway:foot": "-1"}), RampGrid(0.08))
    assert detect_climbs(g) == []


@pytest.mark.parametrize(("length", "slope"), [(80, 0.10), (500, 0.03)])
def test_too_short_or_too_gentle(length, slope):
    assert detect_climbs(build_graph(straight_osm(length), RampGrid(slope))) == []


def test_climb_mostly_inside_another_is_dropped():
    osm = OsmData(
        [
            way(1, [1, 2], [(0, 0), (400, 0)]),
            way(2, [2, 3], [(400, 0), (500, 0)]),
            way(3, [2, 4], [(400, 0), (496, 60)]),
        ],
        [],
    )
    assert ends(build_graph(osm, RampGrid(0.08))) == {(1, 3)}


def test_climb_follows_its_own_street_at_a_fork():
    """Au carrefour, une autre rue monte à 8 % et la même rue à 6,4 % : la même d'abord."""
    street = {"highway": "residential", "name": "Rue Haute"}
    osm = OsmData(
        [
            way(1, [1, 2], [(0, 0), (400, 0)], street),
            way(2, [2, 3], [(400, 0), (640, 180)], street),
            way(3, [2, 4], [(400, 0), (700, 0)], street | {"name": "Rue Basse"}),
        ],
        [],
    )
    assert ends(build_graph(osm, RampGrid(0.08))) == {(1, 3)}


def test_share_without_cars():
    osm = OsmData(
        [
            way(1, [1, 2], [(0, 0), (300, 0)]),
            way(2, [2, 3], [(300, 0), (400, 0)], {"highway": "residential"}),
        ],
        [],
    )
    [c] = detect_climbs(build_graph(osm, RampGrid(0.08)))
    assert c.car_free_share == pytest.approx(0.75, abs=1e-3)


def test_sorted_by_climb_and_deterministic():
    g = build_graph(grid_osm(), HillGrid(60, 1600))
    climbs = detect_climbs(g)
    ups = [c.up_m for c in climbs]
    assert len(climbs) >= 10 and ups == sorted(ups, reverse=True)
    assert climbs == detect_climbs(g)
    for c in climbs:
        assert c.length_m >= 100 and c.grade >= 0.04
        n = c.bottom
        for eid, fwd in c.steps:
            e = g.edges[eid]
            assert n == (e.u if fwd else e.v)
            n = e.v if fwd else e.u
        assert n == c.top


def test_cancelled():
    with pytest.raises(JobCancelled):
        detect_climbs(build_graph(grid_osm(), HillGrid(60, 1600)), cancelled=lambda: True)


# -- nom ---------------------------------------------------------------------------


def only_climb(osm: OsmData) -> tuple:
    g = build_graph(osm, RampGrid(0.08))
    c: Climb = detect_climbs(g)[0]
    return g, c.steps


def test_name_is_the_longest_street():
    osm = OsmData(
        [
            way(1, [1, 2], [(0, 0), (100, 0)], {"highway": "path", "name": "Rue Courte"}),
            way(2, [2, 3], [(100, 0), (400, 0)], {"highway": "path", "name": "Chemin d'Abron"}),
        ],
        [],
    )
    assert climb_name(*only_climb(osm)) == "Chemin d'Abron"


@pytest.mark.parametrize(
    ("offset", "expected"), [(50, "Près de Rue des Lilas"), (500, "Côte de 600 m")]
)
def test_unnamed_climb_takes_a_near_street_or_its_length(offset, expected):
    lilas = {"highway": "residential", "name": "Rue des Lilas"}
    # La rue, presque plate (en travers de la pente), n'est pas une côte.
    osm = OsmData(
        [
            way(1, [1, 2], [(0, 0), (600, 0)]),
            way(2, [3, 4], [(300, offset), (300, offset + 400)], lilas),
        ],
        [],
    )
    assert climb_name(*only_climb(osm)) == expected


# -- côte retrouvée ----------------------------------------------------------------


def ref_of(g, c: Climb, **kw) -> ClimbRef:
    def at(node):
        lat, lon = g.nodes[node]
        return LatLon(lat=lat, lon=lon)

    return ClimbRef(**{"bottom": at(c.bottom), "top": at(c.top), "length_m": c.length_m} | kw)


def test_climb_is_found_again_in_a_wider_graph():
    """D'autres tronçons dans l'emprise, donc d'autres identifiants. La grille a des côtes
    jumelles, de mêmes bouts et de même longueur à quelques centimètres près : l'une vaut
    l'autre."""
    osm = grid_osm()
    small = build_graph(osm, HillGrid(60, 1600))
    beside = [way(9000 + i, [9000 + i, 9100 + i], [(-900, 99 * i), (-500, 99 * i)]) for i in range(9)]
    wide = build_graph(OsmData(beside + osm.ways, osm.forests), HillGrid(60, 1600))
    climbs = detect_climbs(small)
    assert len(climbs) >= 10
    for c in climbs:
        found = find_climb(wide, ref_of(small, c))
        assert found is not None
        assert wide.nodes[found.bottom] == small.nodes[c.bottom]
        assert wide.nodes[found.top] == small.nodes[c.top]
        assert found.length_m == pytest.approx(c.length_m, abs=SAME_CLIMB_M)
        assert found.up_m == pytest.approx(c.up_m)


def test_climb_is_found_after_the_start_split_an_edge():
    g = build_graph(line(0, 300, 600), RampGrid(0.08))
    [c] = detect_climbs(g)
    ref = ref_of(g, c)
    snap(g, pt(130, 5))
    found = find_climb(g, ref)
    assert (found.bottom, found.top) == (c.bottom, c.top)
    assert len(found.steps) == 3 and found.length_m == pytest.approx(c.length_m, abs=2)


def test_length_tells_two_climbs_with_the_same_ends_apart():
    direct = way(1, [1, 2], [(0, 0), (500, 0)])
    winding = way(2, [1, 3, 2], [(0, 0), (250, 200), (500, 0)])
    g = build_graph(OsmData([direct, winding], []), RampGrid(0.08))
    climbs = detect_climbs(g)
    assert len(climbs) == 2 and len({(c.bottom, c.top) for c in climbs}) == 1
    for c in climbs:
        assert find_climb(g, ref_of(g, c)).steps == c.steps


def test_ends_must_be_within_fifty_metres():
    g = build_graph(straight_osm(600), RampGrid(0.08))
    [c] = detect_climbs(g)

    def moved(x):
        lat, lon = pt(x, 0)
        return find_climb(g, ref_of(g, c, bottom=LatLon(lat=lat, lon=lon)))

    assert moved(-45) is not None and moved(-60) is None


def test_find_climb_goes_up():
    g = build_graph(straight_osm(600), RampGrid(0.08))
    [c] = detect_climbs(g)
    ref = ref_of(g, c)
    assert find_climb(g, ref.model_copy(update={"bottom": ref.top, "top": ref.bottom})) is None


def test_find_climb_cancelled():
    g = build_graph(grid_osm(), HillGrid(60, 1600))
    with pytest.raises(JobCancelled):
        find_climb(g, ref_of(g, detect_climbs(g)[0]), cancelled=lambda: True)
