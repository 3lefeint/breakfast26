"""Cricket (breakfast/cricket.py): marks, points, the variants, legs, teams, max rounds, undo, corrections, resume."""

import pytest

from breakfast.cricket import CricketController, CricketGame, numbers_of
from breakfast.stats import StatsDB
from tests.test_target_battle import BULL, MISS, FakeMqttClient, FakeMqttPub, hit, play

SBULL = {"segment": {"name": "25", "number": 25, "multiplier": 1}, "coords": {"x": 0.05, "y": 0.03}}


def new_game(players=("anna", "ben"), db=None, **kw):
    game = CricketGame(list(players), FakeMqttClient(), "autodarts", stats_db=db, **kw)
    game.announce_start()
    return game


def side(game, i):
    return game.snapshot()["sides"][i]


def close(game, *numbers):
    """The player who is up closes *numbers* with trebles (the bull with a bullseye and a single bull), three darts
    per turn; the other side misses in between."""
    darts = []
    for n in numbers:
        darts += [BULL, SBULL] if n == 25 else [hit(n, 3)]
    while darts:
        chunk, darts = darts[:3], darts[3:]
        play(game, *chunk)
        if darts and game.state == "playing":
            play(game, MISS, MISS, MISS)


def misses(game):
    play(game, MISS, MISS, MISS)


class TestSetup:
    def test_numbers_of_the_variants(self):
        assert numbers_of("standard") == [20, 19, 18, 17, 16, 15, 25]
        assert numbers_of("tactics") == list(range(20, 9, -1)) + [25]

    @pytest.mark.parametrize("kw", [{"variant": "x"}, {"max_rounds": 0}, {"legs": 0},
                                    {"teams": [["anna", "ben"], ["carl"]]}])
    def test_a_setup_that_cannot_be_played_is_refused(self, kw):
        with pytest.raises(ValueError):
            CricketGame(["anna", "ben"], FakeMqttClient(), "autodarts", **kw)

    def test_nine_players_are_too_many(self):
        with pytest.raises(ValueError):
            CricketGame([f"p{i}" for i in range(9)], FakeMqttClient(), "autodarts")

    def test_start(self):
        snap = new_game().snapshot()
        assert snap["current_player"] == "anna" and snap["phase"] == "playing"
        assert all(v == 0 for v in snap["sides"][0]["marks"].values())


class TestMarks:
    def test_single_double_treble_and_the_bull(self):
        game = new_game()
        play(game, hit(20, 1), hit(19, 2), hit(18, 3))
        marks = side(game, 0)["marks"]
        assert (marks["20"], marks["19"], marks["18"]) == (1, 2, 3)
        misses(game)
        play(game, SBULL, BULL)
        assert side(game, 0)["marks"]["25"] == 3

    def test_numbers_outside_the_game_do_nothing(self):
        game = new_game()
        play(game, hit(14, 3), hit(1, 3), MISS)
        assert all(v == 0 for v in side(game, 0)["marks"].values())

    def test_extra_marks_score_while_an_opponent_is_open(self):
        game = new_game()
        play(game, hit(20, 3), hit(20, 3), hit(20, 1))
        assert side(game, 0)["points"] == 80

    def test_no_points_on_a_number_everybody_closed(self):
        game = new_game()
        play(game, hit(20, 3), MISS, MISS)
        play(game, hit(20, 3), hit(20, 3), MISS)
        assert side(game, 1)["points"] == 0
        assert 20 in game.snapshot()["closed_by_all"]

    def test_cut_throat_gives_the_points_to_the_open_opponents(self):
        game = new_game(("anna", "ben", "carl"), variant="cut_throat")
        play(game, hit(20, 3), hit(20, 2), MISS)
        assert [side(game, i)["points"] for i in range(3)] == [0, 40, 40]

    def test_no_score_has_no_points(self):
        game = new_game(variant="no_score")
        play(game, hit(20, 3), hit(20, 3), MISS)
        assert side(game, 0)["points"] == 0


