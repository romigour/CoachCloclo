"""Évaluation des boucles : tableau par option et verdict de la génération par le relief."""

import gc
import weakref

import pytest

from coach.parcours.evaluation import (
    RELIEF_CASES,
    CaseResult,
    EvalCase,
    evaluate,
    evaluate_relief,
    relief_table,
    to_table,
    verdict,
)
from coach.services import parcours as svc
from tests.parcours.factories import pt
from tests.services.test_parcours import SyntheticStore


def test_evaluate_on_synthetic_store():
    rows = evaluate(SyntheticStore(), starts={"grille": pt(2000, 2000)}, kms=(6.0,))
    assert {r.pois for r in rows} == {False, True} and all(r.search_s >= 0 for r in rows)
    assert "grille" in to_table(rows)
    assert all(r.rank >= 1 for r in rows)


def test_evaluation_keeps_no_graph(monkeypatch):
    """Chaque génération laisse son graphe : la mémoire ne grossit pas d'un cas à l'autre."""
    built, build = [], svc.build_graph

    def spy(*a, **k):
        graph = build(*a, **k)
        built.append(weakref.ref(graph))
        return graph

    monkeypatch.setattr(svc, "build_graph", spy)
    evaluate(SyntheticStore(), starts={"grille": pt(2000, 2000)}, kms=(6.0,))
    gc.collect()
    assert len(built) == 2 and all(ref() is None for ref in built)


# -- verdict -------------------------------------------------------------------------


def results(change=lambda r: None, seeds: int = 3) -> list[CaseResult]:
    """Résultats où tout est tenu : 5 boucles à 2 objectifs avec le relief, 3 avec le cercle ;
    `change` modifie chaque résultat."""
    out = []
    for case in RELIEF_CASES:
        for engine, n in (("relief", 5), ("cercle", 3)):
            for pois in (False, True):
                for _ in range(seeds):
                    r = CaseResult(
                        case=case, engine=engine, pois=pois, conforming=n,
                        objectives=2 if pois else 0, d_plus=[case.d_plus_m or 60] * n,
                        notice=None, search_s=8.0,
                    )
                    change(r)
                    out.append(r)
    return out


def ok(label: str, change) -> bool:
    """Critère dont le libellé commence par `label`, sur les résultats modifiés."""
    found = [c for c in verdict(results(change)) if c.label.startswith(label)]
    assert len(found) == 1
    return found[0].ok


def at(start: str, km: float, goal: int | None, engine: str = "relief", **values):
    """Modification des résultats d'un cas : ses nouvelles valeurs."""

    def change(r: CaseResult) -> None:
        if r.case == EvalCase(start, km, goal) and r.engine == engine:
            for name, value in values.items():
                setattr(r, name, value)

    return change


def test_cases_cover_the_design():
    assert len(RELIEF_CASES) == len(set(RELIEF_CASES)) == 17
    for start in ("nancy-centre", "villers", "maxeville"):
        for km, up in ((8, None), (12, None), (21, None), (20, 400), (20, 600)):
            assert EvalCase(start, km, up) in RELIEF_CASES
    assert EvalCase("maxeville", 6, 100) in RELIEF_CASES
    assert EvalCase("maxeville", 10, 250) in RELIEF_CASES


def test_everything_met():
    criteria = verdict(results())
    assert len(criteria) == 9 and all(c.ok for c in criteria)
    assert sum(c.blocking for c in criteria) == 4


@pytest.mark.parametrize(
    ("label", "start", "km", "d_plus", "just_enough", "blocking"),
    [
        ("20 km / 600 m, Maxéville", "maxeville", 20, 600, 5, True),
        ("20 km / 600 m, Maxéville", "villers", 20, 600, 3, True),
        ("20 km / 600 m, centre", "nancy-centre", 20, 600, 1, False),
        ("20 km / 400 m", "villers", 20, 400, 3, False),
        ("Plat", "nancy-centre", 12, None, 3, False),
        ("6 km / 100 m", "maxeville", 6, 100, 3, False),
        ("6 km / 100 m", "maxeville", 10, 250, 3, False),
    ],
)
def test_enough_loops(label, start, km, d_plus, just_enough, blocking):
    assert ok(label, at(start, km, d_plus, conforming=just_enough))
    assert not ok(label, at(start, km, d_plus, conforming=just_enough - 1))
    assert next(c for c in verdict(results()) if c.label.startswith(label)).blocking is blocking


