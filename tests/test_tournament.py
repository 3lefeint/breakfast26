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
        """Start a tournament and its first match."""
        kw.setdefault("start", 2)
        kw.setdefault("practice", False)
        tid = self.t.start(seats, **kw)
        self.t.next()
        return tid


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

    def test_a_new_tournament_waits_until_a_match_is_chosen(self):
        s = Setup()
        s.t.start(["a", "b", "c", "d"], start=2, practice=False)
        snap = s.t.snapshot()
        assert snap["phase"] == "idle" and s.game is None and not FakeTimer.created
        assert snap["next"]["index"] == 0 and snap["open"] == [{"round": 0, "index": 0}, {"round": 0, "index": 1}]
        assert s.t.next((0, 1)) and sorted(s.game.order) == ["c", "d"]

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


class FakeBoard:
    def __init__(self, darts=0):
        self.darts = darts

    def count(self):
        return self.darts


class TestPractice:
    def test_a_match_starts_with_practice_throws_until_it_is_begun(self):
        s = Setup()
        s.start(["a", "b", "c", "d"], practice=True)
        snap = s.t.snapshot()
        assert snap["phase"] == "practice" and snap["current"] == {"round": 0, "index": 0} and s.game is None
        assert snap["open"] == [{"round": 0, "index": 1}]
        assert not s.t.next() and not s.t.pause()
        assert s.t.begin() and s.t.phase == "match" and sorted(s.game.order) == ["a", "b"]
        assert not s.t.begin() and not s.t.back()

    def test_the_match_after_the_countdown_starts_with_them_too(self):
        s = Setup()
        s.start(["a", "b", "c", "d"], practice=True)
        s.t.begin()
        s.win("a")
        for _ in range(3):
            FakeTimer.fire()
        assert s.t.phase == "practice" and s.t.snapshot()["current"] == {"round": 0, "index": 1} and not s.x01.active

    def test_back_leaves_the_pairing_open_and_starts_no_countdown(self):
        s = Setup()
        s.start(["a", "b", "c", "d"], practice=True)
        assert s.t.back()
        snap = s.t.snapshot()
        assert snap["phase"] == "idle" and snap["current"] is None and len(snap["open"]) == 2 and not FakeTimer.created
        assert s.t.next((0, 1)) and s.t.snapshot()["current"] == {"round": 0, "index": 1}
        s.t.back()
        s.t.walkover((0, 0), "a")
        assert s.t.pause()

    def test_darts_left_on_the_board_do_not_count_in_the_match(self):
        s = Setup()
        s.t.board_darts = FakeBoard(2)
        s.start(["a", "b"], practice=True, bull_off=False)
        s.t.begin()
        s.x01.on_board_state(2, [hit(20, 1), hit(20, 1)])
        s.x01.on_board_state(3, [hit(20, 1), hit(20, 1), hit(1, 2)])
        assert s.game.state == "playing" and s.game._current_darts == []
        s.x01.on_board_state(0, [])
        s.x01.on_board_state(1, [hit(1, 2)])
        assert s.game.state == "finished"

    def test_only_a_match_between_bots_starts_without_them(self):
        s = Setup()
        s.x01.bots._spawn = lambda fn: None
        s.start(["a", "bot 1", "bot 2", "bot 3"], practice=True, bots={"bot 1": 1, "bot 2": 1, "bot 3": 1})
        assert s.t.phase == "practice"
        s.t.back()
        s.t.next((0, 1))
        assert s.t.phase == "match" and sorted(s.game.order) == ["bot 2", "bot 3"]

    def test_a_walkover_is_not_taken_back_while_they_throw(self):
        s = Setup()
        s.t.start(["a", "b", "c", "d"], start=2, practice=True)
        s.t.walkover((0, 0), "a")
        s.t.walkover((0, 1), "c")
        s.t.next()
        assert s.t.phase == "practice" and s.t.snapshot()["undoable"] == []
        with pytest.raises(ValueError):
            s.t.undo_walkover((0, 0))
        s.t.back()
        s.t.undo_walkover((0, 0))

    def test_after_a_restart_the_pairing_is_open(self, tmp_path):
        s = Setup(db=StatsDB(str(tmp_path / "t.db")))
        s.start(["a", "b"], practice=True)
        again = Setup(db=StatsDB(str(tmp_path / "t.db")))
        assert again.t.phase == "idle" and len(again.t.snapshot()["open"]) == 1

    def test_a_tournament_stored_before_the_option_goes_on_without(self):
        s = Setup()
        s.t.start(["a", "b"], start=2)
        del s.t.t["config"]["practice"]
        s.t.next()
        assert s.t.phase == "match"

    def test_an_abort_ends_them(self):
        s = Setup()
        s.start(["a", "b"], practice=True)
        assert s.t.abort() and s.t.snapshot() == {"active": False, "paused": []} and s.game is None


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
        assert scenes.fired == [("tournament.advanced", {"player": "b", "round": 1, "final": 0, "group": 0})]
        s.t.next()
        s.win("c")
        s.t.next()
        s.win("b")
        assert scenes.fired[-1] == ("tournament.advanced", {"player": "b", "round": 2, "final": 1, "group": 0})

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
        s.t.walkover((0, 1), "c")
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
            s.t.walkover((0, 0), "a")
        s.win("a")
        with pytest.raises(ValueError, match="in play"):
            s.t.walkover((0, 0), "a")

    def test_a_pairing_with_an_unknown_player_or_a_stranger_is_refused(self):
        s = Setup()
        s.start(["a", "b", "c", "d"])
        with pytest.raises(ValueError):
            s.t.walkover((1, 0), "a")
        with pytest.raises(ValueError, match="not in that match"):
            s.t.walkover((0, 1), "x")

    def test_it_can_be_undone_until_the_next_match_of_that_player_starts(self):
        s = Setup()
        s.start(["a", "b", "c", "d"])
        s.t.walkover((0, 1), "c")
        s.t.undo_walkover((0, 1))
        snap = s.t.snapshot()
        assert snap["rounds"][0][1]["winner"] is None and snap["rounds"][1][0]["b"] is None and snap["undoable"] == []
        s.t.walkover((0, 1), "d")
        s.win("a")
        s.t.next()                                             # a vs c, the final, starts
        assert s.t.snapshot()["undoable"] == []
        with pytest.raises(ValueError, match="cannot be undone"):
            s.t.undo_walkover((0, 1))

    def test_a_walkover_in_the_final_ends_the_tournament(self):
        s = Setup()
        s.start(["a", "b"])
        s.x01.stop()
        s.t.phase, s.t.current = "idle", None
        s.t.walkover((0, 0), "b")
        snap = s.t.snapshot()
        assert snap["phase"] == "finished" and snap["winner"] == "a"
        assert s.db.list_tournaments()[0]["status"] == "finished"

    def test_it_is_stored_with_the_bracket(self, tmp_path):
        s = Setup(db=StatsDB(str(tmp_path / "t.db")))
        s.start(["a", "b", "c", "d"])
        s.t.walkover((0, 1), "c")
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
        s.t.walkover((0, 1), "c")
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


