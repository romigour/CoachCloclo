import pytest

from coach.parcours.appeal import (
    FOREST_APPEAL,
    HIKING_APPEAL,
    NO_APPEAL_MALUS,
    appeal_factor,
    edge_appeal,
)
from coach.parcours.graph import Edge
from tests.parcours.factories import pt


def edge(**kw) -> Edge:
    """Arête de 100 m, sans attrait sauf indication."""
    base = dict(
        id=0,
        u=1,
        v=2,
        length_m=100.0,
        up_m=0.0,
        down_m=0.0,
        cls="car_free",
        forest_share=0.0,
        name=None,
        way_id=1,
        points=[(*pt(0, 0), 0.0), (*pt(100, 0), 0.0)],
    )
    base.update(kw)
    return Edge(**base)


def test_appeal_is_max_of_signals():
    assert edge_appeal(edge(water_share=0.2, park_share=0.7, forest_share=1.0, hiking=False)) == pytest.approx(0.7)
    assert edge_appeal(edge(forest_share=1.0)) == pytest.approx(FOREST_APPEAL)
    assert edge_appeal(edge(hiking=True)) == pytest.approx(HIKING_APPEAL)


def test_appeal_factor_bounds():
    assert appeal_factor(edge(park_share=1.0)) == 1.0
    assert appeal_factor(edge()) == pytest.approx(1 + NO_APPEAL_MALUS)
