"""The saved pictures of the dart detection (`events/` and `clips/` in the detection folder): what is there, deleting it, and a zip
of chosen sessions to hand over. Works on the files only, so also while the detection does not run."""
import json
import re
import shutil
import zipfile
from collections import Counter
from datetime import datetime
from pathlib import Path

from breakfast.detection import labels

FOLDERS = ("events", "clips")
SETTINGS_FILES = ("calib_model.json", "tracker_settings.json")
NAME = re.compile(r"session-\d{8}-\d{6}")
SAME_SESSION_S = 60.0           # older versions named the clip folder on its own, a moment after the session of the event pictures


def _start(name):
    try:
        return datetime.strptime(name, "session-%Y%m%d-%H%M%S")
    except ValueError:
        return None


def _folders(base):
    """Session name -> its folders. A clip folder belongs to the session that started at most `SAME_SESSION_S` before it."""
    base = Path(base)
    found = {kind: {p.name: p for p in sorted((base / kind).glob("session-*")) if p.is_dir() and NAME.fullmatch(p.name) and _start(p.name)}
             for kind in FOLDERS}
    known = {name for name in found["events"]} | {r["session"] for r in labels.read(base / "darts.jsonl")
                                                  if NAME.fullmatch(str(r.get("session"))) and _start(r["session"])}
    out = {name: [path] for name, path in found["events"].items()}
    for name, path in found["clips"].items():
        before = max((k for k in known if k <= name), default=None)
        owner = before if before and (_start(name) - _start(before)).total_seconds() <= SAME_SESSION_S else name
        out.setdefault(owner, []).append(path)
    return out


def _files(folder):
    return sorted(p for p in folder.rglob("*") if p.is_file())


def _size(folder):
    total = 0
    for p in _files(folder):
        try:
            total += p.stat().st_size
        except OSError:                                 # removed by the detection in the meantime
            pass
    return total


def sessions(base):
    """The sessions with pictures, newest first: [{id, start, darts, bytes}]."""
    darts = Counter(r.get("session") for r in labels.read(Path(base) / "darts.jsonl"))
    return [{"id": name, "start": _start(name).isoformat(), "darts": darts[name], "bytes": sum(_size(f) for f in folders)}
            for name, folders in sorted(_folders(base).items(), reverse=True)]


def delete(base):
    """Remove all saved pictures. The dart log, the labels and the calibration stay."""
    for kind in FOLDERS:
        shutil.rmtree(Path(base) / kind, ignore_errors=True)


class _Sink:
    """What `zipfile` writes to: keeps the bytes until they are sent."""
    def __init__(self):
        self.parts = []

    def write(self, data):
        self.parts.append(bytes(data))
        return len(data)

    def flush(self):
        pass

    def take(self):
        data, self.parts = b"".join(self.parts), []
        return data


def export(base, names):
    """The zip of the sessions `names`, piece by piece: their pictures, their rows of the dart log and the labels, the board model and
    the tracker settings, in the layout of the detection folder."""
    base = Path(base)
    chosen = {name: folders for name, folders in _folders(base).items() if name in names}
    sink = _Sink()
    with zipfile.ZipFile(sink, "w") as z:
        for log in ("darts.jsonl", "labels.jsonl"):
            rows = [r for r in labels.read(base / log) if r.get("session") in chosen]
            if rows:
                z.writestr(log, "".join(json.dumps(r) + "\n" for r in rows), zipfile.ZIP_DEFLATED)
        paths = [base / name for name in SETTINGS_FILES] + [p for name in sorted(chosen) for folder in chosen[name] for p in _files(folder)]
        for path in paths:
            try:
                info = zipfile.ZipInfo.from_file(path, path.relative_to(base).as_posix(), strict_timestamps=False)
                data = path.read_bytes()
            except OSError:                             # not there, or removed by the detection in the meantime
                continue
            info.compress_type = zipfile.ZIP_STORED if path.suffix == ".jpg" else zipfile.ZIP_DEFLATED
            z.writestr(info, data)
            yield sink.take()
    yield sink.take()
