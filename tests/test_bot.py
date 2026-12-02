import random

import pytest

from breakfast import bot
from breakfast.dartboard import DOUBLE_OUT_MM, field_at, field_centers
from breakfast.elimination import EliminationController
from breakfast.killer import KillerController
from breakfast.stats import StatsDB
from tests.test_target_battle import FakeMqttPub, hit, play


def sync_bots(ctrl, seed=1):
    """Let the bots of a controller play at once, on the calling thread, without pauses."""
    ctrl.bots._spawn = lambda fn: fn()
    ctrl.bots._sleep = lambda seconds: None
    ctrl.bots._rng = random.Random(seed)
    return ctrl


def test_field_at_finds_the_field_of_every_field_center():
    for name, c in field_centers().items():
        if name != "0":
            assert field_at(c["x"] * DOUBLE_OUT_MM, c["y"] * DOUBLE_OUT_MM) == name
    assert field_at(0, 175) == "0"
    assert field_at(-60, 80) == "T12"


def test_the_scatter_of_every_level_gives_its_average():
    for level in bot.LEVELS:
        assert bot.average_for(bot.SCATTER_MM[level]) == pytest.approx(level, rel=0.04, abs=0.8)


def test_a_thrown_dart_is_shaped_like_a_dart_of_the_board():
    dart = bot.Thrower(110, random.Random(3)).throw("T20")
    assert set(dart) == {"segment", "coords"}
    assert set(dart["segment"]) == {"name", "number", "multiplier"}
    assert -1.4 <= dart["coords"]["x"] <= 1.4 and -1.4 <= dart["coords"]["y"] <= 1.4


def test_a_dart_far_off_the_board_is_a_miss_and_drawn_near_it():
    thrower = bot.Thrower(10, random.Random(1))
    darts = [thrower.throw("T20") for _ in range(200)]
    misses = [d for d in darts if d["segment"]["multiplier"] == 0]
    assert misses
    assert all((d["coords"]["x"] ** 2 + d["coords"]["y"] ** 2) ** 0.5 <= 1.31 for d in misses)


def test_the_same_seed_throws_the_same_darts():
    a = [bot.Thrower(60, random.Random(5)).throw("T19") for _ in range(3)]
    b = [bot.Thrower(60, random.Random(5)).throw("T19") for _ in range(3)]
    assert a == b


def test_an_unknown_level_is_refused():
    with pytest.raises(ValueError):
        bot.Thrower(15)


# ── what a bot aims at ───────────────────────────────────────────────────────

class FakeElimGame:
    def __init__(self, target, freipass, darts):
        self.target, self.freipass, self._current_darts = target, freipass, darts


def test_elimination_without_a_thrower_follows_the_fixed_rule():
    rng = random.Random(1)
    assert bot.aim_elimination(FakeElimGame(90, False, []), "x", rng) == "T20"
    assert bot.aim_elimination(FakeElimGame(90, False, [60, 15]), "x", rng) == "S20"
    assert bot.aim_elimination(FakeElimGame(0, True, []), "x", rng) == "S20"


def test_elimination_aims_at_the_triple_20_once_the_total_is_beaten():
    thrower = bot.Thrower(3, scatter=bot.X01_SCATTER_MM)
    assert bot.aim_elimination(FakeElimGame(90, False, [60, 40]), "x", None, thrower) == "T20"
    assert bot.aim_elimination(FakeElimGame(0, True, [5]), "x", None, thrower) == "T20"


def test_elimination_keeps_the_rule_when_no_field_is_clearly_better():
    thrower = bot.Thrower(5, scatter=bot.X01_SCATTER_MM)
    assert bot.aim_elimination(FakeElimGame(0, True, []), "x", None, thrower) == "S20"       # free pass
    assert bot.aim_elimination(FakeElimGame(150, False, []), "x", None, thrower) == "T20"


