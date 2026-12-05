import json
import random

import pytest

from breakfast.killer import KillerController, KillerGame
from breakfast.stats import StatsDB
from tests.test_target_battle import BULL, MISS, FakeMqttClient, FakeMqttPub, hit, play

NUMBERS = {"ana": 20, "bo": 5, "cy": 12}


def new_game(players=("ana", "bo"), db=None, **kw):
    client = FakeMqttClient()
    kw.setdefault("numbers", {p: NUMBERS[p] for p in players})
    game = KillerGame(list(players), client, "autodarts", stats_db=db, **kw)
    game.announce_start()
    return game, client


def player(game, name):
    return next(p for p in game.snapshot()["players"] if p["name"] == name)


def lives(game):
    return {p["name"]: p["lives"] for p in game.snapshot()["players"]}


class TestSetup:
    @pytest.mark.parametrize("players, numbers", [
        ([], None), (["ana"], None), (["ana", "ana"], None),
        (["a%d" % i for i in range(21)], None),
        (["ana", "bo"], {"ana": 20, "bo": 20}),
        (["ana", "bo"], {"ana": 20, "bo": 21}),
        (["ana", "bo"], {"ana": 20}),
    ])
    def test_a_setup_that_cannot_be_played_is_refused(self, players, numbers):
        with pytest.raises(ValueError):
            KillerGame(players, FakeMqttClient(), "autodarts", numbers=numbers)

    def test_every_player_gets_a_different_number_from_1_to_20(self):
        players = [f"p{i}" for i in range(20)]
        game = KillerGame(players, FakeMqttClient(), "autodarts", rng=random.Random(1))
        assert sorted(game.numbers.values()) == list(range(1, 21))

    def test_everybody_starts_with_three_lives_and_nobody_is_a_killer(self):
        game, _ = new_game(("ana", "bo", "cy"))
        snap = game.snapshot()
        assert all(p["lives"] == 3 and not p["killer"] and not p["out"] for p in snap["players"])
        assert snap["current_player"] == "ana" and snap["state"] == "playing"
        assert snap["rules"] == {"own_goal": False, "singles": False, "bull_off": False, "throw_numbers": False,
                                 "killer_by": "double", "triple_swap": False, "triple_life": False}
        assert snap["phase"] == "playing"


class TestBecomingAKiller:
    def test_a_double_on_the_own_number(self):
        game, client = new_game()
        play(game, hit(20, 2))
        assert player(game, "ana")["killer"]
        assert [e["player"] for e in client.events("killer")] == ["ana"]

    @pytest.mark.parametrize("dart", [hit(20, 1), hit(20, 3), hit(5, 2), MISS, BULL])
    def test_nothing_else_makes_a_killer(self, dart):
        game, _ = new_game()
        play(game, dart)
        assert not player(game, "ana")["killer"]

    def test_the_status_takes_effect_at_once_for_the_next_dart_of_the_turn(self):
        game, _ = new_game()
        play(game, hit(20, 2), hit(5, 2))
        assert lives(game)["bo"] == 2

    def test_singles_never_make_a_killer_even_when_they_take_lives(self):
        game, _ = new_game(singles=True)
        play(game, hit(20, 1))
        assert not player(game, "ana")["killer"]

    def test_a_dart_before_the_double_does_not_attack(self):
        game, _ = new_game()
        play(game, hit(5, 2), hit(20, 2))
        assert lives(game)["bo"] == 3


class TestKillerBySingles:
    def test_two_singles_in_one_turn(self):
        game, client = new_game(killer_by="two_singles")
        play(game, hit(20, 1), hit(20, 1), hit(5, 2))
        assert player(game, "ana")["killer"] and lives(game)["bo"] == 2          # a killer at once
        assert [e["player"] for e in client.events("killer_singles")] == ["ana"]

    def test_two_singles_across_turns_do_not_count(self):
        game, _ = new_game(killer_by="two_singles")
        play(game, hit(20, 1))
        play(game, MISS)
        game.on_board_state(1, [hit(20, 1)])
        assert not player(game, "ana")["killer"] and player(game, "ana")["single_hits"] == 1

    def test_one_single_of_two_is_cleared_when_the_turn_ends(self):
        game, _ = new_game(killer_by="two_singles")
        game.on_board_state(1, [hit(20, 1)])
        assert player(game, "ana")["single_hits"] == 1
        game.on_board_state(0, [])
        assert player(game, "ana")["single_hits"] == 0

    def test_three_singles_across_turns(self):
        game, _ = new_game(killer_by="three_singles")
        play(game, hit(20, 1), hit(20, 1))
        play(game, MISS)
        assert player(game, "ana")["single_hits"] == 2 and not player(game, "ana")["killer"]
        play(game, hit(20, 1))
        assert player(game, "ana")["killer"] and player(game, "ana")["single_hits"] == 0

    @pytest.mark.parametrize("dart", [hit(20, 3), BULL, hit(5, 1), MISS])
    def test_triples_the_bull_and_other_numbers_do_not_count(self, dart):
        game, _ = new_game(killer_by="three_singles")
        play(game, dart)
        assert player(game, "ana")["single_hits"] == 0

    @pytest.mark.parametrize("way", ["two_singles", "three_singles"])
    def test_a_double_still_makes_a_killer_at_once(self, way):
        game, client = new_game(killer_by=way)
        play(game, hit(20, 2))
        assert player(game, "ana")["killer"] and client.events("killer")

    def test_with_the_double_only_a_single_does_not_count(self):
        game, _ = new_game()
        play(game, hit(20, 1), hit(20, 1), hit(20, 1))
        assert not player(game, "ana")["killer"] and player(game, "ana")["single_hits"] == 0
        assert game.snapshot()["singles_needed"] is None

    def test_an_unknown_way_is_refused(self):
        with pytest.raises(ValueError):
            new_game(killer_by="bull")

    def test_undo_takes_a_counted_single_back(self):
        game, _ = new_game(killer_by="three_singles")
        play(game, hit(20, 1), hit(20, 1))
        play(game, MISS)
        game.on_board_state(1, [hit(20, 1)])
        assert player(game, "ana")["killer"]
        assert game.undo()
        assert not player(game, "ana")["killer"] and player(game, "ana")["single_hits"] == 2

    def test_a_corrected_dart_counts_again(self):
        game, _ = new_game(killer_by="two_singles")
        game.on_board_state(1, [hit(20, 1)])
        game.on_board_state(2, [hit(20, 1), hit(1, 1)])
        game.correct_current_dart(1, "S20")
        assert player(game, "ana")["killer"]


