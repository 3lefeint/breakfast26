"""X01 tournaments: single elimination, played with the X01 mode of Breakfast.

The bracket is rounded up to the next power of two. A seat without a player is a bye: the player facing it moves on
without a match. Every tournament has one start score and in/out mode and a number of legs to win per round. After a
match is won the TV shows the winner and how the bracket moves on (`intro`, a few seconds; the scene trigger
`tournament.advanced` fires with it), then its result waits for half a minute (so it can still be undone or corrected), then the next open pairing
starts by itself (unless the automatic start is switched off); the result of the final waits until it is taken over by hand. Any open
pairing can be chosen as the next match instead. A player who is absent gives a walkover: the other one moves on
without a match, and it can be taken back until that player's next match starts.

A tournament can be paused between its matches: it then frees the board for every other game and waits, stored as
`paused`, until it is resumed. Several tournaments can be paused at the same time; only one runs. Bracket and progress
are stored in `stats.db`, so a tournament survives a restart of the backend (a match that was running does not: its
pairing is played again).

`Bracket` is the plain logic (draw, seats, rounds, winners). `TournamentController` plays it: it starts one match at a
time through the X01 controller, learns how the match ended from the callback of the game, and stores the progress.
"""

import logging
import math
import random
import threading
import uuid
from datetime import datetime, timezone

from . import x01_game

log = logging.getLogger(__name__)

MIN_PLAYERS = 2
NEXT_MATCH_DELAY_S = 30         # how long the result of a match waits before the next one starts
INTRO_S = 5                     # the winner overlay and the move in the bracket on the TV; the countdown waits for it


def bracket_size(players):
    """The number of seats: the next power of two."""
    size = 2
    while size < players:
        size *= 2
    return size


def round_count(size):
    return int(math.log2(size))


