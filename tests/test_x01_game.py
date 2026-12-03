import pytest

from tests.conftest import drive
from breakfast.state import GameState
from breakfast.stats import StatsDB, StatsTracker
from breakfast.x01_game import X01Controller, X01Game
from tests.test_target_battle import BULL, MISS, hit, play


class Match:
    """A match played in Breakfast with what listens to it: the screen state and the statistics."""

    def __init__(self, players=("ana", "bo"), **kw):
        self.events = []
        self.state = GameState()
        self.db = StatsDB(":memory:")
        self.tracker = StatsTracker(self.db)
        kw.setdefault("bull_off", False)
        kw.setdefault("start_delay", 0)
        kw.setdefault("rng", FixedOrder())
        self.game = X01Game(list(players), self.emit, stats_db=self.db, **kw)
        self.game.announce_start()

    def emit(self, data):
        self.events.append(data)
        self.state.update(data)
        self.tracker.process(data)

    def names(self):
        return [e["event"] for e in self.events]

    def turns(self):
        return self.db._conn.execute("SELECT * FROM turns WHERE match_id = ? ORDER BY id", (self.game.match_id,)).fetchall()

    def scores(self):
        return {p["name"]: p["remaining"] for p in self.game.snapshot()["players"]}


class FixedOrder:
    """Keeps the order of the players when it is drawn."""

    def shuffle(self, items):
        pass


class Reversed:
    """Turns the order of the players around when it is drawn."""

    def shuffle(self, items):
        items.reverse()


def pull(game):
    game.on_board_state(0, [])


class TestSetup:
    @pytest.mark.parametrize("kw", [
        {"players": []}, {"players": ["ana", "Ana"]},
        {"start": 1}, {"start": 2000}, {"in_mode": "triple"}, {"out_mode": "none"}, {"legs": 0}, {"legs": 26},
    ])
    def test_a_setup_that_cannot_be_played_is_refused(self, kw):
        kw.setdefault("players", ["ana", "bo"])
        with pytest.raises(ValueError):
            X01Game(kw.pop("players"), lambda e: None, **kw)

    def test_the_match_starts_with_the_first_player_and_the_start_score(self):
        m = Match(start=301)
        assert m.names() == ["match-started"]
        assert m.state.snapshot()["match_started"] and m.state.points_start == 301
        assert m.state.remaining_scores == {"player1": 301, "player2": 301}
        assert m.state.active_player_name == "ana"
        assert m.game.snapshot()["current_player"] == "ana"
        assert [r["game_mode"] for r in m.db._conn.execute("SELECT game_mode FROM matches")] == ["X01"]

    def test_one_player_can_play_alone(self):
        m = Match(players=("ana",), start=101)
        play(m.game, hit(20, 3), hit(20, 3), hit(1, 1))      # 121 is more than is left: a bust
        assert m.scores() == {"ana": 101} and m.turns()[0]["is_bust"] == 1
        assert m.state.active_player_name == "ana" and m.names()[-1] == "darts-pulled"


class TestTurns:
    def test_three_darts_are_told_one_by_one_and_scored(self):
        m = Match()
        m.game.on_board_state(1, [hit(20, 3)])
        assert m.state.snapshot()["remaining_scores"] == {"player1": 441, "player2": 501}
        m.game.on_board_state(2, [hit(20, 3), hit(5, 1)])
        m.game.on_board_state(3, [hit(20, 3), hit(5, 1), hit(1, 1)])
        assert m.names() == ["match-started", "dart1-thrown", "dart2-thrown", "dart3-thrown", "darts-thrown"]
        assert m.state.players[0]["turn_score"] == 66 and m.state.players[0]["remaining"] == 435
        pull(m.game)
        assert m.names()[-1] == "darts-pulled"
        assert m.state.active_player_name == "bo"
        assert m.scores() == {"ana": 435, "bo": 501}
        [turn] = m.turns()
        assert (turn["player"], turn["score"], turn["remaining_before"], turn["is_bust"]) == ("ana", 66, 501, 0)

    def test_the_players_throw_in_turn(self):
        m = Match(("ana", "bo", "cy"))
        for _ in range(4):
            play(m.game, hit(20, 1), hit(20, 1), hit(20, 1))
        assert [t["player"] for t in m.turns()] == ["ana", "bo", "cy", "ana"]
        assert m.state.remaining_scores == {"player1": 381, "player2": 441, "player3": 441}

    def test_a_turn_without_a_dart_ends_by_hand_as_three_misses(self):
        m = Match()
        assert m.game.next_turn()
        assert m.state.active_player_name == "bo"
        [turn] = m.turns()
        assert (turn["player"], turn["score"], turn["darts_count"]) == ("ana", 0, 3)

    def test_a_turn_with_fewer_than_three_darts_is_stored_with_them(self):
        m = Match()
        play(m.game, hit(20, 3))
        [turn] = m.turns()
        assert (turn["score"], turn["darts_count"]) == (60, 1)


class TestBust:
    def test_below_zero_is_a_bust_and_the_score_stays(self):
        m = Match(start=40)
        play(m.game, hit(20, 3))
        assert m.names()[-2:] == ["busted", "darts-pulled"]
        assert m.scores() == {"ana": 40, "bo": 40}
        assert m.state.players[0]["is_bust"]
        [turn] = m.turns()
        assert (turn["score"], turn["is_bust"]) == (0, 1)
        assert turn["dart1"] is not None

    def test_darts_after_a_bust_do_not_count(self):
        m = Match(start=40)
        play(m.game, hit(20, 3), hit(20, 1), hit(1, 1))
        assert m.names().count("dart1-thrown") == 0
        [turn] = m.turns()
        assert turn["is_bust"] == 1 and turn["darts_count"] == 1

    def test_one_left_with_a_double_out_is_a_bust(self):
        m = Match(start=21)
        play(m.game, hit(20, 1))
        assert m.scores()["ana"] == 21 and m.turns()[0]["is_bust"] == 1

    def test_one_left_with_a_straight_out_is_not(self):
        m = Match(start=21, out_mode="straight")
        play(m.game, hit(20, 1))
        assert m.scores()["ana"] == 1

    def test_zero_with_a_single_is_a_bust_with_a_double_out(self):
        m = Match(start=20)
        play(m.game, hit(20, 1))
        assert m.scores()["ana"] == 20 and m.turns()[0]["is_bust"] == 1

    def test_the_busted_turn_does_not_open_a_double_in(self):
        m = Match(start=40, in_mode="double")
        play(m.game, hit(5, 2), hit(10, 3))      # ana: D5 opens (30 left), T10 is zero with a triple: bust
        play(m.game, hit(1, 1))                  # bo: no double, nothing counts
        play(m.game, hit(10, 1))                 # ana again: the bust took the opening back
        assert m.scores() == {"ana": 40, "bo": 40}