class TestTripleRules:
    def test_both_triple_rules_at_once_are_refused(self):
        with pytest.raises(ValueError):
            new_game(triple_swap=True, triple_life=True)

    def test_without_a_triple_rule_a_triple_does_nothing(self):
        game, client = new_game()
        play(game, hit(5, 3))
        assert lives(game)["bo"] == 3 and not player(game, "bo")["killer"] and not client.events("killer_gained")

    def test_swap_makes_a_player_who_is_not_a_killer_one(self):
        game, client = new_game(triple_swap=True)
        play(game, hit(5, 3), hit(5, 2))
        assert player(game, "bo")["killer"] and lives(game)["bo"] == 3          # no life taken
        assert client.events("killer_gained")[0]["victim"] == "bo"

    def test_swap_takes_the_status_of_a_killer(self):
        game, client = new_game(triple_swap=True, killer_by="three_singles")
        play(game, hit(20, 2))                         # ana is a killer
        play(game, hit(5, 1), hit(20, 3))               # bo: one single counted, then a triple on ana
        assert not player(game, "ana")["killer"] and lives(game)["ana"] == 3
        assert client.events("killer_lost")[0]["victim"] == "ana"

    def test_swap_resets_the_count_of_singles(self):
        game, _ = new_game(("ana", "bo", "cy"), triple_swap=True, killer_by="three_singles")
        play(game, hit(20, 1), hit(20, 1))              # ana: 2 singles
        play(game, hit(20, 3))                           # bo: ana becomes a killer
        assert player(game, "ana")["killer"] and player(game, "ana")["single_hits"] == 0
        play(game, hit(20, 3))                           # cy: ana loses it
        assert not player(game, "ana")["killer"] and player(game, "ana")["single_hits"] == 0

    def test_a_killer_can_trigger_it_too_and_the_triple_takes_no_life(self):
        game, _ = new_game(triple_swap=True, singles=True)
        play(game, hit(20, 2))
        play(game, MISS)
        play(game, hit(5, 3))
        assert lives(game)["bo"] == 3 and player(game, "bo")["killer"]

    def test_a_triple_on_the_own_number_does_nothing(self):
        game, _ = new_game(triple_swap=True)
        play(game, hit(20, 3))
        assert not player(game, "ana")["killer"]

    def test_life_gives_the_owner_a_life_without_a_limit(self):
        game, client = new_game(triple_life=True)
        play(game, hit(5, 3), hit(5, 3))
        assert lives(game)["bo"] == 5
        assert [e["lives"] for e in client.events("life_gained")] == [4, 5]

    def test_a_player_who_is_out_stays_out(self):
        game, client = new_game(("ana", "bo", "cy"), triple_life=True)
        play(game, hit(20, 2), hit(5, 2), hit(5, 2))
        play(game, MISS)                                 # bo
        play(game, MISS)                                 # cy
        play(game, hit(5, 2))                            # ana: bo is out
        assert lives(game)["bo"] == 0
        play(game, MISS)                                 # cy
        play(game, hit(5, 3))                            # ana
        assert lives(game)["bo"] == 0 and not client.events("life_gained")

    def test_undo_takes_a_given_life_back(self):
        game, _ = new_game(triple_life=True)
        game.on_board_state(1, [hit(5, 3)])
        assert lives(game)["bo"] == 4
        assert game.undo()
        assert lives(game)["bo"] == 3


class TestAttacking:
    def killer_turn(self, game):
        play(game, hit(20, 2))                 # ana is a killer
        play(game, MISS)                       # bo throws

    def test_a_double_on_an_opponents_number_takes_a_life(self):
        game, client = new_game()
        self.killer_turn(game)
        play(game, hit(5, 2))
        assert lives(game)["bo"] == 2
        assert client.events("hit")[0]["victim"] == "bo"

    def test_the_opponent_does_not_have_to_be_a_killer(self):
        game, _ = new_game()
        self.killer_turn(game)
        play(game, hit(5, 2))
        assert not player(game, "bo")["killer"] and lives(game)["bo"] == 2

    @pytest.mark.parametrize("dart", [hit(5, 1), hit(5, 3), MISS, hit(7, 2)])
    def test_only_a_double_counts_by_default(self, dart):
        game, _ = new_game()
        self.killer_turn(game)
        play(game, dart)
        assert lives(game)["bo"] == 3

    def test_with_singles_on_a_single_takes_a_life_but_a_triple_never(self):
        game, _ = new_game(singles=True)
        self.killer_turn(game)
        play(game, hit(5, 1), hit(5, 3))
        assert lives(game)["bo"] == 2

    def test_each_dart_takes_exactly_one_life_a_double_does_not_count_twice(self):
        game, _ = new_game(singles=True)
        self.killer_turn(game)
        play(game, hit(5, 2))
        assert lives(game)["bo"] == 2

    def test_a_non_killer_takes_nothing(self):
        game, _ = new_game()
        play(game, hit(5, 2))
        assert lives(game)["bo"] == 3

    def test_a_number_nobody_has_does_nothing(self):
        game, _ = new_game()
        self.killer_turn(game)
        play(game, hit(7, 2))
        assert lives(game) == {"ana": 3, "bo": 3}

    def test_three_darts_can_take_three_lives_and_the_last_one_ends_it(self):
        game, client = new_game()
        play(game, hit(20, 2))
        play(game, MISS)
        play(game, hit(5, 2), hit(5, 2), hit(5, 2))
        snap = game.snapshot()
        assert snap["state"] == "finished" and snap["winner"] == "ana"
        assert [e["victim"] for e in client.events("out")] == ["bo"]


class TestElimination:
    def setup_three(self, **kw):
        game, client = new_game(("ana", "bo", "cy"), **kw)
        play(game, hit(20, 2))        # ana is a killer
        play(game, MISS)              # bo
        play(game, MISS)              # cy
        return game, client

    def test_a_player_without_lives_is_out_and_skipped(self):
        game, _ = self.setup_three()
        play(game, hit(5, 2), hit(5, 2), hit(5, 2))        # ana: bo is out
        assert player(game, "bo")["out"] and player(game, "bo")["lives"] == 0
        assert game.snapshot()["current_player"] == "cy"
        play(game, MISS)                                    # cy
        assert game.snapshot()["current_player"] == "ana"   # bo is skipped

    def test_an_out_players_number_is_dead(self):
        game, _ = self.setup_three()
        play(game, hit(5, 2), hit(5, 2), hit(5, 2))
        play(game, MISS)
        play(game, hit(5, 2))
        assert game.snapshot()["state"] == "playing" and lives(game)["cy"] == 3

    def test_the_last_player_wins_and_the_rest_of_the_turn_does_not_count(self):
        game, client = self.setup_three()
        play(game, hit(5, 2), hit(5, 2), hit(5, 2))        # bo out
        play(game, MISS)                                    # cy
        play(game, hit(12, 2), hit(12, 2), hit(12, 2))      # ana takes cy's three lives
        assert game.snapshot()["winner"] == "ana"
        assert [e["type"] for e in client.events("game_won")] == ["game_won"]

    def test_the_game_ends_with_the_dart_that_decides_it(self):
        game, _ = new_game()
        play(game, hit(20, 2))
        play(game, MISS)
        game.on_board_state(1, [hit(5, 2)])
        game.on_board_state(2, [hit(5, 2), hit(5, 2)])
        game.on_board_state(3, [hit(5, 2), hit(5, 2), hit(5, 2)])
        assert game.snapshot()["state"] == "finished"          # before the darts are pulled

    def test_placements_follow_the_order_they_went_out(self):
        game, _ = self.setup_three()
        play(game, hit(5, 2), hit(5, 2), hit(5, 2))        # bo is out first
        play(game, MISS)
        play(game, hit(12, 2), hit(12, 2), hit(12, 2))     # cy second
        got = {p["name"]: p["placement"] for p in game.snapshot()["players"]}
        assert got == {"ana": 1, "cy": 2, "bo": 3}

    def test_darts_after_the_game_is_over_are_ignored(self):
        game, _ = new_game()
        play(game, hit(20, 2))
        play(game, MISS)
        play(game, hit(5, 2), hit(5, 2), hit(5, 2))
        play(game, hit(20, 2))
        assert game.snapshot()["state"] == "finished"


