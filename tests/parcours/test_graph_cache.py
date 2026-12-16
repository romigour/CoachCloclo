"""Dernier graphe gardé en mémoire entre deux générations."""

import time

from coach.parcours.graph_cache import GraphCache, ZoneGraph
from tests.parcours.helpers import tiny_grid

BBOX = (48.0, 6.0, 48.2, 6.3)
INSIDE = (48.05, 6.1, 48.15, 6.2)


def zone(bbox=BBOX, complete=True) -> ZoneGraph:
    return ZoneGraph(bbox, tiny_grid(), [], complete)


def kept(cache: GraphCache, bbox=BBOX) -> ZoneGraph | None:
    """Zone gardée pour `bbox`, rendue aussitôt."""
    found, token = cache.take(bbox)
    if found is not None:
        cache.give(found, token)
    return found


def test_take_removes_and_give_returns():
    cache, z = GraphCache(), zone()
    assert cache.take(BBOX)[0] is None
    cache.give(z, cache.take(BBOX)[1])
    found, token = cache.take(INSIDE)
    assert found is z
    assert cache.take(INSIDE)[0] is None  # pris : personne d'autre ne peut l'avoir
    cache.give(z, token)
    assert cache.take(BBOX)[0] is z


def test_only_a_containing_zone_is_reused():
    cache, z = GraphCache(), zone()
    cache.give(z, cache.take(BBOX)[1])
    south, west, north, east = BBOX
    for bbox in (
        (south - 0.01, west, north, east),
        (south, west - 0.01, north, east),
        (south, west, north + 0.01, east),
        (south, west, north, east + 0.01),
    ):
        assert cache.take(bbox)[0] is None
    assert kept(cache) is z  # la demande plus large ne l'a pas fait oublier


def test_last_given_zone_replaces_the_previous_one():
    cache, a, b = GraphCache(), zone(), zone(INSIDE)
    token = cache.take(BBOX)[1]
    cache.give(a, token)
    cache.give(b, token)
    assert kept(cache, INSIDE) is b and kept(cache) is None


def test_give_after_forget_is_ignored():
    cache = GraphCache()
    token = cache.take(BBOX)[1]
    cache.forget()
    cache.give(zone(), token)
    assert kept(cache) is None
    cache.give(zone(), cache.take(BBOX)[1])
    cache.forget()
    assert kept(cache) is None


def test_too_large_or_incomplete_is_not_kept():
    small = GraphCache(max_nodes=8)  # la petite grille a 9 nœuds
    small.give(zone(), small.take(BBOX)[1])
    assert kept(small) is None
    cache = GraphCache(max_nodes=9)
    cache.give(zone(complete=False), cache.take(BBOX)[1])  # cartes anciennes
    assert kept(cache) is None
    cache.give(zone(), cache.take(BBOX)[1])
    assert kept(cache) is not None


def test_released_after_keep_time():
    cache = GraphCache(keep_s=0.05)
    cache.give(zone(), cache.take(BBOX)[1])
    time.sleep(0.3)
    assert kept(cache) is None


def test_each_use_restarts_the_keep_time():
    cache, z = GraphCache(keep_s=0.6), zone()
    cache.give(z, cache.take(BBOX)[1])
    for _ in range(4):
        time.sleep(0.25)
        assert kept(cache) is z
