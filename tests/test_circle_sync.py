"""CircleSync with a stand-in for the relay: what happens when it is not reachable, refuses a record or has records that
cannot be read. The whole way of a match through the real relay is in test_circle_e2e.py."""

import pytest

from breakfast.circle_sync import MAX_TRIES, CircleSync
from breakfast.locations import LocationError
from breakfast.stats import StatsDB


class Relay:
    """A location as CircleSync sees it: the status and `call`, answered from a script."""

    def __init__(self):
        self.calls = []
        self.fail = None             # a LocationError to raise for PUT /circle/records
        self.records = []
        self.mappings = [{"location_id": "loc-1", "location_name": "Home", "local_name": "anna", "player_id": "p-1"}]
        self.refetch = 0
        self.own = [{"local_name": "anna", "player_id": "p-1"}]      # the mappings of this site
        self.profiles = []                                           # [{player_id, field, value, at}] the relay holds
        self.profile_error = None
        self.forgotten = False
        self.state_error = None                                      # a LocationError for every call

    def status(self):
        return {"registered": not self.forgotten, "id": "loc-1", "name": "Home"}

    def forget(self):
        self.forgotten = True

    def call(self, method, path, body=None):
        self.calls.append((method, path.split("?")[0], body))
        if self.state_error:
            raise self.state_error
        if path == "/circle/state":
            return {"approved": True}
        if path == "/circle/config":
            return {"approved": True, "refetch": self.refetch, "circle_players": [], "mappings": self.own, "profiles": self.profiles, "site_mappings": self.mappings}
        if path == "/circle/profile":
            if self.profile_error:
                raise self.profile_error
            return {"updated": 1}
        if method == "PUT" and self.fail:
            raise self.fail
        if method == "PUT":
            return {}
        if path.startswith("/circle/records?"):
            return {"records": self.records, "next": self.records[-1]["seq"] if self.records else 0}
        raise AssertionError(path)


@pytest.fixture
def setup(tmp_path):
    db = StatsDB(str(tmp_path / "stats.db"))
    relay = Relay()
    sync = CircleSync(db, relay, tmp_path / "config.toml", "1.9.0")
    db.on_match_closed, db.on_match_deleted = sync.match_closed, sync.match_deleted
    return db, relay, sync


def _finish(db, match_id):
    db.open_match(match_id, "X01", 501)
    db.insert_turn(match_id, "anna", 1, 1, 501, 60, False, False, [("T20", 60, 441)])
    db.set_winner(match_id, "anna")
    db.close_match(match_id)


def _puts(relay):
    return [c for c in relay.calls if c[0] == "PUT" and c[1].startswith("/circle/records/")]


def test_an_unreachable_relay_keeps_the_match_in_the_outbox(setup):
    db, relay, sync = setup
    _finish(db, "m-1")
    relay.fail = LocationError("the relay is not reachable")
    status = sync.run_once()
    assert status["pending"] == 1 and "not reachable" in status["error"] and status["pushed"] == 0
    relay.fail = None
    status = sync.run_once()
    assert status["pending"] == 0 and status["pushed"] == 1 and status["error"] is None
    assert len(_puts(relay)) == 2 and _puts(relay)[1][1] == "/circle/records/m-1/1"


def test_a_match_the_relay_will_not_take_is_dropped(setup):
    db, relay, sync = setup
    _finish(db, "m-1")
    relay.fail = LocationError("no player of this match is in the circle", 422)
    status = sync.run_once()
    assert status["pending"] == 0 and status["pushed"] == 0 and status["error"] is None
    db.delete_match("m-1")
    assert sync.status()["pending"] == 0                   # it was never sent, so there is nothing to take away


def test_a_match_is_given_up_after_many_failed_tries(setup):
    db, relay, sync = setup
    _finish(db, "m-1")
    relay.fail = LocationError("the relay is not reachable")
    for _ in range(MAX_TRIES):
        sync.run_once()
    assert sync.status()["pending"] == 0


def test_a_mode_without_a_record_is_not_sent(setup):
    db, relay, sync = setup
    db.open_match("w-1", "Warm-up", 0)
    db.close_match("w-1")
    status = sync.run_once()
    assert status["pending"] == 0 and _puts(relay) == []