def test_elimination_takes_a_field_that_passes_clearly_more_often():
    """A rest of 8 with one dart: a beginner gets past it more often at another field than at the single 20."""
    sigma = bot.X01_SCATTER_MM[1]
    thrower = bot.Thrower(1, scatter=bot.X01_SCATTER_MM)
    field = bot.aim_elimination(FakeElimGame(7, False, [0, 0]), "x", None, thrower)
    assert field != "S20"
    chance = bot._pass_chance_at(sigma, field, 1, 8)
    rule = bot._pass_chance_at(sigma, "S20", 1, 8)
    assert chance - rule >= 0.05
    # The estimated chances agree with darts thrown with another seed.
    check = bot.Thrower(1, random.Random(99), bot.X01_SCATTER_MM)
    for aim, expected in ((field, chance), ("S20", rule)):
        passed = sum(bot.dart_value(check.throw(aim)) >= 8 for _ in range(20000)) / 20000
        assert passed == pytest.approx(expected, abs=0.02)


def test_two_darts_combine_their_chances():
    sigma = bot.X01_SCATTER_MM[3]
    one = bot._pass_chance(sigma, 1, 40)
    two = bot._pass_chance(sigma, 2, 40)
    assert 0 < one < two < 1
    assert bot._pass_chance(sigma, 0, 1) == 0.0 and bot._pass_chance(sigma, 2, 0) == 1.0


@pytest.mark.parametrize("level, stage", [
    (10, 1), (20, 1), (30, 1), (40, 2), (50, 3), (60, 3), (70, 4), (80, 4), (90, 5), (100, 5), (110, 5),
    (1, 1), (3, 3), (5, 5),
])
def test_an_old_level_maps_to_the_stage_with_the_nearest_scatter(level, stage):
    assert bot.stage_for_level(level) == stage


class FakeKillerGame:
    def __init__(self, phase="playing", numbers=None, killers=(), lives=None, singles=False):
        self.phase, self.singles = phase, singles
        self.numbers = numbers or {"bot": 7, "ana": 12, "bo": 3}
        self.killers = set(killers)
        self.lives = lives or {p: 3 for p in self.numbers}

    @property
    def active(self):
        return [p for p in self.numbers if self.lives[p] > 0]


@pytest.mark.parametrize("stage", bot.X01_LEVELS)
def test_killer_aims_at_the_bull_in_the_bull_off(stage):
    thrower = bot.Thrower(stage, scatter=bot.X01_SCATTER_MM)
    assert bot.aim_killer(FakeKillerGame("bull_off"), "bot", random.Random(1), thrower) == "50"


def test_killer_throws_anywhere_for_its_number():
    assert bot.aim_killer(FakeKillerGame("numbers", {"ana": 20}), "bot", random.Random(1)) is None
    rng = random.Random(3)
    names = [bot.throw_anywhere(rng)["segment"]["name"] for _ in range(4000)]
    assert all(n != "M0" for n in names)                                 # never off the board
    kinds = {n[0] if n[0] in "SDT" else n for n in names}
    assert kinds == {"S", "D", "T", "25", "50"}
    assert len({n[1:] for n in names if n[0] == "S"}) == 20
    # Uniform over the area: the share of the doubles is the share of the double ring.
    ring = (DOUBLE_OUT_MM ** 2 - 162 ** 2) / DOUBLE_OUT_MM ** 2
    assert sum(n[0] == "D" for n in names) / len(names) == pytest.approx(ring, abs=0.02)


def test_killer_aims_at_the_own_double_until_it_is_a_killer():
    assert bot.aim_killer(FakeKillerGame(), "bot", random.Random(1)) == "D7"


def test_killer_aims_at_the_own_single_when_singles_make_a_killer():
    game = FakeKillerGame()
    game.killer_by = "three_singles"
    assert bot.aim_killer(game, "bot", random.Random(1)) == "S7"


