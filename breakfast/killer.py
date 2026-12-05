"""Killer: every player owns a number and fights for the last life.

Each player gets a number from 1 to 20 that nobody else has, and three lives. A double on
the own number makes a player a killer, at once, so the darts that follow in the same turn can
already attack (with *killer_by* singles on the own number are a second way, see below). A killer takes one life per valid dart that hits the number of an opponent, who does
not have to be a killer yet. At no life left a player is out and skipped. The last player left wins
and the game ends right there, the remaining darts of the turn do not count.

Before the game, two steps that are on by default and can be switched off:
- *bull_off*: everybody throws one dart at the bull and the distances set the order, the closest one
  starts. Players tied for a place throw again for it.
- *throw_numbers*: everybody throws one dart, with the other hand, and gets the number it hits. A number
  that is taken, the bull and a miss do not count, the player throws again. A double makes the player a
  killer at once. Off, the numbers are drawn at random.
Only one dart counts in both steps: it takes effect as it lands, and the other darts of the visit are
ignored until they are pulled. (The engine itself starts with both off; the controller, the REST route and
the setup page turn them on.)

*killer_by*, how a player becomes a killer besides the double on the own number, which always does:
- `double` (default): only the double.
- `two_singles`: two singles on the own number in one turn (a visit of three darts).
- `three_singles`: three singles on the own number, across turns.
Inner and outer singles count; triples and the bull do not. The count starts again at 0 when the player
becomes a killer or loses the status through a triple (see *triple_swap*).

Options, all off by default:
- *singles*: off, only doubles take lives; on, singles take lives too. Triples never do and each dart
  takes one life, a double does not count twice.
- *own goal*: a valid hit on the own number costs an active killer a life. The dart that makes the
  killer does not count.
- *triple_swap*: any player who hits the triple of another player's number swaps that player's killer
  status: a killer loses it, a player who is not one becomes one, at once. No life is taken.
- *triple_life*: any player who hits the triple of another player's number gives that player a life, with no
  upper limit. A player who is out stays out.
At most one of the two triple options is on.

The turn in progress is worked out afresh from its darts whenever one lands or is corrected, starting
from the state at the start of the turn, so a correction by tapping changes what the turn did.
"""

import copy
import json
import logging
import random
import threading

from .achievements import open_killer_turn
from .bot import X01_SCATTER_MM, StatsWithoutBots, aim_killer, darts_killer, stage_for_level
from .player_colors import assign_colors
from .turn_game import TurnGame, TurnGameController, dart_positions

log = logging.getLogger(__name__)

_TIE = 1e-9         # bull-off distances closer than this are a tie, as in X01

LIVES = 3
MAX_PLAYERS = 20
# How a player becomes a killer besides the double on the own number, and how many singles that takes.
KILLER_WAYS = {"double": None, "two_singles": 2, "three_singles": 3}
NUMBERS = range(1, 21)

# The opening calls follow the match start by this long, like in Elimination, so the screen has time
# to come up and its audio page to connect.
START_CALLS_DELAY_S = 0.5


