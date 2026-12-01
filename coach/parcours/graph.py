"""Graphe des tronçons praticables : nœuds OSM, arêtes échantillonnées en altitude.

Chaque arête porte son profil (un point tous les 20 m) et son dénivelé dans le sens
u → v ; le sens v → u s'en déduit en échangeant montée et descente.
"""

import math
from collections import Counter, deque
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from typing import Protocol

import numpy as np

from coach.parcours.geo import LocalProjection, haversine_m, resample
from coach.parcours.models import JobCancelled, ParcoursError
from coach.parcours.osm import CostClass, ForestIndex, OsmData, classify

SAMPLE_STEP_M = 20
SNAP_MAX_M = 300
# Accroche sur un nœud existant s'il est à moins de cette distance (m).
SNAP_REUSE_M = 1.0
# Côté (degrés) des cellules de l'index spatial utilisé par snap().
_CELL_DEG = 0.005
_M_PAR_DEG_LAT = 111_195.0
MSG_TROP_LOIN = "Aucun chemin praticable près de ce point"
# build_graph consulte l'annulation toutes les CANCEL_POLL_WAYS voies.
CANCEL_POLL_WAYS = 500


class SnapTooFar(ParcoursError):
    """Aucun tronçon (accepté) à moins de SNAP_MAX_M du point à accrocher."""

    def __init__(self, message: str = MSG_TROP_LOIN):
        super().__init__(message)


class ElevationSource(Protocol):
    def sample(self, lat: float, lon: float) -> float: ...

    def covers(self, lat: float, lon: float) -> bool: ...

    def sample_or_none(self, lat: float, lon: float) -> float | None:
        """Altitude, ou None hors couverture (une seule recherche des voisins)."""
        ...


Point3 = tuple[float, float, float]


@dataclass
class Edge:
    id: int
    u: int
    v: int
    length_m: float
    up_m: float  # sens u → v
    down_m: float  # sens u → v
    cls: CostClass
    forest_share: float
    name: str | None
    way_id: int
    points: list[Point3]  # (lat, lon, alt) tous les 20 m, de u vers v
    oneway: bool = False  # True : seul le sens u → v est praticable


def _up_down(points: list[Point3]) -> tuple[float, float]:
    up = down = 0.0
    for a, b in zip(points, points[1:]):
        d = b[2] - a[2]
        if d > 0:
            up += d
        else:
            down -= d
    return up, down


