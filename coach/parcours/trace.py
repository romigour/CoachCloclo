"""Trace d'un chemin du graphe : points, GPX, contrôle de fiabilité, proposition.

Le contrôle (spec 6.6) décide si un parcours candidat est rejeté (chemin repris,
demi-tour, tronçon interdit) ou simplement hors tolérance (distance, D+).
"""

import math
from collections import Counter
from collections.abc import Collection, Sequence
from dataclasses import dataclass, field

import gpxpy.gpx

from coach.analysis.gpx import analyze_gpx, profile
from coach.parcours.geo import LocalProjection
from coach.parcours.appeal import edge_appeal
from coach.parcours.graph import Graph, Point3
from coach.parcours.interest import zigzags_per_km
from coach.parcours.models import (
    RepeatedClimb,
    RouteKind,
    RoutePoi,
    RouteProposal,
    RouteRequest,
)
from coach.parcours.poi import CATEGORIES, Poi, PoiSeen, label
from coach.parcours.via import Vias

Step = tuple[int, bool]  # (id d'arête, True : sens u → v)

ATTRIBUTION = "© contributeurs OpenStreetMap"
# Nom provisoire de la trace mesurée par check() (le GPX rendu porte route_name()).
GPX_NAME = "Parcours CoachCloclo"
# Longueur maximale du nom d'une trace avec objectif (le nom de l'objectif est raccourci).
NAME_MAX = 60
TRUNK_MAX_M = 500.0
REUSE_MAX_LOOP = 0.10
# Aller-retour admis (dans chaque sens) pour atteindre un objectif ou un point imposé.
SPUR_MAX_M = 300.0
DISTANCE_TOL = 0.05
D_PLUS_TOL = 0.15
D_PLUS_SMALL_TARGET = 200
D_PLUS_SMALL_TOL_M = 30
SIMPLIFY_M = 3.0
_CAR_FREE = ("car_free", "steps")
# Marge relative des comparaisons aux bornes : une valeur pile à la tolérance passe.
_EPS = 1e-9


# -- points et GPX -------------------------------------------------------------------


def _step_points(graph: Graph, step: Step) -> list[Point3]:
    e = graph.edge(step[0])
    return e.points if step[1] else e.points[::-1]


def points_of(graph: Graph, path: list[Step]) -> list[Point3]:
    """Points (lat, lon, alt) du chemin, sans doubler le point de chaque jonction."""
    out: list[Point3] = []
    for step in path:
        pts = _step_points(graph, step)
        out.extend(pts[1:] if out else pts)
    return out


def to_gpx(points: list[Point3], name: str, waypoints: Sequence[RoutePoi] = ()) -> str:
    """GPX 1.1 d'une trace unique, précédée d'un `<wpt>` par point d'intérêt ;
    altitudes au décimètre, sans horodatage."""
    gpx = gpxpy.gpx.GPX()
    gpx.creator = "CoachCloclo"
    gpx.description = ATTRIBUTION  # écrit dans <metadata><desc>
    for w in waypoints:
        gpx.waypoints.append(
            gpxpy.gpx.GPXWaypoint(
                latitude=round(w.lat, 7), longitude=round(w.lon, 7), name=w.name, type=w.label
            )
        )
    track = gpxpy.gpx.GPXTrack(name=name)
    segment = gpxpy.gpx.GPXTrackSegment()
    segment.points = [
        gpxpy.gpx.GPXTrackPoint(
            latitude=round(lat, 7), longitude=round(lon, 7), elevation=round(alt, 1)
        )
        for lat, lon, alt in points
    ]
    track.segments.append(segment)
    gpx.tracks.append(track)
    return gpx.to_xml(version="1.1")


def route_name(
    kind: RouteKind, distance_km: float, d_plus_m: int, objective: str | None = None
) -> str:
    """Nom de la trace : « Boucle 12,3 km · D+ 240 m » / « Trajet A→B 8,4 km · D+ 120 m » ;
    avec un objectif : « Boucle · Château de Fléville · 12,3 km » (≤ NAME_MAX, nom raccourci)."""
    prefix = "Boucle" if kind == "loop" else "Trajet A→B"
    if objective is None:
        return f"{prefix} {_fr(distance_km)} km · D+ {d_plus_m} m"
    head, tail = f"{prefix} · ", f" · {_fr(distance_km)} km"
    room = NAME_MAX - len(head) - len(tail)
    if len(objective) > room:
        objective = objective[: max(room - 1, 0)].rstrip() + "…"
    return head + objective + tail