class TestOwnGoal:
    def test_a_hit_on_the_own_number_costs_an_active_killer_a_life(self):
        game, client = new_game(own_goal=True)
        play(game, hit(20, 2), hit(20, 2))
        assert lives(game)["ana"] == 2
        assert client.events("own_goal")

    def test_the_activating_dart_is_no_own_goal(self):
        game, _ = new_game(own_goal=True)
        play(game, hit(20, 2))
        assert lives(game)["ana"] == 3

    def test_off_by_default(self):
        game, _ = new_game()
        play(game, hit(20, 2), hit(20, 2), hit(20, 2))
        assert lives(game)["ana"] == 3

    def test_the_same_hit_conditions_apply(self):
        game, _ = new_game(own_goal=True)
        play(game, hit(20, 2), hit(20, 1), hit(20, 3))
        assert lives(game)["ana"] == 3
        game, _ = new_game(own_goal=True, singles=True)
        play(game, hit(20, 2), hit(20, 1), hit(20, 3))
        assert lives(game)["ana"] == 2

    def test_a_player_who_throws_themself_out_loses_and_the_last_other_player_wins(self):
        game, _ = new_game(own_goal=True)
        play(game, hit(20, 2), hit(20, 2), hit(20, 2))        # killer, then two own goals
        play(game, MISS)
        play(game, hit(20, 2), hit(20, 2))                    # a third own goal ends ana
        snap = game.snapshot()
        assert snap["state"] == "finished" and snap["winner"] == "bo"

    def test_throwing_oneself_out_ignores_the_rest_of_the_turn(self):
        game, _ = new_game(("ana", "bo", "cy"), own_goal=True)
        play(game, hit(20, 2), hit(20, 2), hit(20, 2))
        play(game, MISS)
        play(game, MISS)
        play(game, hit(20, 2), hit(5, 2))        # own goal: out, bo's number never counted
        assert player(game, "ana")["lives"] == 0 and lives(game)["bo"] == 3


class TestCorrections:
    def test_a_tapped_dart_changes_what_the_turn_did(self):
        game, _ = new_game()
        play(game, hit(20, 2))
        play(game, MISS)
        game.on_board_state(1, [hit(5, 1)])
        assert lives(game)["bo"] == 3
        game.correct_current_dart(0, "D5")
        assert lives(game)["bo"] == 2

    def test_a_tapped_dart_that_makes_a_killer_lets_the_next_darts_attack(self):
        game, _ = new_game()
        game.on_board_state(1, [hit(3, 1)])
        game.on_board_state(2, [hit(3, 1), hit(5, 2)])
        assert lives(game)["bo"] == 3
        game.correct_current_dart(0, "D20")
        assert player(game, "ana")["killer"] and lives(game)["bo"] == 2

    def test_a_dart_the_board_missed_can_be_entered_by_hand(self):
        game, _ = new_game()
        play(game, hit(20, 2))
        play(game, MISS)
        game.on_board_state(1, [MISS])
        game.correct_current_dart(1, "D5")              # not detected, entered by hand
        assert lives(game)["bo"] == 2
        game.on_board_state(2, [MISS, hit(1, 1)])       # the next dart is the second one for the board
        assert lives(game)["bo"] == 2
        assert [d["points"] for d in game.snapshot()["darts"]] == [0, 10, 1]

    def test_a_correction_does_not_announce_the_same_event_twice(self):
        game, client = new_game()
        game.on_board_state(1, [hit(20, 2)])
        game.correct_current_dart(0, "D20")
        assert len(client.events("killer")) == 1

    def test_the_last_turn_can_be_corrected_after_it_ended_the_game(self):
        game, _ = new_game()
        play(game, hit(20, 2))
        play(game, MISS)
        play(game, hit(5, 2), hit(5, 2), hit(5, 2))
        assert game.snapshot()["state"] == "finished"
        assert game.correct_last_dart(2, "S5")          # the third dart was only a single
        snap = game.snapshot()
        assert snap["state"] == "playing" and lives(game)["bo"] == 1

    def test_the_last_turn_can_be_corrected_into_a_win(self):
        game, _ = new_game()
        play(game, hit(20, 2))
        play(game, MISS)
        play(game, hit(5, 2), hit(5, 2), hit(5, 1))
        assert game.correct_last_dart(2, "D5")
        assert game.snapshot()["winner"] == "ana"

    def test_nothing_to_correct_at_the_start(self):
        game, _ = new_game()
        assert game.correct_last_dart(0, "D5") is False


class TestUndo:
    def test_undo_walks_back_a_turn(self):
        game, _ = new_game()
        play(game, hit(20, 2))
        play(game, MISS)
        play(game, hit(5, 2))
        assert game.undo()
        assert lives(game)["bo"] == 3 and game.snapshot()["current_player"] == "ana"

    def test_undo_reopens_a_finished_game(self):
        game, _ = new_game()
        play(game, hit(20, 2))
        play(game, MISS)
        play(game, hit(5, 2), hit(5, 2), hit(5, 2))
        assert game.snapshot()["state"] == "finished"
        assert game.undo()
        assert game.snapshot()["state"] == "playing" and lives(game)["bo"] == 1     # it goes on with two darts
        assert game.snapshot()["current_player"] == "ana" and len(game.snapshot()["darts"]) == 2

    def test_undo_with_nothing_to_undo(self):
        game, _ = new_game()
        assert game.undo() is False

    def test_undo_takes_back_the_last_dart_of_the_turn_in_progress(self):
        game, _ = new_game()
        play(game, hit(20, 2))
        play(game, MISS)
        game.on_board_state(1, [hit(5, 2)])
        game.on_board_state(2, [hit(5, 2), hit(5, 2)])
        assert lives(game)["bo"] == 1
        assert game.undo()
        assert lives(game)["bo"] == 2
        assert len(game.snapshot()["darts"]) == 1 and game.snapshot()["current_player"] == "ana"
        game.on_board_state(2, [hit(5, 2), hit(5, 2)])           # the dart is still on the board: it is not seen
        assert lives(game)["bo"] == 2
        game.on_board_state(3, [hit(5, 2), hit(5, 2), hit(1, 1)])
        assert lives(game)["bo"] == 2 and len(game.snapshot()["darts"]) == 2
        game.on_board_state(0, [])
        assert game.snapshot()["current_player"] == "bo"

    def test_a_turn_taken_back_goes_on_without_its_last_dart(self):
        game, client = new_game()
        play(game, hit(20, 2))
        play(game, MISS)
        play(game, hit(5, 2), hit(5, 2), hit(1, 1))
        assert lives(game)["bo"] == 1 and game.snapshot()["current_player"] == "bo"
        play(game, MISS)                                         # bo
        shown = len(client.events("hit"))
        assert game.undo()                                       # bo's turn
        assert game.snapshot()["current_player"] == "bo" and game.snapshot()["darts"] == []
        assert game.undo()                                       # ana's turn goes on with two darts
        assert game.snapshot()["current_player"] == "ana" and len(game.snapshot()["darts"]) == 2
        assert lives(game)["bo"] == 1
        assert len(client.events("hit")) == shown                # what the two darts did is not announced again
        game.on_board_state(1, [hit(1, 1)])                      # the third dart comes in at its place
        assert len(game.snapshot()["darts"]) == 3
        game.on_board_state(0, [])
        assert game.snapshot()["current_player"] == "bo" and lives(game)["bo"] == 1

    def test_a_dart_taken_back_announces_what_the_next_dart_does_again(self):
        game, client = new_game()
        play(game, hit(20, 2))
        play(game, MISS)
        game.on_board_state(1, [hit(5, 2)])
        assert len(client.events("hit")) == 1
        assert game.undo()
        game.on_board_state(0, [])
        game.on_board_state(1, [hit(5, 2)])
        assert len(client.events("hit")) == 2

    def test_a_dart_that_ended_the_game_taken_back_opens_the_game_again(self):
        game, _ = new_game()
        play(game, hit(20, 2))
        play(game, MISS)
        game.on_board_state(1, [hit(5, 2)])
        game.on_board_state(2, [hit(5, 2)] * 2)
        game.on_board_state(3, [hit(5, 2)] * 3)
        assert game.snapshot()["state"] == "finished"
        assert game.undo()
        assert game.snapshot()["state"] == "playing" and lives(game)["bo"] == 1
        assert not player(game, "bo")["out"] and game.snapshot()["winner"] is None

    def test_a_bots_turn_is_taken_back_as_a_whole(self):
        game, _ = new_game()
        game.bot_players = {"ana"}
        play(game, hit(20, 2))
        play(game, MISS)
        play(game, hit(5, 2), hit(5, 2))
        assert lives(game)["bo"] == 1
        assert game.undo()
        assert lives(game)["bo"] == 3 and game.snapshot()["current_player"] == "ana"
        assert game.snapshot()["darts"] == []

    def test_undo_takes_back_the_killer_status(self):
        game, _ = new_game()
        play(game, hit(20, 2))
        assert game.undo()
        assert not player(game, "ana")["killer"]


