import numpy as np

from coach.parcours.roadside import (
    SegmentIndex,
    ROADSIDE_MIN_SHARE,
    ROADSIDE_RADIUS_M,
    RoadIndex,
    roadside_class,
    near_own_ends,
    roadside_levels,
)
from tests.parcours.factories import pt, xy


def _levels(idx: RoadIndex, points: list[tuple[float, float]]) -> list[int]:
    lats, lons = zip(*points)
    return idx.levels_near(np.array(lats), np.array(lons)).tolist()


def test_constants():
    assert ROADSIDE_RADIUS_M == 15.0
    assert ROADSIDE_MIN_SHARE == 0.6


def test_levels_near_parallel_and_far():
    idx = RoadIndex([([pt(0, 0), pt(1000, 0)], "major_road")])
    pts = [pt(100, 8), pt(100, 14.9), pt(100, 16), pt(-20, 0)]
    assert _levels(idx, pts) == [3, 3, 0, 0]


def test_levels_near_takes_highest_level():
    idx = RoadIndex(
        [([pt(0, 0), pt(100, 0)], "small_road"), ([pt(0, 10), pt(100, 10)], "road")]
    )
    assert _levels(idx, [pt(50, 5)]) == [2]


def test_levels_near_ignores_non_road_classes():
    idx = RoadIndex(
        [([pt(0, 0), pt(100, 0)], "quasi_car_free"), ([pt(0, 0), pt(100, 0)], "car_free")]
    )
    assert _levels(idx, [pt(50, 3)]) == [0]


def test_levels_near_long_segment_spanning_many_cells():
    idx = RoadIndex([([pt(0, 0), pt(5000, 0)], "road")])  # un seul segment de 5 km
    assert _levels(idx, [pt(2500, 10), pt(2500, -10), pt(2500, 30)]) == [2, 2, 0]


def test_levels_near_diagonal_segment():
    idx = RoadIndex([([pt(0, 0), pt(1000, 1000)], "small_road")])
    # À 10 m de la diagonale (perpendiculairement), puis à 20 m.
    d = 10 / 2**0.5
    assert _levels(idx, [pt(500 - d, 500 + d), pt(500 - 2 * d, 500 + 2 * d)]) == [1, 0]


def test_levels_near_brute_force():
    rng = np.random.default_rng(0)
    roads = []
    classes = ["small_road", "road", "major_road"]
    for i in range(40):
        x, y = rng.uniform(0, 2000, 2)
        dx, dy = rng.uniform(-300, 300, 2)
        roads.append(([pt(x, y), pt(x + dx, y + dy)], classes[i % 3]))
    idx = RoadIndex(roads)
    xs, ys = rng.uniform(0, 2000, 2000), rng.uniform(0, 2000, 2000)
    got = _levels(idx, [pt(x, y) for x, y in zip(xs, ys)])
    level = {"small_road": 1, "road": 2, "major_road": 3}
    for k, (x, y) in enumerate(zip(xs, ys)):
        # Encadrement à ±1 cm du rayon : tolérance des deux projections.
        strict = loose = 0
        for (a, b), cls in roads:
            (ax, ay), (bx, by) = xy(*a), xy(*b)
            vx, vy = bx - ax, by - ay
            t = max(0.0, min(1.0, ((x - ax) * vx + (y - ay) * vy) / (vx * vx + vy * vy)))
            d = ((x - ax - t * vx) ** 2 + (y - ay - t * vy) ** 2) ** 0.5
            if d <= 14.99:
                strict = max(strict, level[cls])
            if d <= 15.01:
                loose = max(loose, level[cls])
        assert strict <= got[k] <= loose, (x, y)


def test_empty_index():
    assert RoadIndex([]).levels_near(np.array([45.0]), np.array([5.0])).tolist() == [0]


def test_roadside_class_untagged():
    assert roadside_class(np.array([0, 1, 1, 1, 1]), tagged=False) == "small_road"  # 80 %
    assert roadside_class(np.array([0, 0, 1, 1, 0]), tagged=False) is None  # 40 %
    assert roadside_class(np.array([0, 0, 0, 0, 3]), tagged=False) is None  # extrémité seule
    # Trottoir de rue résidentielle qui débouche sur un boulevard.
    assert roadside_class(np.array([1, 1, 1, 1, 3]), tagged=False) == "small_road"
    assert roadside_class(np.array([2, 2, 3, 3, 0]), tagged=False) == "major_road"  # égalité


def test_roadside_class_tagged():
    assert roadside_class(np.array([0, 0]), tagged=True) == "small_road"
    assert roadside_class(np.array([0, 3, 3]), tagged=True) == "major_road"


def test_roadside_levels_matches_per_edge_rule():
    edges = [[0, 1, 1, 1, 1], [0, 0, 1, 1, 0], [1, 1, 1, 1, 3], [2, 2, 3, 3, 0], [0, 0], [0, 3, 3]]
    tagged = [False, False, False, False, True, True]
    levels = np.array([lv for e in edges for lv in e])
    starts = np.cumsum([0] + [len(e) for e in edges[:-1]])
    assert roadside_levels(levels, starts, np.array(tagged)).tolist() == [1, 0, 1, 3, 1, 3]


def test_roadside_levels_ignores_negative_levels():
    # -1 : point ignoré (proche des extrémités de l'arête), ni proche ni compté.
    levels = np.array([-1, 0, 1, -1, -1, -1, -1, 2, 2, -1])
    starts = np.array([0, 4, 7])
    tagged = np.array([False, False, False])
    # 1/2 proche → 50 % ; aucun point compté → inchangée ; 2/2 → road.
    assert roadside_levels(levels, starts, tagged).tolist() == [0, 0, 2]
    assert roadside_levels(levels, starts, np.array([False, True, False])).tolist() == [0, 1, 2]


def test_near_own_ends():
    lats, lons = zip(*[pt(0, 0), pt(10, 0), pt(20, 0), pt(40, 0), pt(55, 0), pt(0, 100), pt(20, 100)])
    got = near_own_ends(np.array(lats), np.array(lons), np.array([0, 5])).tolist()
    assert got == [True, True, False, True, True, True, True]


def test_long_diagonal_segment_index_is_linear():
    # Une diagonale de 5 km ne doit pas inscrire toute sa boîte englobante (~14 000 cellules).
    idx = RoadIndex([([pt(0, 0), pt(3536, 3536)], "road")])
    assert len(idx._keys) < 3000
    assert _levels(idx, [pt(1768 - 7, 1768 + 7), pt(1768 - 14, 1768 + 14)]) == [2, 0]


def test_segment_index_levels_near():
    idx = SegmentIndex([([pt(0, 0), pt(1000, 0)], 2)], radius_m=40)
    lats, lons = zip(pt(500, 30), pt(500, 50))
    assert idx.levels_near(np.array(lats), np.array(lons)).tolist() == [2, 0]