def test_a_record_that_cannot_be_read_does_not_block_the_next_ones(setup):
    db, relay, sync = setup
    good = {"record_version": 1, "game_mode": "X01", "match_id": "r-2", "revision": 1, "deleted": True, "origin": {"id": "o", "name": "Far"}}
    entries = [{"seq": 1, "match_id": "r-1", "origin": {"id": "o"}}, {"seq": 2, "match_id": "r-2", "origin": {"id": "o"}}]
    relay.records = entries
    answers = {"/circle/records/r-1": {"record": {"record_version": 99}}, "/circle/records/r-2": {"record": good}}
    original = relay.call
    relay.call = lambda m, p, b=None: answers[p] if p in answers else original(m, p, b)
    status = sync.run_once()
    assert status["error"] is None and sync._load()["cursor"] == 2


def test_an_installation_without_a_location_queues_nothing(tmp_path):
    from breakfast.locations import Locations
    db = StatsDB(str(tmp_path / "stats.db"))
    sync = CircleSync(db, Locations(tmp_path / "config.toml"), tmp_path / "config.toml", "1.9.0")
    db.on_match_closed = sync.match_closed
    _finish(db, "m-1")
    status = sync.status()
    assert status["registered"] is False and status["pending"] == 0
    assert sync.run_once()["pushed"] == 0


def test_the_api_shows_the_state_and_switches_the_sync(tmp_path):
    from starlette.testclient import TestClient
    from breakfast.stats import StatsTracker
    from breakfast.web import server
    server.wire(None, None, stats_tracker=StatsTracker(StatsDB(str(tmp_path / "stats.db"))), config_path=str(tmp_path / "config.toml"))
    try:
        client = TestClient(server.app)
        state = client.get("/api/circle").json()
        assert state["available"] is True and state["enabled"] is True and state["registered"] is False
        assert client.post("/api/circle/enabled", json={"enabled": False}).json()["enabled"] is False
        assert client.get("/api/circle").json()["enabled"] is False
        assert client.post("/api/circle/sync").json()["ok"] is True
        assert client.post("/api/circle/send-all").json()["queued"] == 0         # not registered: nothing to queue
    finally:
        server.wire(None, None)


def test_an_imported_match_earns_achievements_silently(tmp_path):
    from breakfast import achievements as ach
    from breakfast.match_record import export_record
    far = StatsDB(str(tmp_path / "far.db"))
    far.open_match("m-1", "X01", 501)
    far.insert_turn("m-1", "ana", 1, 1, 501, 120, False, False, [("S20", 20, 481), ("50", 50, 431), ("S1", 1, 430)])
    far.insert_turn("m-1", "bo", 1, 2, 501, 20, False, False, [("S20", 20, 481)])
    far.record_leg_win("m-1", 1, "ana")
    far.set_winner("m-1", "ana")
    far.close_match("m-1")
    record = export_record(far, "m-1", {"id": "far-id", "name": "Far"})

    home = StatsDB(str(tmp_path / "home.db"))
    home.set_achievements_start("2000-01-01T00:00:00+00:00")
    earned = []
    ach.AchievementEngine(home, definitions=(ach.BY_ID["bullseye"],), on_earned=earned.append).attach()
    relay = Relay()
    sync = CircleSync(home, relay, tmp_path / "config.toml", "1.9.0")
    config = {"site_mappings": [{"location_id": "far-id", "location_name": "Far", "local_name": "ana", "player_id": "p1"}],
              "mappings": [{"local_name": "anna", "player_id": "p1"}]}
    relay.call = lambda method, path, body=None: {"record": record}
    sync._import({"match_id": "m-1", "origin": {"id": "far-id"}}, config, {})
    assert {(r["player"], r["achievement_id"]) for r in home._conn.execute("SELECT player, achievement_id FROM achievements_earned")} == {("anna", "bullseye")}
    assert earned == []                                       # nothing is announced
    assert home._conn.execute("SELECT COUNT(*) FROM achievements_earned WHERE player = 'bo@far'").fetchone()[0] == 0