class TestCheckoutHint:
    def hint(self, m):
        return m.game.snapshot()["checkout"]

    def test_the_route_follows_the_darts_left_in_the_turn(self):
        m = Match(start=100)
        assert self.hint(m) == {"route": ["T20", "D20"], "bogey": False}
        m.game.on_board_state(1, [hit(20, 1)])               # 80 left, two darts
        assert self.hint(m)["route"] == ["T20", "D10"]
        m.game.on_board_state(2, [hit(20, 1), hit(1, 1)])    # 79 left, one dart: no route fits
        assert self.hint(m) is None

    def test_a_score_that_only_this_turn_cannot_finish_gets_no_bogey(self):
        m = Match(start=167)
        assert self.hint(m)["route"] == ["T20", "T19", "50"]
        m.game.on_board_state(1, [hit(20, 1)])               # 147 left, two darts: nothing, no badge
        assert self.hint(m) is None

    def test_a_bogey_score_gets_the_badge(self):
        assert self.hint(Match(start=169)) == {"route": None, "bogey": True}

    def test_a_double_in_shows_nothing_before_the_first_double(self):
        m = Match(start=100, in_mode="double")
        assert self.hint(m) is None
        m.game.on_board_state(1, [hit(10, 2)])               # opened, 80 left, two darts
        assert self.hint(m)["route"] == ["T20", "D10"]

    def test_a_bust_shows_nothing(self):
        m = Match(start=40)
        m.game.on_board_state(1, [hit(20, 3)])
        assert self.hint(m) is None

    def test_the_next_player_gets_the_route_for_their_own_score(self):
        m = Match(start=100)
        play(m.game, hit(20, 1), hit(20, 1), hit(20, 1))
        assert m.game.snapshot()["current_player"] == "bo" and self.hint(m)["route"] == ["T20", "D20"]


class TestModes:
    def test_a_double_in_scores_from_the_first_double(self):
        m = Match(in_mode="double")
        play(m.game, hit(20, 1), hit(20, 3), hit(10, 2))
        [turn] = m.turns()
        assert turn["score"] == 20 and turn["dart1_val"] == 0 and turn["dart2_val"] == 0 and turn["dart3_val"] == 20
        assert m.scores()["ana"] == 481

    def test_a_double_in_stays_open_for_the_next_turn(self):
        m = Match(in_mode="double")
        play(m.game, hit(10, 2))
        play(m.game, hit(1, 1))
        play(m.game, hit(20, 3))
        assert m.scores() == {"ana": 481 - 60, "bo": 501}

    def test_a_master_in_takes_a_triple(self):
        m = Match(in_mode="master")
        play(m.game, hit(20, 1), hit(19, 3))
        assert m.scores()["ana"] == 501 - 57

    def test_a_straight_out_finishes_with_a_single(self):
        m = Match(start=20, out_mode="straight")
        play(m.game, hit(20, 1))
        assert m.game.snapshot()["state"] == "finished"

    def test_a_master_out_finishes_with_a_triple_and_not_with_a_single(self):
        m = Match(start=60, out_mode="master")
        play(m.game, hit(20, 3))
        assert m.game.snapshot()["state"] == "finished"
        m = Match(start=20, out_mode="master")
        play(m.game, hit(20, 1))
        assert m.turns()[0]["is_bust"] == 1

    def test_the_bull_finishes_a_double_out_and_the_outer_bull_does_not(self):
        m = Match(start=50)
        play(m.game, BULL)
        assert m.game.snapshot()["state"] == "finished"
        m = Match(start=25)
        play(m.game, {"segment": {"name": "25", "number": 25, "multiplier": 1}})
        assert m.turns()[0]["is_bust"] == 1


class TestLegsAndMatch:
    def test_a_finish_wins_the_leg_and_the_next_one_starts_with_the_next_player(self):
        m = Match(("ana", "bo", "cy"), start=40, legs=2)
        play(m.game, hit(20, 2))
        assert m.names()[-3:] == ["dart1-thrown", "game-won", "darts-pulled"] or "game-won" in m.names()
        assert m.names()[-2:] == ["darts-pulled", "game-started"]
        assert m.db.legs_won_by_player(m.game.match_id) == {"ana": 1}
        snap = m.game.snapshot()
        assert snap["leg"] == 2 and snap["current_player"] == "bo" and snap["state"] == "playing"
        assert m.scores() == {"ana": 40, "bo": 40, "cy": 40}
        assert m.state.current_leg == 2 and m.state.players[0]["legs_won"] == 1
        assert m.state.active_player_name == "bo"

    def test_the_first_thrower_moves_on_each_leg(self):
        m = Match(("ana", "bo"), start=40, legs=3)
        play(m.game, hit(20, 2))                    # ana wins leg 1, bo starts leg 2
        play(m.game, hit(20, 2))                    # bo wins leg 2, ana starts leg 3
        assert m.game.snapshot()["current_player"] == "ana" and m.game.snapshot()["leg"] == 3

    def test_the_player_who_reaches_the_legs_to_win_wins_the_match(self):
        m = Match(("ana", "bo"), start=40, legs=2)
        play(m.game, hit(20, 2))
        play(m.game, hit(1, 1))
        play(m.game, hit(20, 2))
        snap = m.game.snapshot()
        assert snap["state"] == "finished" and snap["winner"] == "ana"
        assert m.names()[-1] == "match-won"
        row = m.db._conn.execute("SELECT winner, ended_at FROM matches").fetchone()
        assert row["winner"] == "ana" and row["ended_at"] is not None
        assert m.db.legs_won_by_player(m.game.match_id) == {"ana": 2}

    def test_darts_after_the_match_are_ignored(self):
        m = Match(start=40)
        play(m.game, hit(20, 2))
        n = len(m.events)
        play(m.game, hit(20, 1))
        assert len(m.events) == n

    def test_the_checkout_is_counted_in_the_statistics(self):
        m = Match(start=40)
        play(m.game, hit(20, 2))
        assert m.turns()[0]["is_checkout"] == 1
        assert m.tracker.computed_session_stats()["ana"]["co_hits"] == 1