def test_a_killer_bot_goes_for_killers_first_then_the_most_lives():
    game = FakeKillerGame(killers={"bot", "bo"}, lives={"bot": 3, "ana": 3, "bo": 2})
    assert bot.aim_killer(game, "bot", random.Random(1)) == "D3"        # a killer beats more lives
    game = FakeKillerGame(killers={"bot"}, lives={"bot": 3, "ana": 1, "bo": 3})
    assert bot.aim_killer(game, "bot", random.Random(1)) == "D3"        # nobody is a killer: most lives
    game = FakeKillerGame(killers={"bot", "ana", "bo"}, lives={"bot": 3, "ana": 2, "bo": 1}, singles=True)
    assert bot.aim_killer(game, "bot", random.Random(1)) == "S12"


def test_rivals_equal_in_both_are_drawn_once_per_turn():
    game = FakeKillerGame(killers={"bot"}, lives={"bot": 3, "ana": 2, "bo": 2})
    chosen = set()
    for seed in range(40):
        rng = random.Random(seed)
        thrower = bot.Thrower(3, rng, bot.X01_SCATTER_MM)
        turn = {bot.aim_killer(game, "bot", rng, thrower) for _ in range(3)}
        assert len(turn) == 1                                            # the same rival for the whole turn
        chosen |= turn
    assert chosen == {"D12", "D3"}


def test_a_drawn_rival_is_left_when_it_is_no_longer_among_the_top():
    game = FakeKillerGame(killers={"bot"}, lives={"bot": 3, "ana": 2, "bo": 2})
    thrower = bot.Thrower(3, random.Random(1), bot.X01_SCATTER_MM)
    first = bot.aim_killer(game, "bot", thrower.rng, thrower)
    hit = "ana" if first == "D12" else "bo"
    game.lives[hit] -= 1
    assert bot.aim_killer(game, "bot", thrower.rng, thrower) == ("D3" if hit == "ana" else "D12")


def test_a_killer_bot_without_rivals_asks_for_no_rival():
    game = FakeKillerGame(killers={"bot"}, lives={"bot": 3, "ana": 0, "bo": 0})
    assert bot.aim_killer(game, "bot", random.Random(1)) == "D7"


# ── playing a turn ───────────────────────────────────────────────────────────

def test_a_bot_that_is_up_plays_its_turn_and_hands_over(db):
    ctrl = sync_bots(EliminationController(FakeMqttPub(), "autodarts", stats_db=db))
    ctrl.start(["bot", "ana"], 3, bots={"bot": 5})
    game = ctrl.game
    assert game.current_player == "ana"          # the bot threw its three darts and the turn moved on
    assert game.target > 0 and not game.freipass
    assert len(game._history) == 1


def test_a_bot_waits_for_the_board_to_be_clear(db):
    ctrl = sync_bots(EliminationController(FakeMqttPub(), "autodarts", stats_db=db))
    ctrl.start(["ana", "bot"], 3, bots={"bot": 5})
    ctrl.on_board_state(1, [hit(20, 3)])          # ana throws, the darts stay on the board
    ctrl.on_board_state(2, [hit(20, 3), hit(5, 1)])
    assert ctrl.game.current_player == "ana"
    ctrl.on_board_state(0, [])                    # ana pulls: the board is clear, the bot is up
    assert ctrl.game.current_player == "ana" or ctrl.game._history[-1]["player"] == "bot"
    assert len(ctrl.game._history) == 2


def test_the_real_board_is_ignored_while_a_bot_throws(db):
    ctrl = EliminationController(FakeMqttPub(), "autodarts", stats_db=db)
    ctrl.start(["ana", "bo"], 3)
    ctrl.bots.playing = True
    ctrl.on_board_state(1, [hit(20, 3)])
    assert ctrl.game._current_darts == []
    ctrl.bots.playing = False
    ctrl.on_board_state(1, [hit(20, 3)])
    assert ctrl.game._current_darts == [60]


