import pytest
from starlette.testclient import TestClient

from breakfast.elimination import EliminationController
from breakfast.state import GameState
from breakfast.stats import StatsDB, StatsTracker
from breakfast.tournament import TournamentController
from breakfast.web import server
from breakfast.x01_game import X01Controller
from tests.test_target_battle import FakeMqttPub, MISS, hit, play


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
    tour = TournamentController(x01, stats_db=db, on_change=server.push, next_delay=0)
    elim = EliminationController(FakeMqttPub(), "breakfast", stats_db=db)
    server.wire(state, elim, stats_tracker=tracker, x01_ctrl=x01, tournament_ctrl=tour)
    yield TestClient(server.app), x01, tour, elim, db
    server.wire(None, None)


START = {"seats": ["ana", "bo", "cy", None], "start": 2}


def begin(c, body):
    """Start a tournament without practice throws and its first match. Returns the answer to the start."""
    res = c.post("/api/tournament/start", json={"practice": False, **body})
    c.post("/api/tournament/next")
    return res


def win(x01, who):
    if x01.game.phase == "bull_off":
        for k in range(len(x01.game.order)):
            play(x01.game, hit(25, 1, x=0.2 + 0.1 * k, y=0.0))
    while x01.game.snapshot()["state"] == "playing":
        play(x01.game, hit(1, 2) if x01.game.snapshot()["current_player"] == who else MISS)


def test_the_draw_gives_every_player_a_seat_and_stores_nothing(client):
    c, x01, tour, *_ = client
    seats = c.post("/api/tournament/draw", json={"players": ["a", " b ", "c", "", "d", "e"]}).json()["seats"]
    assert sorted(s for s in seats if s) == ["a", "b", "c", "d", "e"] and len(seats) == 8
    assert not tour.running


def test_a_draw_of_one_player_is_an_error(client):
    c, *_ = client
    assert "at least 2" in c.post("/api/tournament/draw", json={"players": ["a"]}).json()["error"]


def test_a_tournament_starts_and_shows_up_in_the_state(client):
    c, x01, tour, *_ = client
    assert server._build_payload()["tournament"] == {"active": False, "paused": []}
    assert c.post("/api/tournament/start", json=START).json() == {"ok": True}
    snap = server._build_payload()["tournament"]
    assert snap["active"] and snap["phase"] == "idle" and snap["config"]["start"] == 2 and x01.game is None
    assert [m["bye"] for m in snap["rounds"][0]] == [False, True]
    assert c.post("/api/tournament/next").json() == {"ok": True}
    assert tour.phase == "practice" and x01.game is None              # on by default
    assert c.post("/api/tournament/back").json() == {"ok": True} and tour.phase == "idle"
    assert "error" in c.post("/api/tournament/begin").json() and "error" in c.post("/api/tournament/back").json()
    c.post("/api/tournament/next")
    assert c.post("/api/tournament/begin").json() == {"ok": True}
    assert sorted(x01.game.order) == ["ana", "bo"] and server._build_payload()["x01"]["active"]


def test_a_setup_that_cannot_be_played_comes_back_as_an_error(client):
    c, *_ = client
    assert "power of two" in c.post("/api/tournament/start", json={"seats": ["a", "b", "c"]}).json()["error"]
    assert "bye cannot face a bye" in c.post("/api/tournament/start", json={"seats": ["a", "b", None, None]}).json()["error"]
    assert "start score" in c.post("/api/tournament/start", json={**START, "start": 1}).json()["error"]


