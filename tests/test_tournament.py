import random

import pytest

from breakfast import tournament as tm
from breakfast.state import GameState
from breakfast.stats import StatsDB, StatsTracker
from breakfast.tournament import Bracket, TournamentController
from breakfast.x01_game import X01Controller
from tests.test_target_battle import MISS, hit, play


@pytest.fixture(autouse=True)
def no_start_delay(monkeypatch):
    monkeypatch.setattr("breakfast.x01_game.START_CALLS_DELAY_S", 0)


class TestDraw:
    @pytest.mark.parametrize("n, size", [(2, 2), (3, 4), (4, 4), (5, 8), (8, 8), (9, 16), (32, 32), (33, 64)])
    def test_the_bracket_is_the_next_power_of_two(self, n, size):
        assert tm.bracket_size(n) == size

    @pytest.mark.parametrize("n", [2, 3, 5, 6, 7, 9, 13, 17, 31])
    def test_every_player_has_a_seat_and_no_bye_faces_a_bye(self, n):
        players = [f"p{i}" for i in range(n)]
        for seed in range(20):
            seats = tm.draw(players, random.Random(seed))
            assert sorted(s for s in seats if s) == sorted(players)
            assert len(seats) == tm.bracket_size(n)
            assert all(seats[k] or seats[k + 1] for k in range(0, len(seats), 2))

    def test_the_draw_is_random(self):
        players = [f"p{i}" for i in range(8)]
        assert len({tuple(tm.draw(players, random.Random(s))) for s in range(10)}) > 5

    @pytest.mark.parametrize("n", [0, 1])
    def test_a_draw_needs_two_players(self, n):
        with pytest.raises(ValueError):
            tm.draw([f"p{i}" for i in range(n)])

    @pytest.mark.parametrize("seats, message", [
        (["a"], "power of two"),
        (["a", "b", "c"], "power of two"),
        (["a", "a"], "only play once"),
        (["a", "A"], "only play once"),
        (["a", None], "at least 2"),
        (["a", None, None, None], "at least 2"),
        (["a", "b", None, None], "bye cannot face a bye"),
        (["a", None, "b", None, "c", None, None, "d"], "match the number"),
    ])
    def test_seats_that_cannot_be_played_are_refused(self, seats, message):
        with pytest.raises(ValueError, match=message):
            tm.validate_seats(seats)


class TestBracket:
    def test_four_players_play_two_semi_finals_and_a_final(self):
        b = Bracket(["a", "b", "c", "d"], [1, 3])
        assert b.next_match() == (0, 0)
        b.record(0, 0, "b")
        assert b.next_match() == (0, 1)
        b.record(0, 1, "c")
        assert b.next_match() == (1, 0) and (b.rounds[1][0]["a"], b.rounds[1][0]["b"]) == ("b", "c")
        assert b.winner is None
        b.record(1, 0, "c")
        assert b.winner == "c" and b.next_match() is None

    def test_a_bye_moves_on_without_a_match(self):
        b = Bracket(["a", None, "c", "d"], [1, 1])
        assert b.rounds[0][0]["bye"] and b.rounds[0][0]["winner"] == "a"
        assert b.next_match() == (0, 1)
        b.record(0, 1, "d")
        assert b.next_match() == (1, 0) and b.rounds[1][0]["a"] == "a" and b.rounds[1][0]["b"] == "d"

    def test_five_players_have_three_byes(self):
        seats = tm.draw(["a", "b", "c", "d", "e"], random.Random(3))
        b = Bracket(seats, [1, 1, 1])
        assert sum(1 for m in b.rounds[0] if m["bye"]) == 3
        assert len(b.rounds) == 3 and [len(r) for r in b.rounds] == [4, 2, 1]

    def test_two_players_play_a_final(self):
        b = Bracket(["a", "b"], [5])
        assert len(b.rounds) == 1 and b.next_match() == (0, 0)
        b.record(0, 0, "a")
        assert b.winner == "a"

    def test_a_winner_has_to_be_in_the_match_and_is_recorded_once(self):
        b = Bracket(["a", "b", "c", "d"], [1, 1])
        with pytest.raises(ValueError):
            b.record(0, 0, "c")
        b.record(0, 0, "a")
        with pytest.raises(ValueError):
            b.record(0, 0, "b")

    def test_it_survives_being_stored(self):
        b = Bracket(["a", None, "c", "d"], [1, 2])
        b.record(0, 1, "c", match_id="m1", legs={"c": 1, "d": 0})
        again = Bracket.from_dict(b.to_dict())
        assert again.to_dict() == b.to_dict() and again.next_match() == (1, 0)


