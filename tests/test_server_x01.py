import pytest
from starlette.testclient import TestClient

from breakfast.elimination import EliminationController
from breakfast.killer import KillerController
from breakfast.state import GameState
from breakfast.stats import StatsDB, StatsTracker
from breakfast.web import server
from breakfast.x01_game import X01Controller
from tests.test_target_battle import FakeMqttPub, hit, play


@pytest.fixture(autouse=True)
def no_start_delay(monkeypatch):
    monkeypatch.setattr("breakfast.x01_game.START_CALLS_DELAY_S", 0)


@pytest.fixture
def client(tmp_path):
    db = StatsDB(str(tmp_path / "s.db"))
    tracker = StatsTracker(db)
    state = GameState()

    def emit(data):
        state.update(data)
        tracker.process(data)

    x01 = X01Controller(emit, stats_db=db, on_change=server.push)
    elim = EliminationController(FakeMqttPub(), "autodarts", stats_db=db)
    killer = KillerController(FakeMqttPub(), "autodarts", stats_db=db)
    server.wire(state, elim, stats_tracker=tracker, killer_ctrl=killer, x01_ctrl=x01)
    yield TestClient(server.app), x01, elim, killer, state, db
    server.wire(None, None)


START = {"players": ["ana", "bo"], "bull_off": False}


def test_a_given_order_is_kept_when_asked_to(client):
    c, *_ = client
    players = ["ana", "bo", "cy", "di", "ed", "fy", "gu", "hi"]
    assert c.post("/api/x01/start", json={"players": players, "bull_off": False, "keep_order": True}).json() == {"ok": True}
    assert server._build_payload()["x01"]["order"] == players


def test_a_match_can_be_started_and_shows_up_in_the_state(client):
    c, x01, *_ = client
    assert server._build_payload()["x01"] == {"active": False}
    assert c.post("/api/x01/start", json=START).json() == {"ok": True}
    snap = server._build_payload()["x01"]
    assert snap["active"] and sorted(snap["order"]) == ["ana", "bo"] and snap["phase"] == "playing"   # drawn
    assert snap["rules"] == {"start": 501, "in_mode": "straight", "out_mode": "double", "legs": 1, "bull_off": False,
                             "max_rounds": None}
    assert [p["remaining"] for p in snap["players"]] == [501, 501]
    assert server._build_payload()["game"]["match_started"]


def test_the_options_reach_the_game(client):
    c, x01, *_ = client
    c.post("/api/x01/start", json={**START, "start": 301, "in_mode": "double", "out_mode": "master", "legs": 3})
    assert server._build_payload()["x01"]["setup"] == {
        "start": 301, "in_mode": "double", "out_mode": "master", "legs": 3, "bull_off": False, "max_rounds": None}


def test_names_are_trimmed_and_empty_ones_dropped(client):
    c, x01, *_ = client
    c.post("/api/x01/start", json={**START, "players": [" ana ", "", "bo", "  "]})
    assert sorted(x01.game.order) == ["ana", "bo"]


@pytest.mark.parametrize("body, message", [
    ({"players": []}, "at least 1"),
    ({"players": ["ana", "ana"]}, "only play once"),
    ({"players": ["ana"], "start": 1}, "start score"),
    ({"players": ["ana"], "in_mode": "x"}, "straight, double or master"),
    ({"players": ["ana"], "legs": 0}, "legs"),
])
def test_a_setup_that_cannot_be_played_comes_back_as_an_error(client, body, message):
    c, *_ = client
    assert message in c.post("/api/x01/start", json=body).json()["error"]


def test_a_game_that_is_running_blocks_the_start(client):
    c, x01, elim, killer, *_ = client
    c.post("/api/elimination/start", json={"players": ["ana", "bo"]})
    assert "Elimination" in c.post("/api/x01/start", json=START).json()["error"]
    assert x01.game is None


def test_a_running_match_blocks_the_other_games(client):
    c, x01, elim, killer, *_ = client
    c.post("/api/x01/start", json=START)
    assert "X01" in c.post("/api/elimination/start", json={"players": ["ana", "bo"]}).json()["error"]
    assert "X01" in c.post("/api/killer/start", json={"players": ["ana", "bo"]}).json()["error"]
    assert elim.game is None and killer.game is None


