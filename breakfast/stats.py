"""Statistics: SQLite persistence + in-memory session stats.

Only X01 / Random Checkout turns are tracked (per-dart data requires the
dart1/2/3-thrown events that only X01 emits).
"""

import json
import logging
import re
import sqlite3
import threading
import uuid
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from breakfast import telemetry
from breakfast.names import normalize, normalize_all
from breakfast.dartboard import field_centers
from breakfast.checkout_routes import standard_route as checkout_route
from breakfast.field_training import rating as field_training_rating, scaled_points, standard_darts
from breakfast.target_battle_scoring import SCORING

log = logging.getLogger(__name__)

_SCHEMA = """
CREATE TABLE IF NOT EXISTS matches (
    match_id   TEXT PRIMARY KEY,
    started_at TEXT NOT NULL,
    ended_at   TEXT,
    game_mode  TEXT,
    points_start INTEGER,
    players    TEXT
);
CREATE TABLE IF NOT EXISTS tournaments (
    id         TEXT PRIMARY KEY,
    created_at TEXT NOT NULL,
    ended_at   TEXT,
    status     TEXT NOT NULL,
    data       TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS running_match (
    mode       TEXT PRIMARY KEY,
    data       TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS turns (
    id               INTEGER PRIMARY KEY AUTOINCREMENT,
    match_id         TEXT    NOT NULL,
    player           TEXT    NOT NULL,
    leg              INTEGER NOT NULL DEFAULT 1,
    turn             INTEGER NOT NULL,
    remaining_before INTEGER NOT NULL,
    score            INTEGER NOT NULL DEFAULT 0,
    is_bust          INTEGER NOT NULL DEFAULT 0,
    is_checkout      INTEGER NOT NULL DEFAULT 0,
    darts_count      INTEGER NOT NULL DEFAULT 0,
    dart1     TEXT, dart1_val INTEGER, dart1_rem INTEGER,
    dart2     TEXT, dart2_val INTEGER, dart2_rem INTEGER,
    dart3     TEXT, dart3_val INTEGER, dart3_rem INTEGER,
    created_at TEXT,
    FOREIGN KEY (match_id) REFERENCES matches(match_id)
);
CREATE TABLE IF NOT EXISTS bot_turns (
    id               INTEGER PRIMARY KEY AUTOINCREMENT,
    match_id         TEXT    NOT NULL,
    player           TEXT    NOT NULL,
    leg              INTEGER NOT NULL DEFAULT 1,
    turn             INTEGER NOT NULL,
    remaining_before INTEGER NOT NULL,
    score            INTEGER NOT NULL DEFAULT 0,
    is_bust          INTEGER NOT NULL DEFAULT 0,
    is_checkout      INTEGER NOT NULL DEFAULT 0,
    darts_count      INTEGER NOT NULL DEFAULT 0,
    dart1     TEXT, dart1_val INTEGER, dart1_rem INTEGER,
    dart2     TEXT, dart2_val INTEGER, dart2_rem INTEGER,
    dart3     TEXT, dart3_val INTEGER, dart3_rem INTEGER,
    positions  TEXT,
    created_at TEXT,
    FOREIGN KEY (match_id) REFERENCES matches(match_id)
);
CREATE TABLE IF NOT EXISTS legs (
    id       INTEGER PRIMARY KEY AUTOINCREMENT,
    match_id TEXT NOT NULL,
    leg      INTEGER NOT NULL,
    winner   TEXT
);
CREATE TABLE IF NOT EXISTS players (
    name       TEXT PRIMARY KEY,
    created_at TEXT NOT NULL,
    hidden     INTEGER NOT NULL DEFAULT 0,
    color      TEXT,
    guest      INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS elimination_results (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    match_id   TEXT NOT NULL,
    player     TEXT NOT NULL,
    placement  INTEGER NOT NULL,
    lives_left INTEGER,
    UNIQUE(match_id, player)
);
CREATE TABLE IF NOT EXISTS elimination_turns (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    match_id    TEXT NOT NULL,
    player      TEXT NOT NULL,
    darts_count INTEGER NOT NULL,
    score       INTEGER,
    target      INTEGER,
    freipass    INTEGER,
    passed      INTEGER,
    lives_before INTEGER,
    created_at  TEXT
);
CREATE TABLE IF NOT EXISTS target_battle_turns (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    match_id    TEXT NOT NULL,
    player      TEXT NOT NULL,
    round_no    INTEGER NOT NULL,
    target      INTEGER NOT NULL,
    tiebreak    INTEGER NOT NULL DEFAULT 0,
    darts_count INTEGER NOT NULL,
    score       INTEGER NOT NULL,
    created_at  TEXT
);
CREATE TABLE IF NOT EXISTS target_battle_results (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    match_id   TEXT NOT NULL,
    player     TEXT NOT NULL,
    placement  INTEGER NOT NULL,
    score      INTEGER NOT NULL,
    UNIQUE(match_id, player)
);
CREATE TABLE IF NOT EXISTS target_battle_games (
    match_id      TEXT PRIMARY KEY,
    scoring       TEXT NOT NULL,
    rounds        INTEGER NOT NULL,
    tiebreak      INTEGER NOT NULL DEFAULT 0,
    fixed_targets INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS field_training_games (
    match_id TEXT PRIMARY KEY,
    player   TEXT NOT NULL,
    field    INTEGER NOT NULL,
    darts    INTEGER NOT NULL,
    counts   INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS field_training_turns (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    match_id    TEXT NOT NULL,
    player      TEXT NOT NULL,
    darts_count INTEGER NOT NULL,
    score       INTEGER NOT NULL,
    singles     INTEGER NOT NULL DEFAULT 0,
    doubles     INTEGER NOT NULL DEFAULT 0,
    triples     INTEGER NOT NULL DEFAULT 0,
    created_at  TEXT
);
CREATE TABLE IF NOT EXISTS checkout_training_games (
    match_id   TEXT PRIMARY KEY,
    player     TEXT NOT NULL,
    low        INTEGER NOT NULL,
    high       INTEGER NOT NULL,
    attempts   INTEGER NOT NULL,
    show_route INTEGER NOT NULL DEFAULT 0,
    completed  INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS checkout_training_turns (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    match_id     TEXT NOT NULL,
    player       TEXT NOT NULL,
    attempt_no   INTEGER NOT NULL,
    score        INTEGER NOT NULL,
    success      INTEGER NOT NULL,
    darts_count  INTEGER NOT NULL,
    finish_field TEXT,
    created_at   TEXT
);
CREATE TABLE IF NOT EXISTS black_belt_games (
    match_id  TEXT PRIMARY KEY,
    player    TEXT NOT NULL,
    backwards INTEGER NOT NULL DEFAULT 0,
    belt      INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS black_belt_darts (
    id       INTEGER PRIMARY KEY AUTOINCREMENT,
    match_id TEXT NOT NULL,
    player   TEXT NOT NULL,
    turn_no  INTEGER NOT NULL,
    dart_no  INTEGER NOT NULL,
    step     INTEGER NOT NULL,
    field    INTEGER NOT NULL,
    hit      INTEGER NOT NULL,
    bonus    INTEGER NOT NULL DEFAULT 0,
    restart  INTEGER NOT NULL DEFAULT 0,
    created_at TEXT
);
CREATE TABLE IF NOT EXISTS warm_up_games (
    match_id TEXT PRIMARY KEY,
    player   TEXT NOT NULL,
    kinds    TEXT NOT NULL DEFAULT '',
    complete INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS warm_up_darts (
    id       INTEGER PRIMARY KEY AUTOINCREMENT,
    match_id TEXT NOT NULL,
    player   TEXT NOT NULL,
    turn_no  INTEGER NOT NULL,
    dart_no  INTEGER NOT NULL,
    step     INTEGER NOT NULL,
    hit      INTEGER NOT NULL,
    created_at TEXT
);
CREATE TABLE IF NOT EXISTS killer_games (
    match_id TEXT PRIMARY KEY,
    own_goal INTEGER NOT NULL DEFAULT 0,
    singles  INTEGER NOT NULL DEFAULT 0,
    killer_by   TEXT NOT NULL DEFAULT 'double',
    triple_swap INTEGER NOT NULL DEFAULT 0,
    triple_life INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS killer_turns (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    match_id    TEXT NOT NULL,
    player      TEXT NOT NULL,
    darts_count INTEGER NOT NULL,
    created_at  TEXT
);
CREATE TABLE IF NOT EXISTS killer_events (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    turn_id    INTEGER NOT NULL,
    match_id   TEXT NOT NULL,
    player     TEXT NOT NULL,
    kind       TEXT NOT NULL,
    victim     TEXT,
    dart_no    INTEGER NOT NULL,
    number     INTEGER,
    lives_after INTEGER
);
CREATE TABLE IF NOT EXISTS killer_results (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    match_id   TEXT NOT NULL,
    player     TEXT NOT NULL,
    placement  INTEGER NOT NULL,
    lives_left INTEGER,
    number     INTEGER NOT NULL,
    UNIQUE(match_id, player)
);
CREATE TABLE IF NOT EXISTS match_sides (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    match_id   TEXT NOT NULL,
    player     TEXT NOT NULL,
    side       INTEGER NOT NULL,
    team       INTEGER NOT NULL DEFAULT 0,
    legs_won   INTEGER,
    won        INTEGER,
    UNIQUE(match_id, player)
);
CREATE TABLE IF NOT EXISTS cricket_games (
    match_id   TEXT PRIMARY KEY,
    variant    TEXT NOT NULL,
    legs       INTEGER NOT NULL DEFAULT 1,
    max_rounds INTEGER
);
CREATE TABLE IF NOT EXISTS cricket_turns (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    match_id    TEXT NOT NULL,
    player      TEXT NOT NULL,
    side        INTEGER NOT NULL,
    leg         INTEGER NOT NULL DEFAULT 1,
    darts_count INTEGER NOT NULL DEFAULT 3,
    marks       INTEGER NOT NULL DEFAULT 0,
    points      INTEGER NOT NULL DEFAULT 0,
    dart1 TEXT, dart2 TEXT, dart3 TEXT,
    created_at  TEXT
);
CREATE INDEX IF NOT EXISTS idx_cricket_turns_match ON cricket_turns (match_id);
CREATE INDEX IF NOT EXISTS idx_killer_turns_match  ON killer_turns  (match_id);
CREATE INDEX IF NOT EXISTS idx_field_training_turns_match ON field_training_turns (match_id);
CREATE INDEX IF NOT EXISTS idx_checkout_training_turns_match ON checkout_training_turns (match_id);
CREATE INDEX IF NOT EXISTS idx_black_belt_darts_match ON black_belt_darts (match_id);
CREATE INDEX IF NOT EXISTS idx_warm_up_darts_match ON warm_up_darts (match_id);
CREATE INDEX IF NOT EXISTS idx_killer_events_match ON killer_events (match_id);
CREATE TABLE IF NOT EXISTS dart_positions (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    match_id    TEXT    NOT NULL,
    game_mode   TEXT    NOT NULL,
    player      TEXT    NOT NULL,
    leg         INTEGER NOT NULL DEFAULT 1,
    turn        INTEGER NOT NULL,
    dart_number INTEGER NOT NULL,
    field       TEXT,
    x           REAL    NOT NULL,
    y           REAL    NOT NULL,
    entry       TEXT,
    corrected   INTEGER NOT NULL DEFAULT 0,
    misread     INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS achievements_earned (
    id             INTEGER PRIMARY KEY AUTOINCREMENT,
    player         TEXT    NOT NULL,
    achievement_id TEXT    NOT NULL,
    tier           INTEGER NOT NULL DEFAULT 0,
    earned_at      TEXT    NOT NULL,
    match_id       TEXT,
    UNIQUE(player, achievement_id, tier)
);
CREATE TABLE IF NOT EXISTS achievements_meta (
    key   TEXT PRIMARY KEY,
    value TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS scenes (
    id      INTEGER PRIMARY KEY AUTOINCREMENT,
    name    TEXT    NOT NULL,
    enabled INTEGER NOT NULL DEFAULT 1,
    graph   TEXT    NOT NULL,
    slug    TEXT,
    position INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS player_sounds (
    player TEXT NOT NULL,
    file   TEXT NOT NULL,
    PRIMARY KEY (player, file)
);
CREATE INDEX IF NOT EXISTS idx_turns_player ON turns (player);
CREATE INDEX IF NOT EXISTS idx_dart_positions_player ON dart_positions (player);
CREATE INDEX IF NOT EXISTS idx_dart_positions_match  ON dart_positions (match_id);
CREATE INDEX IF NOT EXISTS idx_turns_match  ON turns (match_id);
CREATE INDEX IF NOT EXISTS idx_legs_match   ON legs  (match_id);
CREATE INDEX IF NOT EXISTS idx_elim_results_match ON elimination_results (match_id);
CREATE INDEX IF NOT EXISTS idx_elim_turns_match   ON elimination_turns   (match_id);
"""


# Which per-turn tables feed a stat for each mode: "all" is both game modes
# together, "x01" and "elimination" are one each.
_TURN_TABLES = {"all": ("turns", "elimination_turns"), "x01": ("turns",), "elimination": ("elimination_turns",)}


# The games that are not X01. Everything else in `matches` is an X01 variant.
_OTHER_MODES_SQL = "('Elimination', 'Target Battle', 'Killer', 'Cricket', 'Field Training', 'Black Belt', 'Checkout Training', 'Warm-up')"

# A match counts as "solo" (practice, no opponent) when exactly one distinct
# player ever appears in its `turns` rows — Elimination is excluded here
# since EliminationController.start() already refuses fewer than 2 players,
# so this predicate only ever matches X01. Shared by every query that must
# not let solo sessions inflate competitive win/loss stats.
_SOLO_X01_SQL = (
    f"m.game_mode NOT IN {_OTHER_MODES_SQL} AND "
    "(SELECT COUNT(DISTINCT player) FROM turns WHERE turns.match_id = m.match_id) <= 1"
)


_FIELD_CENTERS = field_centers()


def _is_corrected(field, x, y, entry) -> bool:
    """A dart sits on the exact center of its field, or its entry says it was not
    detected, when it was set by a correction — its position is not where the dart landed.
    A dart tapped on the board (`placed`) has its position, to within the tap."""
    if entry not in (None, "", "detected", "placed"):
        return True
    key = {"BULL": "50"}.get((field or "").upper(), (field or "").upper())
    center = _FIELD_CENTERS.get(key)
    return bool(center) and abs(center["x"] - x) < 1e-6 and abs(center["y"] - y) < 1e-6


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def load_timezone(name: str | None) -> ZoneInfo:
    """The zone for `[stats] timezone` (an IANA name); an unknown name falls back to UTC."""
    try:
        return ZoneInfo(name or "UTC")
    except (ZoneInfoNotFoundError, ValueError):
        log.warning("Unknown timezone %r in [stats], using UTC", name)
        return ZoneInfo("UTC")


def _position(game: dict):
    """{x, y, entry} from a dart event's coords, or None if it carries none."""
    coords = game.get("coords")
    if isinstance(coords, dict):
        try:
            return {"x": float(coords["x"]), "y": float(coords["y"]), "entry": game.get("entry")}
        except (KeyError, TypeError, ValueError):
            pass
    return None


def _safe_name(raw) -> str | None:
    if isinstance(raw, str):
        return normalize(raw)
    if isinstance(raw, dict):
        return normalize(raw.get("name") or str(raw))
    return normalize(str(raw)) if raw is not None else None


def _json_strings(node):
    """Every string in a parsed JSON document."""
    if isinstance(node, str):
        yield node
    elif isinstance(node, dict):
        for v in node.values():
            yield from _json_strings(v)
    elif isinstance(node, list):
        for v in node:
            yield from _json_strings(v)


def _json_rename(node, old, new):
    """A copy of a parsed JSON document with the strings equal to `old` replaced by `new`."""
    if isinstance(node, str):
        return new if node == old else node
    if isinstance(node, dict):
        return {k: _json_rename(v, old, new) for k, v in node.items()}
    if isinstance(node, list):
        return [_json_rename(v, old, new) for v in node]
    return node


# ── Database ──────────────────────────────────────────────────────────────────

# What a deleted player is called in the matches that other players keep.
DELETED_PLAYER = "deleted player"
_DELETED_NAME = re.compile(rf"^{DELETED_PLAYER}( \d+)?$")



def _killer_rules(row):
    """The options of a Killer game from its `killer_games` row, None without one."""
    if not row:
        return None
    return {"own_goal": bool(row["own_goal"]), "singles": bool(row["singles"]), "killer_by": row["killer_by"],
            "triple_swap": bool(row["triple_swap"]), "triple_life": bool(row["triple_life"])}