class FakeTimer:
    created = []

    def __init__(self, interval, function):
        self.interval, self.function, self.daemon, self.cancelled = interval, function, False, False
        FakeTimer.created.append(self)

    def start(self):
        pass

    def cancel(self):
        self.cancelled = True

    @classmethod
    def fire(cls):
        timer = next(t for t in reversed(cls.created) if not t.cancelled)
        timer.cancelled = True
        timer.function()


class Setup:
    def __init__(self, db=None, delay=3, intro=0, scenes=None):
        FakeTimer.created = []
        self.events = []
        self.state = GameState()
        self.db = db or StatsDB(":memory:")
        self.tracker = StatsTracker(self.db)
        self.x01 = X01Controller(self.emit, stats_db=self.db)
        self.t = TournamentController(self.x01, stats_db=self.db, next_delay=delay, timer_factory=FakeTimer,
                                    intro=intro, scenes=scenes)

    def emit(self, data):
        self.events.append(data)
        self.state.update(data)
        self.tracker.process(data)

    @property
    def game(self):
        return self.x01.game

    def bull_off(self):
        for k in range(len(self.game.order)):
            play(self.game, hit(25, 1, x=0.2 + 0.1 * k, y=0.0))

    def win(self, who):
        """Play the running match until `who` has won it (start score 2: a D1 finishes)."""
        assert who in self.game.order, f"{who} is not in the match {self.game.order}"
        if self.game.phase == "bull_off":
            self.bull_off()
        while self.game.snapshot()["state"] == "playing":
            play(self.game, hit(1, 2) if self.game.snapshot()["current_player"] == who else MISS)

    def start(self, seats, **kw):
        kw.setdefault("start", 2)
        return self.t.start(seats, **kw)


