"""Aides communes aux tests de recherche de boucles."""

from coach.parcours.climbs import Climb
from coach.parcours.graph import Graph, build_graph
from coach.parcours.models import ElevationGoal, LatLon, RouteRequest
from coach.parcours.trace import Check
from tests.parcours.factories import (
    FlatGrid,
    FarHills,
    HillGrid,
    ProfileGrid,
    foothill_osm,
    grid_node,
    grid_osm,
    make_poi,
    one_hill_osm,
    way,
)

CENTER = grid_node(10, 10)


def never() -> bool:
    return False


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


def nodes_of(g, path, start: int) -> list[int]:
    return [start] + [g.edges[e].v if f else g.edges[e].u for e, f in path]


def step(g, a: int, b: int):
    """Pas du nœud `a` au nœud voisin `b`."""
    for e in g.edges:
        if (e.u, e.v) == (a, b):
            return (e.id, True)
        if (e.u, e.v) == (b, a):
            return (e.id, False)
    raise AssertionError(f"pas d'arête {a}-{b}")


def walk(g, nodes: list[int]):
    return [step(g, a, b) for a, b in zip(nodes, nodes[1:])]


def climb_along(g, nodes: list[int]) -> Climb:
    """Côte imposée qui suit ces nœuds voisins, du bas vers le haut."""
    steps = walk(g, nodes)
    return Climb(
        bottom=nodes[0],
        top=nodes[-1],
        steps=tuple(steps),
        length_m=sum(g.edges[e].length_m for e, _ in steps),
        up_m=sum(g.edge_up(e, fwd) for e, fwd in steps),
        car_free_share=1.0,
        forest_share=0.0,
    )


def _through(a: int, b: int) -> range:
    return range(a, b + 1) if b >= a else range(a, b - 1, -1)


def big_row(i: int, j1: int, j2: int) -> list[int]:
    """Nœuds de la rangée `i` de la grande grille, de la colonne `j1` à `j2` comprises."""
    return [grid_node(i, j, BIG) for j in _through(j1, j2)]


def big_column(j: int, i1: int, i2: int) -> list[int]:
    """Nœuds de la colonne `j` de la grande grille, de la rangée `i1` à `i2` comprises."""
    return [grid_node(i, j, BIG) for i in _through(i1, i2)]


def objective_poi(i: int):
    return make_poi(f"n{50 + i}", "castle", 0, 0, name=f"Château {i}")


# -- graphes -----------------------------------------------------------------------


def tiny_grid(total_km: float = 3) -> Graph:
    # Grille 3 × 3 : 12 côtés ; pas = total / 12.
    return build_graph(grid_osm(3, total_km * 1000 / 12), FlatGrid(200))


def hills(amplitude: float = 60, wavelength_m: float = 1600) -> Graph:
    """Grille 20 × 20 de pas 200 m sur des collines."""
    return build_graph(grid_osm(), HillGrid(amplitude, wavelength_m))


def far_hills(edge_m: float = 1600, amplitude: float = 60, wobble: int | None = None) -> Graph:
    """Plaine autour du bord ouest de la grille, collines à partir de `edge_m`."""
    return build_graph(grid_osm(wobble=wobble), FarHills(edge_m, amplitude, 1600))


def foothill(trail_m: float, climb_tags: dict[str, str] | None = None) -> Graph:
    """Côte de 48 m (2 → 3) à 2 km du départ 1, par une route ou un sentier plus long."""
    return build_graph(
        foothill_osm(trail_m, climb_tags), ProfileGrid([0, 2000, 2600], [0, 0, 48])
    )


def one_hill() -> Graph:
    return build_graph(one_hill_osm(), ProfileGrid([-2000, 0, 1000], [0, 0, 100]))


BIG = 30
BIG_CENTER = grid_node(15, 15, BIG)  # (3000, 3000)
VIEW = make_poi("n1", "viewpoint", 4220, 4610)  # à 2 km au nord-est, près de (4200, 4600)


def big_grid(extra=()) -> Graph:
    osm = grid_osm(BIG, 200)
    osm.ways.extend(extra)
    return build_graph(osm, FlatGrid(200))


def climb_behind_roads(roads: bool = True) -> tuple[Graph, Climb]:
    """Grande grille sur des collines, rangées 11 à 19 en route principale autour du départ
    BIG_CENTER (15, 15). La côte monte la colonne 26 de la rangée 14 à la 18 (800 m, +120 m).
    Le plus court chemin vers le bas suit la route (2,4 km) ; celui qu'on préfère la contourne
    par la rangée 10 (4 km). De même au retour du haut : 2,8 km, ou 3,6 km par la rangée 20.
    Sans `roads`, rien que des chemins."""
    road = {"highway": "primary"}

    def tags(kind: str, i: int) -> dict[str, str] | None:
        return road if roads and kind == "row" and 11 <= i <= 19 else None

    g = build_graph(grid_osm(BIG, 200, tags), HillGrid(60, 1600))
    return g, climb_along(g, big_column(26, 14, 18))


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