def test_the_tournament_is_played_through_the_routes(client):
    c, x01, tour, elim, db = client
    begin(c, START)
    win(x01, "bo")
    assert server._build_payload()["tournament"]["pending"]["winner"] == "bo"
    assert c.post("/api/tournament/next").json() == {"ok": True}
    snap = server._build_payload()["tournament"]
    assert snap["current"] == {"round": 1, "index": 0} and sorted(x01.game.order) == ["bo", "cy"]
    win(x01, "cy")
    c.post("/api/tournament/next")
    snap = server._build_payload()["tournament"]
    assert snap["phase"] == "finished" and snap["winner"] == "cy"
    assert c.post("/api/tournament/close").json() == {"ok": True}
    assert server._build_payload()["tournament"] == {"active": False, "paused": []}
    history = c.get("/api/tournament/history").json()
    assert [(h["status"], h["winner"]) for h in history] == [("finished", "cy")]
    assert sorted(history[0]["players"]) == ["ana", "bo", "cy"]


def test_abort_ends_it_and_frees_the_board(client):
    c, x01, tour, elim, db = client
    c.post("/api/tournament/start", json=START)
    assert c.post("/api/tournament/abort").json() == {"ok": True}
    assert not tour.running and x01.game is None
    assert c.get("/api/tournament/history").json()[0]["status"] == "aborted"
    assert c.post("/api/tournament/abort").json() == {"error": "no tournament is running"}
    assert c.post("/api/elimination/start", json={"players": ["ana", "bo"]}).json() == {"ok": True}


def test_a_running_tournament_blocks_everything_else(client):
    c, x01, tour, elim, db = client
    begin(c, START)
    assert "tournament is already running" in c.post("/api/tournament/start", json=START).json()["error"]
    assert "tournament is running" in c.post("/api/x01/start", json={"players": ["a", "b"]}).json()["error"]
    assert "tournament is running" in c.post("/api/x01/stop").json()["error"]
    assert "tournament is running" in c.post("/api/elimination/start", json={"players": ["a", "b"]}).json()["error"]
    assert x01.game is not None


def test_a_game_that_runs_blocks_the_tournament(client):
    c, x01, tour, elim, db = client
    c.post("/api/elimination/start", json={"players": ["ana", "bo"]})
    assert "Elimination" in c.post("/api/tournament/start", json=START).json()["error"]
    c.post("/api/elimination/stop")
    c.post("/api/x01/start", json={"players": ["a", "b"], "bull_off": False})
    assert "X01 match is running" in c.post("/api/tournament/start", json=START).json()["error"]


def test_a_finished_match_that_is_left_over_does_not_block_a_tournament(client):
    c, x01, tour, elim, db = client
    c.post("/api/x01/start", json={"players": ["a", "b"], "bull_off": False, "start": 2})
    win(x01, x01.game.snapshot()["current_player"])
    assert c.post("/api/tournament/start", json=START).json() == {"ok": True}


def test_prize_money_is_taken_with_the_start_and_checked(client):
    c, *_ = client
    bad = {**START, "seats": ["ana", "bo", "cy", "di"], "prize": {"pot": 100, "split": [60, 30]}}
    assert "100 %" in c.post("/api/tournament/start", json=bad).json()["error"]
    ok = {**bad, "prize": {"pot": 100, "split": [50, 30, 20]}}
    assert c.post("/api/tournament/start", json=ok).json() == {"ok": True}
    snap = server._build_payload()["tournament"]
    assert snap["config"]["prize"] == {"pot": 100, "currency": "CHF", "split": [50, 30, 20]}
    assert snap["prizes"] == [50, 30, 20] and len(snap["rounds"][-1]) == 2


def test_next_and_close_without_a_tournament_say_so(client):
    c, *_ = client
    assert c.post("/api/tournament/next").json() == {"error": "nothing to go on with"}
    assert c.post("/api/tournament/close").json() == {"error": "no finished tournament"}
    assert c.get("/api/tournament/history").json() == []


def test_the_bull_off_option_reaches_the_matches(client):
    c, x01, tour, *_ = client
    begin(c, {**START, "bull_off": False})
    assert x01.game.phase == "playing" and server._build_payload()["tournament"]["config"]["bull_off"] is False


def test_the_bull_off_is_on_by_default(client):
    c, x01, tour, *_ = client
    begin(c, START)
    assert x01.game.phase == "bull_off"