class TestUndoAndCorrections:
    def test_undo_takes_the_last_turn_back_also_from_the_statistics(self):
        m = Match()
        play(m.game, hit(20, 3), hit(20, 3), hit(20, 3))
        assert m.game.undo() and m.game.undo() and m.game.undo()       # one dart at a time
        assert m.scores() == {"ana": 501, "bo": 501} and m.game.snapshot()["current_player"] == "ana"
        assert m.turns() == []
        assert m.state.remaining_scores == {"player1": 501, "player2": 501}
        assert m.state.active_player_name == "ana"
        assert m.tracker.computed_session_stats() == {}
        play(m.game, hit(1, 1))
        assert [t["turn"] for t in m.turns()] == [1] and m.turns()[0]["score"] == 1

    def test_undo_takes_back_the_last_dart_of_the_turn_in_progress(self):
        m = Match()
        m.game.on_board_state(1, [hit(20, 3)])
        m.game.on_board_state(2, [hit(20, 3), hit(19, 3)])
        assert m.game.undo()
        assert m.scores() == {"ana": 441, "bo": 501} and m.game.snapshot()["current_player"] == "ana"
        # the dart is still on the board: it is not counted again, the next one is
        m.game.on_board_state(2, [hit(20, 3), hit(19, 3)])
        m.game.on_board_state(3, [hit(20, 3), hit(19, 3), hit(5, 1)])
        assert m.scores()["ana"] == 436
        pull(m.game)
        assert [t["score"] for t in m.turns()] == [65] and m.game.snapshot()["current_player"] == "bo"

    def test_undo_of_the_only_dart_leaves_the_turn_empty_and_ending_it_costs_nothing(self):
        m = Match()
        m.game.on_board_state(1, [hit(20, 3)])
        assert m.game.undo()
        assert m.scores()["ana"] == 501
        pull(m.game)
        assert m.turns() == [] and m.game.snapshot()["current_player"] == "ana"

    def test_undo_of_a_dart_entered_by_hand_drops_it(self):
        m = Match()
        m.game.correct_current_dart(0, "T20")
        assert m.scores()["ana"] == 441
        assert m.game.undo()
        assert m.scores()["ana"] == 501
        m.game.on_board_state(1, [hit(5, 1)])
        assert m.scores()["ana"] == 496

    def test_undo_after_a_turn_goes_on_with_it_without_its_last_dart(self):
        m = Match()
        play(m.game, hit(20, 3), hit(20, 3), hit(20, 3))
        assert m.game.undo()
        assert m.game.snapshot()["current_player"] == "ana" and m.scores()["ana"] == 381 and m.turns() == []
        m.game.on_board_state(1, [hit(1, 1)])                       # the third dart comes in at its place
        assert m.scores()["ana"] == 380
        pull(m.game)
        assert [t["score"] for t in m.turns()] == [121] and m.game.snapshot()["current_player"] == "bo"

    def test_undo_of_a_turn_pulled_after_two_darts_goes_on_at_the_third(self):
        m = Match()
        play(m.game, hit(20, 1), hit(20, 1))                         # a third dart was not counted
        assert m.game.undo()
        assert m.game.snapshot()["current_player"] == "ana" and m.scores()["ana"] == 461 and m.turns() == []
        m.game.on_board_state(1, [hit(5, 1)])                       # it is entered at its place
        assert m.scores()["ana"] == 456
        pull(m.game)
        assert [t["score"] for t in m.turns()] == [45] and m.game.snapshot()["current_player"] == "bo"

    def test_undo_of_a_bust_before_the_third_dart_takes_the_dart_that_bust_back(self):
        m = Match(start=40)
        play(m.game, hit(20, 1), hit(20, 2))                         # 40 - 20 - 40: bust with the second dart
        assert m.game.undo()
        assert m.game.snapshot()["current_player"] == "ana" and m.scores()["ana"] == 20

    def test_undo_of_the_winning_dart_opens_the_match_without_it(self):
        m = Match(start=100)
        play(m.game, hit(20, 3), hit(20, 2))
        assert m.game.snapshot()["state"] == "finished"
        assert m.game.undo()
        snap = m.game.snapshot()
        assert snap["state"] == "playing" and snap["current_player"] == "ana" and m.scores()["ana"] == 40
        assert m.turns() == []

    def test_undo_walks_back_several_turns(self):
        m = Match()
        play(m.game, hit(20, 1))
        play(m.game, hit(19, 1))
        assert all(m.game.undo() for _ in range(4))              # each turn: its empty place, then its dart
        assert not m.game.undo()
        assert m.scores() == {"ana": 501, "bo": 501} and m.turns() == []

    def test_undo_of_the_turn_that_ended_the_match_opens_it_again(self):
        m = Match(start=40)
        play(m.game, hit(20, 2))
        assert m.game.snapshot()["state"] == "finished"
        assert m.game.undo()
        assert m.game.snapshot()["state"] == "playing" and m.scores()["ana"] == 40
        row = m.db._conn.execute("SELECT winner, ended_at FROM matches").fetchone()
        assert row["winner"] is None and row["ended_at"] is None
        assert m.db.legs_won_by_player(m.game.match_id) == {} and m.turns() == []

    def test_undo_of_a_leg_win_takes_the_leg_back(self):
        m = Match(start=40, legs=2)
        play(m.game, hit(20, 2))
        assert m.game.undo()
        snap = m.game.snapshot()
        assert snap["leg"] == 1 and snap["current_player"] == "ana" and m.scores()["ana"] == 40
        assert m.db.legs_won_by_player(m.game.match_id) == {} and m.state.current_leg == 1
        play(m.game, hit(20, 2))
        assert m.db.legs_won_by_player(m.game.match_id) == {"ana": 1}
        assert [t["turn"] for t in m.turns()] == [1]

    def test_a_dart_corrected_in_the_turn_in_progress_changes_what_it_scores(self):
        m = Match()
        m.game.on_board_state(1, [hit(20, 1)])
        m.game.correct_current_dart(0, "T20")
        pull(m.game)
        assert m.turns()[0]["score"] == 60 and m.scores()["ana"] == 441

    def test_a_correction_that_removes_a_bust_is_told_afresh_and_makes_no_calls(self):
        m = Match(start=60)
        m.game.on_board_state(1, [hit(20, 3)])           # 60 left 0 with a triple: bust (double out)
        assert "busted" in m.names()
        m.game.correct_current_dart(0, "D20")            # 40 left 20, no bust, no finish
        assert m.names()[-2:] == ["x01-resync", "dart1-thrown"] and m.events[-1].get("silent")
        assert not m.state.players[0]["is_bust"]
        pull(m.game)
        assert m.scores()["ana"] == 20 and m.turns()[0]["is_bust"] == 0

    def test_a_correction_of_a_finish_that_was_stored_takes_it_out_again(self):
        m = Match(start=20, legs=2)
        m.game.on_board_state(1, [hit(10, 2)])           # leg won, stored
        assert m.db.legs_won_by_player(m.game.match_id) == {"ana": 1}
        m.game.correct_current_dart(0, "S20")            # a single to finish: a bust with a double out
        assert m.db.legs_won_by_player(m.game.match_id) == {} and m.turns() == []
        pull(m.game)
        assert m.turns()[0]["is_bust"] == 1 and m.game.snapshot()["leg"] == 1

    def test_the_last_turn_can_be_corrected_after_it_ended(self):
        m = Match()
        play(m.game, hit(20, 1), hit(20, 1), hit(20, 1))
        assert m.game.correct_last_dart(2, "T20")
        assert m.scores() == {"ana": 501 - 100, "bo": 501} and m.game.snapshot()["current_player"] == "bo"
        [turn] = m.turns()
        assert turn["score"] == 100
        assert all(e.get("silent") for e in m.events[m.names().index("x01-resync") + 1:])

    def test_the_last_turn_can_be_corrected_after_it_ended_the_match(self):
        m = Match(start=40)
        play(m.game, hit(20, 2))
        assert m.game.correct_last_dart(0, "D10")
        snap = m.game.snapshot()
        assert snap["state"] == "playing" and m.scores()["ana"] == 20 and snap["current_player"] == "bo"
        assert m.db._conn.execute("SELECT winner FROM matches").fetchone()["winner"] is None