def test_a_finished_match_is_closed_by_the_start_of_another_game(client):
    c, x01, elim, killer, state, db = client
    c.post("/api/x01/start", json={**START, "start": 40})
    play(x01.game, hit(20, 2))
    assert x01.game.snapshot()["state"] == "finished"
    assert c.post("/api/elimination/start", json={"players": ["ana", "bo"]}).json() == {"ok": True}
    assert x01.game is None and not state.match_started


def test_undo_next_and_the_corrections_work_through_the_routes(client):
    c, x01, *_ = client
    c.post("/api/x01/start", json=START)
    x01.on_board_state(1, [hit(20, 1)])
    assert c.post("/api/x01/correct-dart", json={"dart": 1, "field": "T20"}).json() == {"ok": True}
    assert c.post("/api/x01/next").json() == {"ok": True}
    assert server._build_payload()["x01"]["players"][0]["remaining"] == 441
    assert c.post("/api/x01/correct-last-dart", json={"dart": 1, "field": "T19"}).json() == {"ok": True}
    assert server._build_payload()["x01"]["players"][0]["remaining"] == 444
    assert c.post("/api/x01/undo").json() == {"ok": True}       # the turn goes on at its second dart
    assert server._build_payload()["x01"]["players"][0]["remaining"] == 444
    assert c.post("/api/x01/undo").json() == {"ok": True}
    assert server._build_payload()["x01"]["players"][0]["remaining"] == 501
    assert c.post("/api/x01/undo").json() == {"error": "nothing to undo"}


def test_a_dart_entered_by_hand_shows_on_the_board_where_it_was_tapped(client):
    c, x01, elim, killer, state, db = client
    c.post("/api/x01/start", json=START)
    c.post("/api/x01/correct-dart", json={"dart": 1, "field": "T20", "x": 0.04, "y": 0.6})
    assert server._build_payload()["board_darts"] is None          # no board connection, the view still has the dart
    assert server._build_payload()["board_view"] == [{"n": 1, "field": "T20", "points": 60, "x": 0.04, "y": 0.6}]
    state.board_darts.set_connected(True)
    state.board_darts.update([{"segment": {"name": "S5", "number": 5, "multiplier": 1}, "coords": {"x": 0.1, "y": 0.2}}])
    shown = server._build_payload()["board_view"]          # the board reports a dart: it comes in as the second one
    assert [(d["n"], d["field"]) for d in shown] == [(1, "T20"), (2, "S5")]


def test_two_darts_entered_by_hand_and_a_real_one_are_numbered_by_their_place_in_the_turn(client):
    c, x01, elim, killer, state, db = client
    c.post("/api/x01/start", json=START)
    c.post("/api/x01/correct-dart", json={"dart": 1, "field": "S20", "x": 0.0, "y": 0.5})
    c.post("/api/x01/correct-dart", json={"dart": 2, "field": "S1", "x": 0.1, "y": 0.5})
    state.board_darts.set_connected(True)
    state.board_darts.update([{"segment": {"name": "T5", "number": 5, "multiplier": 3}, "coords": {"x": 0.1, "y": 0.2}}])
    shown = server._build_payload()["board_view"]
    assert [(d["n"], d["field"]) for d in shown] == [(1, "S20"), (2, "S1"), (3, "T5")]


def test_a_match_played_in_autodarts_shows_all_the_darts_of_its_turn(client):
    c, x01, elim, killer, state, db = client
    state.board_darts.set_connected(True)
    state.board_darts.update([{"segment": {"name": "T5", "number": 5, "multiplier": 3}, "coords": {"x": 0.1, "y": 0.2}}])
    state.cloud_darts = [{"n": 1, "field": "S20", "points": 20, "x": 0.0, "y": 0.5},
                         {"n": 2, "field": "S1", "points": 1, "x": 0.1, "y": 0.5},
                         {"n": 3, "field": "T5", "points": 15, "x": 0.1, "y": 0.2}]
    assert [d["n"] for d in server._build_payload()["board_view"]] == [1, 2, 3]
    state.cloud_darts = []                                  # the darts were pulled
    assert server._build_payload()["board_view"] == []
    state.cloud_darts = None                                # no such match: the board stream decides again
    assert [d["field"] for d in server._build_payload()["board_view"]] == ["T5"]


