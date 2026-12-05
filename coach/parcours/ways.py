"""Couche des chemins : les tronçons du graphe tels que le générateur les voit.

Sert à la carte du parcours (comprendre pourquoi une boucle passe par tel endroit)
et, plus tard, au tracé manuel. La classe est celle de l'arête après construction
du graphe, reclassements des trottoirs compris.
"""

from typing import get_args

from pydantic import BaseModel

from coach.parcours.graph import Graph
from coach.parcours.osm import CostClass
from coach.parcours.trace import simplify_line
from coach.parcours.zone import Bbox

CLASSES: list[str] = list(get_args(CostClass))
LINKED, ONEWAY, NO_WAYPOINT = 1, 2, 4  # drapeaux du format compact


class PathSection(BaseModel):
    geometry: list[tuple[float, float]]  # (lat, lon) simplifiés, arrondis à ~1 m
    cls: CostClass
    forest_share: float
    linked: bool  # dans la partie du graphe reliée au départ (sens ignorés)
    oneway: bool = False
    no_waypoint: bool = False


class WaysLayer(BaseModel):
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


def ways_layer(full: Graph, linked: Graph | None, bbox: Bbox | None = None) -> WaysLayer:
    """Un tronçon par arête de `full` (ayant au moins un point dans `bbox`, si donnée) ;
    `linked` est la composante du départ, ou None si l'accroche a échoué (tous les
    tronçons sont alors marqués reliés)."""
    linked_ids = None if linked is None else linked.edge_ids()
    sections = []
    for eid in sorted(full.edge_ids()):
        e = full.edge(eid)
        if bbox is not None and not _inside(e.points, bbox):
            continue
        line = simplify_line([(lat, lon) for lat, lon, _ in e.points])
        sections.append(
            PathSection(
                geometry=[(round(lat, 5), round(lon, 5)) for lat, lon in line],
                cls=e.cls,
                forest_share=round(e.forest_share, 2),
                linked=linked_ids is None or eid in linked_ids,
                oneway=e.oneway,
                no_waypoint=e.no_waypoint,
            )
        )
    return WaysLayer(sections=sections)