class TestWinningALeg:
    def test_standard_closed_and_not_behind(self):
        game = new_game()
        close(game, 20, 19, 18, 17, 16, 15, 25)
        assert game.state == "finished"
        assert game.snapshot()["winner"] == "anna"

    def test_standard_closed_but_behind_plays_on(self):
        game = new_game()
        misses(game)
        play(game, hit(20, 3), hit(20, 3), hit(20, 3))        # ben 120 points
        close(game, 20, 19, 18, 17, 16, 15, 25)
        assert game.state == "playing"

    def test_the_winning_dart_ends_the_turn(self):
        game = new_game()
        close(game, 20, 19, 18, 17, 16, 15)
        misses(game)
        game.on_board_state(1, [BULL])
        game.on_board_state(2, [BULL, BULL])                  # the second dart closes the bull and wins
        game.on_board_state(3, [BULL, BULL, hit(20, 3)])
        assert game.state == "finished"
        assert len(game.snapshot()["last_turn"]["darts"]) == 2

    def test_cut_throat_needs_the_fewest_points(self):
        game = new_game(variant="cut_throat")
        play(game, hit(20, 3), hit(20, 3), MISS)              # ben gets 60
        close_rest = [19, 18, 17, 16, 15, 25]
        misses(game)
        close(game, *close_rest)
        assert game.state == "finished" and game.snapshot()["winner"] == "anna"

    @pytest.mark.parametrize("carl, winner", [(0, "anna"), (20, None)])
    def test_cut_throat_won_by_the_dart_of_another_side(self, carl, winner):
        """anna has closed everything with 60 points; ben's points for carl leave nobody below her."""
        game = new_game(("anna", "ben", "carl"), variant="cut_throat")
        misses(game)
        game.marks[0] = dict.fromkeys(game.marks[0], 3)
        game.marks[1]["20"] = 3
        game.points = [60, 60 if winner else 40, carl]
        game._turn_start = game._state_of()
        assert side(game, 0)["points_short"] == (60 if winner else 40)
        play(game, hit(20, 3), MISS, MISS)
        snap = game.snapshot()
        assert snap["winner"] == winner
        assert snap["state"] == ("finished" if winner else "playing")
        assert side(game, 0)["points_short"] == (0 if winner else 20)
        if winner:
            assert len(snap["last_turn"]["darts"]) == 1
            assert snap["last_turn"]["events"][-1]["side"] == 0
            game.undo()
            assert game.state == "playing" and game.snapshot()["current_player"] == "ben"

    def test_the_points_short_with_everything_closed(self):
        game = new_game()
        misses(game)
        play(game, hit(20, 3), hit(20, 3), hit(20, 3))        # ben 120 points
        assert side(game, 0)["points_short"] == 0             # anna still has numbers open
        close(game, 20, 19, 18, 17, 16, 15, 25)
        assert side(game, 0)["points_short"] == 120

    def test_no_score_first_to_close(self):
        game = new_game(variant="no_score")
        close(game, 20, 19, 18, 17, 16, 15, 25)
        assert game.snapshot()["winner"] == "anna"

    def test_legs_and_the_start_alternates(self):
        game = new_game(legs=2)
        close(game, 20, 19, 18, 17, 16, 15, 25)
        snap = game.snapshot()
        assert snap["state"] == "playing" and snap["leg"] == 2
        assert snap["sides"][0]["legs_won"] == 1
        assert snap["current_player"] == "ben"
        assert all(v == 0 for v in snap["sides"][0]["marks"].values())


class TestMaxRounds:
    def test_best_score_wins_after_the_max_rounds(self):
        game = new_game(max_rounds=2)
        play(game, hit(20, 3), hit(20, 1), MISS)              # anna 20
        misses(game)
        misses(game)
        misses(game)
        assert game.state == "finished" and game.snapshot()["winner"] == "anna"

    def test_a_tie_plays_extra_rounds(self):
        game = new_game(max_rounds=1)
        misses(game)
        misses(game)
        snap = game.snapshot()
        assert snap["state"] == "playing" and snap["extra_rounds"] == 1
        play(game, hit(20, 3), hit(20, 1), MISS)
        misses(game)
        assert game.state == "finished" and game.snapshot()["winner"] == "anna"

    def test_cut_throat_fewest_points_win(self):
        game = new_game(variant="cut_throat", max_rounds=1)
        play(game, hit(20, 3), hit(20, 1), MISS)              # ben gets 20
        misses(game)
        assert game.snapshot()["winner"] == "anna"


class TestTeams:
    def test_team_players_alternate_and_share_the_marks(self):
        game = new_game(players=(), teams=[["anna", "ben"], ["carl", "tom"]])
        seen = []
        for n in (20, 19, 18, 17):
            seen.append(game.current_player)
            play(game, hit(n, 1), MISS, MISS)
        assert seen == ["anna", "carl", "ben", "tom"]
        assert side(game, 0)["marks"]["20"] == 1 and side(game, 0)["marks"]["18"] == 1
        assert side(game, 0)["name"] == "anna & ben"

    def test_no_bots_in_teams(self):
        ctrl = CricketController(FakeMqttPub(), "autodarts")
        with pytest.raises(ValueError):
            ctrl.start([], teams=[["anna", "ben"], ["carl", "tom"]], bots={"anna": 3})

    def test_a_team_win_has_no_single_winner(self, tmp_path):
        db = StatsDB(str(tmp_path / "stats.db"))
        game = new_game(players=(), teams=[["anna", "ben"], ["carl", "tom"]], db=db)
        close(game, 20, 19, 18, 17, 16, 15, 25)
        assert game.state == "finished"
        assert db.team_wins() == {"anna": 1, "ben": 1}


