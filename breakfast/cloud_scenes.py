"""The scenes of the account this installation is paired with (Breakfast Cloud).

Scenes of an account are made in the portal of the server and loaded from there as read-only copies (`scenes.source` with the id
`account`), with the sounds they play; so are the standard scenes the account has changed. They play without the internet; when the installation leaves the account they stay. The own
scenes of this installation can be brought into the account once: they become copies then and are edited in the portal.
What was taken over last is kept in `cloud_scenes.json` next to `config.toml`.
"""

import base64
import hashlib
import json
import logging
import os
import threading
import time
from pathlib import Path

from . import scene_sounds, scenes, scenes_default
from . import shared_sounds as shared_mod
from .locations import LocationError

log = logging.getLogger(__name__)

SOURCE = "account"
SOURCE_NAME = "Breakfast Cloud"
STORE = "cloud_scenes.json"
REFUSED = {400, 404, 413}            # the server will not take or give this, a retry does not help


def _digest(value) -> str:
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


class CloudScenes:
    def __init__(self, db, locations, config_path, shared, engine=None, audio=None, now=time.time):
        """*shared*: the `SharedSounds` that store a copy with its sounds. *engine*, *audio*: functions that return the scene
        engine and the audio engine."""
        self._db, self._locations, self._shared, self._now = db, locations, shared, now
        self._engine = engine or (lambda: None)
        self._audio = audio or (lambda: None)
        self.path = Path(config_path).parent / STORE
        self._lock = threading.RLock()       # one round or import at a time

    def _load(self) -> dict:
        try:
            state = json.loads(self.path.read_text())
        except (OSError, ValueError):
            state = {}
        return state if isinstance(state, dict) else {}

    def _save(self, **changes):
        state = {**self._load(), **changes}
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(state))
        os.replace(tmp, self.path)

    def _changed(self):
        engine = self._engine()
        if engine:
            engine.changed()

    def _copies(self) -> dict:
        """{scene id at the server: row} of the scenes loaded from the account."""
        return {r["share_id"]: r for r in self._db.list_scenes() if not r.get("slug") and (r.get("source") or {}).get("id") == SOURCE}

    def _standard(self) -> dict:
        """{slug: row} of the standard scenes that are changed here, by the account (`source`) or by this installation."""
        return {r["slug"]: r for r in self._db.list_scenes() if r.get("slug")}

    def _own_standard(self) -> list:
        return [r for r in self._standard().values() if not r.get("source")]

    def _own(self) -> tuple:
        """(the scenes of this installation that can go into the account, those that are shared with the circle)."""
        rows = [r for r in self._db.list_scenes() if not r.get("slug") and not r.get("source")]
        return [r for r in rows if not r["shared"]], [r for r in rows if r["shared"]]

    def status(self) -> dict:
        own, circle = self._own()
        state = self._load()
        return {"loaded": len(self._copies()), "own": len(own) + len(self._own_standard()), "own_shared": len(circle), "last_sync": state.get("last_sync"),
                "error": state.get("error"), "sound_directory": self._shared.can_take_scenes()}

    # ── from the account ──────────────────────────────────────────────────────

    def sync(self) -> dict:
        """Load what changed in the account. Returns the status. A server without scenes and an installation without an
        account are left alone, and nothing is taken away then."""
        with self._lock:
            if not self._locations.status()["registered"] or not self._shared.can_take_scenes():
                return self.status()
            try:
                self._pull()
            except LocationError as e:
                if e.status in (403, 404, 503):
                    self._save(error=None)
                else:
                    log.warning("CloudScenes: the scenes of the account are not loaded: %s", e)
                    self._save(error=str(e))
            except Exception as e:               # never reaches the games
                log.exception("CloudScenes: the scenes of the account are not loaded")
                self._save(error=str(e))
            return self.status()

    def _pull(self):
        answer = self._locations.call("GET", "/account/scenes")
        entries = answer["scenes"]
        state = self._load()
        taken, switches = dict(state.get("taken", {})), dict(state.get("enabled", {}))
        for entry in entries:
            key = entry["scene_id"]
            content = _digest([entry["name"], entry["graph"], entry.get("sounds")])
            if taken.get(key) != content:
                complete = self._take(entry)
                log.info("CloudScenes: loaded the scene %s", entry["name"])
                taken[key] = content if complete else None        # a sound that did not come is asked for again
            # The switch of the installation counts, until somebody switches the scene in the portal.
            if switches.get(key, True) != entry["enabled"]:
                row = self._copies().get(key)
                if row:
                    self._db.save_scene(row["id"], {"name": row["name"], "enabled": entry["enabled"], "graph": row["graph"]})
            switches[key] = entry["enabled"]
        order = [e["scene_id"] for e in entries]
        for key, row in self._copies().items():
            if key not in order:
                self._db.delete_scene_copy(SOURCE, key)
                log.info("CloudScenes: the scene %s was deleted in the account", row["name"])
        if order != state.get("order"):
            copies = self._copies()
            self._db.order_scenes([copies[key]["id"] for key in order if key in copies])
        standard = answer.get("standard", [])
        for entry in standard:
            self._pull_standard(entry, taken, switches)
        slugs = [e["slug"] for e in standard]
        for slug, row in self._standard().items():
            if slug not in slugs and (row.get("source") or {}).get("id") == SOURCE:
                self._db.delete_scene(row["id"])
                log.info("CloudScenes: the standard scene %s is the original again", row["name"])
        self._changed()
        known = {*order, *slugs}
        self._save(taken={k: v for k, v in taken.items() if k in known}, enabled={k: v for k, v in switches.items() if k in known},
                   order=order, last_sync=self._now(), error=None)

    def _pull_standard(self, entry, taken, switches):
        """Take over a standard scene the account has changed. A change made here before stays as an own scene, switched off."""
        slug = entry["slug"]
        if slug not in scenes_default.BY_SLUG:            # one of a newer version
            return
        content = _digest([entry["graph"], entry.get("sounds")])
        if taken.get(slug) != content:
            row = self._standard().get(slug)
            enabled = bool(row["enabled"]) if row and row.get("source") else entry["enabled"]
            if row and not row.get("source"):
                own = f"{scenes_default.BY_SLUG[slug]['game']}: {row['name']} (own)"
                self._db.save_scene(None, {"name": own, "enabled": False, "graph": row["graph"]})
            graph, complete = self._with_sounds(entry)
            name = scenes_default.BY_SLUG[slug]["name"]
            graph = scenes.clean_scene({"name": name, "graph": graph})["graph"]
            scene_id = self._db.save_scene(row["id"] if row else None, {"name": name, "enabled": enabled, "graph": graph}, slug=slug)
            self._db.scene_becomes_copy(scene_id, SOURCE, slug, SOURCE_NAME)
            log.info("CloudScenes: loaded the standard scene %s", name)
            taken[slug] = content if complete else None
        if switches.get(slug, entry["enabled"]) != entry["enabled"]:
            row = self._standard().get(slug)
            if row:
                self._db.save_scene(row["id"], {"name": row["name"], "enabled": entry["enabled"], "graph": row["graph"]}, slug=slug)
        switches[slug] = entry["enabled"]

    def _fetcher(self) -> tuple:
        """(a function that loads a sound by its hash, the hashes that the server does not give)."""
        lost = []

        def fetch(hash_):
            try:
                return base64.b64decode(self._locations.call("GET", f"/account/sounds/{hash_}")["data"])
            except LocationError as e:
                if e.status not in REFUSED:
                    raise
                lost.append(hash_)
                raise shared_mod.SoundUnavailable(str(e)) from None

        return fetch, lost

    def _take(self, entry) -> bool:
        """Store the copy of a scene; False when one of its sounds could not be loaded."""
        fetch, lost = self._fetcher()
        self._shared.take_scene({"origin": {"id": SOURCE, "name": SOURCE_NAME}, **entry}, fetch)
        return not lost

    def _with_sounds(self, entry) -> tuple:
        """(the graph with its sounds stored in the library, whether all of them came)."""
        fetch, lost = self._fetcher()
        return self._shared.with_sounds(entry, fetch), not lost

    # ── into the account ──────────────────────────────────────────────────────

    def bring_in(self) -> dict:
        """Put the own scenes of this installation with their sounds into the account. A scene that arrived becomes the copy of
        the one in the account, so a repeated or broken off import adds nothing twice. Scenes shared with the circle stay as
        they are: the other sites would lose them. Returns `{"imported", "left_out"}`, the names of the sounds that stay here
        only because they are too large or missing."""
        with self._lock:
            audio = self._audio()
            folder = scene_sounds.folder(audio) if audio else None
            imported, left_out, names = 0, set(), {}

            def brought(row):
                """The graph of a scene, its sounds under the names they have in the account."""
                graph = scenes.upgrade_graph(row["graph"])
                for file in scenes.sound_files(graph):
                    if file not in names:
                        names[file] = self._bring_sound(folder, file)
                    if names[file] is None:
                        left_out.add(file)
                return self._shared.renamed(graph, {k: v for k, v in names.items() if v})

            for row in self._own_standard():
                made = self._locations.call("POST", "/account/scenes", {"slug": row["slug"], "enabled": row["enabled"], "graph": brought(row)})
                if made["taken"]:                                # else the account has changed it already: `sync` takes that one
                    self._db.scene_becomes_copy(row["id"], SOURCE, row["slug"], SOURCE_NAME)
                    imported += 1
            for row in self._own()[0]:
                graph, renamed = scenes.upgrade_graph(row["graph"]), brought(row)
                body = {"name": row["name"], "enabled": row["enabled"], "graph": renamed}
                key = f"{row['id']}-{_digest([row['name'], graph])[:24]}"
                made = self._locations.call("POST", "/account/scenes", {"key": key, **body})
                self._db.scene_becomes_copy(row["id"], SOURCE, made["scene_id"], SOURCE_NAME)
                switches = {**self._load().get("enabled", {}), made["scene_id"]: row["enabled"]}
                self._save(enabled=switches)
                imported += 1
            self._changed()
            log.info("CloudScenes: %d scenes brought into the account", imported)
            self.sync()
            return {"imported": imported, "left_out": sorted(left_out)}

    def _bring_sound(self, folder, file):
        """Upload a sound of the library. Returns its name in the account, None when it cannot go there."""
        path = folder / file if folder else None
        try:
            data = path.read_bytes() if path else b""
        except OSError:
            data = b""
        if not data or len(data) > shared_mod.MAX_SHARE_BYTES:
            return None
        try:
            return self._locations.call("POST", "/account/sounds", {"file": file, "data": base64.b64encode(data).decode()})["file"]
        except LocationError as e:
            if e.status not in REFUSED:
                raise
            log.warning("CloudScenes: the sound %s stays here: %s", file, e)
            return None
