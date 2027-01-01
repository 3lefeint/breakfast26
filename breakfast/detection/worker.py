"""The detection process. Reads the cameras, follows the board and sends state messages (`state_message`)
through a queue to Breakfast. It also serves a small diagnostics page (live pictures with the board model,
the last events, buttons for the baseline and the automatic calibration) and keeps the pictures of every event for later analysis.

Two board models: `model` is the calibration, for the pictures as the cameras give them; `detect` is the one the darts are looked for
with, for the pictures made 800 pixels wide (or the same, with `[cameras] detect_full`). A camera that has no calibration for the size
of its pictures pauses the detection until it is calibrated (`uncalibrated`).
"""
import json
import logging
import multiprocessing
import os
import queue as queue_mod
import signal
import sys
import threading
import time
from dataclasses import fields
from datetime import datetime
from http.server import BaseHTTPRequestHandler
from pathlib import Path

import cv2

from breakfast.detection import boardsearch, calibration, debug, detector, devices, drift, labels, setup, tuning
from breakfast.detection.cameras import CameraGroup
from breakfast.detection.clips import ClipRecorder
from breakfast.detection.geometry import BASE_WIDTH, BoardModel
from breakfast.detection.snap import snap as snap_point
from breakfast.detection.planeheight import Estimator
from breakfast.detection.tracker import BoardTracker, Settings

log = logging.getLogger("breakfast.detection")
DEFAULT_DEVICES = devices.DEFAULT_DEVICES
MODEL_WAIT_S = 2.0                      # how often a missing board model is looked for again
KEEP_BUNDLES = 600                      # event folders kept per session
PARENT_CHECK_S = 2.0                    # how often the worker looks whether Breakfast is still there
FIRST_PICTURES_S = 5.0                  # how long the start waits for the first picture of every camera (its size)
UNKNOWN_RUNS = 3                        # empty boards in a row a camera cannot be judged on before its picture is reported as not matching
REALERT_MM = 3.0                        # after OK the pop-up comes back when a camera's offset has grown by this much


def state_message(tracker, event_name):
    return {"type": "state", "data": {
        "connected": True, "running": True, "event": event_name,
        "status": "Takeout" if tracker.count >= 3 else "Throw",
        "numThrows": tracker.count, "throws": list(tracker.throws)}}