class StatsDB:
    def __init__(self, path: str, tz: str | None = "UTC"):
        self.tz = load_timezone(tz)
        self.path = path
        self._conn = sqlite3.connect(path, check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._lock = threading.Lock()
        # Called with a match id after a change that can decide achievements (a match
        # closed or reopened, a turn undone or corrected). See achievements.py.
        self.on_match_changed = None
        self.on_match_closed = None          # (match_id) after a match was finished, for the sync of the circle
        self.on_match_deleted = None         # (match_id) after delete_match
        self.on_turn_stored = None          # set by AchievementEngine.attach()
        self.achievement_engine = None      # set by AchievementEngine.attach()
        with self._lock:
            self._conn.executescript(_SCHEMA)
            self._conn.execute(
                "INSERT OR IGNORE INTO achievements_meta (key, value) VALUES ('start', ?)",
                (_now_iso(),))
            self._migrate_scenes_slug()
            self._migrate_matches_winner()
            self._migrate_matches_has_bot()
            self._migrate_matches_tournament()
            self._migrate_matches_record()
            self._migrate_legs_decided()
            self._migrate_elimination_turn_details()
            self._migrate_turn_times()
            self._migrate_misread()
            self._migrate_warm_up_kinds()
            self._migrate_player_color()
            self._migrate_player_guest()
            self._migrate_killer_rules()
            self._migrate_backfill_x01_winner()
            self._migrate_drop_in_roster()
            self._migrate_lowercase_names()
            self._conn.commit()
        log.info("Stats DB: %s", path)

    # ── scenes (see scenes.py) ────────────────────────────────────────────────

    def list_scenes(self) -> list:
        with self._lock:
            rows = self._conn.execute(
                "SELECT id, name, enabled, graph, slug, shared, share_id, source_id, source_name FROM scenes "
                "ORDER BY position, id").fetchall()
        return [{"id": r["id"], "name": r["name"], "enabled": bool(r["enabled"]), "graph": json.loads(r["graph"]),
                 "slug": r["slug"], "shared": bool(r["shared"]) and not r["source_id"], "share_id": r["share_id"],
                 "source": {"id": r["source_id"], "name": r["source_name"]} if r["source_id"] else None} for r in rows]

    def save_scene(self, scene_id, data: dict, slug=None):
        """Insert a scene (`scene_id` None) or replace one. `slug` marks the edited copy of a default scene. Returns its
        id, None for an id that does not exist."""
        values = (data["name"], int(data["enabled"]), json.dumps(data["graph"]))
        shared = data.get("shared")
        with self._lock:
            if scene_id is None:
                scene_id = self._conn.execute(
                    "INSERT INTO scenes (name, enabled, graph, slug, shared, position) "
                    "VALUES (?, ?, ?, ?, ?, (SELECT COALESCE(MAX(position), 0) + 1 FROM scenes))",
                    (*values, slug, int(bool(shared)))).lastrowid
            elif not self._conn.execute(
                    "UPDATE scenes SET name = ?, enabled = ?, graph = ? WHERE id = ?", (*values, scene_id)).rowcount:
                return None
            elif shared is not None:
                self._conn.execute("UPDATE scenes SET shared = ? WHERE id = ? AND source_id IS NULL", (int(bool(shared)), scene_id))
            # a scene that is shared gets the id it has in the circle, once; it stays when sharing is switched off
            self._conn.execute("UPDATE scenes SET share_id = ? WHERE id = ? AND shared = 1 AND share_id IS NULL",
                               (uuid.uuid4().hex, scene_id))
            self._conn.commit()
        return scene_id

    def upsert_scene_copy(self, source_id: str, share_id: str, source_name: str, name: str, graph: dict) -> int:
        """The read-only copy of a scene another site shares: updated when it is here, else added (switched on). Returns its id."""
        with self._lock:
            row = self._conn.execute("SELECT id FROM scenes WHERE source_id = ? AND share_id = ?", (source_id, share_id)).fetchone()
            if row:
                self._conn.execute("UPDATE scenes SET name = ?, graph = ?, source_name = ? WHERE id = ?",
                                   (name, json.dumps(graph), source_name, row["id"]))
                scene_id = row["id"]
            else:
                scene_id = self._conn.execute(
                    "INSERT INTO scenes (name, enabled, graph, shared, share_id, source_id, source_name, position) "
                    "VALUES (?, 1, ?, 0, ?, ?, ?, (SELECT COALESCE(MAX(position), 0) + 1 FROM scenes))",
                    (name, json.dumps(graph), share_id, source_id, source_name)).lastrowid
            self._conn.commit()
        return scene_id

    def scene_becomes_copy(self, scene_id: int, source_id: str, share_id: str, source_name: str) -> bool:
        """An own scene (or a standard scene changed here) is the copy of one kept elsewhere from now on; its switch and its place
        in the order stay."""
        with self._lock:
            changed = self._conn.execute(
                "UPDATE scenes SET shared = 0, source_id = ?, share_id = ?, source_name = ? WHERE id = ? AND source_id IS NULL",
                (source_id, share_id, source_name, scene_id)).rowcount
            self._conn.commit()
        return bool(changed)

    def delete_scene_copy(self, source_id: str, share_id: str) -> bool:
        with self._lock:
            deleted = self._conn.execute("DELETE FROM scenes WHERE source_id = ? AND share_id = ?", (source_id, share_id)).rowcount
            self._conn.commit()
        return bool(deleted)

    def order_scenes(self, ids: list):
        """Put the scenes with these ids in this order, ahead of the others (which keep their order)."""
        with self._lock:
            rest = [r["id"] for r in self._conn.execute("SELECT id FROM scenes ORDER BY position, id") if r["id"] not in ids]
            for position, scene_id in enumerate([*ids, *rest], 1):
                self._conn.execute("UPDATE scenes SET position = ? WHERE id = ?", (position, scene_id))
            self._conn.commit()

    def delete_scene(self, scene_id) -> bool:
        with self._lock:
            deleted = self._conn.execute("DELETE FROM scenes WHERE id = ?", (scene_id,)).rowcount
            self._conn.commit()
        return bool(deleted)

    def _migrate_scenes_slug(self):
        """The scenes table was made without `slug`, the key of the edited copy of a default scene."""
        cols = {r["name"] for r in self._conn.execute("PRAGMA table_info(scenes)")}
        if "slug" not in cols:
            self._conn.execute("ALTER TABLE scenes ADD COLUMN slug TEXT")
        self._conn.execute("CREATE UNIQUE INDEX IF NOT EXISTS idx_scenes_slug ON scenes (slug) WHERE slug IS NOT NULL")
        if "position" not in cols:      # the order of the scenes of the user; the scenes made so far keep the order of their ids
            self._conn.execute("ALTER TABLE scenes ADD COLUMN position INTEGER NOT NULL DEFAULT 0")
            self._conn.execute("UPDATE scenes SET position = id")
        # sharing in the circle: `shared` publishes a scene of the user under `share_id`; a copy of another site's scene has
        # `source_id` (that site) and `source_name`, and the author's scene id as `share_id`
        for column, ddl in (("shared", "INTEGER NOT NULL DEFAULT 0"), ("share_id", "TEXT"), ("source_id", "TEXT"), ("source_name", "TEXT")):
            if column not in cols:
                self._conn.execute(f"ALTER TABLE scenes ADD COLUMN {column} {ddl}")
        self._conn.execute("CREATE UNIQUE INDEX IF NOT EXISTS idx_scenes_source ON scenes (source_id, share_id) WHERE source_id IS NOT NULL")

    def _migrate_matches_winner(self):
        """CREATE TABLE IF NOT EXISTS matches doesn't add columns to an
        already-existing DB file, so `winner` needs an explicit migration."""
        cols = {r["name"] for r in self._conn.execute("PRAGMA table_info(matches)")}
        if "winner" not in cols:
            self._conn.execute("ALTER TABLE matches ADD COLUMN winner TEXT")

    def _migrate_legs_decided(self):
        """`decided`: how a leg that nobody checked out was decided (`bull_off` after the max rounds), NULL for a checkout."""
        cols = {r["name"] for r in self._conn.execute("PRAGMA table_info(legs)")}
        if "decided" not in cols:
            self._conn.execute("ALTER TABLE legs ADD COLUMN decided TEXT")

    def _migrate_lowercase_names(self):
        """Player names are stored in lower case (names.py): the names of older databases are changed once. A name that
        exists in lower case too is merged into that player; a pair that played in the same match cannot be merged
        and stays as it is (it is logged). A copy of the database is made first."""
        c = self._conn
        columns = [("players", "name"), ("matches", "winner"), ("legs", "winner"), ("killer_events", "player"),
                   ("killer_events", "victim"), ("bot_turns", "player"), ("achievements_earned", "player")]
        columns += [(t, "player") for t in self._MERGE_TABLES + self._MERGE_RESULT_TABLES]
        found = set()
        for table, column in columns:
            found.update(r[0] for r in c.execute(f"SELECT DISTINCT {column} FROM {table}") if r[0])
        mixed = sorted(n for n in found if n != n.lower())
        if not mixed:
            return
        c.commit()
        if self.path not in ("", ":memory:"):
            backup = f"{self.path}.before-lowercase-{datetime.now(timezone.utc).strftime('%Y%m%d-%H%M%S')}"
            copy = sqlite3.connect(backup)
            try:
                c.backup(copy)
            finally:
                copy.close()
            log.info("Player names to lower case: copy of the database in %s", backup)
        changed = 0
        for source in mixed:
            target = source.lower()
            if target in found and self._matches_of(source) & self._matches_of(target):
                log.warning("Player %r and %r played in the same match, they are not merged", source, target)
                continue
            try:
                if target not in found and c.execute("SELECT 1 FROM players WHERE name = ?", (source,)).fetchone():
                    c.execute("UPDATE players SET name = ? WHERE name = ?", (target, source))
                self._move_player_rows(source, target)
                c.commit()
                changed += 1
            except Exception:
                c.rollback()
                log.exception("Player %r could not be changed to lower case", source)
        log.info("Player names changed to lower case: %s of %s", changed, len(mixed))

    def _migrate_matches_record(self):
        """The columns of the match record (match_record.py): `revision` rises with every close of the match,
        `origin_id` and `origin_name` name the location an imported match was played at (NULL for a match played here).
        A match that was finished before keeps revision 1."""
        cols = {r["name"] for r in self._conn.execute("PRAGMA table_info(matches)")}
        if "revision" not in cols:
            self._conn.execute("ALTER TABLE matches ADD COLUMN revision INTEGER NOT NULL DEFAULT 0")
            self._conn.execute("UPDATE matches SET revision = 1 WHERE ended_at IS NOT NULL")
        for column in ("origin_id", "origin_name"):
            if column not in cols:
                self._conn.execute(f"ALTER TABLE matches ADD COLUMN {column} TEXT")

    def _migrate_matches_tournament(self):
        cols = {r["name"] for r in self._conn.execute("PRAGMA table_info(matches)")}
        if "tournament_id" not in cols:
            self._conn.execute("ALTER TABLE matches ADD COLUMN tournament_id TEXT")

    def _migrate_matches_has_bot(self):
        cols = {r["name"] for r in self._conn.execute("PRAGMA table_info(matches)")}
        if "has_bot" not in cols:
            self._conn.execute("ALTER TABLE matches ADD COLUMN has_bot INTEGER NOT NULL DEFAULT 0")

    def _migrate_elimination_turn_details(self):
        """Turns recorded before the per-turn details existed keep NULL in the new
        columns; only the darts count is known for them."""
        cols = {r["name"] for r in self._conn.execute("PRAGMA table_info(elimination_turns)")}
        for name in ("score", "target", "freipass", "passed", "lives_before"):
            if name not in cols:
                self._conn.execute(f"ALTER TABLE elimination_turns ADD COLUMN {name} INTEGER")

    def _migrate_turn_times(self):
        """Turns recorded before the time was stored keep NULL in `created_at`."""
        for table in ("turns", "elimination_turns"):
            cols = {r["name"] for r in self._conn.execute(f"PRAGMA table_info({table})")}
            if "created_at" not in cols:
                self._conn.execute(f"ALTER TABLE {table} ADD COLUMN created_at TEXT")

    def _migrate_misread(self):
        """`misread` separates darts whose field is unknown (the total of their turn was
        corrected) from darts set by a correction, whose field is known. Before it existed
        `corrected` meant both, so every corrected Elimination dart stays untrusted."""
        cols = {r["name"] for r in self._conn.execute("PRAGMA table_info(dart_positions)")}
        if "misread" not in cols:
            self._conn.execute("ALTER TABLE dart_positions ADD COLUMN misread INTEGER NOT NULL DEFAULT 0")
            self._conn.execute("UPDATE dart_positions SET misread = corrected WHERE game_mode = 'Elimination'")

    def _migrate_warm_up_kinds(self):
        """A Warm-up run keeps the kinds of field it went over. A run from before is one over all of them (an empty list)."""
        cols = {r["name"] for r in self._conn.execute("PRAGMA table_info(warm_up_games)")}
        if "kinds" not in cols:
            self._conn.execute("ALTER TABLE warm_up_games ADD COLUMN kinds TEXT NOT NULL DEFAULT ''")

    def _migrate_player_color(self):
        cols = {r["name"] for r in self._conn.execute("PRAGMA table_info(players)")}
        if "color" not in cols:
            self._conn.execute("ALTER TABLE players ADD COLUMN color TEXT")

    def _migrate_player_guest(self):
        cols = {r["name"] for r in self._conn.execute("PRAGMA table_info(players)")}
        if "guest" not in cols:
            self._conn.execute("ALTER TABLE players ADD COLUMN guest INTEGER NOT NULL DEFAULT 0")

    def _migrate_killer_rules(self):
        """A Killer game keeps how a player became a killer and the triple options. A game from before made killers
        with the double only and had no triple option."""
        cols = {r["name"] for r in self._conn.execute("PRAGMA table_info(killer_games)")}
        for name, ddl in (("killer_by", "TEXT NOT NULL DEFAULT 'double'"),
                          ("triple_swap", "INTEGER NOT NULL DEFAULT 0"),
                          ("triple_life", "INTEGER NOT NULL DEFAULT 0")):
            if name not in cols:
                self._conn.execute(f"ALTER TABLE killer_games ADD COLUMN {name} {ddl}")

    def local_time(self, iso: str) -> datetime:
        """A stored UTC time as a datetime in the configured timezone."""
        return datetime.fromisoformat(iso).astimezone(self.tz)

    def _migrate_backfill_x01_winner(self):
        """`matches.winner` was only ever written by elimination.py — X01
        matches never got one at all until StatsTracker.process()'s
        "match-won" handler started calling set_winner() too. Backfill
        existing X01 matches from `legs` (the winner of a match's last
        leg is its match winner, since a match ends exactly when someone
        reaches the required leg count) so pre-existing history isn't
        silently missing from x01_win_counts()."""
        rows = self._conn.execute(
            f"SELECT match_id FROM matches WHERE winner IS NULL AND game_mode NOT IN {_OTHER_MODES_SQL}"
        ).fetchall()
        for r in rows:
            last_leg = self._conn.execute(
                "SELECT winner FROM legs WHERE match_id = ? AND winner IS NOT NULL"
                " ORDER BY leg DESC LIMIT 1",
                (r["match_id"],),
            ).fetchone()
            if last_leg:
                self._conn.execute(
                    "UPDATE matches SET winner = ? WHERE match_id = ?",
                    (last_leg["winner"], r["match_id"]),
                )

    def _migrate_drop_in_roster(self):
        """Old on-disk DBs (from before a schema cleanup) still physically carry
        the now-unused `in_roster` column. DROP COLUMN needs SQLite >= 3.35.0
        (2021) — guard on version and swallow any failure so an old SQLite
        build just leaves the column in place instead of crashing __init__."""
        cols = {r["name"] for r in self._conn.execute("PRAGMA table_info(players)")}
        if "in_roster" not in cols:
            return
        if sqlite3.sqlite_version_info < (3, 35, 0):
            log.info("Stats DB: sqlite %s < 3.35.0, leaving dead in_roster column in place",
                      sqlite3.sqlite_version)
            return
        try:
            self._conn.execute("ALTER TABLE players DROP COLUMN in_roster")
        except sqlite3.OperationalError:
            log.info("Stats DB: DROP COLUMN in_roster failed despite sqlite %s, leaving it in place",
                      sqlite3.sqlite_version)

    @staticmethod
    def _notify(listener, match_id: str):
        """Tell a listener about a match; like _match_changed() it never reaches the game."""
        if listener is None:
            return
        try:
            listener(match_id)
        except Exception:
            log.exception("match listener failed for %s", match_id)

    def _match_changed(self, match_id: str):
        """Tell the listener a match changed. A failing listener must never reach the
        game, so its errors are only logged."""
        if self.on_match_changed is None:
            return
        try:
            self.on_match_changed(match_id)
        except Exception:
            log.exception("Match listener failed for %s", match_id)

    def _turn_stored(self, match_id: str):
        """Tell the listener a turn was stored; like _match_changed() it never reaches the game."""
        if self.on_turn_stored is None:
            return
        try:
            self.on_turn_stored(match_id)
        except Exception:
            log.exception("Turn listener failed for %s", match_id)

    def open_turn(self, match_id: str, pending: dict, complete: bool = True):
        """A dart of a turn that is not stored yet: the achievements that can be decided at the throw look at it (see
        AchievementEngine.evaluate_open_turn). Nothing is written; like _turn_stored() it never reaches the game."""
        engine = self.achievement_engine
        if engine is None:
            return
        try:
            engine.evaluate_open_turn(match_id, pending, complete)
        except Exception:
            log.exception("Open turn listener failed for %s", match_id)

    def open_turn_taken_back(self, match_id: str):
        """A dart of the turn in progress was taken back: an unlock that only the darts before it no longer hold is
        forgotten, so it is announced again when it is earned again."""
        self._turn_stored(match_id)

    def open_match(self, match_id: str, game_mode: str, points_start: int, tournament_id: str | None = None):
        log.debug("DB write: open_match match_id=%s game_mode=%s points_start=%s tournament_id=%s",
                  match_id, game_mode, points_start, tournament_id)
        with self._lock:
            self._conn.execute(
                "INSERT OR IGNORE INTO matches (match_id, started_at, game_mode, points_start, tournament_id)"
                " VALUES (?, ?, ?, ?, ?)",
                (match_id, _now_iso(), game_mode, points_start, tournament_id),
            )
            self._conn.commit()
        try:
            self.purge_stale_matches()
        except Exception:
            log.exception("Deleting stale matches failed")
        telemetry.record_match_opened(match_id, game_mode)

    # ── Running match ─────────────────────────────────────────────────────────

    def save_running_match(self, mode: str, data: dict):
        """Keep the state of the match in play in `mode` (one row per game), so that it can be resumed after a restart."""
        with self._lock:
            self._conn.execute(
                "INSERT INTO running_match (mode, data, updated_at) VALUES (?, ?, ?)"
                " ON CONFLICT(mode) DO UPDATE SET data = excluded.data, updated_at = excluded.updated_at",
                (mode, json.dumps(data), _now_iso()))
            self._conn.commit()

    def clear_running_match(self, mode: str):
        with self._lock:
            self._conn.execute("DELETE FROM running_match WHERE mode = ?", (mode,))
            self._conn.commit()

    def running_matches(self) -> dict:
        """{mode: {"data": the saved state, "saved_at": time}} of the matches that were in play."""
        with self._lock:
            rows = self._conn.execute("SELECT mode, data, updated_at FROM running_match").fetchall()
        return {r["mode"]: {"data": json.loads(r["data"]), "saved_at": r["updated_at"]} for r in rows}

    # ── Tournaments ───────────────────────────────────────────────────────────

    def save_tournament(self, tournament_id: str, status: str, data: dict, created_at: str | None = None):
        """Store a tournament (its settings and bracket as JSON). status: running, paused, finished or aborted; one
        that has ended keeps the time it ended."""
        with self._lock:
            row = self._conn.execute("SELECT ended_at FROM tournaments WHERE id = ?", (tournament_id,)).fetchone()
            ended = None if status in ("running", "paused") else ((row["ended_at"] if row else None) or _now_iso())
            if row:
                self._conn.execute("UPDATE tournaments SET status = ?, data = ?, ended_at = ? WHERE id = ?",
                                   (status, json.dumps(data), ended, tournament_id))
            else:
                self._conn.execute(
                    "INSERT INTO tournaments (id, created_at, ended_at, status, data) VALUES (?, ?, ?, ?, ?)",
                    (tournament_id, created_at or _now_iso(), ended, status, json.dumps(data)))
            self._conn.commit()

    def running_tournament(self) -> dict | None:
        """The tournament that is still running (the newest, there is at most one), with its id and times."""
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM tournaments WHERE status = 'running' ORDER BY created_at DESC LIMIT 1").fetchone()
        return self._tournament_row(row)

    def paused_tournaments(self) -> list:
        """The paused tournaments, the one paused last first."""
        with self._lock:
            rows = self._conn.execute("SELECT * FROM tournaments WHERE status = 'paused'").fetchall()
        found = [self._tournament_row(r) for r in rows]
        return sorted(found, key=lambda t: t["data"].get("paused_at") or t["created_at"], reverse=True)

    def list_tournaments(self, limit: int = 20) -> list:
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM tournaments ORDER BY created_at DESC LIMIT ?", (limit,)).fetchall()
        return [self._tournament_row(r) for r in rows]

    def get_tournament(self, tournament_id: str) -> dict | None:
        with self._lock:
            row = self._conn.execute("SELECT * FROM tournaments WHERE id = ?", (tournament_id,)).fetchone()
        return self._tournament_row(row)

    def x01_figures(self, match_ids) -> dict:
        """The figures of these X01 matches added up per player, from their match summaries: {name: {matches, avg3,
        highest_turn, highest_finish, s180, best_leg_darts, darts_thrown}}. A match id that is not stored is skipped."""
        found = {}
        for match_id in match_ids:
            summary = self.x01_match_summary(match_id)
            if not summary:
                continue
            for p in summary["players"]:
                f = found.setdefault(p["name"], {"matches": 0, "score": 0, "darts_thrown": 0, "highest_turn": 0,
                                                 "highest_finish": None, "s180": 0, "best_leg_darts": None})
                f["matches"] += 1
                f["score"] += p["score"]
                f["darts_thrown"] += p["darts_thrown"]
                f["highest_turn"] = max(f["highest_turn"], p["highest_turn"])
                f["s180"] += p["s180"]
                for key, pick in (("highest_finish", max), ("best_leg_darts", min)):
                    if p[key] is not None:
                        f[key] = p[key] if f[key] is None else pick(f[key], p[key])
        for f in found.values():
            f["avg3"] = round(f["score"] / f["darts_thrown"] * 3, 1) if f["darts_thrown"] else 0.0
            del f["score"]
        return found

    @staticmethod
    def _tournament_row(row) -> dict | None:
        if not row:
            return None
        return {"id": row["id"], "created_at": row["created_at"], "ended_at": row["ended_at"],
                "status": row["status"], "data": json.loads(row["data"])}

    def mark_bot_match(self, match_id: str):
        """Tag a match in which a computer opponent played, so it can be filtered."""
        with self._lock:
            self._conn.execute("UPDATE matches SET has_bot = 1 WHERE match_id = ?", (match_id,))
            self._conn.commit()

    def close_match(self, match_id: str):
        with self._lock:
            players = [
                r[0] for r in self._conn.execute(
                    "SELECT DISTINCT player FROM turns WHERE match_id = ?"
                    " UNION SELECT DISTINCT player FROM elimination_turns WHERE match_id = ?"
                    " UNION SELECT DISTINCT player FROM target_battle_turns WHERE match_id = ?"
                    " UNION SELECT DISTINCT player FROM killer_turns WHERE match_id = ?"
                    " UNION SELECT DISTINCT player FROM cricket_turns WHERE match_id = ?"
                    " UNION SELECT DISTINCT player FROM field_training_turns WHERE match_id = ?"
                    " UNION SELECT DISTINCT player FROM black_belt_darts WHERE match_id = ?"
                    " UNION SELECT DISTINCT player FROM warm_up_darts WHERE match_id = ?"
                    " UNION SELECT DISTINCT player FROM checkout_training_turns WHERE match_id = ?",
                    (match_id,) * 9,
                ).fetchall()
            ]
            log.debug("DB write: close_match match_id=%s players=%s", match_id, players)
            self._conn.execute(
                "UPDATE matches SET ended_at = ?, players = ?, revision = revision + 1 WHERE match_id = ?",
                (_now_iso(), json.dumps(players), match_id),
            )
            self._conn.commit()
        telemetry.record_match_closed(match_id, len(players))
        self._match_changed(match_id)
        self._notify(self.on_match_closed, match_id)

    def set_winner(self, match_id: str, winner: str | None):
        log.debug("DB write: set_winner match_id=%s winner=%s", match_id, winner)
        with self._lock:
            self._conn.execute(
                "UPDATE matches SET winner = ? WHERE match_id = ?", (winner, match_id)
            )
            self._conn.commit()

    # ── Players ───────────────────────────────────────────────────────────────

    def upsert_player(self, name: str, hidden: bool | None = None):
        name = normalize(name)
        log.debug("DB write: upsert_player name=%s hidden=%s", name, hidden)
        with self._lock:
            self._ensure_player(name)
            if hidden is not None:
                self._conn.execute(
                    "UPDATE players SET hidden = ? WHERE name = ?", (int(hidden), name)
                )
            self._conn.commit()

    def set_player_color(self, name: str, color: str | None) -> bool:
        """Set a player's color (`#rrggbb`, stored lowercase) or clear it with None. Returns
        False when there is no such player; an invalid value raises ValueError."""
        if color is not None:
            if not re.fullmatch(r"#[0-9a-fA-F]{6}", color):
                raise ValueError("color must look like #rrggbb")
            color = color.lower()
        log.debug("DB write: set_player_color name=%s color=%s", name, color)
        with self._lock:
            cur = self._conn.execute("UPDATE players SET color = ? WHERE name = ?", (color, name))
            self._conn.commit()
        return cur.rowcount > 0

    def player_colors(self) -> dict:
        """Name -> color of every player that has one."""
        with self._lock:
            rows = self._conn.execute("SELECT name, color FROM players WHERE color IS NOT NULL").fetchall()
        return {r["name"]: r["color"] for r in rows}

    def player_sounds(self) -> dict:
        """Name -> the files of the sound library that are the name call of the player, in the order they were added."""
        with self._lock:
            rows = self._conn.execute("SELECT player, file FROM player_sounds ORDER BY rowid").fetchall()
        sounds: dict = {}
        for r in rows:
            sounds.setdefault(r["player"], []).append(r["file"])
        return sounds

    def set_player_sounds(self, name: str, files: list) -> bool:
        """Replace the name call files of a player. Returns False when there is no such player."""
        log.debug("DB write: set_player_sounds name=%s files=%s", name, files)
        with self._lock:
            if not self._conn.execute("SELECT 1 FROM players WHERE name = ?", (name,)).fetchone():
                return False
            self._conn.execute("DELETE FROM player_sounds WHERE player = ?", (name,))
            self._conn.executemany("INSERT OR IGNORE INTO player_sounds (player, file) VALUES (?, ?)",
                                   [(name, f) for f in files])
            self._conn.commit()
        return True

    def rename_player_sound_file(self, old: str, new: str):
        """A file of the sound library got a new name: the players that use it follow."""
        with self._lock:
            self._conn.execute("UPDATE OR IGNORE player_sounds SET file = ? WHERE file = ?", (new, old))
            self._conn.execute("DELETE FROM player_sounds WHERE file = ?", (old,))
            self._conn.commit()

    def list_players(self) -> list:
        """Every known player, shown by default in the Players tab /
        Elimination picker — `hidden` is the only opt-out mechanism.
        Always alphabetical — insertion order was confusing and
        there's no manual-ordering feature anywhere in the app to preserve."""
        with self._lock:
            rows = self._conn.execute(
                "SELECT name FROM players WHERE hidden = 0 ORDER BY name COLLATE NOCASE"
            ).fetchall()
        return [r["name"] for r in rows]

    def listed_hidden_players(self) -> list:
        """The hidden players the Players tab offers to unhide: not the placeholders of deleted players and not the
        guests of other sites."""
        with self._lock:
            guests = {r["name"] for r in self._conn.execute("SELECT name FROM players WHERE guest = 1")}
        return [n for n in self.hidden_players() if n not in guests and not _DELETED_NAME.match(n)]

    def guest_name(self, player: str, origin: str | None) -> str:
        """The name a player of another site is stored under, `player@origin`: a guest of this installation. It is a
        hidden player, so rankings, the Players tab and achievements leave it out, and its name cannot be the name of a
        local player. The player row is made on the first call."""
        with self._lock:
            name = self.guest_name_in(self._conn, player, origin)
            self._conn.commit()
        return name

    @staticmethod
    def guest_name_in(conn, player: str, origin: str | None) -> str:
        """guest_name() on a connection whose lock the caller holds, without the commit."""
        name = normalize(f"{player}@{origin or 'unknown'}")
        conn.execute("INSERT OR IGNORE INTO players (name, created_at, hidden, guest) VALUES (?, ?, 1, 1)",
                     (name, _now_iso()))
        return name

    def finished_matches_of(self, player: str) -> list:
        """The ids of the finished matches a player is in, oldest first."""
        with self._lock:
            ids = self._matches_of(player)
            rows = self._conn.execute(
                "SELECT match_id FROM matches WHERE ended_at IS NOT NULL ORDER BY started_at").fetchall()
        return [r[0] for r in rows if r[0] in ids]

    def guest_names(self) -> list:
        """The names of the guests stored here, `player@origin`."""
        with self._lock:
            rows = self._conn.execute("SELECT name FROM players WHERE guest = 1 ORDER BY name").fetchall()
        return [r["name"] for r in rows]

    def hidden_players(self) -> list:
        """Names excluded from leaderboard()/all_players_stats() — the
        "Unhide" list, since a hidden name by definition no longer
        shows up in those views itself."""
        with self._lock:
            rows = self._conn.execute(
                "SELECT name FROM players WHERE hidden = 1 ORDER BY name"
            ).fetchall()
        return [r["name"] for r in rows]

    def win_counts(self) -> dict:
        with self._lock:
            rows = self._conn.execute(
                "SELECT player, COUNT(*) as n FROM elimination_results"
                " WHERE placement = 1 GROUP BY player"
            ).fetchall()
        return {r["player"]: r["n"] for r in rows}

    def x01_win_counts(self) -> dict:
        """Excludes solo (single-player/practice) X01 matches — see
        `_is_solo_x01()`: a session with no opponent isn't a
        competitive win and shouldn't feed the leaderboard/win badges."""
        with self._lock:
            rows = self._conn.execute(
                "SELECT winner as player, COUNT(*) as n FROM matches m"
                f" WHERE winner IS NOT NULL AND game_mode NOT IN {_OTHER_MODES_SQL}"
                f" AND NOT ({_SOLO_X01_SQL})"
                " GROUP BY winner"
            ).fetchall()
        return {r["player"]: r["n"] for r in rows}

    # ── Elimination ───────────────────────────────────────────────────────────

    def record_elimination_result(self, match_id: str, results: list):
        """results: list of (player, placement, lives_left) — lives_left is
        None for eliminated players, the winner's remaining lives otherwise."""
        log.debug("DB write: record_elimination_result match_id=%s results=%s",
                  match_id, results)
        with self._lock:
            for player, placement, lives_left in results:
                self._ensure_player(player)
                self._conn.execute(
                    "INSERT OR IGNORE INTO elimination_results"
                    " (match_id, player, placement, lives_left) VALUES (?, ?, ?, ?)",
                    (match_id, player, placement, lives_left),
                )
            self._conn.commit()

    def replace_elimination_results(self, match_id: str, results: list):
        """Like record_elimination_result(), but replaces what is stored for the match: an
        online match stores the placements the relay decided."""
        with self._lock:
            self._conn.execute("DELETE FROM elimination_results WHERE match_id = ?", (match_id,))
        self.record_elimination_result(match_id, results)

    def delete_elimination_results(self, match_id: str):
        """Un-record everything record_elimination_result() wrote for a
        match — used when undoing a match finish so a later
        re-finish doesn't silently no-op against the old rows'
        UNIQUE(match_id, player) constraint."""
        log.debug("DB write: delete_elimination_results match_id=%s", match_id)
        with self._lock:
            self._conn.execute(
                "DELETE FROM elimination_results WHERE match_id = ?", (match_id,)
            )
            self._conn.commit()

    def delete_last_elimination_turn(self, match_id: str, player: str):
        """Remove the most recently inserted elimination_turns row for one
        player in one match — undoes insert_elimination_turn()'s write for
        the turn being walked back."""
        log.debug("DB write: delete_last_elimination_turn match_id=%s player=%s",
                  match_id, player)
        with self._lock:
            row = self._conn.execute(
                "SELECT id FROM elimination_turns WHERE match_id = ? AND player = ?"
                " ORDER BY id DESC LIMIT 1",
                (match_id, player),
            ).fetchone()
            if row:
                turn = self._conn.execute(
                    "SELECT COUNT(*) FROM elimination_turns WHERE match_id = ? AND player = ?",
                    (match_id, player)).fetchone()[0]
                self._conn.execute(
                    "DELETE FROM dart_positions WHERE match_id = ? AND game_mode = 'Elimination'"
                    " AND player = ? AND turn = ?", (match_id, player, turn))
                self._conn.execute(
                    "DELETE FROM elimination_turns WHERE id = ?", (row["id"],)
                )
                self._conn.commit()
        self._match_changed(match_id)

    # ── Black Belt ────────────────────────────────────────────────────────────

    def record_black_belt_setup(self, match_id: str, player: str, backwards: bool):
        with self._lock:
            self._ensure_player(player)
            self._conn.execute(
                "INSERT OR REPLACE INTO black_belt_games (match_id, player, backwards, belt) VALUES (?, ?, ?, 0)",
                (match_id, player, int(backwards)))
            self._conn.commit()

    def set_black_belt_belt(self, match_id: str, belt: bool):
        log.debug("DB write: set_black_belt_belt match_id=%s belt=%s", match_id, belt)
        with self._lock:
            self._conn.execute("UPDATE black_belt_games SET belt = ? WHERE match_id = ?", (int(belt), match_id))
            self._conn.commit()

    def insert_black_belt_turn(self, match_id, player, records, positions=None):
        """One finished turn. records: per dart {"step", "field", "hit", "bonus", "restart"}.
        positions: one {"field", "x", "y"} (or None) per dart."""
        log.debug("DB write: insert_black_belt_turn match_id=%s player=%s darts=%d", match_id, player, len(records))
        with self._lock:
            self._ensure_player(player)
            turn = (self._conn.execute(
                "SELECT COALESCE(MAX(turn_no), 0) FROM black_belt_darts WHERE match_id = ?",
                (match_id,)).fetchone()[0]) + 1
            for number, r in enumerate(records, start=1):
                self._conn.execute(
                    "INSERT INTO black_belt_darts (match_id, player, turn_no, dart_no, step, field, hit, bonus,"
                    " restart, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    (match_id, player, turn, number, r["step"], r["field"], int(r["hit"]), int(r["bonus"]),
                     int(r["restart"]), _now_iso()))
            self._insert_positions(match_id, "Black Belt", player, 1, turn,
                                   [((p or {}).get("field"), p) for p in positions or []])
            self._conn.commit()

    def delete_last_black_belt_turn(self, match_id: str, player: str):
        """Undo insert_black_belt_turn() for the most recent turn."""
        log.debug("DB write: delete_last_black_belt_turn match_id=%s player=%s", match_id, player)
        with self._lock:
            turn = self._conn.execute(
                "SELECT MAX(turn_no) FROM black_belt_darts WHERE match_id = ?", (match_id,)).fetchone()[0]
            if turn:
                self._conn.execute("DELETE FROM black_belt_darts WHERE match_id = ? AND turn_no = ?",
                                   (match_id, turn))
                self._conn.execute(
                    "DELETE FROM dart_positions WHERE match_id = ? AND game_mode = 'Black Belt'"
                    " AND player = ? AND turn = ?", (match_id, player, turn))
                self._conn.commit()
        self._match_changed(match_id)

    def black_belt_dart_rows(self, match_id: str) -> list:
        """Every dart of a run in the order thrown: step, field, hit, bonus and restart."""
        with self._lock:
            rows = self._conn.execute(
                "SELECT turn_no, dart_no, step, field, hit, bonus, restart FROM black_belt_darts"
                " WHERE match_id = ? ORDER BY id", (match_id,)).fetchall()
        return [{"turn": r["turn_no"], "dart": r["dart_no"], "step": r["step"], "field": r["field"],
                 "hit": bool(r["hit"]), "bonus": bool(r["bonus"]), "restart": bool(r["restart"])}
                for r in rows]

    def _black_belt_runs(self, where="", params=()):
        """Every finished run with its totals, oldest first. `where` narrows the games (alias g)."""
        with self._lock:
            rows = self._conn.execute(
                "SELECT g.match_id, g.player, g.backwards, g.belt, m.started_at, COUNT(d.id) AS darts,"
                " COALESCE(SUM(d.restart), 0) AS restarts,"
                " COALESCE(MAX(CASE WHEN d.hit = 1 THEN d.step + 1 END), 0) AS furthest,"
                " COALESCE(SUM(d.hit), 0) AS hits"
                " FROM black_belt_games g JOIN matches m ON m.match_id = g.match_id"
                " JOIN black_belt_darts d ON d.match_id = g.match_id"
                " WHERE m.ended_at IS NOT NULL" + where +
                " GROUP BY g.match_id ORDER BY m.started_at, g.match_id", params).fetchall()
        return [{"match_id": r["match_id"], "player": r["player"], "backwards": bool(r["backwards"]),
                 "belt": bool(r["belt"]), "date": r["started_at"], "darts": r["darts"],
                 "restarts": r["restarts"], "furthest": r["furthest"], "hits": r["hits"]} for r in rows]

    def match_black_belt_stats(self, match_id: str) -> dict:
        """One Black Belt run: who, which direction, how far, how many restarts and darts."""
        runs = self._black_belt_runs(" AND g.match_id = ?", (match_id,))
        return runs[0] if runs else {}

    def black_belt_overview(self) -> dict:
        """Per player: every run (oldest first), the belts earned, the furthest the player got, the
        fewest darts for a belt and the average darts per run. Hidden players are left out."""
        hidden = set(self.hidden_players())
        by_player = {}
        for r in self._black_belt_runs():
            if r["player"] not in hidden:
                by_player.setdefault(r["player"], []).append(r)
        players = []
        for name, runs in by_player.items():
            belts = [r for r in runs if r["belt"]]
            players.append({
                "player": name, "runs": runs, "belts": len(belts),
                "furthest": max(r["furthest"] for r in runs),
                "fewest_darts": min((r["darts"] for r in belts), default=None),
                "average_darts": round(sum(r["darts"] for r in runs) / len(runs), 1),
                "restarts": sum(r["restarts"] for r in runs),
            })
        players.sort(key=lambda p: (-len(p["runs"]), p["player"]))
        return {"players": players}

    # ── Warm-up ───────────────────────────────────────────────────────────────

    def record_warm_up_setup(self, match_id: str, player: str, kinds):
        """The run a match is: who goes over which kinds of field (the order of the series, joined by commas)."""
        with self._lock:
            self._ensure_player(player)
            self._conn.execute(
                "INSERT OR REPLACE INTO warm_up_games (match_id, player, kinds, complete) VALUES (?, ?, ?, 0)",
                (match_id, player, ",".join(kinds)))
            self._conn.commit()

    def set_warm_up_complete(self, match_id: str, complete: bool):
        log.debug("DB write: set_warm_up_complete match_id=%s complete=%s", match_id, complete)
        with self._lock:
            self._conn.execute("UPDATE warm_up_games SET complete = ? WHERE match_id = ?", (int(complete), match_id))
            self._conn.commit()

    def insert_warm_up_turn(self, match_id, player, records, positions=None):
        """One finished turn. records: per dart {"step", "hit"}. positions: one {"field", "x", "y"} (or None) per dart."""
        log.debug("DB write: insert_warm_up_turn match_id=%s player=%s darts=%d", match_id, player, len(records))
        with self._lock:
            self._ensure_player(player)
            turn = (self._conn.execute(
                "SELECT COALESCE(MAX(turn_no), 0) FROM warm_up_darts WHERE match_id = ?",
                (match_id,)).fetchone()[0]) + 1
            for number, r in enumerate(records, start=1):
                self._conn.execute(
                    "INSERT INTO warm_up_darts (match_id, player, turn_no, dart_no, step, hit, created_at)"
                    " VALUES (?, ?, ?, ?, ?, ?, ?)",
                    (match_id, player, turn, number, r["step"], int(r["hit"]), _now_iso()))
            self._insert_positions(match_id, "Warm-up", player, 1, turn,
                                   [((p or {}).get("field"), p) for p in positions or []])
            self._conn.commit()

    def delete_last_warm_up_turn(self, match_id: str, player: str):
        """Undo insert_warm_up_turn() for the most recent turn."""
        log.debug("DB write: delete_last_warm_up_turn match_id=%s player=%s", match_id, player)
        with self._lock:
            turn = self._conn.execute(
                "SELECT MAX(turn_no) FROM warm_up_darts WHERE match_id = ?", (match_id,)).fetchone()[0]
            if turn:
                self._conn.execute("DELETE FROM warm_up_darts WHERE match_id = ? AND turn_no = ?", (match_id, turn))
                self._conn.execute(
                    "DELETE FROM dart_positions WHERE match_id = ? AND game_mode = 'Warm-up'"
                    " AND player = ? AND turn = ?", (match_id, player, turn))
                self._conn.commit()
        self._match_changed(match_id)

    def _warm_up_runs(self, where="", params=()):
        """Every finished run with the darts it took per field, oldest first. `where` narrows the games (alias g)."""
        from .warm_up import KINDS, STEPS, fields_for, slowest, station_totals
        with self._lock:
            games = self._conn.execute(
                "SELECT g.match_id, g.player, g.kinds, g.complete, m.started_at FROM warm_up_games g"
                " JOIN matches m ON m.match_id = g.match_id WHERE m.ended_at IS NOT NULL" + where +
                " ORDER BY m.started_at, g.match_id", params).fetchall()
            runs = []
            for g in games:
                kinds = [k for k in g["kinds"].split(",") if k] or list(KINDS)
                per_step, hit = [0] * len(STEPS), [False] * len(STEPS)
                for r in self._conn.execute(
                        "SELECT step, COUNT(*) AS n, SUM(hit) AS hits FROM warm_up_darts WHERE match_id = ?"
                        " GROUP BY step", (g["match_id"],)):
                    if 0 <= r["step"] < len(per_step):
                        per_step[r["step"]], hit[r["step"]] = r["n"], bool(r["hits"])
                fields = fields_for(kinds)
                aligned = [per_step[i] for i, _, _, _ in fields]
                runs.append({"match_id": g["match_id"], "player": g["player"], "kinds": kinds,
                             "complete": bool(g["complete"]), "date": g["started_at"], "darts": sum(per_step),
                             "fields": sum(hit), "total": len(fields), "stations": station_totals(fields, aligned),
                             "slowest": slowest(fields, aligned), "per_field": per_step})
        return runs

    def match_warm_up_stats(self, match_id: str) -> dict:
        """One Warm-up run: who, which kinds of field, whether every field was hit, the darts in total, per station
        and per field."""
        runs = self._warm_up_runs(" AND g.match_id = ?", (match_id,))
        return runs[0] if runs else {}

    def warm_up_overview(self) -> dict:
        """Per player and per set of stations (the key is the kinds joined by commas): every run (oldest first), the
        complete ones, the fewest and the average darts of those and the five fields that needed the most darts on
        average. Runs over different stations are never mixed. Hidden players are left out."""
        from .warm_up import KINDS, STEPS
        hidden = set(self.hidden_players())
        all_key = ",".join(KINDS)
        by_player = {}
        for r in self._warm_up_runs():
            if r["player"] not in hidden:
                by_player.setdefault(r["player"], {}).setdefault(",".join(r["kinds"]), []).append(r)
        players = []
        for name, by_mode in by_player.items():
            modes = []
            for key, runs in by_mode.items():
                complete = [r for r in runs if r["complete"]]
                slow = []
                if complete:
                    averages = [sum(r["per_field"][i] for r in complete) / len(complete) for i in range(len(STEPS))]
                    ranked = sorted(((a, -i) for i, a in enumerate(averages) if a > 1), reverse=True)[:5]
                    slow = [{"kind": STEPS[-i][0], "number": STEPS[-i][1], "average": round(a, 1)} for a, i in ranked]
                modes.append({
                    "key": key, "kinds": key.split(","),
                    "runs": [{k: r[k] for k in ("match_id", "date", "complete", "darts", "fields", "total", "stations")}
                             for r in runs],
                    "complete_runs": len(complete),
                    "fewest_darts": min((r["darts"] for r in complete), default=None),
                    "average_darts": round(sum(r["darts"] for r in complete) / len(complete), 1) if complete else None,
                    "slowest": slow,
                })
            modes.sort(key=lambda m: (m["key"] != all_key, -len(m["runs"]), m["key"]))
            players.append({"player": name, "run_count": sum(len(m["runs"]) for m in modes), "modes": modes})
        players.sort(key=lambda p: (-p["run_count"], p["player"]))
        return {"players": players}

    # ── Field Training ────────────────────────────────────────────────────────

    def record_field_training_setup(self, match_id: str, player: str, field: int, darts: int):
        """The run a match is: who throws at which field, and how many darts."""
        with self._lock:
            self._ensure_player(player)
            self._conn.execute(
                "INSERT OR REPLACE INTO field_training_games (match_id, player, field, darts, counts)"
                " VALUES (?, ?, ?, ?, 0)", (match_id, player, field, darts))
            self._conn.commit()

    def set_field_training_completed(self, match_id: str, counts: bool):
        """Whether the run is a full one (all darts thrown, at least the standard number) and so
        counts for the personal best, the rating and achievements, or only is practice."""
        log.debug("DB write: set_field_training_completed match_id=%s counts=%s", match_id, counts)
        with self._lock:
            self._conn.execute(
                "UPDATE field_training_games SET counts = ? WHERE match_id = ?", (int(counts), match_id))
            self._conn.commit()

    def insert_field_training_turn(self, match_id, player, darts_count, score, hits, positions=None):
        """One finished turn. hits: {1: n, 2: n, 3: n}, the darts that scored 1, 2 and 3 (at the
        bull the outer bull and the bull's eye are 1 and 2). positions: one {"field", "x", "y"}
        (or None) per dart."""
        log.debug("DB write: insert_field_training_turn match_id=%s player=%s score=%s hits=%s",
                  match_id, player, score, hits)
        with self._lock:
            self._ensure_player(player)
            self._conn.execute(
                "INSERT INTO field_training_turns"
                " (match_id, player, darts_count, score, singles, doubles, triples, created_at)"
                " VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (match_id, player, darts_count, score, hits.get(1, 0), hits.get(2, 0), hits.get(3, 0),
                 _now_iso()))
            turn = self._conn.execute(
                "SELECT COUNT(*) FROM field_training_turns WHERE match_id = ? AND player = ?",
                (match_id, player)).fetchone()[0]
            self._insert_positions(match_id, "Field Training", player, 1, turn,
                                   [((p or {}).get("field"), p) for p in positions or []])
            self._conn.commit()

    def delete_last_field_training_turn(self, match_id: str, player: str):
        """Undo insert_field_training_turn() for the player's most recent turn."""
        log.debug("DB write: delete_last_field_training_turn match_id=%s player=%s", match_id, player)
        with self._lock:
            row = self._conn.execute(
                "SELECT id FROM field_training_turns WHERE match_id = ? AND player = ?"
                " ORDER BY id DESC LIMIT 1", (match_id, player)).fetchone()
            if row:
                turn = self._conn.execute(
                    "SELECT COUNT(*) FROM field_training_turns WHERE match_id = ? AND player = ?",
                    (match_id, player)).fetchone()[0]
                self._conn.execute(
                    "DELETE FROM dart_positions WHERE match_id = ? AND game_mode = 'Field Training'"
                    " AND player = ? AND turn = ?", (match_id, player, turn))
                self._conn.execute("DELETE FROM field_training_turns WHERE id = ?", (row["id"],))
                self._conn.commit()
        self._match_changed(match_id)

    # ── Checkout Training ────────────────────────────────────────────────────

    def record_checkout_training_setup(self, match_id: str, player: str, low: int, high: int,
                                       attempts: int, show_route: bool):
        log.debug("DB write: record_checkout_training_setup match_id=%s player=%s range=%s-%s attempts=%s",
                  match_id, player, low, high, attempts)
        with self._lock:
            self._ensure_player(player)
            self._conn.execute(
                "INSERT OR REPLACE INTO checkout_training_games"
                " (match_id, player, low, high, attempts, show_route, completed) VALUES (?, ?, ?, ?, ?, ?, 0)",
                (match_id, player, low, high, attempts, int(show_route)))
            self._conn.commit()

    def set_checkout_training_completed(self, match_id: str, completed: bool):
        log.debug("DB write: set_checkout_training_completed match_id=%s completed=%s", match_id, completed)
        with self._lock:
            self._conn.execute("UPDATE checkout_training_games SET completed = ? WHERE match_id = ?",
                               (int(completed), match_id))
            self._conn.commit()

    def insert_checkout_training_turn(self, match_id, player, attempt_no, score, success, darts_count,
                                      finish_field, positions=None):
        """One attempt: the score to finish, whether it worked, the darts it took and the field
        that finished it. positions: one {"field", "x", "y"} (or None) per dart."""
        log.debug("DB write: insert_checkout_training_turn match_id=%s player=%s attempt=%s score=%s success=%s",
                  match_id, player, attempt_no, score, success)
        with self._lock:
            self._ensure_player(player)
            self._conn.execute(
                "INSERT INTO checkout_training_turns"
                " (match_id, player, attempt_no, score, success, darts_count, finish_field, created_at)"
                " VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (match_id, player, attempt_no, score, int(success), darts_count, finish_field, _now_iso()))
            self._insert_positions(match_id, "Checkout Training", player, 1, attempt_no,
                                   [((p or {}).get("field"), p) for p in positions or []])
            self._conn.commit()

    def delete_last_checkout_training_turn(self, match_id: str, player: str):
        """Undo insert_checkout_training_turn() for the player's most recent attempt."""
        log.debug("DB write: delete_last_checkout_training_turn match_id=%s player=%s", match_id, player)
        with self._lock:
            row = self._conn.execute(
                "SELECT id, attempt_no FROM checkout_training_turns WHERE match_id = ? AND player = ?"
                " ORDER BY id DESC LIMIT 1", (match_id, player)).fetchone()
            if row:
                self._conn.execute(
                    "DELETE FROM dart_positions WHERE match_id = ? AND game_mode = 'Checkout Training'"
                    " AND player = ? AND turn = ?", (match_id, player, row["attempt_no"]))
                self._conn.execute("DELETE FROM checkout_training_turns WHERE id = ?", (row["id"],))
                self._conn.commit()

    def _checkout_training_runs(self, where="", params=()):
        """Every finished run with its attempts, oldest first. `where` narrows the games (alias g)."""
        with self._lock:
            games = self._conn.execute(
                "SELECT g.match_id, g.player, g.low, g.high, g.attempts AS planned, g.show_route, g.completed,"
                " m.started_at FROM checkout_training_games g JOIN matches m ON m.match_id = g.match_id"
                " WHERE m.ended_at IS NOT NULL" + where + " ORDER BY m.started_at, g.match_id", params).fetchall()
            turns = self._conn.execute(
                "SELECT match_id, attempt_no, score, success, darts_count, finish_field"
                " FROM checkout_training_turns ORDER BY match_id, attempt_no").fetchall()
        by_match = {}
        for t in turns:
            by_match.setdefault(t["match_id"], []).append({
                "attempt": t["attempt_no"], "score": t["score"], "success": bool(t["success"]),
                "darts": t["darts_count"], "finish": t["finish_field"]})
        runs = []
        for g in games:
            attempts = by_match.get(g["match_id"], [])
            if not attempts:
                continue
            successes = sum(1 for a in attempts if a["success"])
            runs.append({
                "match_id": g["match_id"], "player": g["player"], "date": g["started_at"],
                "low": g["low"], "high": g["high"], "planned": g["planned"], "completed": bool(g["completed"]),
                "show_route": bool(g["show_route"]), "attempts": len(attempts), "successes": successes,
                "rate": round(successes / len(attempts), 3), "turns": attempts})
        return runs

    def match_checkout_training_stats(self, match_id: str) -> dict:
        """One Checkout Training run: who trained which range and how it went."""
        runs = self._checkout_training_runs(" AND g.match_id = ?", (match_id,))
        return runs[0] if runs else {}

    def checkout_training_overview(self) -> dict:
        """The Checkout Training statistics per player: the success rate overall, by range and by
        score, the weakest scores and every run (oldest first)."""
        hidden = set(self.hidden_players())
        runs = [r for r in self._checkout_training_runs() if r["player"] not in hidden]
        ranges = ((2, 40), (41, 100), (101, 170))
        players = {}
        for run in runs:
            entry = players.setdefault(run["player"], {"player": run["player"], "attempts": 0, "successes": 0,
                                                       "scores": {}, "runs": []})
            entry["runs"].append({k: run[k] for k in ("match_id", "date", "low", "high", "attempts", "successes", "rate", "completed")})
            for a in run["turns"]:
                entry["attempts"] += 1
                entry["successes"] += int(a["success"])
                row = entry["scores"].setdefault(a["score"], {"score": a["score"], "attempts": 0, "successes": 0, "darts": 0})
                row["attempts"] += 1
                row["successes"] += int(a["success"])
                row["darts"] += a["darts"] if a["success"] else 0
        result = []
        for entry in players.values():
            scores = sorted(entry.pop("scores").values(), key=lambda r: r["score"])
            for row in scores:
                row["rate"] = round(row["successes"] / row["attempts"], 3)
                row["route"] = checkout_route(row["score"])
            by_range = []
            for low, high in ranges:
                inside = [r for r in scores if low <= r["score"] <= high]
                attempts = sum(r["attempts"] for r in inside)
                successes = sum(r["successes"] for r in inside)
                by_range.append({"low": low, "high": high, "attempts": attempts, "successes": successes,
                                 "rate": round(successes / attempts, 3) if attempts else None})
            repeated = [r for r in scores if r["attempts"] >= 2 and r["successes"] < r["attempts"]]
            pool = repeated or [r for r in scores if r["successes"] < r["attempts"]]
            weakest = sorted(pool, key=lambda r: (r["rate"], -r["attempts"], r["score"]))[:10]
            result.append({**entry, "rate": round(entry["successes"] / entry["attempts"], 3),
                           "by_range": by_range, "by_score": scores, "weakest": weakest})
        result.sort(key=lambda e: e["player"])
        return {"players": result}

    def field_training_best(self, player: str, field: int, exclude: str | None = None):
        """The best run of the player at the field that counts, in points on the scale of the
        standard length (points per dart times the standard number of darts); None without one."""
        standard = 50 if field == 25 else 100
        with self._lock:
            rows = self._conn.execute(
                "SELECT SUM(t.score) AS points, SUM(t.darts_count) AS darts"
                " FROM field_training_games g JOIN field_training_turns t ON t.match_id = g.match_id"
                " WHERE g.player = ? AND g.field = ? AND g.counts = 1 AND g.match_id != ?"
                " GROUP BY g.match_id", (player, field, exclude or "")).fetchall()
        scaled = [r["points"] * standard / r["darts"] for r in rows if r["darts"]]
        return round(max(scaled), 1) if scaled else None

    # ── Target Battle ─────────────────────────────────────────────────────────

    def insert_target_battle_turn(self, match_id, player, round_no, target, tiebreak, score,
                                  darts_count, positions=None):
        """One finished turn: the round it belonged to, the target of that round and what the
        darts scored. positions: one {"field", "x", "y"} (or None) per dart."""
        log.debug("DB write: insert_target_battle_turn match_id=%s player=%s round=%s target=%s "
                  "tiebreak=%s score=%s darts_count=%s",
                  match_id, player, round_no, target, tiebreak, score, darts_count)
        with self._lock:
            self._ensure_player(player)
            self._conn.execute(
                "INSERT INTO target_battle_turns"
                " (match_id, player, round_no, target, tiebreak, darts_count, score, created_at)"
                " VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (match_id, player, round_no, target, int(tiebreak), darts_count, score, _now_iso()))
            turn = self._conn.execute(
                "SELECT COUNT(*) FROM target_battle_turns WHERE match_id = ? AND player = ?",
                (match_id, player)).fetchone()[0]
            self._insert_positions(match_id, "Target Battle", player, 1, turn,
                                   [((p or {}).get("field"), p) for p in positions or []])
            self._conn.commit()
        self._turn_stored(match_id)

    def correct_last_target_battle_turn(self, match_id: str, player: str, score: int):
        """The total of a finished turn was corrected: rewrite the score of the player's most
        recent turn. Its darts were misread, so neither their fields nor positions are trusted."""
        log.debug("DB write: correct_last_target_battle_turn match_id=%s player=%s score=%s",
                  match_id, player, score)
        with self._lock:
            self._conn.execute(
                "UPDATE target_battle_turns SET score = ? WHERE id = ("
                " SELECT id FROM target_battle_turns WHERE match_id = ? AND player = ?"
                " ORDER BY id DESC LIMIT 1)", (score, match_id, player))
            self._conn.execute(
                "UPDATE dart_positions SET corrected = 1, misread = 1"
                " WHERE match_id = ? AND game_mode = 'Target Battle' AND player = ? AND turn = ("
                " SELECT COUNT(*) FROM target_battle_turns WHERE match_id = ? AND player = ?)",
                (match_id, player, match_id, player))
            self._conn.commit()
        self._match_changed(match_id)

    def delete_last_target_battle_turn(self, match_id: str, player: str):
        """Undo insert_target_battle_turn() for the player's most recent turn."""
        log.debug("DB write: delete_last_target_battle_turn match_id=%s player=%s", match_id, player)
        with self._lock:
            row = self._conn.execute(
                "SELECT id FROM target_battle_turns WHERE match_id = ? AND player = ?"
                " ORDER BY id DESC LIMIT 1", (match_id, player)).fetchone()
            if row:
                turn = self._conn.execute(
                    "SELECT COUNT(*) FROM target_battle_turns WHERE match_id = ? AND player = ?",
                    (match_id, player)).fetchone()[0]
                self._conn.execute(
                    "DELETE FROM dart_positions WHERE match_id = ? AND game_mode = 'Target Battle'"
                    " AND player = ? AND turn = ?", (match_id, player, turn))
                self._conn.execute("DELETE FROM target_battle_turns WHERE id = ?", (row["id"],))
                self._conn.commit()
        self._match_changed(match_id)

    def _field_training_runs(self, where="", params=()):
        """Every finished run with its totals, oldest first. `where` narrows the games (alias g)."""
        with self._lock:
            rows = self._conn.execute(
                "SELECT g.match_id, g.player, g.field, g.darts AS planned, g.counts, m.started_at,"
                " SUM(t.darts_count) AS darts, SUM(t.score) AS points,"
                " SUM(t.singles) AS singles, SUM(t.doubles) AS doubles, SUM(t.triples) AS triples"
                " FROM field_training_games g JOIN matches m ON m.match_id = g.match_id"
                " JOIN field_training_turns t ON t.match_id = g.match_id"
                " WHERE m.ended_at IS NOT NULL" + where +
                " GROUP BY g.match_id ORDER BY m.started_at, g.match_id", params).fetchall()
        runs = []
        for r in rows:
            hits = r["singles"] + r["doubles"] + r["triples"]
            runs.append({
                "match_id": r["match_id"], "player": r["player"], "field": r["field"], "date": r["started_at"],
                "darts": r["darts"], "planned": r["planned"], "points": r["points"],
                "scaled_points": scaled_points(r["field"], r["points"], r["darts"]),
                "hit_rate": round(hits / r["darts"], 3) if r["darts"] else 0.0,
                "singles": r["singles"], "doubles": r["doubles"], "triples": r["triples"],
                "counts": bool(r["counts"]),
                "rating": field_training_rating(r["field"], r["points"], r["darts"]) if r["counts"] else None,
            })
        return runs

    def match_field_training_stats(self, match_id: str) -> dict:
        """One Field Training run: who threw at which field and how it went."""
        runs = self._field_training_runs(" AND g.match_id = ?", (match_id,))
        return runs[0] if runs else {}

    def field_training_overview(self) -> dict:
        """The Field Training statistics per player and field: every run (oldest first), the best
        and the average of the runs that count in points on the scale of the standard length, the
        hit rate over all darts and where the darts landed. Players flagged `hidden` are left out.
        Darts set by a correction are not part of the positions."""
        hidden = set(self.hidden_players())
        runs = [r for r in self._field_training_runs() if r["player"] not in hidden]
        with self._lock:
            rows = self._conn.execute(
                "SELECT g.player, g.field, d.x, d.y, d.corrected FROM dart_positions d"
                " JOIN field_training_games g ON g.match_id = d.match_id"
                " WHERE d.game_mode = 'Field Training' AND d.misread = 0 ORDER BY d.id DESC").fetchall()
        by_player = {}
        for r in runs:
            by_player.setdefault(r["player"], {}).setdefault(r["field"], []).append(r)
        positions = {}
        for r in rows:
            entry = positions.setdefault((r["player"], r["field"]), {"darts": [], "corrected": 0})
            if r["corrected"]:
                entry["corrected"] += 1
            elif len(entry["darts"]) < 1500:
                entry["darts"].append({"x": round(r["x"], 4), "y": round(r["y"], 4)})
        players = []
        for name, fields in by_player.items():
            out = []
            for field in sorted(fields, key=lambda f: (f == 25, f)):
                field_runs = fields[field]
                counted = [r["scaled_points"] for r in field_runs if r["counts"]]
                darts = sum(r["darts"] for r in field_runs)
                hits = sum(r["singles"] + r["doubles"] + r["triples"] for r in field_runs)
                out.append({
                    "field": field,
                    "standard_darts": standard_darts(field),
                    "runs": field_runs,
                    "counted": len(counted),
                    "practice": len(field_runs) - len(counted),
                    "best": max(counted) if counted else None,
                    "average": round(sum(counted) / len(counted), 1) if counted else None,
                    "hit_rate": round(hits / darts, 3) if darts else 0.0,
                    "positions": positions.get((name, field), {"darts": [], "corrected": 0}),
                })
            players.append({"player": name, "runs": sum(len(f["runs"]) for f in out), "fields": out})
        players.sort(key=lambda p: (-p["runs"], p["player"]))
        return {"players": players}

    def record_target_battle_results(self, match_id: str, results: list):
        """results: (player, placement, score) per player. Players who tie share a placement."""
        log.debug("DB write: record_target_battle_results match_id=%s results=%s", match_id, results)
        with self._lock:
            for player, placement, score in results:
                self._ensure_player(player)
                self._conn.execute(
                    "INSERT OR REPLACE INTO target_battle_results (match_id, player, placement, score)"
                    " VALUES (?, ?, ?, ?)", (match_id, player, placement, score))
            self._conn.commit()

    def delete_target_battle_results(self, match_id: str):
        """Un-record the results of a match, used when undoing the turn that finished it."""
        log.debug("DB write: delete_target_battle_results match_id=%s", match_id)
        with self._lock:
            self._conn.execute("DELETE FROM target_battle_results WHERE match_id = ?", (match_id,))
            self._conn.commit()

    def record_target_battle_setup(self, match_id: str, scoring: str, rounds: int, tiebreak: bool,
                                   fixed_targets: bool):
        """The rules a game was played under, so the statistics can keep the scoring profiles
        apart."""
        with self._lock:
            self._conn.execute(
                "INSERT OR REPLACE INTO target_battle_games (match_id, scoring, rounds, tiebreak, fixed_targets)"
                " VALUES (?, ?, ?, ?, ?)", (match_id, scoring, rounds, int(tiebreak), int(fixed_targets)))
            self._conn.commit()

    def match_target_battle_stats(self, match_id: str) -> dict:
        """One Target Battle game: its rules, the players by placement with their totals, and every
        round with its target and what each player scored."""
        with self._lock:
            setup = self._conn.execute(
                "SELECT scoring, rounds FROM target_battle_games WHERE match_id = ?", (match_id,)).fetchone()
            results = self._conn.execute(
                "SELECT player, placement, score FROM target_battle_results WHERE match_id = ?"
                " ORDER BY placement, score DESC, player", (match_id,)).fetchall()
            turns = self._conn.execute(
                "SELECT round_no, target, tiebreak, player, score FROM target_battle_turns"
                " WHERE match_id = ? ORDER BY id", (match_id,)).fetchall()
        history = {}
        for t in turns:
            row = history.setdefault((bool(t["tiebreak"]), t["round_no"]), {
                "round": t["round_no"], "tiebreak": bool(t["tiebreak"]), "target": t["target"], "scores": {}})
            row["scores"][t["player"]] = t["score"]
        return {
            "scoring": setup["scoring"] if setup else "standard",
            "rounds": setup["rounds"] if setup else None,
            "players": [{"player": r["player"], "placement": r["placement"], "score": r["score"]} for r in results],
            "history": list(history.values()),
        }

    def target_battle_overview(self, scoring: str = "standard") -> dict:
        """The Target Battle statistics of one scoring profile (older games count as standard).

        Wins, placements, form and head to head come from games with at least two players, the
        numbers about the throwing from every finished game, played alone or not. Players flagged
        `hidden` are left out. Tiebreak turns are not part of the throwing numbers. A dart is a hit
        when it lands on the target number, in any ring; darts of a turn whose total was corrected
        are not counted."""
        scope = ("m.game_mode = 'Target Battle' AND COALESCE(g.scoring, 'standard') = ?"
                 " AND EXISTS (SELECT 1 FROM target_battle_results x WHERE x.match_id = m.match_id)")
        joins = "JOIN matches m ON m.match_id = {t}.match_id LEFT JOIN target_battle_games g ON g.match_id = m.match_id"
        with self._lock:
            matches = self._conn.execute(
                "SELECT m.match_id, m.started_at, m.ended_at, m.points_start AS rounds FROM matches m"
                " LEFT JOIN target_battle_games g ON g.match_id = m.match_id WHERE " + scope +
                " ORDER BY m.started_at", (scoring,)).fetchall()
            results = self._conn.execute(
                "SELECT r.match_id, r.player, r.placement, r.score, COALESCE(p.hidden, 0) AS hidden"
                " FROM target_battle_results r " + joins.format(t="r") +
                " LEFT JOIN players p ON p.name = r.player WHERE " + scope + " ORDER BY r.id", (scoring,)).fetchall()
            turns = self._conn.execute(
                "SELECT t.match_id, t.player, t.target, t.tiebreak, t.darts_count, t.score"
                " FROM target_battle_turns t " + joins.format(t="t") + " WHERE " + scope + " ORDER BY t.id",
                (scoring,)).fetchall()
            darts = self._conn.execute(
                "SELECT d.match_id, d.player, d.turn, d.field FROM dart_positions d " + joins.format(t="d") +
                " WHERE d.game_mode = 'Target Battle' AND d.misread = 0 AND " + scope, (scoring,)).fetchall()
        started = {m["match_id"]: m["started_at"][:10] for m in matches}
        rounds_of = {m["match_id"]: m["rounds"] for m in matches}
        minutes = [(datetime.fromisoformat(m["ended_at"]) - datetime.fromisoformat(m["started_at"])).total_seconds() / 60
                   for m in matches if m["ended_at"]]
        summary = {
            "games": len(matches),
            "total_minutes": round(sum(minutes), 1),
            "avg_minutes": round(sum(minutes) / len(minutes), 1) if minutes else None,
            "longest_minutes": round(max(minutes), 1) if minutes else None,
        }

        in_match = {}
        for r in results:
            in_match.setdefault(r["match_id"], []).append(r)
        stats = {}

        def player(name):
            return stats.setdefault(name, {
                "player": name, "placed": {}, "expected": 0.0, "form": [], "solo_games": 0,
                "turns": 0, "points": 0, "darts": 0, "hits": 0, "perfect_turns": 0, "best_turn": None,
                "by_target": {}})

        pairs = {}
        best_dart = max(SCORING.get(scoring, {1: 1}).values())
        for match_id in (m["match_id"] for m in matches):
            rows = in_match.get(match_id, [])
            size = len(rows)
            visible = [r for r in rows if not r["hidden"]]
            if size < 2:
                for r in visible:
                    player(r["player"])["solo_games"] += 1
                continue
            for r in visible:
                s = player(r["player"])
                s["placed"][r["placement"]] = s["placed"].get(r["placement"], 0) + 1
                s["expected"] += 1.0 / size
                s["form"].append({
                    "match_id": match_id, "date": started[match_id], "placement": r["placement"], "size": size,
                    "opponents": sorted(o["player"] for o in rows if o["player"] != r["player"])})
            for i, r1 in enumerate(visible):
                for r2 in visible[i + 1:]:
                    (a, pa), (b, pb) = sorted([(r1["player"], r1["placement"]), (r2["player"], r2["placement"])])
                    entry = pairs.setdefault((a, b), {"a": a, "b": b, "a_ahead": 0, "b_ahead": 0, "games": 0})
                    entry["games"] += 1
                    if pa != pb:
                        entry["a_ahead" if pa < pb else "b_ahead"] += 1

        # The throwing: the n-th turn of a player in a game is the one its darts are stored under.
        hidden = {r["player"] for r in results if r["hidden"]}
        ordinal, target_of = {}, {}
        for t in turns:
            key = (t["match_id"], t["player"])
            ordinal[key] = ordinal.get(key, 0) + 1
            target_of[key + (ordinal[key],)] = (t["target"], t["tiebreak"])
            if t["tiebreak"] or t["player"] in hidden:
                continue
            s = player(t["player"])
            s["turns"] += 1
            s["points"] += t["score"]
            if t["darts_count"] == 3 and t["score"] == 3 * best_dart:
                s["perfect_turns"] += 1
            if s["best_turn"] is None or t["score"] > s["best_turn"]["score"]:
                s["best_turn"] = {"score": t["score"], "date": started[t["match_id"]], "match_id": t["match_id"]}
        for d in darts:
            target = target_of.get((d["match_id"], d["player"], d["turn"]))
            if target is None or target[1] or d["player"] in hidden:
                continue
            s = player(d["player"])
            field = re.fullmatch(r"[SDT](\d{1,2})", (d["field"] or "").upper())
            hit = bool(field and int(field.group(1)) == target[0])
            s["darts"] += 1
            s["hits"] += hit
            by = s["by_target"].setdefault(target[0], {"target": target[0], "darts": 0, "hits": 0})
            by["darts"] += 1
            by["hits"] += hit

        players = []
        for name, s in stats.items():
            games = sum(s["placed"].values())
            wins = s["placed"].get(1, 0)
            best, run = 0, 0
            for g in s["form"]:
                run = run + 1 if g["placement"] == 1 else 0
                best = max(best, run)
            players.append({
                "player": name,
                "games": games, "wins": wins, "win_pct": round(wins / games * 100, 1) if games else 0.0,
                "placements": {"first": wins, "second": s["placed"].get(2, 0), "third": s["placed"].get(3, 0),
                               "other": sum(n for place, n in s["placed"].items() if place > 3)},
                "expected_wins": round(s["expected"], 2),
                "form": {"games": s["form"][-15:], "current_streak": run, "best_streak": best},
                "solo_games": s["solo_games"],
                "turns": s["turns"],
                "avg_points_per_round": round(s["points"] / s["turns"], 2) if s["turns"] else None,
                "darts": s["darts"], "hits": s["hits"],
                "hit_pct": round(s["hits"] / s["darts"] * 100, 1) if s["darts"] else None,
                "perfect_turns": s["perfect_turns"], "best_turn": s["best_turn"],
                "by_target": sorted(s["by_target"].values(), key=lambda b: b["target"]),
            })
        players.sort(key=lambda p: (-p["games"], -p["wins"], -p["turns"], p["player"]))

        best_game = None
        for r in results:
            if not r["hidden"] and (best_game is None or r["score"] > best_game["score"]):
                best_game = {"score": r["score"], "rounds": rounds_of[r["match_id"]], "player": r["player"],
                             "date": started[r["match_id"]], "match_id": r["match_id"]}
        best_turn = None
        for p in players:
            if p["best_turn"] and (best_turn is None or p["best_turn"]["score"] > best_turn["score"]):
                best_turn = {"score": p["best_turn"]["score"], "player": p["player"], "date": p["best_turn"]["date"]}
        return {
            "scoring": scoring,
            "summary": summary,
            "records": {"best_game": best_game, "best_turn": best_turn},
            "players": players,
            "head_to_head": sorted(pairs.values(), key=lambda e: (-e["games"], e["a"], e["b"])),
        }

    # ── Killer ────────────────────────────────────────────────────────────────

    def record_killer_setup(self, match_id: str, own_goal: bool, singles: bool, killer_by: str = "double",
                            triple_swap: bool = False, triple_life: bool = False):
        log.debug("DB write: record_killer_setup match_id=%s own_goal=%s singles=%s killer_by=%s triple_swap=%s "
                  "triple_life=%s", match_id, own_goal, singles, killer_by, triple_swap, triple_life)
        with self._lock:
            self._conn.execute(
                "INSERT OR REPLACE INTO killer_games (match_id, own_goal, singles, killer_by, triple_swap, triple_life)"
                " VALUES (?, ?, ?, ?, ?, ?)",
                (match_id, int(own_goal), int(singles), killer_by, int(triple_swap), int(triple_life)))
            self._conn.commit()

    def insert_killer_turn(self, match_id, player, darts_count, events, positions=None):
        """One finished turn with what its darts did. events: dicts with kind, dart, victim, number
        and lives (the victim's lives afterwards). positions: one {"field", "x", "y"} (or None) per dart."""
        log.debug("DB write: insert_killer_turn match_id=%s player=%s darts_count=%s events=%s",
                  match_id, player, darts_count, events)
        with self._lock:
            self._ensure_player(player)
            cur = self._conn.execute(
                "INSERT INTO killer_turns (match_id, player, darts_count, created_at) VALUES (?, ?, ?, ?)",
                (match_id, player, darts_count, _now_iso()))
            turn_id = cur.lastrowid
            for e in events:
                self._conn.execute(
                    "INSERT INTO killer_events (turn_id, match_id, player, kind, victim, dart_no, number,"
                    " lives_after) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                    (turn_id, match_id, e["player"], e["kind"], e.get("victim"), e["dart"],
                     e.get("number"), e.get("lives")))
            turn = self._conn.execute(
                "SELECT COUNT(*) FROM killer_turns WHERE match_id = ? AND player = ?",
                (match_id, player)).fetchone()[0]
            self._insert_positions(match_id, "Killer", player, 1, turn,
                                   [((p or {}).get("field"), p) for p in positions or []])
            self._conn.commit()
        self._turn_stored(match_id)

    def delete_last_killer_turn(self, match_id: str, player: str):
        """Undo insert_killer_turn() for the player's most recent turn."""
        log.debug("DB write: delete_last_killer_turn match_id=%s player=%s", match_id, player)
        with self._lock:
            row = self._conn.execute(
                "SELECT id FROM killer_turns WHERE match_id = ? AND player = ? ORDER BY id DESC LIMIT 1",
                (match_id, player)).fetchone()
            if row:
                turn = self._conn.execute(
                    "SELECT COUNT(*) FROM killer_turns WHERE match_id = ? AND player = ?",
                    (match_id, player)).fetchone()[0]
                self._conn.execute(
                    "DELETE FROM dart_positions WHERE match_id = ? AND game_mode = 'Killer'"
                    " AND player = ? AND turn = ?", (match_id, player, turn))
                self._conn.execute("DELETE FROM killer_events WHERE turn_id = ?", (row["id"],))
                self._conn.execute("DELETE FROM killer_turns WHERE id = ?", (row["id"],))
                self._conn.commit()
        self._match_changed(match_id)

    def record_killer_results(self, match_id: str, results: list):
        """results: (player, placement, lives_left, number) per player, lives_left only for the winner."""
        log.debug("DB write: record_killer_results match_id=%s results=%s", match_id, results)
        with self._lock:
            for player, placement, lives_left, number in results:
                self._ensure_player(player)
                self._conn.execute(
                    "INSERT OR REPLACE INTO killer_results (match_id, player, placement, lives_left, number)"
                    " VALUES (?, ?, ?, ?, ?)", (match_id, player, placement, lives_left, number))
            self._conn.commit()

    # ── Sides and teams (turn_match.py) ───────────────────────────────────────

    def record_sides(self, match_id: str, sides: list):
        """The sides of a match, each a list of players: one row per player with the index of the side, `team` set
        when the match is played in teams (a side has more than one player)."""
        team = int(any(len(s) > 1 for s in sides))
        with self._lock:
            for i, side in enumerate(sides):
                for player in side:
                    self._ensure_player(player)
                    self._conn.execute(
                        "INSERT OR REPLACE INTO match_sides (match_id, player, side, team) VALUES (?, ?, ?, ?)",
                        (match_id, player, i, team))
            self._conn.commit()

    def record_side_results(self, match_id: str, legs_won: list, winner: int | None):
        """The legs every side won and which side won the match (None: the result is taken back)."""
        with self._lock:
            for i, legs in enumerate(legs_won):
                self._conn.execute(
                    "UPDATE match_sides SET legs_won = ?, won = ? WHERE match_id = ? AND side = ?",
                    (None if winner is None else legs, None if winner is None else int(i == winner), match_id, i))
            self._conn.commit()

    def match_sides(self, match_id: str) -> list:
        """The sides of a match in their order, each {"players", "legs_won", "won"}; empty for a match without them."""
        with self._lock:
            rows = self._conn.execute(
                "SELECT player, side, legs_won, won FROM match_sides WHERE match_id = ? ORDER BY side, id",
                (match_id,)).fetchall()
        sides = {}
        for r in rows:
            entry = sides.setdefault(r["side"], {"players": [], "legs_won": r["legs_won"], "won": r["won"]})
            entry["players"].append(r["player"])
        return [sides[k] for k in sorted(sides)]

    def team_wins(self) -> dict:
        """{player: matches won in a team}, apart from the wins of singles matches."""
        with self._lock:
            rows = self._conn.execute(
                "SELECT player, COUNT(*) AS n FROM match_sides s JOIN matches m ON m.match_id = s.match_id"
                " WHERE s.team = 1 AND s.won = 1 AND m.ended_at IS NOT NULL GROUP BY player").fetchall()
        return {r["player"]: r["n"] for r in rows}

    # ── Cricket ───────────────────────────────────────────────────────────────

    def record_cricket_setup(self, match_id: str, variant: str, legs: int, max_rounds: int | None):
        with self._lock:
            self._conn.execute(
                "INSERT OR REPLACE INTO cricket_games (match_id, variant, legs, max_rounds) VALUES (?, ?, ?, ?)",
                (match_id, variant, legs, max_rounds))
            self._conn.commit()

    def insert_cricket_turn(self, match_id, player, side, leg, darts_count, marks, points, positions=None):
        """One finished Cricket turn: the marks that counted (closing and scoring), the points it scored (in
        Cut-Throat the points it gave the opponents), and where its darts landed ({"field", "x", "y"} or None)."""
        fields = [(p or {}).get("field") for p in positions or []] + [None, None, None]
        with self._lock:
            self._ensure_player(player)
            self._conn.execute(
                "INSERT INTO cricket_turns (match_id, player, side, leg, darts_count, marks, points, dart1, dart2,"
                " dart3, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (match_id, player, side, leg, darts_count, marks, points, fields[0], fields[1], fields[2], _now_iso()))
            turn = self._conn.execute(
                "SELECT COUNT(*) FROM cricket_turns WHERE match_id = ? AND player = ?", (match_id, player)).fetchone()[0]
            self._insert_positions(match_id, "Cricket", player, leg, turn,
                                   [((p or {}).get("field"), p) for p in positions or []])
            self._conn.commit()
        self._turn_stored(match_id)

    def cricket_turn_rows(self, match_id: str) -> list:
        """Every turn of a Cricket match in the order played: player, side, leg, marks, points and the fields of its
        darts (upper case, misses included)."""
        with self._lock:
            rows = self._conn.execute(
                "SELECT player, side, leg, marks, points, dart1, dart2, dart3 FROM cricket_turns"
                " WHERE match_id = ? ORDER BY id", (match_id,)).fetchall()
        return [{"player": r["player"], "side": r["side"], "leg": r["leg"], "marks": r["marks"], "points": r["points"],
                 "darts": tuple(d.upper() for d in (r["dart1"], r["dart2"], r["dart3"]) if d)} for r in rows]

    def cricket_variant(self, match_id: str) -> str | None:
        with self._lock:
            row = self._conn.execute("SELECT variant FROM cricket_games WHERE match_id = ?", (match_id,)).fetchone()
        return row["variant"] if row else None

    def match_has_bot(self, match_id: str) -> bool:
        with self._lock:
            row = self._conn.execute("SELECT has_bot FROM matches WHERE match_id = ?", (match_id,)).fetchone()
        return bool(row and row["has_bot"])

    def delete_last_cricket_turn(self, match_id: str, player: str):
        """Undo insert_cricket_turn() for the player's most recent turn."""
        with self._lock:
            row = self._conn.execute(
                "SELECT id FROM cricket_turns WHERE match_id = ? AND player = ? ORDER BY id DESC LIMIT 1",
                (match_id, player)).fetchone()
            if row:
                turn = self._conn.execute(
                    "SELECT COUNT(*) FROM cricket_turns WHERE match_id = ? AND player = ?",
                    (match_id, player)).fetchone()[0]
                self._conn.execute(
                    "DELETE FROM dart_positions WHERE match_id = ? AND game_mode = 'Cricket' AND player = ? AND turn = ?",
                    (match_id, player, turn))
                self._conn.execute("DELETE FROM cricket_turns WHERE id = ?", (row["id"],))
                self._conn.commit()
        self._match_changed(match_id)

    @staticmethod
    def _cricket_player_figures(turns):
        """Turns, marks, marks per round, the best turn and the counts of 5- to 9-mark turns of a list of turn rows."""
        n = len(turns)
        marks = sum(t["marks"] for t in turns)
        return {"turns": n, "marks": marks, "mpr": round(marks / n, 2) if n else None,
                "best_turn": max((t["marks"] for t in turns), default=0),
                "mark_turns": {str(k): sum(1 for t in turns if t["marks"] == k) for k in range(5, 10)}}

    def match_cricket_stats(self, match_id: str) -> dict:
        """One Cricket match: its setup, the sides with their legs, and per player the figures of their turns."""
        with self._lock:
            setup = self._conn.execute("SELECT * FROM cricket_games WHERE match_id = ?", (match_id,)).fetchone()
            turns = self._conn.execute(
                "SELECT player, marks, points FROM cricket_turns WHERE match_id = ? ORDER BY id", (match_id,)).fetchall()
        sides = self.match_sides(match_id)
        by_player = {}
        for t in turns:
            by_player.setdefault(t["player"], []).append(t)
        names = [p for side in sides for p in side["players"]] or list(by_player)
        return {"mode": "Cricket", "variant": setup["variant"] if setup else None,
                "legs": setup["legs"] if setup else 1, "max_rounds": setup["max_rounds"] if setup else None,
                "sides": sides,
                "players": [{"player": p, **self._cricket_player_figures(by_player.get(p, []))} for p in names]}

    def cricket_overview(self) -> dict:
        """The Cricket statistics over every finished match, for the players not flagged `hidden`: marks per round
        (solo practice included), legs and matches won (only against an opponent; team wins apart), the best turn and
        the counts of 5- to 9-mark turns."""
        with self._lock:
            turns = self._conn.execute(
                "SELECT t.match_id, t.player, t.marks, m.started_at FROM cricket_turns t"
                " JOIN matches m ON m.match_id = t.match_id LEFT JOIN players p ON p.name = t.player"
                " WHERE m.ended_at IS NOT NULL AND COALESCE(p.hidden, 0) = 0 ORDER BY t.id").fetchall()
            sides = self._conn.execute(
                "SELECT s.match_id, s.player, s.side, s.team, s.legs_won, s.won,"
                " (SELECT COUNT(DISTINCT x.side) FROM match_sides x WHERE x.match_id = s.match_id) AS n_sides"
                " FROM match_sides s JOIN matches m ON m.match_id = s.match_id LEFT JOIN players p ON p.name = s.player"
                " WHERE m.game_mode = 'Cricket' AND m.ended_at IS NOT NULL AND COALESCE(p.hidden, 0) = 0").fetchall()
        stats = {}

        def player(name):
            return stats.setdefault(name, {"player": name, "turns": [], "matches": 0, "wins": 0, "team_matches": 0,
                                           "team_wins": 0, "legs_won": 0, "best": None})

        for t in turns:
            s = player(t["player"])
            s["turns"].append(t)
            if t["marks"] and (s["best"] is None or t["marks"] > s["best"]["marks"]):
                s["best"] = {"marks": t["marks"], "date": t["started_at"][:10], "match_id": t["match_id"]}
        for r in sides:
            if r["n_sides"] < 2:
                continue            # a solo game is practice: it counts for the marks per round, not for wins
            s = player(r["player"])
            s["legs_won"] += r["legs_won"] or 0
            if r["team"]:
                s["team_matches"] += 1
                s["team_wins"] += r["won"] or 0
            else:
                s["matches"] += 1
                s["wins"] += r["won"] or 0
        players = []
        for name, s in stats.items():
            figures = self._cricket_player_figures(s["turns"])
            players.append({"player": name, "mpr": figures["mpr"], "turns": figures["turns"],
                            "mark_turns": figures["mark_turns"], "best_turn": s["best"], "matches": s["matches"],
                            "wins": s["wins"], "team_matches": s["team_matches"], "team_wins": s["team_wins"],
                            "legs_won": s["legs_won"]})
        players.sort(key=lambda p: (-(p["mpr"] or 0), p["player"]))
        return {"players": players}

    def delete_killer_results(self, match_id: str):
        log.debug("DB write: delete_killer_results match_id=%s", match_id)
        with self._lock:
            self._conn.execute("DELETE FROM killer_results WHERE match_id = ?", (match_id,))
            self._conn.commit()

    def killer_event_rows(self, match_id: str) -> list:
        """Every event of a Killer game in the order it happened: turn_id (turns are told apart by it),
        player (who did it), kind, victim, dart_no (0 for a number thrown before the game), number and
        the victim's lives afterwards."""
        with self._lock:
            rows = self._conn.execute(
                "SELECT turn_id, player, kind, victim, dart_no, number, lives_after FROM killer_events"
                " WHERE match_id = ? ORDER BY id", (match_id,)).fetchall()
        return [dict(r) for r in rows]

    def killer_rules(self, match_id: str) -> dict | None:
        with self._lock:
            row = self._conn.execute(
                "SELECT own_goal, singles, killer_by, triple_swap, triple_life FROM killer_games WHERE match_id = ?",
                (match_id,)).fetchone()
        return _killer_rules(row)

    def killer_results(self, match_id: str) -> list:
        """The result of a Killer game: player, placement and, for the winner, the lives left."""
        with self._lock:
            rows = self._conn.execute(
                "SELECT player, placement, lives_left FROM killer_results WHERE match_id = ?"
                " ORDER BY placement, player", (match_id,)).fetchall()
        return [dict(r) for r in rows]

    def match_killer_stats(self, match_id: str) -> dict:
        """One Killer game: its rules and the players by placement with what each did: the number,
        the lives left, lives taken from others, knockouts, own goals, lives lost and the own turn on
        which the player became a killer."""
        with self._lock:
            setup = self._conn.execute(
                "SELECT own_goal, singles, killer_by, triple_swap, triple_life FROM killer_games WHERE match_id = ?",
                (match_id,)).fetchone()
            results = self._conn.execute(
                "SELECT player, placement, lives_left, number FROM killer_results WHERE match_id = ?"
                " ORDER BY placement, player", (match_id,)).fetchall()
            turns = self._conn.execute(
                "SELECT id, player FROM killer_turns WHERE match_id = ? ORDER BY id", (match_id,)).fetchall()
            events = self._conn.execute(
                "SELECT turn_id, player, kind, victim FROM killer_events WHERE match_id = ? ORDER BY id",
                (match_id,)).fetchall()
        own_turn, count = {}, {}
        for t in turns:
            count[t["player"]] = count.get(t["player"], 0) + 1
            own_turn[t["id"]] = count[t["player"]]
        stats = {r["player"]: {"taken": 0, "knockouts": 0, "own_goals": 0, "lost": 0, "killer_turn": None}
                 for r in results}
        for e in events:
            actor, victim = stats.get(e["player"]), stats.get(e["victim"])
            if e["kind"] in ("killer", "killer_singles") and actor and actor["killer_turn"] is None:
                actor["killer_turn"] = own_turn.get(e["turn_id"])
            elif e["kind"] == "hit" and actor:
                actor["taken"] += 1
                if victim:
                    victim["lost"] += 1
            elif e["kind"] == "own_goal" and actor:
                actor["own_goals"] += 1
                actor["lost"] += 1
            elif e["kind"] == "out" and actor and e["victim"] != e["player"]:
                actor["knockouts"] += 1
        return {
            "rules": _killer_rules(setup),
            "players": [{"player": r["player"], "placement": r["placement"], "number": r["number"],
                         "lives_left": r["lives_left"], "turns": count.get(r["player"], 0),
                         **stats[r["player"]]} for r in results],
        }

    def killer_overview(self) -> dict:
        """The Killer statistics over every finished game. Wins, placements, form and head to head
        come from the games of players not flagged `hidden`. A killer is made on an own turn: the
        average counts the turns up to and including it, a number thrown before the game that was
        a double counts as the first. Lives taken are the hits on others, a knockout is the hit
        that put a player out."""
        scope = "m.game_mode = 'Killer' AND EXISTS (SELECT 1 FROM killer_results x WHERE x.match_id = m.match_id)"
        with self._lock:
            matches = self._conn.execute(
                "SELECT m.match_id, m.started_at, m.ended_at FROM matches m WHERE " + scope +
                " ORDER BY m.started_at").fetchall()
            results = self._conn.execute(
                "SELECT r.match_id, r.player, r.placement, COALESCE(p.hidden, 0) AS hidden FROM killer_results r"
                " JOIN matches m ON m.match_id = r.match_id LEFT JOIN players p ON p.name = r.player"
                " WHERE " + scope + " ORDER BY r.id").fetchall()
        started = {m["match_id"]: m["started_at"][:10] for m in matches}
        minutes = [(datetime.fromisoformat(m["ended_at"]) - datetime.fromisoformat(m["started_at"])).total_seconds() / 60
                   for m in matches if m["ended_at"]]
        in_match = {}
        for r in results:
            in_match.setdefault(r["match_id"], []).append(r)
        stats = {}

        def player(name):
            return stats.setdefault(name, {
                "player": name, "placed": {}, "expected": 0.0, "form": [], "turns": 0, "taken": 0, "knockouts": 0,
                "own_goals": 0, "lost": 0, "killer_games": 0, "killer_turns": [], "best_taken": None,
                "best_knockouts": None})

        pairs = {}
        for match in matches:
            match_id = match["match_id"]
            rows = in_match.get(match_id, [])
            size = len(rows)
            visible = [r for r in rows if not r["hidden"]]
            for r in visible:
                s = player(r["player"])
                s["placed"][r["placement"]] = s["placed"].get(r["placement"], 0) + 1
                s["expected"] += 1.0 / size
                s["form"].append({
                    "match_id": match_id, "date": started[match_id], "placement": r["placement"], "size": size,
                    "opponents": sorted(o["player"] for o in rows if o["player"] != r["player"])})
            for i, r1 in enumerate(visible):
                for r2 in visible[i + 1:]:
                    (a, pa), (b, pb) = sorted([(r1["player"], r1["placement"]), (r2["player"], r2["placement"])])
                    entry = pairs.setdefault((a, b), {"a": a, "b": b, "a_ahead": 0, "b_ahead": 0, "games": 0})
                    entry["games"] += 1
                    if pa != pb:
                        entry["a_ahead" if pa < pb else "b_ahead"] += 1
            detail = self.match_killer_stats(match_id)
            for d in detail["players"]:
                if d["player"] not in {r["player"] for r in visible}:
                    continue
                s = player(d["player"])
                s["turns"] += d["turns"]
                s["taken"] += d["taken"]
                s["knockouts"] += d["knockouts"]
                s["own_goals"] += d["own_goals"]
                s["lost"] += d["lost"]
                if d["killer_turn"] is not None:
                    s["killer_games"] += 1
                    s["killer_turns"].append(d["killer_turn"])
                for key, field in (("best_taken", "taken"), ("best_knockouts", "knockouts")):
                    if d[field] and (s[key] is None or d[field] > s[key]["count"]):
                        s[key] = {"count": d[field], "date": started[match_id], "match_id": match_id}

        players = []
        for name, s in stats.items():
            games = sum(s["placed"].values())
            wins = s["placed"].get(1, 0)
            best, run = 0, 0
            for g in s["form"]:
                run = run + 1 if g["placement"] == 1 else 0
                best = max(best, run)
            turns_to = s["killer_turns"]
            players.append({
                "player": name,
                "games": games, "wins": wins, "win_pct": round(wins / games * 100, 1) if games else 0.0,
                "placements": {"first": wins, "second": s["placed"].get(2, 0), "third": s["placed"].get(3, 0),
                               "other": sum(n for place, n in s["placed"].items() if place > 3)},
                "expected_wins": round(s["expected"], 2),
                "form": {"games": s["form"][-15:], "current_streak": run, "best_streak": best},
                "turns": s["turns"],
                "killer_games": s["killer_games"],
                "killer_pct": round(s["killer_games"] / games * 100, 1) if games else None,
                "avg_turns_to_killer": round(sum(turns_to) / len(turns_to), 1) if turns_to else None,
                "fastest_killer": min(turns_to) if turns_to else None,
                "lives_taken": s["taken"], "knockouts": s["knockouts"], "own_goals": s["own_goals"],
                "lives_lost": s["lost"],
                "lives_taken_per_game": round(s["taken"] / games, 2) if games else None,
                "best_taken": s["best_taken"], "best_knockouts": s["best_knockouts"],
            })
        players.sort(key=lambda p: (-p["games"], -p["wins"], p["player"]))

        def record(key):
            best = None
            for p in players:
                if p[key] and (best is None or p[key]["count"] > best["count"]):
                    best = {"count": p[key]["count"], "player": p["player"], "date": p[key]["date"]}
            return best

        fastest = None
        for p in players:
            if p["fastest_killer"] is not None and (fastest is None or p["fastest_killer"] < fastest["turns"]):
                fastest = {"turns": p["fastest_killer"], "player": p["player"]}
        sizes = [len(in_match.get(m["match_id"], [])) for m in matches]
        return {
            "summary": {
                "games": len(matches),
                "avg_players": round(sum(sizes) / len(sizes), 1) if sizes else None,
                "total_minutes": round(sum(minutes), 1),
                "avg_minutes": round(sum(minutes) / len(minutes), 1) if minutes else None,
                "longest_minutes": round(max(minutes), 1) if minutes else None,
            },
            "records": {"most_lives_taken": record("best_taken"), "most_knockouts": record("best_knockouts"),
                        "fastest_killer": fastest},
            "players": players,
            "head_to_head": sorted(pairs.values(), key=lambda e: (-e["games"], e["a"], e["b"])),
        }

    def reopen_match(self, match_id: str):
        """Clear `ended_at` — undoing a match finish walks the
        match back to `state == "playing"`, so it shouldn't still look
        closed."""
        log.debug("DB write: reopen_match match_id=%s", match_id)
        with self._lock:
            self._conn.execute(
                "UPDATE matches SET ended_at = NULL WHERE match_id = ?", (match_id,)
            )
            self._conn.commit()
        self._match_changed(match_id)

    @contextmanager
    def transaction(self):
        """Hold the lock for several statements: yields the connection, commits at the end and rolls back on an
        error. For code that reads or writes a whole match at once (match_record.py)."""
        with self._lock:
            try:
                yield self._conn
                self._conn.commit()
            except Exception:
                self._conn.rollback()
                raise

    # ── Deleting matches ──────────────────────────────────────────────────────

    # Every table with a `match_id` column: what deleting a match removes. A test keeps this list complete.
    _DELETE_TABLES = ("turns", "bot_turns", "legs", "elimination_results", "elimination_turns",
                      "target_battle_turns", "target_battle_results", "target_battle_games",
                      "field_training_games", "field_training_turns", "checkout_training_games",
                      "checkout_training_turns", "black_belt_games", "black_belt_darts", "warm_up_games",
                      "warm_up_darts", "killer_games", "killer_turns", "killer_events", "killer_results",
                      "cricket_games", "cricket_turns", "match_sides", "dart_positions", "achievements_earned")
    STALE_MATCH_DAYS = 7

    def delete_match_rows(self, match_id: str):
        """The rows of one match in every table; the caller holds the lock and commits."""
        for table in self._DELETE_TABLES:
            self._conn.execute(f"DELETE FROM {table} WHERE match_id = ?", (match_id,))
        self._conn.execute("DELETE FROM matches WHERE match_id = ?", (match_id,))

    def delete_match(self, match_id: str) -> dict:
        """Delete a match with everything stored for it, the achievements earned in it included.
        {"ok": True}, or {"error"} for an unknown match and for one that belongs to a tournament."""
        with self._lock:
            row = self._conn.execute("SELECT tournament_id FROM matches WHERE match_id = ?", (match_id,)).fetchone()
            if row is None:
                return {"error": "unknown match"}
            if row["tournament_id"]:
                return {"error": "the match belongs to a tournament"}
            self.delete_match_rows(match_id)
            self._conn.commit()
        log.info("Deleted match %s", match_id)
        self._notify(self.on_match_deleted, match_id)
        return {"ok": True}

    def discard_unfinished(self, match_id: str | None) -> bool:
        """A game that is cancelled before its end leaves nothing behind. A finished match stays."""
        if not match_id:
            return False
        with self._lock:
            row = self._conn.execute("SELECT ended_at FROM matches WHERE match_id = ?", (match_id,)).fetchone()
            if row is None or row["ended_at"] is not None:
                return False
            self.delete_match_rows(match_id)
            self._conn.commit()
        log.info("Discarded unfinished match %s", match_id)
        return True

    def purge_stale_matches(self, days: int = STALE_MATCH_DAYS) -> int:
        """Delete the matches that were never finished and started more than *days* ago, those a saved match
        still refers to excepted (they can be resumed). Returns how many were deleted."""
        cutoff = (datetime.now(timezone.utc) - timedelta(days=days)).isoformat()
        with self._lock:
            saved = " ".join(r["data"] for r in self._conn.execute("SELECT data FROM running_match").fetchall())
            ids = [r["match_id"] for r in self._conn.execute(
                "SELECT match_id FROM matches WHERE ended_at IS NULL AND started_at < ?", (cutoff,)).fetchall()
                if r["match_id"] not in saved]
            for match_id in ids:
                self.delete_match_rows(match_id)
            self._conn.commit()
        if ids:
            log.info("Deleted %s unfinished matches older than %s days", len(ids), days)
        return len(ids)

    def insert_elimination_turn(self, match_id: str, player: str, darts_count: int,
                                score: int | None = None, target: int | None = None,
                                freipass: bool | None = None, passed: bool | None = None,
                                lives_before: int | None = None, positions=None):
        """`target` is the score this turn had to beat (0 on a freipass), `passed`
        whether it did, `lives_before` the player's lives going into the turn.
        positions: one {"field", "x", "y"} (or None) per dart."""
        log.debug("DB write: insert_elimination_turn match_id=%s player=%s darts_count=%s "
                  "score=%s target=%s freipass=%s passed=%s lives_before=%s",
                  match_id, player, darts_count, score, target, freipass, passed, lives_before)
        with self._lock:
            self._ensure_player(player)
            self._conn.execute(
                "INSERT INTO elimination_turns"
                " (match_id, player, darts_count, score, target, freipass, passed, lives_before,"
                " created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (match_id, player, darts_count, score, target,
                 None if freipass is None else int(freipass),
                 None if passed is None else int(passed), lives_before, _now_iso()),
            )
            turn = self._conn.execute(
                "SELECT COUNT(*) FROM elimination_turns WHERE match_id = ? AND player = ?",
                (match_id, player)).fetchone()[0]
            self._insert_positions(match_id, "Elimination", player, 1, turn,
                                   [((p or {}).get("field"), p) for p in positions or []])
            self._conn.commit()
        self._turn_stored(match_id)

    def correct_last_elimination_turn(self, match_id: str, player: str, score: int, passed: bool):
        """A finished turn's total was corrected: rewrite the score and whether it
        passed on the player's most recent recorded turn."""
        log.debug("DB write: correct_last_elimination_turn match_id=%s player=%s score=%s passed=%s",
                  match_id, player, score, passed)
        with self._lock:
            self._conn.execute(
                "UPDATE elimination_turns SET score = ?, passed = ? WHERE id = ("
                " SELECT id FROM elimination_turns WHERE match_id = ? AND player = ?"
                " ORDER BY id DESC LIMIT 1)",
                (score, int(passed), match_id, player),
            )
            # The darts of a turn whose total was corrected were misread: neither their
            # fields nor their positions tell what was hit.
            self._conn.execute(
                "UPDATE dart_positions SET corrected = 1, misread = 1"
                " WHERE match_id = ? AND game_mode = 'Elimination' AND player = ? AND turn = ("
                " SELECT COUNT(*) FROM elimination_turns WHERE match_id = ? AND player = ?)",
                (match_id, player, match_id, player),
            )
            self._conn.commit()
        self._match_changed(match_id)

    def _ensure_player(self, name):
        """Auto-link a name into the `players` identity table. Must be called
        from within a block that already holds `self._lock` — this method
        does not acquire it itself (the lock isn't reentrant)."""
        log.debug("DB write: ensure_player name=%s", name)
        self._conn.execute(
            "INSERT OR IGNORE INTO players (name, created_at) VALUES (?, ?)",
            (name, _now_iso()),
        )

    def insert_turn(self, match_id, player, leg, turn, remaining_before,
                    score, is_bust, is_checkout, darts, positions=None):
        """darts: list of (field_str, value_int, remaining_after_int), up to 3 entries.
        positions: one entry per dart, {"x", "y", "entry"} or None if the position is unknown."""
        d = [darts[i] if i < len(darts) else (None, None, None) for i in range(3)]
        log.debug(
            "DB write: insert_turn match_id=%s player=%s leg=%s turn=%s "
            "remaining_before=%s score=%s is_bust=%s is_checkout=%s darts=%s",
            match_id, player, leg, turn, remaining_before, score, is_bust, is_checkout, darts,
        )
        with self._lock:
            self._ensure_player(player)
            self._conn.execute(
                "INSERT INTO turns "
                "(match_id, player, leg, turn, remaining_before, score,"
                " is_bust, is_checkout, darts_count,"
                " dart1, dart1_val, dart1_rem,"
                " dart2, dart2_val, dart2_rem,"
                " dart3, dart3_val, dart3_rem, created_at)"
                " VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (match_id, player, leg, turn, remaining_before, score,
                 int(is_bust), int(is_checkout), len(darts),
                 d[0][0], d[0][1], d[0][2],
                 d[1][0], d[1][1], d[1][2],
                 d[2][0], d[2][1], d[2][2], _now_iso()),
            )
            self._insert_positions(match_id, "X01", player, leg, turn,
                                   [(f, p) for (f, _, _), p in zip(darts, positions or [])])
            self._conn.commit()
        self._turn_stored(match_id)

    def insert_bot_turn(self, match_id, player, leg, turn, remaining_before,
                        score, is_bust, is_checkout, darts, positions=None):
        """A turn of the computer opponent, for the match summary only. It lives in its own table so that no
        statistic, leaderboard or achievement sees it. Arguments as in insert_turn()."""
        d = [darts[i] if i < len(darts) else (None, None, None) for i in range(3)]
        pos = [{"x": p["x"], "y": p["y"]} if p else None for p in (positions or [])]
        with self._lock:
            self._conn.execute(
                "INSERT INTO bot_turns "
                "(match_id, player, leg, turn, remaining_before, score,"
                " is_bust, is_checkout, darts_count,"
                " dart1, dart1_val, dart1_rem,"
                " dart2, dart2_val, dart2_rem,"
                " dart3, dart3_val, dart3_rem, positions, created_at)"
                " VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (match_id, player, leg, turn, remaining_before, score,
                 int(is_bust), int(is_checkout), len(darts),
                 d[0][0], d[0][1], d[0][2],
                 d[1][0], d[1][1], d[1][2],
                 d[2][0], d[2][1], d[2][2], json.dumps(pos), _now_iso()),
            )
            self._conn.commit()

    def delete_last_bot_turn(self, match_id: str) -> dict | None:
        """Undo the most recent turn of the computer opponent. Returns {"leg"}, None when none is stored."""
        with self._lock:
            row = self._conn.execute(
                "SELECT id, leg FROM bot_turns WHERE match_id = ? ORDER BY id DESC LIMIT 1", (match_id,)).fetchone()
            if not row:
                return None
            self._conn.execute("DELETE FROM bot_turns WHERE id = ?", (row["id"],))
            self._conn.commit()
        return {"leg": row["leg"]}

    def bot_turn_counts(self, match_id: str, leg: int) -> dict:
        """{bot: number of turns stored in this leg}, to number the next turn."""
        with self._lock:
            rows = self._conn.execute(
                "SELECT player, MAX(turn) AS n FROM bot_turns WHERE match_id = ? AND leg = ? GROUP BY player",
                (match_id, leg)).fetchall()
        return {r["player"]: r["n"] for r in rows}

    def x01_match_summary(self, match_id: str) -> dict | None:
        """Everything the summary of a finished X01 match shows: per player the 3-dart average and the first-9
        average (the first three turns of each leg, busts count as 0), the turns in the order played with
        the fields hit and the remaining score after each, and the dart positions. None for an unknown match."""
        with self._lock:
            match = self._conn.execute(
                "SELECT match_id, started_at, ended_at, game_mode, points_start, players, winner"
                " FROM matches WHERE match_id = ?", (match_id,)).fetchone()
            if not match:
                return None
            cols = ("player, leg, turn, remaining_before, score, is_bust, is_checkout, darts_count,"
                    " dart1, dart2, dart3, dart1_rem, dart2_rem, dart3_rem, created_at")
            human = self._conn.execute(f"SELECT {cols}, 0 AS bot, NULL AS positions FROM turns WHERE match_id = ?",
                                       (match_id,)).fetchall()
            bots = self._conn.execute(f"SELECT {cols}, 1 AS bot, positions FROM bot_turns WHERE match_id = ?",
                                      (match_id,)).fetchall()
            pos = self._conn.execute(
                "SELECT player, leg, turn, dart_number, x, y FROM dart_positions"
                " WHERE match_id = ? AND game_mode = 'X01' AND corrected = 0", (match_id,)).fetchall()
            legs = self._conn.execute(
                "SELECT leg, winner FROM legs WHERE match_id = ? ORDER BY leg", (match_id,)).fetchall()
            colors = {r["name"]: r["color"] for r in self._conn.execute("SELECT name, color FROM players")}
        try:
            order = list(json.loads(match["players"] or "[]"))
        except (TypeError, ValueError):
            order = []
        rows = sorted(human + bots, key=lambda r: (r["leg"], r["created_at"] or ""))
        turns = []
        darts = {}
        stats = {}
        for r in rows:
            name = r["player"]
            fields = [r[k].upper() for k in ("dart1", "dart2", "dart3") if r[k]]
            rem = r["remaining_before"] if r["is_bust"] else next(
                (r[k] for k in ("dart3_rem", "dart2_rem", "dart1_rem") if r[k] is not None), r["remaining_before"])
            turns.append({"player": name, "leg": r["leg"], "turn": r["turn"], "score": r["score"],
                          "fields": fields, "is_bust": bool(r["is_bust"]), "is_checkout": bool(r["is_checkout"]),
                          "remaining_before": r["remaining_before"], "remaining": rem})
            st = stats.setdefault(name, {"score": 0, "darts": 0, "f9_score": 0, "f9_darts": 0, "turns": 0,
                                         "s60": 0, "s100": 0, "s140": 0, "s180": 0, "co_attempts": 0, "co_hits": 0,
                                         "highest_turn": 0, "highest_finish": 0, "busts": 0, "leg_darts": {}})
            st["score"] += r["score"]
            st["darts"] += r["darts_count"]
            st["turns"] += 1
            st["busts"] += int(bool(r["is_bust"]))
            st["highest_turn"] = max(st["highest_turn"], r["score"])
            band = ("s180" if r["score"] == 180 else "s140" if r["score"] >= 140 else "s100" if r["score"] >= 100
                    else "s60" if r["score"] >= 60 else None)
            if band:
                st[band] += 1
            st["leg_darts"][r["leg"]] = st["leg_darts"].get(r["leg"], 0) + r["darts_count"]
            before = (r["remaining_before"], r["dart1_rem"], r["dart2_rem"])
            attempts = sum(1 for n in range(r["darts_count"]) if _can_double_out(before[n]))
            st["co_attempts"] += attempts
            if r["is_checkout"]:
                st["co_hits"] += 1
                st["highest_finish"] = max(st["highest_finish"], r["score"])
            if r["turn"] <= 3:
                st["f9_score"] += r["score"]
                st["f9_darts"] += r["darts_count"]
            if r["bot"]:
                for p in json.loads(r["positions"] or "[]"):
                    if p:
                        darts.setdefault(name, []).append({"x": p["x"], "y": p["y"]})
        for r in pos:
            darts.setdefault(r["player"], []).append({"x": r["x"], "y": r["y"]})
        human_names = {r["player"] for r in human}
        # A win of a computer opponent is stored as no winner: the checkout turn names it.
        checkout_by = {r["leg"]: r["player"] for r in rows if r["is_checkout"]}
        legs = [{"leg": l["leg"], "winner": l["winner"] or checkout_by.get(l["leg"])} for l in legs]
        won = {}
        for l in legs:
            if l["winner"]:
                won[l["winner"]] = won.get(l["winner"], 0) + 1
        leaders = [n for n, c in won.items() if c == max(won.values())] if won else []
        winner = match["winner"] or (leaders[0] if len(leaders) == 1 else None)
        names = [n for n in order if n in stats] + [n for n in stats if n not in order]
        players = [{
            "name": n,
            "bot": n not in human_names,
            "turns": stats[n]["turns"],
            "score": stats[n]["score"],
            "avg3": round(stats[n]["score"] / stats[n]["darts"] * 3, 1) if stats[n]["darts"] else 0.0,
            "first9": round(stats[n]["f9_score"] / stats[n]["f9_darts"] * 3, 1) if stats[n]["f9_darts"] else None,
            "color": colors.get(n),
            "darts_thrown": stats[n]["darts"],
            "s60": stats[n]["s60"], "s100": stats[n]["s100"], "s140": stats[n]["s140"], "s180": stats[n]["s180"],
            "co_attempts": stats[n]["co_attempts"], "co_hits": stats[n]["co_hits"],
            "co_pct": round(stats[n]["co_hits"] / stats[n]["co_attempts"] * 100, 1) if stats[n]["co_attempts"] else None,
            "highest_turn": stats[n]["highest_turn"], "highest_finish": stats[n]["highest_finish"] or None,
            "busts": stats[n]["busts"],
            "best_leg_darts": min((stats[n]["leg_darts"][l["leg"]] for l in legs
                                   if l["winner"] == n and l["leg"] in stats[n]["leg_darts"]), default=None),
            "darts": darts.get(n, []),
        } for n in names]
        return {"match_id": match["match_id"], "started_at": match["started_at"], "ended_at": match["ended_at"],
                "points_start": match["points_start"], "winner": winner, "players": players,
                "legs": legs, "turns": turns}

    def _insert_positions(self, match_id, game_mode, player, leg, turn, fields_positions):
        """Caller holds the lock and commits. fields_positions: (field, position) per
        dart, in dart order; darts without a position are skipped."""
        for number, (field, pos) in enumerate(fields_positions, start=1):
            if not pos:
                continue
            self._conn.execute(
                "INSERT INTO dart_positions"
                " (match_id, game_mode, player, leg, turn, dart_number, field, x, y, entry, corrected)"
                " VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                (match_id, game_mode, player, leg, turn, number, field, pos["x"], pos["y"],
                 pos.get("entry"), int(_is_corrected(field, pos["x"], pos["y"], pos.get("entry")))))

    # ── Queries ───────────────────────────────────────────────────────────────

    def session_stats(self, match_id: str) -> dict:
        """Per-player stats dict for one match (queried from DB)."""
        with self._lock:
            rows = self._conn.execute(f"""
                SELECT player,
                    COUNT(*) as turns,
                    SUM(score) as total_score,
                    SUM(darts_count) as total_darts,
                    SUM(CASE WHEN score = 180 THEN 1 ELSE 0 END) as s180,
                    SUM(CASE WHEN score >= 140 AND score < 180 THEN 1 ELSE 0 END) as s140,
                    SUM(CASE WHEN score >= 100 AND score < 140 THEN 1 ELSE 0 END) as s100,
                    {_checkout_columns()}
                FROM turns WHERE match_id = ?
                GROUP BY player
            """, (match_id,)).fetchall()
        return {r["player"]: _row_stats(r) for r in rows}

    def all_players_stats(self) -> list:
        """Lifetime stats for every player that has ever played, excluding
        players flagged `hidden` (comparison/leaderboard views only — a
        direct player_stats() lookup still works for a hidden player)."""
        with self._lock:
            rows = self._conn.execute(f"""
                SELECT t.player as player,
                    COUNT(DISTINCT t.match_id) as sessions,
                    COUNT(*) as turns,
                    SUM(t.score) as total_score,
                    SUM(t.darts_count) as total_darts,
                    SUM(CASE WHEN t.turn <= 3 THEN t.score ELSE 0 END) as f9_score,
                    SUM(CASE WHEN t.turn <= 3 THEN t.darts_count ELSE 0 END) as f9_darts,
                    SUM(CASE WHEN t.score = 180 THEN 1 ELSE 0 END) as s180,
                    SUM(CASE WHEN t.score >= 140 AND t.score < 180 THEN 1 ELSE 0 END) as s140,
                    SUM(CASE WHEN t.score >= 100 AND t.score < 140 THEN 1 ELSE 0 END) as s100,
                    {_checkout_columns('t.')}
                FROM turns t
                LEFT JOIN players p ON p.name = t.player
                WHERE COALESCE(p.hidden, 0) = 0
                GROUP BY t.player
                ORDER BY sessions DESC, total_score DESC
            """).fetchall()
        return [{"player": r["player"], **_row_stats_full(r),
                 "first9": round(r["f9_score"] * 3.0 / r["f9_darts"], 1) if r["f9_darts"] else None}
                for r in rows]

    def leaderboard(self, metric: str, limit: int = 10) -> list:
        """Top-N players sorted by *metric* (desc). Valid metrics: avg3, s180, co_pct, total_score."""
        valid = {"avg3", "s180", "co_pct", "total_score"}
        if metric not in valid:
            raise ValueError(f"Invalid leaderboard metric: {metric!r}")
        rows = self.all_players_stats()
        rows.sort(key=lambda r: r.get(metric) or 0, reverse=True)
        return rows[:limit]

    def player_stats(self, player: str) -> dict | None:
        """Lifetime stats for a single player."""
        with self._lock:
            row = self._conn.execute(f"""
                SELECT COUNT(DISTINCT match_id) as sessions,
                    COUNT(*) as turns,
                    SUM(score) as total_score,
                    SUM(darts_count) as total_darts,
                    SUM(CASE WHEN score = 180 THEN 1 ELSE 0 END) as s180,
                    SUM(CASE WHEN score >= 140 AND score < 180 THEN 1 ELSE 0 END) as s140,
                    SUM(CASE WHEN score >= 100 AND score < 140 THEN 1 ELSE 0 END) as s100,
                    {_checkout_columns()}
                FROM turns WHERE player = ?
            """, (player,)).fetchone()
        if not row or not row["turns"]:
            return None
        return _row_stats_full(row)

    def x01_turn_counts(self, match_id: str, leg: int) -> dict:
        """{player: number of turns stored in this leg}, to number the next turn."""
        with self._lock:
            rows = self._conn.execute(
                "SELECT player, MAX(turn) AS n FROM turns WHERE match_id = ? AND leg = ? GROUP BY player",
                (match_id, leg)).fetchall()
        return {r["player"]: r["n"] for r in rows}

    def x01_session_accumulators(self, match_id: str) -> dict:
        """The counters the tracker keeps for the live statistics of a match, rebuilt from what is stored."""
        with self._lock:
            rows = self._conn.execute(f"""
                SELECT player,
                    COUNT(*) AS turns,
                    SUM(score) AS total_score,
                    SUM(darts_count) AS total_darts,
                    SUM(CASE WHEN score = 180 THEN 1 ELSE 0 END) AS s180,
                    SUM(CASE WHEN score >= 140 AND score < 180 THEN 1 ELSE 0 END) AS s140,
                    SUM(CASE WHEN score >= 100 AND score < 140 THEN 1 ELSE 0 END) AS s100,
                    {_checkout_columns()}
                FROM turns WHERE match_id = ? GROUP BY player""", (match_id,)).fetchall()
        return {r["player"]: {k: (r[k] or 0) for k in ("turns", "total_score", "total_darts", "s180", "s140",
                                                      "s100", "co_attempts", "co_hits")} for r in rows}

    def delete_last_x01_turn(self, match_id: str) -> dict | None:
        """Undo the most recently stored X01 turn of a match, with its dart positions. A turn that
        won a leg takes the leg out as well, and a match that this turn finished is open again.
        Returns {"player", "leg", "turn", "was_checkout"}, None when no turn is stored."""
        log.debug("DB write: delete_last_x01_turn match_id=%s", match_id)
        with self._lock:
            row = self._conn.execute(
                "SELECT id, player, leg, turn, is_checkout FROM turns WHERE match_id = ?"
                " ORDER BY id DESC LIMIT 1", (match_id,)).fetchone()
            if not row:
                return None
            self._conn.execute(
                "DELETE FROM dart_positions WHERE match_id = ? AND game_mode = 'X01'"
                " AND player = ? AND leg = ? AND turn = ?",
                (match_id, row["player"], row["leg"], row["turn"]))
            self._conn.execute("DELETE FROM turns WHERE id = ?", (row["id"],))
            if row["is_checkout"]:
                self._conn.execute("DELETE FROM legs WHERE match_id = ? AND leg = ?", (match_id, row["leg"]))
                self._conn.execute("UPDATE matches SET winner = NULL, ended_at = NULL WHERE match_id = ?",
                                   (match_id,))
            self._conn.commit()
        self._match_changed(match_id)
        return {"player": row["player"], "leg": row["leg"], "turn": row["turn"],
                "was_checkout": bool(row["is_checkout"])}

    def record_leg_win(self, match_id: str, leg: int, winner: str | None, decided: str | None = None):
        """Record which player won a leg (winner=None if unknown/abandoned). *decided*: `bull_off` for a leg that
        was decided after the max rounds instead of by a checkout; such a leg is no checkout and is left out of the
        best-leg statistics."""
        log.debug("DB write: record_leg_win match_id=%s leg=%s winner=%s decided=%s",
                  match_id, leg, winner, decided)
        with self._lock:
            self._conn.execute(
                "INSERT INTO legs (match_id, leg, winner, decided) VALUES (?, ?, ?, ?)",
                (match_id, leg, winner, decided),
            )
            self._conn.commit()

    def delete_last_x01_leg(self, match_id: str) -> int | None:
        """Undo record_leg_win() of the newest leg, when no turn belongs to it (a leg decided after the max rounds). A
        finished match is open again. Returns the number of the leg, None when there is none."""
        with self._lock:
            row = self._conn.execute(
                "SELECT leg FROM legs WHERE match_id = ? ORDER BY leg DESC LIMIT 1", (match_id,)).fetchone()
            if not row:
                return None
            self._conn.execute("DELETE FROM legs WHERE match_id = ? AND leg = ?", (match_id, row["leg"]))
            self._conn.execute("UPDATE matches SET winner = NULL, ended_at = NULL WHERE match_id = ?", (match_id,))
            self._conn.commit()
        self._match_changed(match_id)
        return row["leg"]

    def legs_won_by_player(self, match_id: str) -> dict:
        """Return {player_name: legs_won_count} for a match."""
        with self._lock:
            rows = self._conn.execute(
                "SELECT winner, COUNT(*) as n FROM legs WHERE match_id=?"
                " AND winner IS NOT NULL GROUP BY winner",
                (match_id,),
            ).fetchall()
        return {r["winner"]: r["n"] for r in rows}

    def _delete_plan(self, player: str) -> tuple:
        """(matches only this player is in, matches shared with others): the first are deleted, the second keep
        their numbers under a placeholder name. The caller holds the lock."""
        solo, shared = [], []
        for match_id in sorted(self._matches_of(player)):
            (shared if set(self._participants(match_id)) - {player} else solo).append(match_id)
        return solo, shared

    def delete_player_preview(self, player: str) -> dict:
        """What deleting `player` would do: {"matches_deleted", "matches_kept", "achievements"}."""
        with self._lock:
            solo, shared = self._delete_plan(player)
            return {"matches_deleted": len(solo), "matches_kept": len(shared),
                    "achievements": self._conn.execute(
                        "SELECT COUNT(*) FROM achievements_earned WHERE player = ?", (player,)).fetchone()[0]}

    def delete_player(self, player: str) -> dict:
        """Delete a player: the matches nobody else played are deleted, in the matches shared with others the player
        becomes "Deleted player" (numbered when there are several in one match) and keeps no dart positions, and the
        achievements and the player are removed. Unlike upsert_player(hidden=True) this cannot be undone; a copy
        of the database is made first. Returns the preview numbers and the "backup" file."""
        log.debug("DB write: delete_player player=%s", player)
        with self._lock:
            solo, shared = self._delete_plan(player)
            achievements = self._conn.execute(
                "SELECT COUNT(*) FROM achievements_earned WHERE player = ?", (player,)).fetchone()[0]
            backup = None
            if self.path not in ("", ":memory:"):
                backup = f"{self.path}.before-delete-{datetime.now(timezone.utc).strftime('%Y%m%d-%H%M%S')}"
                self._conn.commit()         # a copy waits forever for a transaction that is still open
                copy = sqlite3.connect(backup)
                try:
                    self._conn.backup(copy)
                finally:
                    copy.close()
            try:
                for match_id in solo:
                    self.delete_match_rows(match_id)
                for match_id in shared:
                    self._anonymise_in_match(match_id, player)
                self._anonymise_in_tournaments(player)
                self._conn.execute("DELETE FROM achievements_earned WHERE player = ?", (player,))
                self._conn.execute("DELETE FROM player_sounds WHERE player = ?", (player,))
                self._conn.execute("DELETE FROM players WHERE name = ?", (player,))
                self._conn.commit()
            except Exception:
                self._conn.rollback()
                raise
        log.info("Deleted player %s: %s matches deleted, %s kept as %s, %s achievements, backup %s",
                 player, len(solo), len(shared), DELETED_PLAYER, achievements, backup)
        return {"matches_deleted": len(solo), "matches_kept": len(shared), "achievements": achievements,
                "backup": backup}

    def _placeholder(self, taken) -> str:
        """The first of "Deleted player", "Deleted player 2", ... not in `taken`, as a hidden player so that
        rankings, the Players tab and achievements leave it out."""
        n = 1
        while (name := DELETED_PLAYER if n == 1 else f"{DELETED_PLAYER} {n}") in taken:
            n += 1
        self._conn.execute("INSERT OR IGNORE INTO players (name, created_at, hidden) VALUES (?, ?, 1)",
                           (name, _now_iso()))
        return name

    def _anonymise_in_match(self, match_id: str, player: str):
        """Rename `player` in one match; the caller holds the lock and commits."""
        c = self._conn
        name = self._placeholder(set(self._participants(match_id)))
        c.execute("DELETE FROM dart_positions WHERE match_id = ? AND player = ?", (match_id, player))
        for table in self._MERGE_TABLES + self._MERGE_RESULT_TABLES:
            c.execute(f"UPDATE {table} SET player = ? WHERE match_id = ? AND player = ?", (name, match_id, player))
        c.execute("UPDATE killer_events SET player = ? WHERE match_id = ? AND player = ?", (name, match_id, player))
        c.execute("UPDATE killer_events SET victim = ? WHERE match_id = ? AND victim = ?", (name, match_id, player))
        c.execute("UPDATE legs SET winner = ? WHERE match_id = ? AND winner = ?", (name, match_id, player))
        c.execute("UPDATE matches SET winner = ? WHERE match_id = ? AND winner = ?", (name, match_id, player))
        row = c.execute("SELECT players FROM matches WHERE match_id = ?", (match_id,)).fetchone()
        try:
            names = json.loads(row["players"] or "[]") if row else []
        except ValueError:
            names = []
        if player in names:
            c.execute("UPDATE matches SET players = ? WHERE match_id = ?",
                      (json.dumps([name if n == player else n for n in names]), match_id))

    def _anonymise_in_tournaments(self, player: str):
        """Rename `player` in the stored brackets; the caller holds the lock and commits."""
        for row in self._conn.execute("SELECT id, data FROM tournaments WHERE data LIKE ?",
                                      (f"%{json.dumps(player)[1:-1]}%",)).fetchall():
            try:
                data = json.loads(row["data"])
            except ValueError:
                continue
            if player not in set(_json_strings(data)):
                continue
            name = self._placeholder(set(_json_strings(data)))
            self._conn.execute("UPDATE tournaments SET data = ? WHERE id = ?",
                               (json.dumps(_json_rename(data, player, name)), row["id"]))

    # ── Merging two players ───────────────────────────────────────────────────

    # Tables with a plain `player` column that only needs the new name.
    _MERGE_TABLES = ("turns", "elimination_turns", "target_battle_turns", "field_training_games",
                     "field_training_turns", "checkout_training_games", "checkout_training_turns",
                     "black_belt_games", "black_belt_darts", "warm_up_games", "warm_up_darts", "killer_turns",
                     "cricket_turns", "dart_positions")
    # Tables with a row per player and match, one row for each player of a match.
    _MERGE_RESULT_TABLES = ("elimination_results", "target_battle_results", "killer_results", "match_sides")
    _MATCH_TABLES = ("turns", "elimination_turns", "elimination_results", "target_battle_turns",
                     "target_battle_results", "killer_turns", "killer_results", "field_training_games",
                     "checkout_training_games", "black_belt_games", "warm_up_games", "match_sides", "cricket_turns")

    def _matches_of(self, player):
        sql = " UNION ".join(f"SELECT match_id FROM {t} WHERE player = ?" for t in self._MATCH_TABLES)
        return {r[0] for r in self._conn.execute(sql, (player,) * len(self._MATCH_TABLES))}

    def _check_merge(self, source, target):
        """The reason two players cannot be merged, or None."""
        if source == target:
            return "pick two different players"
        for name in (source, target):
            if not self._conn.execute("SELECT 1 FROM players WHERE name = ?", (name,)).fetchone():
                return f"unknown player: {name}"
        shared = self._matches_of(source) & self._matches_of(target)
        if shared:
            return f"both players are in {len(shared)} of the same matches"
        return None

    def merge_preview(self, source, target):
        """What merging `source` into `target` would move: {"matches", "achievements"} or {"error"}."""
        with self._lock:
            problem = self._check_merge(source, target)
            if problem:
                return {"error": problem}
            return {
                "matches": len(self._matches_of(source)),
                "achievements": self._conn.execute(
                    "SELECT COUNT(*) FROM achievements_earned WHERE player = ?", (source,)).fetchone()[0],
            }

    def _move_player_rows(self, source: str, target: str):
        """Everything stored under the name `source` goes to `target`, the player `source` is removed; an
        achievement both earned is kept once, with the earlier date. The caller holds the lock and commits."""
        c = self._conn
        for table in self._MERGE_TABLES + self._MERGE_RESULT_TABLES:
            c.execute(f"UPDATE {table} SET player = ? WHERE player = ?", (target, source))
        c.execute("UPDATE killer_events SET player = ? WHERE player = ?", (target, source))
        c.execute("UPDATE killer_events SET victim = ? WHERE victim = ?", (target, source))
        c.execute("UPDATE legs SET winner = ? WHERE winner = ?", (target, source))
        c.execute("UPDATE matches SET winner = ? WHERE winner = ?", (target, source))
        for row in c.execute("SELECT match_id, players FROM matches WHERE players LIKE ?",
                             (f"%{json.dumps(source)[1:-1]}%",)).fetchall():
            try:
                names = json.loads(row["players"] or "[]")
            except ValueError:
                continue
            if source in names:
                merged = list(dict.fromkeys(target if n == source else n for n in names))
                c.execute("UPDATE matches SET players = ? WHERE match_id = ?",
                          (json.dumps(merged), row["match_id"]))
        for row in c.execute("SELECT id, achievement_id, tier, earned_at, match_id "
                             "FROM achievements_earned WHERE player = ?", (source,)).fetchall():
            twin = c.execute(
                "SELECT id, earned_at FROM achievements_earned "
                "WHERE player = ? AND achievement_id = ? AND tier = ?",
                (target, row["achievement_id"], row["tier"])).fetchone()
            if twin is None:
                c.execute("UPDATE achievements_earned SET player = ? WHERE id = ?", (target, row["id"]))
            else:
                if row["earned_at"] < twin["earned_at"]:
                    c.execute("UPDATE achievements_earned SET earned_at = ?, match_id = ? WHERE id = ?",
                              (row["earned_at"], row["match_id"], twin["id"]))
                c.execute("DELETE FROM achievements_earned WHERE id = ?", (row["id"],))
        c.execute("UPDATE players SET created_at = MIN(created_at, COALESCE("
                  "(SELECT created_at FROM players WHERE name = ?), created_at)) WHERE name = ?", (source, target))
        c.execute("DELETE FROM players WHERE name = ?", (source,))
        c.execute("UPDATE OR IGNORE player_sounds SET player = ? WHERE player = ?", (target, source))
        c.execute("DELETE FROM player_sounds WHERE player = ?", (source,))
        c.execute("UPDATE bot_turns SET player = ? WHERE player = ?", (target, source))
        for table, key, column in (("tournaments", "id", "data"), ("running_match", "mode", "data")):
            for row in c.execute(f"SELECT {key}, {column} FROM {table} WHERE {column} LIKE ?",
                                 (f"%{json.dumps(source)[1:-1]}%",)).fetchall():
                try:
                    data = json.loads(row[column])
                except ValueError:
                    continue
                if source in _json_strings(data):
                    c.execute(f"UPDATE {table} SET {column} = ? WHERE {key} = ?",
                              (json.dumps(_json_rename(data, source, target)), row[key]))

    def merge_players(self, source, target):
        """Move everything of `source` to `target` and remove `source`. The target keeps its name,
        color and hidden flag; an achievement both earned is kept once, with the earlier date. A copy
        of the database is made first. Returns {"matches", "achievements", "backup"} or {"error"}."""
        log.debug("DB write: merge_players source=%s target=%s", source, target)
        with self._lock:
            problem = self._check_merge(source, target)
            if problem:
                return {"error": problem}
            moved = {
                "matches": len(self._matches_of(source)),
                "achievements": self._conn.execute(
                    "SELECT COUNT(*) FROM achievements_earned WHERE player = ?", (source,)).fetchone()[0],
            }
            backup = f"{self.path}.before-merge-{datetime.now(timezone.utc).strftime('%Y%m%d-%H%M%S')}"
            self._conn.commit()         # a copy waits forever for a transaction that is still open
            copy = sqlite3.connect(backup)
            try:
                self._conn.backup(copy)
            finally:
                copy.close()
            try:
                self._move_player_rows(source, target)
                self._conn.commit()
            except Exception:
                self._conn.rollback()
                raise
        log.info("Merged player %s into %s: %s matches, %s achievements, backup %s",
                 source, target, moved["matches"], moved["achievements"], backup)
        return {**moved, "backup": backup}

    # ── Achievements ──────────────────────────────────────────────────────────

    def achievements_start(self) -> str:
        """Only matches that started at or after this time count for achievements."""
        with self._lock:
            return self._conn.execute(
                "SELECT value FROM achievements_meta WHERE key = 'start'").fetchone()[0]

    def achievements_meta(self, key: str) -> str | None:
        with self._lock:
            row = self._conn.execute("SELECT value FROM achievements_meta WHERE key = ?", (key,)).fetchone()
        return row[0] if row else None

    def set_achievements_meta(self, key: str, value: str):
        with self._lock:
            self._conn.execute("INSERT OR REPLACE INTO achievements_meta (key, value) VALUES (?, ?)", (key, value))
            self._conn.commit()

    def imported_match_ids(self) -> list:
        """The finished matches that were imported from another site, oldest first."""
        with self._lock:
            rows = self._conn.execute(
                "SELECT match_id FROM matches WHERE origin_id IS NOT NULL AND ended_at IS NOT NULL ORDER BY started_at").fetchall()
        return [r[0] for r in rows]

    def set_achievements_start(self, iso: str):
        with self._lock:
            self._conn.execute(
                "INSERT OR REPLACE INTO achievements_meta (key, value) VALUES ('start', ?)", (iso,))
            self._conn.commit()

    def match_row(self, match_id: str) -> dict | None:
        with self._lock:
            row = self._conn.execute(
                "SELECT m.match_id, m.game_mode, m.points_start, m.winner, m.started_at, m.ended_at,"
                " COALESCE(g.scoring, 'standard') AS scoring, f.counts AS ft_counts, f.field AS ft_field"
                " FROM matches m LEFT JOIN target_battle_games g ON g.match_id = m.match_id"
                " LEFT JOIN field_training_games f ON f.match_id = m.match_id"
                " WHERE m.match_id = ?", (match_id,)).fetchone()
        return dict(row) if row else None

    def match_participants(self, match_id: str) -> list:
        with self._lock:
            return self._participants(match_id)

    def _participants(self, match_id: str) -> list:
        """The players of a match; the caller holds the lock."""
        rows = self._conn.execute(
            "SELECT player FROM turns WHERE match_id = ?"
            " UNION SELECT player FROM elimination_turns WHERE match_id = ?"
            " UNION SELECT player FROM elimination_results WHERE match_id = ?"
            " UNION SELECT player FROM target_battle_turns WHERE match_id = ?"
            " UNION SELECT player FROM target_battle_results WHERE match_id = ?"
            " UNION SELECT player FROM killer_turns WHERE match_id = ?"
            " UNION SELECT player FROM killer_results WHERE match_id = ?"
            " UNION SELECT player FROM cricket_turns WHERE match_id = ?"
            " UNION SELECT player FROM match_sides WHERE match_id = ?"
            " UNION SELECT player FROM field_training_games WHERE match_id = ?"
            " UNION SELECT player FROM black_belt_games WHERE match_id = ?"
            " UNION SELECT player FROM warm_up_games WHERE match_id = ?",
            (match_id,) * 12).fetchall()
        return sorted(r[0] for r in rows)

    def player_final_matches(self, player: str, since: str) -> list:
        """Closed matches the player took part in that started at or after `since`, and the imported ones whenever
        they started, oldest first."""
        with self._lock:
            rows = self._conn.execute(
                "SELECT m.match_id, m.game_mode, m.points_start, m.winner, m.started_at, m.ended_at,"
                " COALESCE(g.scoring, 'standard') AS scoring, f.counts AS ft_counts, f.field AS ft_field"
                " FROM matches m LEFT JOIN target_battle_games g ON g.match_id = m.match_id"
                " LEFT JOIN field_training_games f ON f.match_id = m.match_id"
                " WHERE m.ended_at IS NOT NULL AND (m.started_at >= ? OR m.origin_id IS NOT NULL) AND ("
                " EXISTS (SELECT 1 FROM turns t WHERE t.match_id = m.match_id AND t.player = ?)"
                " OR EXISTS (SELECT 1 FROM elimination_turns e WHERE e.match_id = m.match_id AND e.player = ?)"
                " OR EXISTS (SELECT 1 FROM elimination_results r WHERE r.match_id = m.match_id AND r.player = ?)"
                " OR EXISTS (SELECT 1 FROM target_battle_turns b WHERE b.match_id = m.match_id AND b.player = ?)"
                " OR EXISTS (SELECT 1 FROM target_battle_results c WHERE c.match_id = m.match_id AND c.player = ?)"
                " OR EXISTS (SELECT 1 FROM killer_turns k WHERE k.match_id = m.match_id AND k.player = ?)"
                " OR EXISTS (SELECT 1 FROM killer_results l WHERE l.match_id = m.match_id AND l.player = ?)"
                " OR EXISTS (SELECT 1 FROM cricket_turns c WHERE c.match_id = m.match_id AND c.player = ?)"
                " OR EXISTS (SELECT 1 FROM match_sides s WHERE s.match_id = m.match_id AND s.player = ?)"
                " OR f.player = ?"
                " OR EXISTS (SELECT 1 FROM black_belt_games z WHERE z.match_id = m.match_id AND z.player = ?))"
                " ORDER BY m.started_at, m.match_id", (since,) + (player,) * 11).fetchall()
        return [dict(r) for r in rows]

    def turns_for_achievements(self, match_id: str, player: str, game_mode: str) -> list:
        """The player's turns of a match as {number, score, is_bust, darts}. `darts` are the
        field names that can be trusted: all stored X01 darts, and for Elimination and Target
        Battle the stored darts except those of a turn whose total was corrected (a dart set
        by a correction counts, its field is known). A Target Battle turn also has its target,
        its round and whether it belongs to a tiebreak."""
        with self._lock:
            if game_mode == "Target Battle":
                turn_rows = self._conn.execute(
                    "SELECT round_no, target, tiebreak, score FROM target_battle_turns"
                    " WHERE match_id = ? AND player = ? ORDER BY id", (match_id, player)).fetchall()
                dart_rows = self._conn.execute(
                    "SELECT turn, field FROM dart_positions WHERE match_id = ? AND player = ?"
                    " AND game_mode = 'Target Battle' AND misread = 0 ORDER BY turn, dart_number",
                    (match_id, player)).fetchall()
                fields = {}
                for r in dart_rows:
                    fields.setdefault(r["turn"], []).append((r["field"] or "").upper())
                return [{"number": n, "score": r["score"], "is_bust": False, "darts": tuple(fields.get(n, ())),
                         "target": r["target"], "round_no": r["round_no"], "tiebreak": bool(r["tiebreak"])}
                        for n, r in enumerate(turn_rows, start=1)]
            if game_mode == "Field Training":
                turn_rows = self._conn.execute(
                    "SELECT t.score, g.field FROM field_training_turns t"
                    " JOIN field_training_games g ON g.match_id = t.match_id"
                    " WHERE t.match_id = ? AND t.player = ? ORDER BY t.id", (match_id, player)).fetchall()
                dart_rows = self._conn.execute(
                    "SELECT turn, field FROM dart_positions WHERE match_id = ? AND player = ?"
                    " AND game_mode = 'Field Training' AND misread = 0 ORDER BY turn, dart_number",
                    (match_id, player)).fetchall()
                fields = {}
                for r in dart_rows:
                    fields.setdefault(r["turn"], []).append((r["field"] or "").upper())
                return [{"number": n, "score": r["score"], "is_bust": False, "darts": tuple(fields.get(n, ())),
                         "target": r["field"]} for n, r in enumerate(turn_rows, start=1)]
            if game_mode == "Elimination":
                rows = self._conn.execute(
                    "SELECT turn, field FROM dart_positions WHERE match_id = ? AND player = ?"
                    " AND game_mode = ? AND misread = 0 ORDER BY turn, dart_number",
                    (match_id, player, game_mode)).fetchall()
                turns = {}
                for r in rows:
                    turns.setdefault(r["turn"], []).append((r["field"] or "").upper())
                return [{"number": n, "score": None, "is_bust": False, "darts": tuple(d)}
                        for n, d in sorted(turns.items())]
            rows = self._conn.execute(
                "SELECT turn, leg, score, is_bust, is_checkout, remaining_before, dart1, dart2, dart3,"
                " created_at FROM turns WHERE match_id = ? AND player = ? ORDER BY id",
                (match_id, player)).fetchall()
        return [{"number": r["turn"], "score": r["score"], "is_bust": bool(r["is_bust"]),
                 "darts": tuple(d.upper() for d in (r["dart1"], r["dart2"], r["dart3"]) if d),
                 "is_checkout": bool(r["is_checkout"]), "remaining_before": r["remaining_before"],
                 "leg": r["leg"], "at": r["created_at"]}
                for r in rows]

    def x01_turn_rows(self, match_id: str) -> list:
        """Every turn of every player of an X01 match, in the order played."""
        with self._lock:
            rows = self._conn.execute(
                "SELECT player, leg, remaining_before, score, is_bust, is_checkout FROM turns"
                " WHERE match_id = ? ORDER BY id", (match_id,)).fetchall()
        return [{"player": r["player"], "leg": r["leg"], "remaining_before": r["remaining_before"],
                 "score": r["score"], "is_bust": bool(r["is_bust"]), "is_checkout": bool(r["is_checkout"])}
                for r in rows]

    def elimination_turn_rows(self, match_id: str) -> list:
        """Every turn of an Elimination match, in the order played: player, score, `to_beat`
        (what the turn had to beat, 0 with a freipass), freipass, passed and lives_before."""
        with self._lock:
            rows = self._conn.execute(
                "SELECT player, score, target, freipass, passed, lives_before FROM elimination_turns"
                " WHERE match_id = ? ORDER BY id", (match_id,)).fetchall()
        return [{"player": r["player"], "score": r["score"], "to_beat": r["target"] or 0,
                 "freipass": bool(r["freipass"]), "passed": bool(r["passed"]),
                 "lives_before": r["lives_before"]} for r in rows]

    def elimination_results(self, match_id: str) -> list:
        """The result of an Elimination match: player, placement and, for the winner, the lives left."""
        with self._lock:
            rows = self._conn.execute(
                "SELECT player, placement, lives_left FROM elimination_results WHERE match_id = ?"
                " ORDER BY placement, player", (match_id,)).fetchall()
        return [dict(r) for r in rows]

    def target_battle_results(self, match_id: str) -> list:
        """The result of a Target Battle game: player, placement and total of everybody."""
        with self._lock:
            rows = self._conn.execute(
                "SELECT player, placement, score FROM target_battle_results WHERE match_id = ?"
                " ORDER BY placement, player", (match_id,)).fetchall()
        return [dict(r) for r in rows]

    def target_battle_turn_rows(self, match_id: str) -> list:
        """Every turn of a Target Battle game, of every player, in the order they were played."""
        with self._lock:
            rows = self._conn.execute(
                "SELECT player, round_no, tiebreak, score FROM target_battle_turns"
                " WHERE match_id = ? ORDER BY id", (match_id,)).fetchall()
        return [{"player": r["player"], "round_no": r["round_no"], "tiebreak": bool(r["tiebreak"]),
                 "score": r["score"]} for r in rows]

    def achievement_distribution(self, since: str) -> tuple:
        """(number of players, {(achievement_id, tier): number who earned it}). The players
        are the visible ones with a closed match that started at or after `since` or was imported."""
        with self._lock:
            players = self._conn.execute(
                "SELECT COUNT(DISTINCT p.player) FROM ("
                " SELECT player, match_id FROM turns"
                " UNION SELECT player, match_id FROM elimination_turns"
                " UNION SELECT player, match_id FROM elimination_results"
                " UNION SELECT player, match_id FROM target_battle_turns"
                " UNION SELECT player, match_id FROM target_battle_results"
                " UNION SELECT player, match_id FROM killer_turns"
                " UNION SELECT player, match_id FROM killer_results"
                " UNION SELECT player, match_id FROM field_training_games WHERE counts = 1"
                " UNION SELECT player, match_id FROM black_belt_games"
                " UNION SELECT player, match_id FROM warm_up_games) p"
                " JOIN matches m ON m.match_id = p.match_id"
                " WHERE m.ended_at IS NOT NULL AND (m.started_at >= ? OR m.origin_id IS NOT NULL)"
                " AND p.player NOT IN (SELECT name FROM players WHERE hidden = 1)",
                (since,)).fetchone()[0]
            rows = self._conn.execute(
                "SELECT achievement_id, tier, COUNT(*) FROM achievements_earned"
                " WHERE player NOT IN (SELECT name FROM players WHERE hidden = 1)"
                " GROUP BY achievement_id, tier").fetchall()
        return players, {(r[0], r[1]): r[2] for r in rows}

    def earned_rows(self, player: str, achievement_id: str) -> list:
        with self._lock:
            rows = self._conn.execute(
                "SELECT id, tier, earned_at, match_id FROM achievements_earned"
                " WHERE player = ? AND achievement_id = ? ORDER BY tier",
                (player, achievement_id)).fetchall()
        return [dict(r) for r in rows]

    def earned_for_player(self, player: str) -> list:
        with self._lock:
            rows = self._conn.execute(
                "SELECT achievement_id, tier, earned_at, match_id FROM achievements_earned"
                " WHERE player = ? ORDER BY earned_at, id", (player,)).fetchall()
        return [dict(r) for r in rows]

    def earned_from_match(self, match_id: str) -> list:
        """(player, achievement id) of everything that was earned in this match."""
        with self._lock:
            rows = self._conn.execute(
                "SELECT player, achievement_id FROM achievements_earned WHERE match_id = ?",
                (match_id,)).fetchall()
        return [(r["player"], r["achievement_id"]) for r in rows]

    def earned_in_match(self, match_id: str) -> list:
        """What was earned in a finished match, oldest first: [{player, achievement_id, tier, earned_at}]; nothing
        for an unknown match and for one that is not finished."""
        with self._lock:
            rows = self._conn.execute(
                "SELECT e.player, e.achievement_id, e.tier, e.earned_at FROM achievements_earned e"
                " JOIN matches m ON m.match_id = e.match_id"
                " WHERE e.match_id = ? AND m.ended_at IS NOT NULL ORDER BY e.earned_at, e.id",
                (match_id,)).fetchall()
        return [dict(r) for r in rows]

    def add_earned(self, player: str, achievement_id: str, tier: int, match_id: str | None):
        log.debug("DB write: add_earned player=%s achievement=%s tier=%s match_id=%s",
                  player, achievement_id, tier, match_id)
        with self._lock:
            self._ensure_player(player)
            self._conn.execute(
                "INSERT OR IGNORE INTO achievements_earned"
                " (player, achievement_id, tier, earned_at, match_id) VALUES (?, ?, ?, ?, ?)",
                (player, achievement_id, tier, _now_iso(), match_id))
            self._conn.commit()

    def replace_earned(self, player: str, rows: list):
        """Everything a player earned, at once: (achievement id, tier, match id, time) each."""
        with self.transaction() as c:
            c.execute("DELETE FROM achievements_earned WHERE player = ?", (player,))
            c.executemany("INSERT INTO achievements_earned (player, achievement_id, tier, match_id, earned_at)"
                          " VALUES (?, ?, ?, ?, ?)", [(player, *row) for row in rows])

    def set_earned_match(self, row_id: int, match_id: str):
        with self._lock:
            self._conn.execute(
                "UPDATE achievements_earned SET match_id = ? WHERE id = ?", (match_id, row_id))
            self._conn.commit()

    def delete_earned(self, row_id: int):
        log.debug("DB write: delete_earned id=%s", row_id)
        with self._lock:
            self._conn.execute("DELETE FROM achievements_earned WHERE id = ?", (row_id,))
            self._conn.commit()

    def recent_matches(self, limit: int = 20, mode: str | None = None) -> list:
        """Newest first. `mode` ("x01" or "elimination") restricts which game mode
        counts toward the limit; None returns both."""
        mode_sql = {
            "x01": f" AND COALESCE(game_mode, '') NOT IN {_OTHER_MODES_SQL}",
            "elimination": " AND game_mode = 'Elimination'",
            "target_battle": " AND game_mode = 'Target Battle'",
            "killer": " AND game_mode = 'Killer'",
            "cricket": " AND game_mode = 'Cricket'",
            "field_training": " AND game_mode = 'Field Training'",
            "black_belt": " AND game_mode = 'Black Belt'",
            "warm_up": " AND game_mode = 'Warm-up'",
            "checkout_training": " AND game_mode = 'Checkout Training'",
        }.get(mode, "")
        with self._lock:
            rows = self._conn.execute(
                "SELECT match_id, started_at, ended_at, game_mode, points_start, players"
                " FROM matches"
                " WHERE (EXISTS (SELECT 1 FROM turns WHERE turns.match_id = matches.match_id)"
                "    OR EXISTS (SELECT 1 FROM elimination_turns WHERE elimination_turns.match_id = matches.match_id)"
                "    OR EXISTS (SELECT 1 FROM target_battle_turns WHERE target_battle_turns.match_id = matches.match_id)"
                "    OR EXISTS (SELECT 1 FROM killer_turns WHERE killer_turns.match_id = matches.match_id)"
                "    OR EXISTS (SELECT 1 FROM cricket_turns WHERE cricket_turns.match_id = matches.match_id)"
                "    OR EXISTS (SELECT 1 FROM field_training_turns"
                "               WHERE field_training_turns.match_id = matches.match_id)"
                "    OR EXISTS (SELECT 1 FROM black_belt_darts WHERE black_belt_darts.match_id = matches.match_id)"
                "    OR EXISTS (SELECT 1 FROM warm_up_darts WHERE warm_up_darts.match_id = matches.match_id)"
                "    OR EXISTS (SELECT 1 FROM checkout_training_turns"
                "               WHERE checkout_training_turns.match_id = matches.match_id))"
                + mode_sql +
                " ORDER BY started_at DESC LIMIT ?",
                (limit,),
            ).fetchall()
        result = []
        for r in rows:
            mid = r["match_id"]
            with self._lock:
                leg_rows = self._conn.execute(
                    "SELECT winner, COUNT(*) as n FROM legs"
                    " WHERE match_id=? AND winner IS NOT NULL GROUP BY winner",
                    (mid,),
                ).fetchall()
                total_row = self._conn.execute(
                    "SELECT COUNT(*) as n FROM legs WHERE match_id=?", (mid,)
                ).fetchone()
            scoring = None
            field = None
            backwards = None
            kinds = None
            checkout_range = None
            if r["game_mode"] == "Field Training":
                with self._lock:
                    setup = self._conn.execute(
                        "SELECT field FROM field_training_games WHERE match_id = ?", (mid,)).fetchone()
                field = setup["field"] if setup else None
            if r["game_mode"] == "Checkout Training":
                with self._lock:
                    setup = self._conn.execute(
                        "SELECT low, high FROM checkout_training_games WHERE match_id = ?", (mid,)).fetchone()
                checkout_range = [setup["low"], setup["high"]] if setup else None
            if r["game_mode"] == "Black Belt":
                with self._lock:
                    setup = self._conn.execute(
                        "SELECT backwards FROM black_belt_games WHERE match_id = ?", (mid,)).fetchone()
                backwards = bool(setup["backwards"]) if setup else False
            if r["game_mode"] == "Warm-up":
                with self._lock:
                    setup = self._conn.execute(
                        "SELECT kinds FROM warm_up_games WHERE match_id = ?", (mid,)).fetchone()
                kinds = [k for k in (setup["kinds"] if setup else "").split(",") if k]
            if r["game_mode"] == "Target Battle":
                with self._lock:
                    setup = self._conn.execute(
                        "SELECT scoring FROM target_battle_games WHERE match_id = ?", (mid,)).fetchone()
                scoring = setup["scoring"] if setup else "standard"
            result.append({
                "match_id":    mid,
                "scoring":     scoring,
                "field":       field,
                "backwards":   backwards,
                "kinds":       kinds,
                "range":       checkout_range,
                "started_at":  r["started_at"],
                "ended_at":    r["ended_at"],
                "game_mode":   r["game_mode"],
                "points_start": r["points_start"],
                "players":     json.loads(r["players"] or "[]"),
                "legs_won":    {row["winner"]: row["n"] for row in leg_rows},
                "legs_total":  total_row["n"] if total_row else 0,
            })
        return result

    def match_elimination_stats(self, match_id: str) -> dict:
        """Per-player result of one Elimination match, best placement first:
        `placement`/`lives_left` are None for a match that never finished."""
        with self._lock:
            results = self._conn.execute(
                "SELECT player, placement, lives_left FROM elimination_results"
                " WHERE match_id = ?", (match_id,)
            ).fetchall()
            turns = self._conn.execute(
                "SELECT player, COUNT(*) as turns, AVG(darts_count) as avg_darts"
                " FROM elimination_turns WHERE match_id = ? GROUP BY player", (match_id,)
            ).fetchall()
        by_player = {
            r["player"]: {"placement": r["placement"], "lives_left": r["lives_left"],
                          "turns": 0, "avg_darts_per_turn": None}
            for r in results
        }
        for r in turns:
            entry = by_player.setdefault(
                r["player"],
                {"placement": None, "lives_left": None, "turns": 0, "avg_darts_per_turn": None},
            )
            entry["turns"] = r["turns"]
            entry["avg_darts_per_turn"] = round(r["avg_darts"], 2)
        ordered = sorted(
            by_player.items(),
            key=lambda kv: (kv[1]["placement"] is None, kv[1]["placement"] or 0, kv[0]),
        )
        return dict(ordered)

    def match_stats(self, match_id: str) -> dict:
        """Per-player stats dict for one specific match (for the Stats tab).
        Elimination matches return their own shape, see
        `match_elimination_stats()`."""
        with self._lock:
            mode_row = self._conn.execute(
                "SELECT game_mode FROM matches WHERE match_id = ?", (match_id,)
            ).fetchone()
        if mode_row and mode_row["game_mode"] == "Elimination":
            return self.match_elimination_stats(match_id)
        if mode_row and mode_row["game_mode"] == "Target Battle":
            return self.match_target_battle_stats(match_id)
        if mode_row and mode_row["game_mode"] == "Killer":
            return self.match_killer_stats(match_id)
        if mode_row and mode_row["game_mode"] == "Cricket":
            return self.match_cricket_stats(match_id)
        if mode_row and mode_row["game_mode"] == "Field Training":
            return self.match_field_training_stats(match_id)
        if mode_row and mode_row["game_mode"] == "Black Belt":
            return self.match_black_belt_stats(match_id)
        if mode_row and mode_row["game_mode"] == "Warm-up":
            return self.match_warm_up_stats(match_id)
        if mode_row and mode_row["game_mode"] == "Checkout Training":
            return self.match_checkout_training_stats(match_id)
        with self._lock:
            rows = self._conn.execute(f"""
                SELECT player,
                    COUNT(*) as turns,
                    SUM(score) as total_score,
                    SUM(darts_count) as total_darts,
                    SUM(CASE WHEN score = 180 THEN 1 ELSE 0 END) as s180,
                    SUM(CASE WHEN score >= 140 AND score < 180 THEN 1 ELSE 0 END) as s140,
                    SUM(CASE WHEN score >= 100 AND score < 140 THEN 1 ELSE 0 END) as s100,
                    {_checkout_columns()}
                FROM turns WHERE match_id = ?
                GROUP BY player
            """, (match_id,)).fetchall()
        return {r["player"]: _row_stats_full(r) for r in rows}

    # ── Advanced per-player dashboard ────────────────────────────────────────

    def player_activity(self, player: str, mode: str = "all") -> dict:
        """Total darts/games/playtime/walking-distance for one game mode, or
        X01 + Elimination together."""
        tables = _TURN_TABLES[mode]
        darts = " + ".join(f"COALESCE((SELECT SUM(darts_count) FROM {t} WHERE player = ?), 0)" for t in tables)
        walks = " + ".join(f"COALESCE((SELECT COUNT(*) FROM {t} WHERE player = ?), 0)" for t in tables)
        match_ids = " UNION ".join(f"SELECT match_id FROM {t} WHERE player = ?" for t in tables)
        with self._lock:
            row = self._conn.execute(f"""
                SELECT
                    ({darts}) as total_darts,
                    ({walks}) as total_walks,
                    (SELECT COUNT(DISTINCT match_id) FROM ({match_ids})) as total_games,
                    (SELECT COALESCE(SUM((julianday(ended_at) - julianday(started_at)) * 24), 0)
                     FROM matches
                     WHERE ended_at IS NOT NULL AND match_id IN ({match_ids})) as total_playtime_hours
            """, (player,) * (4 * len(tables))).fetchone()
        walks = row["total_walks"] or 0
        return {
            "total_darts": row["total_darts"] or 0,
            "total_games": row["total_games"] or 0,
            "total_playtime_hours": round(row["total_playtime_hours"] or 0.0, 2),
            "total_distance_km": round(walks * 4.74 / 1000, 2),
        }

    def player_activity_by_date(self, player: str, mode: str = "all") -> list:
        """[{date, darts, minutes}, ...] — one calendar day per match's start date."""
        tables = _TURN_TABLES[mode]
        darts_union = " UNION ALL ".join(f"SELECT match_id, darts_count as darts FROM {t} WHERE player = ?" for t in tables)
        match_ids = " UNION ".join(f"SELECT match_id FROM {t} WHERE player = ?" for t in tables)
        with self._lock:
            darts_rows = self._conn.execute(f"""
                SELECT DATE(m.started_at) as date, SUM(darts) as darts FROM (
                    {darts_union}
                ) x JOIN matches m ON m.match_id = x.match_id
                GROUP BY DATE(m.started_at)
            """, (player,) * len(tables)).fetchall()
            minutes_rows = self._conn.execute(f"""
                SELECT DATE(m.started_at) as date,
                       SUM((julianday(m.ended_at) - julianday(m.started_at)) * 1440) as minutes
                FROM matches m
                WHERE m.ended_at IS NOT NULL AND m.match_id IN ({match_ids})
                GROUP BY DATE(m.started_at)
            """, (player,) * len(tables)).fetchall()
        by_date = {}
        for r in darts_rows:
            by_date.setdefault(r["date"], {"date": r["date"], "darts": 0, "minutes": 0.0})
            by_date[r["date"]]["darts"] = r["darts"] or 0
        for r in minutes_rows:
            by_date.setdefault(r["date"], {"date": r["date"], "darts": 0, "minutes": 0.0})
            by_date[r["date"]]["minutes"] = round(r["minutes"] or 0.0, 1)
        return [by_date[d] for d in sorted(by_date)]

    def player_performance_summary(self, player: str) -> dict:
        """Best 3-dart average (per match), fewest-darts leg won, best checkout,
        total 180s — X01 only (Elimination has no 3-dart-average/leg concept)."""
        with self._lock:
            match_rows = self._conn.execute("""
                SELECT SUM(score) as total_score, SUM(darts_count) as total_darts
                FROM turns WHERE player = ? GROUP BY match_id
                HAVING total_darts > 0
            """, (player,)).fetchall()
            leg_row = self._conn.execute("""
                SELECT MIN(darts) as darts FROM (
                    SELECT SUM(t.darts_count) as darts
                    FROM turns t JOIN legs l ON l.match_id = t.match_id AND l.leg = t.leg
                    WHERE l.winner = ? AND t.player = ? AND l.decided IS NULL
                    GROUP BY t.match_id, t.leg
                )
            """, (player, player)).fetchone()
            leg_501_row = self._conn.execute("""
                SELECT MIN(darts) as darts FROM (
                    SELECT SUM(t.darts_count) as darts
                    FROM turns t
                    JOIN legs l ON l.match_id = t.match_id AND l.leg = t.leg
                    JOIN matches m ON m.match_id = t.match_id
                    WHERE l.winner = ? AND t.player = ? AND m.points_start = 501 AND l.decided IS NULL
                    GROUP BY t.match_id, t.leg
                )
            """, (player, player)).fetchone()
            co_row = self._conn.execute(
                "SELECT MAX(score) as best FROM turns WHERE player = ? AND is_checkout = 1",
                (player,),
            ).fetchone()
            s180_row = self._conn.execute(
                "SELECT SUM(CASE WHEN score = 180 THEN 1 ELSE 0 END) as n FROM turns WHERE player = ?",
                (player,),
            ).fetchone()
        best_avg3 = 0.0
        for r in match_rows:
            td = r["total_darts"] or 0
            if td:
                best_avg3 = max(best_avg3, (r["total_score"] or 0) / td * 3)
        return {
            "best_avg3": round(best_avg3, 1),
            "best_leg_darts": leg_row["darts"] if leg_row and leg_row["darts"] is not None else None,
            "best_leg_501_darts": leg_501_row["darts"] if leg_501_row and leg_501_row["darts"] is not None else None,
            "best_checkout": co_row["best"] if co_row and co_row["best"] is not None else None,
            "total_180s": s180_row["n"] or 0 if s180_row else 0,
        }

    def player_score_histogram(self, player: str) -> dict:
        """How often each turn score came up, in bins of ten points (0-9, 10-19, ...,
        170-179, 180), with the 3-dart average. Busts count as the turns they are."""
        with self._lock:
            rows = self._conn.execute(
                "SELECT score / 10 as bin, COUNT(*) as n FROM turns WHERE player = ? GROUP BY bin",
                (player,),
            ).fetchall()
            total = self._conn.execute(
                "SELECT COUNT(*) as turns, SUM(score) as score, SUM(darts_count) as darts"
                " FROM turns WHERE player = ?", (player,),
            ).fetchone()
        bins = [0] * 19
        for r in rows:
            bins[min(r["bin"], 18)] += r["n"]
        return {
            "bins": bins,
            "turns": total["turns"] or 0,
            "avg3": round(total["score"] * 3.0 / total["darts"], 1) if total["darts"] else None,
        }

    # Starting scores of a turn, grouped to see where busts happen (the labels are shown as they are).
    _BUST_BANDS = (("≤ 10", 0, 10), ("11–20", 11, 20), ("21–30", 21, 30), ("31–40", 31, 40),
                   ("41–60", 41, 60), ("61–100", 61, 100), ("101–170", 101, 170), ("> 170", 171, None))

    def player_bust_by_remaining(self, player: str) -> dict:
        """Turns and busts by the score a turn started on, in fixed bands, plus the totals."""
        with self._lock:
            rows = self._conn.execute(
                "SELECT remaining_before as remaining, is_bust FROM turns WHERE player = ?", (player,)
            ).fetchall()
        bands = [{"label": label, "turns": 0, "busts": 0} for label, _, _ in self._BUST_BANDS]
        for r in rows:
            for band, (_, low, high) in zip(bands, self._BUST_BANDS):
                if r["remaining"] >= low and (high is None or r["remaining"] <= high):
                    band["turns"] += 1
                    band["busts"] += 1 if r["is_bust"] else 0
                    break
        return {"bands": bands, "turns": len(rows), "busts": sum(b["busts"] for b in bands)}

    def player_dart_hits(self, player: str) -> dict:
        """Where this player's darts went, from the recorded dart fields: hits per
        field on the board (`S20`, `D16`, `T19`, `25`, `BULL`), misses per sector (the
        darts that landed outside the scoring area next to that number, `M11`), and the
        misses without any sector."""
        fields, misses, no_sector, darts = {}, {}, 0, 0
        with self._lock:
            rows = self._conn.execute(
                "SELECT dart1, dart2, dart3 FROM turns WHERE player = ?", (player,)).fetchall()
        for row in rows:
            for raw in row:
                if not raw:
                    continue
                darts += 1
                field = raw.upper()
                miss = re.fullmatch(r"M(\d{1,2})", field)
                if miss:
                    misses[miss.group(1)] = misses.get(miss.group(1), 0) + 1
                elif field == "MISS":
                    no_sector += 1
                else:
                    fields[field] = fields.get(field, 0) + 1
        return {"darts": darts, "fields": fields, "misses": misses, "no_sector_misses": no_sector}

    def player_dart_positions(self, player: str, mode: str = "x01", limit: int = 3000) -> dict:
        """Where this player's darts landed, newest `limit` darts: `darts` as {x, y, field},
        unit = outer edge of the double ring, y up. Darts set by a correction are not
        listed, they only count in `corrected`. `total` is everything recorded."""
        where = "game_mode = 'Elimination'" if mode == "elimination" else f"game_mode NOT IN {_OTHER_MODES_SQL}"
        with self._lock:
            rows = self._conn.execute(
                f"SELECT x, y, field, corrected FROM dart_positions WHERE player = ? AND {where}"
                " ORDER BY id DESC LIMIT ?", (player, limit)).fetchall()
            total = self._conn.execute(
                f"SELECT COUNT(*) FROM dart_positions WHERE player = ? AND {where}", (player,)).fetchone()[0]
        return {
            "darts": [{"x": round(r["x"], 4), "y": round(r["y"], 4), "field": r["field"]}
                      for r in rows if not r["corrected"]],
            "corrected": sum(1 for r in rows if r["corrected"]),
            "total": total,
        }

    def player_avg_by_match(self, player: str) -> list:
        """The 3-dart average and the first-9 average (the first three turns of each leg) of each match the
        player threw darts in, oldest first."""
        with self._lock:
            rows = self._conn.execute("""
                SELECT t.match_id as match_id, m.started_at as started_at, m.points_start as points_start,
                       SUM(t.score) as score, SUM(t.darts_count) as darts,
                       SUM(CASE WHEN t.turn <= 3 THEN t.score ELSE 0 END) as f9_score,
                       SUM(CASE WHEN t.turn <= 3 THEN t.darts_count ELSE 0 END) as f9_darts
                FROM turns t JOIN matches m ON m.match_id = t.match_id
                WHERE t.player = ?
                GROUP BY t.match_id HAVING SUM(t.darts_count) > 0
                ORDER BY m.started_at
            """, (player,)).fetchall()
        return [
            {"match_id": r["match_id"], "started_at": r["started_at"], "points_start": r["points_start"],
             "darts": r["darts"], "avg3": round(r["score"] * 3.0 / r["darts"], 1),
             "first9": round(r["f9_score"] * 3.0 / r["f9_darts"], 1) if r["f9_darts"] else None}
            for r in rows
        ]

    def player_checkout_by_match(self, player: str) -> list:
        """Checkout % of each match, oldest first: hits over the darts thrown at a score a
        double can finish. Matches without such a dart are left out."""
        with self._lock:
            rows = self._conn.execute(f"""
                SELECT t.match_id as match_id, m.started_at as started_at,
                       SUM({_checkout_exprs('t.')[0]}) as attempts,
                       SUM({_checkout_exprs('t.')[1]}) as hits
                FROM turns t JOIN matches m ON m.match_id = t.match_id
                WHERE t.player = ?
                GROUP BY t.match_id HAVING attempts > 0
                ORDER BY m.started_at
            """, (player,)).fetchall()
        return [
            {"match_id": r["match_id"], "started_at": r["started_at"], "attempts": r["attempts"],
             "hits": r["hits"], "co_pct": round(r["hits"] / r["attempts"] * 100, 1)}
            for r in rows
        ]

    def player_win_loss(self, player: str, mode: str = "all") -> dict:
        """Wins vs losses among decided (winner set) matches this player was
        in — excludes solo X01 matches, same as x01_win_counts()."""
        tables = _TURN_TABLES[mode]
        match_ids = " UNION ".join(f"SELECT match_id FROM {t} WHERE player = ?" for t in tables)
        with self._lock:
            rows = self._conn.execute(f"""
                SELECT winner FROM matches m
                WHERE winner IS NOT NULL AND match_id IN ({match_ids})
                AND NOT ({_SOLO_X01_SQL})
            """, (player,) * len(tables)).fetchall()
        wins = sum(1 for r in rows if r["winner"] == player)
        return {"wins": wins, "losses": len(rows) - wins}

    def player_elimination_stats(self, player: str) -> dict:
        """Elimination-only numbers: finished games, how they placed, and the
        average darts per recorded turn. `games` counts games with a recorded
        result, so a match that was abandoned before finishing isn't included."""
        with self._lock:
            rows = self._conn.execute(
                "SELECT placement, COUNT(*) as n FROM elimination_results"
                " WHERE player = ? GROUP BY placement", (player,)
            ).fetchall()
            avg_row = self._conn.execute(
                "SELECT AVG(darts_count) as avg_darts FROM elimination_turns WHERE player = ?",
                (player,),
            ).fetchone()
        return _elimination_summary({r["placement"]: r["n"] for r in rows}, avg_row["avg_darts"])

    def all_elimination_stats(self) -> list:
        """Lifetime Elimination numbers per player, same fields as
        player_elimination_stats plus the name and `expected_wins`: the wins a
        player would have by chance, i.e. 1/players summed over their games (a win
        against one opponent is worth less than against two). Players flagged
        `hidden` are left out, and so are players without a recorded result."""
        with self._lock:
            place_rows = self._conn.execute("""
                SELECT r.player as player, r.placement as placement, COUNT(*) as n,
                       SUM(1.0 / f.size) as expected
                FROM elimination_results r
                JOIN (SELECT match_id, COUNT(*) as size FROM elimination_results GROUP BY match_id) f
                  ON f.match_id = r.match_id
                LEFT JOIN players p ON p.name = r.player
                WHERE COALESCE(p.hidden, 0) = 0
                GROUP BY r.player, r.placement
            """).fetchall()
            avg_rows = self._conn.execute(
                "SELECT player, AVG(darts_count) as avg_darts FROM elimination_turns GROUP BY player"
            ).fetchall()
        by_player, expected = {}, {}
        for r in place_rows:
            by_player.setdefault(r["player"], {})[r["placement"]] = r["n"]
            expected[r["player"]] = expected.get(r["player"], 0.0) + r["expected"]
        avg = {r["player"]: r["avg_darts"] for r in avg_rows}
        result = [
            {"player": name, **_elimination_summary(by_place, avg.get(name)),
             "expected_wins": round(expected[name], 2)}
            for name, by_place in by_player.items()
        ]
        result.sort(key=lambda r: (-r["games"], -r["wins"], r["player"]))
        return result

    def elimination_form(self, limit: int = 15) -> dict:
        """Per player (hidden players left out): their last `limit` finished
        Elimination games, oldest first, each with the date, placement, number of
        players and opponents, plus the current and best win streak over all their
        games."""
        with self._lock:
            rows = self._conn.execute("""
                SELECT r.player as player, r.placement as placement, r.match_id as match_id,
                       m.started_at as started_at
                FROM elimination_results r
                JOIN matches m ON m.match_id = r.match_id
                LEFT JOIN players p ON p.name = r.player
                WHERE m.game_mode = 'Elimination' AND COALESCE(p.hidden, 0) = 0
                ORDER BY m.started_at, r.id
            """).fetchall()
            everyone = self._conn.execute(
                "SELECT match_id, player FROM elimination_results"
            ).fetchall()
        in_match = {}
        for r in everyone:
            in_match.setdefault(r["match_id"], []).append(r["player"])
        games = {}
        for r in rows:
            players = in_match[r["match_id"]]
            games.setdefault(r["player"], []).append({
                "match_id": r["match_id"],
                "date": r["started_at"][:10],
                "placement": r["placement"],
                "size": len(players),
                "opponents": sorted(p for p in players if p != r["player"]),
            })
        result = {}
        for name, played in games.items():
            best = run = 0
            for g in played:
                run = run + 1 if g["placement"] == 1 else 0
                best = max(best, run)
            result[name] = {"games": played[-limit:], "current_streak": run, "best_streak": best}
        return result

    def elimination_head_to_head(self) -> list:
        """For every pair of players that finished games together: how often each
        finished ahead of the other (a lower placement is ahead, so in a
        three-player game all three pairs are counted). Players flagged `hidden`
        are left out. The pair is ordered by name; most shared games first."""
        with self._lock:
            rows = self._conn.execute("""
                SELECT r.match_id as match_id, r.player as player, r.placement as placement
                FROM elimination_results r
                LEFT JOIN players p ON p.name = r.player
                WHERE COALESCE(p.hidden, 0) = 0
            """).fetchall()
        by_match = {}
        for r in rows:
            by_match.setdefault(r["match_id"], []).append((r["player"], r["placement"]))
        pairs = {}
        for finishers in by_match.values():
            for i, (p1, place1) in enumerate(finishers):
                for p2, place2 in finishers[i + 1:]:
                    (a, place_a), (b, place_b) = sorted([(p1, place1), (p2, place2)])
                    entry = pairs.setdefault((a, b), {"a": a, "b": b, "a_ahead": 0, "b_ahead": 0, "games": 0})
                    entry["games"] += 1
                    entry["a_ahead" if place_a < place_b else "b_ahead"] += 1
        return sorted(pairs.values(), key=lambda e: (-e["games"], e["a"], e["b"]))

    def elimination_game_lengths(self) -> list:
        """Every finished Elimination game that has an end time, oldest first: its
        lives setting, length in minutes, number of players and winner."""
        with self._lock:
            rows = self._conn.execute("""
                SELECT m.match_id as match_id, m.started_at as started_at, m.points_start as lives,
                       m.winner as winner,
                       (julianday(m.ended_at) - julianday(m.started_at)) * 1440 as minutes,
                       (SELECT COUNT(*) FROM elimination_results r WHERE r.match_id = m.match_id) as size
                FROM matches m
                WHERE m.game_mode = 'Elimination' AND m.ended_at IS NOT NULL AND m.points_start IS NOT NULL
                  AND EXISTS (SELECT 1 FROM elimination_results r WHERE r.match_id = m.match_id)
                ORDER BY m.started_at
            """).fetchall()
        return [
            {"match_id": r["match_id"], "date": r["started_at"][:10], "lives": r["lives"],
             "minutes": round(r["minutes"], 1), "size": r["size"], "winner": r["winner"]}
            for r in rows
        ]

    def elimination_records(self, player: str | None = None) -> dict:
        """The highest score thrown in an Elimination turn, and the highest score
        that still lost a life (it did not beat the score before it, `target`).
        Each is None, or {score, target, player, date}, the first time it was
        reached. Only turns recorded with a score count, so both stay None for
        games played before scores were stored. Over everyone (hidden players left
        out), or for one `player` (a direct lookup, hidden or not)."""
        who, params = ("AND t.player = ?", (player,)) if player else ("AND COALESCE(p.hidden, 0) = 0", ())

        def best(extra=""):
            with self._lock:
                row = self._conn.execute(f"""
                    SELECT t.score as score, t.target as target, t.player as player,
                           m.started_at as started_at
                    FROM elimination_turns t
                    JOIN matches m ON m.match_id = t.match_id
                    LEFT JOIN players p ON p.name = t.player
                    WHERE t.score IS NOT NULL {who} {extra}
                    ORDER BY t.score DESC, m.started_at, t.id
                    LIMIT 1
                """, params).fetchone()
            if not row:
                return None
            return {"score": row["score"], "target": row["target"],
                    "player": row["player"], "date": row["started_at"][:10]}
        return {"highest_score": best(), "highest_lost_score": best("AND t.passed = 0")}

    def elimination_summary(self) -> dict:
        """Finished Elimination matches (those with a recorded result): how many,
        and how long they took. Minutes are None until a match has an end time."""
        with self._lock:
            rows = self._conn.execute("""
                SELECT (julianday(m.ended_at) - julianday(m.started_at)) * 1440 as minutes
                FROM matches m
                WHERE m.game_mode = 'Elimination'
                  AND EXISTS (SELECT 1 FROM elimination_results r WHERE r.match_id = m.match_id)
            """).fetchall()
        minutes = [r["minutes"] for r in rows if r["minutes"] is not None]
        return {
            "games": len(rows),
            "total_minutes": round(sum(minutes), 1),
            "avg_minutes": round(sum(minutes) / len(minutes), 1) if minutes else None,
            "longest_minutes": round(max(minutes), 1) if minutes else None,
        }

    def player_doubles_by_number(self, player: str) -> list:
        """Attempts/hits per double target (D1-D20 + bullseye-as-25), inferred from
        the remaining score before each dart — same approximation the
        checkout % uses, just broken out per number instead of summed. Not a recorded "intended target", just the remaining that made a
        double-out mathematically possible at that point."""
        with self._lock:
            rows = self._conn.execute("""
                SELECT target, COUNT(*) as attempts, SUM(hit) as hits FROM (
                    SELECT
                        CASE WHEN remaining_before = 50 THEN 25 ELSE remaining_before / 2 END as target,
                        CASE WHEN darts_count = 1 AND is_checkout = 1 THEN 1 ELSE 0 END as hit
                    FROM turns
                    WHERE player = ? AND darts_count >= 1
                      AND (remaining_before = 50 OR (remaining_before > 0 AND remaining_before <= 40
                           AND remaining_before % 2 = 0))
                    UNION ALL
                    SELECT
                        CASE WHEN dart1_rem = 50 THEN 25 ELSE dart1_rem / 2 END as target,
                        CASE WHEN darts_count = 2 AND is_checkout = 1 THEN 1 ELSE 0 END as hit
                    FROM turns
                    WHERE player = ? AND darts_count >= 2 AND dart1_rem IS NOT NULL
                      AND (dart1_rem = 50 OR (dart1_rem > 0 AND dart1_rem <= 40 AND dart1_rem % 2 = 0))
                    UNION ALL
                    SELECT
                        CASE WHEN dart2_rem = 50 THEN 25 ELSE dart2_rem / 2 END as target,
                        CASE WHEN darts_count = 3 AND is_checkout = 1 THEN 1 ELSE 0 END as hit
                    FROM turns
                    WHERE player = ? AND darts_count >= 3 AND dart2_rem IS NOT NULL
                      AND (dart2_rem = 50 OR (dart2_rem > 0 AND dart2_rem <= 40 AND dart2_rem % 2 = 0))
                ) GROUP BY target ORDER BY target
            """, (player, player, player)).fetchall()
        return [
            {"target": r["target"], "attempts": r["attempts"], "hits": r["hits"] or 0,
             "pct": round((r["hits"] or 0) / r["attempts"] * 100, 1) if r["attempts"] else 0.0}
            for r in rows
        ]

    def x01_points_start_values(self) -> list:
        """Distinct `points_start` values ever played in an X01 match,
        ascending — the fewest-darts-per-leg ranking only makes sense
        within a single starting score (a 701 leg can never beat a 301
        leg on darts alone), so this backs the Top 10 Legs mode tabs."""
        with self._lock:
            rows = self._conn.execute(
                "SELECT DISTINCT points_start FROM matches"
                f" WHERE game_mode NOT IN {_OTHER_MODES_SQL} AND points_start IS NOT NULL"
                " ORDER BY points_start"
            ).fetchall()
        return [r["points_start"] for r in rows]

    def top_legs(self, player: str, limit: int = 10, points_start: int | None = None) -> list:
        """Fewest-darts legs won by this player, optionally scoped to one
        `points_start` value (see x01_points_start_values)."""
        query = """
            SELECT t.match_id, t.leg, SUM(t.darts_count) as darts,
                   SUM(t.score) as total_score, m.started_at, m.game_mode, m.points_start
            FROM turns t
            JOIN legs l ON l.match_id = t.match_id AND l.leg = t.leg
            JOIN matches m ON m.match_id = t.match_id
            WHERE l.winner = ? AND t.player = ? AND l.decided IS NULL
        """
        params = [player, player]
        if points_start is not None:
            query += " AND m.points_start = ?"
            params.append(points_start)
        query += " GROUP BY t.match_id, t.leg ORDER BY darts ASC LIMIT ?"
        params.append(limit)
        with self._lock:
            rows = self._conn.execute(query, params).fetchall()
        return [
            {
                "match_id": r["match_id"], "leg": r["leg"], "darts": r["darts"],
                "avg3": round(r["total_score"] / r["darts"] * 3, 1) if r["darts"] else 0.0,
                "started_at": r["started_at"], "game_mode": r["game_mode"],
                "points_start": r["points_start"],
            }
            for r in rows
        ]

    def top_checkouts(self, player: str, limit: int = 10) -> list:
        """Highest-scoring checkouts, with the finishing darts as the "targets"."""
        with self._lock:
            rows = self._conn.execute("""
                SELECT t.score, t.dart1, t.dart2, t.dart3, t.match_id, t.leg,
                       m.started_at, m.game_mode, m.points_start
                FROM turns t JOIN matches m ON m.match_id = t.match_id
                WHERE t.player = ? AND t.is_checkout = 1
                ORDER BY t.score DESC
                LIMIT ?
            """, (player, limit)).fetchall()
        return [
            {
                "score": r["score"],
                "targets": [d for d in (r["dart1"], r["dart2"], r["dart3"]) if d],
                "match_id": r["match_id"], "leg": r["leg"],
                "points_start": r["points_start"],
                "started_at": r["started_at"], "game_mode": r["game_mode"],
            }
            for r in rows
        ]

    def x01_overview(self) -> dict:
        """What the X01 view opens with: totals over every X01 match, and records.
        The totals count everything played; the records leave out players flagged
        `hidden`, like the leaderboards. Each record is None or a dict with the
        player and the date (`started_at`, date part only)."""
        with self._lock:
            totals = self._conn.execute("""
                SELECT COUNT(DISTINCT match_id) as matches, COALESCE(SUM(darts_count), 0) as darts
                FROM turns
            """).fetchone()
            legs = self._conn.execute("""
                SELECT COUNT(*) as n FROM legs
                WHERE winner IS NOT NULL AND match_id IN (SELECT match_id FROM turns)
            """).fetchone()["n"]
            hours = self._conn.execute("""
                SELECT COALESCE(SUM((julianday(ended_at) - julianday(started_at)) * 24), 0) as h
                FROM matches
                WHERE ended_at IS NOT NULL AND match_id IN (SELECT match_id FROM turns)
            """).fetchone()["h"]

            def one(sql, params=()):
                return self._conn.execute(sql, params).fetchone()

            visible = "COALESCE(p.hidden, 0) = 0"
            turn = one(f"""
                SELECT t.score, t.player, m.started_at FROM turns t
                JOIN matches m ON m.match_id = t.match_id
                LEFT JOIN players p ON p.name = t.player
                WHERE {visible} ORDER BY t.score DESC, m.started_at LIMIT 1
            """)
            checkout = one(f"""
                SELECT t.score, t.player, t.dart1, t.dart2, t.dart3, m.started_at FROM turns t
                JOIN matches m ON m.match_id = t.match_id
                LEFT JOIN players p ON p.name = t.player
                WHERE t.is_checkout = 1 AND {visible} ORDER BY t.score DESC, m.started_at LIMIT 1
            """)
            # Legs are only comparable within one starting score: take the most played one.
            common = one("""
                SELECT m.points_start as points_start FROM legs l
                JOIN matches m ON m.match_id = l.match_id
                WHERE l.winner IS NOT NULL AND m.points_start IS NOT NULL
                GROUP BY m.points_start ORDER BY COUNT(*) DESC, m.points_start DESC LIMIT 1
            """)
            leg = one(f"""
                SELECT t.player, SUM(t.darts_count) as darts, m.points_start, m.started_at
                FROM turns t
                JOIN legs l ON l.match_id = t.match_id AND l.leg = t.leg AND l.winner = t.player AND l.decided IS NULL
                JOIN matches m ON m.match_id = t.match_id
                LEFT JOIN players p ON p.name = t.player
                WHERE m.points_start = ? AND {visible}
                GROUP BY t.match_id, t.leg, t.player ORDER BY darts, m.started_at LIMIT 1
            """, (common["points_start"],)) if common else None
            # A match average needs a few turns behind it to mean anything.
            average = one(f"""
                SELECT t.player, SUM(t.score) * 3.0 / SUM(t.darts_count) as avg3,
                       m.points_start, m.started_at
                FROM turns t
                JOIN matches m ON m.match_id = t.match_id
                LEFT JOIN players p ON p.name = t.player
                WHERE {visible}
                GROUP BY t.match_id, t.player HAVING SUM(t.darts_count) >= 18
                ORDER BY avg3 DESC, m.started_at LIMIT 1
            """)

        def day(row):
            return row["started_at"][:10]

        return {
            "summary": {
                "matches": totals["matches"], "legs": legs, "darts": totals["darts"],
                "playtime_hours": round(hours, 2),
            },
            "records": {
                "highest_turn": {"score": turn["score"], "player": turn["player"], "date": day(turn)} if turn else None,
                "highest_checkout": {
                    "score": checkout["score"], "player": checkout["player"], "date": day(checkout),
                    "targets": [d for d in (checkout["dart1"], checkout["dart2"], checkout["dart3"]) if d],
                } if checkout else None,
                "best_leg": {
                    "darts": leg["darts"], "player": leg["player"], "date": day(leg),
                    "points_start": leg["points_start"],
                } if leg else None,
                "best_average": {
                    "avg3": round(average["avg3"], 1), "player": average["player"], "date": day(average),
                    "points_start": average["points_start"],
                } if average else None,
            },
        }

    def player_dashboard(self, player: str, points_start: int | None = None, mode: str = "all") -> dict:
        """Bundle every player_*/top_* method above into one payload — one fetch
        for the whole advanced-stats view instead of ~10 round trips.

        `points_start` picks the Top 10 Legs mode tab; when not given
        (first load), default to 501 if it's ever been played, else the
        lowest available mode — resolved here so the frontend never has
        to guess before its first paint.

        `mode` ("x01" or "elimination") limits the activity and win/loss
        numbers to one game mode; the other sections are per-mode already."""
        leg_modes = self.x01_points_start_values()
        if points_start is None:
            points_start = 501 if 501 in leg_modes else (leg_modes[0] if leg_modes else None)
        return {
            "activity": self.player_activity(player, mode),
            "activity_by_date": self.player_activity_by_date(player, mode),
            "performance": self.player_performance_summary(player),
            "score_histogram": self.player_score_histogram(player),
            "avg_by_match": self.player_avg_by_match(player),
            "dart_hits": self.player_dart_hits(player),
            "dart_positions": self.player_dart_positions(player, mode if mode in ("x01", "elimination") else "x01"),
            "bust_by_remaining": self.player_bust_by_remaining(player),
            "checkout_by_match": self.player_checkout_by_match(player),
            "win_loss": self.player_win_loss(player, mode),
            "elimination_records": self.elimination_records(player),
            "doubles": self.player_doubles_by_number(player),
            "top_legs": self.top_legs(player, points_start=points_start),
            "leg_modes": leg_modes,
            "selected_points_start": points_start,
            "top_checkouts": self.top_checkouts(player),
        }