class TestStats:
    @pytest.fixture
    def db(self):
        return StatsDB(":memory:")

    def test_a_game_is_stored_with_its_turns_events_and_result(self, db):
        game, _ = new_game(db=db, own_goal=True)
        play(game, hit(20, 2))
        play(game, MISS)
        play(game, hit(5, 2), hit(5, 2), hit(5, 2))
        mid = game.match_id
        assert db.match_row(mid)["game_mode"] == "Killer" and db.match_row(mid)["winner"] == "ana"
        assert db.match_row(mid)["ended_at"] is not None
        assert [r["player"] for r in db._conn.execute("SELECT player FROM killer_turns ORDER BY id")] == ["ana", "bo", "ana"]
        kinds = [r["kind"] for r in db._conn.execute("SELECT kind FROM killer_events ORDER BY id")]
        assert kinds == ["killer", "hit", "hit", "hit", "out"]
        results = db._conn.execute("SELECT player, placement, lives_left, number FROM killer_results ORDER BY placement").fetchall()
        assert [tuple(r) for r in results] == [("ana", 1, 3, 20), ("bo", 2, None, 5)]
        assert db._conn.execute("SELECT own_goal, singles FROM killer_games").fetchone()["own_goal"] == 1

    def test_the_way_and_the_triple_rules_are_stored(self, db):
        game, _ = new_game(db=db, killer_by="two_singles", triple_life=True)
        assert db.killer_rules(game.match_id) == {"own_goal": False, "singles": False, "killer_by": "two_singles",
                                                  "triple_swap": False, "triple_life": True}

    def test_a_killer_by_singles_counts_as_the_turn_it_became_one(self, db):
        game, _ = new_game(db=db, killer_by="three_singles")
        play(game, hit(20, 1), hit(20, 1))
        play(game, MISS)
        play(game, hit(20, 1), hit(5, 2), hit(5, 2))
        play(game, MISS)
        play(game, hit(5, 2))
        stats = {p["player"]: p for p in db.match_killer_stats(game.match_id)["players"]}
        assert stats["ana"]["killer_turn"] == 2

    def test_a_database_from_before_the_new_rules_is_migrated(self, tmp_path):
        import sqlite3
        path = tmp_path / "old.db"
        conn = sqlite3.connect(path)
        conn.execute("CREATE TABLE killer_games (match_id TEXT PRIMARY KEY, own_goal INTEGER NOT NULL DEFAULT 0,"
                     " singles INTEGER NOT NULL DEFAULT 0)")
        conn.execute("INSERT INTO killer_games VALUES ('m1', 1, 0)")
        conn.commit()
        conn.close()
        db = StatsDB(str(path))
        assert db.killer_rules("m1") == {"own_goal": True, "singles": False, "killer_by": "double",
                                         "triple_swap": False, "triple_life": False}

    def test_the_dart_positions_are_stored(self, db):
        game, _ = new_game(db=db)
        play(game, hit(20, 2), MISS, hit(5, 1))
        assert db._conn.execute(
            "SELECT COUNT(*) FROM dart_positions WHERE game_mode = 'Killer'").fetchone()[0] == 3

    def test_undo_removes_the_stored_turn_and_reopens_the_match(self, db):
        game, _ = new_game(db=db)
        play(game, hit(20, 2))
        play(game, MISS)
        play(game, hit(5, 2), hit(5, 2), hit(5, 2))
        game.undo()
        assert db._conn.execute("SELECT COUNT(*) FROM killer_turns").fetchone()[0] == 2
        assert db._conn.execute("SELECT COUNT(*) FROM killer_results").fetchone()[0] == 0
        assert db.match_row(game.match_id)["ended_at"] is None and db.match_row(game.match_id)["winner"] is None

    def test_a_corrected_last_turn_replaces_the_stored_one(self, db):
        game, _ = new_game(db=db)
        play(game, hit(20, 2))
        play(game, MISS)
        play(game, hit(5, 2), hit(5, 2), hit(5, 1))
        game.correct_last_dart(2, "D5")
        assert db.match_row(game.match_id)["winner"] == "ana"
        assert db._conn.execute("SELECT COUNT(*) FROM killer_turns").fetchone()[0] == 3
        assert db._conn.execute("SELECT COUNT(*) FROM killer_events WHERE kind = 'hit'").fetchone()[0] == 3

    def test_a_killer_game_is_not_counted_as_x01(self, db):
        game, _ = new_game(db=db)
        play(game, hit(20, 2))
        play(game, MISS)
        play(game, hit(5, 2), hit(5, 2), hit(5, 2))
        assert db.x01_win_counts() == {}
        assert db.match_participants(game.match_id) == ["ana", "bo"]