class TestPlaying:
    def test_a_bot_of_the_bracket_plays_every_match_it_is_in(self):
        s = Setup()
        s.x01.bots._spawn = lambda fn: None          # no bot plays during this test
        s.start(["a", "bot", "c", "d"], bots={"bot": 3, "gone": 1})
        assert s.t.t["config"]["bots"] == {"bot": 3}
        assert s.game.bot_levels == {"bot": 3} and s.x01.bots.levels == {"bot": 3}
        s.win("a")
        assert s.t.next()
        assert sorted(s.game.order) == ["c", "d"]
        assert s.game.bot_levels == {} and s.x01.bots.levels == {}

    def test_the_first_pairing_starts_and_carries_the_tournament(self):
        s = Setup()
        tid = s.start(["a", "b", "c", "d"], legs_by_round=[1, 2])
        assert sorted(s.game.order) == ["a", "b"] and s.t.phase == "match"
        s.bull_off()
        assert s.db._conn.execute("SELECT tournament_id FROM matches").fetchone()[0] == tid
        assert s.t.snapshot()["current"] == {"round": 0, "index": 0}

    def test_a_won_match_waits_and_the_next_one_starts_by_itself(self):
        s = Setup()
        s.start(["a", "b", "c", "d"])
        s.win("b")
        snap = s.t.snapshot()
        assert snap["phase"] == "pending" and snap["pending"]["winner"] == "b" and snap["pending"]["next_in"] == 3
        assert snap["rounds"][0][0]["winner"] is None                  # not recorded yet
        FakeTimer.fire()
        FakeTimer.fire()
        assert s.t.snapshot()["pending"]["next_in"] == 1
        FakeTimer.fire()
        snap = s.t.snapshot()
        assert snap["phase"] == "match" and snap["rounds"][0][0]["winner"] == "b"
        assert snap["current"] == {"round": 0, "index": 1} and sorted(s.game.order) == ["c", "d"]

    def test_start_now_does_not_wait(self):
        s = Setup()
        s.start(["a", "b", "c", "d"])
        s.win("a")
        assert s.t.next()
        assert s.t.snapshot()["current"] == {"round": 0, "index": 1}

    def test_the_final_waits_for_the_owner_and_ends_the_tournament(self):
        s = Setup()
        s.start(["a", "b"])
        s.win("a")
        snap = s.t.snapshot()
        assert snap["phase"] == "pending" and snap["pending"]["next_in"] is None and not FakeTimer.created
        assert s.t.next()
        snap = s.t.snapshot()
        assert snap["phase"] == "finished" and snap["status"] == "finished" and snap["winner"] == "a"
        assert s.db.list_tournaments()[0]["status"] == "finished"
        assert s.db.list_tournaments()[0]["data"]["winner"] == "a"
        assert s.t.running is False and s.t.close()
        assert s.t.snapshot() == {"active": False, "paused": []}

    def test_a_whole_tournament_with_byes(self):
        s = Setup()
        s.start(["a", "b", "c", None])
        s.win("b")
        s.t.next()
        assert s.t.snapshot()["current"] == {"round": 1, "index": 0}
        assert sorted(s.game.order) == ["b", "c"]
        s.win("c")
        s.t.next()
        assert s.t.snapshot()["winner"] == "c"

    def test_the_legs_to_win_follow_the_round(self):
        s = Setup()
        s.start(["a", "b", "c", "d"], legs_by_round=[1, 2])
        assert s.game.legs == 1
        s.win("a")
        s.t.next()
        s.win("c")
        s.t.next()
        assert s.game.legs == 2 and s.game.snapshot()["rules"]["legs"] == 2
        s.win("a")
        assert s.t.snapshot()["pending"]["legs"] == {"a": 2, "c": 0}

    def test_the_result_can_be_undone_while_it_waits(self):
        s = Setup()
        s.start(["a", "b", "c", "d"])
        s.win("a")
        assert s.t.snapshot()["phase"] == "pending"
        assert s.game.undo()
        snap = s.t.snapshot()
        assert snap["phase"] == "match" and snap["pending"] is None and snap["current"] == {"round": 0, "index": 0}
        assert all(t.cancelled for t in FakeTimer.created)
        s.win("b")
        assert s.t.snapshot()["pending"]["winner"] == "b"

    def test_a_corrected_dart_that_changes_the_winner_is_taken_into_account(self):
        s = Setup()
        s.start(["a", "b"], start=40)
        s.bull_off()
        who = s.game.snapshot()["current_player"]
        play(s.game, hit(20, 2))
        assert s.t.snapshot()["pending"]["winner"] == who
        assert s.game.correct_last_dart(0, "S20")             # a single: a bust, the match is open again
        assert s.t.snapshot()["phase"] == "match"
        assert s.t.snapshot()["pending"] is None

    def test_no_second_tournament_while_one_runs(self):
        s = Setup()
        s.start(["a", "b"])
        with pytest.raises(ValueError, match="already running"):
            s.start(["c", "d"])

    @pytest.mark.parametrize("kw", [{"start": 1}, {"in_mode": "x"}, {"legs_by_round": [1, 1]}, {"legs_by_round": [0]}])
    def test_rules_that_cannot_be_played_are_refused(self, kw):
        s = Setup()
        with pytest.raises(ValueError):
            s.start(["a", "b"], **kw)
        assert not s.t.running


class FakeScenes:
    def __init__(self):
        self.fired = []

    def fire(self, event, ctx, **kw):
        self.fired.append((event, ctx))
        return False


class TestAdvanceIntro:
    def test_the_countdown_waits_for_the_intro(self):
        s = Setup(intro=2)
        s.start(["a", "b", "c", "d"])
        s.win("b")
        p = s.t.snapshot()["pending"]
        assert p["intro"] == 2 and p["next_in"] == 3 and p["at"]
        FakeTimer.fire()
        FakeTimer.fire()
        p = s.t.snapshot()["pending"]
        assert p["intro"] == 0 and p["next_in"] == 3
        FakeTimer.fire()
        assert s.t.snapshot()["pending"]["next_in"] == 2

    def test_without_the_automatic_start_only_the_intro_runs(self):
        s = Setup(intro=1)
        s.start(["a", "b", "c", "d"], auto_next=False)
        s.win("a")
        FakeTimer.fire()
        assert s.t.snapshot()["pending"]["intro"] == 0
        assert all(t.cancelled for t in FakeTimer.created)

    def test_a_win_fires_the_scene_trigger_with_round_and_final(self):
        scenes = FakeScenes()
        s = Setup(scenes=scenes)
        s.start(["a", "b", "c", "d"])
        s.win("b")
        assert scenes.fired == [("tournament.advanced", {"player": "b", "round": 1, "final": 0})]
        s.t.next()
        s.win("c")
        s.t.next()
        s.win("b")
        assert scenes.fired[-1] == ("tournament.advanced", {"player": "b", "round": 2, "final": 1})

    def test_an_undo_takes_the_result_back_and_a_new_win_fires_again(self):
        scenes = FakeScenes()
        s = Setup(intro=2, scenes=scenes)
        s.start(["a", "b", "c", "d"])
        s.win("a")
        s.t._on_match_end(None)
        assert s.t.snapshot()["phase"] == "match" and s.t.snapshot()["pending"] is None
        s.t._on_match_end("a")
        assert len(scenes.fired) == 2 and s.t.snapshot()["pending"]["intro"] == 2

    def test_a_win_taken_over_after_a_restart_is_quiet(self):
        scenes = FakeScenes()
        s = Setup(intro=2, scenes=scenes)
        s.start(["a", "b", "c", "d"])
        s.t._on_match_end("a", quiet=True)
        assert s.t.snapshot()["pending"]["intro"] == 0 and scenes.fired == []