def test_an_imported_match_counts_before_the_achievements_start_and_stays_after_a_local_match(tmp_path):
    from breakfast import achievements as ach
    from breakfast.match_record import export_record
    far = StatsDB(str(tmp_path / "far.db"))
    far.open_match("m-1", "X01", 501)
    far.insert_turn("m-1", "ana", 1, 1, 501, 120, False, False, [("S20", 20, 481), ("50", 50, 431), ("S1", 1, 430)])
    far.record_leg_win("m-1", 1, "ana")
    far.set_winner("m-1", "ana")
    far.close_match("m-1")
    record = export_record(far, "m-1", {"id": "far-id", "name": "Far"})

    home = StatsDB(str(tmp_path / "home.db"))
    home.set_achievements_start("2999-01-01T00:00:00+00:00")    # the match started long before
    engine = ach.AchievementEngine(home, definitions=(ach.BY_ID["bullseye"],)).attach()
    relay = Relay()
    sync = CircleSync(home, relay, tmp_path / "config.toml", "1.9.0")
    config = {"site_mappings": [{"location_id": "far-id", "location_name": "Far", "local_name": "ana", "player_id": "p1"}],
              "mappings": [{"local_name": "anna", "player_id": "p1"}]}
    relay.call = lambda method, path, body=None: {"record": record}
    sync._import({"match_id": "m-1", "origin": {"id": "far-id"}}, config, {})
    earned = lambda: {(r["player"], r["achievement_id"]) for r in home._conn.execute("SELECT player, achievement_id FROM achievements_earned")}
    assert earned() == {("anna", "bullseye")}
    home.open_match("local", "X01", 501)
    home.insert_turn("local", "anna", 1, 1, 501, 3, False, False, [("S1", 1, 500), ("S1", 1, 499), ("S1", 1, 498)])
    home.close_match("local")
    engine.evaluate_match("local")
    assert earned() == {("anna", "bullseye")}                   # a local match does not take it back


def test_imported_matches_stored_before_get_their_achievements_once(tmp_path):
    from breakfast import achievements as ach
    from breakfast.match_record import export_record, import_record
    far = StatsDB(str(tmp_path / "far.db"))
    far.open_match("m-1", "X01", 501)
    far.insert_turn("m-1", "ana", 1, 1, 501, 120, False, False, [("S20", 20, 481), ("50", 50, 431), ("S1", 1, 430)])
    far.record_leg_win("m-1", 1, "ana")
    far.set_winner("m-1", "ana")
    far.close_match("m-1")
    record = export_record(far, "m-1", {"id": "far-id", "name": "Far"})

    home = StatsDB(str(tmp_path / "home.db"))
    home.set_achievements_start("2999-01-01T00:00:00+00:00")
    import_record(home, record, {"ana": "anna"})              # stored by a version that did not look at it
    earned = lambda: {(r["player"], r["achievement_id"]) for r in home._conn.execute("SELECT player, achievement_id FROM achievements_earned")}
    assert earned() == set()

    engine = ach.AchievementEngine(home, definitions=(ach.BY_ID["bullseye"],)).attach()
    sync = CircleSync(home, Relay(), tmp_path / "config.toml", "1.9.0")
    sync.run_once()
    assert earned() == {("anna", "bullseye")}
    home._conn.execute("DELETE FROM achievements_earned")
    home._conn.commit()
    sync.run_once()
    assert earned() == set()                                  # done once, not on every round
    assert engine.backfill_imported() == 0


def test_a_match_without_a_player_of_the_circle_is_not_sent(setup):
    db, relay, sync = setup
    relay.mappings = []
    _finish(db, "m-1")
    status = sync.run_once()
    assert status["pending"] == 0 and _puts(relay) == []


def test_send_all_queues_the_history_once_and_a_mapping_made_later_gets_it_sent(setup):
    db, relay, sync = setup
    relay.mappings = []
    for n in range(3):
        _finish(db, f"m-{n}")
    db.open_match("open", "X01", 501)                     # not finished: not queued
    sync.run_once()
    assert sync.status()["pending"] == 0
    relay.mappings = [{"location_id": "loc-1", "location_name": "Home", "local_name": "anna", "player_id": "p-1"}]
    assert sync.send_all() == 3
    assert sync.send_all() == 0                           # already in the outbox
    status = sync.run_once()
    assert status["pending"] == 0 and status["pushed"] == 3
    assert sync.send_all() == 0                           # sent, nothing newer