class TestGroupHelpers:
    @pytest.mark.parametrize("players, counts", [(3, [1]), (5, [1]), (6, [1, 2]), (7, [2]), (12, [2, 3, 4]),
                                                 (13, [3, 4]), (2, [])])
    def test_the_group_counts_keep_three_to_six_players_per_group(self, players, counts):
        assert tm.group_counts(players) == counts

    def test_the_draw_spreads_the_players_evenly(self):
        groups = tm.draw_groups([f"p{i}" for i in range(14)], 3, random.Random(1))
        assert sorted(len(g) for g in groups) == [4, 5, 5]
        assert sorted(n for g in groups for n in g) == sorted(f"p{i}" for i in range(14))

    def test_a_count_that_does_not_fit_is_refused(self):
        with pytest.raises(ValueError, match="cannot be split"):
            tm.draw_groups([f"p{i}" for i in range(8)], 3)

    @pytest.mark.parametrize("n", [3, 4, 5, 6])
    def test_everyone_plays_everyone_once(self, n):
        rounds = tm.round_robin(n)
        pairs = [p for r in rounds for p in r]
        assert sorted(pairs) == [(a, b) for a in range(n) for b in range(a + 1, n)]
        for r in rounds:                                    # nobody plays twice in a round
            seen = [x for p in r for x in p]
            assert len(seen) == len(set(seen))

    def test_seeds_one_and_two_meet_only_in_the_final(self):
        seats = tm.seed_positions(8)
        assert tm._meets(seats[0], seats[1]) == 2
        assert all(tm._meets(seats[a], seats[b]) >= 1 for a in range(4) for b in range(a + 1, 4))   # 1 to 4: own quarters
        assert all(seats[k] ^ seats[7 - k] == 1 for k in range(4))     # seed k faces seed 9 - k

    @pytest.mark.parametrize("count", [2, 3, 4, 5, 8])
    def test_a_runner_up_meets_its_own_group_winner_as_late_as_possible(self, count):
        for seed in range(10):
            seeds = tm.seed_layout(count, 2, random.Random(seed))
            assert len(seeds) == tm.bracket_size(2 * count)
            seat = {(s["group"], s["place"]): k for k, s in enumerate(seeds) if s}
            last = tm.round_count(len(seeds)) - 1
            for g in range(count):
                assert tm._meets(seat[(g, 1)], seat[(g, 2)]) == last     # opposite halves: only in the final
            tm.validate_seeds(seeds, count, 2)

    def test_the_runners_up_cross_over_without_a_draw(self):
        def pairs(count):
            seeds = tm.seed_layout(count, 2)
            name = lambda s: f"{tm.group_name(s['group'])}{s['place']}" if s else None
            return [(name(a), name(b)) for a, b in zip(seeds[::2], seeds[1::2])]
        assert pairs(2) == [("A1", "B2"), ("B1", "A2")]
        assert pairs(4) == [("A1", "B2"), ("D1", "C2"), ("B1", "A2"), ("C1", "D2")]
        assert tm.seed_layout(4, 2, random.Random(1)) == tm.seed_layout(4, 2, random.Random(2))

    def test_byes_go_to_group_winners(self):
        seeds = tm.seed_layout(3, 1, random.Random(0))
        assert len(seeds) == 4
        for k in range(0, 4, 2):
            pair = seeds[k:k + 2]
            if None in pair:
                assert [s for s in pair if s][0]["place"] == 1
        seeds = tm.seed_layout(3, 2, random.Random(0))         # 6 of 8 seats: the byes face two group winners
        for k in range(0, 8, 2):
            if None in seeds[k:k + 2]:
                assert [s for s in seeds[k:k + 2] if s][0]["place"] == 1

    @pytest.mark.parametrize("groups, advance, message", [
        ([["a", "b"]], 2, "3 to 6"),
        ([["a", "b", "c", "d", "e", "f", "g"]], 2, "3 to 6"),
        ([["a", "b", "c"], ["d", "e", "A"]], 1, "only play once"),
        ([["a", "b", "c"]], 1, "at least two players"),
        ([["a", "b", "c"]], 3, "1 or 2"),
    ])
    def test_groups_that_cannot_be_played_are_refused(self, groups, advance, message):
        with pytest.raises(ValueError, match=message):
            tm.validate_groups(groups, advance)

    def test_seeds_that_do_not_fit_the_groups_are_refused(self):
        with pytest.raises(ValueError, match="do not match"):
            tm.validate_seeds([{"group": 0, "place": 1}, {"group": 0, "place": 1}], 2, 1)
        with pytest.raises(ValueError, match="do not match"):
            tm.validate_seeds([{"group": 0, "place": 1}], 2, 1)


