"""Cricket: close the numbers before the others, and score on the ones they have still open.

The numbers are 15 to 20 and the bull (Tactics: 10 to 20 and the bull). A number is closed with three marks: a single
is one mark, a double two, a treble three; the single bull is one mark, the bullseye two. Marks beyond the third score
the value of the number (25 for the bull) as long as at least one opponent still has the number open:

- `standard` and `tactics`: the points go to the thrower. A leg goes to whoever has closed every number and has at
  least as many points as every opponent.
- `cut_throat`: the points go to every opponent who still has the number open. A leg goes to whoever has closed every
  number and has no more points than any opponent, also when the dart of another side brings that about.
- `no_score`: there are no points. A leg goes to whoever closes every number first.

The dart that wins a leg ends the turn; the darts after it do not count. With *max_rounds* a leg ends after that many
rounds at the latest: the best score wins it (most points, in Cut-Throat the fewest, in No Score the most marks). Equal
best scores play one more round, and again, until one side leads.

A match is played between sides, single players or teams of equal size, over legs, with or without a bull-off (see
turn_match.py). Marks and points belong to the side; darts and marks per round to the player who threw them.

The turn in progress is worked out afresh from its darts whenever one lands or is corrected, from the state at the
start of the turn, so a correction by tapping changes what the turn did.
"""

import copy
import json
import logging
import random
import threading

from .scenes import SceneEngine
from .bot import X01_SCATTER_MM, StatsWithoutBots, aim_cricket, darts_cricket, stage_for_level
from .turn_game import TurnGame, TurnGameController, dart_positions, parse_field
from .turn_match import MAX_SIDES, SideOrder, make_sides, side_name

log = logging.getLogger(__name__)

VARIANTS = ("standard", "cut_throat", "no_score", "tactics")
MAX_ROUNDS = 99
BULL = 25
START_CALLS_DELAY_S = 0.5


def numbers_of(variant):
    """The numbers of a variant, from the highest down, the bull last."""
    low = 10 if variant == "tactics" else 15
    return list(range(20, low - 1, -1)) + [BULL]


def marks_of(throw, numbers):
    """(number, marks) of a dart, (None, 0) for a dart that hits no number of the game."""
    seg = (throw or {}).get("segment") or {}
    number, multiplier = seg.get("number") or 0, seg.get("multiplier") or 0
    if not multiplier or number not in numbers:
        return None, 0
    return number, multiplier