def test_one_option_below_is_enough_to_miss():
    def change(r: CaseResult) -> None:
        if r.pois:
            at("villers", 20, 600, conforming=2)(r)

    assert not ok("20 km / 600 m, Maxéville", change)


def test_centre_accepts_the_best_notice():
    def short(notice):
        return at("nancy-centre", 20, 600, conforming=0, notice=notice)

    assert ok("20 km / 600 m, centre", short("600 m visés : 500 m au mieux depuis ce départ"))
    assert not ok("20 km / 600 m, centre", short("600 m visés : 499 m au mieux depuis ce départ"))
    assert not ok("20 km / 600 m, centre", short("Aucun point d'intérêt à portée"))


def test_never_far_below_the_circle():
    assert ok("Chaque cas", at("villers", 8, None, conforming=2))
    assert not ok("Chaque cas", at("villers", 8, None, conforming=1))


def test_objectives_total():
    # 17 cas à 2 objectifs pour chaque moteur : un de moins passe sous le total du cercle.
    assert not ok("Boucles à point d'intérêt", at("villers", 8, None, objectives=1))
    assert ok("Boucles à point d'intérêt", at("villers", 8, None, "cercle", objectives=1))


def test_flat_is_not_hillier_than_the_circle():
    assert ok("Plat", at("villers", 8, None, d_plus=[60] * 5))
    assert not ok("Plat", at("villers", 8, None, d_plus=[61] * 5))


def test_time_limits():
    assert ok("Temps maximal", at("villers", 8, None, search_s=12.0))
    assert not ok("Temps maximal", at("villers", 8, None, search_s=12.1))
    # La recherche en cercle n'est pas jugée.
    assert ok("Temps maximal", at("villers", 8, None, "cercle", search_s=20.0))

    def all_at(seconds):
        return lambda r: setattr(r, "search_s", seconds)

    assert ok("Temps habituel", all_at(10.0)) and not ok("Temps habituel", all_at(10.1))


def test_median_over_seeds():
    seen = {"n": 0}

    def one_bad_seed(r: CaseResult) -> None:
        if r.case == EvalCase("maxeville", 20, 600) and r.engine == "relief" and not r.pois:
            seen["n"] += 1
            r.conforming = 0 if seen["n"] == 1 else 5

    assert ok("20 km / 600 m, Maxéville", one_bad_seed)


def test_missing_case_is_not_met():
    partial = [r for r in results() if r.case.start != "villers"]
    missed = {c.label.split(",")[0] for c in verdict(partial) if not c.ok}
    assert {"20 km / 600 m", "Plat", "20 km / 400 m"} <= missed


def test_relief_end_to_end():
    seen = []
    out = evaluate_relief(
        SyntheticStore(), [EvalCase("grille", 6.0, None)], seeds=(1,),
        starts={"grille": pt(2000, 2000)}, done=seen.append,
    )
    assert seen == out
    assert sorted((r.engine, r.pois) for r in out) == [
        ("cercle", False), ("cercle", True), ("relief", False), ("relief", True),
    ]
    assert all(r.conforming == len(r.d_plus) >= 3 and 0 < r.search_s < 12 for r in out)
    table = relief_table(out)
    assert "grille" in table and "6 km plat" in table


def test_relief_skips_a_failing_start():
    warnings = []
    out = evaluate_relief(
        SyntheticStore(), [EvalCase("loin", 6.0, 100)], seeds=(1,),
        starts={"loin": pt(-2000, -2000)}, warn=warnings.append,
    )
    assert out == [] and len(warnings) == 4 and "loin 6 km / 100 m" in warnings[0]