class Worker:
    def __init__(self, cfg, out):
        self.cfg = cfg
        self.out = out
        self.base = Path(cfg.get("dir", "detection"))
        self.model_path = model_path(cfg)
        names = {f.name for f in fields(Settings)}
        self.settings = Settings(**{k: v for k, v in cfg.get("tracker", {}).items() if k in names})
        self.settings_path = self.base / "tracker_settings.json"
        tuning.apply(self.settings, tuning.load(self.settings_path))        # what was set on the Board page wins over config.toml
        paths = devices.device_paths(cfg)
        wanted = devices.sizes(cfg, len(paths))
        self.detect_full = devices.detect_full(cfg)
        self.cams = CameraGroup(paths, fps=cfg.get("fps", 30), sizes=wanted)
        self._push_controls()
        self.cams.start()
        self.store = calibration.load_store(self.model_path)
        found = self.cams.frame_sizes(FIRST_PICTURES_S)                  # a camera may give another size than it was asked for
        self.model, self.uncalibrated = self._model_for({c: found.get(c, tuple(wanted[c])) for c in range(len(paths))})
        self.detect = self._detection_model(self.model)
        self.tracker = BoardTracker(self.detect, self.settings)
        self.height = Estimator()       # the plane height of the calibration, estimated from the counted darts
        if self.uncalibrated:
            log.warning("no calibration for the picture size of %s: the dart detection pauses until it is calibrated",
                        ", ".join(f"camera {c + 1} ({calibration.size_key(self.model.sizes[c])})" for c in self.uncalibrated))
        self.session = self.base / "events" / datetime.now().strftime("session-%Y%m%d-%H%M%S")
        removed = tuning.clean_sessions(self.base / "events", keep=cfg.get("keep_sessions", 10), max_gb=cfg.get("events_max_gb", 2.0),
                                        current=self.session) if self.settings.save_pictures else []
        if removed:
            log.info("removed %d old sessions of event pictures", len(removed))
        clips = cfg.get("clips", {})
        self.clips = ClipRecorder(self.base / "clips", rate=clips.get("rate", 5.0), pre_s=clips.get("pre_s", 1.5),
                                  post_s=clips.get("post_s", 1.5), max_gb=clips.get("max_gb", 5.0),
                                  session=self.session.name) if clips.get("enabled", True) else None
        if self.clips:
            self.clips.model = self.detect.to_json()
        self.events = []                # the last events for the page
        self.seq = 0
        self.lock = threading.Lock()
        self.busy = None                # name of a long job (calibration)
        self.progress = None            # {fraction, text} of that job
        self.pending = None             # auto calibrate waits for a click on the 20: {H, need, frames, preview}
        self.points = None              # the 33 points per camera of the adjustment page, {camera: {id: [x, y]}}
        self.edited = {}                # camera -> ids of the points that were moved by hand
        self.dirty = False              # the points hold an automatic fit that has not been saved yet
        self.notes = []                 # results of jobs, newest last
        self.drift = None               # the last drift check: {level, cams, t, reference, warned, alert}, see `_check_drift`
        self._reference_due = set()     # cameras whose next picture of the empty board becomes their reference (their model changed)
        self._unknown = {}              # camera -> empty boards in a row it could not be judged on
        self._alerted = {}              # camera -> offset (mm, None: picture not matching) it was last shown with in the pop-up
        self._drift_running = False
        self.stop = threading.Event()
        self.feed_ms = 0.0              # moving average of the time one set of pictures takes in the tracker
        self.rate = 0.0                 # sets of pictures looked at per second
        self._sent_status = None        # the tracker status Breakfast was told last
        self.problem = None             # the last block or unclear change with its pictures, for the debug view: {entry, before, after}
        self._live_changed = False      # the last live picture of the debug view had a changed spot: keep marking it
        self._motion = []               # (time, share of moving pixels) of the last two seconds
        self.turn = []                  # the darts counted since the board was last empty, each like `problem`, for the debug view
        self._debug = {}                # view -> (key, time, info, pictures): what the debug view was given last
        self._debug_lock = threading.Lock()

    # ------------------------------------------------------------------ the two models

    def _model_for(self, sizes):
        """(calibration model, cameras without a calibration) for pictures of `sizes` (camera -> (width, height)), from the saved model
        and the calibrations kept per size."""
        return calibration.adapt(BoardModel.from_file(self.model_path), sizes, self.store)

    def _detection_model(self, model):
        """The model the darts are looked for with: for pictures 800 pixels wide, or the calibration itself with `detect_full`."""
        if self.detect_full:
            return model
        sizes = {c: (BASE_WIDTH, max(1, round(h * BASE_WIDTH / w))) for c, (w, h) in model.sizes.items()}
        return model if sizes == model.sizes else model.resized(sizes)

    def _for_detection(self, frames):
        """The pictures at the size of the detection model."""
        out = {}
        for c, f in frames.items():
            size = self.detect.sizes.get(c)
            out[c] = f if size is None or (f.shape[1], f.shape[0]) == size else cv2.resize(f, size, interpolation=cv2.INTER_AREA)
        return out

    def _check_sizes(self, frames):
        """True when every picture has the size of the model. A camera that was opened again at another size makes the model follow
        (with the calibration kept for that size, or none)."""
        sizes = {c: (f.shape[1], f.shape[0]) for c, f in frames.items()}
        if all(sizes.get(c, self.model.sizes[c]) == self.model.sizes[c] for c in self.model.cams):
            return True
        log.warning("picture size changed: %s", {c: calibration.size_key(v) for c, v in sizes.items()})
        try:
            model, missing = self._model_for({c: sizes.get(c, self.model.sizes[c]) for c in self.model.cams})
        except (OSError, ValueError, KeyError):
            return False
        self._use_model(model, missing)
        return False

    # ------------------------------------------------------------------ events

    def handle(self, ev):
        names = {"dart": "Throw detected", "removed": "Takeout in progress", "takeout": "Takeout finished", "baseline": None, "unclear": None, "blocked": None}
        entry = {"n": self.seq, "kind": ev.kind, "t": datetime.now().strftime("%H:%M:%S"), "count": ev.count,
                 "field": (ev.throw or {}).get("segment", {}).get("name"), "info": _short(ev.info)}
        self.seq += 1
        with self.lock:
            self.events.append(entry)
            del self.events[:-40]
        log.info("%s: %s", ev.kind, json.dumps(entry["info"] if ev.kind != "dart" else {k: entry["info"].get(k) for k in ("field", "sigma", "margin", "cams")}))
        saved = self.settings.save_pictures
        if saved:
            self._save_bundle(ev, entry)
        if ev.kind in ("blocked", "unclear") and ev.before and ev.after:
            self.problem = {"entry": entry, "before": ev.before, "after": ev.after}
        if ev.kind == "dart":
            self.turn = ([] if ev.count <= 1 else self.turn[-2:]) + [{"entry": entry, "before": ev.before, "after": ev.after}]
        if ev.kind in ("baseline", "takeout") and ev.after:
            self._start_drift_check(ev.after)
        if ev.throw is not None:
            ev.throw["detection"]["bundle"] = f"{entry['n']:04d}-{ev.kind}" if saved else None      # which stored pictures belong to this dart
            if ev.kind == "dart":
                self._log_dart(ev)
                self._learn_height(ev)
        if self.clips:
            self.clips.note_event(time.monotonic(), {k: entry[k] for k in ("kind", "count", "field")})
        name = names.get(ev.kind)
        if name:
            self.out.put(state_message(self.tracker, name))

    def _start_drift_check(self, frames):
        """The drift check takes a few tenths of a second: it runs beside the tracker, one at a time."""
        if self._drift_running:
            return
        self._drift_running = True

        def run():
            try:
                self._check_drift(frames)
            finally:
                self._drift_running = False
        threading.Thread(target=run, daemon=True, name="drift check").start()

    def _check_drift(self, frames):
        """The board is empty: has a camera moved since the model was made? The first empty picture after a new model (or without any
        reference yet) becomes the reference; after a camera alone was calibrated anew, only its reference is taken again.

        A camera whose offset at the double ring reaches `drift_mm`, or that cannot be judged on `UNKNOWN_RUNS` empty boards in a row, is
        `warned`: the Board page names it until it is calibrated anew or the reference is taken again ("The calibration still fits").
        `alert` is the pop-up of the TV screen: raised when a camera is warned that was not shown yet or whose offset grew by
        `REALERT_MM` since, and gone with OK (`dismiss_drift`)."""
        try:
            prepared = {c: detector.prepare(f, self.detect.scale(c)) for c, f in frames.items()}
            folder = self.base / "reference"
            ref = drift.load_reference(folder, self.detect.cams)
            if ref is not None and any(c in ref and ref[c].shape != p.shape for c, p in prepared.items()):
                ref = None                                  # a reference of another picture size (the resolution changed) says nothing
            due = set(self.detect.cams) if ref is None else self._reference_due & set(prepared)
            now = datetime.now().strftime("%H:%M:%S")
            if due:
                drift.save_reference(folder, {c: prepared[c] for c in sorted(due) if c in prepared})
                self._reference_due -= due
                self._forget_drift(due)
                if ref is None or due >= set(self.detect.cams):
                    self.drift = {"level": "ok", "cams": {}, "t": now, "reference": now, "warned": {}, "alert": None}
                    self.note("The empty board is the reference picture of the drift check now.")
                    return
                ref = {**ref, **{c: prepared[c] for c in due}}
                self.note("The empty board is the reference picture of the drift check now for "
                          + ", ".join(f"camera {c + 1}" for c in sorted(due)) + ".")
            result = drift.measure(self.detect, ref, prepared, self.settings.drift_mm)
            old = self.drift or {}
            warned = dict(old.get("warned") or {})
            for c, r in result.items():
                key = str(c)
                if r["level"] == "unknown":
                    self._unknown[c] = self._unknown.get(c, 0) + 1
                    if self._unknown[c] >= UNKNOWN_RUNS and key not in warned:
                        warned[key] = {"mm": None, "mismatch": True}
                        self.note(f"Drift: the picture of camera {c + 1} no longer matches the reference picture.")
                    continue
                self._unknown[c] = 0
                if r["level"] == "moved" or key in warned:      # once named, a camera stays named; its offset follows the checks
                    if r["level"] == "moved" and (key not in warned or warned[key]["mm"] is None):
                        self.note(f"Drift: camera {c + 1} has moved or turned, the double ring is off by {r['mm']} mm.")
                    warned[key] = {"mm": r["mm"], "mismatch": False}
            alert = old.get("alert")
            raise_it = False
            for key, w in warned.items():
                c, mm = int(key), w["mm"]
                if c not in self._alerted:
                    raise_it = True
                elif mm is not None and mm >= self.settings.drift_mm and (self._alerted[c] is None or mm >= self._alerted[c] + REALERT_MM):
                    raise_it = True
            if raise_it:
                alert = {"cams": _alert_cams(warned)}
                self._alerted = {int(k): w["mm"] for k, w in warned.items()}
            elif alert:
                alert = {"cams": _alert_cams({k: w for k, w in warned.items() if any(a["cam"] == int(k) for a in alert["cams"])})}
            self.drift = {"level": "warn" if warned else "ok", "cams": {str(c): r for c, r in result.items()}, "t": now,
                          "reference": old.get("reference"), "warned": warned, "alert": alert if alert and alert["cams"] else None}
            if raise_it:
                self._send_status()
        except Exception:
            log.exception("drift check failed")

    def _forget_drift(self, cams):
        """The cameras `cams` have a new reference (calibrated anew, or the calibration still fits): they are no longer named."""
        for c in cams:
            self._unknown.pop(c, None)
            self._alerted.pop(c, None)
        if not self.drift:
            return
        warned = {k: w for k, w in (self.drift.get("warned") or {}).items() if int(k) not in cams}
        alert = self.drift.get("alert")
        cams_left = [a for a in (alert or {}).get("cams", []) if a["cam"] not in cams]
        self.drift = {**self.drift, "warned": warned, "level": "warn" if warned else "ok",
                      "alert": {"cams": cams_left} if cams_left else None}

    def dismiss_drift(self):
        """OK in the pop-up of the TV screen: it goes until a camera is warned anew or its offset grows (see `_check_drift`)."""
        if self.drift and self.drift.get("alert"):
            self.drift = {**self.drift, "alert": None}
            self._send_status()
        return True

    def _push_controls(self):
        self.cams.set_controls(self.settings.exposure, self.settings.white_balance)

    def change_settings(self, changes):
        """Set tracker settings from the Board page and keep them. Returns {applied, refused}."""
        done, refused = tuning.apply(self.settings, changes)
        if done:
            tuning.save(self.settings_path, {**tuning.load(self.settings_path), **done})
            self._push_controls()
            self.note("Settings changed: " + ", ".join(f"{k} = {v}" for k, v in done.items()))
        return {"applied": done, "refused": refused}

    def reset_settings(self):
        """Back to the values of config.toml (or the built-in ones)."""
        names = {f.name for f in fields(Settings)}
        base = {k: v for k, v in self.cfg.get("tracker", {}).items() if k in names}
        for key in tuning.TUNABLE:
            setattr(self.settings, key, base.get(key, tuning._default(key)))
        self.settings_path.unlink(missing_ok=True)
        self._push_controls()
        self.note("Settings restored to the defaults.")

    def take_reference(self):
        """The empty board as it is now is the reference of the drift check. False if the board is not known to be empty."""
        if self.tracker.empty is None or self.tracker.count:
            return False
        drift.save_reference(self.base / "reference", self.tracker.empty)
        self._reference_due = set()
        self._forget_drift(set(self.model.cams))
        now = datetime.now().strftime("%H:%M:%S")
        self.drift = {"level": "ok", "cams": {}, "t": now, "reference": now, "warned": {}, "alert": None}
        self._send_status()
        self.note("The empty board is the reference picture of the drift check now.")
        return True

    def _log_dart(self, ev):
        """One row per counted dart in `darts.jsonl` (kept for good, unlike the pictures): what was detected and how sure. A dart that is
        never corrected is in here and not in `labels.jsonl`; together they say how many darts nobody looked at."""
        row = {"t": datetime.now().isoformat(timespec="seconds"), "session": self.session.name, "count": ev.count,
               "field": ev.throw["segment"]["name"], "at": ev.throw.get("coords"), "detection": ev.throw["detection"]}
        try:
            self.base.mkdir(parents=True, exist_ok=True)
            with open(self.base / "darts.jsonl", "a") as f:
                f.write(json.dumps(row, default=str) + "\n")
        except OSError as e:
            log.warning("dart not logged: %s", e)

    def _learn_height(self, ev):
        """Give a counted dart to the plane height estimate; a new estimate is used and saved with the calibration."""
        info = ev.info or {}
        if self.uncalibrated or not info.get("tips") or info.get("hidden") or info.get("second") or info.get("outside"):
            return
        h = self.height.add(self.detect, {c: t["px"] for c, t in info["tips"].items()})
        if h is None or abs(h - self.model.plane_height) < 0.01:
            return
        log.info("plane height %.2f mm (was %.2f), estimated from %d darts", h, self.model.plane_height, len(self.height.samples))
        self.model.plane_height = self.detect.plane_height = h
        if self.clips:
            self.clips.model = self.detect.to_json()
        try:
            calibration.save_plane_height(self.model_path, h)
        except (OSError, ValueError) as e:
            log.warning("plane height not saved: %s", e)

    def _save_bundle(self, ev, entry):
        try:
            d = self.session / f"{entry['n']:04d}-{ev.kind}"
            d.mkdir(parents=True, exist_ok=True)
            for tag, frames in (("before", ev.before), ("after", ev.after)):
                for c, f in (frames or {}).items():
                    cv2.imwrite(str(d / f"{tag}_cam{c}.jpg"), f, [cv2.IMWRITE_JPEG_QUALITY, 92])
            (d / "info.json").write_text(json.dumps({"event": entry, "throw": ev.throw, "tracker_count": ev.count}, default=str, indent=1))
            dirs = sorted(self.session.iterdir())
            for old in dirs[:-KEEP_BUNDLES]:
                for f in old.iterdir():
                    f.unlink()
                old.rmdir()
        except OSError as e:
            log.warning("could not save the pictures of an event: %s", e)

    # ------------------------------------------------------------------ jobs of the page

    def reset(self):
        self.tracker.reset()
        self.note("The next steady camera image is taken as the empty board.")

    def _context(self):
        """Where a label belongs: the session of the event pictures, the clip that was recorded last, the number of the last event."""
        return {"session": self.session.name, "clip": self.clips.last_name if self.clips else None, "event": self.seq - 1}

    def _write_label(self, row):
        try:
            self.base.mkdir(parents=True, exist_ok=True)
            with open(self.base / "labels.jsonl", "a") as f:
                f.write(json.dumps(row) + "\n")
        except OSError as e:
            log.warning("label not written: %s", e)

    def bouncer(self):
        """A dart bounced off (reported by the player): it takes its place in the turn as a miss (so the next dart is the next one), and a label
        says when, in which session and clip. False when the turn is full."""
        throw = self.tracker.add_bouncer()
        if throw is None:
            return False
        self._write_label({"t": datetime.now().isoformat(timespec="seconds"), "kind": "bouncer", "index": self.tracker.count - 1,
                           **self._context()})
        if self.clips:
            self.clips.note_event(time.monotonic(), {"kind": "bouncer", "count": self.tracker.count, "field": None})
        self.note(f"Dart {self.tracker.count}: bounced off, counted as a miss")
        self.out.put(state_message(self.tracker, "Dart confirmed"))
        return True

    def mark(self):
        """Something was off at this moment (reported by the player, no more than that): a label with the time, the session and the clip."""
        self._write_label({"t": datetime.now().isoformat(timespec="seconds"), "kind": "mark", "count": self.tracker.count, **self._context()})
        if self.clips:
            self.clips.note_event(time.monotonic(), {"kind": "mark", "count": self.tracker.count, "field": None})
        self.note("Marked: something was off here")
        return True

    def label(self, index, field, point=None):
        """A correction in Breakfast of a dart of the turn: stored with the detected field and the pictures it came from, a free
        label for measuring the detection."""
        throws = self.tracker.throws
        if index == len(throws) and field:      # a dart the detection never counted, entered by hand: a label of its own
            th = None
        elif not 0 <= index < len(throws):
            return False
        else:
            th = throws[index]
        row = {"t": datetime.now().isoformat(timespec="seconds"), "index": index, "detected": th["segment"]["name"] if th else "",
               "corrected": field, "detection": th.get("detection") if th else None,
               "detected_at": th.get("coords") if th else None, **self._context()}
        if th is None:
            row["unseen"] = True
        if point:
            row["corrected_at"] = point          # where the player tapped on the board, board units: the detection error in mm
        self._write_label(row)
        self.note(f"Dart {index + 1}: " + (f"not counted, entered as {field}" if th is None else
                  f"detected {row['detected']}, corrected to {field}"))
        return True

    def label_at(self, at, field, point=None):
        """A correction in Breakfast of a dart the detection counted, also after the darts were pulled or the turn was undone: the
        dart is found by the position the detection gave it (`at`, board units), among the darts on the board and those pulled
        lately. False when no such dart is known (counted before the tracker started)."""
        th = next((t for t in reversed(list(self.tracker.throws) + list(getattr(self.tracker, "gone", [])))
                   if t.get("coords") and abs(t["coords"]["x"] - at["x"]) < 1e-6 and abs(t["coords"]["y"] - at["y"]) < 1e-6), None)
        if th is None:
            return False
        row = {"t": datetime.now().isoformat(timespec="seconds"), "index": None, "detected": th["segment"]["name"], "corrected": field,
               "detection": th.get("detection"), "detected_at": th.get("coords"), **self._context()}
        if point:
            row["corrected_at"] = point
        self._write_label(row)
        self.note(f"Dart corrected: detected {row['detected']}, corrected to {field}")
        return True

    def label_unseen(self, field, point=None):
        """A dart the detection never counted, entered by hand in Breakfast."""
        row = {"t": datetime.now().isoformat(timespec="seconds"), "index": None, "detected": "", "corrected": field,
               "detection": None, "detected_at": None, "unseen": True, **self._context()}
        if point:
            row["corrected_at"] = point
        self._write_label(row)
        self.note(f"Dart not counted, entered as {field}")
        return True

    # ------------------------------------------------------------------ manual adjustment (the 33 points per camera)

    def _signature(self):
        """What identifies the model in use: the points of the page belong to it (after a restart they are only taken back if it is the same)."""
        return json.dumps({"H": {str(c): [round(v, 3) for v in self.model.H[c].flatten()] for c in self.model.cams},
                           "radii": {str(k): round(v, 3) for k, v in sorted(self.model.radii.items())}})

    def _save_points(self):
        try:
            self.base.mkdir(parents=True, exist_ok=True)
            (self.base / "calib_points.json").write_text(json.dumps({"sig": self._signature(), "points": {str(c): p for c, p in self.points.items()},
                                                                     "edited": self.edited}))
        except OSError as e:
            log.warning("calibration points not written: %s", e)

    def _reset_points(self):
        """The points of the page are where the model in use puts them (nothing moved by hand)."""
        self.points = calibration.model_points(self.model)
        self.edited = {str(c): [] for c in self.model.cams}
        self.dirty = False
        self._save_points()

    def _ensure_points(self):
        if self.points is not None:
            return
        try:
            d = json.loads((self.base / "calib_points.json").read_text())
            if d["sig"] == self._signature():
                self.points = {int(c): p for c, p in d["points"].items()}
                self.edited = d["edited"]
                self._complete_points()
                return
        except (OSError, ValueError, KeyError):
            pass
        self._reset_points()
        kept = calibration.kept_points(self.store, self.model)          # a calibration taken back for its size: its own points
        if kept:
            for c, (points, edited) in kept.items():
                self.points[c], self.edited[str(c)] = dict(points), list(edited)
            self._complete_points()
            self._save_points()

    def _complete_points(self):
        """Points saved before there were 33 (or a camera without any) get the missing ones where the model in use puts them."""
        for c, pts in calibration.model_points(self.model).items():
            have = self.points.setdefault(c, {})
            for pid, xy in pts.items():
                have.setdefault(pid, xy)
            self.edited.setdefault(str(c), [])

    def adjustment(self):
        """What the adjustment page needs: the 33 points of every camera, which of them were moved by hand, the model fitted to them
        (a homography per camera, the ring radii) and how well it fits."""
        self._ensure_points()
        fitted, report = calibration.fit_points(self.points, self.model, self.edited)
        return {"size": list(self.model.sizes[self.model.cams[0]]), "sizes": {str(c): list(s) for c, s in self.model.sizes.items()},
                "targets": calibration.targets(),
                "points": {str(c): p for c, p in self.points.items()}, "edited": self.edited,
                "H": {str(c): fitted.H[c].tolist() for c in fitted.cams}, "radii": {str(k): v for k, v in fitted.radii.items()},
                "report": report, "dirty": self.dirty, "can_revert": self.model_path.with_suffix(".prev.json").exists()}

    def move_point(self, cam, pid, xy, snap=False):
        """Put a point where it was dropped, or with `snap` onto the middle of its wire on the current picture of the camera. The answer
        is the state of the page, with `snapped` after a snap: 'wire', 'edge' or None (nothing found, the point stays where it was dropped)."""
        self._ensure_points()
        if cam not in self.points or pid not in self.points[cam]:
            return None
        w, h = self.model.sizes[cam]
        xy = [min(max(float(xy[0]), 0.0), w), min(max(float(xy[1]), 0.0), h)]
        kind = None
        if snap:
            xy, kind = self._snap(cam, pid, xy)
        self.points[cam][pid] = [round(min(max(float(xy[0]), 0.0), w), 2), round(min(max(float(xy[1]), 0.0), h), 2)]
        if pid not in self.edited[str(cam)]:
            self.edited[str(cam)].append(pid)
        self._save_points()
        state = self.adjustment()
        if snap:
            state["snapped"] = kind
        return state

    def _snap(self, cam, pid, xy):
        frame = self.cams.latest_frames().get(cam) if self.cams else None
        if frame is None or (frame.shape[1], frame.shape[0]) != tuple(self.model.sizes[cam]):
            return xy, None
        target = next(t for t in calibration.targets() if t["id"] == pid)
        drawn, _ = calibration.fit_points(self.points, self.model, self.edited)      # the model the page draws
        try:
            return snap_point(frame, drawn, cam, target, xy)
        except Exception:                                                            # snapping is a help: the move itself stays
            log.exception("snapping a point failed")
            return xy, None

    def discard_points(self):
        self._reset_points()
        return self.adjustment()

    def save_points_as_model(self):
        """Fit the model to the points and use it. The previous model is kept as `.prev.json`; the next still picture is the empty board."""
        self._ensure_points()
        fitted, report = calibration.fit_points(self.points, self.model, self.edited)
        self._save_model(fitted, {"source": "manual adjustment", **report}, self.points, self.edited)
        self._use_model(fitted)
        self.dirty = False
        self._save_points()                                  # the points stay where they are, now as the points of the model in use
        self.note("Manual calibration saved; the next steady camera image is taken as the empty board.")

    def apply_model(self, new, text):
        self._save_model(new, {"source": "manual adjustment"})
        self._use_model(new)
        self.note(text)

    def _save_model(self, new, report, points=None, edited=None):
        calibration.save(new, self.model_path, report, points, edited)
        self.store = calibration.load_store(self.model_path)

    def _use_model(self, new, uncalibrated=(), changed=None):
        """Count darts with a new calibration (`uncalibrated`: the cameras it has none for; the detection pauses while there is one).
        `changed`: the cameras whose calibration is new (all unless given): their next empty-board picture is their drift reference."""
        self.model = new
        self.uncalibrated = sorted(uncalibrated)
        self.detect = self._detection_model(new)
        changed = set(new.cams if changed is None else changed)
        self._reference_due |= changed              # the model fits the picture of the empty board that comes next
        self._forget_drift(changed)
        self.tracker.use_model(self.detect)
        self.tracker.reset()
        self.height.reset()
        if self.clips:
            self.clips.model = self.detect.to_json()

    def revert_model(self):
        old = calibration.revert(self.model_path)
        if old is None:
            return False
        model, missing = calibration.adapt(old, self.model.sizes, self.store)
        if not missing:
            calibration.remember(self.model_path, model)
            self.store = calibration.load_store(self.model_path)
        self._use_model(model, missing)
        self._reset_points()
        self.note("The previous calibration is restored; the next steady camera image is taken as the empty board.")
        return True

    def note(self, text):
        with self.lock:
            self.notes.append({"t": datetime.now().strftime("%H:%M:%S"), "text": text})
            del self.notes[:-12]

    def calibrate(self, preview=False, cam=None):
        """Auto calibrate: look for the board anew in every camera's picture of the empty board (as the first setup does), turn each
        finding to where the model in use has the 20, and fit the model on the pictures. A camera whose model does not tell where the 20
        is (it was turned, moved or swapped) waits for a click on the 20 in its picture (`click`). With `preview` the result only moves
        the points of the adjustment page (to be looked at, corrected and saved there); otherwise the model is saved and used at once.
        With `cam` only that camera is calibrated: the others and the ring radii stay as they are. Returns False when it cannot start
        (another job runs, an unknown camera, or darts are on the board for a camera calibrated without preview)."""
        if self.busy or (cam is not None and (cam not in self.model.cams or (not preview and self.tracker.count))):
            return False
        self.busy = "calibration"
        self.progress = {"fraction": 0.0, "text": "starting"}
        threading.Thread(target=self._search, args=(preview, cam), daemon=True, name="auto calibrate").start()
        return True

    def _search(self, preview, only=None):
        waiting = False
        try:
            frames = self.cams.latest_frames()
            cams = self.model.cams if only is None else [only]
            if any(c not in frames for c in cams):
                self.note("Calibration: not every camera has an image.")
                return
            self.note(("Auto calibrate started" if only is None else f"Auto calibrate of camera {only + 1} started")
                      + " (takes about a minute; the board must be empty).")
            found, missing = {}, []
            for i, c in enumerate(cams):
                share = 0.6 / len(cams)
                text = f"camera {c + 1}: looking for the board"
                result = boardsearch.find_board(frames[c], progress=lambda f, i=i, text=text: setattr(
                    self, "progress", {"fraction": round(share * (i + f), 3), "text": text}))
                if result is None:
                    missing.append(c)
                else:
                    found[c] = result["H"]
            log.info("auto calibrate: board found in cameras %s, not in %s", [c + 1 for c in sorted(found)], [c + 1 for c in missing])
            if missing:
                self.note("Auto calibrate: the board was not found in " + ", ".join(f"camera {c + 1}" for c in missing)
                          + ". Make sure the board is empty, well lit and fully visible.")
                return
            need = []
            for c in cams:
                found[c], sure = boardsearch.turn_like(found[c], self.model.H[c], self.model.sizes[c], (frames[c].shape[1], frames[c].shape[0]))
                if not sure:
                    need.append(c)
            with self.lock:
                self.pending = {"H": found, "need": need, "frames": frames, "preview": preview, "only": only}
            if need:
                waiting = True
                self.progress = {"fraction": 0.6, "text": "click on the 20"}
                self.note("Auto calibrate: click on the 20 in the picture of " + ", ".join(f"camera {c + 1}" for c in need) + ".")
                return
            self._fit_pending()
        except Exception as e:
            log.exception("calibration failed")
            self.note(f"Auto calibrate failed: {e}")
        finally:
            if not waiting:
                self._end_calibration()

    def click(self, cam, x, y):
        """The player clicked on the 20 in the picture of `cam` (picture pixels) while auto calibrate waits for it. Once every camera
        that needs one has its click, the model is fitted."""
        with self.lock:
            p = self.pending
            if p is None or cam not in p["need"]:
                return False
            p["H"][cam] = boardsearch.turn_for_click(p["H"][cam], (x, y))
            p["need"] = [c for c in p["need"] if c != cam]
            done = not p["need"]
        if done:
            def fit():
                try:
                    self._fit_pending()
                except Exception as e:
                    log.exception("calibration failed")
                    self.note(f"Auto calibrate failed: {e}")
                finally:
                    self._end_calibration()
            threading.Thread(target=fit, daemon=True, name="auto calibrate fit").start()
        return True

    def cancel_calibration(self):
        """Stop an auto calibrate that waits for a click; nothing changes."""
        with self.lock:
            if self.pending is None or not self.pending["need"]:
                return False
        self._end_calibration()
        self.note("Auto calibrate cancelled.")
        return True

    def _end_calibration(self):
        with self.lock:
            self.pending = None
        self.busy = None
        self.progress = None

    def _fit_pending(self):
        p = self.pending
        self.progress = {"fraction": 0.6, "text": "fitting the model"}
        progress = lambda f, text: setattr(self, "progress", {"fraction": round(0.6 + 0.4 * f, 3), "text": text})      # noqa: E731
        only = p.get("only")
        if only is not None:
            return self._fit_one(only, p, progress)
        new, report = boardsearch.fit_model(p["H"], p["frames"], progress)
        log.info("calibration report: %s", json.dumps(report))
        if p["preview"]:
            self._ensure_points()
            self.points = calibration.model_points(new)
            self.edited = {str(c): [] for c in new.cams}
            self.dirty = True
            self._save_points()
            self.note("Auto calibrate moved the points; check them, correct what is off and save.")
        else:
            self._save_model(new, {"source": "auto calibrate", **report})
            self._use_model(new)
            self._reset_points()
            self.note("Auto calibrate done and saved.")

    def _fit_one(self, cam, p, progress):
        """Auto calibrate of one camera: its homography is fitted with the ring radii of the model in use, the other cameras keep theirs.
        With preview only the points of that camera move on the adjustment page; otherwise the model is saved and used at once."""
        one, report = boardsearch.fit_model({cam: p["H"][cam]}, {cam: p["frames"][cam]}, progress, radii=self.model.radii)
        log.info("calibration report of camera %d: %s", cam + 1, json.dumps(report))
        H = dict(self.model.H)
        H[cam] = one.H[cam]
        new = BoardModel(H, self.model.radii, self.model.sizes, self.model.plane_height)
        if not p["preview"] and self.dirty:
            self._reset_points()                    # an auto calibrate that was never saved: the other cameras keep the model in use
        self._ensure_points()
        self.points[cam] = calibration.model_points(new)[cam]
        self.edited[str(cam)] = []
        if p["preview"]:
            self.dirty = True
            self._save_points()
            self.note(f"Auto calibrate moved the points of camera {cam + 1}; check them, correct what is off and save.")
            return
        self._save_model(new, {"source": f"auto calibrate of camera {cam + 1}", **report}, self.points, self.edited)
        self._use_model(new, changed=[cam])
        self._save_points()
        self.note(f"Auto calibrate of camera {cam + 1} done and saved.")

    # ------------------------------------------------------------------ main loop

    def status(self):
        with self.lock:
            events, notes = list(self.events), list(self.notes)
            pending = self.pending
        return {"cameras": self.cams.status(), "board": {"status": board_status(self.tracker.status, self.cams.status(), self.uncalibrated), "count": self.tracker.count, "moving": self.tracker.moving,
                "throws": [t["segment"]["name"] for t in self.tracker.throws]}, "busy": self.busy, "progress": self.progress, "events": events[::-1],
                "notes": notes[::-1], "settings": self.settings.__dict__, "load": {"feed_ms": round(self.feed_ms, 1), "looks_per_s": round(self.rate, 1)},
                "clips": self.clips.count if self.clips else None, "drift": self.drift,
                "model": {"radii": {str(k): round(v, 2) for k, v in self.model.radii.items()},
                          "sizes": {str(c): list(s) for c, s in self.model.sizes.items()},
                          "detect_sizes": {str(c): list(s) for c, s in self.detect.sizes.items()}, "detect_full": self.detect_full,
                          "plane_height": self.model.plane_height, "plane_height_darts": len(self.height.samples)},
                "uncalibrated": [{"cam": c, "size": list(self.model.sizes[c])} for c in self.uncalibrated],
                "calibrate": {"click": list(pending["need"])} if pending and pending["need"] else None}

    def debug_view(self, view, marks=True):
        """(info, camera -> JPEG) of a view of the debug page. `live`: the pictures of now with the board model; when something has
        changed against the picture after the last settled state (or `marks` is off: never) the change is marked, with the movement
        and the latest look. `problem`: the pictures before and after the last block or unclear change. Worked out when the page asks
        and kept for a moment, so the pictures and their numbers come from the same look."""
        with self._debug_lock:
            problem, now = self.problem, time.monotonic()
            key = problem["entry"]["n"] if view == "problem" and problem else bool(marks)
            kept = self._debug.get(view)
            if kept and kept[0] == key and (view == "problem" or now - kept[1] < 0.3):
                return kept[2], kept[3]
            info, pictures = {"cams": {}, "fused": None}, {}
            if view == "problem":
                if problem:
                    model = self.detect
                    before = {c: detector.prepare(f, model.scale(c)) for c, f in problem["before"].items()}
                    after = {c: detector.prepare(f, model.scale(c)) for c, f in problem["after"].items()}
                    info, pictures = debug.explain(model, before, after, problem["after"])
                    info["event"] = problem["entry"]
            else:
                model = self.detect
                frames, ref = self._for_detection(self.cams.latest_frames()), self.tracker.ref
                changing = marks and (self.tracker.moving or self.tracker.motion > 0.1 * self.settings.motion_fraction or self._live_changed)
                if changing and ref is not None and all(c in frames and c in ref and ref[c].shape[:2] == frames[c].shape[:2] for c in model.cams):
                    info, pictures = debug.explain(model, ref, {c: detector.prepare(frames[c], model.scale(c)) for c in model.cams}, frames)
                    self._live_changed = any(r["area"] for r in info["cams"].values())
                    info["marks"] = True
                else:
                    pictures, self._live_changed = debug.plain(model, frames), False
                    info["marks"] = False
                look = self.tracker.look
                info.update(motion=self.tracker.motion, motion_peak=max((m for _, m in self._motion), default=0.0),
                            motion_threshold=self.settings.motion_fraction, moving=self.tracker.moving, status=self.tracker.status,
                            count=self.tracker.count, min_area=self.settings.min_area, max_area=self.settings.max_area,
                            look=look and {"ago_s": round(now - look["t"], 1), "events": look["events"], "status": look["status"], "why": look["why"]})
            self._debug[view] = (key, now, info, pictures)
            return info, pictures

    def debug_darts(self):
        """(info, camera -> JPEG) of the darts counted since the board was last empty: per dart where every camera put it, and one
        picture per camera with all of them marked, each in its own color. They stay after the takeout, until the first dart of the next
        turn. A dart counted without a picture from before has no cameras and no marks."""
        with self._debug_lock:
            turn = list(self.turn)
            key = tuple(d["entry"]["n"] for d in turn)
            kept = self._debug.get("darts")
            if kept and kept[0] == key:
                return kept[2], kept[3]
            frames = next((d["after"] for d in reversed(turn) if d["after"]), None)
            if frames is None:
                infos, pictures = [{"cams": {}, "fused": None} for _ in turn], {}
            else:
                model = self.detect
                pairs = [({c: detector.prepare(f, model.scale(c)) for c, f in d["before"].items()},
                          {c: detector.prepare(f, model.scale(c)) for c, f in d["after"].items()})
                         if d["before"] and d["after"] else None for d in turn]
                infos, pictures = debug.explain_turn(model, pairs, frames)
            for d, info in zip(turn, infos):
                info["event"] = d["entry"]
            out = {"darts": infos}
            self._debug["darts"] = (key, time.monotonic(), out, pictures)
            return out, pictures

    def jpeg(self, cam, overlay=True):
        frames = self.cams.latest_frames()
        f = frames.get(cam)
        if f is None:
            return None
        with self.lock:
            pending = self.pending
        if overlay and pending is not None and cam in pending["H"]:            # auto calibrate: the board it found, the 20 where it is known
            f = boardsearch.draw(f, pending["H"][cam], cam not in pending["need"])
        elif overlay and (f.shape[1], f.shape[0]) == self.model.sizes.get(cam):
            f = self.model.draw(cam, f)
        ok, buf = cv2.imencode(".jpg", f, [cv2.IMWRITE_JPEG_QUALITY, 80])
        return buf.tobytes() if ok else None

    def run(self):
        threading.Thread(target=self._heartbeat, daemon=True).start()
        port = self.cfg.get("diag_port", 8770)
        if port:
            serve(self, port)
        log.info("detection worker running: %d cameras, model %s", len(self.cams.cams), self.model_path)
        interval = 1.0 / float(self.cfg.get("max_rate", 10))     # the board is still for most of the time: 10 looks per second are plenty
        last, count, t0 = 0.0, 0, time.monotonic()
        while not self.stop.is_set():
            frames = self.cams.frames()
            now = time.monotonic()
            if frames is None or now - last < interval:
                time.sleep(0.005)
                continue
            last = now
            if not self._check_sizes(frames) or self.uncalibrated:      # no calibration for the size of a camera's pictures: no darts
                if self._sent_status != "uncalibrated":
                    self._send_status()
                continue
            frames = self._for_detection(frames)
            for ev in self.tracker.feed(now, frames):
                self.handle(ev)
            self._motion = [(ts, m) for ts, m in self._motion if now - ts < 2.0] + [(now, self.tracker.motion)]
            if self._board_status() != self._sent_status:
                self._send_status()
            if self.clips and not self.settings.save_pictures:
                self.clips.pause()
            elif self.clips:
                self.clips.offer(now, frames, self.tracker.moving or self.tracker.status == "blocked", {"count": self.tracker.count, "status": self.tracker.status})
            took = (time.monotonic() - now) * 1000.0
            self.feed_ms = took if self.feed_ms == 0 else 0.95 * self.feed_ms + 0.05 * took
            count += 1
            if time.monotonic() - t0 >= 2.0:
                self.rate, count, t0 = count / (time.monotonic() - t0), 0, time.monotonic()

    def _send_status(self):
        """The state of the cameras and the tracker for Breakfast; every 2 seconds, and at once when the tracker's status changes
        (so a blocked board shows on the TV view without delay). Returns whether the cameras are fine."""
        ok = all(c["error"] is None and c["age_s"] is not None and c["age_s"] < 2.0 for c in self.cams.status()) and not self.uncalibrated
        self._sent_status = self._board_status()
        self.out.put({"type": "worker", "ok": ok, "status": board_status(self.tracker.status, self.cams.status(), self.uncalibrated), "count": self.tracker.count,
                      "drift": (self.drift or {}).get("level"), "drift_alert": (self.drift or {}).get("alert"),
                      "cameras": [{"error": c["error"], "fps": c["fps"]} for c in self.cams.status()]})
        return ok

    def _board_status(self):
        return "uncalibrated" if self.uncalibrated else self.tracker.status

    def _heartbeat(self):
        while not self.stop.is_set():
            ok = self._send_status()
            if ok:
                self.out.put(state_message(self.tracker, "Heartbeat"))
            self.stop.wait(2.0)