def test_a_dart_other_than_1_to_3_is_refused(client):
    c, *_ = client
    c.post("/api/x01/start", json=START)
    assert "must be" in c.post("/api/x01/correct-dart", json={"dart": 4, "field": "T20"}).json()["error"]
    assert "must be" in c.post("/api/x01/correct-last-dart", json={"dart": 0, "field": "T20"}).json()["error"]


def test_without_a_match_the_routes_say_so(client):
    c, *_ = client
    assert c.post("/api/x01/undo").json() == {"error": "no active or finished match"}
    assert c.post("/api/x01/next").json() == {"error": "no active match"}
    assert c.post("/api/x01/stop").json() == {"ok": True}


def test_stop_ends_the_match_for_the_screens(client):
    c, x01, elim, killer, state, db = client
    c.post("/api/x01/start", json=START)
    assert state.match_started
    c.post("/api/x01/stop")
    assert x01.game is None and not state.match_started
    assert server._build_payload()["x01"] == {"active": False}


def test_the_max_rounds_reach_the_game(client):
    c, x01, *_ = client
    c.post("/api/x01/start", json={**START, "max_rounds": 25})
    assert server._build_payload()["x01"]["setup"]["max_rounds"] == 25


def test_the_max_rounds_default_to_no_limit(client):
    c, x01, *_ = client
    c.post("/api/x01/start", json=START)
    assert server._build_payload()["x01"]["setup"]["max_rounds"] is None


def test_max_rounds_that_make_no_sense_come_back_as_an_error(client):
    c, *_ = client
    assert "max rounds" in c.post("/api/x01/start", json={**START, "max_rounds": 0}).json()["error"]


def test_a_bot_can_play_an_x01_match(client):
    c, x01, *_ = client
    x01.bots._spawn = lambda fn: None          # no bot plays during this test
    body = {**START, "players": ["ana", "bot 3"], "bots": {"bot 3": 3}}
    assert c.post("/api/x01/start", json=body).json() == {"ok": True}
    assert x01.bots.levels == {"bot 3": 3}
    assert {p["name"]: p["bot"] for p in server._build_payload()["x01"]["players"]} == {"ana": None, "bot 3": 3}


@pytest.mark.parametrize("bots, error", [
    ({"bot 3": 65}, "unknown bot level"),
    ({"Somebody": 3}, "a bot has to be one of the players"),
    ({"ana": 3}, "a bot cannot have the name of a player"),
])
def test_an_x01_bot_that_does_not_fit_is_refused(client, bots, error):
    c, x01, *_ = client
    c.post("/api/x01/stop")
    server._stats_db.upsert_player("ana")
    body = {**START, "players": ["ana", "bot 3"], "bots": bots}
    assert c.post("/api/x01/start", json=body).json() == {"error": error}
    assert not x01.match_active


def test_the_computer_cannot_play_x01_alone(client):
    c, *_ = client
    body = {**START, "players": ["bot 1", "bot 3"], "bots": {"bot 1": 1, "bot 3": 3}}
    assert c.post("/api/x01/start", json=body).json() == {"error": "at least one player has to be human"}


def test_a_dart_entered_again_after_an_undo_is_the_dart_undo_took_back(client):
    c, x01, *_ = client
    c.post("/api/x01/start", json=START)
    darts = [{**hit(20, 1), "coords": {"x": 0.1 * i, "y": 0.5}, "detection": {"cams": 3}} for i in range(3)]
    for i in range(3):
        x01.on_board_state(i + 1, darts[:i + 1])
    x01.on_board_state(0, [])                                     # pulled: the turn is over
    assert c.post("/api/x01/undo").json() == {"ok": True}         # the turn goes on without its third dart
    assert server._turn_throw(x01, 1)["coords"] == {"x": 0.1, "y": 0.5}
    assert server._turn_throw(x01, 2)["coords"] == {"x": 0.2, "y": 0.5}
    assert c.post("/api/x01/undo").json() == {"ok": True}         # and the second one, from the turn in progress
    assert server._turn_throw(x01, 1)["coords"] == {"x": 0.1, "y": 0.5}
    assert server._turn_throw(x01, 0)["coords"] == {"x": 0.0, "y": 0.5}
