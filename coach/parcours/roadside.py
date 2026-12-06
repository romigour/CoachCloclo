"""Chemins en bord de route : proximité des points d'une arête aux routes ouvertes aux voitures.

Un trottoir ou une piste cyclable cartographié à part longe la circulation : il n'est
pas « sans voiture ». `SegmentIndex` indexe des lignes (grille en mètres) et
donne, pour des points, le niveau de la ligne la plus haute à moins de
`ROADSIDE_RADIUS_M` ; `roadside_class` en déduit la classe d'une arête.
"""

import numpy as np

from coach.parcours.geo import R_TERRE_M, LocalProjection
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


class SegmentIndex:
    """Segments de lignes (chacune avec un niveau) rangés dans une grille de cellules
    de 2 × rayon ; donne, pour des points, le niveau max à moins du rayon."""

    def __init__(self, lines: list[tuple[list[tuple[float, float]], int]], radius_m: float):
        self._r = float(radius_m)
        self._cell = 2 * self._r
        roads = [(c, lv) for c, lv in lines if len(c) >= 2]
        self._proj: LocalProjection | None = LocalProjection(roads[0][0][0]) if roads else None
        if roads:
            n_pts = np.array([len(c) for c, _ in roads])
            pts = np.array([p for c, _ in roads for p in c], dtype=np.float64)
            x, y = self._xy(pts[:, 0], pts[:, 1])
            # Un segment par paire de points consécutifs d'une même route.
            a = np.ones(len(pts), dtype=bool)
            a[np.cumsum(n_pts) - 1] = False
            ia = np.flatnonzero(a)
            ax, ay = x[ia], y[ia]
            vx, vy = x[ia + 1] - ax, y[ia + 1] - ay
            level = np.repeat(np.array([lv for _, lv in roads], dtype=np.int8), n_pts - 1)
            # Découpe en morceaux d'au plus une cellule : chacun touche au plus 3 × 3
            # cellules, l'index reste linéaire en longueur (une longue diagonale
            # inscrirait sinon toute sa boîte englobante).
            m = np.maximum(np.ceil(np.hypot(vx, vy) / self._cell), 1).astype(np.int64)
            src = np.repeat(np.arange(len(m)), m)
            k = np.arange(int(m.sum())) - np.repeat(np.cumsum(m) - m, m)
            f0, f1 = k / m[src], (k + 1) / m[src]
            self._ax, self._ay = ax[src] + f0 * vx[src], ay[src] + f0 * vy[src]
            self._vx, self._vy = (f1 - f0) * vx[src], (f1 - f0) * vy[src]
            self._level = level[src]
        else:
            self._ax = self._ay = self._vx = self._vy = np.empty(0)
            self._level = np.empty(0, dtype=np.int8)
        self._keys = np.empty(0, dtype=np.int64)
        self._segs = np.empty(0, dtype=np.int64)
        if not len(self._level):
            return
        bx_, by_ = self._ax + self._vx, self._ay + self._vy
        i0 = np.floor((np.minimum(self._ax, bx_) - self._r) / self._cell).astype(np.int64)
        i1 = np.floor((np.maximum(self._ax, bx_) + self._r) / self._cell).astype(np.int64)
        j0 = np.floor((np.minimum(self._ay, by_) - self._r) / self._cell).astype(np.int64)
        j1 = np.floor((np.maximum(self._ay, by_) + self._r) / self._cell).astype(np.int64)
        ni, nj = i1 - i0 + 1, j1 - j0 + 1
        n = ni * nj
        seg = np.repeat(np.arange(len(self._level), dtype=np.int64), n)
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
        """Niveau le plus haut des lignes à moins du rayon ; 0 sinon."""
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


class RoadIndex(SegmentIndex):
    """Index des routes ouvertes aux voitures : niveau 1 à 3 selon leur classe."""

    def __init__(
        self,
        roads: list[tuple[list[tuple[float, float]], CostClass]],
        radius_m: float = ROADSIDE_RADIUS_M,
    ):
        super().__init__([(c, ROAD_LEVEL[cls]) for c, cls in roads if cls in ROAD_LEVEL], radius_m)


def roadside_levels(
    levels: np.ndarray, starts: np.ndarray, tagged: np.ndarray
) -> np.ndarray:
    """Niveau retenu pour chaque arête (0 : classe inchangée), en un passage.

    `levels` : niveaux des points de toutes les arêtes bout à bout ; l'arête k couvre
    `levels[starts[k]:starts[k + 1]]` (la dernière va jusqu'au bout) ; un niveau
    négatif marque un point ignoré (ni proche, ni compté). `tagged[k]` : trottoir
    taggé. Non taggée : reclassée seulement si au moins ROADSIDE_MIN_SHARE de ses
    points comptés sont au bord d'une route. Le niveau est le majoritaire parmi ces
    points (à égalité, le plus haut) : le trottoir d'une rue qui débouche sur un
    boulevard reste une petite route. Taggée trottoir : toujours reclassée, en petite
    route faute de route trouvée.
    """
    levels = np.asarray(levels)
    starts = np.asarray(starts, dtype=np.int64)
    tagged = np.asarray(tagged, dtype=bool)
    if not len(starts):
        return np.zeros(0, dtype=np.int8)
    span = np.diff(np.append(starts, len(levels)))

    def per_edge(flags: np.ndarray) -> np.ndarray:
        out = np.add.reduceat(flags.astype(np.int64), starts) if len(levels) else span * 0
        return np.where(span > 0, out, 0)

    # Comptes par niveau (3, 2, 1 : argmax garde le plus haut à égalité).
    counts = np.stack([per_edge(levels == k) for k in (3, 2, 1)])
    counted = per_edge(levels >= 0)
    near = counts.sum(axis=0)
    best = (3 - counts.argmax(axis=0)).astype(np.int8)
    out = np.where(near > 0, best, np.int8(1))
    keep = tagged | ((counted > 0) & (near >= ROADSIDE_MIN_SHARE * np.maximum(counted, 1)))
    return np.where(keep, out, np.int8(0)).astype(np.int8)


def near_own_ends(lats: np.ndarray, lons: np.ndarray, starts: np.ndarray) -> np.ndarray:
    """Points à moins de ROADSIDE_RADIUS_M d'une extrémité de leur propre arête.

    Ces points touchent la route à laquelle l'arête se raccorde sans la longer : un
    passage entre deux rues ou l'amorce d'un chemin ne sont pas des trottoirs.
    Découpage en arêtes comme pour `roadside_levels`.
    """
    lats = np.asarray(lats, dtype=np.float64)
    lons = np.asarray(lons, dtype=np.float64)
    starts = np.asarray(starts, dtype=np.int64)
    if not len(lats):
        return np.zeros(0, dtype=bool)
    span = np.diff(np.append(starts, len(lats)))
    eid = np.repeat(np.arange(len(starts)), span)
    first, last = starts[eid], (starts + span - 1)[eid]
    ky = np.radians(1) * R_TERRE_M
    kx = ky * np.cos(np.radians(lats))
    r2 = ROADSIDE_RADIUS_M**2

    def close(j: np.ndarray) -> np.ndarray:
        return ((lons - lons[j]) * kx) ** 2 + ((lats - lats[j]) * ky) ** 2 <= r2

    return close(first) | close(last)


def roadside_class(levels: np.ndarray, tagged: bool) -> CostClass | None:
    """Classe d'une arête d'après les niveaux de ses points, ou None si inchangée
    (règle de `roadside_levels`)."""
    level = int(roadside_levels(np.asarray(levels), np.array([0]), np.array([tagged]))[0])
    return LEVEL_CLASS[level] if level else None