def _elimination_summary(by_place: dict, avg_darts) -> dict:
    games = sum(by_place.values())
    wins = by_place.get(1, 0)
    return {
        "games": games,
        "wins": wins,
        "win_pct": round(wins / games * 100, 1) if games else 0.0,
        "placements": {
            "first": wins,
            "second": by_place.get(2, 0),
            "third": by_place.get(3, 0),
            "other": sum(n for place, n in by_place.items() if place > 3),
        },
        "avg_darts_per_turn": round(avg_darts, 2) if avg_darts is not None else None,
    }


def _is_double_rem(rem) -> bool:
    """True when a dart thrown at this remaining score can finish a double-out leg:
    an even score up to 40, or 50 (the bull)."""
    return rem is not None and (rem == 50 or (0 < rem <= 40 and rem % 2 == 0))


def _checkout_exprs(p: str = "") -> tuple:
    """SQL expressions for checkout darts and checkout hits of a `turns` row, `p` being
    a table alias prefix such as "t.". A checkout is counted per dart
    thrown at a score a double can finish, not per turn that started in checkout range.
    The remaining before each dart is remaining_before, dart1_rem and dart2_rem; a hit
    is the finishing dart of a turn that checked out."""
    def d(col):
        c = f"{p}{col}"
        return f"({c} = 50 OR ({c} > 0 AND {c} <= 40 AND {c} % 2 = 0))"
    attempts = (
        f"(CASE WHEN {p}darts_count >= 1 AND {d('remaining_before')} THEN 1 ELSE 0 END"
        f" + CASE WHEN {p}darts_count >= 2 AND {d('dart1_rem')} THEN 1 ELSE 0 END"
        f" + CASE WHEN {p}darts_count >= 3 AND {d('dart2_rem')} THEN 1 ELSE 0 END)"
    )
    hits = (
        f"(CASE WHEN {p}is_checkout = 1 AND ("
        f"({p}darts_count = 1 AND {d('remaining_before')})"
        f" OR ({p}darts_count = 2 AND {d('dart1_rem')})"
        f" OR ({p}darts_count = 3 AND {d('dart2_rem')})"
        f") THEN 1 ELSE 0 END)"
    )
    return attempts, hits