class TestGroupTable:
    def stage(self):
        return tm.GroupStage([["a", "b", "c", "d"]], 2, 2)

    def play(self, stage, a, b, la, lb, avg=None):
        g, i = next((g, i) for g, i in stage.open_matches() if {stage.matches[g][i]["a"], stage.matches[g][i]["b"]} == {a, b})
        stats = {a: {"avg3": avg[0], "darts": 30}, b: {"avg3": avg[1], "darts": 30}} if avg else None
        stage.record(g, i, a if la > lb else b, match_id=f"{a}{b}", legs={a: la, b: lb}, stats=stats)

    def test_wins_come_first_then_the_leg_difference(self):
        s = self.stage()
        self.play(s, "a", "b", 2, 0)
        self.play(s, "c", "d", 2, 1)
        self.play(s, "a", "c", 2, 1)
        self.play(s, "b", "d", 2, 0)
        self.play(s, "a", "d", 0, 2)
        self.play(s, "b", "c", 0, 2)
        table = s.table(0)
        assert [r["name"] for r in table] == ["c", "a", "d", "b"]      # c and a on 2 wins, c +2 legs, a +1
        assert table[1] == {"name": "a", "played": 3, "won": 2, "lost": 1, "legs_for": 4, "legs_against": 3,
                            "diff": 1, "avg3": 0.0}

    def test_the_wins_among_the_level_players_decide_before_the_average(self):
        s = tm.GroupStage([["a", "b", "c"]], 1, 1)
        self.play(s, "a", "b", 0, 1, avg=(90, 40))
        self.play(s, "b", "c", 0, 1, avg=(40, 40))
        self.play(s, "a", "c", 1, 0, avg=(90, 40))
        # all three on one win and leg difference 0, each beat one of the others: the average decides
        assert [r["name"] for r in s.table(0)][0] == "a"
        s2 = tm.GroupStage([["a", "b", "c", "d"]], 1, 1)
        self.play(s2, "a", "b", 0, 1, avg=(99, 20))     # b beat a
        self.play(s2, "a", "c", 1, 0)
        self.play(s2, "b", "d", 0, 1)
        self.play(s2, "c", "d", 1, 0)
        self.play(s2, "a", "d", 1, 0)
        self.play(s2, "b", "c", 1, 0)
        # a and b both 2 wins, diff +1; b won their match, although a has the better average
        assert [r["name"] for r in s2.table(0)][:2] == ["b", "a"]

    def test_the_average_comes_after_the_head_to_head(self):
        s = tm.GroupStage([["a", "b", "c"]], 1, 1)
        self.play(s, "a", "b", 1, 0, avg=(50, 60))
        self.play(s, "b", "c", 1, 0, avg=(60, 70))
        self.play(s, "c", "a", 1, 0, avg=(70, 50))
        assert [r["name"] for r in s.table(0)] == ["c", "b", "a"]
        assert s.table(0)[0]["avg3"] == 70.0

    def test_a_walkover_is_a_win_by_the_legs_to_win(self):
        s = self.stage()
        g, i = s.open_matches()[0]
        m = s.matches[g][i]
        s.walkover(g, i, m["a"])
        row = next(r for r in s.table(0) if r["name"] == m["b"])
        assert row["won"] == 1 and row["legs_for"] == 2 and row["legs_against"] == 0 and row["avg3"] == 0.0
        assert s.can_undo_walkover(g, i)
        s.undo_walkover(g, i)
        assert (g, i) in s.open_matches()

    def test_it_survives_being_stored(self):
        s = self.stage()
        self.play(s, "a", "b", 2, 0, avg=(60, 50))
        again = tm.GroupStage.from_dict(s.to_dict())
        assert again.table(0) == s.table(0) and again.open_matches() == s.open_matches()