def draw(players, rng=None):
    """Random seats for the players, byes included. Seats 2k and 2k+1 face each other in the first round. The byes
    are placed in different pairs, so no bye faces a bye."""
    players = list(players)
    n = len(players)
    if n < MIN_PLAYERS:
        raise ValueError(f"a tournament needs at least {MIN_PLAYERS} players")
    rng = rng or random.Random()
    size = bracket_size(n)
    byes = size - n
    seats = [None] * size
    bye_seats = set()
    for pair in rng.sample(range(size // 2), byes):
        bye_seats.add(pair * 2 + rng.randint(0, 1))
    free = [i for i in range(size) if i not in bye_seats]
    shuffled = players[:]
    rng.shuffle(shuffled)
    for seat, name in zip(free, shuffled):
        seats[seat] = name
    return seats


def validate_seats(seats):
    """The players of a list of seats. Raises ValueError when it cannot be played."""
    size = len(seats)
    if size < 2 or size & (size - 1):
        raise ValueError("the seats have to be a power of two")
    names = [s for s in seats if s]
    if len(names) < MIN_PLAYERS:
        raise ValueError(f"a tournament needs at least {MIN_PLAYERS} players")
    if len({n.lower() for n in names}) != len(names):
        raise ValueError("a player can only play once")
    for k in range(0, size, 2):
        if not seats[k] and not seats[k + 1]:
            raise ValueError("a bye cannot face a bye")
    if size != bracket_size(len(names)):
        raise ValueError("the seats have to match the number of players")
    return names


def validate_rules(start, in_mode, out_mode, legs_by_round, rounds, max_rounds=None):
    if not x01_game.MIN_START <= int(start) <= x01_game.MAX_START:
        raise ValueError(f"the start score has to be between {x01_game.MIN_START} and {x01_game.MAX_START}")
    if in_mode not in x01_game.IN_MODES or out_mode not in x01_game.OUT_MODES:
        raise ValueError("in and out mode have to be straight, double or master")
    if len(legs_by_round) != rounds:
        raise ValueError(f"the legs to win are needed for {rounds} rounds")
    if any(not 1 <= int(n) <= x01_game.MAX_LEGS for n in legs_by_round):
        raise ValueError(f"legs to win have to be between 1 and {x01_game.MAX_LEGS}")
    if max_rounds is not None and not 1 <= int(max_rounds) <= x01_game.MAX_ROUNDS:
        raise ValueError(f"max rounds have to be between 1 and {x01_game.MAX_ROUNDS}")


class Bracket:
    """The rounds of a tournament. Round 0 is made from the seats, each later round from the winners of the one
    before. A match is {a, b, winner, bye, walkover, match_id, legs}; a and b are names or None, walkover is the name
    of the player who was absent (None for a match that was played). Matches stored before walkovers existed have no
    walkover key."""

    def __init__(self, seats, legs_by_round, rounds=None):
        validate_seats(seats)
        self.seats = list(seats)
        self.legs_by_round = [int(n) for n in legs_by_round]
        size = len(seats)
        if rounds is None:
            self.rounds = [[self._match() for _ in range(size >> (r + 1))] for r in range(round_count(size))]
            for i, match in enumerate(self.rounds[0]):
                match["a"], match["b"] = seats[2 * i], seats[2 * i + 1]
            for i, match in enumerate(self.rounds[0]):
                if bool(match["a"]) != bool(match["b"]):          # a bye: the other player moves on
                    self._set_winner(0, i, match["a"] or match["b"], bye=True)
        else:
            self.rounds = rounds

    @staticmethod
    def _match():
        return {"a": None, "b": None, "winner": None, "bye": False, "walkover": None, "match_id": None, "legs": None}

    def _set_winner(self, r, i, winner, bye=False, match_id=None, legs=None, walkover=None):
        match = self.rounds[r][i]
        match.update(winner=winner, bye=bye, match_id=match_id, legs=legs, walkover=walkover)
        if r + 1 < len(self.rounds):
            self.rounds[r + 1][i // 2]["a" if i % 2 == 0 else "b"] = winner

    def open_matches(self):
        """(round, index) of every match that can be played now: both players known, no winner yet, in bracket
        order."""
        return [(r, i) for r, matches in enumerate(self.rounds) for i, m in enumerate(matches)
                if m["a"] and m["b"] and not m["winner"]]

    def next_match(self):
        """(round, index) of the first match that can be played. None when there is none (the tournament is
        over)."""
        found = self.open_matches()
        return found[0] if found else None

    def walkover(self, r, i, absent):
        """*absent* does not play the match (r, i): the other player moves on without one."""
        if (r, i) not in self.open_matches():
            raise ValueError("not a match that can be given as a walkover")
        match = self.rounds[r][i]
        if absent not in (match["a"], match["b"]):
            raise ValueError("the absent player is not in that match")
        self._set_winner(r, i, match["b"] if absent == match["a"] else match["a"], walkover=absent)

    def can_undo_walkover(self, r, i):
        """A walkover can be taken back while the next match of the player who moved on has not started."""
        if not 0 <= r < len(self.rounds) or not 0 <= i < len(self.rounds[r]):
            return False
        if not self.rounds[r][i].get("walkover"):
            return False
        if r + 1 == len(self.rounds):
            return True
        nxt = self.rounds[r + 1][i // 2]
        return not nxt["winner"] and not nxt["match_id"]

    def undo_walkover(self, r, i):
        if not self.can_undo_walkover(r, i):
            raise ValueError("the walkover cannot be undone any more")
        self.rounds[r][i].update(winner=None, walkover=None)
        if r + 1 < len(self.rounds):
            self.rounds[r + 1][i // 2]["a" if i % 2 == 0 else "b"] = None

    def record(self, r, i, winner, match_id=None, legs=None):
        match = self.rounds[r][i]
        if winner not in (match["a"], match["b"]) or match["winner"]:
            raise ValueError("not a match to record that winner for")
        self._set_winner(r, i, winner, match_id=match_id, legs=legs)

    @property
    def winner(self):
        return self.rounds[-1][0]["winner"]

    def to_dict(self):
        return {"seats": list(self.seats), "legs_by_round": list(self.legs_by_round),
                "rounds": [[dict(m, legs=dict(m["legs"]) if m["legs"] else None) for m in matches]
                           for matches in self.rounds]}

    @classmethod
    def from_dict(cls, data):
        return cls(data["seats"], data["legs_by_round"], rounds=data["rounds"])


class TournamentController:
    def __init__(self, x01_ctrl, stats_db=None, on_change=None, next_delay=NEXT_MATCH_DELAY_S,
                 timer_factory=threading.Timer, intro=INTRO_S, scenes=None):
        self.x01 = x01_ctrl
        self.stats_db = stats_db
        self._on_change = on_change
        self._next_delay = next_delay
        self._intro = intro
        self.scenes = scenes        # the SceneEngine: `tournament.advanced` when a match is won
        self._timer_factory = timer_factory
        self._timer = None
        self._lock = threading.RLock()
        self.t = None               # {"id", "created_at", "config", "bracket", "status"} of the tournament on screen
        self.phase = None           # None, "idle" (between matches), "match", "pending" (a result waits), "finished"
        self.current = None         # (round, index) of the match in play
        self.pending = None         # {"round", "index", "winner", "legs", "next_in", "intro", "at"}; intro: seconds
                                    # of the winner overlay left, the countdown next_in starts after it; at: when won
        self.paused = []            # the paused tournaments, newest pause first: like `t`, plus "paused_at"
        self._restore()

    # ── state ────────────────────────────────────────────────────────────────

    @property
    def running(self):
        """A tournament is on: it blocks the other games, also between its matches."""
        return self.t is not None and self.t["status"] == "running"

    @staticmethod
    def _entry(row, status):
        data = row["data"]
        return {"id": row["id"], "created_at": row["created_at"], "config": data["config"],
                "bracket": Bracket.from_dict(data["bracket"]), "status": status, "paused_at": data.get("paused_at")}

    def _restore(self):
        if not self.stats_db:
            return
        self.paused = [self._entry(row, "paused") for row in self.stats_db.paused_tournaments()]
        row = self.stats_db.running_tournament()
        if not row:
            return
        self.t = self._entry(row, "running")
        self.phase = "idle"
        log.info("Tournament %s resumed", row["id"])

    def _persist(self, entry=None):
        entry = entry or self.t
        if not (self.stats_db and entry):
            return
        data = {"config": entry["config"], "bracket": entry["bracket"].to_dict(), "winner": entry["bracket"].winner}
        if entry.get("paused_at"):
            data["paused_at"] = entry["paused_at"]
        self.stats_db.save_tournament(entry["id"], entry["status"], data, created_at=entry["created_at"])

    def _changed(self):
        if self._on_change:
            self._on_change()

    @staticmethod
    def _bracket_view(entry):
        """What the screens need of a tournament's bracket: the rounds, the open pairings, the next one, and the
        walkovers that can still be taken back."""
        bracket = entry["bracket"]
        opened = bracket.open_matches()
        nxt = opened[0] if opened else None
        match = bracket.rounds[nxt[0]][nxt[1]] if nxt else None
        return {
            "id": entry["id"],
            "created_at": entry["created_at"],
            "status": entry["status"],
            "config": entry["config"],
            "rounds": bracket.to_dict()["rounds"],
            "open": [{"round": r, "index": i} for r, i in opened],          # the match in play is taken out later
            "undoable": [{"round": r, "index": i} for r, matches in enumerate(bracket.rounds)
                         for i, _ in enumerate(matches) if bracket.can_undo_walkover(r, i)],
            "next": {"round": nxt[0], "index": nxt[1], "a": match["a"], "b": match["b"]} if match else None,
            "winner": bracket.winner,
        }

    def snapshot(self):
        with self._lock:
            paused = [dict(self._bracket_view(p), active=True, phase="paused", current=None, pending=None,
                           paused_at=p.get("paused_at")) for p in self.paused]
            if not self.t:
                return {"active": False, "paused": paused}
            view = self._bracket_view(self.t)
            busy = [self.current] + ([(self.pending["round"], self.pending["index"])] if self.pending else [])
            view["open"] = [m for m in view["open"] if (m["round"], m["index"]) not in busy]
            view.update({
                "active": True,
                "phase": self.phase,
                "current": {"round": self.current[0], "index": self.current[1]} if self.current else None,
                "pending": dict(self.pending) if self.pending else None,
                "paused": paused,
            })
            return view

    # ── playing it ───────────────────────────────────────────────────────────

    def start(self, seats, start=501, in_mode="straight", out_mode="double", legs_by_round=None, bull_off=True,
              max_rounds=None, bots=None, auto_next=True):
        """Start a tournament with these seats (None is a bye). *bull_off*: a bull-off decides who throws first in the
        first leg of every match, else it is drawn. *max_rounds*: after this many rounds without a checkout a bull-off
        decides the leg, None is no limit. *bots*: {name: level} of the seats the computer plays. *auto_next*: the next
        match starts by itself after a result, else only when it is chosen. Raises ValueError for a setup that cannot
        be played."""
        with self._lock:
            if self.running:
                raise ValueError("a tournament is already running")
            names = validate_seats(seats)
            rounds = round_count(len(seats))
            legs_by_round = list(legs_by_round) if legs_by_round is not None else [1] * rounds
            validate_rules(start, in_mode, out_mode, legs_by_round, rounds, max_rounds)
            bracket = Bracket(seats, legs_by_round)
            self.t = {"id": uuid.uuid4().hex, "created_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                      "config": {"start": int(start), "in_mode": in_mode, "out_mode": out_mode,
                                 "legs_by_round": [int(n) for n in legs_by_round], "bull_off": bool(bull_off),
                                 "max_rounds": int(max_rounds) if max_rounds is not None else None,
                                 "players": names, "bots": {p: lv for p, lv in (bots or {}).items() if p in names},
                                 "auto_next": bool(auto_next)},
                      "bracket": bracket, "status": "running"}
            self.phase, self.current, self.pending = "idle", None, None
            self._persist()
        log.info("Tournament started: %d players", len(names))
        self._start_next()
        return self.t["id"]

    def _start_next(self, pick=None):
        """Start the pairing *pick* (round, index), or the next open one; end the tournament when there is none."""
        with self._lock:
            if not self.running:
                return False
            bracket = self.t["bracket"]
            nxt = bracket.next_match()
            if not nxt:
                self._finish()
                return False
            if pick is not None:
                if tuple(pick) not in bracket.open_matches():
                    self._changed()
                    return False
                nxt = tuple(pick)
            r, i = nxt
            match = bracket.rounds[r][i]
            cfg = self.t["config"]
            self.current, self.pending, self.phase = (r, i), None, "match"
        game = self.x01.start([match["a"], match["b"]], start=cfg["start"], in_mode=cfg["in_mode"],
                              out_mode=cfg["out_mode"], legs=cfg["legs_by_round"][r], bull_off=cfg.get("bull_off", True), max_rounds=cfg.get("max_rounds"),
                              tournament_id=self.t["id"], on_end=self._on_match_end, bots=cfg.get("bots"))
        with self._lock:
            match["match_id"] = game.match_id
            self._persist()
        self._changed()
        return True

    def adopt(self, game):
        """The match that was in play when the program ended was resumed: it is the match in play again. A match that
        was already won waits for its result to be taken over."""
        with self._lock:
            if not self.running or game.tournament_id != self.t["id"]:
                return False
            found = next(((r, i) for r, matches in enumerate(self.t["bracket"].rounds)
                          for i, m in enumerate(matches) if m["match_id"] == game.match_id and not m["winner"]), None)
            if not found:
                return False
            self.current, self.pending, self.phase = found, None, "match"
        if game.state == "finished":
            self._on_match_end(game.winner, quiet=True)
        self._changed()
        return True

    def _finish(self):
        self.t["status"] = "finished"
        self.phase, self.current, self.pending = "finished", None, None
        self._persist()
        log.info("Tournament finished, winner %s", self.t["bracket"].winner)

    def _on_match_end(self, winner, quiet=False):
        """The game of the match in play was won (winner), or opened again by an undo (None). *quiet*: a match that was
        won before a restart: no overlay and no scene."""
        advanced = None
        with self._lock:
            if self.phase not in ("match", "pending") or not self.current:
                return
            self._cancel_timer()
            if winner is None:
                self.phase, self.pending = "match", None
            else:
                r, i = self.current
                final = r == len(self.t["bracket"].rounds) - 1
                auto = not final and self.t["config"].get("auto_next", True)
                game = self.x01.game
                intro = 0 if quiet else self._intro
                self.pending = {"round": r, "index": i, "winner": winner,
                                "legs": dict(game.legs_won) if game else None,
                                "next_in": self._next_delay if auto else None, "intro": intro,
                                "at": datetime.now(timezone.utc).isoformat(timespec="milliseconds")}
                self.phase = "pending"
                if intro > 0 or (auto and self._next_delay > 0):
                    self._arm_timer()
                if not quiet:
                    advanced = {"player": winner, "round": r + 1, "final": 1 if final else 0}
        self._changed()
        if advanced and self.scenes:
            self.scenes.fire("tournament.advanced", advanced)

    def _arm_timer(self):
        self._timer = self._timer_factory(1.0, self._tick)
        self._timer.daemon = True
        self._timer.start()

    def _cancel_timer(self):
        if self._timer:
            self._timer.cancel()
            self._timer = None

    def _tick(self):
        with self._lock:
            p = self.pending
            if self.phase != "pending" or not p:
                return
            due = False
            if p.get("intro", 0) > 0:
                p["intro"] -= 1
            elif p["next_in"] is not None:
                p["next_in"] -= 1
                due = p["next_in"] <= 0
            if not due and (p["intro"] > 0 or (p["next_in"] is not None and self._next_delay > 0)):
                self._arm_timer()
        if due:
            self.next()
        else:
            self._changed()

    def _record_pending(self):
        """Record the result that waits. True when it ended the tournament."""
        self._cancel_timer()
        p, bracket = self.pending, self.t["bracket"]
        match = bracket.rounds[p["round"]][p["index"]]
        bracket.record(p["round"], p["index"], p["winner"], match_id=match["match_id"], legs=p["legs"])
        self.pending, self.current = None, None
        if bracket.winner is not None:
            self._finish()
            return True
        self.phase = "idle"
        self._persist()
        return False

    def next(self, pick=None):
        """Go on at once: record a waiting result and start the next match (or end the tournament after the final),
        or start the next match when none is in play (after a restart). *pick* (round, index) chooses the match to
        start instead of the next one in bracket order. False when there is nothing to do or *pick* is not an open
        pairing (a waiting result is recorded all the same)."""
        with self._lock:
            if self.phase == "pending":
                done = self._record_pending()
            elif self.phase == "idle":
                done = False
            else:
                return False
        self.x01.stop()            # the match that was won, for the screens
        started = True
        if not done:
            started = self._start_next(pick)
        self._changed()
        return started or pick is None

    def pause(self):
        """Pause the tournament between its matches: a waiting result is recorded first, then the board is free for
        other games until it is resumed. False while a match is in play or when no tournament runs."""
        with self._lock:
            if not self.running or self.phase not in ("idle", "pending"):
                return False
            if self.phase == "pending" and self._record_pending():
                done = True
            else:
                done = False
                entry = self.t
                entry["status"] = "paused"
                entry["paused_at"] = datetime.now(timezone.utc).isoformat(timespec="seconds")
                self._persist(entry)
                self.paused.insert(0, entry)
                self.t, self.phase, self.current, self.pending = None, None, None, None
        self.x01.stop()
        self._changed()
        if not done:
            log.info("Tournament %s paused", entry["id"])
        return True

    def resume(self, tournament_id):
        """Play on a paused tournament. Raises ValueError while another one runs or for an unknown id."""
        with self._lock:
            if self.running:
                raise ValueError("a tournament is already running")
            entry = next((p for p in self.paused if p["id"] == tournament_id), None)
            if entry is None:
                raise ValueError("no such paused tournament")
            self.paused.remove(entry)
            entry["status"] = "running"
            entry.pop("paused_at", None)
            self.t, self.phase, self.current, self.pending = entry, "idle", None, None
            self._persist()
        log.info("Tournament %s resumed", tournament_id)
        self._changed()
        return True

    def _check_free(self, r, i):
        if not self.running:
            raise ValueError("no tournament is running")
        if self.current == (r, i) or (self.pending and (self.pending["round"], self.pending["index"]) == (r, i)):
            raise ValueError("that match is in play")

    def walkover(self, r, i, absent):
        """*absent* does not come: the other player of the open pairing (r, i) moves on without a match. A
        walkover in the final ends the tournament. Raises ValueError for a match that cannot be given."""
        with self._lock:
            self._check_free(r, i)
            bracket = self.t["bracket"]
            bracket.walkover(r, i, absent)
            if bracket.winner is not None:
                self._finish()
            else:
                self._persist()
        log.info("Tournament walkover: %s absent in round %d match %d", absent, r, i)
        self._changed()

    def undo_walkover(self, r, i):
        """Take a walkover back while the next match of the player who moved on has not started."""
        with self._lock:
            self._check_free(r, i)
            self.t["bracket"].undo_walkover(r, i)
            self._persist()
        self._changed()

    def abort(self, tournament_id=None):
        """End the tournament and mark it as aborted; the played matches and their statistics stay, a match in
        play is discarded. *tournament_id* of a paused tournament aborts that one. False when there is no such
        tournament."""
        with self._lock:
            if tournament_id is not None and not (self.running and self.t["id"] == tournament_id):
                entry = next((p for p in self.paused if p["id"] == tournament_id), None)
                if entry is None:
                    return False
                self.paused.remove(entry)
                entry["status"] = "aborted"
                entry.pop("paused_at", None)
                self._persist(entry)
                self._changed()
                log.info("Paused tournament %s aborted", tournament_id)
                return True
            if not self.running:
                return False
            self._cancel_timer()
            self.t["status"] = "aborted"
            self._persist()
            self.t, self.phase, self.current, self.pending = None, None, None, None
        self.x01.stop()
        self._changed()
        log.info("Tournament aborted")
        return True

    def close(self):
        """Clear a finished tournament from the screens."""
        with self._lock:
            if not self.t or self.t["status"] == "running":
                return False
            self.t, self.phase, self.current, self.pending = None, None, None, None
        self._changed()
        return True
