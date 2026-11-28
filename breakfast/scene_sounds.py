"""The sound library of the scenes: the mp3 files in the `scenes/` folder of the sound directory.

A scene plays a file by its name. The folder is a library folder of the audio engine, so its files are never taken
for the sound of a key (a file called `nice.mp3` here is not the `nice` call).
"""

import json
import logging
import os
import re
import shutil
import subprocess
import tempfile
import threading
from pathlib import Path

from . import scenes, sound_edit

log = logging.getLogger(__name__)

MAX_UPLOAD_BYTES = 3 * 1024 * 1024
MAX_SPEECH_CHARS = 200
SPEECH_RATE = (-50, 100)       # percent, relative to the voice
SPEECH_PITCH = (-50, 50)       # Hz, relative to the voice
_NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._+-]{0,63}\.mp3$")

# The lengths of the files, kept next to them as name -> {"size", "mtime", "seconds"}: measuring a file means asking
# its format, which costs a process of its own. The file is updated by an upload, a rename and a delete, and at start
# for the files it misses or knows with another size or time.
LENGTHS_FILE = ".lengths.json"


def folder(audio) -> Path | None:
    """The library folder, None without an audio engine or a sound directory."""
    dirs = getattr(audio, "library_dirs", None)
    return Path(dirs[0]) if dirs else None


def _names(path: Path) -> list:
    """The mp3 files of a folder by name, [] when it does not exist."""
    try:
        return sorted(p.name for p in path.iterdir() if p.is_file() and p.suffix.lower() == ".mp3")
    except OSError:
        return []


def files(audio) -> list:
    path = folder(audio)
    return _names(path) if path else []


_durations = {}      # (path, modification time) -> seconds


def duration(path: Path) -> float | None:
    """The length of a sound file in seconds, None when it cannot be read (no ffprobe or not a sound)."""
    try:
        key = (str(path), path.stat().st_mtime_ns)
    except OSError:
        return None
    if key not in _durations:
        seconds = None
        if shutil.which("ffprobe"):
            try:
                out = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", str(path)],
                                     capture_output=True, text=True, timeout=10).stdout.strip()
                seconds = float(out)
            except (OSError, ValueError, subprocess.SubprocessError):
                log.warning("Could not read the length of %s", path.name)
        _durations[key] = seconds
    return _durations[key]


class _Library:
    """The lengths of the files of one library folder (`LENGTHS_FILE` next to them)."""

    def __init__(self, path: Path):
        self.path = path
        self.lock = threading.Lock()
        self.entries = None       # name -> {"size", "mtime", "seconds"}, read from the file on first use
        self.running = False      # a measuring run over the whole folder is going
        self.ready = threading.Event()
        self.ready.set()

    def load(self) -> dict:
        """The entries of the lengths file, {} when there is none. Hold the lock."""
        if self.entries is None:
            try:
                data = json.loads((self.path / LENGTHS_FILE).read_text(encoding="utf-8"))
            except (OSError, ValueError):
                data = {}
            data = data if isinstance(data, dict) else {}
            self.entries = {name: entry for name, entry in data.items() if isinstance(entry, dict)
                            and isinstance(entry.get("seconds"), (int, float))}
        return self.entries

    def save(self) -> None:
        """Write the entries to the lengths file. Hold the lock."""
        tmp = self.path / (LENGTHS_FILE + ".tmp")
        try:
            self.path.mkdir(parents=True, exist_ok=True)
            tmp.write_text(json.dumps(self.entries, sort_keys=True), encoding="utf-8")
            os.replace(tmp, self.path / LENGTHS_FILE)
        except OSError:
            log.warning("Could not write the lengths of the sounds in %s", self.path)


_libraries = {}      # folder -> _Library
_libraries_lock = threading.Lock()


def _library(audio) -> _Library | None:
    path = folder(audio)
    if path is None:
        return None
    with _libraries_lock:
        lib = _libraries.get(str(path))
        if lib is None:
            lib = _libraries[str(path)] = _Library(path)
        return lib


def _entry(path: Path) -> dict | None:
    """The length entry of one file, None when it cannot be read."""
    try:
        stat = path.stat()
    except OSError:
        return None
    seconds = duration(path)
    return None if seconds is None else {"size": stat.st_size, "mtime": stat.st_mtime_ns, "seconds": seconds}