class TestBullOff:
    def thrower(self, m):
        return m.game.snapshot()["current_player"]

    def test_the_closest_dart_throws_first_and_the_others_follow_by_distance(self):
        m = Match(("ana", "bo", "cy"), bull_off=True)
        snap = m.game.snapshot()
        assert snap["phase"] == "bull_off" and snap["current_player"] == "ana"
        assert m.events == []                                 # the match is not started yet
        play(m.game, hit(5, 1, x=0.5, y=0.0))                 # ana: 0.5
        assert self.thrower(m) == "bo"
        play(m.game, hit(25, 1, x=0.05, y=0.0))               # bo: 0.05
        play(m.game, hit(3, 1, x=0.2, y=0.0))                 # cy: 0.2
        snap = m.game.snapshot()
        assert snap["phase"] == "playing" and snap["order"] == ["bo", "cy", "ana"]
        assert snap["current_player"] == "bo"
        assert m.names() == ["match-started"] and m.state.active_player_name == "bo"
        assert m.state.remaining_scores == {"player1": 501, "player2": 501, "player3": 501}

    def test_who_throws_first_at_the_bull_is_drawn(self):
        m = Match(("ana", "bo", "cy"), bull_off=True, rng=Reversed())
        snap = m.game.snapshot()
        assert snap["current_player"] == "cy"
        assert [p["name"] for p in snap["players"]] == ["cy", "bo", "ana"]

    def test_only_the_first_dart_of_a_visit_counts(self):
        m = Match(bull_off=True)
        play(m.game, hit(5, 1, x=0.5, y=0.0), hit(25, 2, x=0.0, y=0.0))
        assert m.game.snapshot()["current_player"] == "bo"
        assert [p["bull_off_mm"] for p in m.game.snapshot()["players"]] == [85, None]

    def test_players_tied_throw_again(self):
        m = Match(("ana", "bo", "cy"), bull_off=True)
        play(m.game, MISS)
        play(m.game, hit(25, 1, x=0.05, y=0.0))
        play(m.game, MISS)                                    # ana and cy are both far away: tied
        snap = m.game.snapshot()
        assert snap["phase"] == "bull_off" and snap["current_player"] == "ana"
        assert [p["name"] for p in snap["players"] if p["placed"]] == ["bo"]
        play(m.game, hit(1, 1, x=0.3, y=0.0))
        play(m.game, hit(1, 1, x=0.2, y=0.0))
        assert m.game.snapshot()["order"] == ["bo", "cy", "ana"]

    def test_the_throw_of_a_bull_off_can_be_undone(self):
        m = Match(bull_off=True)
        play(m.game, hit(5, 1, x=0.5, y=0.0))
        assert m.game.undo()
        assert m.game.snapshot()["current_player"] == "ana" and m.events == []

    def test_by_lot_the_match_starts_at_once(self):
        m = Match(("ana", "bo"), bull_off=False)
        assert m.names() == ["match-started"] and m.game.snapshot()["phase"] == "playing"

    def test_a_given_order_is_kept_when_asked_to(self):
        assert Match(("ana", "bo", "cy"), rng=Reversed()).game.snapshot()["order"] == ["cy", "bo", "ana"]
        assert Match(("ana", "bo", "cy"), rng=Reversed(), keep_order=True).game.snapshot()["order"] == ["ana", "bo", "cy"]

    def test_a_rematch_starts_with_the_player_after_the_last_starter(self):
        m = Match(("ana", "bo", "cy"), start=40, legs=2)
        assert m.game.snapshot()["rematch_order"] == ["bo", "cy", "ana"]       # leg 2 would start with bo
        play(m.game, hit(20, 2))                                              # ana wins leg 1, bo starts leg 2
        assert m.game.snapshot()["rematch_order"] == ["cy", "ana", "bo"]

    def test_the_first_leg_starter_is_the_first_of_the_order_and_then_it_moves_on(self):
        m = Match(("ana", "bo", "cy"), bull_off=True, start=40, legs=3)
        play(m.game, hit(5, 1, x=0.5, y=0.0))
        play(m.game, hit(5, 1, x=0.3, y=0.0))
        play(m.game, hit(5, 1, x=0.1, y=0.0))
        assert m.game.snapshot()["order"] == ["cy", "bo", "ana"]
        play(m.game, hit(20, 2))                               # cy wins leg 1
        assert m.game.snapshot()["current_player"] == "bo"


@pytest.fixture(autouse=True)
def no_start_delay(monkeypatch):
    monkeypatch.setattr("breakfast.x01_game.START_CALLS_DELAY_S", 0)


class TestBullOffPulling:
    """In the bull-off the next player is up when the darts are pulled, not when the dart lands."""

    def thrown(self, game, *throws):
        for i in range(len(throws)):
            game.on_board_state(i + 1, list(throws[:i + 1]))

    def test_the_thrower_stays_until_the_darts_are_pulled(self):
        m = Match(bull_off=True)
        self.thrown(m.game, hit(5, 1, x=0.5, y=0.0))
        snap = m.game.snapshot()
        assert snap["current_player"] == "ana" and snap["pull_darts"]
        assert [p["bull_off_mm"] for p in snap["players"]] == [85, None]
        assert snap["last_turn"]["darts"][0]["field"] == "S5"
        pull(m.game)
        snap = m.game.snapshot()
        assert snap["current_player"] == "bo" and not snap["pull_darts"]
        assert [p["bull_off_mm"] for p in snap["players"]] == [85, None]

    def test_the_last_thrower_starts_the_match_when_the_darts_are_pulled(self):
        m = Match(bull_off=True)
        play(m.game, hit(5, 1, x=0.5, y=0.0))
        self.thrown(m.game, hit(25, 1, x=0.05, y=0.0))
        assert m.events == [] and m.game.snapshot()["phase"] == "bull_off"
        pull(m.game)
        assert m.names() == ["match-started"] and m.game.snapshot()["order"] == ["bo", "ana"]
        assert [p["bull_off_mm"] for p in m.game.snapshot()["players"]] == [8, 85]     # the distances stay

    def test_a_further_dart_of_the_visit_changes_nothing(self):
        m = Match(bull_off=True)
        self.thrown(m.game, hit(5, 1, x=0.5, y=0.0), hit(25, 2, x=0.0, y=0.0))
        assert m.game.snapshot()["current_player"] == "ana"
        pull(m.game)
        assert [p["bull_off_mm"] for p in m.game.snapshot()["players"]] == [85, None]

    def test_the_dart_can_be_corrected_before_it_is_pulled(self):
        m = Match(bull_off=True)
        self.thrown(m.game, hit(5, 1, x=0.5, y=0.0))
        m.game.correct_current_dart(0, "50")
        snap = m.game.snapshot()
        assert snap["players"][0]["bull_off_mm"] == 0 and snap["last_turn"]["darts"][0]["field"] == "50"

    def test_a_dart_the_board_did_not_see_can_be_entered_and_next_goes_on(self):
        m = Match(bull_off=True)
        m.game.correct_current_dart(0, "25")
        assert m.game.snapshot()["current_player"] == "ana" and m.game.snapshot()["pull_darts"]
        assert m.game.next_turn()
        assert m.game.snapshot()["current_player"] == "bo"
        assert not m.game.next_turn()                    # nothing counted for bo yet

    def test_undo_before_the_darts_are_pulled_takes_the_throw_back(self):
        m = Match(bull_off=True)
        self.thrown(m.game, hit(5, 1, x=0.5, y=0.0))
        assert m.game.undo()
        snap = m.game.snapshot()
        assert snap["current_player"] == "ana" and snap["players"][0]["bull_off_mm"] is None