def _short(info):
    out = {}
    for k, v in (info or {}).items():
        out[k] = round(v, 2) if isinstance(v, float) else v
    return out


# ---------------------------------------------------------------------- diagnostics page
# The page asks for its data with relative paths: it works on its own port and behind Breakfast under /diagnostics/.

PAGE = """<!doctype html><meta charset=utf-8><title>Detection</title>
<style>body{font-family:system-ui;background:#17171f;color:#eee;margin:1rem}img{width:32%;border:1px solid #444}
button{padding:.4rem .9rem;margin:.2rem;border-radius:8px;border:1px solid #666;background:#2a2a35;color:#eee;cursor:pointer}
table{border-collapse:collapse;font-size:.85rem}td,th{border-bottom:1px solid #333;padding:.2rem .6rem;text-align:left}
.dbg img{width:100%}.dbg figure{margin:0}.dbg figcaption{font-size:.8rem;color:#bbb}
#imgs,#bs{display:grid;grid-template-columns:repeat(3,1fr);gap:1%}#imgs figcaption{min-height:5rem}#info{min-height:5.5rem;margin:.6rem 0;padding:.4rem 0;border-top:1px solid #333;border-bottom:1px solid #333}#info p{margin:.3rem 0}
#bs.one figure{grid-column:1 / span 3;display:grid;grid-template-columns:1fr 2fr;gap:1rem;align-items:start}#bs figcaption{color:#eee}
.dbg canvas{display:block;width:100%;height:auto;aspect-ratio:1;background:#111;border:1px solid #444}.bar{position:relative;display:inline-block;width:22rem;height:.9rem;background:#111;border:1px solid #444;vertical-align:middle}
.bar i{position:absolute;left:0;top:0;bottom:0;background:#6cb6ff}.bar b{position:absolute;top:-3px;bottom:-3px;width:2px;background:#f5c542}.bar u{position:absolute;top:0;bottom:0;width:2px;background:#fff}
.k-dart{color:#7ddc7d}.k-unclear,.k-blocked{color:#f5c542}.k-takeout,.k-removed{color:#6cb6ff}pre{white-space:pre-wrap;font-size:.8rem}
details{margin:1rem 0}summary{cursor:pointer;font-size:1.17em;font-weight:bold;margin-bottom:.5rem}#tabs button.on{border-color:#6cb6ff;color:#6cb6ff}#vt{font-weight:bold}</style>
<h2>Dart detection</h2>
<div><button onclick="post('reset')">Reset board</button>
<span id=st></span></div>
<div id=tabs></div>
<div class=dbg>
<div id=imgs></div>
<div id=info>
<div id=i0><label><input type=checkbox id=marks checked onchange="shown=undefined;dbgTick()"> Markings</label>
<p>Movement <span class=bar><i id=mv></i><u id=mvp></u><b id=mvt></b></span> <span id=mvx></span></p>
<p id=look></p></div>
<div id=vt></div>
</div>
<div id=bs></div>
<p id=leg style="font-size:.8rem;color:#bbb"></p>
</div>
<h3>Detected events</h3><table id=ev></table>
<details><summary>Log</summary><pre id=nt></pre></details>
<details><summary>Camera status and settings</summary><pre id=cm></pre></details>
<script>
async function post(p){await fetch('api/'+p,{method:'POST'});tick()}
async function tick(){
 const s=await (await fetch('status.json')).json();
 document.getElementById('st').textContent=' board: '+s.board.status+' | darts detected: '+s.board.count+' ['+s.board.throws.join(', ')+'] '+(s.board.moving?'| moving':'')+(s.busy?' | '+s.busy+' '+Math.round(((s.progress||{}).fraction||0)*100)+' % '+((s.progress||{}).text||''):'');
 document.getElementById('ev').innerHTML='<tr><th>#<th>time<th>type<th>darts<th>field<th>info</tr>'+s.events.map(e=>`<tr class=k-${e.kind}><td>${e.n}<td>${e.t}<td>${e.kind}<td>${e.count}<td>${e.field??''}<td>${JSON.stringify(e.info).slice(0,160)}</tr>`).join('');
 document.getElementById('nt').textContent=s.notes.map(n=>n.t+' '+n.text).join('\\n');
 radii=s.model.radii;
 document.getElementById('cm').textContent=JSON.stringify({cameras:s.cameras,settings:s.settings,model:s.model},null,1);
}
const COL=['#ff9f43','#6bff8f','#6bb5ff'];let radii=null,dbgTimer=null,shown=null,tab=0;
const TABS=['Live','Darts','Problem'];
const EXT=' Tip followed along the point: its line, a cross where the combined point uses it, an x where it does not; on the board a ring per camera, filled when used.';
const LEG=['red: changed pixels | cyan: the biggest blob | magenta: line of the shaft | white cross: tip | orange: tip followed along the point. Board: one dot per camera (its number), white cross where they are combined.'+EXT,
 'Every dart in its own color: changed pixels, outline, line of the shaft and tip. Board: one dot per camera (its number), white cross where they are combined.'+EXT,
 'red: changed pixels | cyan: the biggest blob | magenta: line of the shaft | white cross: tip | orange: tip followed along the point. Board: one dot per camera (its number), white cross where they are combined.'+EXT];
{const d=document.getElementById('tabs');TABS.forEach((n,i)=>{const b=document.createElement('button');b.textContent=n;b.onclick=()=>{tab=i;shown=undefined;dbgTick()};d.appendChild(b)})}
{const d=document.getElementById('imgs');for(let i=0;i<3;i++){const f=document.createElement('figure');f.innerHTML=`<img id=ii${i}><figcaption id=ic${i}></figcaption>`;d.appendChild(f);const im=f.firstChild;im.onerror=()=>{im.style.visibility='hidden'};im.onload=()=>{im.style.visibility=''}}}
{const d=document.getElementById('bs');for(let i=0;i<3;i++){const f=document.createElement('figure');f.id='bd'+i;f.innerHTML=`<canvas id=bc${i} width=520 height=520></canvas><figcaption id=bf${i} style="font-size:.85rem"></figcaption>`;d.appendChild(f)}}
function board(i,info,col){const cv=document.getElementById('bc'+i),g=cv.getContext('2d'),R=cv.width,H=R/2,S=H/215,X=(x)=>H+x*S,Y=(y)=>H-y*S;
 cv.style.borderColor=col||'#444';
 g.clearRect(0,0,R,R);g.strokeStyle='#666';g.lineWidth=1.5;
 const rr=radii?Object.values(radii).concat([15.9,6.35]):[170,162,107,99,15.9,6.35];
 for(const r of rr){g.beginPath();g.arc(H,H,r*S,0,7);g.stroke()}
 const ro=radii?radii['170.0']||170:170;
 for(let k=0;k<20;k++){const a=(9+18*k)*Math.PI/180;g.beginPath();g.moveTo(X(15.9*Math.sin(a)),Y(15.9*Math.cos(a)));g.lineTo(X(ro*Math.sin(a)),Y(ro*Math.cos(a)));g.stroke()}
 const cl=(v)=>Math.max(-212,Math.min(212,v));
 g.font='bold 18px sans-serif';g.textAlign='center';
 for(const [c,row] of Object.entries(info.cams||{})){if(!row.mm)continue;const x=X(cl(row.mm[0])),y=Y(cl(row.mm[1]));g.fillStyle=col||'#bbb';g.beginPath();g.arc(x,y,11,0,7);g.fill();g.fillStyle='#111';g.fillText(c,x,y+6)}
 for(const [c,row] of Object.entries(info.cams||{})){if(!row.ext||!row.mm)continue;const e=col||'#ff8c00',x0=X(cl(row.mm[0])),y0=Y(cl(row.mm[1])),x=X(cl(row.ext.mm[0])),y=Y(cl(row.ext.mm[1]));
  g.strokeStyle=e;g.lineWidth=2;g.beginPath();g.moveTo(x0,y0);g.lineTo(x,y);g.stroke();g.beginPath();g.arc(x,y,9,0,7);if(row.ext.used){g.fillStyle=e;g.fill();g.fillStyle='#111'}else{g.stroke();g.fillStyle=e}g.font='bold 14px sans-serif';g.fillText(c,x,y+5)}
 const f=info.fused;if(f){const x=X(cl(f.x)),y=Y(cl(f.y));g.strokeStyle='#fff';g.lineWidth=3;g.beginPath();g.moveTo(x-12,y);g.lineTo(x+12,y);g.moveTo(x,y-12);g.lineTo(x,y+12);g.stroke()}}
function extText(row){return row.ext?` | followed along the point ${row.ext.tip[0]}, ${row.ext.tip[1]} px, board ${row.ext.mm[0]}, ${row.ext.mm[1]} mm (${row.ext.used?'used':'not used'})`:''}
function dot(col){return `<span style="color:${col}">&#9679;</span>`}
function together(f){return f?`combined: <b>${f.field=='0'?'miss':f.field}</b> at ${f.x}, ${f.y} mm<br>cameras ${f.cams}, agreeing ${f.agree}, off the board ${f.off}<br>farthest apart ${f.spread} mm<br>uncertainty ${f.sigma} mm, to the next wire ${f.margin} mm`:'no camera sees a change'}
function images(base,bust){for(let i=0;i<3;i++)document.getElementById('ii'+i).src=base+i+'.jpg?'+bust}
function slots(n,one){document.getElementById('bs').classList.toggle('one',!!one);for(let i=0;i<3;i++)document.getElementById('bd'+i).style.display=i<n?'':'none'}
function showOne(info,base,bust){
 images(base,bust);
 const marked=info.marks!==false&&Object.keys(info.cams||{}).length>0;
 for(let i=0;i<3;i++){const row=(info.cams||{})[i];document.getElementById('ic'+i).innerHTML=`camera ${i}`+(marked&&row?`: blob ${row.area} px`+(row.tip?` | tip ${row.tip[0]}, ${row.tip[1]} px (${row.how}) | board ${row.mm[0]}, ${row.mm[1]} mm`+(row.off?' | off the board':'')+extText(row):` | ${row.how||''}`):'')}
 slots(marked?1:0,true);
 if(marked){board(0,info);document.getElementById('bf0').innerHTML=together(info.fused)}}
function showDarts(d,bust){
 images('debug/darts/',bust);
 for(let i=0;i<3;i++){document.getElementById('ic'+i).innerHTML=`camera ${i}`+d.darts.map((y,k)=>{const row=(y.cams||{})[i];return row?`<br>${dot(COL[k])} dart ${k+1}: blob ${row.area} px`+(row.tip?` | ${row.mm[0]}, ${row.mm[1]} mm`+(row.off?' (off the board)':'')+(row.ext?` → ${row.ext.mm[0]}, ${row.ext.mm[1]} mm (${row.ext.used?'used':'not used'})`:''):` | ${row.how||''}`):''}).join('')}
 slots(3,false);
 for(let i=0;i<3;i++){const x=d.darts[i],cap=document.getElementById('bf'+i);board(i,x||{},x&&COL[i]);
  if(!x){cap.textContent='dart '+(i+1)+': none yet';continue}
  const e=x.event,why=(e.info||{}).why;
  cap.innerHTML=`${dot(COL[i])} dart ${e.count}: <b>${e.field??''}</b> #${e.n} ${e.t}${why?' ('+why+')':''}<br>`+(x.fused?together(x.fused):'no pictures of this dart')}}
async function dbgTick(){
 if(document.hidden)return;
 try{
  [...document.getElementById('tabs').children].forEach((b,i)=>b.classList.toggle('on',i==tab));
  document.getElementById('i0').style.display=tab==0?'':'none';document.getElementById('vt').style.display=tab==0?'none':'';
  document.getElementById('leg').textContent=LEG[tab];
  const vt=document.getElementById('vt');
  if(tab==0){
   const q=document.getElementById('marks').checked?'':'marks=0&';
   const l=await (await fetch('debug/live.json?'+q)).json();
   const top=Math.max(4*l.motion_threshold,l.motion_peak,1e-6),pc=(v)=>Math.min(100,100*v/top)+'%';
   document.getElementById('mv').style.width=pc(l.motion);document.getElementById('mvp').style.left=pc(l.motion_peak);document.getElementById('mvt').style.left=pc(l.motion_threshold);
   document.getElementById('mvx').textContent=`${(100*l.motion).toFixed(2)} % of the pixels (most in 2 s: ${(100*l.motion_peak).toFixed(2)} %, moving from ${(100*l.motion_threshold).toFixed(2)} %) | ${l.moving?'moving':'still'} | blob: dart from ${l.min_area} px, hand from ${l.max_area} px`;
   const k=l.look;document.getElementById('look').textContent='Last check '+(k?`${k.ago_s} s ago: ${k.events.length?k.events.join(', '):(k.status=='blocked'?'blocked':'nothing new')}${k.why?' ('+k.why+')':''}`:'none yet');
   showOne(l,'debug/live/',q+'t='+Date.now());
  }else if(tab==1){
   const d=await (await fetch('debug/darts.json')).json();
   const key=d.darts.map(x=>x.event.n).join(',');
   if(key!==shown){shown=key;vt.innerHTML=[0,1,2].map(i=>`${dot(COL[i])} dart ${i+1}`).join(' &nbsp; ')+(d.darts.length?'':' &nbsp;|&nbsp; no dart in this turn yet');showDarts(d,'n='+key)}
  }else{
   const f=await (await fetch('debug/problem.json')).json();
   const e=f.event,n=e?e.n:null;
   if(n!==shown){shown=n;vt.textContent=e?`Problem: #${e.n} ${e.t} ${e.kind} ${e.field??''} ${(e.info||{}).why??''}`:'Problem: none yet';
    showOne(f,'debug/problem/','n='+n);if(!e)slots(0,true)}
  }
 }catch(e){}
}
dbgTick();dbgTimer=setInterval(dbgTick,500);
tick();setInterval(tick,1500);
</script>"""


