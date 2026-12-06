from coach.parcours.evaluation import evaluate, to_table
from tests.parcours.factories import pt
from tests.services.test_parcours import SyntheticStore


def test_evaluate_on_synthetic_store():
    rows = evaluate(SyntheticStore(), starts={"grille": pt(2000, 2000)}, kms=(6.0,))
    assert {r.pois for r in rows} == {False, True} and all(r.search_s >= 0 for r in rows)
    assert "grille" in to_table(rows)
    assert all(r.rank >= 1 for r in rows)