class TestBullOff:
    def test_with_a_bull_off_the_first_leg_starts_with_one(self):
        s = Setup()
        s.start(["a", "b"])
        assert s.game.phase == "bull_off" and s.game.bull_off

    def test_without_one_the_match_starts_at_once_with_a_drawn_order(self):
        s = Setup()
        s.start(["a", "b"], bull_off=False)
        assert s.game.phase == "playing" and not s.game.bull_off and sorted(s.game.order) == ["a", "b"]
        assert s.events[-1]["event"] == "match-started"
        assert s.t.snapshot()["config"]["bull_off"] is False

    def test_the_first_thrower_alternates_in_the_following_legs(self):
        s = Setup()
        s.start(["a", "b"], bull_off=False, legs_by_round=[2])
        first = s.game.snapshot()["current_player"]
        other = "b" if first == "a" else "a"
        play(s.game, hit(1, 2))                                          # the first thrower wins leg one
        assert s.game.snapshot()["leg"] == 2 and s.game.snapshot()["current_player"] == other

    def test_the_option_is_kept_for_every_match(self):
        s = Setup()
        s.start(["a", "b", "c", "d"], bull_off=False)
        s.win("a")
        s.t.next()
        assert s.game.phase == "playing" and not s.game.bull_off


class TestMaxRounds:
    def test_a_match_decided_by_the_bull_off_after_the_max_rounds_moves_the_tournament_on(self):
        s = Setup()
        s.start(["a", "b"], max_rounds=1, bull_off=False, start=301)
        assert s.game.max_rounds == 1
        play(s.game, hit(1, 1))
        play(s.game, hit(1, 1))
        assert s.game.snapshot()["tiebreak"]
        first = s.game.snapshot()["current_player"]
        play(s.game, hit(25, 1, x=0.05, y=0.0))
        play(s.game, hit(5, 1, x=0.5, y=0.0))
        snap = s.t.snapshot()
        assert snap["phase"] == "pending" and snap["pending"]["winner"] == first and snap["config"]["max_rounds"] == 1


class TestAbortAndRestart:
    def test_abort_ends_it_keeps_the_played_matches_and_discards_the_running_one(self):
        s = Setup()
        s.start(["a", "b", "c", "d"])
        s.win("a")
        s.t.next()
        assert s.t.abort()
        assert s.t.snapshot() == {"active": False, "paused": []} and s.x01.game is None
        row = s.db.list_tournaments()[0]
        assert row["status"] == "aborted" and row["ended_at"]
        assert row["data"]["bracket"]["rounds"][0][0]["winner"] == "a"
        assert s.db._conn.execute("SELECT COUNT(*) FROM matches WHERE tournament_id IS NOT NULL").fetchone()[0] == 1       # the one that was played
        assert s.db._conn.execute("SELECT COUNT(*) FROM turns").fetchone()[0] > 0
        assert not s.t.abort()
        s.start(["x", "y"])                                    # a new one can start
        assert s.t.running

    def test_the_tournament_survives_a_restart_but_not_the_running_match(self, tmp_path):
        db = StatsDB(str(tmp_path / "t.db"))
        s = Setup(db=db)
        s.start(["a", "b", "c", "d"])
        s.win("b")
        s.t.next()                                             # a vs b is recorded, c vs d starts
        again = Setup(db=StatsDB(str(tmp_path / "t.db")))
        snap = again.t.snapshot()
        assert snap["active"] and snap["phase"] == "idle" and snap["current"] is None
        assert snap["rounds"][0][0]["winner"] == "b"
        assert snap["next"] == {"round": 0, "index": 1, "a": "c", "b": "d"}
        assert again.x01.game is None
        assert again.t.next() and sorted(again.game.order) == ["c", "d"]

    def test_a_finished_tournament_is_not_resumed(self, tmp_path):
        s = Setup(db=StatsDB(str(tmp_path / "t.db")))
        s.start(["a", "b"])
        s.win("a")
        s.t.next()
        assert Setup(db=StatsDB(str(tmp_path / "t.db"))).t.snapshot() == {"active": False, "paused": []}