class TestMqtt:
    def test_the_state_is_published(self):
        game, client = new_game(("ana", "bo", "cy"))
        state = json.loads(client.last("autodarts/killer/state"))
        assert state["players"]["ana"] == {"number": 20, "lives": 3, "killer": False}
        assert client.last("autodarts/killer/active") == "true"

    def test_the_player_up_is_published_for_the_display(self):
        game, client = new_game(("ana", "bo", "cy"))
        assert [client.last(f"autodarts/killer/{t}") for t in ("current_number", "current_lives", "current_killer", "alive")] \
            == ["20", "3", "false", "3"]
        play(game, hit(20, 2))                      # ana becomes a killer, bo is up next
        assert [client.last(f"autodarts/killer/{t}") for t in ("current_number", "current_killer")] == ["5", "false"]
        play(game, hit(20, 1))                      # bo throws away, cy is up
        play(game, MISS)                            # ana is up again, a killer
        assert client.last("autodarts/killer/current_number") == "20"
        assert client.last("autodarts/killer/current_killer") == "true"

    def test_the_controller_starts_a_game_from_a_command(self):
        pub = FakeMqttPub()
        ctrl = KillerController(pub, "autodarts")
        pub.subscribed["autodarts/killer/command"](json.dumps(
            {"action": "start", "players": ["ana", "bo"], "own_goal": True, "singles": True}))
        assert ctrl.active and ctrl.game.own_goal and ctrl.game.singles
        pub.subscribed["autodarts/killer/command"](json.dumps({"action": "stop"}))
        assert not ctrl.active and ctrl.game is None

    def test_a_start_with_one_player_is_refused(self):
        pub = FakeMqttPub()
        ctrl = KillerController(pub, "autodarts")
        pub.subscribed["autodarts/killer/command"](json.dumps({"action": "start", "players": ["ana"]}))
        assert not ctrl.active

    def test_the_controller_hands_the_board_to_the_game(self):
        pub = FakeMqttPub()
        ctrl = KillerController(pub, "autodarts")
        ctrl.start(["ana", "bo"], bull_off=False, throw_numbers=False)
        number = ctrl.game.numbers["ana"]
        ctrl.on_board_state(1, [hit(number, 2)])
        assert ctrl.game.snapshot()["players"][0]["killer"]


class TestAchievementsDoNotMix:
    def test_a_killer_win_counts_as_a_game_but_not_as_an_x01_or_elimination_win(self):
        from breakfast.achievements import AchievementEngine
        db = StatsDB(":memory:")
        AchievementEngine(db).attach()
        game, _ = new_game(db=db)
        play(game, hit(20, 2))
        play(game, MISS)
        play(game, hit(5, 2), hit(5, 2), hit(5, 2))
        earned = {r["achievement_id"] for r in db.earned_for_player("ana")}
        assert "first_breakfast" in earned
        assert not earned & {"first_bite", "last_at_the_table", "target_acquired"}


class TestColors:
    def test_a_player_gets_the_color_picked_in_the_profile_and_the_others_a_different_one(self):
        db = StatsDB(":memory:")
        db.upsert_player("ana")
        db.set_player_color("ana", "#ff0000")
        ctrl = KillerController(FakeMqttPub(), "autodarts", stats_db=db)
        ctrl.start(["ana", "bo", "cy"])
        players = ctrl.game.snapshot()["players"]
        assert players[0]["color"] == "#ff0000"
        assert len({p["color"] for p in players}) == 3

    def test_a_game_without_colors_has_none(self):
        game, _ = new_game()
        assert [p["color"] for p in game.snapshot()["players"]] == [None, None]
class FakeAudio:
    def __init__(self, missing=()):
        self.played = []
        self.missing = set(missing)

    def play_name(self, name, **kwargs):
        return self.play(name, **kwargs)

    def play(self, name, **kwargs):
        self.played.append(name)
        return name not in self.missing

    def has_audio(self, name):
        return name not in self.missing

    def batch(self):
        import contextlib
        return contextlib.nullcontext()


class FakeTimer:
    created = []

    def __init__(self, interval, function, args=None, kwargs=None):
        self.interval, self.function = interval, function
        FakeTimer.created.append(self)

    def start(self):
        pass

    def fire(self):
        self.function()


@pytest.fixture
def timers(monkeypatch):
    FakeTimer.created = []
    monkeypatch.setattr("breakfast.killer.threading.Timer", FakeTimer)
    return FakeTimer.created


def with_audio(players=("ana", "bo"), audio=None, **kw):
    audio = audio or FakeAudio()
    game, _ = new_game(players, audio=audio, **kw)
    return game, audio


def heard(audio):
    played, audio.played = audio.played, []
    return played


class TestCalls:
    def test_the_match_starts_with_the_number_of_the_first_player_only(self, timers):
        game, audio = with_audio(("ana", "bo", "cy"))
        assert audio.played == [] and timers[0].interval == 0.5
        timers[0].fire()
        assert heard(audio) == ["matchon", "ana", "your_number", "20"]

    def test_every_player_hears_their_number_once_on_their_first_turn(self, timers):
        game, audio = with_audio(("ana", "bo", "cy"))
        timers[0].fire(); heard(audio)
        game.on_board_state(1, [hit(3, 1)]); game.on_board_state(0, [])
        assert heard(audio) == ["bo", "your_number", "5"]
        game.on_board_state(1, [hit(3, 1)]); game.on_board_state(0, [])
        assert heard(audio) == ["cy", "your_number", "12"]
        game.on_board_state(1, [hit(3, 1)]); game.on_board_state(0, [])
        assert heard(audio) == ["ana", "filler_after_name"]

    def test_a_player_who_is_told_their_number_is_not_also_told_it_is_their_turn(self, timers):
        game, audio = with_audio()
        timers[0].fire()
        assert "filler_after_name" not in heard(audio)

    def test_a_game_without_audio_makes_no_timer(self, timers):
        new_game()
        assert timers == []

    def test_a_killer_is_called_when_the_double_lands_and_the_next_player_when_the_darts_are_pulled(self, timers):
        game, audio = with_audio()
        timers[0].fire(); heard(audio)
        game.on_board_state(1, [hit(20, 2)])
        assert heard(audio) == ["ana", "is_killer"]
        game.on_board_state(0, [])
        assert heard(audio) == ["bo", "your_number", "5"]

    def test_a_dart_that_does_nothing_is_silent(self, timers):
        game, audio = with_audio()
        timers[0].fire(); heard(audio)
        game.on_board_state(1, [hit(3, 1)])
        assert heard(audio) == []

    def test_a_life_taken_names_the_victim(self, timers):
        game, audio = with_audio()
        play(game, hit(20, 2)); play(game, MISS)
        timers[0].fire(); heard(audio)
        game.on_board_state(1, [hit(5, 2)])
        assert heard(audio) == ["bo", "life_lost"]

    def test_a_hit_that_puts_a_player_out_is_only_called_as_the_elimination(self, timers):
        game, audio = with_audio(("ana", "bo", "cy"))
        play(game, hit(20, 2)); play(game, MISS); play(game, MISS)
        timers[0].fire(); heard(audio)
        for i in range(1, 4):
            game.on_board_state(i, [hit(5, 2)] * i)
        assert heard(audio) == ["bo", "life_lost", "bo", "life_lost", "bo", "eliminated"]

    def test_the_winner_is_called_with_the_dart_that_decides_it(self, timers):
        game, audio = with_audio()
        play(game, hit(20, 2)); play(game, MISS)
        timers[0].fire(); heard(audio)
        for i in range(1, 4):
            game.on_board_state(i, [hit(5, 2)] * i)
        assert heard(audio) == ["bo", "life_lost", "bo", "life_lost", "bo", "eliminated", "ana", "matchshot"]

    def test_an_own_goal_is_called(self, timers):
        game, audio = with_audio(own_goal=True)
        timers[0].fire(); heard(audio)
        game.on_board_state(1, [hit(20, 2)])
        game.on_board_state(2, [hit(20, 2), hit(20, 2)])
        assert heard(audio) == ["ana", "is_killer", "ana", "own_goal"]

    def test_a_name_without_a_recording_falls_back(self, timers):
        game, audio = with_audio(audio=FakeAudio(missing={"bo"}))
        play(game, hit(20, 2)); play(game, MISS)
        timers[0].fire(); heard(audio)
        game.on_board_state(1, [hit(5, 2)])
        assert heard(audio) == ["bo", "unknown_player", "life_lost"]

    def test_a_tapped_dart_that_changes_the_outcome_is_called(self, timers):
        game, audio = with_audio()
        timers[0].fire(); heard(audio)
        game.on_board_state(1, [hit(3, 1)])
        game.correct_current_dart(0, "D20")
        assert heard(audio) == ["ana", "is_killer"]

    def test_undo_and_a_corrected_last_turn_make_no_calls(self, timers):
        game, audio = with_audio()
        play(game, hit(20, 2)); play(game, MISS)
        play(game, hit(5, 2), hit(5, 2), hit(5, 1))
        timers[0].fire(); heard(audio)
        assert game.correct_last_dart(2, "D5")
        assert heard(audio) == []
        assert game.undo()
        assert heard(audio) == []