@dataclass
class Graph:
    """Graphe des tronçons.

    Invariant : `edges[i].id == i` pour toute arête, y compris après `snap` (scission
    en place) et dans un sous-graphe (`component_with`), qui partage la liste
    complète des arêtes ; seules celles atteignables par `adj` en font partie.
    """

    nodes: dict[int, tuple[float, float]] = field(default_factory=dict)
    edges: list[Edge] = field(default_factory=list)
    adj: dict[int, list[tuple[int, bool]]] = field(default_factory=dict)

    def __post_init__(self) -> None:
        self._incident: dict[int, set[int]] = {}
        self._members: set[int] = set()  # ids des arêtes de ce graphe
        self._next_node = -1
        self._index: dict[tuple[int, int], set[int]] | None = None
        edges, self.edges, self.adj = self.edges, [], {}
        for n in self.nodes:
            self.adj.setdefault(n, [])
            self._incident.setdefault(n, set())
        for e in edges:
            self.add_edge(e)

    # -- construction --------------------------------------------------------

    def add_edge(self, e: Edge) -> None:
        """Ajoute une arête ; son id doit être sa position (`len(edges)`)."""
        if e.id != len(self.edges):
            raise ValueError(f"id d'arête {e.id} ≠ position {len(self.edges)}")
        self.edges.append(e)
        self._attach(e)

    def _attach(self, e: Edge) -> None:
        """Rattache une arête déjà présente dans `edges` aux nœuds de ce graphe."""
        self._members.add(e.id)
        for n, p in ((e.u, e.points[0]), (e.v, e.points[-1])):
            self.nodes.setdefault(n, (p[0], p[1]))
            self.adj.setdefault(n, [])
            self._incident.setdefault(n, set()).add(e.id)
        self.adj[e.u].append((e.id, True))
        if not e.oneway:
            self.adj[e.v].append((e.id, False))
        if self._index is not None:
            self._index_edge(e)

    def _detach(self, eid: int) -> Edge:
        """Retire l'arête de `adj` et de l'incidence ; elle reste dans `edges`."""
        e = self.edges[eid]
        self._members.discard(eid)
        for n in (e.u, e.v):
            self.adj[n] = [a for a in self.adj[n] if a[0] != eid]
            self._incident[n].discard(eid)
        return e

    def _replace_edge(self, e: Edge) -> None:
        """Remplace en place l'arête de même id."""
        self._detach(e.id)
        self.edges[e.id] = e
        self._attach(e)

    def _new_node_id(self) -> int:
        while self._next_node in self.nodes:
            self._next_node -= 1
        n = self._next_node
        self._next_node -= 1
        return n

    # -- requêtes ------------------------------------------------------------

    def edge(self, edge_id: int) -> Edge:
        return self.edges[edge_id]

    def degree(self, node: int) -> int:
        """Arêtes incidentes, sens interdits compris ; une boucle (u == v) compte 2."""
        return sum(
            2 if self.edges[eid].u == self.edges[eid].v else 1
            for eid in self._incident.get(node, ())
        )

    def total_length_m(self) -> float:
        """Longueur cumulée des arêtes de ce graphe."""
        return sum(self.edges[eid].length_m for eid in self._members)

    def edge_up(self, edge_id: int, forward: bool) -> float:
        e = self.edges[edge_id]
        return e.up_m if forward else e.down_m

    def edge_down(self, edge_id: int, forward: bool) -> float:
        e = self.edges[edge_id]
        return e.down_m if forward else e.up_m

    # -- index spatial (pour snap) ------------------------------------------

    @staticmethod
    def _cell(lat: float, lon: float) -> tuple[int, int]:
        return math.floor(lat / _CELL_DEG), math.floor(lon / _CELL_DEG)

    def _index_edge(self, e: Edge) -> None:
        assert self._index is not None
        for lat, lon, _ in e.points:
            self._index.setdefault(self._cell(lat, lon), set()).add(e.id)

    def _candidates(self, lat: float, lon: float, radius_m: float) -> set[int]:
        """Arêtes de ce graphe susceptibles d'être à moins de `radius_m` du point."""
        if self._index is None:
            self._index = {}
            for eid in self._members:
                self._index_edge(self.edges[eid])
        dlat = radius_m / _M_PAR_DEG_LAT
        dlon = radius_m / (_M_PAR_DEG_LAT * max(math.cos(math.radians(lat)), 1e-6))
        i0, j0 = self._cell(lat - dlat, lon - dlon)
        i1, j1 = self._cell(lat + dlat, lon + dlon)
        out: set[int] = set()
        for i in range(i0, i1 + 1):
            for j in range(j0, j1 + 1):
                out |= self._index.get((i, j), set())
        # L'index peut garder des ids d'arêtes scindées depuis : leur nouvelle
        # géométrie est un sous-ensemble de l'ancienne, le filtre reste correct.
        return out & self._members


# -- construction du graphe ---------------------------------------------------


def _profile(
    coords: list[tuple[float, float]],
    elevation: ElevationSource,
) -> list[Point3] | None:
    """Points tous les 20 m avec altitude, ou None si l'altitude manque quelque part."""
    samples = resample(coords, SAMPLE_STEP_M)
    # Évite un dernier pas quasi nul quand la longueur tombe sur un multiple de 20 m.
    if len(samples) > 2 and haversine_m(samples[-2], samples[-1]) < SNAP_REUSE_M:
        del samples[-2]
    out: list[Point3] = []
    for lat, lon in samples:
        alt = elevation.sample_or_none(lat, lon)
        if alt is None:
            return None
        out.append((lat, lon, alt))
    return out


def _forest_share(points: list[Point3], forests: ForestIndex | None) -> float:
    if forests is None or not points:
        return 0.0
    inside = sum(1 for lat, lon, _ in points if forests.contains(lat, lon))
    return inside / len(points)


def _length(coords: Iterable[tuple[float, float]]) -> float:
    c = list(coords)
    return sum(haversine_m(a, b) for a, b in zip(c, c[1:]))


def _oneway(tags: dict[str, str]) -> int:
    """1 : sens du way seul ; -1 : sens inverse seul ; 0 : double sens."""
    v = tags.get("oneway:foot")
    if v in ("yes", "true", "1"):
        return 1
    if v == "-1":
        return -1
    return 0