def test_a_bot_does_not_play_in_another_game_after_a_stop(db):
    ctrl = sync_bots(EliminationController(FakeMqttPub(), "autodarts", stats_db=db))
    ctrl.start(["ana", "bot"], 3, bots={"bot": 3})
    ctrl.stop()
    assert ctrl.bots.levels == {} and ctrl.game is None


def test_a_bot_plays_a_whole_elimination_match_against_a_human(db):
    ctrl = sync_bots(EliminationController(FakeMqttPub(), "autodarts", stats_db=db))
    ctrl.start(["ana", "bot"], 1, bots={"bot": 3})
    for _ in range(60):
        if ctrl.game.state == "finished":
            break
        ctrl.on_board_state(1, [hit(1, 1)])       # ana scores 1 and pulls
        ctrl.on_board_state(0, [])
    assert ctrl.game.state == "finished"
    match = db._conn.execute("SELECT has_bot, winner, players FROM matches").fetchone()
    assert match["has_bot"] == 1
    assert "bot" not in (match["players"] or "")
    assert match["winner"] in (None, "ana")
    assert not db._conn.execute("SELECT 1 FROM elimination_turns WHERE player = 'bot'").fetchall()
    assert not db._conn.execute("SELECT 1 FROM elimination_results WHERE player = 'bot'").fetchall()
    assert [r["name"] for r in db._conn.execute("SELECT name FROM players")] == ["ana"]


def test_a_bot_plays_the_bull_off_and_the_numbers_in_killer(db):
    ctrl = sync_bots(KillerController(FakeMqttPub(), "autodarts", stats_db=db))
    ctrl.start(["bot", "ana"], bots={"bot": 5})
    game = ctrl.game
    assert game.phase == "bull_off" and game.current_player == "ana"      # the bot's bull-off dart counted
    ctrl.on_board_state(1, [hit(25, 2, 0.5, 0.5)])
    ctrl.on_board_state(0, [])
    assert game.phase == "numbers"
    for _ in range(40):
        if game.phase == "playing":
            break
        if game.current_player == "ana":
            free = next(n for n in range(1, 21) if n not in game.numbers.values())
            ctrl.on_board_state(1, [hit(free, 1)])
            ctrl.on_board_state(0, [])
    assert game.phase == "playing"
    assert set(game.numbers) == {"bot", "ana"}


def test_a_killer_match_with_a_bot_keeps_the_bot_out_of_the_stats(db):
    ctrl = sync_bots(KillerController(FakeMqttPub(), "autodarts", stats_db=db))
    ctrl.start(["ana", "bot"], bull_off=False, throw_numbers=False, bots={"bot": 5})
    game = ctrl.game
    for _ in range(300):
        if game.state == "finished":
            break
        if game.current_player == "ana":
            target = game.numbers["bot"] if "ana" in game.killers else game.numbers["ana"]
            ctrl.on_board_state(1, [hit(target, 2)])
            ctrl.on_board_state(0, [])
    assert game.state == "finished"
    assert db._conn.execute("SELECT has_bot FROM matches").fetchone()["has_bot"] == 1
    assert not db._conn.execute("SELECT 1 FROM killer_turns WHERE player = 'bot'").fetchall()
    assert not db._conn.execute("SELECT 1 FROM killer_results WHERE player = 'bot'").fetchall()
    assert [r["name"] for r in db._conn.execute("SELECT name FROM players")] == ["ana"]


def test_a_saved_killer_match_resumes_old_levels_as_stages(db):
    ctrl = KillerController(FakeMqttPub(), "autodarts", stats_db=db)
    ctrl.bots._spawn = lambda fn: None
    ctrl.start(["ana", "bot"], bull_off=False, throw_numbers=False, bots={"bot": 3})
    saved = {**ctrl._dump(ctrl.game), "bots": {"bot": 80}}         # saved before Killer moved to the stages
    ctrl.stop()
    ctrl.resume(saved)
    assert ctrl.bots.levels == {"bot": 4}