def pre_game(players=("ana", "bo", "cy"), db=None, **kw):
    client = FakeMqttClient()
    kw.setdefault("bull_off", True)
    kw.setdefault("throw_numbers", True)
    game = KillerGame(list(players), client, "autodarts", stats_db=db, **kw)
    game.announce_start()
    return game, client


NEAR = hit(20, 1, x=0.02, y=0.01)       # next to the center
MID = hit(20, 1, x=0.15, y=0.1)
FAR = hit(20, 1, x=0.5, y=0.5)


class TestNewRuleCalls:
    def test_the_new_events_are_called(self, timers):
        game, audio = with_audio(triple_swap=True, killer_by="two_singles")
        play(game, hit(20, 1), hit(20, 1))
        assert heard(audio)[:2] == ["ana", "is_killer"]
        play(game, hit(20, 3))
        assert heard(audio)[:2] == ["ana", "killer_lost"]
        play(game, hit(5, 3))
        assert heard(audio)[:2] == ["bo", "is_killer"]

    def test_a_life_gained_is_called(self, timers):
        game, audio = with_audio(triple_life=True)
        play(game, hit(5, 3))
        assert heard(audio)[:2] == ["bo", "life_gained"]

    def test_a_missing_key_is_not_called_with_the_name_alone(self, timers):
        game, audio = with_audio(audio=FakeAudio(missing={"life_gained"}), triple_life=True)
        play(game, hit(5, 3))
        assert "life_gained" not in heard(audio)[:2]


class TestBullOff:
    def test_the_game_starts_with_the_bull_off_for_the_first_player(self):
        game, _ = pre_game()
        snap = game.snapshot()
        assert snap["phase"] == "bull_off" and snap["current_player"] == "ana"
        assert snap["setup"]["bull_off"] is True

    def test_the_closest_dart_starts(self):
        game, client = pre_game(throw_numbers=False)
        play(game, FAR); play(game, NEAR)
        assert game.snapshot()["phase"] == "bull_off"
        play(game, MID)
        snap = game.snapshot()
        assert snap["phase"] == "playing" and snap["current_player"] == "bo"
        assert [e["player"] for e in client.events("starts")] == ["bo"]
        assert snap["last_turn"]["darts"] == [] and snap["turn_events"] == []

    def test_the_players_after_the_starter_follow_by_distance(self):
        game, _ = pre_game(throw_numbers=False)
        play(game, FAR); play(game, MID); play(game, NEAR)        # cy, bo, ana
        snap = game.snapshot()
        assert snap["order"] == ["cy", "bo", "ana"] and [p["name"] for p in snap["players"]] == ["cy", "bo", "ana"]
        assert snap["current_player"] == "cy"
        play(game, hit(3, 1))
        assert game.snapshot()["current_player"] == "bo"
        play(game, hit(3, 1))
        assert game.snapshot()["current_player"] == "ana"
        play(game, hit(3, 1))
        assert game.snapshot()["current_player"] == "cy"

    def test_only_the_first_dart_of_a_visit_counts(self):
        game, _ = pre_game(throw_numbers=False)
        play(game, FAR, NEAR, NEAR)
        play(game, MID); play(game, MID)
        assert game.snapshot()["current_player"] == "bo"

    def test_players_tied_for_the_closest_throw_again(self):
        game, client = pre_game(players=("ana", "bo", "cy", "dan"), throw_numbers=False)
        for dart in (NEAR, NEAR, FAR, FAR):
            play(game, dart)
        snap = game.snapshot()
        assert snap["phase"] == "bull_off" and snap["current_player"] == "ana"
        assert client.events("bull_off_tie")
        play(game, FAR)
        assert game.snapshot()["current_player"] == "bo"
        play(game, MID)                                           # bo first, ana second
        assert game.snapshot()["phase"] == "bull_off" and game.snapshot()["current_player"] == "cy"
        assert [e["player"] for e in client.events("bull_off_tie")] == ["ana", "cy"]

    def test_players_tied_for_a_later_place_throw_again_for_it(self):
        game, client = pre_game(players=("ana", "bo", "cy", "dan"), throw_numbers=False)
        for dart in (FAR, NEAR, FAR, MID):                        # bo, dan, then ana and cy tied
            play(game, dart)
        snap = game.snapshot()
        assert snap["phase"] == "bull_off" and snap["current_player"] == "ana"
        assert snap["players"][1]["bull_off_mm"] > 0 and snap["players"][0]["bull_off_mm"] is None
        play(game, MID); play(game, NEAR)                         # cy before ana
        snap = game.snapshot()
        assert snap["phase"] == "playing" and snap["order"] == ["bo", "dan", "cy", "ana"]
        assert snap["current_player"] == "bo"

    def test_undo_of_the_last_bull_off_dart_takes_the_order_back(self):
        game, _ = pre_game(throw_numbers=False)
        play(game, FAR); play(game, MID); play(game, NEAR)
        assert game.snapshot()["order"] == ["cy", "bo", "ana"]
        assert game.undo()
        snap = game.snapshot()
        assert snap["phase"] == "bull_off" and snap["order"] == ["ana", "bo", "cy"] and snap["current_player"] == "cy"

    def test_a_miss_is_the_farthest(self):
        game, _ = pre_game(throw_numbers=False)
        play(game, MISS); play(game, FAR); play(game, MISS)      # bo first, the two misses throw again
        snap = game.snapshot()
        assert snap["phase"] == "bull_off" and snap["current_player"] == "ana"
        play(game, MISS); play(game, MID)
        snap = game.snapshot()
        assert snap["order"] == ["bo", "cy", "ana"] and snap["current_player"] == "bo"

    def test_the_distance_is_shown_in_millimetres(self):
        game, _ = pre_game(throw_numbers=False)
        play(game, BULL)
        assert 0 < game.snapshot()["players"][0]["bull_off_mm"] < 10

    def test_the_first_dart_counts_as_it_lands_and_the_next_one_is_up_when_it_is_pulled(self):
        game, _ = pre_game(throw_numbers=False)
        game.on_board_state(1, [FAR])
        assert game.snapshot()["current_player"] == "ana" and game.snapshot()["players"][0]["bull_off_mm"] > 0
        game.on_board_state(0, [])
        assert game.snapshot()["current_player"] == "bo"

    def test_further_darts_of_the_visit_are_ignored_until_they_are_pulled(self):
        game, client = pre_game(throw_numbers=False)
        game.on_board_state(1, [FAR])
        game.on_board_state(2, [FAR, NEAR])
        game.on_board_state(3, [FAR, NEAR, NEAR])
        snap = game.snapshot()
        assert snap["current_player"] == "ana" and snap["darts"] == [] and snap["players"][1]["bull_off_mm"] is None
        assert len(client.events("bull_off")) == 1
        game.on_board_state(0, [])
        play(game, MID)
        assert game.snapshot()["players"][1]["bull_off_mm"] > 0

    def test_a_dart_after_the_last_throw_does_not_play_the_game(self):
        game, _ = pre_game(throw_numbers=False)
        play(game, FAR); play(game, NEAR)
        game.on_board_state(1, [MID])
        game.on_board_state(2, [MID, hit(3, 1)])
        game.on_board_state(0, [])
        snap = game.snapshot()
        assert snap["phase"] == "playing" and snap["current_player"] == "bo" and snap["last_turn"]["darts"] == []
        assert all(p["lives"] == 3 for p in snap["players"])

    def test_the_darts_of_a_visit_leave_the_screen_when_they_are_pulled(self):
        game, _ = pre_game(throw_numbers=False)
        game.on_board_state(1, [FAR])
        assert game.snapshot()["last_turn"]["player"] == "ana" and len(game.snapshot()["last_turn"]["darts"]) == 1
        game.on_board_state(0, [])
        snap = game.snapshot()
        assert snap["current_player"] == "bo" and snap["last_turn"]["darts"] == [] and snap["turn_events"] == []


