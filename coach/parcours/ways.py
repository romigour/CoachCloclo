"""Couche des chemins : les tronçons du graphe tels que le générateur les voit.

Sert à la carte du parcours (comprendre pourquoi une boucle passe par tel endroit)
et, plus tard, au tracé manuel. La classe est celle de l'arête après construction
du graphe, reclassements des trottoirs compris.
"""

import threading
from dataclasses import dataclass
from typing import get_args

from coach.parcours.graph import Edge, Graph
from coach.parcours.osm import CostClass
from coach.parcours.trace import simplify_line
from coach.parcours.zone import Bbox

CLASSES: list[str] = list(get_args(CostClass))
LINKED, ONEWAY, NO_WAYPOINT = 1, 2, 4  # drapeaux du format compact


@dataclass(frozen=True, slots=True)
class PathSection:
    geometry: list[tuple[float, float]]  # (lat, lon) simplifiés, arrondis à ~1 m
    cls: CostClass
    forest_share: float
    linked: bool  # dans la partie du graphe reliée au départ (sens ignorés)
    oneway: bool = False
    no_waypoint: bool = False


@dataclass(frozen=True, slots=True)
class WaysLayer:
    sections: list[PathSection]

    def compact(self) -> dict:
        """Format envoyé à la carte : `classes`, puis par tronçon [indice de classe, drapeaux,
        forêt en %, [lat0, lon0, Δlat1, Δlon1, …]] en entiers de 1e-5 degré."""
        index = {c: i for i, c in enumerate(CLASSES)}
        out = []
        for s in self.sections:
            flags = (LINKED if s.linked else 0) | (ONEWAY if s.oneway else 0) | (NO_WAYPOINT if s.no_waypoint else 0)
            coords: list[int] = []
            plat = plon = 0
            for lat, lon in s.geometry:
                ilat, ilon = round(lat * 1e5), round(lon * 1e5)
                coords += (ilat - plat, ilon - plon)
                plat, plon = ilat, ilon
            out.append([index[s.cls], flags, round(s.forest_share * 100), coords])
        return {"classes": CLASSES, "sections": out}


def _inside(points, bbox: Bbox) -> bool:
    south, west, north, east = bbox
    return any(south <= lat <= north and west <= lon <= east for lat, lon, *_ in points)


def _layer(edges: list[Edge], linked_ids: frozenset[int] | None, bbox: Bbox | None) -> WaysLayer:
    sections = []
    for e in edges:
        if bbox is not None and not _inside(e.points, bbox):
            continue
        line = simplify_line([(lat, lon) for lat, lon, _ in e.points])
        sections.append(
            PathSection(
                geometry=[(round(lat, 5), round(lon, 5)) for lat, lon in line],
                cls=e.cls,
                forest_share=round(e.forest_share, 2),
                linked=linked_ids is None or e.id in linked_ids,
                oneway=e.oneway,
                no_waypoint=e.no_waypoint,
            )
        )
    return WaysLayer(sections=sections)


def ways_layer(full: Graph, linked: Graph | None, bbox: Bbox | None = None) -> WaysLayer:
    """Un tronçon par arête de `full` (ayant au moins un point dans `bbox`, si donnée) ;
    `linked` est la composante du départ, ou None si l'accroche a échoué (tous les
    tronçons sont alors marqués reliés)."""
    return LazyWays(full, linked, bbox).layer()


class LazyWays:
    """Couche des chemins construite à la première demande, puis gardée (avec son format
    compact) : la génération ne paie que la copie de la liste des arêtes."""

    def __init__(self, full: Graph, linked: Graph | None, bbox: Bbox | None = None):
        self._edges: list[Edge] | None = [full.edge(i) for i in sorted(full.edge_ids())]
        self._linked = None if linked is None else linked.edge_ids()
        self._bbox = bbox
        self._lock = threading.Lock()
        self._built: WaysLayer | None = None
        self._compact: dict | None = None

    def layer(self) -> WaysLayer:
        with self._lock:
            if self._built is None:
                assert self._edges is not None
                self._built = _layer(self._edges, self._linked, self._bbox)
                self._edges = None  # les arêtes (profils d'altitude compris) ne sont plus utiles
            return self._built

    def compact(self) -> dict:
        layer = self.layer()
        with self._lock:
            if self._compact is None:
                self._compact = layer.compact()
            return self._compact
