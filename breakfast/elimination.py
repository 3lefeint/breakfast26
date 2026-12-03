import hashlib
import json
import logging
import threading

from .bot import X01_SCATTER_MM, StatsWithoutBots, aim_elimination, darts_elimination, stage_for_level
from .achievements import open_elimination_turn
from .scenes import SceneEngine
from .turn_game import TurnGame, TurnGameController, dart_positions, parse_field, throw_fields

log = logging.getLogger(__name__)

# Give the browser time to go to the TV view and reconnect its WebSocket with
# role=audio before the opening calls fire — a fresh game (the frontend's
# elimStart()/startRematch() redirect) POSTs, then immediately navigates,
# so the old page's audio-role connection is already gone and the new one
# hasn't registered yet by the time this would otherwise fire synchronously.
# Sound instructions are a live, ephemeral broadcast (unlike state, which
# new connections get a fresh payload on connect), so anything sent into that
# gap is lost for good rather than merely delayed.
_START_ANNOUNCE_AUDIO_DELAY_S = 0.5


class EliminationGame(TurnGame):
    MODE = "Elimination"
    TOPIC = "elimination"

    def __init__(self, players, lives_count, client, base_topic, audio=None, on_change=None,
                 stats_db=None, match_id=None, online=None, local_players=None):
        # Elimination has no externally-supplied match id like X01's Autodarts
        # event id, so the base mints its own to give stats.db a matches/turns key
        # (an online match gets the one the relay assigned).
        super().__init__(client, base_topic, audio=audio, on_change=on_change,
                         stats_db=stats_db, match_id=match_id)
        self.lives_max = lives_count
        self.order = list(players)
        self.lives = {p: lives_count for p in players}
        self.active = list(players)
        self.current_idx = 0
        self.target = 0
        self.freipass = True  # first player only needs > 0
        self.winner = None
        self.elimination_order = []  # names in the order they were eliminated
        self._last_turn_throws = []  # the darts of the last finished turn, for correct_last_dart()
        self._last_turn_player = None
        self._silent = False         # replaying a corrected turn: no calls, no events
        self.bot_players = set()     # the players the computer plays: an undo takes a whole turn of theirs back
        # Online play (see online.py): `online` sends this site's darts, turns and
        # state hashes to the relay, `local_players` are the players whose turns
        # are thrown at this site's board; None means every player is local.
        self.online = online
        self.show_remote_darts = None      # set by the controller: shows the darts of a remote player on the board
        self._sending_correction = False   # the turn being played again is a correction: it goes to the relay as such
        self.local_players = set(local_players) if local_players is not None else None
        self.turn_seq = 0          # finished turns of this match, local and remote
        self._remote = False       # True while a remote turn is being replayed
        self._outcome_published = False
        self._preview_fired = False
        self.scenes = None         # the SceneEngine, set by the controller
        if self.stats_db:
            self.stats_db.open_match(self.match_id, self.MODE, lives_count)
        log.info("Game started: %s, %d lives", players, lives_count)

    def announce_start(self, calls=True):
        """Publish the initial state and play the opening calls (not for a game that goes on after a restart).

        Must only be called once this game is already assigned to
        `EliminationController.game` — `_publish_state()` triggers
        `on_change` (the WS push), and `_build_payload()` reads
        `_elim_ctrl.game` to build the `elimination` snapshot. Firing it
        from `__init__` would push before the caller had a chance to
        assign `self.game`, so the browser's first update would still see
        no active game.
        """
        self._publish_state()
        self._publish_turn(reset=True)
        self._publish_last_turn([])
        if self.audio and calls:
            threading.Timer(_START_ANNOUNCE_AUDIO_DELAY_S, self._play_start_calls).start()

    def _scene(self, event, player, **facts):
        """Tell the scenes about a moment of the game: its calls are the default scenes of the event (see
        scenes_default.py). A replayed turn (a correction) makes none."""
        if self._silent:
            return
        if self.scenes is None:
            self.scenes = SceneEngine(None, audio=self.audio)
        self.scenes.fire(event, {"player": player, **facts})

    def _play_start_calls(self):
        with self._audio_batch():
            self._scene("elim.match_start", self.current_player)

    @property
    def current_player(self):
        if not self.active or self.current_idx >= len(self.active):
            return None
        return self.active[self.current_idx]

    def snapshot(self) -> dict:
        cp = self.current_player
        last_darts = [self.value_of(t) for t in self._last_throws] if self._last_throws else []
        rotated = self.active[self.current_idx:] + self.active[:self.current_idx] \
            if self.active else []
        return {
            "active": self.state == "playing",
            "state": self.state,
            "match_id": self.match_id,
            "winner": self.winner,
            "current_player": cp,
            "target": self.target,
            "freipass": self.freipass,
            "lives_max": self.lives_max,
            "current_darts": list(self._current_darts),
            # The fields hit in this turn (T20, 25, None for a miss), as the TV view shows them.
            "current_fields": [self.board_dart(t)["field"] for t in self._last_throws[:len(self._current_darts)]],
            "last_darts": last_darts,
            "elimination_order": list(self.elimination_order),
            "last_turn": {"player": self._last_turn_player,
                          "darts": [self.board_dart(t) for t in self._last_turn_throws]}
            if self._last_turn_throws else None,
            "players": [
                {
                    "name": p,
                    "lives": self.lives[p],
                    "active": p in self.active,
                    "current": p == cp,
                }
                for p in self.order
            ],
            # Still-active players only, rotated so the current player is
            # first — the turn queue as seen on the TV Elimination view.
            "turn_order": [
                {"name": p, "lives": self.lives[p], "current": p == cp}
                for p in rotated
            ],
            # The players who are out, first out first: the TV view lists them below a divider.
            "eliminated": [
                {"name": p, "lives": self.lives[p]}
                for p in self.elimination_order if p not in self.active
            ],
        }

    def _dart_seen(self, count, is_new_dart, is_correction):
        if self.online and not self._remote:
            self.online.send_dart(self.turn_seq + 1, self.current_player, self._last_throws)
        if is_new_dart and not self._remote:
            # A comment on a missed dart, any dart
            latest = self._current_darts[count - 1] if count <= len(self._current_darts) else 0
            if latest == 0:
                self._scene("elim.dart_missed", self.current_player)
        if count == 3 and is_new_dart:
            self._publish_turn_preview()

    def _publish_turn_preview(self):
        """Fire life_lost/eliminated events + audio immediately after the 3rd dart lands.

        Gives immediate visual and audio feedback without waiting for darts to be pulled.
        _apply_turn() skips re-firing these events via _outcome_published.
        _end_turn() skips re-announcing the score itself via _preview_fired.

        If this turn ends the match, the match is finished right here —
        see _finish_match()'s docstring for why _end_turn()/_apply_turn()
        never re-process this turn once darts are eventually pulled.
        """
        score = sum(self._current_darts)
        player = self.current_player
        passes = score > (0 if self.freipass else self.target)
        self._preview_fired = True

        with self._audio_batch():
            if passes:
                self._scene("elim.passed", player, score=score, target=self.target, margin=score - 2 * self.target,
                            preview=1)
            else:
                future_lives = self.lives[player] - 1
                event = "eliminated" if future_lives == 0 else "life_lost"
                is_match_over = future_lives == 0 and len(self.active) == 2
                gap = self.target - score
                self._scene(f"elim.{event}", player, score=score, lives=future_lives, close=int(1 <= gap <= 10),
                            preview=1, last=int(is_match_over))
                self._publish_event(event, player, score)
                if is_match_over:
                    self._record_turn(player, score, len(self._last_throws))
                    self._turn_snapshot = self._snapshot_state(player)
                    self._push_history(self._turn_snapshot, turn_recorded=self.stats_db is not None)
                    self._last_turn_throws = list(self._last_throws)
                    self._last_turn_player = player
                    self.lives[player] = future_lives
                    eliminated_before = len(self.elimination_order)
                    self._finish_match(player, score)
                    self._after_turn(player, list(self._last_throws), eliminated_before)
                    return
                self._outcome_published = True

    def _finish_match(self, player, score):
        """Complete the match — *player* just spent their last life and
        only one active player remains. Shared by the normal 3-dart
        preview path (timing fix: the match ends the instant the
        dart is read, before darts are even pulled — on_board_state()'s
        `state != "playing"` guard means _end_turn() is simply never
        invoked again for this turn once state flips to "finished" here)
        and the rare <3-dart fallback in _apply_turn()."""
        self.active.pop(self.current_idx)
        self.elimination_order.append(player)
        self.winner = self.active[0]
        self.state = "finished"
        self.current_idx = 0
        self._record_result()
        # The winner's name comes before matchshot (the default scene). In its own batch, re-entrant with
        # _publish_turn_preview()'s already-open one on the normal instant-finish path, so both merge into a single
        # wire message and the files are fetched in parallel rather than serially.
        with self._audio_batch():
            self._scene("elim.match_won", self.winner, score=score)
        if not self._silent:
            self._publish_event("game_won", self.winner, score)
        self._outcome_published = False
        self._preview_fired = False
        self._publish_state()
        self._publish_turn(reset=True)
        log.info("Winner: %s", self.winner)

    def _record_result(self):
        """Store who won and how everybody placed, once the match is over."""
        if not self.stats_db:
            return
        placements = []
        if self.winner:
            placements.append((self._stored(self.winner), 1, self.lives[self.winner]))
        placements += [
            (self._stored(name), i + 2 if self.winner else i + 1, None)
            for i, name in enumerate(reversed(self.elimination_order))
        ]
        self.stats_db.record_elimination_result(self.match_id, placements)
        self.stats_db.set_winner(self.match_id, self._stored(self.winner) if self.winner else None)
        self.stats_db.close_match(self.match_id)

    def _snapshot_state(self, player):
        """The game state as of right now, before this turn's outcome gets
        applied — shared by `correct_turn()`'s single-level correction and
        `undo()`'s multi-level history."""
        return {
            "player": player,
            "target": self.target,
            "freipass": self.freipass,
            "lives": dict(self.lives),
            "active": list(self.active),
            "current_idx": self.current_idx,
            "state": self.state,
            "winner": self.winner,
            "elimination_order": list(self.elimination_order),
            "darts": list(self._current_darts),
            "throws": list(self._last_throws),
        }

    def _end_turn(self):
        player = self.current_player
        score = sum(self.value_of(t) for t in self._last_throws)
        throws = list(self._last_throws)
        eliminated_before = len(self.elimination_order)
        self._turn_snapshot = self._snapshot_state(player)
        self._push_history(self._turn_snapshot, turn_recorded=self.stats_db is not None)
        self._last_turn_throws = list(throws)
        self._last_turn_player = player
        self._publish_last_turn(self._current_darts)
        self._record_turn(player, score, len(self._last_throws))
        # Clear the in-progress darts now that the turn is over, so the next
        # _apply_turn()'s state push shows an empty turn instead of leaving
        # this turn's values on screen until the next player's first dart
        # lands (_last_throws is kept — snapshot()'s last_darts/correction
        # flow still needs it).
        self._current_darts = []
        self._dart_overrides = {}
        if not self._preview_fired:
            self._scene("elim.turn_counted", player, score=score)      # fewer than 3 darts: the score is called now
        self._apply_turn(player, score)
        self._after_turn(player, throws, eliminated_before)

    def _after_turn(self, player, throws, eliminated_before):
        """A turn is done and applied. Online: a turn thrown here goes to the relay as
        the authoritative record, and either way the relay learns this site's state hash."""
        self.turn_seq += 1
        if not self.online:
            return
        if not self._remote:
            finished = self.state == "finished"
            send = self.online.send_corrected if self._sending_correction else self.online.send_turn
            send(self.turn_seq, player, throws,
                 next_player=None if finished else self.current_player,
                 eliminated=list(self.elimination_order[eliminated_before:]),
                 winner=self.winner if finished else None)
        self.online.send_ack(self.turn_seq, self.state_hash())

    def state_hash(self):
        """A short digest of everything that decides how the match goes on, equal on all
        sites that applied the same turns."""
        state = {
            "seq": self.turn_seq, "lives": self.lives, "active": self.active,
            "current": self.current_player, "target": self.target, "freipass": self.freipass,
            "state": self.state, "winner": self.winner, "eliminated": self.elimination_order,
        }
        return hashlib.sha256(json.dumps(state, sort_keys=True).encode()).hexdigest()[:16]

    def is_local(self, player):
        return self.local_players is None or player in self.local_players

    def _stored(self, player):
        """The name a player is stored under in the statistics: a player at another site is a guest here, stored as
        `name@site` (see StatsDB.guest_name), so that he never counts as, or merges with, a local player."""
        if self.is_local(player) or not self.stats_db:
            return player
        owners = ((getattr(self.online, "match", None) or {}).get("owners")) or {}
        return self.stats_db.guest_name(player, owners.get(player))

    # ── online: what comes in from the relay ─────────────────────────────────────

    def remote_dart(self, player, throws):
        """The darts of a remote player's turn in progress, shown like local ones."""
        if self.state != "playing" or player != self.current_player:
            return
        if not throws:
            if self._current_darts:         # the darts of the turn were taken back
                self._last_throws, self._current_darts, self._dart_overrides = [], [], {}
                self._prev_count, self._hidden = 0, set()
                self._outcome_published = self._preview_fired = False
                self._publish_turn()
                self._changed()
                self._show_remote_darts([])
            return
        self._replay(throws)
        self._show_remote_darts(throws)

    def remote_turn(self, player, throws):
        """A remote player's finished turn: replay it through the same code a local turn
        runs through, so scores, calls, stats and the next player come out identical."""
        if self.state != "playing":
            return
        if player != self.current_player:
            log.warning("Remote turn of %s while %s is up", player, self.current_player)
            return
        self._replay(throws, pull=True)
        self._show_remote_darts([])         # the turn is over: the darts leave the board

    def _show_remote_darts(self, throws):
        """Show the darts of a player at another site on the board display, which only the local board feeds."""
        if self.show_remote_darts:
            try:
                self.show_remote_darts(throws)
            except Exception:
                log.exception("Showing the remote darts failed")

    def _replay(self, throws, pull=False):
        self._remote = True
        try:
            if throws:
                self.on_board_state(len(throws), list(throws))
            if pull:
                self.on_board_state(0, [])
        finally:
            self._remote = False

    def drop_players(self, names, next_player):
        """The host chose to play on without a site: its players are out, in this order."""
        if self.state != "playing":
            return
        was_current = self.current_player in names
        for name in names:
            if name in self.active:
                self.active.remove(name)
                self.lives[name] = 0
                self.elimination_order.append(name)
        self._current_darts = []
        self._last_throws = []
        self._dart_overrides = {}
        self._prev_count = 0
        if len(self.active) <= 1:
            self.winner = self.active[0] if self.active else None
            self.state = "finished"
            self.current_idx = 0
            self._record_result()
        else:
            self.current_idx = self.active.index(next_player) if next_player in self.active else 0
            if was_current:
                self.freipass = True
        self._publish_state()
        self._publish_turn(reset=True)
        log.info("Dropped players %s, up next: %s", names, self.current_player)

    def apply_placements(self, placements):
        """The relay's result is the one every site stores."""
        if self.stats_db and placements:
            self.stats_db.replace_elimination_results(self.match_id, [
                (self._stored(x["player"]), x["placement"], self.lives.get(x["player"]) if x["placement"] == 1 else None)
                for x in placements])

    def _open_turn_changed(self):
        """With the third dart the turn is complete, though it is stored only when the darts are pulled: the
        achievements look at it now."""
        if not self.stats_db or self.state != "playing" or self._remote or len(self._last_throws) < 3:
            return
        player = self.current_player
        score = sum(self.value_of(t) for t in self._last_throws)
        self.stats_db.open_turn(self.match_id, open_elimination_turn(
            self._stored(player), throw_fields(self._last_throws), score, 0 if self.freipass else self.target,
            self.freipass, self.lives[player]), True)

    def _record_turn(self, player, score, darts_count):
        """Write a finished turn to the stats DB together with what it had to
        beat. Must run before _apply_turn() moves the target on."""
        if not self.stats_db:
            return
        to_beat = 0 if self.freipass else self.target
        self.stats_db.insert_elimination_turn(
            self.match_id, self._stored(player), darts_count, score=score, target=to_beat,
            freipass=self.freipass, passed=score > to_beat, lives_before=self.lives[player],
            positions=dart_positions(self._last_throws))

    def _apply_turn(self, player, score, silent=False):
        silent = silent or self._silent
        passes = score > (0 if self.freipass else self.target)
        to_beat = self.target
        self.target = score
        self.freipass = False

        with self._audio_batch():
            if not self._preview_fired and not silent:
                # Fewer than three darts were read: the moment is told now, not right after the third dart.
                if passes:
                    self._scene("elim.passed", player, score=score, target=to_beat, margin=score - 2 * to_beat, preview=0)
                else:
                    is_last = self.lives[player] == 1 and len(self.active) == 2
                    self._scene("elim.eliminated" if self.lives[player] == 1 else "elim.life_lost", player, score=score,
                                lives=self.lives[player] - 1, close=0, preview=0, last=int(is_last))
            if passes:
                if not silent:
                    self._publish_event("turn_pass", player, score)
                self._advance()
            else:
                self.lives[player] -= 1
                if self.lives[player] == 0:
                    # Checked before popping, mirroring _publish_turn_preview()'s
                    # is_match_over check — _finish_match() does the pop itself.
                    is_match_over = len(self.active) == 2
                    if not self._outcome_published and not silent:
                        self._publish_event("eliminated", player, score)
                    if is_match_over:
                        # Rare fallback only — the normal path already
                        # finished the match from the preview, before darts
                        # were even pulled (on_board_state()'s
                        # `state != "playing"` guard means this branch is
                        # unreachable then). This only runs when the preview
                        # itself never fired (<3 darts detected).
                        self._finish_match(player, score)
                        return
                    self.active.pop(self.current_idx)
                    self.elimination_order.append(player)
                    if self.current_idx >= len(self.active):
                        self.current_idx = 0
                    self.freipass = True
                else:
                    if not self._outcome_published and not silent:
                        self._publish_event("life_lost", player, score)
                    self._advance()

            self._outcome_published = False
            self._preview_fired = False
            self._publish_state()
            self._publish_turn(reset=True)
            if not silent and self.state == "playing":
                # Freipass replaces the target entirely, any score > 0 passes; otherwise the score that passes is
                # target + 1: the target itself is not enough.
                self._scene("elim.turn_start", self.current_player, target=self.target, next=self.target + 1,
                            lives=self.lives.get(self.current_player, 0), freipass=int(self.freipass))

    def _may_correct_online(self):
        """An online match lets the site that threw the last turn correct it, while the match is played or after it
        ended normally."""
        if self.turn_seq < 1 or not self._last_turn_player:
            log.warning("No turn to correct")
            return False
        if not self.is_local(self._last_turn_player):
            log.warning("The last turn was thrown at another site, it is corrected there")
            return False
        if not self.online.can_correct():
            log.warning("The match cannot be corrected now")
            return False
        return True

    def correct_turn(self, new_total):
        if self.online and not self._may_correct_online():
            return
        snap = self._turn_snapshot
        if not snap:
            log.warning("No turn to correct")
            return
        self._apply_total_correction(snap, new_total)
        if self.online:
            finished = self.state == "finished"
            self.online.send_corrected(
                self.turn_seq, snap["player"], list(self._last_turn_throws),
                next_player=None if finished else self.current_player,
                eliminated=list(self.elimination_order[len(snap["elimination_order"]):]),
                winner=self.winner if finished else None, total=new_total)
            self.online.send_ack(self.turn_seq, self.state_hash())

    def _apply_total_correction(self, snap, new_total):
        """Play the last turn again with another total, from the state before it."""
        self.lives = dict(snap["lives"])
        self.active = list(snap["active"])
        self.current_idx = snap["current_idx"]
        self.target = snap["target"]
        self.freipass = snap["freipass"]
        self.state = snap["state"]
        self.winner = snap["winner"]
        self.elimination_order = list(snap["elimination_order"])
        if self.stats_db:
            self.stats_db.correct_last_elimination_turn(
                self.match_id, self._stored(snap["player"]), new_total,
                new_total > (0 if self.freipass else self.target))
        self._apply_turn(snap["player"], new_total, silent=True)
        log.info("Turn corrected: total=%d", new_total)

    def correct_online(self, throws, total=None):
        """The last turn was corrected at the site that threw it: replace it here too, from the corrected darts or the
        corrected total, and tell the relay the state hash."""
        if not self.online or self.turn_seq < 1:
            return False
        if total is not None:
            snap = self._turn_snapshot
            if not snap:
                return False
            self._apply_total_correction(snap, total)
            self.online.send_ack(self.turn_seq, self.state_hash())
            return True
        if not self._history:
            return False
        self._replace_last_turn(list(throws), remote=True)      # the turn that is done sends the ack
        return True

    def undo(self) -> bool:
        """Walk back the most recently completed turn, see TurnGame.undo(). In an online match the relay decides:
        the request goes to it (OnlineSession.undo) and every site walks back with undo_online()."""
        if self.online:
            log.warning("In an online match the undo goes through the relay")
            return False
        return self._undo()

    def _undo(self, whole_turn=False):
        """Take the last dart of the turn in progress back, or the last turn when there is none (or `whole_turn`: the
        relay took it back) and go on with it without its last dart."""
        if not whole_turn and self.state == "playing" and self._current_darts:
            return self._undo_open_dart()
        throws = list(self._history[-1].get("throws") or []) if self._history else []
        undone = super().undo()
        if undone:
            self._last_turn_throws = []
            self._last_turn_player = None
            if throws and self.current_player not in self.bot_players \
                    and (not self.online or self.is_local(self.current_player)):
                self._remember_taken_back(throws)
                self._reopen_turn(throws[:-1])
                self._publish_turn()
                self._changed()
                self._open_turn_changed()
        return undone

    def _undo_open_dart(self):
        undone = super()._undo_open_dart()
        if undone:
            # The outcome that the third dart announced is gone, the next third dart announces it again.
            self._outcome_published = self._preview_fired = False
            if self.stats_db:
                self.stats_db.open_turn_taken_back(self.match_id)
        return undone

    def undo_online(self) -> bool:
        """The relay took the last turn back: walk back as a local undo does, on every site, and tell the relay the
        state hash, so that a site that does not follow shows."""
        if not self.online or self.turn_seq < 1:
            return False
        undone = self._undo(whole_turn=True)
        if undone:
            self.turn_seq -= 1
            if self.turn_seq >= 1:
                self.online.send_ack(self.turn_seq, self.state_hash())
            if self._last_throws and self._current_darts:
                self.online.send_dart(self.turn_seq + 1, self.current_player, self._last_throws)
        return undone

    def online_local_undo(self):
        """An online undo that stays at this site: a dart of the turn in progress, which is no turn yet."""
        if self.online and self.state == "playing" and self._current_darts and self.is_local(self.current_player):
            undone = self._undo()
            if undone:
                self.online.send_dart(self.turn_seq + 1, self.current_player, self._last_throws[:len(self._current_darts)])
            return undone
        return False

    def correct_last_dart(self, dart_index, field, point=None):
        """Correct one dart of the last finished turn, also after it ended the match: the game goes
        back to before that turn and plays it again with the corrected dart. Returns False when there
        is no such turn."""
        if self.online and not self._may_correct_online():
            return False
        if not self._history or not self._last_turn_throws or dart_index not in (0, 1, 2):
            log.warning("No turn to correct")
            return False
        if self.state == "playing" and self._current_darts:
            log.warning("The next turn has begun, the last one can no longer be corrected")
            return False
        throws = list(self._last_turn_throws)
        while len(throws) <= dart_index:
            throws.append({"segment": {"number": 0, "multiplier": 0}})
        throws[dart_index] = parse_field(field, point)
        self._replace_last_turn(throws)
        log.info("Last turn corrected: dart %d is %s", dart_index + 1, field)
        return True

    def _replace_last_turn(self, throws, remote=False):
        """Go back to before the last turn and play it again with these darts. Online it replaces the turn at the relay
        (`remote`: a correction made at another site, that is only applied here)."""
        snap = self._history.pop()
        was_finished = self.state == "finished"
        if self.stats_db:
            self._forget_stored_turn(snap, was_finished)
        self._restore(snap)
        self._last_throws = throws
        self._current_darts = [self.value_of(t) for t in throws]
        self._dart_overrides = {}
        # The darts may still be on the board: leave them alone until they are pulled.
        self._prev_count = 0
        self._await_pull = self._board_count > 0
        self._silent = True
        if self.online:
            self.turn_seq -= 1                  # the turn is replaced, it does not count twice
            self._remote, self._sending_correction = remote, not remote
        try:
            self._end_turn()
        finally:
            self._silent = False
            self._remote = self._sending_correction = False

    def _restore(self, snap):
        self.lives = dict(snap["lives"])
        self.active = list(snap["active"])
        self.current_idx = snap["current_idx"]
        self.target = snap["target"]
        self.freipass = snap["freipass"]
        self.state = snap["state"]
        self.winner = snap["winner"]
        self.elimination_order = list(snap["elimination_order"])
        self._outcome_published = False
        self._preview_fired = False

    def _forget_stored_turn(self, snap, was_finished):
        if was_finished:
            self.stats_db.delete_elimination_results(self.match_id)
            self.stats_db.set_winner(self.match_id, None)
            self.stats_db.reopen_match(self.match_id)
        if snap["turn_recorded"]:
            self.stats_db.delete_last_elimination_turn(self.match_id, self._stored(snap["player"]))

    def correct_current_dart(self, dart_index, field, point=None):
        if self.online and not self.is_local(self.current_player):
            return      # a remote player's darts are corrected at their own site
        super().correct_current_dart(dart_index, field, point)
        if self.online and not self._remote and self._last_throws:
            # a dart set or corrected by hand goes to the other sites as it changes, like those of the board (_dart_seen)
            self.online.send_dart(self.turn_seq + 1, self.current_player, self._last_throws)

    def next_turn(self):
        if self.online and not self.is_local(self.current_player):
            return False    # a remote player's turn is ended at their own site
        return super().next_turn()

    def _advance(self):
        self.current_idx = (self.current_idx + 1) % len(self.active)

    def _publish_event(self, event_type, player, score):
        payload = json.dumps({
            "type": event_type,
            "player": player,
            "score": score,
            "lives": self.lives.get(player, 0),
        })
        self.client.publish(
            f"{self.base_topic}/elimination/events/{event_type}", payload, retain=False
        )
        log.info("%s: %s score=%d", event_type, player, score)

    def _publish_state(self):
        cp = self.current_player
        state = {
            "state": self.state,
            "winner": self.winner,
            "current_player": cp,
            "target": self.target,
            "freipass": self.freipass,
            "lives_max": self.lives_max,
            "order": self.order,
            "active": self.active,
            "players": {
                p: {
                    "lives": self.lives[p],
                    "active": p in self.active,
                    "number": self.order.index(p) + 1,
                }
                for p in self.order
            },
        }
        b = f"{self.base_topic}/elimination"
        self.client.publish(
            f"{b}/state", json.dumps(state, ensure_ascii=False), retain=True
        )
        playing = self.state == "playing"
        self.client.publish(f"{b}/active", "true" if playing else "false", retain=True)
        self.client.publish(
            f"{b}/current_number",
            str(self.order.index(cp) + 1) if cp else "0",
            retain=True,
        )
        self.client.publish(
            f"{b}/current_lives", str(self.lives.get(cp, 0) if cp else 0), retain=True
        )
        self.client.publish(f"{b}/lives_max", str(self.lives_max), retain=True)
        self.client.publish(f"{b}/target", str(self.target), retain=True)
        self.client.publish(
            f"{b}/freipass", "true" if self.freipass else "false", retain=True
        )
        if self._on_change:
            self._on_change()