class KillerGame(TurnGame):
    MODE = "Killer"
    TOPIC = "killer"

    def __init__(self, players, client, base_topic, own_goal=False, singles=False, numbers=None,
                 audio=None, on_change=None, stats_db=None, rng=None, match_id=None, colors=None,
                 bull_off=False, throw_numbers=False, killer_by="double", triple_swap=False, triple_life=False):
        """*numbers*: {player: number} to fix the numbers (for a test), else they are thrown (*throw_numbers*)
        or drawn at random. *bull_off*: the closest dart at the bull starts. *colors*:
        {player: {"color", "ring"}} for marking the numbers on the board, see player_colors.assign_colors()."""
        players = list(players)
        if len(players) < 2:
            raise ValueError("need at least 2 players")
        if len(players) > MAX_PLAYERS:
            raise ValueError(f"at most {MAX_PLAYERS} players")
        if len(set(players)) != len(players):
            raise ValueError("a player can only play once")
        if killer_by not in KILLER_WAYS:
            raise ValueError("unknown way to become a killer")
        if triple_swap and triple_life:
            raise ValueError("only one rule for a triple can be on")
        rng = rng or random.Random()
        if numbers is not None:
            if set(numbers) != set(players) or len(set(numbers.values())) != len(players) \
                    or any(n not in NUMBERS for n in numbers.values()):
                raise ValueError("every player needs a different number from 1 to 20")
            throw_numbers = False
        elif throw_numbers:
            numbers = {}
        else:
            numbers = dict(zip(players, rng.sample(list(NUMBERS), len(players))))
        super().__init__(client, base_topic, audio=audio, on_change=on_change,
                         stats_db=stats_db, match_id=match_id)
        self.order = players
        self.own_goal = bool(own_goal)
        self.singles = bool(singles)
        self.killer_by = killer_by
        self.triple_swap = bool(triple_swap)
        self.triple_life = bool(triple_life)
        self.numbers = dict(numbers)
        self.bull_off = bool(bull_off)
        self.throw_numbers = bool(throw_numbers)
        self.colors = colors or {}
        self.lives = {p: LIVES for p in players}
        self.killers = set()
        self.single_hits = {p: 0 for p in players}     # singles on the own number towards a killer (killer_by)
        self.elimination_order = []      # in the order the players went out
        self.winner = None
        self.placements = {}
        # The steps before the game: "bull_off", then "numbers", then "playing".
        self.phase = "bull_off" if self.bull_off else ("numbers" if self.throw_numbers else "playing")
        self.start_player = players[0]
        # Who throws now and the bull-off distances; in the bull-off also the players placed so far and the groups
        # still to be placed (a group of more than one is tied and throws again), as in X01.
        self._pre = {"queue": list(players), "dist": {}, "final": [], "todo": [list(players)]}
        self._current = self._pre_thrower() if self.phase != "playing" else players[0]
        self.turn_events = []            # what the darts of the turn in progress did
        self._published_events = set()
        self._turn_start = self._state_of(self._current)
        self._last_turn_throws = []
        self._last_turn_events = []
        self._last_turn_player = None
        self._silent = False             # a correction of a finished turn makes no calls
        self._one_dart_taken = False     # before the game: the dart of this visit has counted
        self._counted_throw = None       # before the game: the dart of this visit that has counted
        self.bot_players = set()         # the players the computer plays: an undo takes a whole turn of theirs back
        if self.stats_db:
            self.stats_db.open_match(self.match_id, self.MODE, LIVES)
            self.stats_db.record_killer_setup(self.match_id, self.own_goal, self.singles, self.killer_by,
                                              self.triple_swap, self.triple_life)
        log.info("Game started: %s, own goal %s, singles %s, bull-off %s, thrown numbers %s, killer by %s, "
                 "triple swap %s, triple life %s", self.numbers, self.own_goal, self.singles, self.bull_off,
                 self.throw_numbers, self.killer_by, self.triple_swap, self.triple_life)

    # ── the rules ────────────────────────────────────────────────────────────

    @property
    def current_player(self):
        return self._current if self.state == "playing" else None

    @property
    def active(self):
        return [p for p in self.order if self.lives[p] > 0]

    def _owner(self, number):
        return next((p for p in self.order if self.numbers.get(p) == number), None)

    def _takes_a_life(self, multiplier):
        """Is a dart of this multiplier a valid hit: a double, or a single if singles count."""
        return multiplier == 2 or (multiplier == 1 and self.singles)

    def _apply_dart(self, player, throw, dart_no):
        """What one dart does to the game. Returns the events it caused."""
        seg = throw.get("segment") or {}
        number, multiplier = seg.get("number") or 0, seg.get("multiplier") or 0
        events = []
        if not multiplier or number not in NUMBERS:
            return events
        if multiplier == 3:
            return self._triple(player, number, dart_no)
        if player not in self.killers:
            if number == self.numbers[player]:
                events += self._towards_killer(player, multiplier, dart_no)
            return events
        if not self._takes_a_life(multiplier):
            return events
        owner = self._owner(number)
        if owner is None or self.lives[owner] == 0:
            return events
        if owner == player:
            if not self.own_goal:
                return events
            events.append(self._lose_a_life("own_goal", dart_no, player, player, number))
        else:
            events.append(self._lose_a_life("hit", dart_no, player, owner, number))
        victim = owner
        if self.lives[victim] == 0:
            self.elimination_order.append(victim)
            events.append(self._event("out", dart_no, player, victim=victim, number=number))
        return events

    def _towards_killer(self, player, multiplier, dart_no):
        """A dart of a player who is not a killer yet on the own number: a double makes the killer, a single counts
        towards one when the game has a way with singles."""
        number = self.numbers[player]
        if multiplier == 2:
            self._make_killer(player)
            return [self._event("killer", dart_no, player, number=number)]
        need = KILLER_WAYS[self.killer_by]
        if not need:
            return []
        self.single_hits[player] += 1
        if self.single_hits[player] < need:
            event = self._event("single_counted", dart_no, player, number=number)
            event.update(count=self.single_hits[player], need=need)
            return [event]
        self._make_killer(player)
        return [self._event("killer_singles", dart_no, player, number=number)]

    def _make_killer(self, player):
        self.killers.add(player)
        self.single_hits[player] = 0

    def _triple(self, player, number, dart_no):
        """A triple takes no life. With a triple option on, a triple on the number of another player who is still in
        swaps that player's killer status or gives them a life."""
        owner = self._owner(number)
        if owner is None or owner == player or self.lives[owner] == 0:
            return []
        if self.triple_swap:
            if owner in self.killers:
                self.killers.discard(owner)
                self.single_hits[owner] = 0
                return [self._event("killer_lost", dart_no, player, victim=owner, number=number)]
            self._make_killer(owner)
            return [self._event("killer_gained", dart_no, player, victim=owner, number=number)]
        if self.triple_life:
            self.lives[owner] += 1
            return [self._event("life_gained", dart_no, player, victim=owner, number=number)]
        return []

    def _lose_a_life(self, kind, dart_no, player, victim, number):
        self.lives[victim] -= 1
        return self._event(kind, dart_no, player, victim=victim, number=number)

    def _event(self, kind, dart_no, player, victim=None, number=None):
        return {"kind": kind, "dart": dart_no, "player": player, "victim": victim, "number": number,
                "lives": self.lives[victim] if victim else None}

    # ── before the game: bull-off and numbers ────────────────────────────────

    def _pre_thrower(self):
        """Who throws next before the game."""
        if self.phase == "bull_off":
            return next(p for p in self._pre["queue"] if p not in self._pre["dist"])
        return next(p for p in self._pre["queue"] if p not in self.numbers)

    def _bull_distance(self, throw):
        """How far a dart is from the center, in units of the radius of the double ring; a dart
        without a field or a position is far away."""
        if not throw:
            return 99.0
        dart = self.board_dart(throw)
        if dart["x"] is None:
            return 99.0
        return (dart["x"] ** 2 + dart["y"] ** 2) ** 0.5

    def _pre_dart_seen(self):
        """A dart landed before the game. Only the first one of a visit counts, it takes effect at
        once, the others are ignored until the darts are pulled."""
        throws, self._last_throws = list(self._last_throws), []
        self._current_darts = []
        self._dart_overrides = {}
        if self._one_dart_taken or not throws:
            return
        self._one_dart_taken = True
        self._counted_throw = throws[0]
        self._pre_throw(throws[0])

    def _pre_throw(self, throw):
        """Apply the throw of the player who is up before the game. The next one is up when the darts of the
        visit are pulled, as in the other games; without a visit open (a dart set by hand, a correction after
        the pull) the next one is up at once."""
        player = self._current
        before = self._state_of(player)
        recorded = False
        if self.phase == "bull_off":
            events = self._bull_off_throw(player, throw)
        else:
            events, recorded = self._number_throw(player, throw)
        self._push_history(before, turn_recorded=recorded)
        self._last_turn_throws = [throw]
        self._last_turn_events = list(events)
        self._last_turn_player = player
        open_visit = self._one_dart_taken
        if open_visit:
            self._pre_publish(events)
        else:
            # No visit is open, so the dart is pulled at once: it leaves the screen with its lines, as the darts
            # of a visit do when they are pulled (see _end_turn). The calls still go out.
            events = events + self._pre_next()
            self._last_turn_throws, self._last_turn_events, self._last_turn_player = [], [], None
            self._pre_publish(events, shown=[])
        if self.audio and not self._silent:
            self._call_pre_visit(events, next_up=not open_visit)

    def _pre_publish(self, events, shown=None):
        """Publish *events*; the screen shows *shown* (the same events unless given)."""
        self.turn_events = events if shown is None else shown
        self._published_events = set()
        self._turn_start = self._state_of(self._current)
        for event in events:
            self._publish_event(event["kind"], **{k: v for k, v in event.items() if k != "kind"})
        self._publish_state()
        self._publish_turn(reset=True)

    def _pre_next(self):
        """The visit before the game is over: who throws next, or the game starts. Returns its events."""
        if self.phase == "bull_off":
            return self._bull_off_next()
        if len(self.numbers) == len(self.order):
            self._begin_playing()
        else:
            self._current = self._pre_thrower()
        return []

    def _bull_off_next(self):
        """Everybody of the group that throws has thrown: place them by distance, or let the tied ones throw again.
        With everybody placed the order is set, the closest one first, and the numbers or the game begin."""
        pre = self._pre
        todo = pre.get("todo") or [list(pre["queue"])]     # a game saved before the bull-off set the whole order
        final = pre.setdefault("final", [])
        group = todo[0]
        if any(p not in pre["dist"] for p in group):
            self._current = self._pre_thrower()
            return []
        split = []
        for p in sorted(group, key=lambda p: pre["dist"][p]):
            if split and abs(pre["dist"][split[-1][0]] - pre["dist"][p]) < _TIE:
                split[-1].append(p)
            else:
                split.append([p])
        todo[0:1] = split
        for tied in (g for g in split if len(g) > 1):
            for p in tied:
                del pre["dist"][p]                  # they throw again
        while todo and len(todo[0]) == 1:
            final.append(todo.pop(0)[0])
        pre["todo"] = todo
        if todo:
            pre["queue"] = todo[0]
            self._current = self._pre_thrower()
            return [self._event("bull_off_tie", 1, todo[0][0])]
        self.order = final + [p for p in self.order if p not in final]
        self.start_player = self.order[0]
        events = [self._event("starts", 1, self.start_player)]
        # The bull-off darts are done: they leave the board, only the start is shown.
        self._last_turn_throws, self._last_turn_events, self._last_turn_player = [], [], None
        self._begin_numbers()
        return events

    def _bull_off_throw(self, player, throw):
        distance = self._bull_distance(throw)
        self._pre["dist"][player] = distance
        event = self._event("bull_off", 1, player)
        event["distance"] = round(distance * 170)          # in mm, the double ring is 170 mm out
        return [event]

    def _begin_numbers(self):
        if self.throw_numbers:
            i = self.order.index(self.start_player)
            self.phase = "numbers"
            self._pre = {"queue": self.order[i:] + self.order[:i], "dist": {}}
            self._current = self._pre_thrower()
        else:
            self._begin_playing()

    def _begin_playing(self):
        self.phase = "playing"
        self._current = self.start_player

    def _number_throw(self, player, throw):
        """The dart of a player throwing for a number. Returns the events and whether a turn was stored."""
        seg = (throw or {}).get("segment") or {}
        number, multiplier = seg.get("number") or 0, seg.get("multiplier") or 0
        if not multiplier or number not in NUMBERS:
            event = self._event("again", 1, player)
            event["reason"] = "no_number"
            return [event], False
        if number in self.numbers.values():
            event = self._event("again", 1, player, number=number)
            event["reason"] = "taken"
            return [event], False
        self.numbers[player] = number
        events = [self._event("number", 1, player, number=number)]
        recorded = False
        if multiplier == 2:
            self.killers.add(player)
            events.append(self._event("killer", 1, player, number=number))
            if self.stats_db:
                # Stored as dart 0: it was thrown before the game, not in a turn of it.
                self.stats_db.insert_killer_turn(self.match_id, player, 1, [dict(events[-1], dart=0)],
                                                 positions=dart_positions([throw]))
                recorded = True
        return events, recorded

    # ── the turn in progress ─────────────────────────────────────────────────

    def _state_of(self, player):
        """Everything that decides how the game goes on, as of now, for `player` to throw."""
        return copy.deepcopy({
            "player": player, "lives": self.lives, "killers": sorted(self.killers), "single_hits": self.single_hits,
            "elimination_order": self.elimination_order, "winner": self.winner,
            "state": self.state, "placements": self.placements,
            "phase": self.phase, "numbers": self.numbers, "start_player": self.start_player, "pre": self._pre,
            "order": self.order,
        })

    def _load_state(self, snap):
        snap = copy.deepcopy(snap)
        self.lives = snap["lives"]
        self.killers = set(snap["killers"])
        # A game saved before the ways with singles has no count.
        self.single_hits = snap.get("single_hits") or {p: 0 for p in snap["lives"]}
        self.elimination_order = snap["elimination_order"]
        self.winner = snap["winner"]
        self.state = snap["state"]
        self.placements = snap["placements"]
        self.phase = snap["phase"]
        self.numbers = snap["numbers"]
        self.start_player = snap["start_player"]
        self._pre = snap["pre"]
        self.order = snap.get("order") or self.order      # a game saved before the bull-off set the order
        self._current = snap["player"]

    def _replay_turn(self, quiet=False):
        """Work out what the darts of the turn in progress did, from the start of the turn. A dart
        that leaves one player ends the game and the darts after it do not count. *quiet*: the events are not
        announced, the turn only goes on from darts that were announced when they landed."""
        self._load_state(self._turn_start)
        self.turn_events = []
        player = self._current
        if self.killer_by == "two_singles" and self.phase == "playing":
            self.single_hits[player] = 0            # the two singles have to be in one turn
        for number, throw in enumerate(self._last_throws[:3], start=1):
            self.turn_events += self._apply_dart(player, throw, number)
            if len(self.active) <= 1 or self.lives[player] == 0:
                break
        if len(self.active) <= 1:
            self._declare_winner()
        self._announce_new_events(quiet)
        if self.state == "finished":
            self._complete_turn(list(self._last_throws))
        else:
            self._publish_state()

    def _declare_winner(self):
        self.winner = self.active[0]
        self.state = "finished"
        self.placements = {self.winner: 1}
        for place, name in enumerate(reversed(self.elimination_order), start=2):
            self.placements[name] = place

    def _announce_new_events(self, quiet=False):
        new = []
        for event in self.turn_events:
            key = (event["kind"], event["dart"], event["victim"])
            if key not in self._published_events:
                self._published_events.add(key)
                if quiet:
                    continue
                self._publish_event(event["kind"], **{k: v for k, v in event.items() if k != "kind"})
                new.append(event)
        if new and self.audio and not self._silent:
            self._call_events(new)

    # ── the calls ────────────────────────────────────────────────────────────

    def _play_start_calls(self):
        """The match starts and the first player is up."""
        with self._audio_batch():
            self.audio.play("matchon")
            self._call_thrower()

    def _first_turn(self, player):
        """Has this player not played a turn yet? A throw before the game is not a turn."""
        return all(h["player"] != player or h["phase"] != "playing" for h in self._history)

    def _call_player_up(self, player):
        """A player is up. On their first turn they are told their number instead of that it is
        their turn, later it is only their turn. Each player hears their number once, when it is
        their turn, not all of them at once at the start."""
        self._announce(player)
        if self._first_turn(player) and not self.throw_numbers:
            self.audio.play("your_number")
            self.audio.play(str(self.numbers[player]))
        else:
            self.audio.play("filler_after_name")

    def _call_thrower(self):
        """Whoever is up now, before the game or in it."""
        player = self.current_player
        if self.phase == "playing":
            self._call_player_up(player)
        else:
            self._announce(player)
            self.audio.play("bull_off" if self.phase == "bull_off" else "throw_number")

    def _call_pre_visit(self, events, next_up=True):
        """What a throw before the game did, then who is up next (not while the darts of the visit are still in,
        see _pre_throw). A number that is drawn is told to the player, so they do not hear it again on their first turn."""
        with self._audio_batch():
            for e in events:
                if e["kind"] == "again":
                    self._announce(e["player"])
                    self.audio.play("throw_again")
                elif e["kind"] == "number":
                    self._announce(e["player"])
                    self.audio.play("your_number")
                    self.audio.play(str(e["number"]))
                elif e["kind"] == "killer":
                    self._announce(e["player"])
                    self.audio.play("is_killer")
                elif e["kind"] == "bull_off_tie":
                    self.audio.play("bull_off_tie")
                elif e["kind"] == "starts" and self.phase != "playing":
                    self._announce(e["player"])
                    self.audio.play("starts_game")
            if next_up and self.state == "playing":
                self._call_thrower()

    def _call_events(self, events):
        """What the darts did: who became a killer, who lost a life, who is out. A hit that puts a
        player out is only called as the elimination."""
        out = {(e["dart"], e["victim"]) for e in events if e["kind"] == "out"}
        with self._audio_batch():
            for e in events:
                if e["kind"] in ("killer", "killer_singles"):
                    self._announce(e["player"])
                    self.audio.play("is_killer")
                elif e["kind"] == "killer_gained":
                    self._announce(e["victim"])
                    self.audio.play("is_killer")
                elif e["kind"] in ("killer_lost", "life_gained") and self.audio.has_audio(e["kind"]):
                    self._announce(e["victim"])
                    self.audio.play(e["kind"])
                elif e["kind"] == "hit" and (e["dart"], e["victim"]) not in out:
                    self._announce(e["victim"])
                    self.audio.play("life_lost")
                elif e["kind"] == "own_goal":
                    self._announce(e["victim"])
                    self.audio.play("own_goal")
                elif e["kind"] == "out":
                    self._announce(e["victim"])
                    self.audio.play("eliminated")

    def _dart_seen(self, count, is_new_dart, is_correction):
        if self.phase != "playing" and self._one_dart_taken and count == 1 and self._history \
                and self._last_throws[0].get("segment") != self._counted_throw.get("segment"):
            # The board read the dart of this visit again while it is still in, and got another field: the
            # corrected dart is the one that counts, as it does in the game.
            self._redo_pre_throw(self._last_throws[0])
            return
        if self.phase != "playing" or self._one_dart_taken:
            self._pre_dart_seen()
            return
        self._replay_turn()

    def correct_current_dart(self, dart_index, field, point=None):
        if self.phase != "playing":
            return          # before the game a dart is set by hand, see throw_before_game()
        before = self.state
        super().correct_current_dart(dart_index, field, point)
        if before == "playing":
            self._replay_turn()
            self._open_turn_changed()

    def _open_turn_changed(self):
        """What the darts of the turn in progress did so far goes to the achievements now, though the turn is stored
        only when the darts are pulled. Every event of a dart is final, so each dart counts."""
        if not self.stats_db or self.phase != "playing" or self.state != "playing" or self._one_dart_taken:
            return
        self.stats_db.open_turn(self.match_id, open_killer_turn(self._turn_start["player"], self.turn_events), False)

    def next_turn(self):
        if self.phase != "playing":
            return False        # before the game a dart counts as it lands
        return super().next_turn()

    def _end_turn(self):
        """The darts were pulled: the turn is over."""
        if self.phase != "playing":
            if self._one_dart_taken:           # the visit before the game is over: the next one throws now
                self._one_dart_taken = False
                self._counted_throw = None
                events = self._pre_next()
                # The darts are pulled, so the visit leaves the screen: its darts and its lines. The calls of
                # the next one stay (they are heard, not shown).
                self._last_turn_throws, self._last_turn_events, self._last_turn_player = [], [], None
                self._pre_publish(events, shown=[])
                if self.audio and not self._silent:
                    self._call_pre_visit(events)
            return
        self._replay_turn()
        if self.state == "playing":
            self._complete_turn(list(self._last_throws))

    def _complete_turn(self, throws):
        """Record the turn as played and move on, or finish the game when it decided it."""
        player = self._turn_start["player"]
        self._turn_snapshot = self._turn_start
        self._push_history(self._turn_start, turn_recorded=self.stats_db is not None, throws=throws)
        self._last_turn_throws = throws
        self._last_turn_events = list(self.turn_events)
        self._last_turn_player = player
        self._publish_last_turn(self._current_darts)
        if self.stats_db:
            self.stats_db.insert_killer_turn(self.match_id, player, len(throws), self.turn_events,
                                             positions=dart_positions(throws))
        self._current_darts = []
        self._last_throws = []
        self._dart_overrides = {}
        self.turn_events = []
        self._published_events = set()
        if self.killer_by == "two_singles":
            self.single_hits[player] = 0            # a single short of the two does not carry over to the next turn
        if self.state == "finished":
            self._record_result()
            self._publish_event("game_won", winner=self.winner)
        else:
            self._current = self._next_after(player)
        self._turn_start = self._state_of(self._current)
        self._publish_state()
        self._publish_turn(reset=True)
        if self.audio and not self._silent:
            with self._audio_batch():
                if self.state == "finished":
                    self._announce(self.winner)
                    self.audio.play("matchshot")
                else:
                    self._call_player_up(self._current)

    def _next_after(self, player):
        i = self.order.index(player)
        for step in range(1, len(self.order) + 1):
            candidate = self.order[(i + step) % len(self.order)]
            if self.lives[candidate] > 0:
                return candidate
        return player

    def _record_result(self):
        if not self.stats_db:
            return
        self.stats_db.record_killer_results(self.match_id, [
            (p, self.placements[p], self.lives[p] if p == self.winner else None, self.numbers[p])
            for p in self.order])
        self.stats_db.set_winner(self.match_id, self.winner)
        self.stats_db.close_match(self.match_id)

    def announce_start(self, calls=True):
        """Publish the first state (and make the opening calls, not for a game that goes on after a restart). Only once
        the game is assigned to its controller, since the state push builds its snapshot from there."""
        self._publish_state()
        self._publish_turn(reset=True)
        self._publish_last_turn([])
        if self.audio and calls:
            threading.Timer(START_CALLS_DELAY_S, self._play_start_calls).start()

    # ── undo and corrections ─────────────────────────────────────────────────

    def _snapshot_state(self, player):
        return self._turn_start

    def _restore(self, snap):
        self._load_state(snap)
        self._turn_start = copy.deepcopy(snap)
        self.turn_events = []
        self._published_events = set()
        self._last_turn_throws = []
        self._last_turn_events = []
        self._last_turn_player = None

    def undo(self):
        """Take the last dart of the turn in progress back, or with no dart in the turn the last turn goes on without
        its last dart, also the one that ended the game. A bot's turn goes as a whole."""
        last = self._history[-1] if self._history else None
        if last and last.get("player") in self.bot_players and not (self.state == "playing" and self._current_darts):
            return super().undo()
        return self._undo_by_dart()

    def _undo_open_dart(self):
        undone = super()._undo_open_dart()
        if undone and self.stats_db:
            self.stats_db.open_turn_taken_back(self.match_id)
        return undone

    def _dart_taken_back(self):
        """What the darts that are left did, worked out again without announcing it, and the events of the dart that
        is gone are announced again when a dart does the same."""
        if self.phase == "playing":
            self._published_events = set()
            self._replay_turn(quiet=True)

    def _reopen_turn(self, throws):
        """The last turn goes on with *throws*, the darts that stay, and the game with them."""
        super()._reopen_turn(throws)
        self._published_events = set()
        self._replay_turn(quiet=True)

    def _forget_stored_turn(self, snap, was_finished):
        if was_finished:
            self.stats_db.delete_killer_results(self.match_id)
            self.stats_db.set_winner(self.match_id, None)
            self.stats_db.reopen_match(self.match_id)
        if snap["turn_recorded"]:
            self.stats_db.delete_last_killer_turn(self.match_id, snap["player"])

    def correct_last_dart(self, dart_index, field, point=None):
        """Correct one dart of the last finished turn, also after it ended the game: the game goes
        back to before that turn and plays it again with the corrected dart."""
        from .turn_game import parse_field
        if not self._history or not self._last_turn_throws or dart_index not in (0, 1, 2):
            log.warning("No turn to correct")
            return False
        if self._history[-1]["phase"] != "playing":
            return False            # a dart before the game is not a turn: it is set with throw_before_game()
        snap = self._history.pop()
        was_finished = self.state == "finished"
        throws = list(self._last_turn_throws)
        while len(throws) <= dart_index:
            throws.append({"segment": {"number": 0, "multiplier": 0}})
        throws[dart_index] = parse_field(field, point)
        if self.stats_db:
            self._forget_stored_turn(snap, was_finished)
        self._restore(snap)
        self._last_throws = throws
        self._current_darts = [self.value_of(t) for t in throws]
        self._silent = True
        try:
            self._replay_turn()
            if self.state == "playing":
                self._complete_turn(list(self._last_throws))
        finally:
            self._silent = False
        log.info("Last turn corrected: dart %d is %s", dart_index + 1, field)
        return True

    def throw_before_game(self, field, point=None):
        """A dart set by hand before the game, for the player who is up. With the dart of their visit on the board
        it corrects that dart (the visit goes on until the darts are pulled); with no visit open it is their
        throw and the next one is up at once."""
        from .turn_game import parse_field
        if self.phase == "playing" or self.state != "playing":
            return False
        throw = parse_field(field, point)
        if self._one_dart_taken:
            self._redo_pre_throw(throw)
        else:
            self._pre_throw(throw)
        log.info("Dart set by hand before the game: %s", field)
        return True

    def _redo_pre_throw(self, throw):
        """Back to before the throw of this visit before the game, and the throw again as *throw*."""
        snap = self._history.pop()
        if self.stats_db:
            self._forget_stored_turn(snap, False)
        self._restore(snap)
        self._counted_throw = throw
        self._silent = True
        try:
            self._pre_throw(throw)
        finally:
            self._silent = False

    def correct_turn(self, new_total):
        """Killer has no turn total to correct, see correct_last_dart()."""
        log.warning("Correcting a turn total does not apply to Killer")

    # ── what the screens and MQTT get ────────────────────────────────────────

    def snapshot(self) -> dict:
        cp = self.current_player
        darts = [self.board_dart(t) for t in self._last_throws]
        return {
            "active": self.state == "playing",
            "state": self.state,
            "match_id": self.match_id,
            "winner": self.winner,
            "current_player": cp,
            "current_darts": list(self._current_darts),
            "darts": darts,
            "turn_events": list(self.turn_events),
            "lives_max": LIVES,
            "singles_needed": KILLER_WAYS[self.killer_by],
            "phase": self.phase,
            "rules": self.rules(),
            # What it takes to start the same game again, with new numbers.
            "setup": self.rules(),
            "order": list(self.order),
            "elimination_order": list(self.elimination_order),
            "players": [
                {
                    "name": p,
                    "number": self.numbers.get(p),
                    "bull_off_mm": round(self._pre["dist"][p] * 170) if p in self._pre["dist"] else None,
                    "lives": self.lives[p],
                    "killer": p in self.killers,
                    "single_hits": self.single_hits.get(p, 0),
                    "out": self.lives[p] == 0,
                    "current": p == cp,
                    "placement": self.placements.get(p),
                    "color": self.colors.get(p, {}).get("color"),
                    "ring": self.colors.get(p, {}).get("ring"),
                }
                for p in self.order
            ],
            "last_turn": {
                "player": self._last_turn_player,
                "darts": [self.board_dart(t) for t in self._last_turn_throws],
                "events": list(self._last_turn_events),
            },
        }

    def rules(self):
        """The options of the game, as the setup page sends them."""
        return {"own_goal": self.own_goal, "singles": self.singles, "bull_off": self.bull_off,
                "throw_numbers": self.throw_numbers, "killer_by": self.killer_by,
                "triple_swap": self.triple_swap, "triple_life": self.triple_life}

    def _publish_state(self):
        state = {
            "state": self.state, "winner": self.winner, "current_player": self.current_player,
            "order": self.order, "phase": self.phase,
            "rules": self.rules(),
            "players": {p: {"number": self.numbers.get(p), "lives": self.lives[p], "killer": p in self.killers}
                        for p in self.order},
        }
        self.client.publish(self._topic("state"), json.dumps(state, ensure_ascii=False), retain=True)
        self.client.publish(self._topic("active"), "true" if self.state == "playing" else "false", retain=True)
        cur = self.current_player
        self.client.publish(self._topic("current_number"), str(self.numbers.get(cur) or ""), retain=True)
        self.client.publish(self._topic("current_lives"), str(self.lives.get(cur, 0)), retain=True)
        self.client.publish(self._topic("current_killer"), "true" if cur in self.killers else "false", retain=True)
        self.client.publish(self._topic("alive"), str(len(self.active)), retain=True)
        self._changed()