class TestChooseTheNextMatch:
    def test_any_open_pairing_can_be_started_next(self):
        s = Setup()
        s.start(["a", "b", "c", "d", "e", "f", "g", "h"])
        s.win("a")
        assert s.t.snapshot()["open"] == [{"round": 0, "index": 1}, {"round": 0, "index": 2}, {"round": 0, "index": 3}]
        assert s.t.next((0, 3))
        assert s.t.snapshot()["current"] == {"round": 0, "index": 3} and sorted(s.game.order) == ["g", "h"]

    def test_a_pairing_that_is_not_open_is_refused_but_the_result_is_recorded(self):
        s = Setup()
        s.start(["a", "b", "c", "d"])
        s.win("a")
        assert not s.t.next((1, 0))
        snap = s.t.snapshot()
        assert snap["phase"] == "idle" and snap["rounds"][0][0]["winner"] == "a"
        assert s.t.next((0, 1)) and sorted(s.game.order) == ["c", "d"]

    def test_without_the_automatic_start_a_result_waits_until_a_match_is_chosen(self):
        s = Setup()
        s.start(["a", "b", "c", "d"], auto_next=False)
        assert s.t.snapshot()["config"]["auto_next"] is False
        s.win("a")
        assert s.t.snapshot()["pending"]["next_in"] is None and not FakeTimer.created
        assert s.t.next((0, 1)) and sorted(s.game.order) == ["c", "d"]

    def test_a_tournament_stored_before_the_option_starts_by_itself(self):
        s = Setup()
        s.start(["a", "b", "c", "d"])
        del s.t.t["config"]["auto_next"]
        s.win("a")
        assert s.t.snapshot()["pending"]["next_in"] == 3


class TestWalkover:
    def test_the_other_player_moves_on_without_a_match(self):
        s = Setup()
        s.start(["a", "b", "c", "d"])
        s.t.walkover(0, 1, "c")
        snap = s.t.snapshot()
        m = snap["rounds"][0][1]
        assert m["winner"] == "d" and m["walkover"] == "c" and m["match_id"] is None
        assert snap["rounds"][1][0]["b"] == "d"
        assert snap["undoable"] == [{"round": 0, "index": 1}]
        s.win("a")
        s.t.next()
        assert sorted(s.game.order) == ["a", "d"]
        assert s.db._conn.execute("SELECT COUNT(*) FROM matches").fetchone()[0] == 1   # only the match played

    def test_the_match_in_play_cannot_be_a_walkover(self):
        s = Setup()
        s.start(["a", "b", "c", "d"])
        with pytest.raises(ValueError, match="in play"):
            s.t.walkover(0, 0, "a")
        s.win("a")
        with pytest.raises(ValueError, match="in play"):
            s.t.walkover(0, 0, "a")

    def test_a_pairing_with_an_unknown_player_or_a_stranger_is_refused(self):
        s = Setup()
        s.start(["a", "b", "c", "d"])
        with pytest.raises(ValueError):
            s.t.walkover(1, 0, "a")
        with pytest.raises(ValueError, match="not in that match"):
            s.t.walkover(0, 1, "x")

    def test_it_can_be_undone_until_the_next_match_of_that_player_starts(self):
        s = Setup()
        s.start(["a", "b", "c", "d"])
        s.t.walkover(0, 1, "c")
        s.t.undo_walkover(0, 1)
        snap = s.t.snapshot()
        assert snap["rounds"][0][1]["winner"] is None and snap["rounds"][1][0]["b"] is None and snap["undoable"] == []
        s.t.walkover(0, 1, "d")
        s.win("a")
        s.t.next()                                             # a vs c, the final, starts
        assert s.t.snapshot()["undoable"] == []
        with pytest.raises(ValueError, match="cannot be undone"):
            s.t.undo_walkover(0, 1)

    def test_a_walkover_in_the_final_ends_the_tournament(self):
        s = Setup()
        s.start(["a", "b"])
        s.x01.stop()
        s.t.phase, s.t.current = "idle", None
        s.t.walkover(0, 0, "b")
        snap = s.t.snapshot()
        assert snap["phase"] == "finished" and snap["winner"] == "a"
        assert s.db.list_tournaments()[0]["status"] == "finished"

    def test_it_is_stored_with_the_bracket(self, tmp_path):
        s = Setup(db=StatsDB(str(tmp_path / "t.db")))
        s.start(["a", "b", "c", "d"])
        s.t.walkover(0, 1, "c")
        again = Setup(db=StatsDB(str(tmp_path / "t.db")))
        assert again.t.snapshot()["rounds"][0][1]["walkover"] == "c"

    def test_a_bracket_stored_before_walkovers_still_loads(self):
        b = Bracket(["a", "b", "c", "d"], [1, 1])
        data = b.to_dict()
        for matches in data["rounds"]:
            for m in matches:
                del m["walkover"]
        old = Bracket.from_dict(data)
        assert old.open_matches() == [(0, 0), (0, 1)] and not old.can_undo_walkover(0, 0)
        old.walkover(0, 0, "a")
        assert old.rounds[1][0]["a"] == "b"


