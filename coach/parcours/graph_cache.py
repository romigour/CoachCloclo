"""Dernier graphe construit, gardé pour la génération suivante (conception, 5.9).

Accrocher un départ modifie le graphe : une génération le *prend* (il n'est plus
disponible) puis le *rend*. Deux générations ne partagent donc jamais le même.
"""

import threading
from dataclasses import dataclass

from coach.parcours.graph import Graph
from coach.parcours.poi import Poi
from coach.parcours.zone import Bbox

# Environ 5 Ko par nœud : 500 Mo au plus, 320 à 380 Mo pour une ville comme Nancy.
MAX_NODES = 100_000
KEEP_S = 15 * 60.0


@dataclass
class ZoneGraph:
    """Graphe complet d'une zone, et ce que la recherche tire des mêmes cartes."""

    bbox: Bbox
    graph: Graph
    pois: list[Poi]
    complete: bool  # False : cartes anciennes, sans points d'intérêt


def _contains(outer: Bbox, inner: Bbox) -> bool:
    return (
        outer[0] <= inner[0]
        and outer[1] <= inner[1]
        and outer[2] >= inner[2]
        and outer[3] >= inner[3]
    )


class GraphCache:
    """Une seule zone gardée, rendue après `keep_s` secondes sans usage."""

    def __init__(self, max_nodes: int = MAX_NODES, keep_s: float = KEEP_S):
        self._max_nodes = max_nodes
        self._keep_s = keep_s
        self._lock = threading.Lock()
        self._zone: ZoneGraph | None = None
        self._token = 0
        self._timer: threading.Timer | None = None

    def take(self, bbox: Bbox) -> tuple[ZoneGraph | None, int]:
        """(zone gardée si elle contient `bbox`, jeton à présenter pour la rendre)."""
        with self._lock:
            zone = self._zone
            if zone is None or not _contains(zone.bbox, bbox):
                return None, self._token
            self._drop()
            return zone, self._token

    def give(self, zone: ZoneGraph, token: int) -> None:
        """Garde `zone` à la place de la précédente, sauf si elle est trop grande, faite de
        cartes anciennes, ou si les cartes ont pu changer depuis le jeton (`forget`)."""
        if not zone.complete or len(zone.graph.nodes) > self._max_nodes:
            return
        with self._lock:
            if token != self._token:
                return
            self._drop()
            self._zone = zone
            self._timer = threading.Timer(self._keep_s, self._expire, args=(zone,))
            self._timer.daemon = True
            self._timer.start()

    def forget(self) -> None:
        """Oublie la zone gardée, et refuse celles en cours d'usage."""
        with self._lock:
            self._token += 1
            self._drop()

    def _drop(self) -> None:
        self._zone = None
        if self._timer is not None:
            self._timer.cancel()
            self._timer = None

    def _expire(self, zone: ZoneGraph) -> None:
        with self._lock:
            if self._zone is zone:
                self._drop()
