import httpx
import pytest

from coach.parcours import geocode
from coach.parcours.geocode import Place, search_places
from coach.parcours.models import ZoneUnavailable
from coach.version import app_version


def _client(handler):
    return httpx.Client(transport=httpx.MockTransport(handler))


@pytest.fixture(autouse=True)
def _reset_throttle():
    geocode._last_call = None
    yield
    geocode._last_call = None


def _no_sleep(_):
    pass


def test_returns_at_most_five_places_and_sends_only_allowed_params():
    seen = []

    def handler(request):
        seen.append(request)
        return httpx.Response(200, json=[
            {"display_name": f"Lieu {i}", "lat": "45.5", "lon": "5.25"} for i in range(8)
        ])

    places = search_places("Annecy", client=_client(handler), sleep=_no_sleep)
    assert len(places) == 5
    assert places[0] == Place(name="Lieu 0", lat=45.5, lon=5.25)
    req = seen[0]
    assert req.url.host == "nominatim.openstreetmap.org"
    assert dict(req.url.params) == {"q": "Annecy", "format": "jsonv2", "limit": "5", "accept-language": "fr"}
    assert req.headers["user-agent"] == f"CoachCloclo/{app_version()}"
    assert not {"cookie", "authorization", "referer"} & set(req.headers)


@pytest.mark.parametrize("response", [
    httpx.Response(500),
    httpx.Response(200, text="pas du json"),
    httpx.ConnectTimeout("lent"),
    httpx.ConnectError("hors ligne"),
])
def test_failures_become_zone_unavailable(response):
    def handler(request):
        if isinstance(response, Exception):
            raise response
        return response

    with pytest.raises(ZoneUnavailable, match="Recherche de lieu indisponible"):
        search_places("Annecy", client=_client(handler), sleep=_no_sleep)


def test_throttles_one_request_per_second():
    now = [100.0]
    slept = []

    def sleep(s):
        slept.append(s)
        now[0] += s

    c = _client(lambda r: httpx.Response(200, json=[]))
    search_places("aa", client=c, clock=lambda: now[0], sleep=sleep)
    assert slept == []
    now[0] += 0.4
    search_places("bb", client=c, clock=lambda: now[0], sleep=sleep)
    assert slept == [pytest.approx(0.6)]
    now[0] += 5
    search_places("cc", client=c, clock=lambda: now[0], sleep=sleep)
    assert slept == [pytest.approx(0.6)]