class TestDecidingLeg:
    play = TestGroupTable.play

    def circle(self, advance):
        """a beats b, b beats c, c beats a, all 1:0 and no average: level on everything."""
        s = tm.GroupStage([["a", "b", "c"]], 1, advance)
        self.play(s, "a", "b", 1, 0)
        self.play(s, "b", "c", 1, 0)
        self.play(s, "c", "a", 1, 0)
        return s

    def decider(self, s):
        g, i = s.open_matches()[0]
        m = s.matches[g][i]
        assert m["decider"] and s.legs_of(g, i) == 1
        return g, i, m

    def test_players_level_on_everything_play_one_leg_all_together_when_it_matters(self):
        s = self.circle(1)
        assert not s.done
        g, i, m = self.decider(s)
        assert m["players"] == ["a", "b", "c"]
        s.record(g, i, "c", match_id="x", legs={"a": 0, "b": 0, "c": 1})
        assert s.done and [r["name"] for r in s.table(0)] == ["c", "a", "b"]     # the rest: no place that matters
        assert [r["played"] for r in s.table(0)] == [2, 2, 2]                      # the leg counts in no figure

    def test_the_rest_play_again_while_a_place_that_matters_is_still_level(self):
        s = self.circle(2)
        g, i, _ = self.decider(s)
        s.record(g, i, "b", legs={"a": 0, "b": 1, "c": 0})
        g, i, m = self.decider(s)
        assert m["players"] == ["a", "c"]
        s.record(g, i, "c", legs={"a": 0, "c": 1})
        assert s.done and [r["name"] for r in s.table(0)] == ["b", "c", "a"]
        assert s.qualified(0, 2) == "c"

    def test_a_level_place_that_does_not_matter_is_left_to_the_draw(self):
        s = tm.GroupStage([["a", "b", "c", "d"]], 1, 1)
        self.play(s, "a", "b", 1, 0)
        self.play(s, "a", "c", 1, 0)
        self.play(s, "a", "d", 1, 0)
        self.play(s, "b", "c", 1, 0)
        self.play(s, "c", "d", 1, 0)
        self.play(s, "d", "b", 1, 0)
        assert s.done and [r["name"] for r in s.table(0)] == ["a", "b", "c", "d"]

    def test_an_absent_player_ranks_last_and_the_others_play_on(self):
        s = self.circle(2)
        g, i, _ = self.decider(s)
        s.walkover(g, i, "a")
        m = s.matches[g][i]
        assert m["players"] == ["b", "c"] and not m["winner"] and not s.can_undo_walkover(g, i)
        s.walkover(g, i, "c")
        assert m["winner"] == "b"
        assert s.done and [r["name"] for r in s.table(0)] == ["b", "c", "a"]      # a was absent first

    def test_a_walkover_cannot_be_taken_back_once_a_deciding_leg_was_started(self):
        s = tm.GroupStage([["a", "b", "c"]], 1, 1)
        self.play(s, "a", "b", 1, 0)
        self.play(s, "b", "c", 1, 0)
        g, i = s.open_matches()[0]
        s.walkover(g, i, "a")                                    # c wins: level with a and b on 1:0 wins
        _, k, m = self.decider(s)
        assert s.can_undo_walkover(g, i)
        m["match_id"] = "started"
        assert not s.can_undo_walkover(g, i)
        m["match_id"] = None
        s.undo_walkover(g, i)
        assert not any(x.get("decider") for x in s.matches[0])

    def test_sure_to_move_on_counts_who_can_still_reach_the_wins(self):
        s = tm.GroupStage([["a", "b", "c", "d"]], 1, 1)
        self.play(s, "a", "b", 1, 0)
        self.play(s, "a", "c", 1, 0)
        assert s.through(0) == set()                             # d can still win all three
        self.play(s, "a", "d", 1, 0)
        assert s.through(0) == {"a"}

    def test_it_survives_being_stored(self):
        s = self.circle(2)
        g, i, _ = self.decider(s)
        s.walkover(g, i, "a")
        s.announced = ["b"]
        again = tm.GroupStage.from_dict(s.to_dict())
        assert again.to_dict() == s.to_dict() and again.open_matches() == s.open_matches()