class CricketGame(TurnGame):
    MODE = "Cricket"
    TOPIC = "cricket"

    def __init__(self, players, client, base_topic, variant="standard", legs=1, bull_off=False, teams=None,
                 max_rounds=None, audio=None, on_change=None, stats_db=None, match_id=None, rng=None):
        """*players*: the players in throwing order (ignored with *teams*). *teams*: lists of names of equal size.
        *max_rounds*: None for no limit."""
        if variant not in VARIANTS:
            raise ValueError("unknown variant")
        sides = make_sides(players, teams)
        if not sides:
            raise ValueError("need at least 1 player")
        if len(sides) > MAX_SIDES:
            raise ValueError(f"at most {MAX_SIDES} players or teams")
        if max_rounds is not None and not 1 <= int(max_rounds) <= MAX_ROUNDS:
            raise ValueError(f"max rounds have to be between 1 and {MAX_ROUNDS}")
        super().__init__(client, base_topic, audio=audio, on_change=on_change, stats_db=stats_db, match_id=match_id)
        self._rng = rng or random.Random()
        self.variant = variant
        self.numbers = numbers_of(variant)
        self.max_rounds = int(max_rounds) if max_rounds else None
        self.teams = bool(teams)
        self.so = SideOrder(sides, legs=legs, bull_off=bull_off)
        self._new_leg()
        self.leg_winners = []            # the side that won each leg
        self.match_winner = None         # the side that won the match
        self.turn_events = []            # what the darts of the turn in progress did
        self.turn_marks = {}             # player -> marks that counted in the turn in progress, see _apply_dart
        self._published = set()
        self._last_turn_throws = []
        self._last_turn_events = []
        self._last_turn_player = None
        self._silent = False
        self.scenes = None               # the SceneEngine, set by the controller
        self._one_dart_taken = False     # in the bull-off: the dart of this visit has counted
        self._counted_throw = None
        self.bull_off_darts = {}         # side -> where its dart of the bull-off sits, until the bull-off is over
        self.bot_players = set()
        self._turn_start = self._state_of()
        if self.stats_db:
            self.stats_db.open_match(self.match_id, self.MODE, 0)
            self.stats_db.record_sides(self.match_id, self.so.sides)
            self.stats_db.record_cricket_setup(self.match_id, variant, self.so.legs, self.max_rounds)
        log.info("Game started: %s, %s, legs %d, bull-off %s, max rounds %s", variant,
                 [side_name(s) for s in sides], self.so.legs, self.so.bull_off, self.max_rounds)

    def _new_leg(self):
        n = len(self.so.sides)
        self.marks = [{str(x): 0 for x in self.numbers} for _ in range(n)]
        self.points = [0] * n
        self.turns_in_leg = 0
        self.extra_rounds = 0            # rounds played after the max rounds because the best scores were equal

    # ── the rules ────────────────────────────────────────────────────────────

    @property
    def current_player(self):
        return self.so.player_up if self.state == "playing" else None

    @property
    def phase(self):
        return self.so.phase

    def _open_for(self, side, number):
        return self.marks[side][str(number)] < 3

    def _closed_by_all(self, number):
        return all(not self._open_for(s, number) for s in range(len(self.so.sides)))

    def _all_closed(self, side):
        return all(not self._open_for(side, x) for x in self.numbers)

    def _apply_dart(self, player, throw, dart_no):
        """What one dart does: the marks it adds, the points it scores. Returns its event, None for a dart that
        does nothing."""
        number, marks = marks_of(throw, self.numbers)
        if not marks:
            return None
        side = self.so.side_of(player)
        have = self.marks[side][str(number)]
        closing = min(marks, max(0, 3 - have))
        extra = marks - closing
        self.marks[side][str(number)] = have + closing
        opponents_open = [s for s in range(len(self.so.sides)) if s != side and self._open_for(s, number)]
        scoring = extra if (extra and opponents_open and self.variant != "no_score") else 0
        points = scoring * number
        if points:
            if self.variant == "cut_throat":
                for s in opponents_open:
                    self.points[s] += points
            else:
                self.points[side] += points
        counted = closing + scoring
        if not counted:
            return None
        self.turn_marks[player] = self.turn_marks.get(player, 0) + counted
        closed = have < 3 <= have + closing
        return {"kind": "marks", "dart": dart_no, "player": player, "side": side, "number": number,
                "marks": counted, "points": points, "closed": closed,
                "closed_by_all": closed and self._closed_by_all(number)}

    def _points_short(self, side):
        """How many points keep *side* from winning the leg with every number closed: the points it is behind, in
        Cut-Throat the points it has too many. 0 while a number is open, and when nothing is missing."""
        others = [self.points[s] for s in range(len(self.so.sides)) if s != side]
        if not others or self.variant == "no_score" or not self._all_closed(side):
            return 0
        if self.variant == "cut_throat":
            return max(0, self.points[side] - min(others))
        return max(0, max(others) - self.points[side])

    def _leg_winner_now(self, side):
        """The side that has won the leg with the dart *side* just threw, None while it goes on. In Cut-Throat the
        points of that dart can also make another side the winner: one that had closed everything and had too many
        points until now. Should that be several, the one that is up first wins."""
        n = len(self.so.sides)
        place = self.so.order.index(side)
        for s in (self.so.order[(place + k) % n] for k in range(n)):
            if self._all_closed(s) and not self._points_short(s):
                return s
        return None

    def _score(self, side):
        """The score that decides a leg after the max rounds: higher is better."""
        if self.variant == "cut_throat":
            return -self.points[side]
        if self.variant == "no_score":
            return sum(min(3, m) for m in self.marks[side].values())
        return self.points[side]

    def _best_after_max_rounds(self):
        """The side that leads after the max rounds, None when the best scores are equal."""
        scores = [self._score(s) for s in range(len(self.so.sides))]
        best = max(scores)
        leaders = [s for s, v in enumerate(scores) if v == best]
        return leaders[0] if len(leaders) == 1 else None

    def _round(self):
        return self.turns_in_leg // max(1, self.so.turns_per_round()) + 1

    # ── the state ────────────────────────────────────────────────────────────

    def _state_of(self):
        return copy.deepcopy({"so": self.so.state(), "marks": self.marks, "points": self.points,
                              "turns_in_leg": self.turns_in_leg, "extra_rounds": self.extra_rounds,
                              "leg_winners": self.leg_winners, "match_winner": self.match_winner,
                              "state": self.state, "player": self.so.player_up,
                              "bull_off_darts": self.bull_off_darts})

    def _load_state(self, snap):
        snap = copy.deepcopy(snap)
        self.so.load(snap["so"])
        self.marks, self.points = snap["marks"], snap["points"]
        self.turns_in_leg, self.extra_rounds = snap["turns_in_leg"], snap["extra_rounds"]
        self.leg_winners, self.match_winner = snap["leg_winners"], snap["match_winner"]
        self.state = snap["state"]
        self.bull_off_darts = snap.get("bull_off_darts") or {}

    # ── the bull-off ─────────────────────────────────────────────────────────

    def _bull_distance(self, throw):
        if not throw:
            return 99.0
        dart = self.board_dart(throw)
        if dart["x"] is None:
            return 99.0
        return (dart["x"] ** 2 + dart["y"] ** 2) ** 0.5

    def _pre_dart_seen(self):
        """A dart landed in the bull-off. Only the first one of a visit counts, at once; the others are ignored
        until the darts are pulled, then the next player throws."""
        throws, self._last_throws = list(self._last_throws), []
        self._current_darts = []
        self._dart_overrides = {}
        if self._one_dart_taken or not throws:
            return
        self._one_dart_taken = True
        self._counted_throw = throws[0]
        self._bull_off_throw(throws[0])

    def _bull_off_throw(self, throw):
        """The bull-off dart of the player who is up. Without a visit open (a dart set by hand) the next one is up
        at once."""
        player = self.so.player_up
        before = self._state_of()
        self._push_history(before, turn_recorded=False)
        distance = self._bull_distance(throw)
        dart, key = self.board_dart(throw), str(self.so.side_of(player))
        self.bull_off_darts.pop(key, None)          # the dart of a tie is replaced, a miss has no place
        if dart["x"] is not None:
            self.bull_off_darts[key] = {"player": player, "x": dart["x"], "y": dart["y"]}
        result = self.so.bull_off_dart(distance)
        event = {"kind": "bull_off", "dart": 1, "player": player, "side": self.so.side_of(player),
                 "distance": round(distance * 170), "result": result}
        self._last_turn_throws, self._last_turn_events, self._last_turn_player = [throw], [event], player
        self._publish_event("bull_off", **{k: v for k, v in event.items() if k != "kind"})
        if result == "done" and not self._one_dart_taken:
            self._bull_off_cleared()
        self._turn_start = self._state_of()
        self._publish_state()
        self._publish_turn(reset=True)
        if self.audio and not self._silent:
            self._call_bull_off(result, next_up=not self._one_dart_taken)

    def _bull_off_cleared(self):
        """The last dart leaves the screen, and with the bull-off over all its darts."""
        self._last_turn_throws, self._last_turn_events, self._last_turn_player = [], [], None
        if self.phase != "bull_off":
            self.bull_off_darts = {}

    def throw_before_game(self, field, point=None):
        """A bull-off dart set by hand for the player who is up: it corrects the dart of the open visit, or with
        no visit open it is the throw."""
        if not (self.phase == "bull_off" or self._one_dart_taken) or self.state != "playing":
            return False
        throw = parse_field(field, point)
        if self._one_dart_taken:
            self._redo_bull_off(throw)
        else:
            self._bull_off_throw(throw)
        return True

    def _redo_bull_off(self, throw):
        snap = self._history.pop()
        self._restore(snap)
        self._one_dart_taken = True      # the visit goes on until the darts are pulled
        self._counted_throw = throw
        self._silent = True
        try:
            self._bull_off_throw(throw)
        finally:
            self._silent = False

    # ── the turn in progress ─────────────────────────────────────────────────

    def _replay_turn(self, quiet=False):
        """Work out what the darts of the turn in progress did, from the start of the turn. The dart that wins the
        leg ends the turn there. Returns True when it did (the turn is then complete)."""
        self._load_state(self._turn_start)
        self.turn_events, self.turn_marks = [], {}
        player = self.so.player_up
        side = self.so.side_of(player)
        winner = None
        for no, throw in enumerate(self._last_throws[:3], start=1):
            event = self._apply_dart(player, throw, no)
            if event:
                self.turn_events.append(event)
            winner = self._leg_winner_now(side)
            if winner is not None:
                self.turn_events.append({"kind": "leg_won", "dart": no, "player": player, "side": winner})
                break
        self._announce_new_events(quiet)
        if winner is not None:
            # The darts that are still on the board are pulled before the next turn; until then the board is ignored.
            self._await_pull = self._board_count > 0
            self._prev_count = 0
            self._complete_turn(list(self._last_throws[:self.turn_events[-1]["dart"]]), leg_won=winner)
        else:
            self._publish_state()
        return winner is not None

    def _announce_new_events(self, quiet=False):
        new = []
        for event in self.turn_events:
            key = (event["kind"], event["dart"])
            if key in self._published:
                continue
            self._published.add(key)
            if not quiet:
                self._publish_event(event["kind"], **{k: v for k, v in event.items() if k != "kind"})
                new.append(event)
        if new and self.audio and not self._silent:
            self._call_events(new)

    def _dart_seen(self, count, is_new_dart, is_correction):
        if self.phase == "bull_off" or self._one_dart_taken:       # the last visit lasts until the darts are pulled
            if self._one_dart_taken and count == 1 and self._history \
                    and self._last_throws[0].get("segment") != self._counted_throw.get("segment"):
                self._redo_bull_off(self._last_throws[0])      # the board read the dart again and got another field
                return
            self._pre_dart_seen()
            return
        self._replay_turn()

    def correct_current_dart(self, dart_index, field, point=None):
        if self.phase == "bull_off" or self._one_dart_taken:
            if dart_index == 0:
                self.throw_before_game(field, point)
            return
        before = self.state
        super().correct_current_dart(dart_index, field, point)
        if before == "playing":
            self._replay_turn()

    def next_turn(self):
        if self._one_dart_taken and self.state == "playing":       # goes on without pulling the darts
            self._await_pull = self._board_count > 0
            self._prev_count = 0
            self._end_turn()
            return True
        if self.phase == "bull_off":
            return False
        return super().next_turn()

    def _end_turn(self):
        if self.phase == "bull_off" or self._one_dart_taken:
            if self._one_dart_taken:
                self._one_dart_taken = False
                self._counted_throw = None
                self._bull_off_cleared()
                self._turn_start = self._state_of()
                self._publish_state()
                if self.audio and not self._silent and self.state == "playing":
                    with self._audio_batch():
                        self._call_thrower()
            return
        if not self._replay_turn():
            self._complete_turn(list(self._last_throws))

    def _complete_turn(self, throws, leg_won=None):
        """Record the turn and move on: the next player, the next leg, or the end of the match."""
        player = self._turn_start["player"]
        side = self.so.side_of(player)
        marks = self.turn_marks.get(player, 0)
        self._push_history(self._turn_start, turn_recorded=self.stats_db is not None, throws=throws)
        self._last_turn_throws, self._last_turn_events, self._last_turn_player = throws, list(self.turn_events), player
        self._publish_last_turn([self.value_of(t) for t in throws])
        self._turn_stored(player, side, throws)
        self._current_darts, self._last_throws, self._dart_overrides = [], [], {}
        self.turn_events, self.turn_marks, self._published = [], {}, set()
        self.so.turn_done()
        self.turns_in_leg += 1
        if leg_won is None and self.max_rounds and self.turns_in_leg % self.so.turns_per_round() == 0 \
                and self.turns_in_leg >= self.max_rounds * self.so.turns_per_round():
            leg_won = self._best_after_max_rounds()
            if leg_won is None:
                self.extra_rounds += 1
                self._publish_event("extra_round", round=self._round())
        ended = None
        if leg_won is not None:
            ended = self._leg_over(leg_won)
        self._turn_start = self._state_of()
        self._publish_state()
        self._publish_turn(reset=True)
        if self.audio and not self._silent:
            with self._audio_batch():
                self._call_after_turn(ended, marks, player)

    def _turn_stored(self, player, side, throws):
        """The turn goes to the stats: the marks that counted and the points it scored."""
        if not self.stats_db:
            return
        points = sum(e.get("points", 0) for e in self.turn_events if e["kind"] == "marks")
        self.stats_db.insert_cricket_turn(self.match_id, player, side, self.so.leg, len(throws),
                                          self.turn_marks.get(player, 0), points, positions=dart_positions(throws))

    def _leg_over(self, side):
        """*side* won the leg. Returns "match" or "leg"."""
        self.leg_winners.append(side)
        self._publish_event("leg_won", side=side, winner=side_name(self.so.sides[side]), leg=self.so.leg)
        if self.so.leg_won(side):
            self.match_winner = side
            self.state = "finished"
            self._record_result()
            self._publish_event("game_won", side=side, winner=side_name(self.so.sides[side]))
            return "match"
        self._new_leg()
        return "leg"

    def _record_result(self):
        if not self.stats_db:
            return
        self.stats_db.record_side_results(self.match_id, self.so.legs_won, self.match_winner)
        side = self.so.sides[self.match_winner]
        # Team wins are kept apart from the wins of singles matches: a team match has no single winner.
        self.stats_db.set_winner(self.match_id, None if self.teams else side[0])
        self.stats_db.close_match(self.match_id)

    def announce_start(self, calls=True):
        self._publish_state()
        self._publish_turn(reset=True)
        self._publish_last_turn([])
        if self.audio and calls:
            threading.Timer(START_CALLS_DELAY_S, self._play_start_calls).start()

    # ── the calls ────────────────────────────────────────────────────────────

    def _scene(self, event, player, **facts):
        """Tell the scenes about a moment of the game: its calls are the default scenes of the event (see
        scenes_default.py)."""
        if self.scenes is None:
            self.scenes = SceneEngine(None, audio=self.audio)
        self.scenes.fire(event, {"player": player, **facts})

    def _play_start_calls(self):
        with self._audio_batch():
            self._scene("cricket.match_start", self.current_player)
            self._call_thrower()

    def _call_thrower(self):
        """Whoever is up now: in the bull-off to the bull, in the game it is their turn."""
        player = self.current_player
        if not player:
            return
        self._announce(player)
        self.audio.play("bull_off" if self.phase == "bull_off" else "filler_after_name")

    def _call_bull_off(self, result, next_up):
        """A bull-off dart: a tie throws again; the next thrower is called when no visit is open (a dart set by
        hand), else when the darts are pulled."""
        with self._audio_batch():
            if result == "tie":
                self.audio.play("bull_off_tie")
            if next_up and self.state == "playing":
                self._call_thrower()

    def _call_events(self, events):
        """A number closed by a dart (`cricket.number_closed`)."""
        with self._audio_batch():
            for e in events:
                if e["kind"] == "marks" and e["closed"]:
                    self._scene("cricket.number_closed", e["player"], number=e["number"],
                                name="bull" if e["number"] == BULL else str(e["number"]))

    def _side_won(self, event, side, **facts):
        """A leg or the match won: in teams every player of the side is named first, the scene gets the first one."""
        players = self.so.sides[side]
        if len(players) > 1:
            for player in players:
                self._announce(player)
        self._scene(event, players[0], team=1 if len(players) > 1 else 0, **facts)

    def _call_after_turn(self, ended, marks, player):
        """After a turn: a turn of 5 marks or more, a leg or the match won (the scenes of these moments), then who is
        up."""
        if marks >= 5:
            self._scene("cricket.turn_marks", player, marks=marks)
        if ended == "match":
            self._side_won("cricket.match_won", self.match_winner)
            return
        if ended == "leg":
            self._side_won("cricket.leg_won", self.leg_winners[-1], leg=self.so.leg - 1)
        self._call_thrower()

    # ── undo and corrections ─────────────────────────────────────────────────

    def _snapshot_state(self, player):
        return self._turn_start

    def _restore(self, snap):
        self._load_state(snap)
        self._turn_start = copy.deepcopy({k: v for k, v in snap.items() if k not in ("turn_recorded", "throws")})
        self.turn_events, self.turn_marks, self._published = [], {}, set()
        self._last_turn_throws, self._last_turn_events, self._last_turn_player = [], [], None
        self._one_dart_taken = False

    def undo(self):
        """Take the last dart of the turn in progress back, or with no dart in the turn the last turn goes on without
        its last dart, also the one that ended a leg or the match. A bot's turn and a bull-off dart go as a whole."""
        last = self._history[-1] if self._history else None
        open_darts = self.state == "playing" and self._current_darts
        if last and not open_darts and (last.get("player") in self.bot_players or not last.get("throws")):
            return TurnGame.undo(self)
        return self._undo_by_dart()

    def _dart_taken_back(self):
        if self.phase == "playing":
            self._published = set()
            self._replay_turn(quiet=True)

    def _reopen_turn(self, throws):
        super()._reopen_turn(throws)
        self._published = set()
        self._replay_turn(quiet=True)

    def _forget_stored_turn(self, snap, was_finished):
        if was_finished:
            self.stats_db.record_side_results(self.match_id, self.so.legs_won, None)
            self.stats_db.set_winner(self.match_id, None)
            self.stats_db.reopen_match(self.match_id)
        if snap.get("turn_recorded") and snap.get("throws") is not None:
            self.stats_db.delete_last_cricket_turn(self.match_id, snap["player"])

    def correct_last_dart(self, dart_index, field, point=None):
        """Correct one dart of the last finished turn, also after it ended a leg or the match: the game goes back to
        before that turn and plays it again with the corrected dart."""
        if not self._history or not self._last_turn_throws or dart_index not in (0, 1, 2):
            return False
        if not self._history[-1].get("throws"):
            return False            # a bull-off dart is set with throw_before_game()
        snap = self._history.pop()
        was_finished = self.state == "finished"
        throws = list(self._last_turn_throws)
        while len(throws) <= dart_index:
            throws.append({"segment": {"number": 0, "multiplier": 0}})
        throws[dart_index] = parse_field(field, point)
        self._restore(snap)
        if self.stats_db:
            self._forget_stored_turn(snap, was_finished)
        self._last_throws = throws
        self._current_darts = [self.value_of(t) for t in throws]
        self._silent = True
        try:
            if not self._replay_turn():
                self._complete_turn(list(self._last_throws))
        finally:
            self._silent = False
        return True

    def correct_turn(self, new_total):
        log.warning("Correcting a turn total does not apply to Cricket")

    # ── what the screens and MQTT get ────────────────────────────────────────

    def rules(self):
        """The options of the game, as the setup page sends them."""
        return {"variant": self.variant, "legs": self.so.legs, "bull_off": self.so.bull_off,
                "max_rounds": self.max_rounds,
                "teams": [list(s) for s in self.so.sides] if self.teams else None,
                "players": [] if self.teams else [s[0] for s in self.so.sides]}

    def snapshot(self) -> dict:
        cp = self.current_player
        side_up = self.so.side_up if self.state == "playing" else None
        return {
            "active": self.state == "playing",
            "state": self.state,
            "match_id": self.match_id,
            "variant": self.variant,
            "numbers": list(self.numbers),
            "closed_by_all": [x for x in self.numbers if self._closed_by_all(x)],
            "phase": self.phase,
            "bull_off_darts": list(self.bull_off_darts.values()),
            "pull_darts": self._one_dart_taken,      # the bull-off dart counted, the darts are on the board
            "legs": self.so.legs,
            "leg": self.so.leg,
            "round": self._round(),
            "max_rounds": self.max_rounds,
            "extra_rounds": self.extra_rounds,
            "teams": self.teams,
            "current_player": cp,
            "current_side": side_up,
            "current_darts": list(self._current_darts),
            "darts": [self.board_dart(t) for t in self._last_throws],
            "turn_events": list(self.turn_events),
            "winner": side_name(self.so.sides[self.match_winner]) if self.match_winner is not None else None,
            "winner_side": self.match_winner,
            "order": list(self.so.order),
            "rules": self.rules(),
            "setup": self.rules(),
            "sides": [
                {
                    "name": side_name(players),
                    "players": list(players),
                    "marks": dict(self.marks[i]),
                    "points": self.points[i],
                    "points_short": self._points_short(i),
                    "legs_won": self.so.legs_won[i],
                    "current": i == side_up,
                    "player_up": players[self.so.next_in_side[i] % len(players)],
                    "bull_off_mm": (round(self.so.bull_off_distance(i) * 170)
                                    if self.so.bull_off_distance(i) is not None else None),
                    "winner": i == self.match_winner,
                    "bots": [p for p in players if p in self.bot_players],
                }
                for i, players in enumerate(self.so.sides)
            ],
            "last_turn": {
                "player": self._last_turn_player,
                "darts": [self.board_dart(t) for t in self._last_turn_throws],
                "events": list(self._last_turn_events),
            },
        }

    def _publish_state(self):
        side = self.so.side_up if self.state == "playing" else None
        state = {"state": self.state, "phase": self.phase, "variant": self.variant, "leg": self.so.leg,
                 "current_player": self.current_player,
                 "winner": side_name(self.so.sides[self.match_winner]) if self.match_winner is not None else None,
                 "sides": [{"name": side_name(s), "marks": self.marks[i], "points": self.points[i],
                            "legs_won": self.so.legs_won[i]} for i, s in enumerate(self.so.sides)]}
        self.client.publish(self._topic("state"), json.dumps(state, ensure_ascii=False), retain=True)
        self.client.publish(self._topic("active"), "true" if self.state == "playing" else "false", retain=True)
        self.client.publish(self._topic("current_points"), "" if side is None else str(self.points[side]), retain=True)
        self.client.publish(self._topic("current_open"), "" if side is None else
                            " ".join("Bull" if x == BULL else str(x) for x in self.numbers if self._open_for(side, x)),
                            retain=True)
        self._changed()