class TestPause:
    def test_between_matches_it_frees_the_board_and_is_stored_as_paused(self):
        s = Setup()
        tid = s.start(["a", "b", "c", "d"])
        assert not s.t.pause()                                 # a match is in play
        s.win("a")
        assert s.t.pause()                                     # the waiting result is recorded first
        assert not s.t.running and s.t.t is None and s.x01.game is None
        snap = s.t.snapshot()
        assert snap["active"] is False and [p["id"] for p in snap["paused"]] == [tid]
        assert snap["paused"][0]["phase"] == "paused" and snap["paused"][0]["rounds"][0][0]["winner"] == "a"
        row = s.db.list_tournaments()[0]
        assert row["status"] == "paused" and row["ended_at"] is None and row["data"]["paused_at"]
        assert all(t.cancelled for t in FakeTimer.created)

    def test_a_paused_final_result_ends_the_tournament_instead(self):
        s = Setup()
        s.start(["a", "b"])
        s.win("a")
        assert s.t.pause()
        assert s.t.snapshot()["phase"] == "finished" and s.t.paused == []

    def test_resume_goes_on_where_it_stopped(self):
        s = Setup()
        tid = s.start(["a", "b", "c", "d"])
        s.win("b")
        s.t.pause()
        s.t.resume(tid)
        snap = s.t.snapshot()
        assert s.t.running and snap["phase"] == "idle" and snap["paused"] == []
        assert snap["next"] == {"round": 0, "index": 1, "a": "c", "b": "d"}
        assert s.db.list_tournaments()[0]["status"] == "running"
        assert "paused_at" not in s.db.list_tournaments()[0]["data"]
        assert s.t.next() and sorted(s.game.order) == ["c", "d"]

    def test_several_can_be_paused_but_only_one_runs(self):
        s = Setup()
        first = s.start(["a", "b", "c", "d"])
        s.x01.stop()
        s.t.phase, s.t.current = "idle", None
        s.t.pause()
        second = s.start(["e", "f", "g", "h"])
        s.x01.stop()
        s.t.phase, s.t.current = "idle", None
        with pytest.raises(ValueError, match="already running"):
            s.t.resume(first)
        s.t.pause()
        assert [p["id"] for p in s.t.snapshot()["paused"]] == [second, first]
        with pytest.raises(ValueError, match="no such"):
            s.t.resume("nope")
        s.t.resume(first)
        assert s.t.t["id"] == first and [p["id"] for p in s.t.snapshot()["paused"]] == [second]

    def test_paused_tournaments_survive_a_restart(self, tmp_path):
        s = Setup(db=StatsDB(str(tmp_path / "t.db")))
        tid = s.start(["a", "b", "c", "d"])
        s.win("a")
        s.t.pause()
        again = Setup(db=StatsDB(str(tmp_path / "t.db")))
        snap = again.t.snapshot()
        assert snap["active"] is False and snap["paused"][0]["id"] == tid
        again.t.resume(tid)
        assert again.t.next() and sorted(again.game.order) == ["c", "d"]

    def test_a_paused_tournament_can_be_aborted(self):
        s = Setup()
        tid = s.start(["a", "b"])
        s.x01.stop()
        s.t.phase, s.t.current = "idle", None
        s.t.pause()
        assert s.t.abort(tid) and s.t.paused == []
        assert s.db.list_tournaments()[0]["status"] == "aborted"
        assert not s.t.abort(tid)


