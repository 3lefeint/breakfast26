"""The statistics of Cricket: turns, undo, the match detail, the overview, delete and merge."""

import pytest
from starlette.testclient import TestClient

from breakfast.cricket import CricketController, CricketGame
from breakfast.stats import StatsDB, StatsTracker
from breakfast.web import server
from tests.test_cricket import close, misses
from tests.test_target_battle import FakeMqttClient, FakeMqttPub, MISS, hit, play


@pytest.fixture
def db(tmp_path):
    return StatsDB(str(tmp_path / "stats.db"))


def new_game(db, players=("anna", "ben"), **kw):
    game = CricketGame(list(players), FakeMqttClient(), "autodarts", stats_db=db, **kw)
    game.announce_start()
    return game


def test_every_turn_is_stored_with_its_marks_and_points(db):
    game = new_game(db)
    play(game, hit(20, 3), hit(20, 3), hit(19, 1))
    misses(game)
    rows = db._conn.execute("SELECT player, side, leg, marks, points, dart1 FROM cricket_turns ORDER BY id").fetchall()
    assert [tuple(r) for r in rows] == [("anna", 0, 1, 7, 60, "T20"), ("ben", 1, 1, 0, 0, "M3")]


def test_undo_takes_the_turn_out_again(db):
    game = new_game(db)
    play(game, hit(20, 3), hit(19, 3), hit(18, 3))
    misses(game)
    game.undo()                                   # ben's turn goes on without its last dart
    assert [r["player"] for r in db._conn.execute("SELECT player FROM cricket_turns")] == ["anna"]


def test_the_match_detail(db):
    game = new_game(db, legs=1)
    close(game, 20, 19, 18, 17, 16, 15, 25)
    detail = db.match_stats(game.match_id)
    assert detail["mode"] == "Cricket" and detail["variant"] == "standard"
    anna = next(p for p in detail["players"] if p["player"] == "anna")
    assert anna["turns"] == 3 and anna["marks"] == 21 and anna["mpr"] == 7.0 and anna["best_turn"] == 9
    assert anna["mark_turns"]["9"] == 2
    assert detail["sides"][0]["legs_won"] == 1 and detail["sides"][0]["won"] == 1


def test_the_overview_keeps_solo_and_team_wins_apart(db):
    close(new_game(db), 20, 19, 18, 17, 16, 15, 25)                     # anna beats ben
    close(new_game(db, players=("anna",)), 20, 19, 18, 17, 16, 15, 25)   # practice
    close(new_game(db, players=(), teams=[["anna", "carl"], ["ben", "tom"]]), 20, 19, 18, 17, 16, 15, 25)
    players = {p["player"]: p for p in db.cricket_overview()["players"]}
    assert (players["anna"]["wins"], players["anna"]["matches"]) == (1, 1)
    assert (players["anna"]["team_wins"], players["anna"]["team_matches"]) == (1, 1)
    assert players["anna"]["legs_won"] == 2                          # the practice leg does not count
    assert players["ben"]["wins"] == 0 and players["tom"]["team_wins"] == 0
    assert players["anna"]["best_turn"]["marks"] == 9


def test_an_unfinished_match_is_not_in_the_overview(db):
    game = new_game(db)
    play(game, hit(20, 3), MISS, MISS)
    assert db.cricket_overview() == {"players": []}


def test_delete_and_merge(db):
    game = new_game(db)
    close(game, 20, 19, 18, 17, 16, 15, 25)
    db.upsert_player("tom")
    assert db.merge_preview("ben", "tom") == {"matches": 1, "achievements": 0}
    assert db.delete_match(game.match_id) == {"ok": True}
    for table in ("cricket_turns", "cricket_games", "match_sides"):
        assert not db._conn.execute(f"SELECT 1 FROM {table}").fetchall()


def test_recent_matches_and_the_overview_route(db, tmp_path):
    ctrl = CricketController(FakeMqttPub(), "autodarts", stats_db=db)
    server.wire(None, None, stats_tracker=StatsTracker(db), cricket_ctrl=ctrl)
    try:
        c = TestClient(server.app)
        ctrl.start(["anna", "ben"], bull_off=False)
        close(ctrl.game, 20, 19, 18, 17, 16, 15, 25)
        matches = c.get("/api/stats/matches?mode=cricket").json()
        assert [m["game_mode"] for m in matches] == ["Cricket"]
        assert c.get("/api/stats/matches?mode=x01").json() == []
        assert c.get("/api/stats/cricket/overview").json()["players"][0]["player"] == "anna"
    finally:
        server.wire(None, None)
