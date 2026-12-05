"""The computer opponent in Cricket (bot.aim_cricket) and a match with a bot."""

import random

import pytest

from breakfast import bot
from breakfast.cricket import CricketController, CricketGame
from breakfast.stats import StatsDB
from tests.test_bot import sync_bots
from tests.test_target_battle import FakeMqttClient, FakeMqttPub, hit


class Stage:
    def __init__(self, level):
        self.level = level


def game_with(variant="standard", marks=None, points=None, players=("bot", "anna")):
    game = CricketGame(list(players), FakeMqttClient(), "autodarts", variant=variant)
    for side, numbers in (marks or {}).items():
        for n, k in numbers.items():
            game.marks[side][str(n)] = k
    for side, p in (points or {}).items():
        game.points[side] = p
    return game


def aim(game, stage=5, seed=1):
    return bot.aim_cricket(game, "bot", random.Random(seed), Stage(stage))


def test_the_bull_in_the_bull_off():
    game = CricketGame(["bot", "anna"], FakeMqttClient(), "autodarts", bull_off=True)
    assert aim(game) == "50"


def test_it_closes_the_highest_open_number_first():
    assert aim(game_with()) == "T20"
    assert aim(game_with(marks={0: {20: 3, 19: 3, 18: 3, 17: 3, 16: 3, 15: 3}})) == "50"


def test_behind_on_points_it_scores_where_an_opponent_is_open():
    game = game_with(marks={0: {19: 3}, 1: {20: 3}}, points={1: 40})
    assert aim(game) == "T19"


def test_not_behind_it_closes():
    game = game_with(marks={0: {19: 3}}, points={0: 40})
    assert aim(game) == "T20"


def test_no_score_only_closes():
    game = game_with(variant="no_score", marks={0: {19: 3}, 1: {20: 3}}, points={1: 40})
    assert aim(game) == "T20"


def test_cut_throat_ahead_on_points_closes():
    game = game_with(variant="cut_throat", marks={0: {19: 3}}, points={0: 60})
    assert aim(game) == "T20"


def test_cut_throat_scores_on_the_leader():
    game = game_with(variant="cut_throat", players=("bot", "anna", "ben"),
                     marks={0: {20: 3, 19: 3}, 2: {20: 3}}, points={0: 0, 1: 5, 2: 30})
    assert aim(game) == "T20"          # only anna, the opponent with the fewest points, has the 20 open


def test_tactics_has_the_lower_numbers():
    game = game_with(variant="tactics", marks={0: {n: 3 for n in range(15, 21)}})
    assert aim(game) == "T14"


@pytest.mark.parametrize("stage, share", [(1, 0.2), (2, 0.1)])
def test_weak_stages_sometimes_pick_a_poor_target(stage, share):
    game = game_with(marks={0: {20: 3}, 1: {20: 3}})
    picks = [aim(game, stage, seed) for seed in range(2000)]
    poor = sum(1 for p in picks if p != "T19") / len(picks)
    assert share * 0.6 < poor < share * 1.4


def test_strong_stages_never_pick_a_poor_target():
    game = game_with(marks={0: {20: 3}, 1: {20: 3}})
    assert {aim(game, 3, seed) for seed in range(200)} == {"T19"}


@pytest.fixture
def db(tmp_path):
    return StatsDB(str(tmp_path / "stats.db"))


def test_a_bot_plays_a_whole_match_and_stays_out_of_the_stats(db):
    ctrl = sync_bots(CricketController(FakeMqttPub(), "autodarts", stats_db=db))
    ctrl.start(["anna", "bot"], bull_off=False, bots={"bot": 5})
    game = ctrl.game
    for _ in range(200):
        if game.state == "finished":
            break
        if game.current_player == "anna":
            ctrl.on_board_state(1, [hit(1, 1)])
            ctrl.on_board_state(0, [])
    assert game.state == "finished"
    assert game.snapshot()["winner"] == "bot"
    match = db._conn.execute("SELECT has_bot, winner FROM matches").fetchone()
    assert match["has_bot"] == 1 and match["winner"] is None
    assert [r["player"] for r in db._conn.execute("SELECT player FROM match_sides")] == ["anna"]


def test_a_bot_throws_the_bull_off(db):
    ctrl = sync_bots(CricketController(FakeMqttPub(), "autodarts", stats_db=db))
    ctrl.start(["bot", "anna"], bull_off=True, bots={"bot": 5})
    game = ctrl.game
    assert game.phase == "bull_off" and game.current_player == "anna"
    ctrl.on_board_state(1, [hit(1, 1, 0.6, 0.6)])
    ctrl.on_board_state(0, [])
    assert game.phase == "playing"
