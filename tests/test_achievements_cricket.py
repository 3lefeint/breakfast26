"""The Cricket achievements: each one with a game that earns it and one that does not."""
import pytest

from breakfast.achievements import ACHIEVEMENTS, CRICKET, AchievementEngine
from tests.test_cricket import BULL, SBULL, close, misses
from tests.test_cricket_stats import new_game
from tests.test_target_battle import MISS, hit, play


@pytest.fixture
def engine(db):
    return AchievementEngine(db).attach()


def slow_close(game, *numbers):
    """Like close(), one number per turn, so no turn has more than 3 marks."""
    for n in numbers:
        play(game, *([BULL, SBULL, MISS] if n == 25 else [hit(n, 3), MISS, MISS]))
        if game.state == "playing" and n != numbers[-1]:
            misses(game)


def earned(db, player="anna"):
    return {r["achievement_id"] for r in db.earned_for_player(player)}


def test_the_cricket_ones_only_decide_cricket_games():
    mine = [a for a in ACHIEVEMENTS if a.mode == "cricket"]
    assert mine and all(a.game_modes == CRICKET for a in mine)
    assert all(a.applies_to("Cricket") and not a.applies_to("X01") and not a.applies_to("Killer") for a in mine)


class TestWhiteHorse:
    def test_three_different_trebles_that_count(self, db, engine):
        game = new_game(db)
        play(game, hit(20, 3), hit(19, 3), hit(18, 3))
        misses(game)
        slow_close(game, 17, 16, 15, 25)
        assert "white_horse" in earned(db)

    def test_one_number_three_times_is_not_one(self, db, engine):
        game = new_game(db)
        play(game, hit(20, 3), hit(20, 3), hit(20, 3))      # 9 marks, but one number
        misses(game)
        slow_close(game, 19, 18, 17, 16, 15, 25)
        assert "white_horse" not in earned(db)

    def test_a_treble_that_does_not_count_is_not_one(self, db, engine):
        game = new_game(db)
        play(game, hit(20, 3), MISS, MISS)
        play(game, hit(20, 3), MISS, MISS)                    # ben closes the 20 too
        play(game, hit(20, 3), hit(19, 3), hit(18, 3))        # the T20 counts for nothing
        misses(game)
        slow_close(game, 17, 16, 15, 25)
        assert "white_horse" not in earned(db)


class TestNineMarks:
    def test_one_number_three_times_while_the_opponent_is_open(self, db, engine):
        game = new_game(db)
        play(game, hit(20, 3), hit(20, 3), hit(20, 3))
        misses(game)
        slow_close(game, 19, 18, 17, 16, 15, 25)
        assert "nine_marks" in earned(db)

    def test_trebles_on_a_number_nobody_can_score_on_are_not_nine(self, db, engine):
        game = new_game(db)
        play(game, hit(20, 3), MISS, MISS)
        play(game, hit(20, 3), MISS, MISS)
        play(game, hit(20, 3), hit(19, 3), hit(18, 3))       # 6 marks
        misses(game)
        slow_close(game, 17, 16, 15, 25)
        assert "nine_marks" not in earned(db)


class TestShutout:
    def test_every_number_closed_before_the_opponent_scores(self, db, engine):
        game = new_game(db)
        slow_close(game, 20, 19, 18, 17, 16, 15, 25)
        assert "shutout" in earned(db) and "shutout" not in earned(db, "ben")

    def test_a_point_of_the_opponent_spoils_it(self, db, engine):
        game = new_game(db)
        misses(game)
        play(game, hit(20, 3), hit(20, 1), MISS)              # ben scores 20
        slow_close(game, 20, 19, 18, 17, 16, 15, 25)
        misses(game)
        play(game, hit(19, 3))                                # 57 points beat his 20
        assert game.state == "finished" and "shutout" not in earned(db)

    def test_the_team_mate_earns_it_too(self, db, engine):
        game = new_game(db, players=(), teams=[["anna", "carl"], ["ben", "tom"]])
        slow_close(game, 20, 19, 18, 17, 16, 15, 25)
        assert "shutout" in earned(db, "carl")

    @pytest.mark.parametrize("kw", [{"variant": "no_score"}, {"players": ("anna",)}])
    def test_not_in_no_score_and_not_alone(self, db, engine, kw):
        game = new_game(db, **kw)
        slow_close(game, 20, 19, 18, 17, 16, 15, 25)
        assert game.state == "finished" and "shutout" not in earned(db)


class TestNothingGivenAway:
    def test_the_opponent_only_closes_what_is_closed_already(self, db, engine):
        game = new_game(db)
        play(game, hit(20, 3), MISS, MISS)
        play(game, hit(20, 3), MISS, MISS)                    # the 20 was closed by anna first
        slow_close(game, 19, 18, 17, 16, 15, 25)
        assert "nothing_given_away" in earned(db) and "nothing_given_away" not in earned(db, "ben")

    def test_a_number_the_opponent_closes_first(self, db, engine):
        game = new_game(db)
        misses(game)
        play(game, hit(15, 3), MISS, MISS)                    # ben closes the 15 first, it scores nothing
        slow_close(game, 20, 19, 18, 17, 16, 15, 25)
        assert game.state == "finished" and "nothing_given_away" not in earned(db)

    def test_only_a_win_counts(self, db, engine):
        game = new_game(db)
        misses(game)
        slow_close(game, 20, 19, 18, 17, 16, 15, 25)          # ben wins
        assert "nothing_given_away" in earned(db, "ben") and "nothing_given_away" not in earned(db)


def test_a_match_against_a_bot_decides_neither_opponent_one(db, engine, monkeypatch):
    from breakfast.cricket import CricketController
    from tests.test_bot import sync_bots
    from tests.test_target_battle import FakeMqttPub
    monkeypatch.setattr("breakfast.cricket.aim_cricket", lambda *a: "S6")      # the 6, 10 and 13 are not in the game
    ctrl = sync_bots(CricketController(FakeMqttPub(), "autodarts", stats_db=db))
    ctrl.start(["anna", "bot"], bull_off=False, bots={"bot": 1})
    for n in (20, 19, 18, 17, 16, 15, 25):
        play(ctrl.game, *([BULL, SBULL, MISS] if n == 25 else [hit(n, 3), MISS, MISS]))
    assert ctrl.game.state == "finished" and ctrl.game.snapshot()["winner"] == "anna"
    assert not {"shutout", "nothing_given_away"} & earned(db)