def test_a_saved_elimination_match_resumes_old_levels_as_stages(db):
    ctrl = EliminationController(FakeMqttPub(), "autodarts", stats_db=db)
    ctrl.bots._spawn = lambda fn: None
    ctrl.start(["ana", "bot"], 3, bots={"bot": 3})
    saved = {**ctrl._dump(ctrl.game), "bots": {"bot": 80}}         # saved before Elimination moved to the stages
    ctrl.stop()
    ctrl.resume(saved)
    assert ctrl.bots.levels == {"bot": 4}


@pytest.mark.parametrize("make, start", [
    (EliminationController, lambda ctrl: ctrl.start(["bot", "ana"], 3, bots={"bot": 3})),
    (KillerController, lambda ctrl: ctrl.start(["bot", "ana"], bull_off=False, throw_numbers=False, bots={"bot": 3})),
])
def test_the_darts_of_a_bot_are_shown_while_it_throws(db, make, start):
    ctrl = sync_bots(make(FakeMqttPub(), "autodarts", stats_db=db))
    shown = []
    ctrl.bots.on_darts = shown.append
    start(ctrl)
    assert [len(d) for d in shown] == [1, 2, 3, 0]


def test_a_match_without_bots_is_not_marked(db):
    ctrl = EliminationController(FakeMqttPub(), "autodarts", stats_db=db)
    ctrl.start(["ana", "bo"], 3)
    assert db._conn.execute("SELECT has_bot FROM matches").fetchone()["has_bot"] == 0


def test_a_database_without_the_column_is_migrated(tmp_path):
    import sqlite3
    path = str(tmp_path / "old.db")
    conn = sqlite3.connect(path)
    conn.execute("CREATE TABLE matches (match_id TEXT PRIMARY KEY, started_at TEXT NOT NULL, ended_at TEXT,"
                 " game_mode TEXT, points_start INTEGER, players TEXT, winner TEXT)")
    conn.execute("INSERT INTO matches (match_id, started_at) VALUES ('m', 'now')")
    conn.commit()
    conn.close()
    migrated = StatsDB(path)
    assert migrated._conn.execute("SELECT has_bot FROM matches").fetchone()["has_bot"] == 0


# ── holding the bot after an undo or a correction ───────────────────────────

def _elim_with_bot(db, players=("ana", "bot")):
    ctrl = sync_bots(EliminationController(FakeMqttPub(), "autodarts", stats_db=db))
    ctrl.start(list(players), 3, bots={"bot": 5})
    return ctrl


def test_an_undo_with_the_bot_up_holds_it(db):
    ctrl = _elim_with_bot(db)
    ctrl.next_turn()                              # ana ends her turn by hand, the bot plays at once
    assert len(ctrl.game._history) == 2 and ctrl.game.current_player == "ana"
    assert ctrl.undo()                            # the bot's turn goes as a whole
    assert ctrl.game.current_player == "bot"
    assert ctrl.bots.hold and ctrl.bot_paused
    assert len(ctrl.game._history) == 1           # the bot did not start again


def test_next_player_releases_the_held_bot_and_it_plays(db):
    ctrl = _elim_with_bot(db)
    ctrl.next_turn()
    ctrl.undo()
    assert ctrl.next_turn()
    assert not ctrl.bots.hold
    assert ctrl.game.current_player == "ana" and len(ctrl.game._history) == 2


def test_continue_bot_releases_the_held_bot(db):
    ctrl = _elim_with_bot(db)
    ctrl.next_turn()
    ctrl.undo()
    assert ctrl.release_bots()
    assert ctrl.game.current_player == "ana" and len(ctrl.game._history) == 2
    assert not ctrl.release_bots()                # nothing held any more


def test_undo_twice_keeps_the_hold(db):
    ctrl = _elim_with_bot(db)
    ctrl.next_turn()
    ctrl.undo()
    ctrl.undo()                                   # ana's turn is open again
    assert ctrl.game.current_player == "ana" and ctrl.bots.hold
    ctrl.on_board_state(0, [])
    ctrl.next_turn()                              # releases the hold and ends ana's turn: the bot plays
    assert not ctrl.bots.hold and ctrl.game.current_player == "ana"
    assert len(ctrl.game._history) == 2


