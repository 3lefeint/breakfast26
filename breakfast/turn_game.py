"""What the games that read three darts per turn from the board stream have in common.

`TurnGame` follows the darts of the turn in progress (a new dart, a correction of one),
applies a dart corrected by tapping on top of what the board reports, keeps the history for
undo, writes the turn out over MQTT and stores dart positions. A game decides what a dart is
worth (`value_of`), what happens when a turn ends (`_end_turn`) and how its state is saved
and restored (`_snapshot_state`, `_restore`).

`TurnGameController` owns the running game: it hands the board state to it, stops it and
answers the MQTT commands every game understands.
"""

import contextlib
import json
import logging
import threading
import uuid

from . import known_players as kp
from . import names
from .dartboard import field_centers

log = logging.getLogger(__name__)

MAX_DARTS = 3     # darts in a turn: what the board reports and what the relay accepts

_FIELD_CENTERS = field_centers()


def dart_value(throw):
    """The face value of a dart, 0 for a miss."""
    seg = throw.get("segment", {})
    multiplier = seg.get("multiplier")
    if not multiplier:
        return 0
    return (seg.get("number") or 0) * multiplier


def parse_field(field, point=None):
    """A field string ('T20', 'D16', 'S5', '25', '50', '0') as a synthetic throw, shaped like
    a throw of the board. `point` ({x, y} in board units) is where on the board it was tapped:
    the dart keeps it as its position, marked `placed`."""
    field = (field or "").strip().upper()
    if field in ("", "0", "MISS"):
        number, multiplier = 0, 0
    elif field == "25":
        number, multiplier = 25, 1
    elif field == "50":
        number, multiplier = 25, 2
    elif field and field[0] in ("S", "D", "T"):
        number, multiplier = int(field[1:]), {"S": 1, "D": 2, "T": 3}[field[0]]
    else:
        number, multiplier = int(field), 1
    throw = {"segment": {"number": number, "multiplier": multiplier}}
    if point and multiplier:
        throw["coords"] = {"x": float(point["x"]), "y": float(point["y"])}
        throw["entry"] = "placed"
    return throw


def throw_fields(throws):
    """The field name of each dart of a turn ('' for a dart without one)."""
    return [(p or {}).get("field") or "" for p in dart_positions(throws)]


def dart_positions(throws):
    """Where each dart of a turn landed, None for a dart without a field."""
    positions = []
    for throw in throws:
        coords = throw.get("coords")
        if isinstance(coords, dict) and "x" in coords and "y" in coords:
            positions.append({"field": (throw.get("segment") or {}).get("name") or _field_from_segment(throw),
                              "x": float(coords["x"]), "y": float(coords["y"]),
                              "entry": throw.get("entry")})
        else:
            positions.append(_set_by_hand_position(throw))
    return positions


def _field_from_segment(throw):
    """The field name of a throw that only carries number and multiplier, None for a miss."""
    seg = throw.get("segment") or {}
    number, multiplier = seg.get("number") or 0, seg.get("multiplier") or 0
    if not multiplier:
        return None
    if number == 25:
        return "25" if multiplier == 1 else "50"
    return f"{'SDT'[multiplier - 1]}{number}"


def _set_by_hand_position(throw):
    """A dart set by tapping carries no coordinates, only its field. It is stored with the
    center of that field and marked as entered by hand; a miss has no field center."""
    field = _field_from_segment(throw)
    center = _FIELD_CENTERS.get(field) if field else None
    if not center:
        return None
    return {"field": field, "x": center["x"], "y": center["y"], "entry": "manual"}