def _update(lib: _Library) -> None:
    """Bring the entries up to date with the folder: measure the files the lengths file misses or knows with another
    size or time, drop the entries of deleted files, write the file when it changed."""
    path = lib.path
    with lib.lock:
        known = dict(lib.load())
    found = {}
    for name in _names(path):
        file = path / name
        try:
            stat = file.stat()
        except OSError:
            continue
        entry = known.get(name)
        if entry and entry.get("size") == stat.st_size and entry.get("mtime") == stat.st_mtime_ns:
            found[name] = entry
        else:
            entry = _entry(file)
            if entry is not None:
                found[name] = entry
    with lib.lock:
        for name, entry in lib.entries.items():        # a file written while the folder was measured
            if name in found or name in known:
                continue
            try:
                stat = (path / name).stat()
            except OSError:
                continue
            if stat.st_size == entry.get("size") and stat.st_mtime_ns == entry.get("mtime"):
                found[name] = entry
        changed = found != lib.entries
        lib.entries = found
        if changed:
            lib.save()


def warm(audio) -> None:
    """Measure the files of the library the lengths file misses or knows as changed, in the background, so a press
    before the run is done does not wait for the whole library on its own."""
    lib = _library(audio)
    if lib is None:
        return
    with lib.lock:
        if lib.running:
            return
        lib.running = True
        lib.ready.clear()
    threading.Thread(target=_measure_all, args=(lib,), name="sound-lengths", daemon=True).start()


def _measure_all(lib: _Library) -> None:
    try:
        _update(lib)
    except Exception:
        log.exception("Could not measure the sounds in %s", lib.path)
    finally:
        with lib.lock:
            lib.running = False
        lib.ready.set()


def short_files(audio, seconds: float) -> list:
    """The files of the library that are shorter than *seconds*. A measuring run that is still going is waited for;
    it takes the files that are missing from the lengths file with it."""
    lib = _library(audio)
    if lib is None:
        return []
    lib.ready.wait()
    _update(lib)
    with lib.lock:
        entries = dict(lib.entries)
    return [name for name in _names(lib.path) if (entry := entries.get(name)) and entry["seconds"] < seconds]


def _remember(audio, name: str) -> None:
    """Put the length of a file that was just written or renamed into the lengths file."""
    lib = _library(audio)
    if lib is None:
        return
    entry = _entry(lib.path / name)
    with lib.lock:
        entries = lib.load()
        if entry is None:
            if name not in entries:
                return
            entries.pop(name)
        else:
            entries[name] = entry
        lib.save()


def _forget(audio, name: str) -> None:
    """Drop the length of a deleted file from the lengths file."""
    lib = _library(audio)
    if lib is None:
        return
    with lib.lock:
        if lib.load().pop(name, None) is not None:
            lib.save()


def used_by(scene_list: list, filename: str) -> list:
    """The names of the scenes that play a file."""
    return [s["name"] for s in scene_list if filename in scenes.sound_files(s["graph"])]


def overview(audio, scene_list: list) -> list:
    path = folder(audio)
    return [{"name": f, "size": (path / f).stat().st_size, "used_by": used_by(scene_list, f)} for f in files(audio)]


def check_upload(audio, name: str, data: bytes, overwrite: bool = False):
    """None if the upload is fine, else why it is not."""
    if not _NAME.match(name or ""):
        return "the name must be letters, digits and . _ + - and end in .mp3"
    if not data:
        return "the file is empty"
    if len(data) > MAX_UPLOAD_BYTES:
        return f"the file is larger than {MAX_UPLOAD_BYTES // (1024 * 1024)} MB"
    if not (data[:3] == b"ID3" or (data[0] == 0xFF and data[1] & 0xE0 == 0xE0)):
        return "this does not look like an mp3 file"
    if folder(audio) is None:
        return "no sound directory is configured"
    if name in files(audio) and not overwrite:
        return "a sound with this name exists already"
    return None


def save_upload(audio, name: str, data: bytes, overwrite: bool = False):
    """Write an uploaded mp3 into the library. Returns None when saved, else why not."""
    problem = check_upload(audio, name, data, overwrite)
    if problem:
        return problem
    path = folder(audio)
    path.mkdir(parents=True, exist_ok=True)
    (path / name).write_bytes(data)
    audio.files_changed()
    _remember(audio, name)
    return None