class CricketController(TurnGameController):
    TOPIC = "cricket"
    RESUME_MODE = "Cricket"

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.scenes = None                 # the SceneEngine, set after construction
        self._init_bots(aim_cricket, darts_cricket, scatter=X01_SCATTER_MM)

    def _dump(self, game):
        """The turn in progress is not kept."""
        if game.state != "playing":
            return None
        return {**game.rules(), "match_id": game.match_id, "bots": dict(self.bots.levels) if self.bots else {},
                "state": game._turn_start, "history": game._history}

    def _make(self, rules, bots, match_id=None):
        bots = {p: lv for p, lv in (bots or {}).items()}
        if bots and rules.get("teams"):
            raise ValueError("no computer players in teams")
        return CricketGame(
            rules.get("players") or [], self.mqtt_pub.client, self.base_topic, variant=rules.get("variant", "standard"),
            legs=rules.get("legs", 1), bull_off=rules.get("bull_off", False), teams=rules.get("teams"),
            max_rounds=rules.get("max_rounds"), audio=self.audio, on_change=self._on_change, match_id=match_id,
            stats_db=StatsWithoutBots(self.stats_db, bots) if bots and self.stats_db else self.stats_db), bots

    def _set_game(self, game, bots):
        with self._lock:
            if self.bots:
                self.bots.set_bots(bots)
            game.bot_players = set(bots)
            game.scenes = self.scenes
            self.game = game

    def start(self, players, variant="standard", legs=1, bull_off=True, teams=None, max_rounds=None, bots=None):
        """Start a game. Raises ValueError for a setup that cannot be played. *bots*: {name: stage} of the players the
        computer plays; they are among *players*, never in teams."""
        players = list(players or [])
        if bots and teams:
            raise ValueError("no computer players in teams")
        bots = {p: lv for p, lv in (bots or {}).items() if p in players}
        game, bots = self._make({"players": players, "variant": variant, "legs": legs, "bull_off": bull_off,
                                 "teams": teams or None, "max_rounds": max_rounds}, bots)
        self._set_game(game, bots)
        game.announce_start()
        return game

    def resume(self, saved):
        """Play on a match that `_dump()` saved. Nothing is announced."""
        bots = {name: stage_for_level(level) for name, level in (saved.get("bots") or {}).items()}
        game, bots = self._make(saved, bots, match_id=saved["match_id"])
        game._restore(saved["state"])
        game._history = copy.deepcopy(saved.get("history") or [])
        self._set_game(game, bots)
        game.announce_start(calls=False)
        return game

    def _command_start(self, cmd):
        players = [str(p).strip() for p in cmd.get("players", []) if str(p).strip()]
        self.start(players, variant=str(cmd.get("variant", "standard")), legs=int(cmd.get("legs", 1)),
                   bull_off=bool(cmd.get("bull_off", True)), teams=cmd.get("teams") or None,
                   max_rounds=cmd.get("max_rounds"))
