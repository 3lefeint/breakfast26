"""The voice packs of the account at Breakfast Cloud.

They are made in the portal. This installation offers the ones its account may use, loads the one that is chosen here and
keeps it up to date. The files stay in `profiles/cloud-<id>` of the sound folder, so the pack plays without the internet,
also after it was deleted or is no longer shared. `cloud_packs.json` next to `config.toml` holds what is known about it.
"""

import base64
import hashlib
import json
import logging
import os
import re
import shutil
import threading
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from .locations import LocationError
from .voicepack import CLOUD_PREFIX, PROFILES_SUBDIR

log = logging.getLogger(__name__)

UNREACHABLE = "Breakfast Cloud is not reachable at the moment"

STORE = "cloud_packs.json"
PACK_ID = re.compile(r"[0-9a-f]{32}")
FILE = re.compile(r"[a-z0-9_]+(\+\d+)?\.mp3")
HASH = re.compile(r"[0-9a-f]{64}")
PARALLEL = 4                         # files loaded at the same time


def pack_of(profile) -> str | None:
    """The id of the pack behind the `[audio] profile` of a loaded one, None for any other profile."""
    id_ = profile.removeprefix(CLOUD_PREFIX) if isinstance(profile, str) and profile.startswith(CLOUD_PREFIX) else ""
    return id_ if PACK_ID.fullmatch(id_) else None


def _text(e: LocationError) -> str:
    """What the settings show: the answer of the server, a short sentence when there was none (the log has the cause)."""
    return str(e) if e.status else UNREACHABLE


def _hash(path) -> str:
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