def _can_double_out(remaining) -> bool:
    """A score a double can finish: the same test as `_checkout_exprs`."""
    return remaining is not None and (remaining == 50 or (0 < remaining <= 40 and remaining % 2 == 0))


def _checkout_columns(p: str = "") -> str:
    """SELECT columns co_attempts and co_hits."""
    attempts, hits = _checkout_exprs(p)
    return f"SUM({attempts}) as co_attempts, SUM({hits}) as co_hits"


def _row_stats(r) -> dict:
    td  = r["total_darts"] or 0
    ts  = r["total_score"] or 0
    coa = r["co_attempts"] or 0
    coh = r["co_hits"] or 0
    return {
        "turns":       r["turns"] or 0,
        "total_score": ts,
        "avg3":        round(ts / td * 3, 1) if td else 0.0,
        "s180":        r["s180"] or 0,
        "s140":        r["s140"] or 0,
        "s100":        r["s100"] or 0,
        "co_attempts": coa,
        "co_hits":     coh,
        "co_pct":      round(coh / coa * 100, 1) if coa else 0.0,
    }


def _row_stats_full(r) -> dict:
    return {
        **_row_stats(r),
        "sessions":    r["sessions"] or 0 if "sessions" in r.keys() else None,
    }


# ── Tracker ───────────────────────────────────────────────────────────────────