class TurnGame:
    MODE = ""      # the game mode stored with the match, e.g. "Target Battle"
    TOPIC = ""     # the MQTT topic part of the game, e.g. "target_battle"

    def __init__(self, client, base_topic, audio=None, on_change=None, stats_db=None, match_id=None):
        self.client = client
        self.base_topic = base_topic
        self.audio = audio
        self.stats_db = stats_db
        self._on_change = on_change
        self.match_id = match_id or uuid.uuid4().hex
        self.state = "playing"
        self._prev_count = 0
        self._board_count = 0        # darts on the board right now, also while the game is not playing
        self._await_pull = False     # ignore the board until the darts that are on it now are pulled
        self._last_throws = []
        self._current_darts = []     # what each dart of the turn in progress is worth
        self._dart_overrides = {}    # dart index -> a dart corrected by tapping
        self._hidden = set()         # places on the board of darts taken back by undo, ignored until the darts are pulled
        self._taken_back = {}        # dart index -> the dart undo took back from the turn in progress (see taken_back())
        self._turn_snapshot = None   # the state before the last finished turn
        self._history = []           # stack of states before a turn, for undo()

    # ── what a game decides ──────────────────────────────────────────────────

    @property
    def current_player(self):
        raise NotImplementedError

    def value_of(self, throw):
        """What a dart is worth in this game."""
        return dart_value(throw)

    def _end_turn(self):
        """The darts were pulled: record the turn and move on."""
        raise NotImplementedError

    def _dart_seen(self, count, is_new_dart, is_correction):
        """A dart was added to the turn in progress or one of them was corrected."""

    def _open_turn_changed(self):
        """The turn in progress changed (a dart, a correction): a game that stores its turns only when the darts are
        pulled tells the achievements here what the turn holds so far (`stats_db.open_turn`)."""

    def _snapshot_state(self, player):
        """Everything `_restore` needs to bring the game back to before `player`'s turn."""
        raise NotImplementedError

    def _restore(self, snap):
        raise NotImplementedError

    def _forget_stored_turn(self, snap, was_finished):
        """Take what an undone turn wrote to the stats database out again."""

    def _publish_state(self):
        raise NotImplementedError

    # ── following the board ──────────────────────────────────────────────────

    def on_board_state(self, count, throws):
        self._board_count = count
        if count == 0:
            self._hidden = set()
        if self._await_pull:
            if count == 0:
                self._await_pull = False
                self._prev_count = 0
            return
        if self.state != "playing":
            return
        if self._hidden and count > 0:
            # A dart that undo took back is still on the board: the game does not see it.
            throws = [t for i, t in enumerate(throws) if i not in self._hidden]
            count = len(throws)
            if count == 0:
                self._prev_count = 0
                return
        if count > 0:
            new_vals = [self.value_of(t) for t in throws]
            seen = self._current_darts
            if any(t.get("manual") for t in self._last_throws):
                seen = [v for v, t in zip(self._current_darts, self._last_throws) if not t.get("manual")]
            is_new_dart = count > self._prev_count
            is_correction = count == self._prev_count and new_vals != seen
            if is_new_dart or is_correction:
                self._last_throws = list(throws)
                self._current_darts = new_vals
                # The board reports the whole turn afresh each time, so the darts corrected or
                # entered by tapping have to be put back on top of it or the next dart would undo them.
                self._apply_dart_overrides()
                self._publish_turn()
                self._changed()
                if is_correction:
                    log.debug("Live correction detected: %s", new_vals)
                self._dart_seen(len(self._last_throws), is_new_dart, is_correction)
                self._open_turn_changed()
        if count == 0 and self._prev_count > 0:
            self._end_turn()
        self._prev_count = count

    def correct_current_dart(self, dart_index, field, point=None):
        """Correct one dart of the turn still in progress, e.g. by tapping a field on the TV
        view. The corrected dart is what gets scored when the turn ends."""
        if self.state != "playing":
            return
        if dart_index not in (0, 1, 2):
            return
        throw = parse_field(field, point)
        entered = dart_index >= len(self._current_darts)
        if entered:
            # A dart the board did not see. The empty boxes before it were misses.
            for i in range(len(self._current_darts), dart_index):
                self._dart_overrides[i] = {**parse_field("0"), "manual": True}
        if entered or self._dart_overrides.get(dart_index, {}).get("manual"):
            throw["manual"] = True
        self._dart_overrides[dart_index] = throw
        self._apply_dart_overrides()
        self._publish_turn()
        self._changed()
        self._open_turn_changed()
        log.info("Dart %d corrected: %s%s", dart_index + 1, field,
                 f" at x={point['x']:.3f} y={point['y']:.3f}" if point else "")

    def _apply_dart_overrides(self):
        """Lay the darts corrected or entered by hand over those of the board. A corrected dart
        takes the place of the one the board reported; an entered one (marked `manual`) is
        inserted at its place, because the board never counted it and its next dart comes
        in at that place."""
        # Some games keep the throws of the turn before in `_last_throws` until the first dart of the
        # next one, so only as many as the turn in progress has count.
        throws = [t for t in self._last_throws[:len(self._current_darts)] if not t.get("manual")]
        manual = sorted(i for i, t in self._dart_overrides.items() if t.get("manual"))
        for idx in manual:
            if len(throws) >= MAX_DARTS:        # no room: it takes the place of the dart there, a turn has three darts
                throws[min(idx, len(throws) - 1)] = self._dart_overrides[idx]
            else:
                throws.insert(min(idx, len(throws)), self._dart_overrides[idx])
        for idx, throw in self._dart_overrides.items():
            if throw.get("manual"):
                continue
            while len(throws) <= idx:
                throws.append({"segment": {"number": 0, "multiplier": 0}})
            throws[idx] = throw
        self._last_throws = throws
        self._current_darts = [self.value_of(t) for t in throws]

    def darts_per_turn(self):
        """How many darts a turn has when the player ends it without throwing any."""
        return 3

    def next_turn(self):
        """End the turn by hand, like pulling the darts from the board. A turn without a dart counts
        as misses. Returns False when the game is not playing."""
        if self.state != "playing":
            return False
        if not self._current_darts:
            miss = {"segment": {"number": 0, "multiplier": 0}}
            self._last_throws = [dict(miss) for _ in range(self.darts_per_turn())]
            self._current_darts = [self.value_of(t) for t in self._last_throws]
        # The darts that are still on the board are pulled later, until then it is ignored.
        self._await_pull = self._board_count > 0
        self._prev_count = 0
        self._end_turn()
        return True

    def board_index(self, dart_index):
        """Where dart `dart_index` of the turn sits among the darts the board reports, None for a
        dart that was entered by hand."""
        if self._dart_overrides.get(dart_index, {}).get("manual"):
            return None
        return dart_index - sum(1 for i, t in self._dart_overrides.items() if t.get("manual") and i < dart_index)

    def manual_darts(self):
        """The darts of the turn in progress that were entered by hand, as (place in the turn, board
        dart): the board never reported them, so its dart list lacks them."""
        return [(i, self.board_dart(t)) for i, t in sorted(self._dart_overrides.items()) if t.get("manual")]

    def board_dart(self, throw):
        """A dart for the board view: its field, what it is worth and where it sits."""
        field = (throw.get("segment") or {}).get("name") or _field_from_segment(throw)
        coords = throw.get("coords")
        if isinstance(coords, dict) and "x" in coords and "y" in coords:
            x, y = coords["x"], coords["y"]
        else:
            center = _FIELD_CENTERS.get(field) or {}      # a dart without coordinates: its field's center
            x, y = center.get("x"), center.get("y")
        return {"field": field, "points": self.value_of(throw), "x": x, "y": y}

    # ── undo ─────────────────────────────────────────────────────────────────

    def _push_history(self, snapshot, turn_recorded, throws=None):
        """*turn_recorded*: whether a database row was written for the turn, so that undo()
        knows whether there is one to delete (False without a stats database). *throws*: the darts that
        counted in the turn, for a game that takes them back one at a time (see _undo_by_dart())."""
        self._taken_back = {}
        entry = {**snapshot, "turn_recorded": turn_recorded}
        if throws is not None:
            entry["throws"] = list(throws)
        self._history.append(entry)

    def _undo_open_dart(self):
        """Take the last dart of the turn in progress back. A dart the board reported stays on the board and is
        ignored until the darts are pulled; one entered by hand just goes. Returns False when the turn has no dart."""
        n = len(self._current_darts)
        if self.state != "playing" or not n:
            return False
        idx = n - 1
        if idx < len(self._last_throws):
            self._taken_back[idx] = dict(self._last_throws[idx])
        board_index = self.board_index(idx)
        if board_index is not None and self._board_count > 0:
            self._hidden.add(board_index)
        self._dart_overrides.pop(idx, None)
        self._last_throws = self._last_throws[:idx]
        self._current_darts = self._current_darts[:idx]
        self._prev_count = max(0, self._prev_count - (1 if board_index is not None else 0))
        self._dart_taken_back()
        self._publish_turn()
        self._changed()
        self._open_turn_changed()
        log.info("Dart %d taken back", idx + 1)
        return True

    def _dart_taken_back(self):
        """A game that works out more from the darts of the turn in progress than their values takes them back here."""

    def _undo_by_dart(self):
        """Undo for a game that takes one dart back at a time: the last dart of the turn in progress, or with no dart
        in the turn the last turn goes on without its last dart (also the one that ended the game). Needs the darts of
        a turn in its history entry (`throws` of _push_history())."""
        if self.state == "playing" and self._current_darts:
            return self._undo_open_dart()
        throws = list(self._history[-1].get("throws") or []) if self._history else []
        undone = TurnGame.undo(self)
        if undone and throws:
            self._remember_taken_back(throws)
            self._reopen_turn(throws[:-1])
            self._publish_turn()
            self._changed()
            self._open_turn_changed()
        return undone

    def _remember_taken_back(self, throws):
        """The last dart of a turn that undo walked back, kept by its place: a dart entered there by hand is that dart again."""
        self._taken_back = {len(throws) - 1: dict(throws[-1])}

    def taken_back(self, dart_index):
        """The dart undo took back from place `dart_index` of the turn in progress, None when there is none."""
        return self._taken_back.get(dart_index)

    def _reopen_turn(self, throws):
        """Put the darts of a turn that was walked back into the turn in progress, as darts the board will not report
        again."""
        self._dart_overrides = {i: {**t, "manual": True} for i, t in enumerate(throws)}
        self._apply_dart_overrides()

    def undo(self) -> bool:
        """Walk back the most recently completed turn, reopening a finished game when it is the
        turn that decided it. Repeatable. Returns False when there is nothing left to undo.
        Silent on purpose: an undo is a correction, not an event of the game."""
        if not self._history:
            return False
        snap = self._history.pop()
        was_finished = self.state == "finished"
        self._restore(snap)
        if self.stats_db:
            self._forget_stored_turn(snap, was_finished)
        self._current_darts = []
        self._dart_overrides = {}
        if was_finished:
            # A finished game ignores the board, so the count of the darts that ended it is stale.
            self._prev_count = 0
            self._await_pull = self._board_count > 0
        self._turn_snapshot = None
        self._publish_state()
        self._publish_turn(reset=True)
        log.info("Turn undone: %s is up", self.current_player)
        return True

    # ── output ───────────────────────────────────────────────────────────────

    def _changed(self):
        if self._on_change:
            self._on_change()

    def _audio_batch(self):
        """`self.audio.batch()`, or a no-op when audio is disabled."""
        return self.audio.batch() if self.audio else contextlib.nullcontext()

    def _announce(self, name):
        """Play *name*'s audio cue, `unknown_player` if there is no recording of it."""
        if not self.audio.play_name(name.lower()):
            self.audio.play("unknown_player")

    def _topic(self, suffix):
        return f"{self.base_topic}/{self.TOPIC}/{suffix}"

    def _publish_event(self, event_type, **fields):
        self.client.publish(self._topic(f"events/{event_type}"),
                            json.dumps({"type": event_type, **fields}, ensure_ascii=False), retain=False)
        log.info("%s: %s", event_type, fields)

    def _publish_turn(self, reset=False):
        darts = [] if reset else self._current_darts
        for i in range(3):
            self.client.publish(self._topic(f"current/dart{i + 1}"),
                                str(darts[i]) if i < len(darts) else "", retain=True)
        self.client.publish(self._topic("current/total"), str(sum(darts)), retain=True)

    def _publish_last_turn(self, dart_vals):
        for i in range(3):
            self.client.publish(self._topic(f"last_turn/dart{i + 1}"),
                                str(dart_vals[i]) if i < len(dart_vals) else "0", retain=True)
        self.client.publish(self._topic("last_turn/total"), str(sum(dart_vals)), retain=True)