class TestScreens:
    """What the screen state shows of a match played in Breakfast."""

    def test_every_player_is_known_from_the_start(self):
        m = Match(("ana", "bo", "cy"), start=301)
        assert {i: (p["name"], p["remaining"]) for i, p in m.state.players.items()} == {
            0: ("ana", 301), 1: ("bo", 301), 2: ("cy", 301)}
        assert m.state.snapshot()["current"]["remaining"] == 301

    def test_the_player_who_is_up_has_no_turn_on_the_card(self):
        m = Match()
        play(m.game, hit(20, 3))
        bo = m.state.players[1]
        assert bo["turn_score"] == 0 and bo["throw1_raw"] is None and not bo["is_bust"]
        assert m.state.players[0]["turn_score"] == 60          # the card of the one who threw keeps it

    def test_a_bust_does_not_show_on_the_next_player(self):
        m = Match(start=40)
        play(m.game, hit(20, 3))
        assert m.state.players[0]["is_bust"] and not m.state.players[1]["is_bust"]
        assert m.state.snapshot()["current"]["is_bust"] is False

    def test_a_new_leg_sets_everybodys_score_again(self):
        m = Match(start=40, legs=2)
        play(m.game, hit(10, 1), hit(10, 1))              # ana: 20 left
        play(m.game, hit(5, 1))                           # bo: 35 left
        play(m.game, hit(10, 2))                          # ana finishes
        assert {i: p["remaining"] for i, p in m.state.players.items()} == {0: 40, 1: 40}
        assert all(p["throw1_raw"] is None for p in m.state.players.values())

    def test_the_player_is_called_after_the_darts_of_the_first_turn_are_pulled(self):
        from breakfast.caller import from_config
        from tests.conftest import FakeAudio
        audio = FakeAudio({"ana", "bo", "matchon", "20"})
        caller = from_config(audio, {})
        m = Match()
        m.game._emit_to = lambda data: (m.events.append(data), drive(caller, m.state.update(data), m.state.snapshot()),
                                        m.tracker.process(data))
        audio.calls.clear()
        play(m.game, hit(20, 1))
        assert audio.played()[-1] == "bo"


class TestController:
    def test_a_match_is_started_and_stopped_through_the_controller(self):
        events = []
        ctrl = X01Controller(events.append)
        game = ctrl.start(["ana", "bo"], bull_off=False)
        assert ctrl.active and ctrl.match_active and ctrl.game is game
        ctrl.stop()
        assert not ctrl.match_active and events[-1] == {"event": "match-ended"}

    def test_a_started_match_ends_the_one_before(self):
        events = []
        ctrl = X01Controller(events.append)
        ctrl.start(["ana", "bo"], bull_off=False)
        ctrl.start(["cy", "di"], bull_off=False)
        assert [e["event"] for e in events].count("match-ended") == 1

    def test_the_board_is_followed_while_the_match_is_active(self):
        events = []
        ctrl = X01Controller(events.append)
        ctrl.start(["ana", "bo"], bull_off=False)
        ctrl.on_board_state(1, [hit(20, 3)])
        assert events[-1]["event"] == "dart1-thrown"
        assert ctrl.next_turn() and events[-1]["event"] == "darts-pulled"

    def test_a_setup_that_cannot_be_played_is_refused(self):
        with pytest.raises(ValueError):
            X01Controller(lambda e: None).start(["ana"], start=1)


def test_a_missed_dart_is_a_miss_for_the_screens():
    m = Match()
    m.game.on_board_state(1, [MISS])
    assert m.state.players[0]["last_is_miss"] and m.state.players[0]["remaining"] == 501


class TestCalls:
    """What the caller says to the events of a match played in Breakfast."""

    def run(self, *plays, **kw):
        from breakfast.caller import from_config
        from tests.conftest import FakeAudio
        audio = FakeAudio({"matchon", "gameon", "ana", "bo", "busted", "matchshot", "gameshot", "t20", "d20", "20",
                           "180", "bull_off", "bull_off_tie"})
        caller = from_config(audio, {})
        m = Match(**kw)

        def emit(data):
            m.events.append(data)
            evt = m.state.update(data)
            if not data.get("silent"):
                drive(caller, evt, m.state.snapshot())
            m.tracker.process(data)

        m.game._emit_to = emit
        m.events.clear()
        m.game._match_started = False
        m.game._start_match()
        for turn in plays:
            play(m.game, *turn)
        return audio.played()

    def test_the_match_start_calls_the_first_player_and_the_darts_their_fields(self):
        calls = self.run([hit(20, 3), hit(20, 3), hit(20, 3)])
        assert calls[:2] == ["ana", "matchon"]
        assert calls.count("t20") == 3 and "180" in calls

    def test_a_bust_is_called(self):
        assert "busted" in self.run([hit(20, 3)], start=40)

    def test_the_winning_dart_is_called_as_the_match_shot(self):
        calls = self.run([hit(20, 2)], start=40)
        assert calls[-2:] == ["ana", "matchshot"] or calls[-1] == "matchshot"
        assert "d20" not in calls

    def test_a_leg_win_is_called_as_a_gameshot_and_the_next_leg_as_game_on(self):
        calls = self.run([hit(20, 2)], start=40, legs=2)
        assert "gameshot" in calls and calls[-1] == "gameon"


