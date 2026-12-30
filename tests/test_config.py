import json
from concurrent.futures import ThreadPoolExecutor

import pytest

from coach.config import (
    Settings,
    data_dir,
    db_path,
    load_settings,
    save_settings,
    tokenstore_dir,
)


def test_data_dir_uses_coach_home(coach_home):
    assert data_dir() == coach_home
    assert tokenstore_dir() == coach_home / "garmin"
    assert db_path() == coach_home / "coach.db"


def test_settings_roundtrip(coach_home):
    s = load_settings()
    assert s.llm_mode == "cli"
    s.llm_mode = "api"
    save_settings(s)
    assert load_settings().llm_mode == "api"


def test_settings_lan_enabled_default(coach_home):
    assert load_settings().lan_enabled is False


@pytest.mark.parametrize("content", ["", '{"llm_mode": "api", "anthropic_mo', "[]", "\x00\x00\x00"])
def test_unreadable_settings_are_set_aside(coach_home, content):
    """Fichier vide ou coupé (panne de courant) : l'app démarre, l'ancien fichier est gardé à côté."""
    (coach_home / "settings.json").write_text(content, encoding="utf-8")
    assert load_settings() == Settings()
    assert not (coach_home / "settings.json").exists()
    assert (coach_home / "settings.json.illisible").read_text(encoding="utf-8") == content


def test_settings_keep_valid_fields_next_to_a_bad_one(coach_home):
    """Une valeur inconnue ne fait pas perdre les autres réglages (stockage, clé)."""
    bad = {"llm_mode": "autre", "storage_mode": "turso", "turso_url": "libsql://base"}
    (coach_home / "settings.json").write_text(json.dumps(bad), encoding="utf-8")
    s = load_settings()
    assert (s.llm_mode, s.storage_mode, s.turso_url) == ("cli", "turso", "libsql://base")


def test_interrupted_save_keeps_previous_settings(coach_home, monkeypatch):
    save_settings(Settings(llm_mode="api"))

    def cut(*args):
        raise OSError("disque plein")

    monkeypatch.setattr("coach.files.os.replace", cut)
    with pytest.raises(OSError):
        save_settings(Settings(llm_mode="cli"))
    assert load_settings().llm_mode == "api"
    assert [p.name for p in coach_home.iterdir()] == ["settings.json"]  # pas de fichier temporaire oublié


def test_write_atomic_waits_for_a_busy_file(tmp_path, monkeypatch):
    """Windows : un antivirus peut tenir le fichier un instant."""
    from coach import files

    real, calls = files.os.replace, []

    def busy_twice(src, dst):
        calls.append(dst)
        if len(calls) < 3:
            raise PermissionError("fichier occupé")
        real(src, dst)

    monkeypatch.setattr(files.os, "replace", busy_twice)
    monkeypatch.setattr(files.time, "sleep", lambda _: None)
    files.write_atomic(tmp_path / "a.json", b"{}")
    assert (tmp_path / "a.json").read_bytes() == b"{}" and len(calls) == 3


def _write_settings(home, **values):
    (home / "settings.json").write_text(json.dumps(values), encoding="utf-8")


def test_default_model_is_sonnet_5_6(coach_home):
    assert load_settings().model == "claude-sonnet-5-6"


@pytest.mark.parametrize("old", [
    {"llm_mode": "api", "anthropic_model": "claude-sonnet-5-5"},  # l'ancien défaut, écrit sans choix explicite
    {"llm_mode": "cli", "anthropic_model": "m1"},  # jamais utilisé en mode Claude Code
])
def test_installs_follow_the_new_default_model(coach_home, old):
    _write_settings(coach_home, **old)
    assert load_settings().model == "claude-sonnet-5-6"
    save_settings(load_settings())
    assert load_settings().model == "claude-sonnet-5-6"


def test_chosen_model_is_kept(coach_home):
    _write_settings(coach_home, llm_mode="api", anthropic_model="claude-opus-5-5")
    assert load_settings().model == "claude-opus-5-5"
    # choisi après la mise à jour : gardé, même si c'est l'ancien défaut
    save_settings(Settings(llm_mode="cli", anthropic_model="claude-sonnet-5-5"))
    assert load_settings().model == "claude-sonnet-5-5"


def test_settings_file_readable_by_previous_version(coach_home):
    """Retour à une version précédente : pas de valeur nulle là où elle attend un texte."""
    save_settings(Settings())
    assert "anthropic_model" not in json.loads((coach_home / "settings.json").read_text(encoding="utf-8"))


def test_settings_survive_concurrent_reads_and_writes(coach_home):
    save_settings(Settings(anthropic_model="modele-perso"))

    def work(i: int) -> str:
        if i % 2:
            save_settings(load_settings())
        return load_settings().anthropic_model

    with ThreadPoolExecutor(8) as pool:
        assert set(pool.map(work, range(200))) == {"modele-perso"}