class StatsTracker:
    """Subscribes to game events and writes turns to StatsDB.

    Also maintains in-memory session_stats for zero-latency live display.
    Only X01 / Random Checkout games are tracked.
    """

    def __init__(self, db: StatsDB):
        self._db = db
        self._match_id: str | None = None
        self._game_mode: str = ""
        self._leg = 1
        self._turn_per_player: dict[str, int] = {}
        self._buf: dict | None = None
        self._session_stats: dict[str, dict] = {}
        self._bots: set[str] = set()        # the players of the match the computer plays: their turns go to bot_turns, not to turns
        self._turn_log: list[dict] = []     # the turns flushed in this match, to take the right one out on an undo
        self._bot_turn_per_player: dict[str, int] = {}
        self._name_map = None               # online: maps a player of another site to the guest name he is stored under
        self._shown_as = {}                 # stored guest name -> the name the screens know him by

    def set_name_map(self, fn):
        """*fn(name)* gives the name a player is stored under, None stores everybody under his own name."""
        self._name_map = fn
        self._shown_as = {}

    def _stored(self, name):
        if not (self._name_map and name):
            return name
        stored = self._name_map(name)
        self._shown_as[stored] = name
        return stored

    @property
    def session_stats(self) -> dict:
        """In-memory per-player stats for the current match."""
        return dict(self._session_stats)

    def process(self, event_data: dict):
        ev     = event_data.get("event")
        player = self._stored(_safe_name(event_data.get("player")))
        game   = event_data.get("game", {})

        if ev == "match-started" and game.get("resumed"):
            self._resume_match(event_data.get("id"), game)

        elif ev == "match-started":
            self._match_id  = event_data.get("id")
            self._game_mode = game.get("mode", "")
            pts_start       = int(game.get("pointsStart") or 0)
            tournament_id   = game.get("tournamentId")
            self._leg       = 1
            self._turn_per_player = {}
            self._bot_turn_per_player = {}
            self._buf       = None
            self._session_stats = {}
            self._bots      = set(normalize_all(game.get("bots") or []))
            self._turn_log  = []
            if self._match_id:
                self._db.open_match(self._match_id, self._game_mode, pts_start, tournament_id)
                if self._bots:
                    self._db.mark_bot_match(self._match_id)

        elif ev == "x01-resync":
            # A match played in Breakfast went back to before a turn (undo, correction): what was
            # collected for the turn in progress is dropped, and a stored turn is taken out again.
            self._buf = None
            if game.get("undoStored") and self._match_id:
                self._undo_last_turn()
            if game.get("undoLeg") and self._match_id:
                leg = self._db.delete_last_x01_leg(self._match_id)
                if leg:
                    self._leg = leg
                    self._turn_per_player = self._db.x01_turn_counts(self._match_id, leg)
                    self._bot_turn_per_player = self._db.bot_turn_counts(self._match_id, leg)

        elif ev == "dart1-thrown" and self._is_x01():
            dv  = int(game.get("dartValue") or 0)
            rem = int(game.get("pointsLeft") or 0)
            rem_before = rem + dv
            field = (game.get("fieldName") or "").upper()
            self._buf = {
                "player": player,
                "leg": self._leg,
                "remaining_before": rem_before,
                "is_bust": False,
                "darts": [(field, dv, rem)],
                "positions": [_position(game)],
            }
            self._open_turn()

        elif ev == "dart2-thrown":
            if self._buf and self._buf["player"] == player:
                dv   = int(game.get("dartValue") or 0)
                field = (game.get("fieldName") or "").upper()
                prev_rem = self._buf["darts"][-1][2]
                self._buf["darts"].append((field, dv, prev_rem - dv))
                self._buf["positions"].append(_position(game))
                self._open_turn()

        elif ev == "dart3-thrown":
            if self._buf and self._buf["player"] == player:
                dv   = int(game.get("dartValue") or 0)
                field = (game.get("fieldName") or "").upper()
                prev_rem = self._buf["darts"][-1][2]
                self._buf["darts"].append((field, dv, prev_rem - dv))
                self._buf["positions"].append(_position(game))
                self._open_turn()

        elif ev == "busted" and self._is_x01():
            self._on_bust(player, game)
            self._open_turn()

        elif ev == "darts-pulled":
            self._flush_turn()

        elif ev == "game-won":
            # the checkout dart itself is already emitted
            # before game-won/match-won, so self._buf
            # is complete by this point — but the matching darts-pulled
            # that would normally trigger _flush_turn() only fires on the
            # *next* board-state poll, racing against a following
            # match-started (e.g. an immediate rematch), whose handler
            # wipes self._buf unconditionally. That race silently drops
            # exactly the one turn per leg with is_checkout=True, pinning
            # co_pct at 0% regardless of how much is played.
            # Flushing here removes the dependency on that later event
            # entirely; harmless no-op if darts-pulled already did fire.
            self._flush_turn()
            winner = game.get("winner")
            if self._match_id:
                self._db.record_leg_win(self._match_id, self._leg, self._human(winner), game.get("decidedBy"))
            self._leg += 1
            self._turn_per_player = {}
            self._bot_turn_per_player = {}

        elif ev == "match-won":
            self._flush_turn()
            winner = game.get("winner")
            if self._match_id:
                self._db.record_leg_win(self._match_id, self._leg, self._human(winner), game.get("decidedBy"))
                self._db.set_winner(self._match_id, self._human(winner))
                self._db.close_match(self._match_id)

    # ── internal ─────────────────────────────────────────────────────────────

    def _resume_match(self, match_id, game):
        """A match that was in play before a restart goes on: the counters are rebuilt from what is stored.
        The live statistics of a bot are not stored and start again."""
        self._match_id = match_id
        self._game_mode = game.get("mode", "")
        self._leg = int(game.get("leg") or 1)
        self._buf = None
        self._bots = set(normalize_all(game.get("bots") or []))
        self._turn_log = []
        if self._match_id:
            self._turn_per_player = self._db.x01_turn_counts(self._match_id, self._leg)
            self._bot_turn_per_player = self._db.bot_turn_counts(self._match_id, self._leg)
            self._session_stats = self._db.x01_session_accumulators(self._match_id)

    def _on_bust(self, player, game):
        """Marks the turn as a bust and stores the dart that busted. That dart has
        no dart{n}-thrown event; the busted event carries it. A bust on the first
        dart starts the turn, since no buffer exists yet. The same event can
        arrive more than once, a dart already stored is not added again."""
        if self._buf and player and self._buf["player"] != player:
            self._flush_turn()
        field = (game.get("fieldName") or game.get("field_name") or "").upper()
        try:
            number = int(game.get("dartNumber"))
            value = int(game.get("dartValue"))
        except (TypeError, ValueError):
            number = value = None          # an older recording: only the bust flag is known
        if self._buf is None and number == 1 and player:
            try:
                before = int(game.get("pointsBeforeTurn"))
            except (TypeError, ValueError):
                before = None
            if before is not None:
                self._buf = {"player": player, "leg": self._leg, "remaining_before": before,
                             "is_bust": True, "darts": [(field, value, before - value)],
                             "positions": [_position(game)]}
                return
        if not self._buf:
            return
        self._buf["is_bust"] = True
        darts = self._buf["darts"]
        if number == len(darts) + 1:
            darts.append((field, value, darts[-1][2] - value))
            self._buf["positions"].append(_position(game))

    def _human(self, player):
        """The player, or None for one the computer plays: a win of a bot is stored as no winner."""
        player = normalize(player)
        return None if player in self._bots else self._stored(player)

    def _undo_last_turn(self):
        """Take back the last turn that was flushed. A turn of a bot was never stored; if it won a leg, only that leg
        goes."""
        last = self._turn_log.pop() if self._turn_log else None
        if last is None or last["stored"]:
            self._undo_last_stored_turn()
        else:
            self._db.delete_last_bot_turn(self._match_id)
            mine = self._session_stats.get(last["player"])
            if mine:        # a bot keeps live stats in memory only
                mine["turns"] -= 1
                mine["total_darts"] -= last["darts"]
                mine["total_score"] -= last["score"]
        if last is not None and not last["stored"] and last["checkout"]:
            leg = self._db.delete_last_x01_leg(self._match_id)
            if leg:
                self._leg = leg
                self._turn_per_player = self._db.x01_turn_counts(self._match_id, leg)
        if last is not None and not last["stored"]:
            self._bot_turn_per_player = self._db.bot_turn_counts(self._match_id, self._leg)

    def _undo_last_stored_turn(self):
        """Take the last stored turn out of the database and bring the counters back in line with it."""
        removed = self._db.delete_last_x01_turn(self._match_id)
        if not removed:
            return
        if removed["was_checkout"]:
            self._leg = removed["leg"]
        self._turn_per_player = self._db.x01_turn_counts(self._match_id, self._leg)
        self._bot_turn_per_player = self._db.bot_turn_counts(self._match_id, self._leg)
        bots = {p: v for p, v in self._session_stats.items() if p in self._bots}
        self._session_stats = {**self._db.x01_session_accumulators(self._match_id), **bots}

    def _is_x01(self) -> bool:
        return "01" in self._game_mode or self._game_mode == "Random Checkout"

    def _open_turn(self):
        """Tell the achievements about the darts of the turn in progress (a turn is stored only when the darts are
        pulled). The turn is complete with its third dart, a bust or the dart that checks out; before that only an
        achievement that one dart can decide looks at it. A turn of a bot is never stored and counts for nothing."""
        buf = self._buf
        if not buf or not self._match_id or not buf["player"] or buf["player"] in self._bots:
            return
        from breakfast import achievements
        darts = buf["darts"]
        total = sum(v for _, v, _ in darts)
        is_checkout = (not buf["is_bust"]) and buf["remaining_before"] == total
        pending = achievements.open_x01_turn(
            buf["player"], self._turn_per_player.get(buf["player"], 0) + 1, buf["leg"], buf["remaining_before"],
            darts, buf["is_bust"], is_checkout, _now_iso())
        self._db.open_turn(self._match_id, pending, len(darts) >= 3 or buf["is_bust"] or is_checkout)

    def _flush_turn(self):
        if not self._buf or not self._match_id:
            self._buf = None
            return
        buf, self._buf = self._buf, None

        player = buf["player"]
        if not player:
            return

        darts       = buf["darts"]
        is_bust     = buf["is_bust"]
        total       = sum(v for _, v, _ in darts)
        score       = 0 if is_bust else total
        is_checkout = (not is_bust) and buf["remaining_before"] == total
        is_bot = player in self._bots
        self._turn_log.append({"stored": not is_bot, "checkout": is_checkout, "player": player,
                               "darts": len(darts), "score": score})

        if is_bot:
            turn_n = self._bot_turn_per_player.get(player, 0) + 1
            self._bot_turn_per_player[player] = turn_n
            self._db.insert_bot_turn(
                match_id=self._match_id, player=player, leg=buf["leg"], turn=turn_n,
                remaining_before=buf["remaining_before"], score=score, is_bust=is_bust,
                is_checkout=is_checkout, darts=darts, positions=buf.get("positions"))
        else:
            turn_n = self._turn_per_player.get(player, 0) + 1
            self._turn_per_player[player] = turn_n
            self._db.insert_turn(
                match_id=self._match_id,
                player=player,
                leg=buf["leg"],
                turn=turn_n,
                remaining_before=buf["remaining_before"],
                score=score,
                is_bust=is_bust,
                is_checkout=is_checkout,
                darts=darts,
                positions=buf.get("positions"),
            )

        s = self._session_stats.setdefault(player, {
            "turns": 0, "total_score": 0, "total_darts": 0,
            "s180": 0, "s140": 0, "s100": 0,
            "co_attempts": 0, "co_hits": 0,
        })
        s["turns"]       += 1
        s["total_darts"] += len(darts)
        s["total_score"] += score
        if score == 180:
            s["s180"] += 1
        elif score >= 140:
            s["s140"] += 1
        elif score >= 100:
            s["s100"] += 1
        before = buf["remaining_before"]
        for i, (_, _, after) in enumerate(darts):
            if _is_double_rem(before):
                s["co_attempts"] += 1
                if is_checkout and i == len(darts) - 1:
                    s["co_hits"] += 1
            before = after

    def computed_session_stats(self) -> dict:
        """Derive avg3, co_pct etc. from raw accumulators."""
        result = {}
        for player, s in self._session_stats.items():
            player = self._shown_as.get(player, player)        # the screens know a guest by his plain name
            td  = s["total_darts"] or 0
            ts  = s["total_score"] or 0
            coa = s["co_attempts"] or 0
            coh = s["co_hits"] or 0
            result[player] = {
                "turns":       s["turns"],
                "avg3":        round(ts / td * 3, 1) if td else 0.0,
                "s180":        s["s180"],
                "s140":        s["s140"],
                "s100":        s["s100"],
                "co_attempts": coa,
                "co_hits":     coh,
                "co_pct":      round(coh / coa * 100, 1) if coa else 0.0,
            }
        return result