class TestMaxRounds:
    """After the max rounds without a checkout a bull-off decides the leg: the closest dart wins."""

    def two(self, rounds=2, **kw):
        kw.setdefault("start", 301)
        kw.setdefault("legs", 1)
        return Match(("ana", "bo"), max_rounds=rounds, **kw)

    def rounds(self, m, n):
        for _ in range(n):
            play(m.game, hit(1, 1))
            play(m.game, hit(1, 1))

    def test_the_bull_off_starts_when_everybody_threw_the_max_rounds(self):
        m = self.two()
        self.rounds(m, 1)
        assert m.game.snapshot()["phase"] == "playing" and m.game.snapshot()["round"] == 2
        play(m.game, hit(1, 1))
        assert m.game.snapshot()["phase"] == "playing"          # ana of round 2 is done, bo is not
        play(m.game, hit(1, 1))
        snap = m.game.snapshot()
        assert snap["phase"] == "bull_off" and snap["tiebreak"] and snap["current_player"] == "ana"

    def test_the_closest_dart_wins_the_leg_and_the_match(self):
        m = self.two()
        self.rounds(m, 2)
        play(m.game, hit(5, 1, x=0.5, y=0.0))
        play(m.game, hit(25, 1, x=0.05, y=0.0))
        snap = m.game.snapshot()
        assert snap["state"] == "finished" and snap["winner"] == "bo"
        assert m.names()[-1] == "match-won" and m.events[-1]["game"]["decidedBy"] == "bull_off"
        row = m.db._conn.execute("SELECT winner, decided FROM legs").fetchone()
        assert (row["winner"], row["decided"]) == ("bo", "bull_off")
        assert m.db._conn.execute("SELECT winner, ended_at FROM matches").fetchone()["winner"] == "bo"

    def test_the_score_of_the_winner_is_not_set_to_zero(self):
        m = self.two()
        self.rounds(m, 2)
        play(m.game, hit(25, 1, x=0.05, y=0.0))
        play(m.game, hit(5, 1, x=0.5, y=0.0))
        assert m.state.players[0]["remaining"] == 301 - 2 and m.state.players[0]["legs_won"] == 1

    def test_players_tied_for_the_closest_throw_again(self):
        m = self.two()
        self.rounds(m, 2)
        play(m.game, MISS)
        play(m.game, MISS)
        snap = m.game.snapshot()
        assert snap["phase"] == "bull_off" and snap["tiebreak"] and snap["state"] == "playing"
        play(m.game, hit(5, 1, x=0.3, y=0.0))
        play(m.game, hit(5, 1, x=0.2, y=0.0))
        assert m.game.snapshot()["winner"] == "bo"

    def test_with_more_legs_the_next_leg_starts_after_the_bull_off(self):
        m = self.two(legs=2)
        self.rounds(m, 2)
        play(m.game, hit(25, 1, x=0.05, y=0.0))
        play(m.game, hit(5, 1, x=0.5, y=0.0))
        snap = m.game.snapshot()
        assert snap["state"] == "playing" and snap["phase"] == "playing" and snap["leg"] == 2
        assert snap["current_player"] == "bo" and [p["remaining"] for p in snap["players"]] == [301, 301]
        assert m.names()[-1] == "game-started" and m.state.current_leg == 2
        assert m.game.snapshot()["round"] == 1
        assert m.db.legs_won_by_player(m.game.match_id) == {"ana": 1}

    def test_the_next_leg_counts_its_rounds_again(self):
        m = self.two(legs=2)
        self.rounds(m, 2)
        play(m.game, hit(25, 1, x=0.05, y=0.0))
        play(m.game, hit(5, 1, x=0.5, y=0.0))
        self.rounds(m, 1)
        assert m.game.snapshot()["phase"] == "playing"
        self.rounds(m, 1)
        assert m.game.snapshot()["tiebreak"]

    def test_a_checkout_before_the_max_rounds_wins_as_usual(self):
        m = self.two(start=40)
        play(m.game, hit(20, 2))
        assert m.game.snapshot()["state"] == "finished"
        assert m.db._conn.execute("SELECT decided FROM legs").fetchone()["decided"] is None

    def test_a_single_player_has_no_max_rounds(self):
        m = Match(("ana",), max_rounds=1, start=301)
        play(m.game, hit(1, 1))
        play(m.game, hit(1, 1))
        assert m.game.snapshot()["phase"] == "playing" and m.game.max_rounds is None

    @pytest.mark.parametrize("n", [0, 1000])
    def test_max_rounds_have_to_be_sensible(self, n):
        with pytest.raises(ValueError):
            X01Game(["ana", "bo"], lambda e: None, max_rounds=n)

    def test_the_rule_is_in_the_snapshot(self):
        assert self.two(rounds=15).game.snapshot()["rules"]["max_rounds"] == 15
        assert Match().game.snapshot()["rules"]["max_rounds"] is None

    def test_undo_of_the_last_bull_off_throw_takes_the_leg_back(self):
        m = self.two(legs=2)
        self.rounds(m, 2)
        play(m.game, hit(25, 1, x=0.05, y=0.0))
        play(m.game, hit(5, 1, x=0.5, y=0.0))
        assert m.db.legs_won_by_player(m.game.match_id) == {"ana": 1}
        assert m.game.undo()
        snap = m.game.snapshot()
        assert snap["phase"] == "bull_off" and snap["tiebreak"] and snap["leg"] == 1 and snap["current_player"] == "bo"
        assert m.db.legs_won_by_player(m.game.match_id) == {} and m.state.current_leg == 1
        play(m.game, hit(25, 1, x=0.01, y=0.0))
        assert m.game.snapshot()["winner"] is None and m.game.snapshot()["leg"] == 2
        assert m.db.legs_won_by_player(m.game.match_id) == {"bo": 1}

    def test_undo_of_a_match_decided_by_the_bull_off_opens_it_again(self):
        m = self.two()
        self.rounds(m, 2)
        play(m.game, hit(5, 1, x=0.5, y=0.0))
        play(m.game, hit(25, 1, x=0.05, y=0.0))
        assert m.game.undo()
        assert m.game.snapshot()["state"] == "playing" and m.game.snapshot()["tiebreak"]
        row = m.db._conn.execute("SELECT winner, ended_at FROM matches").fetchone()
        assert row["winner"] is None and row["ended_at"] is None
        assert m.db._conn.execute("SELECT COUNT(*) FROM legs").fetchone()[0] == 0

    def test_a_finish_that_was_misread_can_be_corrected_when_the_bull_off_has_begun(self):
        m = self.two(rounds=1, start=40)
        play(m.game, hit(1, 1))
        play(m.game, hit(20, 1))                                  # bo threw the D20 that finishes, read as a single
        assert m.game.snapshot()["tiebreak"]
        assert m.game.correct_last_dart(0, "D20")
        snap = m.game.snapshot()
        assert snap["state"] == "finished" and snap["winner"] == "bo" and not snap["tiebreak"]
        assert m.db._conn.execute("SELECT decided FROM legs").fetchone()["decided"] is None
        assert m.turns()[-1]["is_checkout"] == 1

    def test_a_correction_that_is_no_finish_goes_back_into_the_bull_off(self):
        m = self.two(rounds=1, start=40)
        play(m.game, hit(1, 1))
        play(m.game, hit(20, 1))
        assert m.game.correct_last_dart(0, "S19")
        snap = m.game.snapshot()
        assert snap["phase"] == "bull_off" and snap["tiebreak"] and snap["current_player"] == "ana"
        assert [t["score"] for t in m.turns()] == [1, 19]

    def test_after_a_bull_off_throw_the_last_turn_is_not_corrected_directly(self):
        m = self.two(rounds=1, start=40)
        play(m.game, hit(1, 1))
        play(m.game, hit(20, 1))
        play(m.game, hit(5, 1, x=0.5, y=0.0))
        assert not m.game.correct_last_dart(0, "D20")           # undo first

    def test_undo_in_the_bull_off_goes_back_to_the_last_turn(self):
        m = self.two(rounds=1, start=40)
        play(m.game, hit(1, 1))
        play(m.game, hit(20, 1))
        assert m.game.undo()
        snap = m.game.snapshot()
        assert snap["phase"] == "playing" and not snap["tiebreak"] and snap["current_player"] == "bo"
        play(m.game, hit(10, 2))                                    # after the 20 that stays
        assert m.game.snapshot()["winner"] == "bo"

    def test_a_leg_decided_by_the_bull_off_is_no_best_leg(self):
        m = self.two()
        self.rounds(m, 2)
        play(m.game, hit(25, 1, x=0.05, y=0.0))
        play(m.game, hit(5, 1, x=0.5, y=0.0))
        assert m.db.player_performance_summary("ana")["best_leg_darts"] is None
        m2 = Match(("cy",), start=40)
        play(m2.game, hit(20, 2))
        assert m2.db.player_performance_summary("cy")["best_leg_darts"] == 1


class FakeOnline:
    """What an online session gets from the game of this site."""

    def __init__(self):
        self.frames = []
        self.match = {"owners": {"ana": "Home", "bo": "Club"}}

    def send_dart(self, seq, player, throws):
        self.frames.append(("dart", seq, player, len(throws)))

    def send_turn(self, seq, player, throws, next_player, eliminated, winner, **extra):
        self.frames.append(("turn", seq, player, len(throws), next_player, winner, extra))

    def send_corrected(self, seq, player, throws, next_player, eliminated, winner, total=None, **extra):
        self.frames.append(("corrected", seq, player, len(throws), next_player, winner, extra))

    def send_ack(self, seq, state_hash):
        self.frames.append(("ack", seq))

    def can_play(self):
        return True

    def can_correct(self):
        return True


