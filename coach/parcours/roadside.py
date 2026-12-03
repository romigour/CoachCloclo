"""Chemins en bord de route : proximité des points d'une arête aux routes ouvertes aux voitures.

Un trottoir ou une piste cyclable cartographié à part longe la circulation : il n'est
pas « sans voiture ». `RoadIndex` indexe les segments des routes (grille en mètres) et
donne, pour des points, le niveau de la route la plus importante à moins de
`ROADSIDE_RADIUS_M` ; `roadside_class` en déduit la classe d'une arête.
"""

import numpy as np

from coach.parcours.geo import LocalProjection
from coach.parcours.osm import CostClass

# Distance (m) en deçà de laquelle un point est considéré au bord d'une route.
ROADSIDE_RADIUS_M = 15.0
# Part minimale des points d'une arête non taggée au bord d'une route pour la reclasser.
ROADSIDE_MIN_SHARE = 0.6

ROAD_LEVEL: dict[CostClass, int] = {"small_road": 1, "road": 2, "major_road": 3}
LEVEL_CLASS: dict[int, CostClass] = {v: k for k, v in ROAD_LEVEL.items()}

# Clé d'une cellule : indices décalés pour rester positifs (2^20 cellules de 30 m de
# part et d'autre de l'origine, bien au-delà d'une zone).
_OFF = 1 << 20
_SPAN = 1 << 21
# Paires (point, segment) évaluées par paquet, pour borner la mémoire.
_CHUNK_PAIRS = 2_000_000


class RoadIndex:
    """Segments des routes rangés dans une grille de cellules de 2 × rayon."""

    def __init__(
        self,
        roads: list[tuple[list[tuple[float, float]], CostClass]],
        radius_m: float = ROADSIDE_RADIUS_M,
    ):
        self._r = float(radius_m)
        self._cell = 2 * self._r
        ax: list[float] = []
        ay: list[float] = []
        bx: list[float] = []
        by: list[float] = []
        lv: list[int] = []
        self._proj: LocalProjection | None = None
        for coords, cls in roads:
            level = ROAD_LEVEL.get(cls)
            if level is None or len(coords) < 2:
                continue
            if self._proj is None:
                self._proj = LocalProjection(coords[0])
            x, y = self._xy(np.array([c[0] for c in coords]), np.array([c[1] for c in coords]))
            ax.extend(x[:-1].tolist())
            ay.extend(y[:-1].tolist())
            bx.extend(x[1:].tolist())
            by.extend(y[1:].tolist())
            lv.extend([level] * (len(coords) - 1))
        self._ax, self._ay = np.array(ax), np.array(ay)
        self._vx, self._vy = np.array(bx) - self._ax, np.array(by) - self._ay
        self._level = np.array(lv, dtype=np.int8)
        self._keys = np.empty(0, dtype=np.int64)
        self._segs = np.empty(0, dtype=np.int64)
        if not lv:
            return
        bx_, by_ = self._ax + self._vx, self._ay + self._vy
        i0 = np.floor((np.minimum(self._ax, bx_) - self._r) / self._cell).astype(np.int64)
        i1 = np.floor((np.maximum(self._ax, bx_) + self._r) / self._cell).astype(np.int64)
        j0 = np.floor((np.minimum(self._ay, by_) - self._r) / self._cell).astype(np.int64)
        j1 = np.floor((np.maximum(self._ay, by_) + self._r) / self._cell).astype(np.int64)
        ni, nj = i1 - i0 + 1, j1 - j0 + 1
        n = ni * nj
        seg = np.repeat(np.arange(len(lv)), n)
        rank = np.arange(int(n.sum())) - np.repeat(np.cumsum(n) - n, n)
        ci = i0[seg] + rank // nj[seg]
        cj = j0[seg] + rank % nj[seg]
        keys = self._key(ci, cj)
        order = np.argsort(keys, kind="stable")
        self._keys, self._segs = keys[order], seg[order]

    def _xy(self, lats: np.ndarray, lons: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
        assert self._proj is not None
        return self._proj.to_xy_np(lats, lons)

    @staticmethod
    def _key(i: np.ndarray, j: np.ndarray) -> np.ndarray:
        return (i + _OFF) * _SPAN + (j + _OFF)

    def levels_near(self, lats: np.ndarray, lons: np.ndarray) -> np.ndarray:
        """Niveau (1 à 3) de la route la plus importante à moins du rayon ; 0 sinon."""
        lats = np.asarray(lats, dtype=np.float64)
        lons = np.asarray(lons, dtype=np.float64)
        out = np.zeros(len(lats), dtype=np.int8)
        if not len(self._keys) or not len(lats):
            return out
        x, y = self._xy(lats, lons)
        keys = self._key(
            np.floor(x / self._cell).astype(np.int64), np.floor(y / self._cell).astype(np.int64)
        )
        lo = np.searchsorted(self._keys, keys, side="left")
        hi = np.searchsorted(self._keys, keys, side="right")
        cnt = hi - lo
        r2 = self._r * self._r
        start = 0
        while start < len(lats):
            # Paquet de points dont les paires tiennent dans _CHUNK_PAIRS (au moins un point).
            cum = np.cumsum(cnt[start:])
            stop = start + max(1, int(np.searchsorted(cum, _CHUNK_PAIRS, side="right")))
            c = cnt[start:stop]
            pts = np.repeat(np.arange(start, stop), c)
            if len(pts):
                rank = np.arange(len(pts)) - np.repeat(np.cumsum(c) - c, c)
                s = self._segs[lo[pts] + rank]
                vx, vy = self._vx[s], self._vy[s]
                dx, dy = x[pts] - self._ax[s], y[pts] - self._ay[s]
                vv = vx * vx + vy * vy
                t = np.where(vv > 0, (dx * vx + dy * vy) / np.where(vv > 0, vv, 1.0), 0.0)
                t = np.clip(t, 0.0, 1.0)
                ex, ey = dx - t * vx, dy - t * vy
                near = ex * ex + ey * ey <= r2
                np.maximum.at(out, pts[near], self._level[s[near]])
            start = stop
        return out


def roadside_class(levels: np.ndarray, tagged: bool) -> CostClass | None:
    """Classe d'une arête d'après les niveaux de ses points, ou None si inchangée.

    Non taggée : reclassée seulement si au moins ROADSIDE_MIN_SHARE de ses points
    sont au bord d'une route. La classe est celle du niveau majoritaire parmi ces
    points (à égalité, le plus haut) : le trottoir d'une rue qui débouche sur un
    boulevard reste une petite route. Taggée trottoir : toujours reclassée, en
    petite route faute de route trouvée.
    """
    levels = np.asarray(levels)
    near = levels[levels > 0]
    if not tagged and (not len(levels) or len(near) / len(levels) < ROADSIDE_MIN_SHARE):
        return None
    if not len(near):
        return "small_road"
    counts = np.bincount(near, minlength=4)
    best = int(np.flatnonzero(counts == counts.max())[-1])
    return LEVEL_CLASS[best]