GROUPS = [["a", "b", "c"], ["d", "e", "f"]]
SEEDS = [{"group": 0, "place": 1}, {"group": 1, "place": 2}, {"group": 1, "place": 1}, {"group": 0, "place": 2}]


class TestGroupStagePlay:
    def start(self, s, **kw):
        kw.setdefault("groups", GROUPS)
        kw.setdefault("advance", 2)
        kw.setdefault("seeds", SEEDS)
        kw.setdefault("legs_by_round", [1, 1])
        return s.start(None, **kw)

    def play_groups(self, s, winners):
        """Play every group match; the winner is the first player of `winners` that is in it."""
        while s.t.phase == "match" and len(s.t.current) == 3:
            who = next(w for w in winners if w in s.game.order)
            s.win(who)
            s.t.next()
        assert s.t.phase == "idle" and s.t.next()       # the filled bracket waits for its first match

    def test_the_group_matches_are_played_first_round_by_round_and_group_by_group(self):
        s = Setup()
        self.start(s, group_legs=2)
        snap = s.t.snapshot()
        assert snap["stage"] == "groups" and snap["current"] == {"group": 0, "index": 0}
        assert s.game.legs == 2
        assert [len(g["matches"]) for g in snap["groups"]] == [3, 3]
        assert snap["rounds"][0][0]["a"] is None and snap["seeds"] == SEEDS
        s.win(s.game.order[0])
        s.t.next()
        assert s.t.snapshot()["current"] == {"group": 1, "index": 0}

    def test_the_bracket_is_filled_from_the_tables_when_the_groups_are_done(self):
        s = Setup()
        self.start(s)
        self.play_groups(s, ["a", "d", "b", "e"])
        snap = s.t.snapshot()
        assert snap["stage"] == "knockout"
        assert [r["name"] for r in snap["groups"][0]["table"]] == ["a", "b", "c"]
        assert [r["name"] for r in snap["groups"][1]["table"]] == ["d", "e", "f"]
        assert snap["rounds"][0][0]["a"] == "a" and snap["rounds"][0][0]["b"] == "e"
        assert snap["rounds"][0][1]["a"] == "d" and snap["rounds"][0][1]["b"] == "b"
        assert snap["current"] == {"round": 0, "index": 0}
        s.win("a"); s.t.next()
        s.win("d"); s.t.next()
        s.win("a"); s.t.next()
        assert s.t.phase == "finished" and s.t.t["bracket"].winner == "a"

    def test_a_group_win_fires_no_scene_while_nobody_is_sure_to_move_on_and_is_never_the_last_match(self):
        scenes = FakeScenes()
        s = Setup(scenes=scenes)
        self.start(s, groups=[["a", "b", "c"]], seeds=None, legs_by_round=[1])
        s.win(s.game.order[0])
        assert scenes.fired == [] and s.t.snapshot()["pending"]["last"] is False
        assert s.t.snapshot()["pending"]["group"] == 0

    def test_the_scene_fires_once_for_a_player_who_is_sure_to_move_on(self):
        scenes = FakeScenes()
        s = Setup(scenes=scenes)
        self.start(s, advance=1, seeds=None, legs_by_round=[1], auto_next=False)
        self.play_groups(s, ["a", "d", "b", "e"])
        group = [e for e in scenes.fired if e[1]["group"] == 1]
        assert sorted(e[1]["player"] for e in group) == ["a", "d"]
        assert group[0] == ("tournament.advanced", {"player": group[0][1]["player"], "round": 0, "final": 0, "group": 1})
        assert sorted(s.t.t["groups"].announced) == ["a", "d"]

    def test_the_bracket_waits_for_its_first_match_after_the_countdown_of_the_last_group_match(self):
        s = Setup()
        self.start(s)
        for k in range(6):
            s.win(next(w for w in "adbe" if w in s.game.order))
            assert s.t.snapshot()["pending"]["ends_groups"] is (k == 5)
            for _ in range(3):
                FakeTimer.fire()
        snap = s.t.snapshot()
        assert snap["phase"] == "idle" and snap["stage"] == "knockout" and snap["pending"] is None
        assert all(t.cancelled for t in FakeTimer.created) and not s.x01.active
        assert s.t.next((0, 1)) and s.t.snapshot()["current"] == {"round": 0, "index": 1}
        s.win(s.game.order[0])
        assert s.t.snapshot()["pending"]["next_in"] == 3             # from here on it goes on by itself again

    def test_a_deciding_leg_is_played_by_all_level_players_over_one_leg(self):
        s = Setup()
        s.t._match_stats = lambda match_id: None                 # no averages: level on everything
        self.start(s, advance=1, seeds=None, legs_by_round=[1], group_legs=1)
        beats = {frozenset("ab"): "a", frozenset("bc"): "b", frozenset("ac"): "c"}
        for _ in range(6):
            s.win(beats.get(frozenset(s.game.order), "d" if "d" in s.game.order else "e"))
            s.t.next()
        assert s.t.snapshot()["current"] == {"group": 0, "index": 3}
        assert sorted(s.game.order) == ["a", "b", "c"] and s.game.legs == 1
        s.win("b")
        s.t.next()
        snap = s.t.snapshot()
        assert snap["stage"] == "knockout" and snap["groups"][0]["table"][0]["name"] == "b"

    def test_any_open_group_match_can_be_started_and_given_as_a_walkover(self):
        s = Setup(delay=0)
        self.start(s, auto_next=False)
        s.win(s.game.order[0])
        assert s.t.next(("g", 1, 2)) and s.t.snapshot()["current"] == {"group": 1, "index": 2}
        s.win(s.game.order[0])
        s.t.next(("g", 0, 1))
        m = s.t.t["groups"].matches[1][1]
        s.t.walkover(("g", 1, 1), m["a"])
        snap = s.t.snapshot()
        assert {"group": 1, "index": 1} in snap["undoable"]
        s.t.undo_walkover(("g", 1, 1))
        assert {"group": 1, "index": 1} in s.t.snapshot()["open"]

    def test_a_knockout_match_cannot_be_given_during_the_groups(self):
        s = Setup()
        self.start(s)
        with pytest.raises(ValueError, match="not started"):
            s.t.walkover((0, 0), "a")

    def test_the_group_stage_survives_a_restart_and_a_pause(self, tmp_path):
        s = Setup(db=StatsDB(str(tmp_path / "t.db")))
        tid = self.start(s)
        s.win(s.game.order[0])
        s.t.pause()
        again = Setup(db=StatsDB(str(tmp_path / "t.db")))
        again.t.resume(tid)
        snap = again.t.snapshot()
        assert snap["stage"] == "groups" and sum(1 for g in snap["groups"] for m in g["matches"] if m["winner"]) == 1
        assert again.t.next() and len(again.t.current) == 3

    def test_the_average_of_the_group_matches_is_taken_from_the_stats(self):
        s = Setup()
        self.start(s)
        s.win(s.game.order[0])
        s.t.next()
        m = s.t.t["groups"].matches[0][0]
        assert m["stats"] and m["stats"][m["winner"]]["darts"] > 0

    def test_a_waiting_result_counts_in_the_table_at_once_and_is_recorded_later(self):
        s = Setup()
        self.start(s, group_legs=2)
        who = s.game.order[0]
        assert [r["played"] for r in s.t.snapshot()["groups"][0]["table"]] == [0, 0, 0]
        s.win(who)
        snap = s.t.snapshot()
        group = snap["groups"][0]
        assert s.t.phase == "pending" and "stats" not in snap["pending"]
        row = group["table"][0]
        assert (row["name"], row["played"], row["won"], row["legs_for"], row["diff"]) == (who, 1, 1, 2, 2)
        assert row["avg3"] > 0 and group["matches"][0]["legs"][who] == 2
        assert s.t.t["groups"].matches[0][0]["winner"] is None and group["matches"][0]["winner"] is None
        s.t.next()
        assert s.t.snapshot()["groups"][0]["table"] == group["table"]

    def test_an_undo_takes_the_waiting_result_out_of_the_table(self):
        s = Setup()
        self.start(s)
        before = s.t.snapshot()["groups"]
        s.win(s.game.order[0])
        assert s.t.snapshot()["groups"] != before
        s.game.undo()
        assert s.t.phase == "match" and s.t.snapshot()["groups"] == before

    def test_a_walkover_while_a_result_waits_counts_next_to_it(self):
        s = Setup()
        self.start(s, auto_next=False)
        s.win(s.game.order[0])
        m = s.t.t["groups"].matches[0][1]
        s.t.walkover(("g", 0, 1), m["a"])
        assert sum(r["played"] for r in s.t.snapshot()["groups"][0]["table"]) == 4

    def test_a_deciding_leg_is_only_listed_once_the_waiting_result_is_recorded(self, monkeypatch):
        s = Setup()
        monkeypatch.setattr(s.t, "_match_stats", lambda match_id: None)      # no averages: level on everything
        self.start(s, groups=[["a", "b", "c"]], advance=2, seeds=None, legs_by_round=[1])
        beats = {frozenset("ab"): "a", frozenset("bc"): "b", frozenset("ac"): "c"}
        for k in range(3):
            s.win(beats[frozenset(s.game.order)])
            if k < 2:
                s.t.next()
        group = s.t.snapshot()["groups"][0]
        assert [r["played"] for r in group["table"]] == [2, 2, 2] and len(group["matches"]) == 3
        s.t.next()
        assert len(s.t.snapshot()["groups"][0]["matches"]) == 4

    def test_a_won_match_resumed_after_a_restart_counts_in_the_table(self):
        s = Setup()
        self.start(s)
        s.win(s.game.order[0])
        table = s.t.snapshot()["groups"][0]["table"]
        s.t.pending, s.t._pending_stats, s.t.phase, s.t.current = None, None, "idle", None
        assert s.t.adopt(s.game)
        assert s.t.snapshot()["groups"][0]["table"] == table and table[0]["played"] == 1

    def test_the_summary_counts_the_group_matches(self):
        s = Setup()
        tid = self.start(s)
        self.play_groups(s, ["a", "d", "b", "e"])
        s.win("a"); s.t.next()
        s.win("d"); s.t.next()
        s.win("a"); s.t.next()
        summary = tm.summary(s.db.get_tournament(tid), s.db)
        a = next(p for p in summary["players"] if p["name"] == "a")
        assert a["place"] == 1 and a["played"] == 4 and a["won"] == 4
        assert [g["name"] for g in summary["groups"]] == ["A", "B"]

    @pytest.mark.parametrize("kw, message", [
        ({"legs_by_round": [1]}, "2 rounds"),
        ({"group_legs": 0}, "legs to win"),
        ({"prize": {"pot": 100, "split": [50, 30, 20]}, "groups": [["a", "b", "c"]], "seeds": None,
          "legs_by_round": [1]}, "four players"),
    ])
    def test_a_setup_that_cannot_be_played_is_refused(self, kw, message):
        s = Setup()
        with pytest.raises(ValueError, match=message):
            self.start(s, **kw)

    def test_three_paying_places_need_four_who_move_on(self):
        s = Setup()
        self.start(s, prize={"pot": 100, "split": [50, 30, 20]})
        assert s.t.snapshot()["rounds"][-1][1]["a"] is None and len(s.t.snapshot()["places"]) == 3