class TestThrownNumbers:
    def test_without_a_bull_off_the_first_player_throws_first(self):
        game, _ = pre_game(bull_off=False)
        snap = game.snapshot()
        assert snap["phase"] == "numbers" and snap["current_player"] == "ana"
        assert [p["number"] for p in snap["players"]] == [None, None, None]

    def test_the_number_of_the_field_is_the_players_number_in_any_ring(self):
        game, client = pre_game(bull_off=False)
        play(game, hit(7, 1)); play(game, hit(12, 3))
        assert {p["name"]: p["number"] for p in game.snapshot()["players"]} == {"ana": 7, "bo": 12, "cy": None}
        assert [e["number"] for e in client.events("number")] == [7, 12]

    def test_a_taken_number_is_thrown_again(self):
        game, client = pre_game(bull_off=False)
        play(game, hit(7, 1)); play(game, hit(7, 2))
        assert game.snapshot()["current_player"] == "bo" and game.numbers == {"ana": 7}
        assert client.events("again")[0]["reason"] == "taken"
        assert not player(game, "bo")["killer"]

    @pytest.mark.parametrize("dart", [BULL, MISS, hit(25, 1)])
    def test_the_bull_and_a_miss_do_not_give_a_number(self, dart):
        game, client = pre_game(bull_off=False)
        play(game, dart)
        assert game.snapshot()["current_player"] == "ana" and game.numbers == {}
        assert client.events("again")[0]["reason"] == "no_number"

    def test_a_double_makes_a_killer_at_once(self):
        game, client = pre_game(bull_off=False)
        play(game, hit(9, 2))
        assert player(game, "ana")["killer"] and game.numbers["ana"] == 9
        assert [e["player"] for e in client.events("killer")] == ["ana"]

    def test_a_triple_or_a_single_does_not(self):
        game, _ = pre_game(bull_off=False)
        play(game, hit(9, 3)); play(game, hit(4, 1))
        assert not player(game, "ana")["killer"] and not player(game, "bo")["killer"]

    def test_the_game_starts_when_everybody_has_a_number(self):
        game, _ = pre_game(bull_off=False)
        play(game, hit(7, 1)); play(game, hit(12, 1))
        assert game.snapshot()["phase"] == "numbers"
        play(game, hit(3, 1))
        snap = game.snapshot()
        assert snap["phase"] == "playing" and snap["current_player"] == "ana"

    def test_the_bull_off_winner_throws_first_and_starts_the_game(self):
        game, _ = pre_game()
        play(game, FAR); play(game, MID); play(game, NEAR)          # cy, bo, ana
        snap = game.snapshot()
        assert snap["phase"] == "numbers" and snap["current_player"] == "cy"
        play(game, hit(7, 1)); play(game, hit(12, 1)); play(game, hit(3, 1))
        assert game.snapshot()["current_player"] == "cy" and game.snapshot()["phase"] == "playing"
        assert game.numbers == {"cy": 7, "bo": 12, "ana": 3}

    def test_the_game_plays_with_the_thrown_numbers(self):
        game, _ = pre_game(bull_off=False)
        play(game, hit(7, 1)); play(game, hit(12, 1)); play(game, hit(3, 1))
        play(game, hit(7, 2))                                   # ana is a killer
        play(game, MISS); play(game, MISS)
        play(game, hit(12, 2))
        assert lives(game)["bo"] == 2

    def test_the_first_dart_gives_the_number_as_it_lands_and_the_others_are_ignored(self):
        game, _ = pre_game(bull_off=False)
        game.on_board_state(1, [hit(7, 1)])
        game.on_board_state(2, [hit(7, 1), hit(12, 1)])
        assert game.numbers == {"ana": 7} and game.snapshot()["current_player"] == "ana"
        game.on_board_state(0, [])
        assert game.numbers == {"ana": 7} and game.snapshot()["current_player"] == "bo"

    def test_the_board_reading_the_thrown_dart_again_corrects_it(self):
        game, client = pre_game(bull_off=False)
        game.on_board_state(1, [hit(7, 1)])
        game.on_board_state(1, [hit(7, 2)])                     # the board reads the same dart as a double
        game.on_board_state(1, [hit(7, 2)])                     # more readings of it change nothing
        game.on_board_state(0, [])
        assert game.numbers == {"ana": 7} and player(game, "ana")["killer"]
        assert game.snapshot()["current_player"] == "bo"
        assert [e["number"] for e in client.events("number")] == [7, 7]

    def test_a_dart_can_be_set_by_hand_before_the_game(self):
        game, client = pre_game(bull_off=False)
        assert game.throw_before_game("D7")
        assert player(game, "ana")["killer"] and game.numbers == {"ana": 7}
        assert game.snapshot()["current_player"] == "bo"
        assert game.throw_before_game("S5")
        assert game.numbers == {"ana": 7, "bo": 5} and game.snapshot()["current_player"] == "cy"
        snap = game.snapshot()
        assert snap["last_turn"]["darts"] == [] and snap["turn_events"] == []     # pulled at once, the screen is clear

    def test_a_dart_set_by_hand_corrects_the_dart_of_the_visit_on_the_board(self):
        game, client = pre_game(bull_off=False)
        game.on_board_state(1, [hit(7, 1)])                    # ana's dart counts as a single 7
        assert game.throw_before_game("D12")                   # set by hand over it
        assert game.numbers == {"ana": 12} and player(game, "ana")["killer"]
        assert game.snapshot()["current_player"] == "ana"      # the visit goes on until the darts are pulled
        game.on_board_state(0, [])
        assert game.snapshot()["current_player"] == "bo"
        assert [e["number"] for e in client.events("number")] == [7, 12]

    def test_setting_a_dart_by_hand_into_a_taken_number_throws_again(self):
        game, _ = pre_game(bull_off=False)
        play(game, hit(7, 1))                              # ana
        game.on_board_state(1, [hit(12, 1)])               # bo's dart is on the board, counted
        assert game.throw_before_game("S7")                # corrected into a taken number
        game.on_board_state(0, [])
        assert game.numbers == {"ana": 7} and game.snapshot()["current_player"] == "bo"

    def test_undo_takes_a_number_back_and_the_killer_status_with_it(self):
        game, _ = pre_game(bull_off=False)
        play(game, hit(9, 2))
        assert game.undo()
        snap = game.snapshot()
        assert snap["current_player"] == "ana" and game.numbers == {} and not player(game, "ana")["killer"]

    def test_undo_goes_back_from_the_first_turn_into_the_numbers(self):
        game, _ = pre_game(bull_off=False)
        play(game, hit(7, 1)); play(game, hit(12, 1)); play(game, hit(3, 1))
        play(game, MISS)
        assert game.undo() and game.undo()
        assert game.snapshot()["phase"] == "numbers" and game.snapshot()["current_player"] == "cy"

    def test_without_the_option_the_numbers_are_drawn(self):
        game, _ = pre_game(bull_off=False, throw_numbers=False)
        assert game.snapshot()["phase"] == "playing" and len(set(game.numbers.values())) == 3

    def test_fixed_numbers_skip_the_throw(self):
        game, _ = pre_game(numbers={"ana": 1, "bo": 2, "cy": 3}, bull_off=False)
        assert game.snapshot()["phase"] == "playing" and game.throw_numbers is False