def build_graph(
    osm: OsmData,
    elevation: ElevationSource,
    forests: ForestIndex | None = None,
    cancelled: Callable[[], bool] | None = None,
) -> Graph:
    """Graphe des tronçons : ways coupés aux nœuds partagés et aux extrémités.

    Seules les portions où l'altitude est disponible sont gardées : un way est aussi
    coupé aux nœuds où la couverture change, et toute arête dont un échantillon
    n'est pas couvert est écartée (`sample` n'est jamais appelé hors couverture).
    Le tag `oneway` est ignoré (piéton) ; seul `oneway:foot` restreint le sens.
    Lève JobCancelled si `cancelled()` devient vrai (vérifié toutes les
    CANCEL_POLL_WAYS voies).
    """
    kept = [
        (w, cls)
        for w in osm.ways
        if (cls := classify(w.tags)) is not None
        and len(w.nodes) >= 2
        and len(w.nodes) == len(w.coords)
    ]
    # Seules les voies retenues comptent : un nœud partagé avec une voie exclue
    # n'est pas une intersection.
    usage = Counter(n for w, _ in kept for n in w.nodes)
    graph = Graph()
    for k, (w, cls) in enumerate(kept):
        if cancelled is not None and k % CANCEL_POLL_WAYS == 0 and cancelled():
            raise JobCancelled()
        covered = [elevation.covers(lat, lon) for lat, lon in w.coords]
        last = len(w.nodes) - 1
        cuts = [
            i
            for i in range(len(w.nodes))
            if i in (0, last)
            or usage[w.nodes[i]] >= 2
            or covered[i] != covered[i - 1]
            or covered[i] != covered[i + 1]
        ]
        sens = _oneway(w.tags)
        name = w.tags.get("name")
        for a, b in zip(cuts, cuts[1:]):
            if not all(covered[a : b + 1]):
                continue
            coords = w.coords[a : b + 1]
            nodes = (w.nodes[a], w.nodes[b])
            length = _length(coords)
            if nodes[0] == nodes[1] and length < SNAP_REUSE_M:
                continue  # boucle dégénérée
            if sens == -1:
                coords = coords[::-1]
                nodes = nodes[::-1]
            points = _profile(coords, elevation)
            if points is None:
                continue
            # Les extrémités sont exactement les nœuds OSM.
            points[0] = (*coords[0], points[0][2])
            points[-1] = (*coords[-1], points[-1][2])
            up, down = _up_down(points)
            graph.add_edge(
                Edge(
                    id=len(graph.edges),
                    u=nodes[0],
                    v=nodes[1],
                    length_m=length,
                    up_m=up,
                    down_m=down,
                    cls=cls,
                    forest_share=_forest_share(points, forests),
                    name=name,
                    way_id=w.id,
                    points=points,
                    oneway=sens != 0,
                )
            )
    return graph


def component_with(graph: Graph, node: int) -> Graph:
    """Sous-graphe connexe (sens ignorés) contenant `node`.

    Il partage les objets `Edge` du graphe dans une copie de la liste complète
    (invariant `edges[i].id == i`) ; les arêtes hors composante y restent mais ne sont
    atteignables ni par `adj` ni par `snap`. Une accroche sur le sous-graphe ne
    modifie pas le graphe d'origine.
    """
    if node not in graph.nodes:
        raise KeyError(node)
    seen = {node}
    edge_ids: set[int] = set()
    queue = deque([node])
    while queue:
        n = queue.popleft()
        for eid in graph._incident.get(n, ()):
            edge_ids.add(eid)
            e = graph.edge(eid)
            for m in (e.u, e.v):
                if m not in seen:
                    seen.add(m)
                    queue.append(m)
    sub = Graph(nodes={n: graph.nodes[n] for n in seen})
    sub.edges = list(graph.edges)
    for eid in sorted(edge_ids):
        sub._attach(sub.edges[eid])
    sub._next_node = graph._next_node
    return sub


