"""Dépendances de l'API : PIN, factories par requête."""

import hashlib
import hmac
import secrets
from collections.abc import Callable
from datetime import date

from fastapi import Request

from coach.garmin.port import GarminPort
from coach.llm.provider import LLMProvider

PBKDF2_ITERATIONS = 200_000
_ALGO = "pbkdf2_sha256"


def _derive(pin: str, salt: bytes, iterations: int) -> bytes:
    return hashlib.pbkdf2_hmac("sha256", pin.encode("utf-8"), salt, iterations)


def hash_pin(pin: str) -> str:
    """Hash PBKDF2-SHA256 au format `pbkdf2_sha256$<itérations>$<sel>$<hash>`."""
    salt = secrets.token_bytes(16)
    digest = _derive(pin, salt, PBKDF2_ITERATIONS)
    return f"{_ALGO}${PBKDF2_ITERATIONS}${salt.hex()}${digest.hex()}"


def verify_pin(pin: str, stored: str) -> bool:
    """Compare en temps constant ; un hash mal formé ne valide jamais."""
    try:
        algo, iterations, salt_hex, hash_hex = stored.split("$")
        if algo != _ALGO:
            return False
        expected = bytes.fromhex(hash_hex)
        actual = _derive(pin, bytes.fromhex(salt_hex), int(iterations))
    except ValueError:
        return False
    return hmac.compare_digest(actual, expected)


def valid_pin(pin: str) -> bool:
    """Un PIN valide : 4 à 12 chiffres ASCII."""
    return pin.isascii() and pin.isdigit() and 4 <= len(pin) <= 12


def is_loopback(request: Request) -> bool:
    """Vrai si la requête vient de ce PC (boucle locale)."""
    return request.client is not None and request.client.host in {"127.0.0.1", "::1"}


def get_garmin(request: Request) -> GarminPort:
    """Client Garmin créé à chaque requête (lève GarminAuthRequired sans jetons)."""
    return request.app.state.garmin_factory()


class LazyGarmin:
    """`GarminPort` connecté au premier appel qui en a vraiment besoin ; la date vient de ce PC.

    Pour les pages qui ne lisent presque jamais Garmin (objectifs, Jour J) : elles restent utilisables
    quand Garmin est en panne ou déconnecté, et n'attendent pas sa connexion.
    """

    def __init__(self, factory: Callable[[], GarminPort], today: Callable[[], date]):
        self._factory = factory
        self._today = today
        self._client: GarminPort | None = None

    def today(self) -> date:
        return self._today()

    def __getattr__(self, name: str):
        if self._client is None:
            self._client = self._factory()  # lève l'erreur Garmin à l'endroit où l'appel aurait échoué
        return getattr(self._client, name)


def get_lazy_garmin(request: Request) -> GarminPort:
    state = request.app.state
    return LazyGarmin(state.garmin_factory, state.today)


def get_llm(request: Request) -> LLMProvider:
    return request.app.state.llm_factory()