def test_a_limit_of_the_relay_pauses_the_outbox_without_losing_anything(setup):
    db, relay, sync = setup
    clock = {"t": 1000.0}
    sync._now = lambda: clock["t"]
    for n in range(3):
        _finish(db, f"m-{n}")
    relay.fail = LocationError("too many records today", 429)
    status = sync.run_once()
    assert status["pending"] == 3 and status["error"] is None and status["paused_until"] == 1000 + 3600
    assert len(_puts(relay)) == 1                         # one try, then it waits
    sync.run_once()
    assert len(_puts(relay)) == 1                         # still waiting
    relay.fail = None
    clock["t"] += 3601
    status = sync.run_once()
    assert status["pending"] == 0 and status["pushed"] == 3 and status["paused_until"] is None


def test_a_large_outbox_goes_out_in_rounds(setup, monkeypatch):
    import breakfast.circle_sync as module
    monkeypatch.setattr(module, "PUSH_ROUND", 2)
    db, relay, sync = setup
    for n in range(5):
        _finish(db, f"m-{n}")
    assert sync.run_once()["pending"] == 3 and sync._more is True
    assert sync.run_once()["pending"] == 1
    assert sync.run_once()["pending"] == 0 and sync._more is False


def test_the_admin_can_make_a_site_fetch_everything_again(setup):
    db, relay, sync = setup
    relay.records = [{"seq": 1, "match_id": "r-1", "revision": 1, "deleted": True, "origin": {"id": "o"}}]
    sync.run_once()
    assert sync._load()["cursor"] == 1
    relay.calls.clear()
    sync.run_once()
    assert [c for c in relay.calls if c[1] == "/circle/records"][0][1:] == ("/circle/records", None)
    relay.refetch = 1
    sync._update(cursor=7)
    sync.run_once()
    assert sync._load()["refetch_seen"] == 1 and sync._load()["cursor"] == 1      # started at 0 again, read the list again
    paths = [c[1] for c in relay.calls]
    assert paths.count("/circle/records") >= 2


def test_a_location_the_relay_removed_resets_its_connection_and_keeps_local_data(setup):
    db, relay, sync = setup
    _finish(db, "m-1")
    sync._update(cursor=7, scenes_cursor=3, achievements_cursor=2, scenes_sent={"s": "h"}, sounds_sent=["a"], achievements_sent={"x": "h"},
                 refetch_seen=2, pull_until=2e12, shared_until=2e12, shared_error="old", foreign={"f-1": 1})
    assert sync._load()["outbox"]
    relay.state_error = LocationError("unknown location", 401, "unknown_location")
    status = sync.run_once()
    state = sync._load()
    assert relay.forgotten and status["registered"] is False and sync.removed()
    assert state["outbox"] == {} and state["cursor"] == 0 and state["scenes_cursor"] == 0 and state["achievements_cursor"] == 0
    assert state["scenes_sent"] == {} and state["sounds_sent"] == [] and state["achievements_sent"] == {}
    assert state["refetch_seen"] == 0 and state["pull_until"] is None and state["shared_until"] is None and state["shared_error"] is None
    assert "removed in Breakfast Cloud" in status["error"]
    assert state["foreign"] == {"f-1": 1}
    assert db._conn.execute("SELECT COUNT(*) FROM matches WHERE match_id = ?", ("m-1",)).fetchone()[0] == 1      # matches stay


def test_registering_again_clears_the_reset_notice(setup):
    db, relay, sync = setup
    relay.state_error = LocationError("unknown location", 401, "unknown_location")
    sync.run_once()
    assert sync.removed()
    relay.state_error, relay.forgotten = None, False
    sync.run_once()
    assert not sync.removed() and sync.status()["error"] is None


@pytest.mark.parametrize("error", [LocationError("not signed correctly", 401), LocationError("unknown location", 401), LocationError("down", 503)])
def test_a_bad_signature_and_other_errors_reset_nothing(setup, error):
    db, relay, sync = setup
    _finish(db, "m-1")
    sync._update(cursor=7)
    relay.state_error = error
    sync.run_once()
    assert not relay.forgotten and not sync.removed()
    assert sync._load()["cursor"] == 7 and sync._load()["outbox"]
    assert sync.status()["error"] == str(error)