class CloudPacks:
    def __init__(self, locations, config_path, audio_dir, active, on_loaded, on_change=None):
        """*active*: returns the `[audio] profile` in use. *on_loaded*: called with the profile of a pack whose files are
        there or have changed. *on_change*: called when the progress of a download changed."""
        self._locations, self._profiles = locations, Path(audio_dir) / PROFILES_SUBDIR
        self._active, self._on_loaded, self._on_change = active, on_loaded, on_change
        self.path = Path(config_path).parent / STORE
        self._lock = threading.Lock()                # one download at a time
        self._seen = None                            # (id, files) of the last complete round
        self._progress = {"loading": None, "error": None}

    # ── state ─────────────────────────────────────────────────────────────────

    def _load(self) -> dict:
        """{"id", "name", "language"} of the pack that was loaded last."""
        try:
            state = json.loads(self.path.read_text())
        except (OSError, ValueError):
            return {}
        return state if isinstance(state, dict) else {}

    def _save(self, state):
        if state == self._load():
            return
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(state))
        os.replace(tmp, self.path)

    def _report(self, **changes):
        self._progress = {**self._progress, **changes}
        if self._on_change:
            self._on_change()

    def progress(self) -> dict:
        """{"loading": {"id", "done", "total"} or None, "error"} of the download."""
        return self._progress

    def offered(self) -> dict:
        """What the account may use: {"available", "packs": [{"id", "name", "language", "by", "mine", "calls"}], "total", "error"}. The
        pack in use is always listed, with `gone` when the account does not offer it any more."""
        packs, total, error, available = [], None, None, False
        if self._locations.status()["registered"]:
            try:
                answer = self._locations.call("GET", "/account/packs")
                available, total = True, answer.get("total")
                packs = [{k: p.get(k) for k in ("id", "name", "language", "by", "mine", "calls")} for p in answer["packs"]]
            except LocationError as e:
                if e.status not in (403, 404, 503):      # not paired, or a server without voice packs
                    error = _text(e)
        used = pack_of(self._active())
        if used and not any(p["id"] == used for p in packs):
            known = self._load()
            packs.append({"id": used, "name": known.get("name") if known.get("id") == used else None,
                          "language": known.get("language"), "gone": available})
        return {"available": available, "packs": packs, "total": total, "error": error}

    # ── loading ───────────────────────────────────────────────────────────────

    def choose(self, id_: str) -> bool:
        """Load the pack in the background, `on_loaded` follows once all of its files are there. False while another one is loading."""
        if not PACK_ID.fullmatch(id_) or not self._lock.acquire(blocking=False):
            return False
        self._report(loading={"id": id_, "done": 0, "total": 0}, error=None)

        def work():
            try:
                self._pull(id_)
                self._on_loaded(CLOUD_PREFIX + id_)
                self._tidy(id_)
                self._report(loading=None)
            except LocationError as e:
                log.warning("CloudPacks: the voice pack is not loaded: %s", e)
                self._report(loading=None, error=_text(e))
            except Exception as e:
                log.exception("CloudPacks: the voice pack is not loaded")
                self._report(loading=None, error=str(e))
            finally:
                self._lock.release()
        threading.Thread(target=work, name="cloud-pack", daemon=True).start()
        return True

    def sync(self):
        """One round: load what changed in the pack in use. A failure is logged and tried again in the next round."""
        id_ = pack_of(self._active())
        if not id_ or not self._locations.status()["registered"] or not self._lock.acquire(blocking=False):
            return
        try:
            if self._pull(id_):
                self._on_loaded(CLOUD_PREFIX + id_)
        except LocationError as e:
            if e.status not in (403, 404, 503):          # not paired, not offered any more: it keeps playing
                log.warning("CloudPacks: the voice pack is not updated: %s", e)
        except Exception:                                # never reaches the games
            log.exception("CloudPacks: the voice pack is not updated")
        finally:
            self._lock.release()

    def _pull(self, id_: str) -> bool:
        """Make the folder of the pack equal to the pack at the server. The files are replaced once all of them are there. Returns
        whether something changed."""
        answer = self._locations.call("GET", f"/account/packs/{id_}")
        wanted = {c["file"]: c["hash"] for c in answer["clips"] if FILE.fullmatch(c["file"]) and HASH.fullmatch(c["hash"])}
        folder, part = self._profiles / (CLOUD_PREFIX + id_), self._profiles / f".{CLOUD_PREFIX}{id_}"
        if not wanted:
            raise ValueError("the voice pack has no files")
        self._save({"id": id_, "name": answer["pack"]["name"], "language": answer["pack"]["language"]})
        if self._seen == (id_, wanted) and folder.is_dir():
            return False
        have = {p.name: _hash(p) for p in folder.glob("*.mp3")} if folder.is_dir() else {}
        if have == wanted:
            self._seen = (id_, wanted)
            return False
        part.mkdir(parents=True, exist_ok=True)
        stale = [name for name, hash_ in wanted.items() if have.get(name) != hash_]
        needed = {wanted[name] for name in stale}
        for name, hash_ in have.items():                 # a file that only got another name is not loaded again
            if hash_ in needed and not (part / hash_).exists():
                shutil.copyfile(folder / name, part / hash_)
        self._fetch(id_, part, sorted(h for h in needed if not ((part / h).is_file() and _hash(part / h) == h)))
        folder.mkdir(exist_ok=True)
        for name in stale:
            shutil.copyfile(part / wanted[name], part / "next")
            os.replace(part / "next", folder / name)
        for name in have:
            if name not in wanted:
                (folder / name).unlink(missing_ok=True)
        shutil.rmtree(part, ignore_errors=True)
        self._seen = (id_, wanted)
        log.info("CloudPacks: the voice pack %s is loaded (%d of %d files are new)", answer["pack"]["name"], len(stale), len(wanted))
        return True

    def _fetch(self, id_: str, part: Path, hashes: list):
        def one(hash_):
            data = base64.b64decode(self._locations.call("GET", f"/account/packs/{id_}/clips/{hash_}")["data"])
            if hashlib.sha256(data).hexdigest() != hash_:
                raise ValueError("a file of the voice pack is damaged")
            tmp = part / f"{hash_}.tmp"
            tmp.write_bytes(data)
            os.replace(tmp, part / hash_)

        loading = self._progress["loading"]
        with ThreadPoolExecutor(PARALLEL) as pool:
            try:
                for done, _ in enumerate(pool.map(one, hashes), 1):
                    if loading and (done % 10 == 0 or done == len(hashes)):
                        self._report(loading={"id": id_, "done": done, "total": len(hashes)})
            except BaseException:
                pool.shutdown(cancel_futures=True)
                raise

    def _tidy(self, id_: str):
        """Only the chosen pack stays here."""
        for path in [*self._profiles.glob(f"{CLOUD_PREFIX}*"), *self._profiles.glob(f".{CLOUD_PREFIX}*")]:
            if path.is_dir() and path.name != CLOUD_PREFIX + id_:
                shutil.rmtree(path, ignore_errors=True)