class TestOnline:
    def game(self, **kw):
        online = FakeOnline()
        kw.setdefault("bull_off", False)
        kw.setdefault("start", 40)
        game = X01Game(["ana", "bo"], lambda e: None, start_delay=0, keep_order=True, online=online,
                       local_players=["ana"], **kw)
        game.announce_start()
        return game, online

    def test_a_turn_thrown_here_goes_out_with_the_next_player_and_the_hash(self):
        game, online = self.game()
        game.on_board_state(1, [hit(5, 1)])
        assert online.frames[0] == ("dart", 1, "ana", 1)
        game.on_board_state(0, [])
        assert online.frames[-2:] == [("turn", 1, "ana", 1, "bo", None, {}), ("ack", 1)]
        assert game.turn_seq == 1

    def test_a_turn_of_a_remote_player_is_replayed_and_only_acknowledged(self):
        game, online = self.game()
        game.on_board_state(1, [hit(5, 1)])
        game.on_board_state(0, [])
        online.frames.clear()
        game.remote_turn("bo", [hit(10, 1), hit(10, 1), hit(10, 1)])
        assert game.scores["bo"] == 10 and game.current == "ana" and game.turn_seq == 2
        assert online.frames == [("ack", 2)]

    def test_a_player_of_another_site_is_not_played_at_this_board(self):
        game, online = self.game()
        game.remote_turn("bo", [hit(20, 1)])           # it is ana's turn
        assert game.turn_seq == 0
        game.on_board_state(0, [])
        game.on_board_state(1, [hit(5, 1)])
        game.on_board_state(0, [])
        assert not game.next_turn()                     # bo is up now, his turn is ended at his site
        assert game.undo() is False                     # the relay decides

    def test_the_turn_that_wins_carries_the_order_of_a_rematch(self):
        game, online = self.game(legs=1)
        game.on_board_state(1, [hit(20, 2)])
        sent = [f for f in online.frames if f[0] == "turn"][-1]
        assert sent == ("turn", 1, "ana", 1, None, "ana", {"rematch_order": ["bo", "ana"]})

    def test_the_throw_that_ends_the_bull_off_carries_the_order(self):
        game, online = self.game(bull_off=True)
        assert game.current == "ana"
        game.on_board_state(1, [hit(25, 1, x=0.5, y=0.0)])
        game.on_board_state(0, [])
        assert online.frames[-2] == ("turn", 1, "ana", 1, "bo", None, {})
        game.on_board_state(0, [])
        game.remote_turn("bo", [hit(25, 1, x=0.1, y=0.0)])
        assert game.order == ["bo", "ana"] and game.phase == "playing" and game.turn_seq == 2
        game.undo_online()
        assert game.order == ["ana", "bo"] and game.phase == "bull_off" and game.current == "bo" and game.turn_seq == 1

    def test_an_undo_walks_the_turn_back_on_every_site(self):
        game, online = self.game()
        game.on_board_state(1, [hit(5, 1)])
        game.on_board_state(0, [])
        before = game.state_hash()
        game.remote_turn("bo", [hit(1, 1)])
        assert game.undo_online()
        assert game.turn_seq == 1 and game.current == "bo" and game.scores["bo"] == 40
        assert online.frames[-1] == ("ack", 1)
        assert game.state_hash() != before or game.scores["ana"] == 35

    def test_darts_set_by_hand_go_out_as_they_change(self):
        game, online = self.game()
        game.correct_current_dart(0, "T20", {"x": 0.0, "y": 0.6})
        game.correct_current_dart(1, "S5")
        assert [f for f in online.frames if f[0] == "dart"] == [("dart", 1, "ana", 1), ("dart", 1, "ana", 2)]

    def test_a_dart_of_the_bull_off_set_by_hand_goes_out_too(self):
        game, online = self.game(bull_off=True)
        game.correct_current_dart(0, "25")
        assert ("dart", 1, "ana", 1) in online.frames

    def test_the_darts_of_a_player_at_another_site_are_not_sent_from_here(self):
        game, online = self.game()
        game.on_board_state(1, [hit(5, 1)])
        game.on_board_state(0, [])                      # bo is up
        online.frames.clear()
        game.correct_current_dart(0, "T20")
        assert online.frames == []

    def test_the_dart_of_the_bull_off_in_progress_is_taken_back_without_the_relay(self):
        game, online = self.game(bull_off=True)
        game.on_board_state(1, [hit(25, 1, x=0.5, y=0.0)])
        assert game.snapshot()["pull_darts"] is True
        assert game.online_local_undo()
        assert game.snapshot()["pull_darts"] is False and game.turn_seq == 0

    def test_a_dart_in_progress_is_taken_back_without_the_relay_and_the_others_are_told(self):
        game, online = self.game()
        game.on_board_state(2, [hit(20, 1), hit(5, 1)])
        online.frames.clear()
        assert game.online_local_undo()
        assert online.frames == [("dart", 1, "ana", 1)] and game.scores["ana"] == 40
        assert game.online_local_undo()
        assert online.frames[-1] == ("dart", 1, "ana", 0)           # the display of the others is cleared
        assert not game.online_local_undo()                         # no dart left: the relay takes the turn back

    def test_a_site_that_is_told_of_no_darts_clears_the_turn_it_shows(self):
        game, online = self.game()
        game.on_board_state(0, [])
        game.on_board_state(1, [hit(5, 1)])
        game.on_board_state(0, [])                                  # bo is up
        game.remote_dart("bo", [hit(20, 1), hit(20, 1)])
        assert game._last_throws
        game.remote_dart("bo", [])
        assert game._last_throws == [] and game.scores["bo"] == 40

    def test_the_relay_takes_the_turn_back_and_it_goes_on_here_without_its_last_dart(self):
        game, online = self.game()
        game.on_board_state(1, [hit(20, 1)])
        game.on_board_state(2, [hit(20, 1), hit(5, 1)])
        game.on_board_state(0, [])
        online.frames.clear()
        assert game.undo_online()
        assert game.current == "ana" and game.turn_seq == 0 and len(game._last_throws) == 1
        assert online.frames[-1] == ("dart", 1, "ana", 1)

    def test_the_relay_takes_the_turn_of_another_site_back_without_opening_it_here(self):
        game, online = self.game()
        game.on_board_state(1, [hit(5, 1)])
        game.on_board_state(0, [])
        game.remote_turn("bo", [hit(1, 1), hit(1, 1)])
        assert game.undo_online()
        assert game.current == "bo" and game._last_throws == []

    def test_hash_and_snapshot_tell_about_the_online_match(self):
        game, online = self.game()
        snap = game.snapshot()
        assert snap["online"] is True and snap["local_players"] == ["ana"]
        assert len(game.state_hash()) == 16


class TestOnlineBoard:
    """The darts of a player at another site are shown on the board display of this site."""

    def game(self):
        online = FakeOnline()
        game = X01Game(["ana", "bo"], lambda e: None, start=100, start_delay=0, keep_order=True, online=online,
                       local_players=["ana"], bull_off=False)
        game.announce_start()
        shown = []
        game.show_remote_darts = shown.append
        game.on_board_state(1, [hit(5, 1)])
        game.on_board_state(0, [])                      # ana threw, bo is up
        return game, shown

    def test_the_live_darts_are_shown_and_leave_with_the_turn(self):
        game, shown = self.game()
        game.remote_dart("bo", [hit(20, 1)])
        game.remote_dart("bo", [hit(20, 1), hit(1, 1)])
        assert [len(d) for d in shown] == [1, 2]
        game.remote_turn("bo", [hit(20, 1), hit(1, 1), hit(5, 1)])
        assert shown[-1] == []

    def test_the_darts_of_the_match_winning_turn_leave_too(self):
        online = FakeOnline()
        game = X01Game(["ana", "bo"], lambda e: None, start=40, start_delay=0, keep_order=True, online=online,
                       local_players=["ana"], bull_off=False)
        game.announce_start()
        shown = []
        game.show_remote_darts = shown.append
        game.on_board_state(1, [hit(5, 1)])
        game.on_board_state(0, [])                      # ana 5, bo is up
        game.remote_dart("bo", [hit(20, 2)])            # D20 checks out 40 and wins
        assert game.state == "finished" and shown == [[hit(20, 2)]]
        game.remote_turn("bo", [hit(20, 2)])
        assert shown[-1] == []

    def test_an_undo_clears_the_board(self):
        game, shown = self.game()
        game.remote_dart("bo", [hit(20, 1)])
        game.undo_online()
        assert shown[-1] == []

    def test_the_controller_knows_when_a_remote_player_is_up(self):
        from breakfast.x01_game import X01Controller
        ctrl = X01Controller(lambda e: None)
        assert ctrl.remote_turn_active() is False
        game, _ = self.game()
        ctrl.game = game
        assert ctrl.remote_turn_active() is True          # bo plays at the other site
        game.on_board_state(0, [])
        game.remote_turn("bo", [hit(1, 1)])
        assert ctrl.remote_turn_active() is False         # ana is up again