PRIZE3 = {"pot": 100, "currency": "CHF", "split": [50, 30, 20]}


class TestPrize:
    def test_the_amounts_are_rounded_down_and_the_rest_goes_to_first(self):
        assert tm.prize_amounts({"pot": 100, "split": [50, 30, 20]}) == [50, 30, 20]
        assert tm.prize_amounts({"pot": 50, "split": [33, 33, 34]}) == [17, 16, 17]
        assert tm.prize_amounts({"pot": 7, "split": [60, 40]}) == [5, 2]
        assert tm.prize_amounts({"pot": 7, "split": [100]}) == [7]
        assert tm.prize_amounts(None) is None

    @pytest.mark.parametrize("prize, players, message", [
        ({"pot": 0, "split": [100]}, 4, "at least 1"),
        ({"pot": 100, "split": []}, 4, "places"),
        ({"pot": 100, "split": [40, 30, 20, 10]}, 8, "places"),
        ({"pot": 100, "split": [60, 30]}, 4, "100 %"),
        ({"pot": 100, "split": [100, 0]}, 4, "100 %"),
        ({"pot": 100, "split": [50, 30, 20]}, 3, "four players"),
        ({"pot": "x", "split": [100]}, 4, "whole numbers"),
    ])
    def test_settings_that_cannot_be_used_are_refused(self, prize, players, message):
        with pytest.raises(ValueError, match=message):
            tm.validate_prize(prize, players)

    def test_the_currency_is_free_text_and_none_is_no_prize(self):
        assert tm.validate_prize({"pot": 3, "currency": " Bier ", "split": [100]}, 2) == \
            {"pot": 3, "currency": "Bier", "split": [100]}
        assert tm.validate_prize(None, 4) is None

    def test_the_settings_are_stored_and_the_snapshot_has_the_amounts(self, tmp_path):
        db = StatsDB(str(tmp_path / "t.db"))
        s = Setup(db=db)
        s.start(["a", "b", "c", "d"], prize={"pot": 90, "currency": "CHF", "split": [60, 40]})
        snap = s.t.snapshot()
        assert snap["config"]["prize"] == {"pot": 90, "currency": "CHF", "split": [60, 40]}
        assert snap["prizes"] == [54, 36] and len(snap["rounds"][-1]) == 1          # no third-place match
        assert Setup(db=db).t.snapshot()["prizes"] == [54, 36]

    def test_a_tournament_without_prize_money_has_none(self):
        s = Setup()
        s.start(["a", "b"])
        assert s.t.snapshot()["prizes"] is None and s.t.snapshot()["config"]["prize"] is None

    def test_three_places_with_three_players_are_refused(self):
        s = Setup()
        with pytest.raises(ValueError, match="four players"):
            s.start(["a", "b", "c", None], prize=PRIZE3)