def gpx_filename(kind: RouteKind, distance_km: float, d_plus_m: int) -> str:
    """Nom de fichier ASCII : « boucle-12-3km-dplus-240m.gpx »."""
    prefix = "boucle" if kind == "loop" else "trajet"
    km = f"{distance_km:.1f}".replace(".", "-")
    return f"{prefix}-{km}km-dplus-{int(d_plus_m)}m.gpx"


# -- contrôle --------------------------------------------------------------------------


@dataclass
class Check:
    distance_km: float
    d_plus_m: int
    d_minus_m: int
    reused_share: float
    car_free_share: float
    forest_share: float
    u_turns: int
    forbidden: int
    conforming: bool
    rejected: bool
    issues: list[str] = field(default_factory=list)
    appeal_share: float = 0.0  # part de longueur pondérée par l'attrait des tronçons
    water_share: float = 0.0
    park_share: float = 0.0
    zigzags_per_km: float = 0.0
    objective: Poi | None = None  # rempli par la recherche
    pois: list[PoiSeen] = field(default_factory=list)  # idem
    # Montées faites plusieurs fois (nom, nombre de fois) ; rempli par la recherche.
    repeated_climbs: list[tuple[str, int]] = field(default_factory=list)


def _round_half_up(x: float) -> int:
    """Arrondi à l'entier, les demis s'éloignant de zéro (7,5 → 8, −7,5 → −8)."""
    return int(math.copysign(math.floor(abs(x) + 0.5), x))


def _fr(x: float, decimals: int = 1) -> str:
    return f"{x:.{decimals}f}".replace(".", ",")


def _fr_request(x: float) -> str:
    """Valeur demandée : sans décimale si entière, sinon au dixième."""
    return f"{x:.0f}" if float(x).is_integer() else _fr(x)


def _gap(obtained: float, requested: float) -> str:
    pct = _round_half_up((obtained - requested) / requested * 100)
    return f"{pct:+d} %"