class TestBeforeTheGameStats:
    @pytest.fixture
    def db(self):
        return StatsDB(":memory:")

    def test_a_killer_made_by_the_number_throw_is_stored_and_undone(self, db):
        game, _ = pre_game(bull_off=False, db=db)
        play(game, hit(9, 2))
        assert db._conn.execute("SELECT kind FROM killer_events").fetchall()[0]["kind"] == "killer"
        game.undo()
        assert db._conn.execute("SELECT COUNT(*) FROM killer_events").fetchone()[0] == 0
        assert db._conn.execute("SELECT COUNT(*) FROM killer_turns").fetchone()[0] == 0

    def test_a_game_after_the_throws_stores_the_thrown_numbers(self, db):
        game, _ = pre_game(players=("ana", "bo"), bull_off=False, db=db)
        play(game, hit(9, 1)); play(game, hit(4, 1))
        play(game, hit(9, 2)); play(game, MISS)
        play(game, hit(4, 2), hit(4, 2), hit(4, 2))
        rows = db._conn.execute("SELECT player, number FROM killer_results ORDER BY placement").fetchall()
        assert [tuple(r) for r in rows] == [("ana", 9), ("bo", 4)]


class TestBeforeTheGameCalls:
    def test_the_bull_off_is_called(self, timers):
        game, audio = with_audio(("ana", "bo"), numbers=None, bull_off=True, throw_numbers=True)
        timers[0].fire()
        assert heard(audio) == ["matchon", "ana", "bull_off"]
        play(game, FAR)
        assert heard(audio) == ["bo", "bull_off"]

    def test_the_number_throw_is_called_and_the_number_is_not_told_again_on_the_first_turn(self, timers):
        game, audio = with_audio(("ana", "bo"), numbers=None, bull_off=False, throw_numbers=True)
        timers[0].fire()
        assert heard(audio) == ["matchon", "ana", "throw_number"]
        play(game, hit(7, 1))
        assert heard(audio) == ["ana", "your_number", "7", "bo", "throw_number"]
        play(game, hit(12, 1))
        assert heard(audio) == ["bo", "your_number", "12", "ana", "filler_after_name"]

    def test_a_number_that_does_not_count_is_thrown_again(self, timers):
        game, audio = with_audio(("ana", "bo"), numbers=None, bull_off=False, throw_numbers=True)
        timers[0].fire(); heard(audio)
        play(game, MISS)
        assert heard(audio) == ["ana", "throw_again", "ana", "throw_number"]

    def test_a_double_is_called_as_a_killer(self, timers):
        game, audio = with_audio(("ana", "bo"), numbers=None, bull_off=False, throw_numbers=True)
        timers[0].fire(); heard(audio)
        play(game, hit(7, 2))
        assert heard(audio) == ["ana", "your_number", "7", "ana", "is_killer", "bo", "throw_number"]


class TestBullOffCalls:
    def test_the_winner_is_called_and_then_throws_for_the_number(self, timers):
        game, audio = with_audio(("ana", "bo"), numbers=None, bull_off=True, throw_numbers=True)
        timers[0].fire(); heard(audio)
        play(game, FAR)
        heard(audio)
        play(game, NEAR)
        assert heard(audio) == ["bo", "starts_game", "bo", "throw_number"]

    def test_a_tie_is_called_and_the_tied_players_are_up_again(self, timers):
        game, audio = with_audio(("ana", "bo", "cy"), numbers=None, bull_off=True, throw_numbers=True)
        timers[0].fire(); heard(audio)
        play(game, NEAR); play(game, NEAR)
        heard(audio)
        play(game, FAR)
        assert heard(audio) == ["bull_off_tie", "ana", "bull_off"]

    def test_without_the_number_throw_the_winner_is_just_called_as_the_first_one_up(self, timers):
        game, audio = with_audio(("ana", "bo"), numbers=None, bull_off=True, throw_numbers=False)
        timers[0].fire(); heard(audio)
        play(game, FAR)
        heard(audio)
        play(game, NEAR)
        assert heard(audio) == ["bo", "your_number", str(game.numbers["bo"])]


class TestBeforeTheGameController:
    def test_a_started_game_begins_with_the_bull_off(self):
        ctrl = KillerController(FakeMqttPub(), "autodarts")
        ctrl.start(["ana", "bo"])
        assert ctrl.game.phase == "bull_off" and ctrl.game.throw_numbers is True

    def test_the_command_can_switch_both_off(self):
        pub = FakeMqttPub()
        ctrl = KillerController(pub, "autodarts")
        pub.subscribed["autodarts/killer/command"](json.dumps(
            {"action": "start", "players": ["ana", "bo"], "bull_off": False, "throw_numbers": False}))
        assert ctrl.game.phase == "playing"


class TestNext:
    def test_next_ends_a_turn_without_a_dart_and_the_next_player_is_up(self):
        game, _ = new_game()
        assert game.next_turn() is True
        assert game.snapshot()["current_player"] == "bo"

    def test_next_with_darts_entered_by_hand_scores_them(self):
        game, _ = new_game()
        game.correct_current_dart(0, "D20")
        assert game.next_turn() is True
        assert player(game, "ana")["killer"] and game.snapshot()["current_player"] == "bo"