def serve(worker, port):
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def _send(self, code, body, ctype):
            try:
                self.send_response(code)
                self.send_header("Content-Type", ctype)
                self.send_header("Content-Length", str(len(body)))
                self.send_header("Cache-Control", "no-store")
                self.end_headers()
                self.wfile.write(body)
            except (BrokenPipeError, ConnectionResetError):
                pass                            # the browser left before the answer was sent (a reload, another page)

        def do_GET(self):
            path = self.path.split("?")[0]
            if path == "/":
                self._send(200, PAGE.encode(), "text/html; charset=utf-8")
            elif path == "/status.json":
                self._send(200, json.dumps(worker.status(), default=str).encode(), "application/json")
            elif path == "/api/settings":
                self._send(200, json.dumps(tuning.describe(worker.settings)).encode(), "application/json")
            elif path == "/api/labels":
                self._send(200, json.dumps(labels.counters(worker.base)).encode(), "application/json")
            elif path == "/api/model":
                self._send(200, json.dumps(worker.adjustment()).encode(), "application/json")
            elif path == "/debug/darts.json":
                self._send(200, json.dumps(worker.debug_darts()[0], default=str).encode(), "application/json")
            elif path.startswith("/debug/darts/") and path.endswith(".jpg") and path[13:-4].isdigit():
                data = worker.debug_darts()[1].get(int(path[13:-4]))
                self._send(200 if data else 404, data or b"", "image/jpeg")
            elif path in ("/debug/live.json", "/debug/problem.json"):
                self._send(200, json.dumps(worker.debug_view(path[7:-5], "marks=0" not in self.path)[0], default=str).encode(), "application/json")
            elif path.startswith(("/debug/live/", "/debug/problem/")) and path.endswith(".jpg"):
                view, cam = path[7:-4].split("/")
                data = worker.debug_view(view, "marks=0" not in self.path)[1].get(int(cam)) if cam.isdigit() else None
                self._send(200 if data else 404, data or b"", "image/jpeg")
            elif path.startswith("/frame/") and path.endswith(".jpg"):
                data = worker.jpeg(int(path[7:-4]), overlay="raw" not in self.path)
                self._send(200 if data else 404, data or b"", "image/jpeg")
            else:
                self._send(404, b"", "text/plain")

        def do_POST(self):
            if self.path == "/api/model/move":
                body = json.loads(self.rfile.read(int(self.headers.get("Content-Length", 0)) or 0) or b"{}")
                state = worker.move_point(int(body["cam"]), str(body["id"]), body["xy"], bool(body.get("snap")))
                return self._send(200 if state else 404, json.dumps(state or {"ok": False}).encode(), "application/json")
            if self.path == "/api/model/discard":
                return self._send(200, json.dumps(worker.discard_points()).encode(), "application/json")
            if self.path == "/api/model/save":
                worker.save_points_as_model()
                return self._send(200, b'{"ok":true}', "application/json")
            if self.path == "/api/model/revert":
                ok = worker.revert_model()
                return self._send(200 if ok else 404, json.dumps({"ok": ok}).encode(), "application/json")
            if self.path == "/api/settings":
                body = json.loads(self.rfile.read(int(self.headers.get("Content-Length", 0)) or 0) or b"{}")
                return self._send(200, json.dumps(worker.change_settings(body if isinstance(body, dict) else {})).encode(), "application/json")
            if self.path == "/api/settings/reset":
                worker.reset_settings()
                return self._send(200, json.dumps(tuning.describe(worker.settings)).encode(), "application/json")
            if self.path == "/api/drift/accept":
                ok = worker.take_reference()
                return self._send(200 if ok else 409, b'{"ok":true}' if ok else b'{"ok":false}', "application/json")
            if self.path == "/api/labels/reset":
                try:
                    labels.reset_counter(worker.base)
                except OSError as e:
                    log.warning("correction counter not reset: %s", e)
                    return self._send(500, b'{"ok":false}', "application/json")
                return self._send(200, json.dumps(labels.counters(worker.base)).encode(), "application/json")
            if self.path == "/api/reset":
                worker.reset()
            elif self.path == "/api/bouncer":
                ok = worker.bouncer()
                return self._send(200 if ok else 409, b'{"ok":true}' if ok else b'{"ok":false}', "application/json")
            elif self.path == "/api/mark":
                worker.mark()
            elif self.path in ("/api/calibrate", "/api/model/auto"):
                body = json.loads(self.rfile.read(int(self.headers.get("Content-Length", 0)) or 0) or b"{}")
                cam = body.get("cam") if isinstance(body, dict) else None
                ok = worker.calibrate(preview=self.path == "/api/model/auto", cam=int(cam) if cam is not None else None)
                if ok is False:
                    return self._send(409, b'{"ok":false}', "application/json")
            elif self.path == "/api/drift/dismiss":
                worker.dismiss_drift()
            elif self.path == "/api/calibrate/click":
                body = json.loads(self.rfile.read(int(self.headers.get("Content-Length", 0)) or 0) or b"{}")
                ok = worker.click(int(body["cam"]), float(body["x"]), float(body["y"]))
                return self._send(200 if ok else 409, json.dumps({"ok": ok}).encode(), "application/json")
            elif self.path == "/api/calibrate/cancel":
                ok = worker.cancel_calibration()
                return self._send(200 if ok else 409, json.dumps({"ok": ok}).encode(), "application/json")
            elif self.path.startswith("/api/label"):
                from urllib.parse import parse_qs, urlparse
                q = parse_qs(urlparse(self.path).query)
                index = int(q.get("index", ["-1"])[0])
                point = {"x": float(q["x"][0]), "y": float(q["y"][0])} if "x" in q and "y" in q else None
                if "at" in q:
                    ok = worker.label_at({"x": float(q["ax"][0]), "y": float(q["ay"][0])}, q.get("field", [""])[0], point=point)
                elif "unseen" in q:
                    ok = worker.label_unseen(q.get("field", [""])[0], point=point)
                else:
                    ok = worker.label(index, q.get("field", [""])[0], point=point)
                return self._send(200 if ok else 404, b'{"ok":true}' if ok else b'{"ok":false}', "application/json")
            else:
                return self._send(404, b"", "text/plain")
            self._send(200, b'{"ok":true}', "application/json")

    srv = devices.diag_server(port, Handler)
    threading.Thread(target=srv.serve_forever, daemon=True, name="detection diagnostics").start()
    log.info("detection diagnostics page on port %d", port)