def component_lengths(graph: Graph) -> tuple[dict[int, int], dict[int, float]]:
    """(composante de chaque nœud, longueur cumulée de chaque composante), sens ignorés."""
    label: dict[int, int] = {}
    length: dict[int, float] = {}
    for root in graph.nodes:
        if root in label:
            continue
        c = len(length)
        label[root] = c
        seen_edges: set[int] = set()
        queue = deque([root])
        while queue:
            n = queue.popleft()
            for eid in graph._incident.get(n, ()):
                if eid in seen_edges:
                    continue
                seen_edges.add(eid)
                e = graph.edges[eid]
                for m in (e.u, e.v):
                    if m not in label:
                        label[m] = c
                        queue.append(m)
        length[c] = sum(graph.edges[eid].length_m for eid in seen_edges)
    return label, length


# -- accroche -------------------------------------------------------------------


def _nearest_on_edge(
    proj: LocalProjection, e: Edge
) -> tuple[float, int, float]:
    """(distance m, indice du segment, fraction t) du point du tracé le plus proche."""
    xy = np.array([proj.to_xy(lat, lon) for lat, lon, _ in e.points])
    a, b = xy[:-1], xy[1:]
    d = b - a
    l2 = (d**2).sum(axis=1)
    with np.errstate(invalid="ignore", divide="ignore"):
        t = np.where(l2 > 0, -(a * d).sum(axis=1) / l2, 0.0)
    t = np.clip(t, 0.0, 1.0)
    p = a + d * t[:, None]
    dist = np.hypot(p[:, 0], p[:, 1])
    k = int(np.argmin(dist))
    return float(dist[k]), k, float(t[k])


def snap(
    graph: Graph,
    point: tuple[float, float],
    accept: Callable[[Edge], bool] | None = None,
) -> int:
    """Nœud d'accroche du point ; scinde l'arête la plus proche si besoin.

    Modifie le graphe en place. Un nœud existant à moins de 1 m est réutilisé ;
    sinon un nœud d'id négatif est inséré au point le plus proche de l'arête.
    `accept` restreint les arêtes candidates. Lève SnapTooFar si aucune n'est à
    moins de SNAP_MAX_M.
    """
    lat, lon = point
    proj = LocalProjection(point)
    best: tuple[float, int, int, float] | None = None
    # Marge d'un pas d'échantillonnage : un segment peut traverser une cellule vide.
    for eid in graph._candidates(lat, lon, SNAP_MAX_M + SAMPLE_STEP_M):
        if accept is not None and not accept(graph.edge(eid)):
            continue
        dist, k, t = _nearest_on_edge(proj, graph.edge(eid))
        if best is None or dist < best[0]:
            best = (dist, eid, k, t)
    if best is None or best[0] > SNAP_MAX_M:
        raise SnapTooFar()
    _, eid, k, t = best
    e = graph.edge(eid)
    pts = e.points
    a, b = pts[k], pts[k + 1]
    q = (
        a[0] + (b[0] - a[0]) * t,
        a[1] + (b[1] - a[1]) * t,
        a[2] + (b[2] - a[2]) * t,
    )
    for n in (e.u, e.v):
        if haversine_m(q[:2], graph.nodes[n]) < SNAP_REUSE_M:
            return n
    # Coupe : réutilise un échantillon intérieur s'il est confondu avec q.
    if haversine_m(q[:2], a[:2]) < SNAP_REUSE_M and k > 0:
        first, second = pts[: k + 1], pts[k:]
    elif haversine_m(q[:2], b[:2]) < SNAP_REUSE_M and k + 1 < len(pts) - 1:
        first, second = pts[: k + 2], pts[k + 1 :]
    else:
        first, second = pts[: k + 1] + [q], [q] + pts[k + 1 :]
    new = graph._new_node_id()
    graph.nodes[new] = first[-1][:2]
    total = _length(p[:2] for p in pts)
    share = _length(p[:2] for p in first) / total if total > 0 else 0.5
    # Première moitié en place (même id), seconde ajoutée en fin de liste.
    for i, (part, u, v, length) in enumerate(
        (
            (first, e.u, new, e.length_m * share),
            (second, new, e.v, e.length_m * (1 - share)),
        )
    ):
        up, down = _up_down(part)
        half = Edge(
            id=eid if i == 0 else len(graph.edges),
            u=u,
            v=v,
            length_m=length,
            up_m=up,
            down_m=down,
            cls=e.cls,
            forest_share=e.forest_share,
            name=e.name,
            way_id=e.way_id,
            points=list(part),
            oneway=e.oneway,
        )
        if i == 0:
            graph._replace_edge(half)
        else:
            graph.add_edge(half)
    return new