def test_the_max_rounds_reach_the_matches(client):
    c, x01, tour, *_ = client
    begin(c, {**START, "max_rounds": 15})
    assert x01.game.max_rounds == 15 and server._build_payload()["tournament"]["config"]["max_rounds"] == 15


def test_max_rounds_that_make_no_sense_are_refused(client):
    c, *_ = client
    assert "max rounds" in c.post("/api/tournament/start", json={**START, "max_rounds": 0}).json()["error"]


def test_a_bot_can_play_in_a_tournament(client):
    c, x01, tour, *_ = client
    x01.bots._spawn = lambda fn: None          # no bot plays during this test
    body = {**START, "seats": ["ana", "bot 3", "cy", "bot 5"], "bots": {"bot 3": 3, "bot 5": 5}}
    assert begin(c, body).json() == {"ok": True}
    assert tour.t["config"]["bots"] == {"bot 3": 3, "bot 5": 5}
    assert x01.game.bot_levels == {name: lv for name, lv in {"bot 3": 3, "bot 5": 5}.items() if name in x01.game.order}
    assert x01.bots.levels == x01.game.bot_levels


def test_a_tournament_of_bots_alone_is_refused(client):
    c, x01, tour, *_ = client
    body = {**START, "seats": ["bot 1", "bot 3", None, None], "bots": {"bot 1": 1, "bot 3": 3}}
    assert c.post("/api/tournament/start", json=body).json() == {"error": "at least one player has to be human"}
    assert not tour.running


def test_a_paused_tournament_frees_the_board_and_resumes(client):
    c, x01, tour, *_ = client
    tour._next_delay = 5
    begin(c, dict(START, auto_next=False))
    assert c.post("/api/tournament/pause").json()["error"]           # a match is in play
    win(x01, x01.game.order[0])
    assert c.post("/api/tournament/pause").json() == {"ok": True}
    tid = server._build_payload()["tournament"]["paused"][0]["id"]
    assert server._build_payload()["running_game"] is None
    assert c.post("/api/x01/start", json={"players": ["x", "y"], "start": 2}).json() == {"ok": True}
    assert "X01 match is running" in c.post("/api/tournament/resume", json={"id": tid}).json()["error"]
    c.post("/api/x01/stop")
    assert c.post("/api/tournament/resume", json={"id": tid}).json() == {"ok": True}
    assert tour.running and tour.phase == "idle"
    assert "tournament is running" in c.post("/api/x01/start", json={"players": ["x", "y"], "start": 2}).json()["error"]


def test_the_next_match_and_walkovers_through_the_routes(client):
    c, x01, tour, *_ = client
    begin(c, {"seats": ["ana", "bo", "cy", "di"], "start": 2, "auto_next": False})
    win(x01, "ana")
    assert c.post("/api/tournament/walkover", json={"round": 0, "index": 0, "absent": "bo"}).json()["error"]
    assert c.post("/api/tournament/walkover", json={"round": 0, "index": 1, "absent": "cy"}).json() == {"ok": True}
    assert c.post("/api/tournament/walkover/undo", json={"round": 0, "index": 1}).json() == {"ok": True}
    assert c.post("/api/tournament/next", json={"round": 0, "index": 1}).json() == {"ok": True}
    assert sorted(x01.game.order) == ["cy", "di"]
    assert c.post("/api/tournament/walkover/undo", json={"round": 0, "index": 1}).json()["error"]


def test_a_paused_tournament_is_aborted_by_its_id(client):
    c, x01, tour, *_ = client
    c.post("/api/tournament/start", json={"seats": ["ana", "bo"], "start": 2})
    x01.stop()
    tour.phase, tour.current = "idle", None
    c.post("/api/tournament/pause")
    tid = tour.paused[0]["id"]
    assert c.post("/api/tournament/abort", json={"id": tid}).json() == {"ok": True}
    assert server._build_payload()["tournament"] == {"active": False, "paused": []}