def _alert_cams(warned):
    """The cameras of the pop-up, from the `warned` of the drift check: [{cam, mm, mismatch}], by camera."""
    return [{"cam": int(k), "mm": w["mm"], "mismatch": w["mismatch"]} for k, w in sorted(warned.items(), key=lambda kv: int(kv[0]))]


def board_status(tracker_status, cameras, uncalibrated=()):
    """What Breakfast is told about the board: `no_cameras` while a camera cannot be opened or read, `uncalibrated` while a camera has
    no calibration for the size of its pictures, else the tracker's status."""
    if any(c["error"] for c in cameras):
        return "no_cameras"
    return "uncalibrated" if uncalibrated else tracker_status


def model_path(cfg):
    return Path(cfg.get("model", Path(cfg.get("dir", "detection")) / "calib_model.json"))


def wait_for_model(cfg, out, stop=None):
    """Returns once the board model can be read. Without one the detection cannot follow the board: the worker stays alive, tells
    Breakfast `no_model` and looks again every few seconds, instead of ending and being started over and over."""
    path, told = model_path(cfg), False
    while stop is None or not stop.is_set():
        try:
            BoardModel.from_file(path)
            return True
        except (OSError, ValueError, KeyError, TypeError) as e:
            if not told:
                log.warning("no usable board model at %s (%s: %s): the dart detection waits for it", path, type(e).__name__, e)
                told = True
        out.put({"type": "worker", "ok": False, "status": "no_model", "count": 0, "cameras": []})
        time.sleep(MODEL_WAIT_S) if stop is None else stop.wait(MODEL_WAIT_S)
    return False