def _trunk_length(graph: Graph, path: list[Step], skip: Collection[int] = ()) -> float:
    """Longueur du tronc de départ : premiers pas réempruntés à rebours par les derniers,
    sans compter les tronçons de `skip`."""
    n = len(path)
    length = 0.0
    for i in range(n // 2):
        (e1, s1), (e2, s2) = path[i], path[n - 1 - i]
        if e1 != e2 or s1 == s2:
            break
        if e1 not in skip:
            length += graph.edge(e1).length_m
    return length


def _end_node(graph: Graph, step: Step) -> int:
    e = graph.edge(step[0])
    return e.v if step[1] else e.u


def _start_node(graph: Graph, step: Step) -> int:
    e = graph.edge(step[0])
    return e.u if step[1] else e.v


def _breaks(graph: Graph, path: list[Step], loop: bool) -> int:
    """Ruptures de continuité : pas qui ne repart pas du nœud d'arrivée du précédent,
    et, pour une boucle, arrivée ailleurs qu'au nœud de départ."""
    n = sum(
        1
        for a, b in zip(path, path[1:])
        if _end_node(graph, a) != _start_node(graph, b)
    )
    if loop and path and _end_node(graph, path[-1]) != _start_node(graph, path[0]):
        n += 1
    return n


def _beyond(gap: float, tol: float) -> bool:
    """Écart hors tolérance, une valeur pile à la borne restant admise."""
    return abs(gap) > tol * (1 + _EPS)


def spur_edges(path: list[Step], i: int) -> list[int]:
    """Tronçons de l'aller-retour dont le demi-tour suit le pas `i`, du demi-tour vers sa
    base ; vide s'il n'y en a pas."""
    out: list[int] = []
    for a, b in zip(reversed(path[: i + 1]), path[i + 1 :]):
        if a[0] != b[0] or a[1] == b[1]:
            break
        out.append(a[0])
    return out


def _u_turns(graph: Graph, path: list[Step], allowed: Collection[int] = ()) -> int:
    """Demi-tours (arête reprise aussitôt à rebours) hors cul-de-sac ; un seul demi-tour
    est admis à chaque nœud de `allowed` (aller-retour vers un objectif ou un point)."""
    ends = [_end_node(graph, a) for a, b in zip(path, path[1:]) if a[0] == b[0] and a[1] != b[1]]
    turns = [n for n in ends if graph.degree(n) > 1]
    for node in allowed:
        if node in turns:
            turns.remove(node)
    return len(turns)


def _via_spurs(graph: Graph, path: list[Step], vias: Vias) -> tuple[set[int], set[int]]:
    """Points imposés où l'aller-retour est admis, et tronçons qu'il est permis d'y
    reprendre une fois : `SPUR_MAX_M` au plus, sans compter ceux sans autre accès."""
    turns: set[int] = set()
    free = set(vias.forced)
    for i, step in enumerate(path):
        node = _end_node(graph, step)
        if node not in vias.nodes or node in turns:
            continue
        spur = spur_edges(path, i)
        length = sum(graph.edge(e).length_m for e in spur if e not in vias.forced)
        if spur and length <= SPUR_MAX_M:
            turns.add(node)
            free.update(spur)
    return turns, free


def check(
    graph: Graph,
    path: list[Step],
    req: RouteRequest,
    objective_node: int | None = None,
    reuse_max: float = REUSE_MAX_LOOP,
    vias: Vias | None = None,
) -> Check:
    """Mesure le chemin et le confronte aux tolérances de la demande.

    `objective_node` : nœud d'approche de l'objectif, où le demi-tour est admis ; la
    reprise de l'aller-retour reste comptée dans `reused_share`. `reuse_max` : part
    reprise admise sur une boucle (plus haute quand une montée y est refaite).
    `vias` : points imposés ; l'aller-retour qu'ils demandent est compté dans
    `reused_share`, mais ne fait pas rejeter le parcours.
    """
    summary = analyze_gpx(to_gpx(points_of(graph, path), GPX_NAME).encode())
    d_plus = summary.d_plus_m or 0
    d_minus = summary.d_minus_m or 0
    loop = req.kind == "loop"

    edges = [graph.edge(eid) for eid, _ in path]
    # Tronçon à sens unique (oneway:foot) parcouru à rebours.
    backwards = sum(1 for eid, fwd in path if not fwd and graph.edge(eid).oneway)
    total = sum(e.length_m for e in edges)
    seen: Counter[int] = Counter()
    reused_m = 0.0
    for e in edges:
        if seen[e.id]:
            reused_m += e.length_m
        seen[e.id] += 1
    turns_ok: set[int] = set() if objective_node is None else {objective_node}
    avoidable_m = reused_m  # reprise qu'aucun point imposé ne justifie
    if vias is not None:
        at_vias, free = _via_spurs(graph, path, vias)
        turns_ok |= at_vias
        avoidable_m -= sum(graph.edge(e).length_m for e in free if seen[e] > 1)
        if loop:
            avoidable_m -= min(_trunk_length(graph, path, free), TRUNK_MAX_M)
    if loop:
        reused_m -= min(_trunk_length(graph, path), TRUNK_MAX_M)
    reused_m = max(reused_m, 0.0)
    if vias is None:
        avoidable_m = reused_m

    def share(m: float) -> float:
        return m / total if total > 0 else 0.0

    reused_share = share(reused_m)
    car_free_share = share(sum(e.length_m for e in edges if e.cls in _CAR_FREE))
    forest_share = share(sum(e.length_m * e.forest_share for e in edges))
    appeal_share = share(sum(e.length_m * edge_appeal(e) for e in edges))
    water_share = share(sum(e.length_m * e.water_share for e in edges))
    park_share = share(sum(e.length_m * e.park_share for e in edges))
    u_turns = _u_turns(graph, path, turns_ok)
    breaks = _breaks(graph, path, loop)
    # Un saut en ligne droite ne doit jamais passer pour un parcours : rejet.
    forbidden = sum(1 for e in edges if e.cls is None) + backwards + breaks

    issues: list[str] = []
    out_of_tolerance = False
    if loop and req.distance_km:
        asked = req.distance_km
        if _beyond(summary.distance_km - asked, DISTANCE_TOL * asked):
            out_of_tolerance = True
            issues.append(
                f"Distance {_fr(summary.distance_km)} km pour {_fr_request(asked)} km "
                f"demandés ({_gap(summary.distance_km, asked)})"
            )
    goal = req.elevation
    # Un A→B n'a pas de cible de D+ (traitée comme neutre) : seule la boucle est contrôlée.
    if loop and goal.mode == "target" and goal.d_plus_m is not None:
        target = goal.d_plus_m
        tol = D_PLUS_SMALL_TOL_M if target < D_PLUS_SMALL_TARGET else D_PLUS_TOL * target
        if _beyond(d_plus - target, tol):
            out_of_tolerance = True
            gap = f" ({_gap(d_plus, target)})" if target > 0 else ""
            issues.append(f"D+ {d_plus} m pour {target} m demandés{gap}")

    if not loop:
        # Par des points imposés, quelques mètres repris à un carrefour ne gênent pas.
        reuse_max = 0.0 if vias is None else REUSE_MAX_LOOP
    reuse_bad = share(max(avoidable_m, 0.0)) > reuse_max
    if reuse_bad:
        issues.append(
            f"{_round_half_up(reused_share * 100)} % du parcours repris"
            if loop
            else "Tronçon emprunté deux fois"
        )
    if u_turns:
        issues.append("Demi-tour sur le parcours")
    if forbidden > breaks:
        issues.append("Tronçon non autorisé sur le parcours")
    if breaks:
        issues.append("Parcours discontinu")

    rejected = reuse_bad or u_turns > 0 or forbidden > 0
    return Check(
        distance_km=summary.distance_km,
        d_plus_m=d_plus,
        d_minus_m=d_minus,
        reused_share=reused_share,
        car_free_share=car_free_share,
        forest_share=forest_share,
        u_turns=u_turns,
        forbidden=forbidden,
        conforming=not rejected and not out_of_tolerance,
        rejected=rejected,
        issues=issues,
        appeal_share=appeal_share,
        water_share=water_share,
        park_share=park_share,
        zigzags_per_km=zigzags_per_km(graph, path),
    )


# -- proposition -----------------------------------------------------------------------


def simplify_line(
    points: list[tuple[float, float]], tolerance_m: float = SIMPLIFY_M
) -> list[tuple[float, float]]:
    """Douglas–Peucker (itératif) en mètres locaux ; garde les extrémités."""
    if len(points) < 3:
        return list(points)
    proj = LocalProjection(points[0])
    xy = [proj.to_xy(lat, lon) for lat, lon in points]
    keep = [False] * len(points)
    keep[0] = keep[-1] = True
    stack = [(0, len(points) - 1)]
    while stack:
        i, j = stack.pop()
        (ax, ay), (bx, by) = xy[i], xy[j]
        dx, dy = bx - ax, by - ay
        l2 = dx * dx + dy * dy
        best, best_k = -1.0, -1
        for k in range(i + 1, j):
            px, py = xy[k]
            if l2 > 0:
                t = min(max(((px - ax) * dx + (py - ay) * dy) / l2, 0.0), 1.0)
                d = math.hypot(px - ax - t * dx, py - ay - t * dy)
            else:
                d = math.hypot(px - ax, py - ay)
            if d > best:
                best, best_k = d, k
        if best > tolerance_m:
            keep[best_k] = True
            stack.append((i, best_k))
            stack.append((best_k, j))
    return [p for p, k in zip(points, keep) if k]


def _route_poi(seen: PoiSeen) -> RoutePoi:
    p = seen.poi
    return RoutePoi(
        name=label(p),
        category=p.category,
        label=CATEGORIES[p.category][0],
        lat=p.lat,
        lon=p.lon,
        km=round(seen.km, 2),
        objective=seen.objective,
    )


def to_proposal(
    graph: Graph, path: list[Step], check: Check, pid: str, kind: RouteKind
) -> tuple[RouteProposal, str]:
    """Proposition affichable et texte GPX du chemin (trace nommée d'après le contrôle)."""
    points = points_of(graph, path)
    pois = [_route_poi(seen) for seen in check.pois]
    objective = next((p for p in pois if p.objective), None)
    name = route_name(
        kind,
        check.distance_km,
        check.d_plus_m,
        label(check.objective) if check.objective is not None else None,
    )
    gpx_text = to_gpx(points, name, pois)
    prof = profile(gpx_text.encode()) or []
    proposal = RouteProposal(
        id=pid,
        name=name,
        distance_km=check.distance_km,
        d_plus_m=check.d_plus_m,
        d_minus_m=check.d_minus_m,
        car_free_share=round(check.car_free_share, 3),
        reused_share=round(check.reused_share, 3),
        forest_share=round(check.forest_share, 3),
        conforming=check.conforming,
        issues=list(check.issues),
        geometry=simplify_line([(lat, lon) for lat, lon, _ in points]),
        profile=prof,
        objective=objective,
        pois=pois,
        water_share=round(check.water_share, 3),
        park_share=round(check.park_share, 3),
        appeal=round(check.appeal_share, 3),
        zigzags_per_km=round(check.zigzags_per_km, 3),
        repeated_climbs=[RepeatedClimb(name=n, times=k) for n, k in check.repeated_climbs],
    )
    return proposal, gpx_text
