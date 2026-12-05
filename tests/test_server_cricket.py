import pytest
from starlette.testclient import TestClient

from breakfast.cricket import CricketController
from breakfast.elimination import EliminationController
from breakfast.killer import KillerController
from breakfast.stats import StatsDB, StatsTracker
from breakfast.web import server
from tests.test_target_battle import FakeMqttPub, hit, play


@pytest.fixture
def client(tmp_path):
    db = StatsDB(str(tmp_path / "s.db"))
    cricket = CricketController(FakeMqttPub(), "autodarts", stats_db=db, on_change=server.push)
    killer = KillerController(FakeMqttPub(), "autodarts", stats_db=db)
    elim = EliminationController(FakeMqttPub(), "autodarts", stats_db=db)
    server.wire(None, elim, stats_tracker=StatsTracker(db), killer_ctrl=killer, cricket_ctrl=cricket)
    yield TestClient(server.app), cricket, killer, db
    server.wire(None, None)


START = {"players": ["anna", "ben"], "bull_off": False}


def test_a_game_starts_and_shows_up_in_the_state(client):
    c, cricket, *_ = client
    assert server._build_payload()["cricket"] == {"active": False}
    assert c.post("/api/cricket/start", json=START).json() == {"ok": True}
    snap = server._build_payload()["cricket"]
    assert snap["active"] and [s["name"] for s in snap["sides"]] == ["anna", "ben"]
    assert snap["rules"] == {"variant": "standard", "legs": 1, "bull_off": False, "max_rounds": None, "teams": None,
                             "players": ["anna", "ben"]}
    assert server._running_game() == {"mode": "Cricket", "resumable": True}


def test_teams_and_options_reach_the_game(client):
    c, cricket, *_ = client
    res = c.post("/api/cricket/start", json={"teams": [["anna", "ben"], ["carl", "tom"]], "variant": "tactics",
                                             "legs": 3, "max_rounds": 20, "bull_off": False}).json()
    assert res == {"ok": True}
    snap = server._build_payload()["cricket"]
    assert snap["teams"] and snap["sides"][0]["name"] == "anna & ben"
    assert snap["numbers"][-2] == 10 and snap["legs"] == 3 and snap["max_rounds"] == 20


def test_uneven_teams_and_bots_in_teams_are_refused(client):
    c, cricket, *_ = client
    assert "error" in c.post("/api/cricket/start", json={"teams": [["anna", "ben"], ["carl"]]}).json()
    assert "error" in c.post("/api/cricket/start", json={"teams": [["anna", "ben"], ["carl", "tom"]],
                                                         "bots": {"anna": 3}}).json()
    assert cricket.game is None


def test_another_game_blocks_the_start_and_cricket_blocks_others(client):
    c, cricket, killer, _ = client
    c.post("/api/cricket/start", json=START)
    res = c.post("/api/killer/start", json={"players": ["anna", "ben"]}).json()
    assert res == {"error": "a Cricket game is running, cancel it first"}
    c.post("/api/cricket/stop")
    killer.start(["anna", "ben"], bull_off=False, throw_numbers=False)
    assert c.post("/api/cricket/start", json=START).json() == {"error": "a Killer game is running, cancel it first"}


def test_undo_next_and_corrections(client):
    c, cricket, *_ = client
    c.post("/api/cricket/start", json=START)
    play(cricket.game, hit(20, 1), hit(19, 1), hit(18, 1))
    assert c.post("/api/cricket/correct-last-dart", json={"dart": 3, "field": "T18"}).json() == {"ok": True}
    assert cricket.game.marks[0]["18"] == 3
    assert c.post("/api/cricket/next").json() == {"ok": True}
    assert cricket.game.current_player == "anna"
    assert c.post("/api/cricket/undo").json() == {"ok": True}
    assert cricket.game.current_player == "ben"          # his turn is open again with the first two misses
    assert c.post("/api/cricket/next").json() == {"ok": True}
    cricket.game.on_board_state(1, [hit(20, 1)])
    assert c.post("/api/cricket/correct-dart", json={"dart": 1, "field": "D20"}).json() == {"ok": True}
    assert cricket.game.marks[0]["20"] == 3            # one from her first turn, two from the double


def test_the_bull_off_dart_by_hand(client):
    c, cricket, *_ = client
    c.post("/api/cricket/start", json={**START, "bull_off": True})
    assert c.post("/api/cricket/throw-dart", json={"dart": 1, "field": "S1"}).json() == {"ok": True}
    assert c.post("/api/cricket/throw-dart", json={"dart": 1, "field": "50"}).json() == {"ok": True}
    assert cricket.game.phase == "playing" and cricket.game.current_player == "ben"


def test_the_values_a_stream_deck_key_shows(client):
    c, cricket, *_ = client
    c.post("/api/cricket/start", json={**START, "bull_off": True})
    assert server._game_values() is None                  # not in the bull-off
    c.post("/api/cricket/throw-dart", json={"dart": 1, "field": "S1"})
    c.post("/api/cricket/throw-dart", json={"dart": 1, "field": "50"})
    up = cricket.game.current_player
    play(cricket.game, hit(20, 3), hit(20, 2), hit(25, 1))
    values = server._game_values()
    assert values["player"] != up and values["points"] == 0 and values["open"] == "20 19 18 17 16 15 B"
    play(cricket.game, hit(19, 3))
    assert server._game_values() == {"player": up, "points": 40, "open": "19 18 17 16 15 B", "darts": 0, "round": 2}