class KillerController(TurnGameController):
    TOPIC = "killer"

    RESUME_MODE = "Killer"

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._init_bots(aim_killer, darts_killer, scatter=X01_SCATTER_MM)

    def _dump(self, game):
        """The turn in progress is not kept."""
        if game.state != "playing":
            return None
        return {"players": list(game.order), **game.rules(), "colors": game.colors,
                "match_id": game.match_id, "bots": dict(self.bots.levels), "state": game._turn_start}

    def resume(self, saved):
        """Play on a match that `_dump()` saved. Nothing is announced. Bots saved with a level of the old scale
        get the nearest stage."""
        bots = {name: stage_for_level(level) for name, level in (saved.get("bots") or {}).items()}
        game = KillerGame(
            saved["players"], self.mqtt_pub.client, self.base_topic, own_goal=saved["own_goal"],
            singles=saved["singles"], bull_off=saved["bull_off"], throw_numbers=saved["throw_numbers"],
            killer_by=saved.get("killer_by", "double"), triple_swap=saved.get("triple_swap", False),
            triple_life=saved.get("triple_life", False),
            audio=self.audio, on_change=self._on_change, colors=saved["colors"], match_id=saved["match_id"],
            stats_db=StatsWithoutBots(self.stats_db, bots) if bots and self.stats_db else self.stats_db)
        game._restore(saved["state"])
        with self._lock:
            self.bots.set_bots(bots)
            game.bot_players = set(bots)
            self.game = game
        game.announce_start(calls=False)
        return game

    def start(self, players, own_goal=False, singles=False, bull_off=True, throw_numbers=True, bots=None,
              killer_by="double", triple_swap=False, triple_life=False):
        """Start a game. Raises ValueError for a setup that cannot be played. *bots*: {name: stage} of
        the players the computer plays (`bot.X01_LEVELS`); they are among *players*."""
        chosen = self.stats_db.player_colors() if self.stats_db else {}
        bots = {p: lv for p, lv in (bots or {}).items() if p in players}
        game = KillerGame(
            players, self.mqtt_pub.client, self.base_topic, own_goal=own_goal, singles=singles,
            bull_off=bull_off, throw_numbers=throw_numbers, killer_by=killer_by,
            triple_swap=triple_swap, triple_life=triple_life,
            audio=self.audio, on_change=self._on_change,
            stats_db=StatsWithoutBots(self.stats_db, bots) if bots and self.stats_db else self.stats_db,
            colors=assign_colors(players, chosen))
        with self._lock:
            self.bots.set_bots(bots)
            game.bot_players = set(bots)
            self.game = game
        game.announce_start()

    def _command_start(self, cmd):
        players = [str(p).strip() for p in cmd.get("players", []) if str(p).strip()]
        self.start(players, own_goal=bool(cmd.get("own_goal", False)), singles=bool(cmd.get("singles", False)),
                   bull_off=bool(cmd.get("bull_off", True)), throw_numbers=bool(cmd.get("throw_numbers", True)),
                   killer_by=str(cmd.get("killer_by", "double")), triple_swap=bool(cmd.get("triple_swap", False)),
                   triple_life=bool(cmd.get("triple_life", False)))
