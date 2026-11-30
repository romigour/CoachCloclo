"""Recherche de lieux via Nominatim (OpenStreetMap), au plus une requête par seconde."""

import threading
import time
from collections.abc import Callable

import httpx
from pydantic import BaseModel

from coach.parcours.models import ZoneUnavailable
from coach.version import app_version

NOMINATIM_URL = "https://nominatim.openstreetmap.org/search"
MIN_INTERVAL_S = 1.0
TIMEOUT_S = 10.0
MAX_PLACES = 5
UNAVAILABLE = "Recherche de lieu indisponible, réessaie dans un instant"

_lock = threading.Lock()
_last_call: float | None = None


class Place(BaseModel):
    name: str
    lat: float
    lon: float


def _fetch(client: httpx.Client, q: str) -> list[Place]:
    # seuls `q`, le format, la limite et la langue partent, avec le User-Agent générique
    r = client.get(
        NOMINATIM_URL,
        params={"q": q, "format": "jsonv2", "limit": MAX_PLACES, "accept-language": "fr"},
        headers={"User-Agent": f"CoachCloclo/{app_version()}"},
        timeout=TIMEOUT_S,
    )
    if r.status_code != 200:
        raise ZoneUnavailable(UNAVAILABLE)
    return [
        Place(name=str(item["display_name"]), lat=float(item["lat"]), lon=float(item["lon"]))
        for item in r.json()[:MAX_PLACES]
    ]


def search_places(
    q: str,
    *,
    client: httpx.Client | None = None,
    clock: Callable[[], float] = time.monotonic,
    sleep: Callable[[float], None] = time.sleep,
) -> list[Place]:
    global _last_call
    own = client is None
    http = client or httpx.Client()
    try:
        with _lock:  # la requête reste sous le verrou : jamais deux appels simultanés
            if _last_call is not None:
                wait = MIN_INTERVAL_S - (clock() - _last_call)
                if wait > 0:
                    sleep(wait)
            _last_call = clock()
            return _fetch(http, q)
    except ZoneUnavailable:
        raise
    except (httpx.HTTPError, ValueError, KeyError, TypeError) as exc:
        raise ZoneUnavailable(UNAVAILABLE) from exc
    finally:
        if own:
            http.close()