def test_a_record_already_here_is_not_fetched_again(setup):
    db, relay, sync = setup
    _finish(db, "m-1")
    revision = db._conn.execute("SELECT revision FROM matches WHERE match_id = 'm-1'").fetchone()[0]
    relay.records = [{"seq": 1, "match_id": "m-1", "revision": revision, "deleted": False, "origin": {"id": "o"}},
                     {"seq": 2, "match_id": "gone", "revision": 1, "deleted": True, "origin": {"id": "o"}}]
    sync.run_once()
    assert not [c for c in relay.calls if c[0] == "GET" and c[1].startswith("/circle/records/")]


def test_a_limit_while_fetching_pauses_the_fetch(setup):
    db, relay, sync = setup
    sync._now = lambda: 5000.0
    relay.records = [{"seq": 1, "match_id": "r-1", "revision": 1, "deleted": False, "origin": {"id": "o"}}]
    original = relay.call

    def call(method, path, body=None):
        if path.startswith("/circle/records/"):
            raise LocationError("too many requests", 429)
        return original(method, path, body)
    relay.call = call
    status = sync.run_once()
    assert status["paused_until"] == 5000 + 3600 and status["error"] is None and sync._load()["cursor"] == 0


# ── the profiles of the circle players ───────────────────────────────────────

def _profile_puts(relay):
    return [c[2]["players"] for c in relay.calls if c[1] == "/circle/profile"]


def test_a_color_set_here_is_sent_once(setup):
    db, relay, sync = setup
    db.upsert_player("anna")
    db.set_player_color("anna", "#ff8800")
    sync.run_once()
    assert _profile_puts(relay) == [[{"name": "anna", "color": "#ff8800"}]]
    sync.run_once()
    assert len(_profile_puts(relay)) == 1                   # nothing changed since


def test_a_color_changed_at_the_relay_is_taken_over(setup):
    db, relay, sync = setup
    db.upsert_player("anna")
    relay.profiles = [{"player_id": "p-1", "field": "color", "value": "#00aa00", "at": 1}]
    sync.run_once()
    assert db.player_colors() == {"anna": "#00aa00"} and _profile_puts(relay) == []
    relay.profiles = [{"player_id": "p-1", "field": "color", "value": None, "at": 2}]   # cleared elsewhere
    sync.run_once()
    assert db.player_colors() == {}


def test_a_color_changed_on_both_sides_keeps_the_local_one_and_sends_it(setup):
    db, relay, sync = setup
    db.upsert_player("anna")
    db.set_player_color("anna", "#111111")
    sync.run_once()                                         # both sides agree on #111111 from here
    db.set_player_color("anna", "#222222")
    relay.profiles = [{"player_id": "p-1", "field": "color", "value": "#333333", "at": 5}]
    sync.run_once()
    assert db.player_colors() == {"anna": "#222222"}
    assert _profile_puts(relay)[-1] == [{"name": "anna", "color": "#222222"}]


def test_a_voice_entry_travels_both_ways_and_the_files_follow(tmp_path):
    from breakfast import voicepack_overlay as vo
    db = StatsDB(str(tmp_path / "stats.db"))
    relay = Relay()
    changed = []
    sync = CircleSync(db, relay, tmp_path / "config.toml", "1.9.0", voice_packs=lambda: ["ryan"],
                      on_voice=lambda pack, name: changed.append((pack, name)))
    db.upsert_player("anna")
    relay.profiles = [{"player_id": "p-1", "field": "voice:ryan", "value": {"variants": ["Anna", "Annie"]}, "at": 1},
                      {"player_id": "p-1", "field": "voice:leni", "value": {"variants": ["Ana"]}, "at": 1}]
    sync.run_once()
    path = vo.overlay_path(tmp_path, "ryan")
    assert vo.read_entries(path) == {"anna": {"variants": ["Anna", "Annie"]}}
    assert changed == [("ryan", "anna")]                    # leni: no plan here, so nothing is stored for it
    assert not vo.overlay_path(tmp_path, "leni").exists() and _profile_puts(relay) == []

    from breakfast import voicepack_editor as ve
    ve.write_overlay(path, {"anna": {"variants": ["Anna", "Ana"]}})
    relay.profiles = relay.profiles[:1]
    sync.run_once()
    assert _profile_puts(relay) == [[{"name": "anna", "voice": {"ryan": {"variants": ["Anna", "Ana"]}}}]]
    assert changed == [("ryan", "anna")]                    # sending an own change touches no file