def win_late(x01, who):
    """Like win, but *who* misses the first turn, so both players have thrown when the match is won."""
    if x01.game.phase == "bull_off":
        for k in range(len(x01.game.order)):
            play(x01.game, hit(25, 1, x=0.2 + 0.1 * k, y=0.0))
    first = True
    while x01.game.snapshot()["state"] == "playing":
        mine = x01.game.snapshot()["current_player"] == who
        play(x01.game, hit(1, 2) if mine and not first else MISS)
        first = first and not mine


def test_the_summary_adds_up_the_matches_played_and_leaves_walkovers_out(client):
    c, x01, tour, *_ = client
    begin(c, {"seats": ["ana", "bo", "cy", "di"], "start": 2, "auto_next": False})
    tid = tour.t["id"]
    win_late(x01, "ana")
    assert c.post("/api/tournament/walkover", json={"round": 0, "index": 1, "absent": "cy"}).json() == {"ok": True}
    c.post("/api/tournament/next")
    win_late(x01, "ana")
    c.post("/api/tournament/next")
    s = c.get(f"/api/tournament/{tid}/summary").json()
    assert s["status"] == "finished" and s["winner"] == "ana" and s["places"] == ["ana", "di"]
    assert s["walkovers"] == [{"round": 0, "index": 1, "absent": "cy", "winner": "di"}]
    players = {p["name"]: p for p in s["players"]}
    assert [p["name"] for p in s["players"]] == ["ana", "bo", "cy", "di"]
    assert (players["ana"]["place"], players["ana"]["won"], players["ana"]["figures"]["matches"]) == (1, 2, 2)
    assert players["ana"]["figures"]["highest_finish"] == 2 and players["ana"]["figures"]["avg3"] > 0
    assert players["ana"]["figures"]["best_leg_darts"] is not None
    assert players["cy"]["figures"] is None and players["cy"]["place"] is None
    assert (players["di"]["place"], players["di"]["won"], players["di"]["figures"]["matches"]) == (2, 0, 1)
    assert players["di"]["figures"]["highest_finish"] is None
    assert players["bo"]["figures"]["matches"] == 1
    assert len(s["rounds"]) == 2


def test_the_summary_of_an_unknown_tournament_is_not_found(client):
    c, *_ = client
    assert c.get("/api/tournament/nope/summary").status_code == 404



def test_a_draw_with_groups_gives_the_groups_and_the_bracket_seats(client):
    c, *_ = client
    res = c.post("/api/tournament/draw", json={"players": [f"p{i}" for i in range(9)], "groups": 3, "advance": 2}).json()
    assert sorted(len(g) for g in res["groups"]) == [3, 3, 3] and len(res["seeds"]) == 8
    assert "move on" in c.post("/api/tournament/draw", json={"players": ["a", "b", "c"], "groups": 1}).json()["error"]
    assert "cannot be split" in c.post("/api/tournament/draw", json={"players": ["a", "b", "c", "d"], "groups": 2,
                                                                       "advance": 1}).json()["error"]


def test_a_group_tournament_starts_and_its_matches_are_addressed_by_group(client):
    c, x01, tour, *_ = client
    body = {"groups": [["ana", "bo", "cy"], ["dee", "ed", "flo"]], "advance": 1, "group_legs": 1, "start": 2,
            "legs_by_round": [1], "auto_next": False}
    assert begin(c, body).json() == {"ok": True}
    snap = tour.snapshot()
    assert snap["stage"] == "groups" and snap["current"] == {"group": 0, "index": 0}
    win(x01, x01.game.order[0])
    assert c.post("/api/tournament/next", json={"group": 1, "index": 2}).json() == {"ok": True}
    assert tour.snapshot()["current"] == {"group": 1, "index": 2}
    m = tour.t["groups"].matches[0][1]
    assert c.post("/api/tournament/walkover", json={"group": 0, "index": 1, "absent": m["a"]}).json() == {"ok": True}
    assert c.post("/api/tournament/walkover/undo", json={"group": 0, "index": 1}).json() == {"ok": True}
