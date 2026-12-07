import pytest

from coach.parcours.poi import (
    NOTABLE_BONUS,
    Poi,
    label,
    poi_category,
    poi_from_element,
    weight,
)


def test_viewpoint_always_kept():
    assert poi_category({"tourism": "viewpoint"}) == "viewpoint"


def test_unnamed_castle_dropped():
    assert poi_category({"historic": "castle"}) is None
    assert poi_category({"historic": "castle", "name": "Château de Fléville"}) == "castle"


def test_church_needs_notability():
    tags = {"amenity": "place_of_worship", "name": "Église Saint-Pierre"}
    assert poi_category(tags) is None
    assert poi_category({**tags, "wikidata": "Q1"}) == "worship"
    assert poi_category({**tags, "heritage": "2"}) == "worship"


def test_wayside_cross_and_bench_never_kept():
    assert poi_category({"historic": "wayside_cross", "name": "Croix"}) is None
    assert poi_category({"amenity": "bench"}) is None


def test_tree_needs_denotation_or_notability():
    assert poi_category({"natural": "tree"}) is None
    assert poi_category({"natural": "tree", "denotation": "natural_monument"}) == "tree"


def test_observation_tower_only():
    assert poi_category({"man_made": "tower"}) is None
    assert poi_category({"man_made": "tower", "tower:type": "observation"}) == "tower"


def test_poi_from_node_and_from_center():
    n = poi_from_element(
        {"type": "node", "id": 1, "lat": 48.1, "lon": 6.1, "tags": {"tourism": "viewpoint"}}
    )
    assert n == Poi("n1", "viewpoint", None, 48.1, 6.1, notable=False, area=False)
    w = poi_from_element(
        {
            "type": "way",
            "id": 2,
            "center": {"lat": 48.2, "lon": 6.2},
            "tags": {"historic": "castle", "name": "Fort", "wikidata": "Q2"},
        }
    )
    assert (w.osm_id, w.area, w.notable) == ("w2", True, True)


def test_malformed_poi_elements_are_skipped():
    assert poi_from_element({"type": "node", "id": 3, "tags": {"tourism": "viewpoint"}}) is None
    assert poi_from_element({"type": "way", "id": 4, "tags": {"tourism": "viewpoint"}}) is None
    assert poi_from_element({"type": "node", "id": 5, "lat": 48.0, "lon": 6.0}) is None


def test_label_falls_back_to_category():
    assert label(Poi("n1", "viewpoint", None, 0, 0, False, False)) == "Belvédère"
    assert label(Poi("n1", "viewpoint", "Point de vue", 0, 0, False, False)) == "Point de vue"


def test_weight_adds_notable_bonus():
    p = Poi("n1", "worship", "Église", 0, 0, notable=True, area=False)
    assert weight(p) == pytest.approx(0.5 + NOTABLE_BONUS)
    assert weight(Poi("n1", "waterfall", None, 0, 0, False, False)) == pytest.approx(1.0)


def _node(tags: dict) -> dict:
    return {"type": "node", "id": 1, "lat": 48.1, "lon": 6.1, "tags": tags}


def test_control_characters_removed_from_name():
    # Interdits en XML (sauf tabulation et fins de ligne) : le GPX serait illisible.
    p = poi_from_element(_node({"tourism": "viewpoint", "name": "Belv\x0bédère\x00 du\tRoc\x1f"}))
    assert p is not None and p.name == "Belvédère du\tRoc"


def test_name_empty_after_cleaning_is_no_name():
    p = poi_from_element(_node({"tourism": "viewpoint", "name": "\x0b\x01"}))
    assert p is not None and p.name is None
    # Une catégorie qui exige un nom n'est pas retenue sur un nom vide après nettoyage.
    assert poi_from_element(_node({"historic": "castle", "name": "\x0c"})) is None
