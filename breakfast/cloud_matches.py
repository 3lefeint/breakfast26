"""The finished matches for the statistics at Breakfast Cloud.

An installation that belongs to an account, or at which somebody linked a player with an account, sends the record of every
match played here (match_record.py), the history too. The server sorts out who gets which match. What was sent is kept in
`cloud_matches.json` next to `config.toml`, so only what is new, corrected or deleted goes out; nothing is queued, a match that
could not be sent is found again in the next round.
"""

import json
import logging
import os
import threading
import time
from pathlib import Path
from urllib.parse import quote

from . import match_record
from .locations import LocationError
from .names import normalize

log = logging.getLogger(__name__)

STORE = "cloud_matches.json"
ROUND = 500                 # matches sent in one round, a long history goes on in the next one
PAUSE_S = 900               # the wait after the server said "too many"
ASK_S = 4                   # the linked players are asked for at most this often while the code to join is shown


class CloudMatches:
    def __init__(self, db, locations, config_path, now=time.time, on_players=None):
        """*on_players*: called after a round added players who joined with their account."""
        self._on_players = on_players
        self._db, self._locations, self._now = db, locations, now
        self.path = Path(config_path).parent / STORE
        self._lock = threading.RLock()
        self._players = None                 # what the server said last: [{name, linked_at, owner}], None while unknown
        self._paired = False                 # whether this installation belongs to an account
        self._error = None
        self._until = 0
        self._join, self._join_until, self._asked = None, 0, 0       # the code to join on show, and when the players were asked for
        self._join_lock = threading.Lock()
        self.more = False                    # the last round left matches that can go on at once

    # ── the file ──────────────────────────────────────────────────────────────

    def _load(self) -> dict:
        """{match id: [revision, game mode]} of what this server has, the revision is negative for one that goes again. Another
        server starts without any."""
        try:
            state = json.loads(self.path.read_text())
        except (OSError, ValueError):
            return {}
        return state.get("sent", {}) if state.get("server") == self._locations.status().get("relay") else {}

    def _save(self, sent: dict):
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps({"server": self._locations.status().get("relay"), "sent": sent}))
        os.replace(tmp, self.path)

    def send_again(self):
        """Players were merged or deleted: the names in the matches changed without a new revision, all are looked at again."""
        with self._lock:
            self._mark_all()

    def _mark_all(self):
        sent = self._load()
        if any(revision > 0 for revision, _ in sent.values()):
            self._save({k: [-abs(revision), mode] for k, (revision, mode) in sent.items()})

    # ── the players ───────────────────────────────────────────────────────────

    def players(self) -> dict:
        """The players that are linked with an account and those that can be. A linked player this installation does not know
        yet (somebody joined under a new name) is added."""
        self._take(self._locations.call("GET", "/account/players"))
        return self.status()

    def _take(self, answer: dict) -> list:
        """Note who is linked. The names that were new here and are players now."""
        self._players, self._paired = answer["players"], bool(answer.get("paired"))
        self._locations.take_name(answer.get("name"))
        known = {*self._db.list_players(), *self._db.hidden_players()}
        new = [p["name"] for p in self._players if p["name"] not in known]
        for name in new:
            self._db.upsert_player(name)
        return new

    def join(self) -> tuple:
        """What the player selection shows: the code with which somebody joins with the own account (renewed when it gets old or when the
        players here changed) and who is linked. Also the names that just joined."""
        with self._join_lock:
            new = []
            if self._now() - self._asked >= ASK_S:
                new = self._take(self._locations.call("GET", "/account/players"))
                self._asked = self._now()
            names = self._names()
            server = self._locations.status().get("relay")
            if not self._join or self._join["for"] != (server, names) or self._now() >= self._join_until:
                code = self._locations.join_code(names)
                self._join, self._join_until = {"for": (server, names), **code}, self._now() + code["renew_in_s"]
            return {"url": self._join["url"], "qr": self._join["qr"], "linked": [p["name"] for p in self._players or []]}, new

    def _names(self) -> list:
        return sorted({*self._db.list_players(), *self._db.hidden_players()})

    def status(self) -> dict:
        linked = {p["name"] for p in self._players or []}
        sent = self._load()
        return {"paired": self._paired, "linked": self._players or [], "players": [n for n in self._db.list_players() if n not in linked],
                "sent": len(sent), "pending": len(self._changes(sent)[0]) if self._players is not None else 0,
                "error": self._error}

    def connect(self, name: str) -> dict:
        """The code with which somebody becomes the player *name*, who is here already: his matches go to the account. Whoever stands at the
        board may show it; ending the link takes the PIN."""
        name, names = normalize(str(name or "")), self._names()
        if name not in names:
            raise LocationError("unknown player")
        return self._locations.join_code(names, name)

    def unlink(self, name: str, pin: str | None) -> dict:
        self._locations.verify_pin(pin)
        self._locations.call("DELETE", f"/account/players/{quote(name, safe='')}")
        return self.players()

    # ── the matches ───────────────────────────────────────────────────────────

    def _changes(self, sent: dict) -> tuple:
        """(the ids of the finished matches the server lacks, the ids it has of matches that are gone)."""
        with self._db.transaction() as c:
            rows = c.execute(f"SELECT match_id, revision, ended_at FROM matches WHERE origin_id IS NULL AND game_mode IN"
                             f" ({', '.join('?' * len(match_record.MODES))}) ORDER BY started_at", match_record.MODES).fetchall()
        here = {r["match_id"] for r in rows}
        new = [r["match_id"] for r in rows if r["ended_at"] is not None and sent.get(r["match_id"], [0])[0] < max(1, r["revision"])]
        return new, [m for m in sent if m not in here]

    def sync(self):
        """One round: ask who is linked, send what is missing. A failure is logged and tried again in the next round."""
        self.more = False
        if not self._locations.status()["registered"] or self._until > self._now():
            return
        with self._lock:
            try:
                answer = self._locations.call("GET", "/account/players")
                if self._take(answer) and self._on_players:
                    self._on_players()
                if answer["upload"]:
                    self._send()
                else:
                    self._mark_all()                # nobody has an account here: the server may drop the matches
                self._error = None
            except LocationError as e:
                if e.status == 429:
                    self._until = self._now() + PAUSE_S
                elif e.status not in (403, 404, 503):          # 404 and 503: a server without statistics
                    log.warning("CloudMatches: the matches are not sent: %s", e)
                    self._error = str(e)
            except Exception as e:               # never reaches the games
                log.exception("CloudMatches: the matches are not sent")
                self._error = str(e)

    def _send(self):
        site = self._locations.status()
        origin = {"id": site["id"], "name": site["name"]}
        sent = self._load()
        new, gone = self._changes(sent)
        done = 0
        try:
            for match_id in new[:ROUND]:
                try:
                    record = match_record.export_record(self._db, match_id, origin)
                except match_record.RecordError as e:              # deleted or reopened meanwhile
                    log.debug("CloudMatches: the match %s is not sent: %s", match_id, e)
                    continue
                self._put(match_id, record)
                sent[match_id] = [record["revision"], record["game_mode"]]
                done += 1
            for match_id in gone:
                revision, mode = sent[match_id]
                self._put(match_id, match_record.deletion_record(match_id, mode, origin, abs(revision) + 1))
                del sent[match_id]
                done += 1
        finally:
            if done:
                self._save(sent)
                log.info("CloudMatches: %d matches sent", done)
        self.more = len(new) > ROUND

    def _put(self, match_id, record):
        try:
            self._locations.call("PUT", f"/account/matches/{match_id}", record)
        except LocationError as e:
            if e.status not in (400, 409, 413):
                raise
            log.warning("CloudMatches: the match %s is not taken: %s", match_id, e)        # another try would not help
