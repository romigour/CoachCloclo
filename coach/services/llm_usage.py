"""Suivi de la consommation Claude : enregistrement par action et résumé pour les Paramètres."""

import datetime as dt
import logging
from collections.abc import Iterator
from contextlib import contextmanager

from coach.llm.usage import UsageMeter, api_cost_usd, to_eur
from coach.plan.models import LlmUsage
from coach.plan.repo import Repo

RECENT_COUNT = 10

log = logging.getLogger(__name__)


@contextmanager
def tracked(repo: Repo, kind: str) -> Iterator[UsageMeter]:
    """Enregistre une ligne `LlmUsage` à la sortie, si au moins un appel a abouti.

    Statut `ok` en sortie normale, `failed` si une exception remonte (elle est relancée telle quelle).
    L'écriture est accessoire : si elle échoue, elle est journalisée et ne change pas l'issue de l'action.
    """
    meter = UsageMeter()
    status = "failed"
    try:
        yield meter
        status = "ok"
    finally:
        if meter.attempts:
            try:
                repo.add(LlmUsage(kind=kind, mode=meter.mode, model=meter.model, attempts=meter.attempts,
                                  input_tokens=meter.input_tokens, output_tokens=meter.output_tokens,
                                  cost_usd=meter.cost_usd, duration_ms=meter.duration_ms, status=status))
            except Exception:
                log.warning("Consommation Claude non enregistrée", exc_info=True)


def _utc(value: dt.datetime) -> dt.datetime:
    """SQLite relit les dates sans fuseau : elles sont en UTC."""
    return value if value.tzinfo else value.replace(tzinfo=dt.timezone.utc)


def _cost(u: LlmUsage) -> float | None:
    """Coût en $ ; une action de l'API enregistrée avant que le tarif du modèle soit connu est chiffrée ici.

    Exact pour l'API (jamais de cache). En mode CLI, le coût vient de Claude Code ou reste inconnu : les
    tokens lus en cache sont comptés avec les autres."""
    if u.cost_usd is not None or u.mode != "api" or u.model is None:
        return u.cost_usd
    return api_cost_usd(u.model, u.input_tokens, u.output_tokens)


def _row(u: LlmUsage) -> dict:
    return {
        "created_at": _utc(u.created_at).isoformat(),
        "kind": u.kind,
        "status": u.status,
        "attempts": u.attempts,
        "cost_eur": to_eur(_cost(u)),
        "input_tokens": u.input_tokens,
        "output_tokens": u.output_tokens,
        "duration_ms": u.duration_ms,
        "mode": u.mode,
        "model": u.model,
    }


def usage_summary(repo: Repo, now: dt.datetime) -> dict:
    """Total du mois (calendaire, heure locale), coût moyen d'une génération réussie, dernières actions.

    `unpriced` : actions du mois au coût inconnu, absentes du total."""
    rows = repo.llm_usages()
    local_now = now.astimezone()
    month_start = local_now.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    month = [u for u in rows if _utc(u.created_at) >= month_start]
    month_costs = [_cost(u) for u in month]
    ok_costs = [c for u in rows if u.kind == "generation" and u.status == "ok" and (c := _cost(u)) is not None]
    return {
        "month": {
            "generations": sum(u.kind == "generation" for u in month),
            "adjustments": sum(u.kind == "adjustment" for u in month),
            "cost_eur": to_eur(sum(c for c in month_costs if c is not None)),
            "unpriced": month_costs.count(None),
        },
        "avg_generation_eur": to_eur(sum(ok_costs) / len(ok_costs)) if ok_costs else None,
        "recent": [_row(u) for u in rows[:RECENT_COUNT]],
    }