class TestBullOff:
    def test_the_closest_starts(self):
        game = new_game(bull_off=True)
        assert game.phase == "bull_off"
        play(game, hit(1, 1, x=0.5, y=0.0))
        play(game, SBULL)
        assert game.phase == "playing"
        assert game.current_player == "ben"

    def test_the_darts_stay_on_the_board_until_it_is_over(self):
        game = new_game(bull_off=True)
        play(game, hit(1, 1, x=0.5, y=0.0))
        snap = game.snapshot()
        assert snap["bull_off_darts"] == [{"player": "anna", "x": 0.5, "y": 0.0}] and not snap["pull_darts"]
        game.on_board_state(1, [SBULL])
        snap = game.snapshot()
        assert [d["player"] for d in snap["bull_off_darts"]] == ["anna", "ben"]
        assert snap["pull_darts"] and snap["last_turn"]["player"] == "ben"
        game.on_board_state(0, [])
        snap = game.snapshot()
        assert snap["bull_off_darts"] == [] and not snap["pull_darts"] and snap["last_turn"]["darts"] == []
        game.undo()
        assert game.phase == "bull_off" and [d["player"] for d in game.snapshot()["bull_off_darts"]] == ["anna"]

    def test_a_tie_replaces_the_darts_one_by_one(self):
        game = new_game(bull_off=True)
        play(game, BULL)
        play(game, BULL)
        assert game.phase == "bull_off" and len(game.snapshot()["bull_off_darts"]) == 2
        play(game, hit(1, 1, x=0.5, y=0.0))
        assert {d["player"]: d["x"] for d in game.snapshot()["bull_off_darts"]}["anna"] == 0.5

    def test_more_darts_in_the_last_visit_do_not_count(self):
        game = new_game(bull_off=True)
        play(game, hit(1, 1, x=0.5, y=0.0))
        play(game, SBULL, hit(20, 3))
        assert game.current_player == "ben"
        assert all(s["marks"]["20"] == 0 for s in game.snapshot()["sides"])

    def test_a_corrected_dart_keeps_the_visit_open(self):
        game = new_game(("anna", "ben", "carl"), bull_off=True)
        far = hit(1, 1, x=0.5, y=0.0)
        game.on_board_state(1, [far])
        assert game.throw_before_game("25")
        game.on_board_state(2, [far, hit(20, 3)])
        assert game.current_player == "ben" and len(game.snapshot()["bull_off_darts"]) == 1

    def test_the_deciding_dart_can_be_corrected_until_it_is_pulled(self):
        game = new_game(bull_off=True)
        play(game, SBULL)
        game.on_board_state(1, [BULL])
        assert game.phase == "playing" and game.current_player == "ben"
        assert game.throw_before_game("S1")
        assert game.current_player == "anna" and game.snapshot()["pull_darts"]

    def test_next_goes_on_without_pulling_the_darts(self):
        game = new_game(bull_off=True)
        play(game, hit(1, 1, x=0.5, y=0.0))
        game.on_board_state(1, [SBULL])
        assert game.next_turn()
        assert not game.snapshot()["pull_darts"] and game.current_player == "ben"
        game.on_board_state(2, [SBULL, hit(20, 3)])           # still the old darts
        assert all(s["marks"]["20"] == 0 for s in game.snapshot()["sides"])


class TestUndoAndCorrections:
    def test_undo_takes_back_one_dart(self):
        game = new_game()
        game.on_board_state(1, [hit(20, 3)])
        game.on_board_state(2, [hit(20, 3), hit(19, 3)])
        assert game.undo()
        assert side(game, 0)["marks"]["19"] == 0 and side(game, 0)["marks"]["20"] == 3

    def test_undo_of_the_last_turn_reopens_it(self):
        game = new_game()
        play(game, hit(20, 3), hit(19, 3), hit(18, 3))
        assert game.undo()
        assert game.current_player == "anna"
        assert side(game, 0)["marks"]["18"] == 0 and side(game, 0)["marks"]["19"] == 3

    def test_undo_reopens_a_finished_match(self):
        game = new_game()
        close(game, 20, 19, 18, 17, 16, 15, 25)
        assert game.undo()
        assert game.state == "playing" and game.current_player == "anna"
        assert side(game, 0)["marks"]["25"] == 2          # only the last dart, the single bull, is gone

    def test_undo_across_a_leg(self):
        game = new_game(legs=2)
        close(game, 20, 19, 18, 17, 16, 15, 25)
        assert game.snapshot()["leg"] == 2
        assert game.undo()
        snap = game.snapshot()
        assert snap["leg"] == 1 and snap["sides"][0]["legs_won"] == 0 and snap["current_player"] == "anna"

    def test_correct_the_last_dart(self):
        game = new_game()
        play(game, hit(20, 3), hit(19, 3), hit(18, 1))
        assert game.correct_last_dart(2, "T17")
        marks = side(game, 0)["marks"]
        assert marks["18"] == 0 and marks["17"] == 3
        assert game.current_player == "ben"

    def test_correct_a_dart_of_the_open_turn(self):
        game = new_game()
        game.on_board_state(1, [hit(20, 1)])
        game.correct_current_dart(0, "T20")
        assert side(game, 0)["marks"]["20"] == 3