class TestThirdPlace:
    def test_three_paying_places_add_a_third_place_match_for_the_semifinal_losers(self):
        s = Setup()
        s.start(["a", "b", "c", "d"], prize=PRIZE3)
        assert len(s.t.snapshot()["rounds"][-1]) == 2
        s.win("a")
        s.t.next()
        s.win("d")
        s.t.next()
        snap = s.t.snapshot()
        assert snap["rounds"][1][0]["a"] == "a" and snap["rounds"][1][0]["b"] == "d"
        assert snap["rounds"][1][1]["a"] == "b" and snap["rounds"][1][1]["b"] == "c"
        assert snap["current"] == {"round": 1, "index": 1}                  # the third-place match comes first
        assert sorted(s.game.order) == ["b", "c"]

    def test_the_tournament_ends_when_final_and_third_place_are_decided(self):
        s = Setup()
        s.start(["a", "b", "c", "d"], prize=PRIZE3, legs_by_round=[1, 2])
        for who in ("a", "d"):
            s.win(who)
            s.t.next()
        assert s.game.legs == 1                                   # played with the legs of the semi-finals
        s.win("c")
        snap = s.t.snapshot()
        assert snap["pending"]["last"] is False and snap["pending"]["next_in"] == 3
        s.t.next()
        assert s.t.snapshot()["current"] == {"round": 1, "index": 0}
        s.win("d")
        snap = s.t.snapshot()
        assert snap["pending"]["last"] is True and snap["pending"]["next_in"] is None
        s.t.next()
        snap = s.t.snapshot()
        assert snap["phase"] == "finished" and snap["winner"] == "d" and snap["places"] == ["d", "a", "c"]
        assert snap["prizes"] == [50, 30, 20]

    def test_the_final_first_leaves_the_third_place_match_open(self):
        s = Setup()
        s.start(["a", "b", "c", "d"], prize=PRIZE3)
        for who in ("a", "d"):
            s.win(who)
            s.t.next()
        s.t.x01.stop()
        s.t.phase, s.t.current = "idle", None
        assert s.t.next(pick=(1, 0))
        s.win("a")
        snap = s.t.snapshot()
        assert snap["pending"]["last"] is False
        s.t.next()
        assert s.t.snapshot()["current"] == {"round": 1, "index": 1} and s.t.running
        s.win("b")
        assert s.t.snapshot()["pending"]["last"] is True
        s.t.next()
        assert s.t.snapshot()["places"] == ["a", "d", "b"]

    def test_a_semifinal_walkover_gives_3rd_to_the_other_semifinal_loser_without_a_match(self):
        s = Setup()
        s.start(["a", "b", "c", "d"], prize=PRIZE3)
        s.t.walkover(0, 1, "c")
        third = s.t.snapshot()["rounds"][1][1]
        assert third["b"] is None and third["winner"] is None
        s.win("a")
        s.t.next()
        third = s.t.snapshot()["rounds"][1][1]
        assert third["a"] == "b" and third["winner"] == "b" and third["bye"]
        assert s.t.snapshot()["current"] == {"round": 1, "index": 0}           # straight to the final
        s.win("d")
        s.t.next()
        snap = s.t.snapshot()
        assert snap["phase"] == "finished" and snap["places"] == ["d", "a", "b"]

    def test_3rd_is_given_when_the_walkover_comes_after_the_other_semifinal(self):
        b = Bracket(["a", "b", "c", "d"], [1, 1], third=True)
        b.record(0, 0, "a")
        b.walkover(0, 1, "c")
        assert b.third["winner"] == "b" and b.third["bye"] and b.open_matches() == [(1, 0)]

    def test_a_semifinal_walkover_can_be_undone_until_the_final_starts_and_takes_3rd_back(self):
        b = Bracket(["a", "b", "c", "d"], [1, 1], third=True)
        b.walkover(0, 1, "c")
        b.record(0, 0, "a")
        assert b.can_undo_walkover(0, 1)
        b.undo_walkover(0, 1)
        assert b.third["winner"] is None and not b.third["bye"] and b.third["a"] == "b" and b.third["b"] is None
        b.record(0, 1, "d")
        assert b.open_matches() == [(1, 1), (1, 0)]

    def test_two_semifinal_walkovers_leave_3rd_empty(self):
        b = Bracket(["a", "b", "c", "d"], [1, 1], third=True)
        b.walkover(0, 0, "b")
        b.walkover(0, 1, "c")
        b.record(1, 0, "a")
        assert b.done and b.places() == ["a", "d", None]

    def test_a_bracket_without_a_third_place_match_is_done_with_the_final(self):
        b = Bracket(["a", "b", "c", "d"], [1, 1])
        b.record(0, 0, "a")
        b.record(0, 1, "c")
        assert not b.done and b.places() == [None, None]
        b.record(1, 0, "c")
        assert b.done and b.places() == ["c", "a"]

    def test_a_semifinal_bye_voids_the_third_place_match(self):
        b = Bracket(["a", None, "c", "d"], [1, 1], third=True)
        b.record(0, 1, "c")
        b.record(1, 0, "a")
        assert b.done and b.places() == ["a", "c", None]

    def test_it_survives_being_stored(self):
        b = Bracket(["a", "b", "c", "d"], [1, 1], third=True)
        b.record(0, 0, "a")
        again = Bracket.from_dict(b.to_dict())
        assert again.has_third and again.rounds[1][1]["a"] == "b"


def test_the_stats_see_the_matches_as_normal_x01_matches():
    s = Setup()
    s.start(["a", "b"])
    s.win("a")
    row = s.db._conn.execute("SELECT game_mode, winner, ended_at, tournament_id FROM matches").fetchone()
    assert (row["game_mode"], row["winner"]) == ("X01", "a") and row["ended_at"] and row["tournament_id"]
