"""Chemins de données et réglages persistants de CoachCloclo."""

import json
import logging
import os
import threading
from datetime import datetime
from pathlib import Path
from typing import Literal

from platformdirs import user_data_dir
from pydantic import BaseModel, Field, ValidationError

from coach.files import write_atomic

log = logging.getLogger(__name__)

# lectures et écritures de settings.json l'une après l'autre : sous Windows, un fichier ouvert ne se remplace pas
_settings_lock = threading.RLock()


def data_dir() -> Path:
    """Dossier de données ; surchargé par COACH_HOME. Créé à la demande."""
    override = os.environ.get("COACH_HOME")
    path = Path(override) if override else Path(user_data_dir("CoachCloclo"))
    path.mkdir(parents=True, exist_ok=True)
    return path


def tokenstore_dir() -> Path:
    return data_dir() / "garmin"


def db_path() -> Path:
    return data_dir() / "coach.db"


def _settings_path() -> Path:
    return data_dir() / "settings.json"


# Modèle Claude utilisé sans choix explicite ; son tarif doit figurer dans `coach.llm.usage`.
DEFAULT_MODEL = "claude-sonnet-5-6"


class Settings(BaseModel):
    # absent des fichiers d'avant la version 2, qui enregistraient toujours un modèle (voir `_parse_settings`)
    version: int = 2
    llm_mode: Literal["cli", "api"] = "cli"
    anthropic_api_key: str | None = Field(default=None, repr=False)
    anthropic_model: str | None = None  # None : `DEFAULT_MODEL`, y compris après un changement de défaut
    pin_hash: str | None = None
    # hérités : lus une fois par `import_legacy_files`, jamais réécrits (l'état est en base)
    last_sync_at: datetime | None = None
    proposal_due: bool = False
    lan_enabled: bool = False
    # stockage : toujours local, jamais en base
    storage_mode: Literal["local", "turso"] = "local"
    turso_url: str | None = None
    turso_token: str | None = Field(default=None, repr=False)
    # journaux de diagnostic (voir coach.trace)
    trace_claude: bool = False
    trace_garmin: bool = False

    @property
    def model(self) -> str:
        """Modèle Claude à utiliser, dans les deux modes."""
        return self.anthropic_model or DEFAULT_MODEL


def load_settings() -> Settings:
    """Réglages enregistrés ; un fichier illisible est mis de côté et l'app repart des valeurs par défaut."""
    path = _settings_path()
    with _settings_lock:
        try:
            raw = path.read_bytes()
        except FileNotFoundError:
            return Settings()
        try:
            values = json.loads(raw.decode("utf-8"))
            if not isinstance(values, dict):
                raise ValueError("un objet JSON est attendu")
        except ValueError as exc:
            aside = path.with_name(path.name + ".illisible")
            log.error("Réglages illisibles (%s) : fichier gardé dans %s, valeurs par défaut reprises", exc, aside)
            os.replace(path, aside)
            return Settings()
    return _parse_settings(values)


def _parse_settings(values: dict) -> Settings:
    """Une valeur refusée (version plus récente, fichier modifié à la main) ne fait pas perdre les autres."""
    if "version" not in values and (
        values.get("llm_mode") != "api" or values.get("anthropic_model") == "claude-sonnet-5-5"
    ):
        # l'ancien défaut était écrit sans choix explicite, et le modèle ne servait pas en mode Claude Code
        values = {k: v for k, v in values.items() if k != "anthropic_model"}
    try:
        return Settings.model_validate(values)
    except ValidationError as exc:
        bad = {e["loc"][0] for e in exc.errors() if e["loc"]}
        log.warning("Réglages ignorés (valeur refusée) : %s", ", ".join(sorted(map(str, bad))))
        return Settings.model_validate({k: v for k, v in values.items() if k not in bad})


def save_settings(s: Settings) -> None:
    with _settings_lock:
        write_atomic(_settings_path(), s.model_dump_json(indent=2, exclude_none=True).encode("utf-8"), durable=True)