class EliminationController(TurnGameController):
    TOPIC = "elimination"

    RESUME_MODE = "Elimination"

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.scenes = None                 # the SceneEngine, set after construction
        self._init_bots(aim_elimination, darts_elimination, scatter=X01_SCATTER_MM)
        self.on_remote_darts = None        # called with the darts of the remote player's turn in progress, [] when it ends

    def remote_turn_active(self):
        """True while a player at another site of an online match is up: the local board shows nothing of his turn."""
        game = self.game
        return bool(game and game.online and game.state == "playing" and not game.is_local(game.current_player))

    def _dump(self, game):
        """The turn in progress is not kept. An online match cannot be resumed."""
        if game.online or game.state != "playing":
            return None
        state = game._snapshot_state(game.current_player)
        del state["darts"], state["throws"]
        return {"players": list(game.order), "lives": game.lives_max, "match_id": game.match_id,
                "bots": dict(self.bots.levels), "state": state}

    def resume(self, saved):
        """Play on a match that `_dump()` saved. Nothing is announced."""
        bots = {name: stage_for_level(level) for name, level in (saved.get("bots") or {}).items()}
        with self._lock:
            self.bots.set_bots(bots)
            game = EliminationGame(
                saved["players"], saved["lives"], self.mqtt_pub.client, self.base_topic,
                audio=self.audio, on_change=self._on_change, match_id=saved["match_id"],
                stats_db=StatsWithoutBots(self.stats_db, bots) if bots and self.stats_db else self.stats_db)
            game.scenes = self.scenes
            game.bot_players = set(bots)
            game._restore(saved["state"])
            self.game = game
        game.announce_start(calls=False)
        return game

    def on_board_state(self, count, throws):
        with self._lock:
            game = self.game
            if not game or self._bot_is_playing():
                return
            if game.online and game.state == "playing" and (
                    not game.is_local(game.current_player) or not game.online.can_play()):
                return      # online: only the board of the site whose player is up counts
        super().on_board_state(count, throws)

    def start_online(self, order, lives, match_id, local_players, online):
        """The host started an online match: every player in `order` plays, the ones in
        `local_players` at this site's board."""
        with self._lock:
            self.game = EliminationGame(
                order, lives, self.mqtt_pub.client, self.base_topic,
                audio=self.audio, on_change=self._on_change, stats_db=self.stats_db,
                match_id=match_id, online=online, local_players=local_players,
            )
            self.game.show_remote_darts = lambda throws: self.on_remote_darts and self.on_remote_darts(throws)
            self.game.scenes = self.scenes
            self.game.announce_start()

    def remote_dart(self, player, throws):
        with self._lock:
            if self.game:
                self.game.remote_dart(player, throws)

    def remote_turn(self, player, throws):
        with self._lock:
            if self.game:
                self.game.remote_turn(player, throws)

    def remote_correct(self, player, throws, total=None):
        with self._lock:
            if self.game:
                self.game.correct_online(throws, total)

    def reset_online(self):
        """The match starts again from the relay's log: what this site stored for it, finished or not, goes."""
        with self._lock:
            game = self.game
        if game is not None and self.stats_db:
            self.stats_db.delete_match(game.match_id)
        self.stop()

    def remote_undo(self):
        with self._lock:
            if self.game:
                self.game.undo_online()
                self.game.show_remote_darts and self.game.show_remote_darts([])

    def drop_players(self, names, next_player):
        with self._lock:
            if self.game:
                self.game.drop_players(names, next_player)

    def apply_placements(self, placements):
        with self._lock:
            if self.game:
                self.game.apply_placements(placements)

    def start(self, players: list, lives: int, bots: dict | None = None):
        """*bots*: {name: level} of the players the computer plays; they are among *players*."""
        bots = {p: lv for p, lv in (bots or {}).items() if p in players}
        with self._lock:
            self.bots.set_bots(bots)
            self.game = EliminationGame(
                players, lives, self.mqtt_pub.client, self.base_topic,
                audio=self.audio, on_change=self._on_change,
                stats_db=StatsWithoutBots(self.stats_db, bots) if bots and self.stats_db else self.stats_db,
            )
            self.game.scenes = self.scenes
            self.game.bot_players = set(bots)
        self.game.announce_start()

    def _command_start(self, cmd):
        players = [str(p) for p in cmd.get("players", []) if str(p).strip()]
        lives = max(1, int(cmd.get("lives", 3)))
        if len(players) >= 2:
            self.start(players, lives)