def test_the_board_is_ignored_for_a_held_bot(db):
    ctrl = _elim_with_bot(db)
    ctrl.next_turn()
    ctrl.undo()
    ctrl.on_board_state(1, [hit(20, 3)])
    assert ctrl.game._current_darts == []
    ctrl.on_board_state(0, [])
    assert ctrl.game.current_player == "bot" and len(ctrl.game._history) == 1


def test_a_correction_of_the_held_bot_dart_counts_and_the_bot_throws_the_rest(db):
    ctrl = _elim_with_bot(db)
    ctrl.next_turn()
    ctrl.undo()
    ctrl._correct(lambda game: game.correct_current_dart(0, "S1"))
    assert ctrl.game._current_darts == [1] and ctrl.bots.hold
    ctrl.next_turn()
    last = ctrl.game._history[-1]
    assert last["player"] == "bot" and len(last["throws"]) == 3 and last["throws"][0]["segment"]["number"] == 1


def test_a_correction_without_a_bot_up_does_not_hold(db):
    ctrl = _elim_with_bot(db, players=("ana", "ben", "bot"))
    ctrl.on_board_state(1, [hit(20, 1)])
    ctrl._correct(lambda game: game.correct_current_dart(0, "T20"))
    assert ctrl.game._current_darts == [60] and not ctrl.bots.hold


def test_a_normal_turn_end_starts_the_bot_as_before(db):
    ctrl = _elim_with_bot(db)
    ctrl.on_board_state(1, [hit(20, 1)])
    ctrl.on_board_state(0, [])
    assert not ctrl.bots.hold
    assert ctrl.game.current_player == "ana" and ctrl.game._history[-1]["player"] == "bot"


def test_an_undo_during_a_bot_throw_stops_the_bot(db):
    ctrl = _elim_with_bot(db)
    pauses = []

    def sleep(seconds):
        pauses.append(seconds)
        if len(pauses) == 2:                      # the pause after the bot's first dart
            assert ctrl.undo()
    ctrl.bots._sleep = sleep
    ctrl.next_turn()
    game = ctrl.game
    assert game.current_player == "bot" and game._current_darts == []
    assert ctrl.bots.hold and not ctrl.bots.playing
    assert len(game._history) == 1                # the bot recorded no turn
    assert game._board_count == 0
    ctrl.bots._sleep = lambda seconds: None
    ctrl.next_turn()                              # released: the bot plays its turn from the start
    assert game.current_player == "ana" and len(game._history[-1]["throws"]) == 3


def test_an_x01_undo_of_the_bot_turn_holds_it():
    from breakfast.x01_game import X01Controller
    ctrl = sync_bots(X01Controller(lambda event: None))
    ctrl.start(["ana", "bot"], start=501, bull_off=False, keep_order=True, bots={"bot": 3})
    ctrl.next_turn()
    game = ctrl.game
    assert game.current_player == "ana" and len(game._history) == 2
    assert ctrl.undo()
    assert game.current_player == "bot" and ctrl.bot_paused and len(game._history) == 1
    ctrl.next_turn()
    assert game.current_player == "ana" and len(game._history) == 2 and not ctrl.bots.hold


def test_a_killer_undo_of_the_bot_turn_holds_it(db):
    ctrl = sync_bots(KillerController(FakeMqttPub(), "autodarts", stats_db=db))
    ctrl.start(["ana", "bot"], bull_off=False, throw_numbers=False, bots={"bot": 5})
    game = ctrl.game
    turns = len(game._history)
    ctrl.next_turn()
    assert game.current_player == "ana" and len(game._history) == turns + 2
    assert ctrl.undo()
    assert game.current_player == "bot" and ctrl.bot_paused and len(game._history) == turns + 1
