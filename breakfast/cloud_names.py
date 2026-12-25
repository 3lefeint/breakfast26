"""The spoken names of the players with an account at Breakfast Cloud.

Whoever has an account can have his own name spoken there and picks one of several takes. This installation loads the clips of
the players that are linked here, in the voice of its voice pack; a voice pack can have several files for a player, any one of them plays. Sounds that were assigned to a player here play as well. The clips stay here, so they play without the internet; `cloud_names.json` next to
`config.toml` holds which ones belong to whom.
"""

import base64
import json
import logging
import os
import re
import threading
from pathlib import Path
from urllib.parse import quote

from .locations import LocationError

log = logging.getLogger(__name__)

STORE = "cloud_names.json"
SUBDIR = "cloud_names"               # below the sound folder
CLIP = re.compile(r"[0-9a-f]{32}")
REFUSED = {400, 404}                 # the clip is gone, a retry does not help


class CloudNames:
    def __init__(self, locations, config_path, folder, pack):
        """*folder*: where the clips are stored. *pack*: what tells the server the voice: the id of a voice pack made in the
        portal, or the computer voice of a standard one; None when neither is in use."""
        self._locations, self._folder, self._pack = locations, Path(folder), pack
        self.path = Path(config_path).parent / STORE
        self._lock = threading.RLock()
        self._state = self._load()
        self.more = False                    # the server is still speaking some of the names

    def use(self, pack):
        """Another voice pack is in use; the next round loads its names."""
        self._pack = pack

    def _load(self) -> dict:
        """{"enabled", "pack", "names": {player: [clip id, ...]}}; an older file has one id per player."""
        try:
            state = json.loads(self.path.read_text())
        except (OSError, ValueError):
            state = {}
        names = {player: [clips] if isinstance(clips, str) else clips for player, clips in state.get("names", {}).items()}
        return {"enabled": state.get("enabled", True), "pack": state.get("pack"), "names": names}

    def _save(self, **changes):
        state = {**self._state, **changes}
        if state == self._state:
            return
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(state))
        os.replace(tmp, self.path)
        self._state = state

    def files_of(self, name: str) -> list[str]:
        """The files that say the player *name* (stored form), empty when there are none for the active voice pack."""
        state = self._state
        clips = state["names"].get(name, []) if state["enabled"] and state["pack"] == self._pack else []
        return [f"{clip}.mp3" for clip in clips]

    def status(self) -> dict:
        names = self._state["names"] if self._state["pack"] == self._pack else {}
        return {"enabled": self._state["enabled"], "players": sorted(names)}

    def set_enabled(self, enabled: bool) -> dict:
        with self._lock:
            self._save(enabled=bool(enabled))
        return self.status()

    def sync(self):
        """One round: ask for the clips of the linked players, load what is missing, drop what is not used any more. A failure is
        logged and tried again in the next round."""
        if not self._pack or not self._locations.status()["registered"]:
            self.more = False
            return
        with self._lock:
            pack, self.more = self._pack, False
            try:
                answer = self._locations.call("GET", f"/account/names/{quote(pack, safe='')}")
                names = {}
                for entry in answer["names"]:
                    clip = entry["clip"]
                    if CLIP.fullmatch(clip) and self._fetch(clip):
                        names.setdefault(entry["player"], []).append(clip)
                self._save(pack=pack, names=names)
                self._tidy(names)
                self.more = bool(answer.get("waiting"))
            except LocationError as e:
                if e.status not in (400, 403, 404, 429, 503):       # 404 and 503: a server without spoken names
                    log.warning("CloudNames: the spoken names are not loaded: %s", e)
            except Exception:                # never reaches the games
                log.exception("CloudNames: the spoken names are not loaded")

    def _fetch(self, clip: str) -> bool:
        path = self._folder / f"{clip}.mp3"
        if path.is_file():
            return True
        try:
            data = base64.b64decode(self._locations.call("GET", f"/account/names/clips/{clip}")["data"])
        except LocationError as e:
            if e.status not in REFUSED:
                raise
            log.warning("CloudNames: the clip %s is not there: %s", clip, e)
            return False
        self._folder.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".tmp")
        tmp.write_bytes(data)
        os.replace(tmp, path)
        log.info("CloudNames: a spoken name was loaded (%d bytes)", len(data))
        return True

    def _tidy(self, names: dict):
        if not self._folder.is_dir():
            return
        used = {f"{clip}.mp3" for clips in names.values() for clip in clips}
        for path in self._folder.glob("*.mp3"):
            if path.name not in used and CLIP.fullmatch(path.stem):
                path.unlink(missing_ok=True)