class TestOnlineBullOff:
    """The sites of an online bull-off agree about where every dart landed, also when a dart was moved."""

    def game(self):
        online = FakeOnline()
        game = X01Game(["ana", "bo"], lambda e: None, start=301, start_delay=0, keep_order=True, online=online,
                       local_players=["ana"], bull_off=True)
        game.announce_start()
        return game, online

    def test_a_dart_that_was_moved_at_the_other_site_is_moved_here_too(self):
        game, online = self.game()
        game.on_board_state(1, [hit(25, 1, x=0.5, y=0.0)])
        game.on_board_state(0, [])                       # ana threw, bo is up at the other site
        game.remote_dart("bo", [hit(25, 1, x=0.4, y=0.0)])
        game.remote_dart("bo", [hit(25, 1, x=0.05, y=0.0)])       # bo moved his dart
        game.remote_turn("bo", [hit(25, 1, x=0.05, y=0.0)])
        assert game.phase == "playing" and game.order == ["bo", "ana"]
        assert round(game._bo["shown"]["bo"], 3) == 0.05 and game._bo["throws"]["bo"] == {"x": 0.05, "y": 0.0}

    def test_both_sites_come_to_the_same_state_hash(self):
        a, _ = self.game()
        b_online = FakeOnline()
        b = X01Game(["ana", "bo"], lambda e: None, start=301, start_delay=0, keep_order=True, online=b_online,
                    local_players=["bo"], bull_off=True)
        b.announce_start()
        a.on_board_state(1, [hit(25, 1, x=0.5, y=0.0)])
        a.on_board_state(0, [])
        b.remote_dart("ana", [hit(25, 1, x=0.5, y=0.0)])
        b.remote_turn("ana", [hit(25, 1, x=0.5, y=0.0)])
        b.correct_current_dart(0, "25", {"x": 0.3, "y": 0.0})
        b.correct_current_dart(0, "25", {"x": 0.05, "y": 0.0})          # moved again
        b.next_turn()
        a.remote_dart("bo", [hit(25, 1, x=0.3, y=0.0)])
        a.remote_dart("bo", [hit(25, 1, x=0.05, y=0.0)])
        a.remote_turn("bo", [hit(25, 1, x=0.05, y=0.0)])
        assert a.state_hash() == b.state_hash()

    def test_the_darts_stay_on_the_board_until_the_bull_off_is_over(self):
        game, online = self.game()
        game.on_board_state(1, [hit(25, 1, x=0.5, y=0.0)])
        game.on_board_state(0, [])
        snap = game.snapshot()
        assert {p["name"]: p["bull_off_dart"] for p in snap["players"]} == {"ana": {"x": 0.5, "y": 0.0}, "bo": None}
        game.remote_dart("bo", [hit(25, 1, x=-0.1, y=0.2)])
        assert {p["name"]: p["bull_off_dart"] for p in game.snapshot()["players"]}["bo"] == {"x": -0.1, "y": 0.2}
        assert {p["name"]: p["bull_off_dart"] for p in game.snapshot()["players"]}["ana"] == {"x": 0.5, "y": 0.0}

    def test_a_position_that_came_over_the_wire_as_a_whole_number_gives_the_same_hash(self):
        a, _ = self.game()
        b_online = FakeOnline()
        b = X01Game(["ana", "bo"], lambda e: None, start=301, start_delay=0, keep_order=True, online=b_online,
                    local_players=["bo"], bull_off=True)
        b.announce_start()
        a.on_board_state(1, [hit(25, 1, x=0.4, y=0.0)])
        a.on_board_state(0, [])
        b.remote_dart("ana", [hit(25, 1, x=0.4, y=0)])                 # the relay passes 0.0 on as 0
        b.remote_turn("ana", [hit(25, 1, x=0.4, y=0)])
        assert a.state_hash() == b.state_hash()


class TestRoundAndDarts:
    """#169: the round and the darts of the leg, one number per player, counted once."""

    def card(self, m):
        "What the live card sums: the darts of the leg the backend counts."
        return sum(m.game.snapshot()["darts_in_leg"].values())

    def test_darts_set_in_the_ui_count_once_and_next_moves_the_round_on(self):
        m = Match(start=501)
        for i, field in enumerate(("S5", "S1", "D18")):
            m.game.correct_current_dart(i, field, {"x": 0.1 * i, "y": 0.7})
            assert self.card(m) == i + 1
        m.game.next_turn()
        assert self.card(m) == 3 and m.game.snapshot()["round"] == 1
        for i, field in enumerate(("S20", "S18", "T5")):
            m.game.correct_current_dart(i, field, {"x": 0.4, "y": 0.5})
            assert self.card(m) == 4 + i
        assert m.game.snapshot()["round"] == 1
        assert m.state.current_round == 1

    def test_a_pulled_turn_counts_its_darts_and_the_round_follows_the_turns(self):
        m = Match(start=501)
        assert m.game.snapshot()["round"] == 1
        play(m.game, hit(20, 3), hit(20, 3), hit(20, 3))
        assert self.card(m) == 3
        play(m.game, hit(19, 3), hit(19, 3), hit(19, 3))
        assert self.card(m) == 6
        # The round is the turns of the leg through the players of the leg, plus 1 (the ticket's rule).
        assert m.game.snapshot()["round"] == 2 and m.state.current_round == 2

    def test_a_turn_ended_by_hand_without_a_dart_counts_nothing(self):
        m = Match(start=501)
        m.game.next_turn()
        assert self.card(m) == 0
        play(m.game, hit(20, 1))
        assert self.card(m) == 1

    def test_the_first_dart_of_the_leg_counts(self):
        m = Match(start=501)
        m.game.on_board_state(1, [hit(20, 3)])
        assert self.card(m) == 1

    def test_a_bust_counts_up_to_its_dart(self):
        m = Match(start=40)
        play(m.game, hit(20, 3))
        assert self.card(m) == 1

    def test_a_correction_after_the_pull_does_not_add_a_dart(self):
        m = Match(start=501)
        play(m.game, hit(20, 3), hit(20, 3), hit(20, 3))
        m.game.correct_last_dart(0, "T19")
        assert self.card(m) == 3

    def test_one_player_throws_a_round_per_turn(self):
        m = Match(players=("ana",), legs=2)
        play(m.game, hit(20, 1))
        assert m.game.snapshot()["round"] == 2     # one turn through one player, plus 1
        play(m.game, hit(20, 1))
        assert m.game.snapshot()["round"] == 3 and self.card(m) == 2
