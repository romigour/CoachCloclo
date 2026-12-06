from datetime import date

from coach.garmin.port import FakeGarminClient, ShoeActivitySummary, ShoeSummary
from coach.services.shoes import refresh_shoes
from tests.sql_writes import recorded_writes

ACTIVE = ShoeSummary(uuid="a", name="Hoka Speedgoat", status="active", first_use=date(2026, 8, 25),
                     distance_m=318696.7, max_distance_m=344600.0)


def run(gid: int, day: date, km: float) -> ShoeActivitySummary:
    return ShoeActivitySummary(garmin_activity_id=gid, date=day, distance_m=km * 1000)


def test_first_refresh_stores_pairs_and_links(repo):
    g = FakeGarminClient(shoes=[ACTIVE], shoe_activities={"a": [run(1, date(2026, 12, 1), 10.0)]})
    assert refresh_shoes(repo, g) == "changed"
    assert [(s.uuid, s.distance_m, s.max_distance_m) for s in repo.shoes()] == [("a", 318696.7, 344600.0)]
    assert [(l.shoe_uuid, l.garmin_activity_id, l.distance_m) for l in repo.shoe_activities()] == [("a", 1, 10000.0)]


def test_unchanged_refresh_writes_nothing(repo):
    g = FakeGarminClient(shoes=[ACTIVE], shoe_activities={"a": [run(1, date(2026, 12, 1), 10.0)]})
    refresh_shoes(repo, g)
    with recorded_writes(repo.engine) as writes:
        assert refresh_shoes(repo, g) == "unchanged"
    assert writes == []


def test_list_failure_keeps_everything(repo):
    refresh_shoes(repo, FakeGarminClient(shoes=[ACTIVE]))
    assert refresh_shoes(repo, FakeGarminClient(fail_on={"shoes"})) == "failed"
    assert [s.uuid for s in repo.shoes()] == ["a"]


def test_activities_failure_leaves_pair_untouched(repo):
    refresh_shoes(repo, FakeGarminClient(shoes=[ACTIVE], shoe_activities={"a": [run(1, date(2026, 12, 1), 10.0)]}))
    newer = ACTIVE.model_copy(update={"distance_m": 330000.0})
    new_pair = ShoeSummary(uuid="b", name="ASICS Novablast 6", status="active", distance_m=17088.6)
    refresh_shoes(repo, FakeGarminClient(shoes=[newer, new_pair], fail_on={"shoe_activities"}))
    assert [(s.uuid, s.distance_m) for s in repo.shoes()] == [("a", 318696.7)]  # « b » attendra la prochaine synchro
    assert len(repo.shoe_activities()) == 1


def test_empty_activities_keep_links(repo):
    refresh_shoes(repo, FakeGarminClient(shoes=[ACTIVE], shoe_activities={"a": [run(1, date(2026, 12, 1), 10.0)]}))
    refresh_shoes(repo, FakeGarminClient(shoes=[ACTIVE], shoe_activities={}))
    assert len(repo.shoe_activities()) == 1


def test_retired_pair_read_once(repo):
    refresh_shoes(repo, FakeGarminClient(shoes=[ACTIVE]))
    retired = ACTIVE.model_copy(update={"status": "retired"})
    g = FakeGarminClient(shoes=[retired], shoe_activities={"a": [run(1, date(2026, 12, 1), 10.0)]})
    refresh_shoes(repo, g)  # passage à « retirée » : lue une dernière fois
    refresh_shoes(repo, g)  # déjà retirée : plus lue
    assert g.shoe_activity_calls == ["a"]
    assert repo.shoes()[0].status == "retired" and len(repo.shoe_activities()) == 1


def test_pair_gone_is_removed_with_links(repo):
    refresh_shoes(repo, FakeGarminClient(shoes=[ACTIVE], shoe_activities={"a": [run(1, date(2026, 12, 1), 10.0)]}))
    assert refresh_shoes(repo, FakeGarminClient(shoes=[])) == "changed"
    assert repo.shoes() == [] and repo.shoe_activities() == []


def test_refresh_keeps_hidden_alert(repo):
    refresh_shoes(repo, FakeGarminClient(shoes=[ACTIVE]))
    repo.hide_shoe_alert("a", 1)
    refresh_shoes(repo, FakeGarminClient(shoes=[ACTIVE.model_copy(update={"distance_m": 320000.0})]))
    s = repo.shoes()[0]
    assert (s.distance_m, s.alert_hidden_level, s.alert_hidden_max_m) == (320000.0, 1, 344600.0)


def test_hide_during_refresh_is_kept(repo):
    """« Masquer » cliqué pendant une synchro (lue avant les appels Garmin) : le masquage n'est pas écrasé."""
    refresh_shoes(repo, FakeGarminClient(shoes=[ACTIVE]))

    class HideMidway(FakeGarminClient):
        def shoe_activities(self, uuid):
            repo.hide_shoe_alert(uuid, 1)
            return super().shoe_activities(uuid)

    newer = ACTIVE.model_copy(update={"distance_m": 330000.0})
    assert refresh_shoes(repo, HideMidway(shoes=[newer])) == "changed"
    shoe = repo.shoes()[0]
    assert (shoe.distance_m, shoe.alert_hidden_level, shoe.alert_hidden_max_m) == (330000.0, 1, 344600.0)


def test_hide_unknown_pair(repo):
    assert repo.hide_shoe_alert("zz", 1) is None