class TestResume:
    def test_a_saved_match_goes_on(self, tmp_path):
        db = StatsDB(str(tmp_path / "stats.db"))
        ctrl = CricketController(FakeMqttPub(), "autodarts", stats_db=db)
        ctrl.start(["anna", "ben"], legs=2, bull_off=False)
        play(ctrl.game, hit(20, 3), MISS, MISS)
        play(ctrl.game, hit(19, 3), MISS, MISS)
        saved = db.running_matches()["Cricket"]["data"]
        ctrl2 = CricketController(FakeMqttPub(), "autodarts", stats_db=db)
        game = ctrl2.resume(saved)
        assert game.current_player == "anna"
        assert game.snapshot()["sides"][1]["marks"]["19"] == 3
        assert game.undo()                    # the history came along
        assert game.current_player == "ben"


class FakeAudio:
    def __init__(self, missing=()):
        self.played = []
        self.missing = set(missing)

    def play_name(self, name, **kwargs):
        return self.play(name)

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
        self.function = function
        FakeTimer.created.append(self)

    def start(self):
        pass


@pytest.fixture
def audio(monkeypatch):
    FakeTimer.created = []
    monkeypatch.setattr("breakfast.cricket.threading.Timer", FakeTimer)
    return FakeAudio()


def heard(audio):
    played, audio.played = audio.played, []
    return played


class TestCalls:
    def test_game_on_and_who_is_up(self, audio):
        new_game(audio=audio)
        FakeTimer.created[0].function()
        assert heard(audio) == ["matchon", "anna", "filler_after_name"]

    def test_ordinary_turns_only_call_the_next_player(self, audio):
        game = new_game(audio=audio)
        play(game, hit(20, 1), hit(19, 1), MISS)
        assert heard(audio) == ["ben", "filler_after_name"]

    def test_a_closed_number_and_five_marks_or_more(self, audio):
        game = new_game(audio=audio)
        game.on_board_state(1, [hit(20, 3)])
        assert heard(audio) == ["20", "closed"]
        game.on_board_state(2, [hit(20, 3), BULL])
        game.on_board_state(3, [hit(20, 3), BULL, SBULL])
        game.on_board_state(0, [])
        assert heard(audio) == ["bull", "closed", "marks_6", "ben", "filler_after_name"]

    def test_missing_keys_do_not_stop_the_calls(self):
        audio = FakeAudio(missing={"closed", "marks_9"})
        game = new_game(audio=audio)
        play(game, hit(20, 3), hit(19, 3), hit(18, 3))
        assert heard(audio)[-3:] == ["marks_9", "ben", "filler_after_name"]

    def test_the_moments_go_to_the_scenes(self, audio):
        game = new_game(audio=audio)
        fired = []
        game.scenes = type("Scenes", (), {"fire": lambda self, event, ctx: fired.append((event, ctx))})()
        play(game, hit(20, 3), hit(20, 3), MISS)
        assert fired == [("cricket.number_closed", {"player": "anna", "number": 20, "name": "20"}),
                         ("cricket.turn_marks", {"player": "anna", "marks": 6})]
        assert heard(audio) == ["ben", "filler_after_name"]

    def test_leg_and_match_won(self, audio):
        game = new_game(legs=2, audio=audio)
        close(game, 20, 19, 18, 17, 16, 15, 25)
        assert heard(audio)[-6:] == ["bull", "closed", "anna", "gameshot_l1_n", "ben", "filler_after_name"]
        misses(game)
        close(game, 20, 19, 18, 17, 16, 15, 25)
        assert heard(audio)[-2:] == ["anna", "matchshot"]

    def test_a_team_win_names_the_team(self, audio):
        game = new_game(players=(), teams=[["anna", "ben"], ["carl", "tom"]], audio=audio)
        close(game, 20, 19, 18, 17, 16, 15, 25)
        assert heard(audio)[-3:] == ["anna", "ben", "matchshot"]

    def test_undo_and_corrections_are_silent(self, audio):
        game = new_game(audio=audio)
        play(game, hit(20, 1), MISS, MISS)
        heard(audio)
        game.undo()
        game.next_turn()
        heard(audio)
        assert game.correct_last_dart(0, "T20")
        assert heard(audio) == []