def test_a_relay_without_profiles_does_not_stop_the_matches(setup):
    db, relay, sync = setup
    db.upsert_player("anna")
    db.set_player_color("anna", "#ff8800")
    relay.profile_error = LocationError("not found", 404)
    _finish(db, "m-1")
    status = sync.run_once()
    assert status["error"] is None and status["pushed"] == 1
    relay.profile_error = None
    sync.run_once()
    assert _profile_puts(relay)[-1] == [{"name": "anna", "color": "#ff8800"}]       # sent as soon as the relay can take it


def test_a_match_the_other_site_delivered_first_is_not_queued_again(setup):
    db, relay, sync = setup
    _finish(db, "m-1")
    relay.fail = LocationError("that match belongs to another site", 403)
    status = sync.run_once()
    assert status["pending"] == 0 and status["pushed"] == 0
    assert sync.send_all() == 0                             # "send all" leaves it alone
    sync.match_closed("m-1")                                # so does a second close
    assert sync.status()["pending"] == 0
    assert len(_puts(relay)) == 1
    relay.fail = None
    db.delete_match("m-1")
    _finish(db, "m-1")                                      # a deleted match is a new one
    assert sync.status()["pending"] == 1


def test_another_refusal_with_403_is_not_remembered(setup):
    db, relay, sync = setup
    _finish(db, "m-1")
    relay.fail = LocationError("this site is not approved by the admin yet", 403)
    sync.run_once()
    relay.fail = None
    assert sync.send_all() == 1


def _online_guest(db, relay, match_id="m-1"):
    """A match played online with ben of another site: he is stored as a guest, and the admin mapped him."""
    relay.mappings += [{"location_id": "loc-2", "location_name": "Club", "local_name": "ben", "player_id": "p-2"}]
    relay.own += [{"local_name": "ben", "player_id": "p-2"}]
    guest = db.guest_name("ben", "Club")
    db.open_match(match_id, "Elimination", 5)
    db.record_elimination_result(match_id, [("anna", 2, None), (guest, 1, 3)])
    db.set_winner(match_id, guest)
    db.close_match(match_id)
    return guest


def test_a_guest_of_an_online_match_becomes_the_local_player_he_is_mapped_to(setup):
    db, relay, sync = setup
    guest = _online_guest(db, relay)
    db.record_elimination_result("old", [("ben", 1, 2)])      # a match of the local ben
    sync.run_once()
    assert guest not in db.guest_names()
    assert db.win_counts().get("ben") == 2 and guest not in db.win_counts()


def test_a_guest_stays_while_a_game_is_in_play(tmp_path):
    db = StatsDB(str(tmp_path / "stats.db"))
    relay = Relay()
    playing = [True]                                          # a game in play that is not saved (an online match)
    sync = CircleSync(db, relay, tmp_path / "config.toml", "1.9.0", busy=lambda: playing[0])
    guest = _online_guest(db, relay)
    db.record_elimination_result("old", [("ben", 1, 2)])
    sync.run_once()
    assert guest in db.guest_names()
    playing[0] = False
    sync.run_once()
    assert guest not in db.guest_names()


def test_a_guest_without_a_local_player_stays_a_guest(setup):
    db, relay, sync = setup
    guest = _online_guest(db, relay)                          # no local ben is stored: nothing to merge into
    sync.run_once()
    assert guest in db.guest_names()


def test_a_guest_that_cannot_be_merged_is_logged_once(setup, caplog):
    db, relay, sync = setup
    guest = _online_guest(db, relay)
    db.record_elimination_result("m-1", [("ben", 1, 2)])     # the local ben in the same match: no merge
    with caplog.at_level("INFO", logger="breakfast.circle_sync"):
        sync.run_once()
        sync.run_once()
    assert guest in db.guest_names()
    assert sum("stays a guest of its own" in r.getMessage() for r in caplog.records) == 1


def test_the_matches_of_an_adopted_guest_are_evaluated_for_him(setup):
    db, relay, sync = setup
    _online_guest(db, relay)
    db.record_elimination_result("old", [("ben", 1, 2)])

    class Engine:
        seen = []

        def evaluate_imported(self, match_id):
            self.seen.append(match_id)

        def backfill_imported(self):
            return 0

    db.achievement_engine = Engine()
    sync.run_once()
    assert Engine.seen == ["m-1"]                             # the finished online match, once
    sync.run_once()
    assert Engine.seen == ["m-1"]