def _end_process():
    """End this process at once. On Windows `os._exit` still runs the shutdown of every DLL, which can hang while a DirectShow camera
    streams, and a hung worker keeps its cameras and its port; `os.kill` there is TerminateProcess."""
    if sys.platform == "win32":
        os.kill(os.getpid(), signal.SIGTERM)
    os._exit(0)


def watch_parent(parent=None, interval=None, leave=None):
    """End the worker when the Breakfast process that started it is gone (killed or crashed: `daemon` only covers a clean exit).
    Runs as a thread; does nothing in a process that was not started by `multiprocessing`."""
    parent = parent or multiprocessing.parent_process()
    if parent is None:
        return
    leave = leave or _end_process
    while parent.is_alive():
        time.sleep(PARENT_CHECK_S if interval is None else interval)
    log.warning("Breakfast is gone: the detection worker ends")
    leave()


def run(cfg, out):
    """Entry point of the worker process."""
    threading.Thread(target=watch_parent, daemon=True, name="parent watch").start()
    cv2.setNumThreads(int(cfg.get("cv_threads", 2)))
    logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(name)s: %(message)s")
    if not model_path(cfg).exists():                     # a new board: the player sets it up from the Board page
        setup.run_setup(cfg, model_path(cfg), out)
    wait_for_model(cfg, out)
    Worker(cfg, out).run()