class TurnGameController:
    TOPIC = ""
    RESUME_MODE = None      # the key a match in play is saved under so that it can go on after a restart, None: not saved

    def __init__(self, mqtt_pub, base_topic, stats_db=None, audio=None, on_change=None):
        self.mqtt_pub = mqtt_pub
        self.base_topic = base_topic
        self.stats_db = stats_db
        self.audio = audio
        self.game = None
        self._on_change = self._saving(on_change)
        self._lock = threading.RLock()
        self.bots = None     # a BotRunner for the games that can be played against the computer

        mqtt_pub.subscribe(self._topic("command"), self._handle_command)
        mqtt_pub.client.publish(self._topic("active"), "false", retain=True)
        for i in range(1, 4):
            mqtt_pub.client.publish(self._topic(f"last_turn/dart{i}"), "0", retain=True)
        mqtt_pub.client.publish(self._topic("last_turn/total"), "0", retain=True)
        self._publish_known_players()

    def _topic(self, suffix):
        return f"{self.base_topic}/{self.TOPIC}/{suffix}"

    # ── saving a match in play ───────────────────────────────────────────────

    def _saving(self, on_change):
        """*on_change*, preceded by saving the match in play."""
        self._saved_text = None

        def changed():
            self._save()
            if on_change:
                on_change()
        return changed

    def _dump(self, game):
        """What it takes to play *game* on after a restart, None for a game that is not saved (it is over, or cannot
        be resumed)."""
        return None

    def _save(self):
        game = self.game
        if not (self.RESUME_MODE and self.stats_db and game):
            return
        try:
            data = self._dump(game)
            if data is None:
                self._clear_saved()
                return
            text = json.dumps(data, sort_keys=True)
            if text != self._saved_text:
                self.stats_db.save_running_match(self.RESUME_MODE, data)
                self._saved_text = text
        except Exception:
            log.exception("Saving the match in play failed")

    def _discard_unfinished(self, game):
        """A game cancelled before its end leaves no match behind; a finished one stays."""
        if game and self.stats_db:
            try:
                self.stats_db.discard_unfinished(game.match_id)
            except Exception:
                log.exception("Discarding the cancelled match failed")

    def _clear_saved(self):
        """The match is over or was cancelled: there is nothing to resume."""
        self._saved_text = None
        if self.RESUME_MODE and self.stats_db:
            try:
                self.stats_db.clear_running_match(self.RESUME_MODE)
            except Exception:
                log.exception("Clearing the saved match failed")

    @property
    def active(self):
        return self.game is not None and self.game.state == "playing"

    def _init_bots(self, aim, darts, over=None, scatter=None):
        """Let the computer play in this controller's games: *aim* says what a bot throws at, *darts*
        how many darts of a visit count, *over* when the turn ends before its darts are used up, *scatter* the
        scatter table when the game has its own scale of levels. A bot
        plays whenever the game changes and it is up."""
        from .bot import BotRunner      # bot.py builds on this module
        self.bots = BotRunner(self, aim, darts, over=over, scatter=scatter)
        inner = self._on_change

        def changed():
            if inner:
                inner()
            self.bots.poll()
        self._on_change = changed

    def _bot_is_playing(self):
        """While a bot throws, the messages of the real board are ignored."""
        return self.bots is not None and self.bots.playing

    def _bot_up(self):
        return bool(self.bots and self.game and self.game.current_player in self.bots.levels)

    @property
    def bot_paused(self):
        """A bot is up and held after an undo or a correction, until the player releases it."""
        return bool(self.bots and self.bots.hold and self._bot_up())

    def on_board_state(self, count, throws):
        with self._lock:
            if not self.game or self._bot_is_playing():
                return
            if self.bots and self.bots.hold and self._bot_up():
                # The darts on the real board are not the held bot's: only a clear board counts, so that it can start.
                if count == 0:
                    self.game.on_board_state(0, [])
                else:
                    self.game._board_count = count
                return
            self.game.on_board_state(count, throws)
            self._poll_bots()

    def next_turn(self):
        """End the turn of the player who is up by hand. False when there is no turn to end, or a
        bot is throwing. A held bot is released: when it is up, it starts its turn instead."""
        with self._lock:
            if not self.game or self._bot_is_playing():
                return False
            if self.bots and self.bots.hold:
                self.bots.hold = False
                if self._bot_up():
                    self._on_change()
                    return True
            ended = self.game.next_turn()
            self._poll_bots()
            return ended

    def release_bots(self):
        """Let a held bot play on. False when no bot is held."""
        with self._lock:
            if not (self.bots and self.bots.hold):
                return False
            self.bots.hold = False
            self._on_change()
            return True

    def undo(self):
        """Undo through the controller, see _correct(). While a bot throws, the undo takes back its open turn, which it
        plays again from the start once it is released."""
        return self._correct(lambda game: game.undo(), undo=True)

    def _correct(self, action, undo=False):
        """Run an undo or a correction of *game* under the lock. When a bot is up before or after it, or is throwing,
        the bots are held until the player releases them. Returns what *action* returns."""
        with self._lock:
            game = self.game
            if not game:
                return False
            bots = self.bots if self.bots and self.bots.levels else None
            if not bots:
                return action(game)
            was_held = bots.hold
            involved = bots.playing or self._bot_up()
            bots.hold = True                # no bot turn starts while the game changes
            if bots.playing and self._take_back_bot_turn() and undo:
                result = True
            else:
                result = action(game)
            bots.hold = was_held or involved or self._bot_up()
            self._on_change()
            return result

    def _take_back_bot_turn(self):
        """Take back the darts of the turn a bot is throwing. True when there were any."""
        game, taken = self.game, False
        for _ in range(3):
            if game.state != "playing" or game.current_player not in self.bots.levels or not game._current_darts:
                break
            if not game.undo():
                break
            taken = True
        return taken

    def _poll_bots(self):
        """A bot may be up now: the darts were pulled, which does not always change what is shown."""
        if self.bots:
            self.bots.poll()

    def stop(self):
        with self._lock:
            game, self.game = self.game, None
            if self.bots:
                self.bots.clear()
        self._clear_saved()
        self._discard_unfinished(game)
        client = self.mqtt_pub.client
        client.publish(self._topic("active"), "false", retain=True)
        client.publish(self._topic("state"), "", retain=True)
        for i in range(1, 4):
            client.publish(self._topic(f"current/dart{i}"), "", retain=True)
            client.publish(self._topic(f"last_turn/dart{i}"), "", retain=True)
        client.publish(self._topic("current/total"), "", retain=True)
        client.publish(self._topic("last_turn/total"), "", retain=True)
        if self._on_change:
            self._on_change()
        log.info("Game stopped")

    def _command_start(self, cmd):
        """Start a game from an MQTT `start` command."""
        raise NotImplementedError

    def _handle_command(self, payload):
        try:
            cmd = json.loads(payload)
        except Exception:
            return
        if not isinstance(cmd, dict):
            return
        names.normalize_command(cmd)
        action = cmd.get("action", "")
        if action == "start":
            try:
                self._command_start(cmd)
            except (TypeError, ValueError) as e:
                log.warning("Start command refused: %s", e)
        elif action == "stop":
            self.stop()
        elif action == "correct_turn":
            total = int(cmd.get("total", 0))
            self._correct(lambda game: game.correct_turn(total))
        elif action == "undo":
            self.undo()
        elif action == "add_player":
            name = cmd.get("name", "").strip()
            if name:
                kp.add(name, self.stats_db)
                self._publish_known_players()
        elif action == "remove_player":
            # Hiding, since there is no separate roster to remove someone from.
            name = cmd.get("name", "").strip()
            if name and self.stats_db:
                self.stats_db.upsert_player(name, hidden=True)
                self._publish_known_players()

    def _publish_known_players(self):
        self.mqtt_pub.client.publish(
            self._topic("known_players"),
            json.dumps(kp.load(self.stats_db), ensure_ascii=False), retain=True)