def name_problem(audio, name: str, overwrite: bool = False):
    """None if a file of this name can be written to the library, else why not."""
    if not _NAME.match(name or ""):
        return "the name must be letters, digits and . _ + - and end in .mp3"
    if folder(audio) is None:
        return "no sound directory is configured"
    if name in files(audio) and not overwrite:
        return "a sound with this name exists already"
    return None


def speech_problem(text: str, rate: int, pitch: int):
    """None if this text and these settings can be spoken, else why not."""
    if not (text or "").strip():
        return "the text is empty"
    if len(text) > MAX_SPEECH_CHARS:
        return f"the text is longer than {MAX_SPEECH_CHARS} characters"
    if not SPEECH_RATE[0] <= rate <= SPEECH_RATE[1]:
        return f"the speed must be between {SPEECH_RATE[0]} and {SPEECH_RATE[1]} %"
    if not SPEECH_PITCH[0] <= pitch <= SPEECH_PITCH[1]:
        return f"the pitch must be between {SPEECH_PITCH[0]} and {SPEECH_PITCH[1]} Hz"
    return None


async def speak(voice: str, text: str, rate: int, pitch: int):
    """The mp3 of *text* spoken by *voice* (a voice of the voice-pack plans), silence at both ends trimmed as for the voice
    packs. Returns the bytes, or a string saying why not. The text goes to the speech service, so this needs the internet."""
    try:
        from tools.generate_voicepack import synthesize
    except ImportError:
        return "speech is not available here"
    fd, tmp = tempfile.mkstemp(suffix=".mp3", prefix="scene-speech-")
    os.close(fd)
    dest = Path(tmp)
    try:
        await synthesize(voice, text.strip(), f"{rate:+d}%", f"{pitch:+d}Hz", "+0%", dest, trim=sound_edit.available())
        return dest.read_bytes()
    except Exception as e:
        log.warning("Scene speech failed: %s", e)
        return f"the speech could not be created: {e}"
    finally:
        dest.unlink(missing_ok=True)


def delete_file(audio, name: str):
    """Delete a file of the library. Returns None when done, else why not. A scene that plays it stays as it is and
    plays nothing for that node."""
    if name not in files(audio):
        return "not a sound of the library"
    (folder(audio) / name).unlink()
    audio.files_changed()
    _forget(audio, name)
    return None


def save_edit(audio, name: str, data: bytes, start: float, end: float, fade_in: float, fade_out: float,
              overwrite: bool = False, trim: float = 0, curve_in: float = 1, curve_out: float = 1,
              low_cut: bool = False, noise: str = "", compress: str = ""):
    """Cut, fade and level the sound in *data* and store the result under *name*. Returns None when saved, else why not."""
    if not _NAME.match(name or ""):
        return "the name must be letters, digits and . _ + - and end in .mp3"
    if folder(audio) is None:
        return "no sound directory is configured"
    if name in files(audio) and not overwrite:
        return "a sound with this name exists already"
    result = sound_edit.render(data, start, end, fade_in, fade_out, trim, curve_in, curve_out, low_cut, noise, compress)
    if isinstance(result, str):
        return result
    return save_upload(audio, name, result, overwrite)


def rename_file(audio, engine, old: str, new: str):
    """Rename a file of the library and the sound steps of the scenes that play it. Returns None when done, else why not."""
    if old not in files(audio):
        return "not a sound of the library"
    if not _NAME.match(new or ""):
        return "the name must be letters, digits and . _ + - and end in .mp3"
    if new in files(audio):
        return "a sound with this name exists already"
    (folder(audio) / old).rename(folder(audio) / new)
    audio.files_changed()
    _forget(audio, old)
    _remember(audio, new)
    for scene in engine.store.list_scenes() if engine else []:
        graph = scenes.upgrade_graph(scene["graph"])
        hits = [n for n in graph.get("nodes", []) if n.get("kind") == "sound" and any(e["file"] == old for e in n["files"])]
        for node in hits:
            node["files"] = scenes.sound_entries({"files": [{**e, "file": new if e["file"] == old else e["file"]} for e in node["files"]]})
        if hits:
            engine.store.save_scene(scene["id"], {**scene, "graph": graph}, slug=scene.get("slug"))
    if engine:
        engine.changed()
    return None
