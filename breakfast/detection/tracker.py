"""The state of the board over time, from the pictures of the cameras.

Rules (all thresholds are in `Settings` and tuned at the board):
* The board is *moving* while the pictures change from one to the next (a hand, a flying dart, a wobbling dart). When it has
  been still for `settle_s`, it is *settled* and compared with the picture after the last settled state (`ref`).
* A new dart: the settled picture differs from `ref` and `locate` finds the new tip. The dart count goes up, `ref` is the settled
  picture. Two darts that landed within one look are both counted when two cameras show the second one as a dart of its own.
* The darts were taken out: darts were counted, and the settled picture equals the empty one: the board, and the surround even when
  it moved a few pixels (a dart that sticks in it is still in it).
* The surround moved (a dart that sticks in it shakes it): a big change outside the board that is gone when the picture may move
  by a few pixels, and no hand on the board. The picture is the new reference at once and the dart is counted as a miss.
* No change: `ref` follows the picture slowly, so light changes do not pile up as differences.
The first settled picture after the start is taken as the empty board.

The pixel values of `Settings` are those of a picture 800 pixels wide; for a wider picture they grow with it, per camera
(`BoardModel.scale`: lengths with the scale, areas with its square).
"""
import logging
import math
import time
from dataclasses import dataclass, field

import cv2
import numpy as np

from breakfast.detection import detector

log = logging.getLogger(__name__)

BOUNCE_COORDS = {"x": 0.0, "y": 1.2}    # where the miss of a bounce is drawn: outside the board, never near a real dart


def _is_bounce(throw):
    return bool((throw.get("detection") or {}).get("bounce"))


def _not_on_board(throw):
    """A dart that has no sure place on the board to check the pictures at: a bounce, a dart that sticks beside the board, a miss
    the cameras put beside the board, or one whose tip another dart hides (its place is a guess)."""
    d = throw.get("detection") or {}
    return bool(d.get("bounce") or d.get("outside") or d.get("hidden") or _guessed_miss(throw))


def _guessed_miss(throw):
    """A miss the cameras put beside the board (not a bounce, not one that sticks beside it): its place is a guess."""
    d = throw.get("detection") or {}
    return not (throw.get("segment") or {}).get("multiplier", 1) and not (d.get("bounce") or d.get("outside") or d.get("hidden"))


@dataclass
class Settings:
    settle_s: float = 0.35          # how long the board must be still before it is looked at
    motion_pixel: int = 16          # gray-level difference between two pictures that counts as moving
    motion_fraction: float = 0.002  # share of the pixels in the board region that must move
    min_cams: int = 2               # cameras that must see a new dart
    min_area: int = detector.MIN_AREA
    max_area: int = 13000           # a changed blob bigger than this in two cameras (or twice as big in one) is a hand or an arm ...
    big_dart_looks: int = 2         # ... unless the cameras put a dart at the same place in this many looks in a row (see `_big_dart`)
    outside_looks: int = 2          # looks in a row (about 0.3 s apart) that must show the same change beside the board before it is a miss ...
    outside_px: float = 8.0         # ... with its lower end within this many pixels of the first look in every camera (see `_outside_dart`)
    outside_mm: float = 170.0       # a camera point farther from the center than this (the double ring) is beside the board for these rules: a dart in
                                    # the surround sits in front of the board, so a camera may put it just inside `detector.OFF_MM`
    one_cam_area: int = 600         # a still change only one camera sees beside the board is a miss when its blob is this big ...
    one_cam_appeared: float = 0.8   # ... this much of it is new against the empty board ...
    one_cam_tolerance: float = 1.0  # ... with the shine left out (see `detector.without_shine`), and it stays in place for two looks (see `_one_camera_miss`)
    support: float = 0.10           # share of changed pixels around a counted dart (against the empty board) below which it is gone
    hidden_mm: float = 60.0         # a change the cameras disagree about is a dart behind a counted one when a camera puts it this close to that one (see `_hidden_dart`)
    pair_mm: float = 30.0           # a second new dart in the same look must be this far from the first ...
    pair_counted_mm: float = 25.0   # ... and from every counted dart (a wobbling one changes the picture too) ...
    pair_area: int = 500            # ... and two cameras that agree on it must see it as a blob this big (see `_second_dart`)
    same_spot_mm: float = 10.0      # a new dart this close to a counted one may be that dart, pushed by a bounce-out ...
    new_body_ratio: float = 1.15    # ... unless the picture around it has this much more changed than when it was counted (real darts: 1.4 to 2.5)
    uncertain_margin_mm: float = 2.0    # a dart closer than this to a wire or ring is marked as uncertain ...
    uncertain_sigma: float = 1.6        # ... and so is one whose position the cameras only know to within this (mm)
    block_log_s: float = 3.0        # a blocked board that lasts at least this long is logged as an event (when it ends); one that is taken as it is always
    patience: int = 20              # looks (about 0.3 s apart) at a blocked board before the picture is taken as it is
    retry_s: float = 1.0            # when a change could not be explained, look again after this long
    recount: bool = True            # count a dart that the picture shows but the count missed (see `_recount`)
    recount_looks: int = 2          # settled looks in a row that must show it at the same place
    recount_window_px: tuple = (40, 150, 20)    # around a counted dart's tip: pixels to each side, up and down that a dart already accounts for
    max_darts: int = 3              # a recount never goes beyond this many darts on the board
    empty_area: int = 300           # a still board that differs from the empty one by less than this in every camera is empty: the takeout ...
    empty_shift_px: int = 3         # ... when the board may have moved by this many pixels (pulling the darts moves it a little)
    surround_shift_px: int = 3      # a change in the surround that is gone when it may move by this many pixels is a moved surround
    surround_tolerance: float = 1.0 # the surround is empty again (the takeout) when, in all but one camera, it differs from the empty one by less than
                                    # `empty_area`, a pixel allowed this many times how sharp the picture is there ...
    surround_edge: float = 12.0     # ... and leaving out the pixels near an edge sharper than this (the shining rim, which light and a small move change) ...
    surround_band_px: int = 15      # ... within this width (see `detector.edge_band`)
    edge_play_px: int = 1           # a change as big as a hand is measured once more on the edges with this much play: light and shine are no hand
    pull_motion_s: float = 0.5      # a turn of misses only is taken out after this long a movement in the picture (a hand pulling) ...
    pull_window_s: float = 4.0      # ... within this many seconds before the look
    exposure: int = 0               # camera exposure time (100 microseconds), 0 = the camera's automatic (the cameras apply it, not the tracker)
    white_balance: int = 0          # camera white balance (Kelvin), 0 = the camera's automatic
    drift_mm: float = 3.0           # a camera whose picture moved so far that the double ring is off by this many mm is reported (see `drift.py`)
    save_pictures: bool = False     # save clips and event pictures (the worker does, not the tracker)


@dataclass
class Event:
    kind: str                       # "dart", "takeout", "unclear", "empty", "baseline"
    t: float
    count: int                      # darts on the board after the event
    throw: dict | None = None       # the dart as Breakfast stores it
    info: dict = field(default_factory=dict)
    before: dict | None = None      # pictures (camera -> BGR), for the log of events
    after: dict | None = None


GONE_KEPT = 12                      # pulled darts kept for late corrections: the last few turns


class BoardTracker:
    def __init__(self, model, settings=None):
        self.model = model
        self.s = settings or Settings()
        self.count = 0
        self.throws = []
        self._face_seen = False     # a counted dart showed on the board face since it was last empty (see `_face_empty`)
        self.gone = []              # the darts pulled lately, newest last: a correction made after the takeout still finds its dart
        self.sup0 = []              # per counted dart: its support in every camera when it was counted (see `_pushed`)
        self.ref = None             # camera -> prepared picture after the last settled state
        self.empty = None           # camera -> prepared picture of the empty board
        self.empty_hp = None        # the same, high-pass filtered (see `detector.highpass`)
        self.ref_raw = None
        self._prev = None           # camera -> small gray picture of the previous call
        self._still_since = None
        self._moved_from = self._moved_to = None        # first and last moving look of the latest movement
        self._last_t = None         # time of the previous call
        self._moving_log = []       # (time, seconds) of the calls that saw movement lately (see `_pulled`)
        self._band = (None, None)   # (empty_hp, camera -> pixels near its strong edges), see `_surround_empty`
        self._handled = True        # the current still period has been looked at
        self._retry_at = 0.0
        self.moving = False
        self.motion = 0.0           # share of the pixels that moved between the last two looks (the most of any camera)
        self.look = None            # what the latest look at the still board came to: {t, events, status, why}
        self._unclear = 0           # changes in a row that could not be explained
        self._missing = None        # [x_mm, y_mm, looks]: where the picture shows a dart that is not counted, and for how many looks
        self._big_seen = None       # what `locate` found in the latest big change
        self._big = None            # [x_mm, y_mm, looks]: where a big change looks like a dart close to a camera, and for how many looks
        self._hidden = None         # [x_mm, y_mm, looks]: where a change the cameras disagree about may be a dart behind a counted one
        self._outside = None        # [camera -> lower end of the change (pixels), looks]: a change all cameras put beside the board
        self._outside_tries = 0     # looks at a small change beside the board that did not stay in place (see `_small_outside`)
        self._one = None            # (camera, lower end in pixels): a change only that camera sees beside the board (see `_one_camera_miss`)
        self._blocked = 0           # looks in a row at a board that something is in the way of
        self._block = None          # the block that is going on: {t0, looks, info, frames}
        self._block_hit = False
        self.status = "starting"
        self.use_model(model)

    def use_model(self, model):
        """Follow the board with another model (a new calibration); the darts and the pictures of the board stay as they are."""
        self.model = model
        self._k = {c: model.scale(c) for c in model.cams}
        self._small_mask = {c: cv2.resize(m, None, fx=0.25 / self._k[c], fy=0.25 / self._k[c], interpolation=cv2.INTER_NEAREST) > 0
                            for c, m in model.masks.items()}
        self._surround = {c: cv2.bitwise_and(m, cv2.bitwise_not(model.faces[c])) for c, m in model.masks.items()}   # the picture around the board
        self._band = (None, None)

    # ------------------------------------------------------------------ helpers

    def _area(self, cam, value):
        """An area of `Settings` in pixels of this camera's picture."""
        return value * self._k[cam] ** 2

    def _shape(self, cam):
        return self.model.sizes[cam][1], self.model.sizes[cam][0]

    def _small(self, frame, cam):
        g = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
        f = 0.25 / self._k[cam]
        return cv2.GaussianBlur(cv2.resize(g, None, fx=f, fy=f, interpolation=cv2.INTER_AREA), (3, 3), 0)

    def _motion(self, small):
        if self._prev is None:
            return 1.0
        frac = 0.0
        for c, img in small.items():
            m = self._small_mask[c]
            moved = (cv2.absdiff(img, self._prev[c]) > self.s.motion_pixel) & m
            frac = max(frac, float(moved.sum()) / max(1, int(m.sum())))
        return frac

    def _forget(self, throws):
        self.gone = (self.gone + list(throws))[-GONE_KEPT:]

    def reset(self):
        """Take the next settled picture as the empty board again (and forget the darts)."""
        self._forget(self.throws)
        self._face_seen = False
        self.count, self.throws, self.sup0, self.ref, self.empty, self.empty_hp, self.ref_raw = 0, [], [], None, None, None, None
        self._missing = None
        self._big = None
        self._outside = None
        self._one = None
        self._block = None
        self._handled = False

    # ------------------------------------------------------------------ main step

    def feed(self, t, frames):
        """One set of pictures (camera -> BGR). Returns the events it caused."""
        small = {c: self._small(f, c) for c, f in frames.items()}
        frac = self.motion = self._motion(small)
        self._prev = small
        last, self._last_t = self._last_t, t
        if frac > self.s.motion_fraction and last is not None:
            self._moving_log = [(ts, d) for ts, d in self._moving_log if ts >= t - self.s.pull_window_s] + [(t, min(t - last, 1.0))]
        if frac > self.s.motion_fraction:
            if not self.moving:
                self._moved_from = t
            self._still_since, self._handled, self.moving, self._moved_to = None, False, True, t
            self._outside = None
            return []
        self.moving = False
        if self._still_since is None:
            self._still_since = t
        if self._handled or t - self._still_since < self.s.settle_s or t < self._retry_at:
            return []
        self._block_hit = False
        events = self._settled(t, frames)
        if not self.count:
            self._face_seen = False
        elif not self._face_seen and any(e.kind == "dart" for e in events):
            self._face_seen = not self._face_quiet({c: detector.highpass(p, self._k[c]) for c, p in self.ref.items()})
        if self._block is not None and not self._block_hit:
            events = self._end_block(t) + events
        why = next((e.info["why"] for e in events if e.info.get("why")), self._block["info"].get("why") if self._block else None)
        self.look = {"t": t, "events": [e.kind for e in events], "status": self.status, "why": why}
        return events

    def _end_block(self, t):
        """The board is not blocked any more (or the picture was taken as it is): the state goes back, and a block that lasted
        a while is logged: how long, why, what changed per look and in which camera, the reference picture it was measured
        against (`before`) and the picture of its first look (`after`)."""
        b, self._block = self._block, None
        self.status = "takeout" if self.count >= 3 else "ready"
        seconds = t - b["t0"]
        if seconds < self.s.block_log_s and not b["accepted"]:
            return []
        peak = {c: max(row[1][c] for row in b["trace"]) for c in b["trace"][0][1]}
        info = {"seconds": round(seconds, 1), "looks": b["looks"], "accepted": b["accepted"], "peak": peak,
                "trace": [[round(ts, 1), row] for ts, row in b["trace"][:80]], **b["info"]}
        return [Event("blocked", t, self.count, info=info, before=b["ref"], after=b["frames"])]

    def _settled(self, t, frames):
        self._work_from = time.monotonic()
        prepared = {c: detector.prepare(f, self._k[c]) for c, f in frames.items()}
        if self.ref is None:
            self.ref, self.empty, self.ref_raw = prepared, prepared, frames
            self.empty_hp = {c: detector.highpass(p, self._k[c]) for c, p in prepared.items()}
            self._handled = True
            self.status = "ready"
            return [Event("baseline", t, 0, info={"note": "empty board taken"}, after=frames)]
        hp = {c: detector.highpass(p, self._k[c]) for c, p in prepared.items()}
        if any(not _is_bounce(th) for th in self.throws):   # the darts were taken out (checked first: three darts that go are a big change)
            if self._face_empty(hp) and self._surround_empty(hp):          # every dart goes, also one beside the board
                return self._takeout(t, frames, prepared)
            gone = {c: detector.changed_area(self.model.faces[c], self.empty_hp[c], hp[c], k=self._k[c]) for c in prepared}
            misses_only = not any(not _not_on_board(th) for th in self.throws)     # the board looks empty after misses too: a hand must have pulled
            if self._is_empty(gone) and self._surround_empty(hp) and (not misses_only or self._pulled()):
                return self._takeout(t, frames, prepared)
        # against `ref` the pictures are compared at its brightness: a camera whose exposure steps is no change on the board
        level = {c: detector.level(self.model.masks[c], self.ref[c], p) for c, p in prepared.items()}
        changed = {c: detector.changed_area(self.model.masks[c], self.ref[c], level[c], k=self._k[c]) for c in prepared}
        before, after = self.ref, level                     # the pictures a dart is looked for in
        light = False                                       # the change is light and shine, no hand: nothing blocks this look
        if any(a > self._area(c, self.s.max_area) // 2 for c, a in changed.items()):
            # as big as a hand: measured once more on the edges, where a pixel may come from its neighbour. Light that steps (the exposure
            # follows a flight close to a camera) and the shine of edges are gone there; a hand is not. The play also hides a thin dart,
            # so it only says whether a hand is there: the dart is then looked for in the edge pictures without play.
            ref_hp = {c: detector.highpass(p, self._k[c]) for c, p in self.ref.items()}
            edges = {c: detector.empty_change(self.model.masks[c], ref_hp[c], hp[c], detector.px(self.s.edge_play_px, self._k[c]), k=self._k[c])
                     for c in prepared}
            if all(a <= self._area(c, self.s.max_area) // 2 for c, a in edges.items()):
                light, before, after = True, ref_hp, hp
                changed = {c: detector.changed_area(self.model.masks[c], ref_hp[c], hp[c], k=self._k[c]) for c in prepared}
        big = not light and sum(1 for c, a in changed.items() if a > self._area(c, self.s.max_area)) >= 2
        if big and self._surround_moved(hp):
            return self._surround_miss(t, frames, prepared, changed)
        if big:
            dart = self._big_dart(changed, level)
            if dart is None:
                return self._outside_or_blocked(t, frames, prepared, self._big_seen, {"changed": changed, "why": "big change: a hand or an arm"})
            if not dart:                                    # it looks like a dart: look once more before it is counted
                self._handled = False
                self._retry_at = t + 0.3
                return []
        else:
            self._big = None
        # one camera that sees far more than a dart (an arm right in front of it) is left out; the others still look at the board
        covered = [] if light else [c for c, a in changed.items() if a > 2 * self._area(c, self.s.max_area)]
        waited, self._blocked = self._blocked, 0           # a look that ends blocked again goes on counting from where it was (see below)
        seen = [c for c, a in changed.items() if a >= self._area(c, self.s.min_area) and c not in covered]
        if not seen:
            # nothing new: follow the light, and notice that the board is empty again
            self.ref, self.ref_raw = prepared, frames
            if self.count == 0:
                self.empty = prepared
                self.empty_hp = {c: detector.highpass(p, self._k[c]) for c, p in prepared.items()}
            self._handled = True
            events = self._drop_unsupported(t, frames, prepared)   # nothing new: check that every counted dart is still there
            return events or self._recount(t, frames, prepared, hp)
        masks = {c: (np.zeros_like(m) if c in covered else m) for c, m in self.model.masks.items()}
        result = detector.locate(self.model, before, after, min_cams=self.s.min_cams, masks=masks)
        if result is None and covered:
            self._blocked = waited
            return self._blocked_board(t, frames, prepared, {"changed": changed, "why": "a camera is covered and the others see no dart"})
        if result is None:
            return self._unclear_change(t, frames, prepared, {"changed": changed})
        if result["cams"] >= 2 and result["agree"] < 2:
            if not light and any(a > self._area(c, self.s.max_area) // 2 for c, a in changed.items()):     # a big change, nearly an arm: the old rule
                self._blocked = waited
                return self._outside_or_blocked(t, frames, prepared, result, {"changed": changed, "spread": round(result["spread"], 1),
                                                                              "why": "the cameras disagree: a hand or an arm"})
            outside = self._small_outside(t, frames, prepared, hp, result, seen, changed)
            if outside is not None:
                return outside
            hidden = self._hidden_dart(t, frames, prepared, hp, result, seen, changed)
            if hidden is not None:
                return hidden
            one = self._one_camera_miss(t, frames, prepared)
            if one is not None:
                return one
            # A small change on a still board and the cameras put it at different places (a flight that turned after a bounce, a dart
            # that only one camera sees). Looking again shows the same picture, so nobody waits: the picture is taken as it is, nothing is
            # counted, and a dart that is really there is counted by `_recount` once two cameras show it.
            before = self.ref_raw
            self.ref, self.ref_raw = prepared, frames
            self._handled = False                       # look again soon: a still board is not looked at otherwise, and `_recount` needs its looks
            self._retry_at = t + 0.3
            self._unclear = 0
            return [Event("unclear", t, self.count, info={"changed": changed, "spread": round(result["spread"], 1), "accepted": True,
                                                          "why": "the cameras disagree"}, before=before, after=frames)]
        shares = [detector.appeared(self.model.masks[c], self.ref[c], self.empty_hp[c], hp[c], ref_hp=detector.highpass(self.ref[c], self._k[c]),
                                    k=self._k[c]) for c in seen]
        if self.count and float(np.median(shares)) < 0.5:
            return self._removed(t, frames, prepared, result, shares)
        self._unclear = 0
        near = self._pushed(result, hp)
        if near is not None:
            self.ref, self.ref_raw = prepared, frames
            self._handled = True
            return [Event("moved", t, self.count, info={"field": self.throws[near]["segment"]["name"], "now": result["field"]}, before=None, after=frames)]
        second = None if big else self._second_dart(result, before, after, masks)
        events = []
        for found in [result] + ([second] if second else []):
            throw = detector.to_throw(found)
            throw["detection"] = self._quality(found)
            if big:
                throw["detection"]["uncertain"] = True
            if found is second:
                throw["detection"].update(uncertain=True, second=True)     # the third camera saw both darts as one
            self.count += 1
            self.throws.append(throw)
            self.sup0.append(self._support_of(found["x"], found["y"], hp))
            info = {**found, "changed": changed, "timing": self._timing(t)} if found is result else {**found, "changed": changed, "second": True}
            events.append(Event("dart", t, self.count, throw=throw, info=info, before=self.ref_raw, after=frames))
        self.ref, self.ref_raw = prepared, frames
        self._handled = True
        self.status = "takeout" if self.count >= 3 else "ready"
        return events

    def _second_dart(self, first, before, after, masks):
        """A second dart that landed in the same look as `first` (two darts thrown fast, the board was not still in between), or None.
        In every camera the blob of the first dart is left out and the biggest other blob with a shaft line is taken; it is a dart when
        two cameras agree on it, each sees it as a blob of at least `pair_area`, and it is `pair_mm` from the first dart and
        `pair_counted_mm` from every counted one. A camera that sees both darts as one blob gives no point; the position is the median
        of the cameras that agree."""
        if self.count + 1 >= self.s.max_darts:
            return None
        result = detector.locate(self.model, before, after, min_cams=2, masks=masks, exclude=(first["x"], first["y"]), need_line=True)
        if result is None or result["agree"] < 2:
            return None
        agree = [c for c, tip in result["tips"].items()
                 if math.dist(tip["mm"], (result["x"], result["y"])) <= detector.AGREE_MM and tip["area"] >= self._area(c, self.s.pair_area)]
        if len(agree) < 2:
            return None
        if len(agree) < len(result["tips"]):                # the position from the cameras that agree only
            only = {c: (m if c in agree else np.zeros_like(m)) for c, m in masks.items()}
            result = detector.locate(self.model, before, after, min_cams=2, masks=only, exclude=(first["x"], first["y"]), need_line=True)
            if result is None or result["agree"] < 2:
                return None
        point = (result["x"], result["y"])
        if math.dist(point, (first["x"], first["y"])) < self.s.pair_mm:
            return None
        if any(math.dist(point, (th["coords"]["x"] * 170.0, th["coords"]["y"] * 170.0)) < self.s.pair_counted_mm
               for th in self.throws if not _not_on_board(th)):
            return None
        return result

    def _timing(self, t):
        """Where the time to a counted dart went: how long the board moved, how long it was still before the look, the work."""
        if self._moved_from is None:
            return None
        return {"moving_s": round(self._moved_to - self._moved_from, 2), "still_s": round(t - self._moved_to, 2),
                "work_ms": round((time.monotonic() - self._work_from) * 1000)}

    def _quality(self, result):
        """How sure the detection is about a dart: the distance to the nearest wire or ring, the uncertainty of the position, and
        whether every camera agrees. A dart that fewer than all cameras saw is uncertain: with two cameras nothing tells a wrong
        point from a right one (the three wrong darts of the first 501 at the board were all seen by two agreeing cameras). Stored
        with the throw; `uncertain` goes into the log of counted darts for analysis."""
        all_cams = len(self.model.cams)
        uncertain = result["margin"] < self.s.uncertain_margin_mm or result["sigma"] > self.s.uncertain_sigma \
            or result["cams"] < all_cams or result["agree"] < result["cams"]
        return {"margin": round(result["margin"], 1), "sigma": round(result["sigma"], 2), "cams": result["cams"], "agree": result["agree"],
                "uncertain": bool(uncertain)}

    def _support_of(self, x_mm, y_mm, hp):
        return {c: detector.support(self._shape(c), self.model, c, x_mm, y_mm, self.empty_hp[c], hp[c]) for c in self.model.cams}

    def _pushed(self, result, hp):
        """Index of the counted dart that the new change is only a push of (a bounce-out nudged it), or None. A new dart close to a counted
        one adds a body to the picture around it (more changed pixels than when that dart was counted); a pushed dart does not."""
        for i, th in enumerate(self.throws):
            if _not_on_board(th):
                continue
            x, y = th["coords"]["x"] * 170.0, th["coords"]["y"] * 170.0
            if ((x - result["x"]) ** 2 + (y - result["y"]) ** 2) ** 0.5 > self.s.same_spot_mm:
                continue
            now = self._support_of(x, y, hp)
            ratios = sorted(now[c] / max(self.sup0[i][c], 0.05) for c in now)
            if ratios[len(ratios) // 2] < self.s.new_body_ratio:
                return i
        return None

    def _removed(self, t, frames, prepared, result, shares):
        """A change that is no new dart: a dart was pulled out (or fell out). The nearest counted dart goes."""
        pos = (result["x"], result["y"])
        near = None
        for i, th in enumerate(self.throws):
            d = ((th["coords"]["x"] * 170.0 - pos[0]) ** 2 + (th["coords"]["y"] * 170.0 - pos[1]) ** 2) ** 0.5
            if d <= 15.0 and (near is None or d < near[1]):
                near = (i, d)
        if near is None:
            return self._unclear_change(t, frames, prepared, {"removed_share": shares, "pos": pos})
        gone = self.throws.pop(near[0])
        self._forget([gone])
        self.sup0.pop(near[0])
        self.count -= 1
        self.ref, self.ref_raw = prepared, frames
        self._handled = True
        if self.count == 0:
            self.empty = prepared
            self.empty_hp = {c: detector.highpass(p, self._k[c]) for c, p in prepared.items()}
            self.status = "ready"
        event = Event("removed", t, self.count, info={"field": gone["segment"]["name"], "left": self.count}, after=frames)
        # the board is not looked at again while it stays still: the other darts are checked now, or a takeout that was read as
        # one dart pulled out would leave the rest counted on an empty board
        return [event] + self._drop_unsupported(t, frames, prepared)

    def _big_dart(self, changed, prepared):
        """Whether a change as big as a hand is a dart after all: one that sticks close to a camera (in the number ring, at the edge
        of the board) fills far more of its picture than a dart on the board. None: a hand or an arm. False: it looks like a dart,
        look again. True: all cameras that see it put it at the same place in `big_dart_looks` looks in a row, it is counted like any dart
        (marked as uncertain). A camera that sees far more than that is left out, as for a dart on the board; two of them are an arm."""
        covered = [c for c, a in changed.items() if a > 2 * self._area(c, self.s.max_area)]
        self._big_seen = None
        if len(changed) - len(covered) < 2:
            self._big = None
            return None
        masks = {c: (np.zeros_like(m) if c in covered else m) for c, m in self.model.masks.items()}
        result = self._big_seen = detector.locate(self.model, self.ref, prepared, min_cams=2, masks=masks)
        if result is None or result["agree"] < result["cams"]:      # three darts that went leave such a change too, at three places
            self._big = None
            return None
        if self._big and ((self._big[0] - result["x"]) ** 2 + (self._big[1] - result["y"]) ** 2) ** 0.5 <= self.s.same_spot_mm:
            self._big[2] += 1
        else:
            self._big = [result["x"], result["y"], 1]
        if self._big[2] < self.s.big_dart_looks:
            return False
        self._big = None
        return True

    def _hidden_dart(self, t, frames, prepared, hp, result, seen, changed):
        """A small change on a still board that the cameras put at different places, next to a counted dart: a new dart whose tip that
        dart hides in some cameras, so their points are wrong. None: it is not one. []: it looks like one, look again. Else the event of
        the dart: counted at the camera point closest to a counted dart, marked as uncertain (the player corrects a wrong field).
        Its place is a guess, so nothing checks it against the pictures; it goes with the takeout. Something that appeared in two cameras
        is asked for (a dart that was pulled, or a flight that only turned, leaves a change that is no new body)."""
        placed = [th for th in self.throws if not _is_bounce(th) and not (th.get("detection") or {}).get("outside")]
        if self.count >= self.s.max_darts or not placed:
            self._hidden = None
            return None
        appeared = sum(1 for c in seen if detector.appeared(self.model.masks[c], self.ref[c], self.empty_hp[c], hp[c],
                                                            ref_hp=detector.highpass(self.ref[c], self._k[c]), k=self._k[c]) >= 0.5)
        best = None
        for c, tip in result["tips"].items():
            for th in placed:
                d = math.dist(tip["mm"], (th["coords"]["x"] * 170.0, th["coords"]["y"] * 170.0))
                if d <= self.s.hidden_mm and (best is None or d < best[0]):
                    best = (d, tip["mm"])
        if appeared < 2 or best is None:
            self._hidden = None
            return None
        x, y = float(best[1][0]), float(best[1][1])
        if self._hidden and math.dist(self._hidden[:2], (x, y)) <= self.s.same_spot_mm:
            self._hidden[2] += 1
        else:
            self._hidden = [x, y, 1]
        if self._hidden[2] < self.s.recount_looks:
            self._handled = False
            self._retry_at = t + 0.3
            return []
        self._hidden = None
        field = self.model.field(x, y)
        throw = detector.to_throw({"x": x, "y": y, "field": field})
        throw["detection"] = {"uncertain": True, "hidden": True, "cams": result["cams"], "agree": result["agree"]}
        self.count += 1
        self.throws.append(throw)
        self.sup0.append(None)
        before, self.ref, self.ref_raw = self.ref_raw, prepared, frames
        self._handled = True
        self._unclear = 0
        self.status = "takeout" if self.count >= 3 else "ready"
        return [Event("dart", t, self.count, throw=throw, info={**result, "x": x, "y": y, "field": field, "hidden": True, "changed": changed,
                                                                "why": "behind another dart"}, before=before, after=frames)]

    def _beside(self, result):
        """Cameras that put the change beside the board for the rules of a dart in the surround (see `Settings.outside_mm`)."""
        return sum(1 for v in result["tips"].values() if math.hypot(*v["mm"]) > self.s.outside_mm)

    def _one_camera_miss(self, t, frames, prepared):
        """A still change that only one camera sees, beside the board: a dart in the surround that the other cameras do not see. The shine
        of the rim is left out first, then that camera must see a blob of `one_cam_area`, mostly new against the empty board, at the same
        place in two looks. None: it is not one. []: look again. Else the event of the miss, marked as uncertain."""
        if self.count >= self.s.max_darts or self.empty_hp is None:
            self._one = None
            return None
        ref_hp = {c: detector.highpass(p, self._k[c]) for c, p in self.ref.items()}
        hp = {c: detector.highpass(p, self._k[c]) for c, p in prepared.items()}
        calm = {c: detector.without_shine(ref_hp[c], hp[c], self.s.one_cam_tolerance, k=self._k[c]) for c in hp}
        result = detector.locate(self.model, ref_hp, calm, min_cams=1)
        if result is None or result["cams"] != 1 or self._beside(result) != 1:
            self._one = None
            return None
        (cam, tip), = result["tips"].items()
        if tip["area"] < self._area(cam, self.s.one_cam_area) or detector.appeared(
                self.model.masks[cam], self.ref[cam], self.empty_hp[cam], hp[cam], ref_hp=ref_hp[cam], k=self._k[cam]) < self.s.one_cam_appeared:
            self._one = None
            return None
        if self._one and self._one[0] == cam and math.dist(self._one[1], tip["px"]) <= self.s.outside_px * self._k[cam]:
            self._one = None
            return self._miss(t, frames, prepared, {"cams": 1, "agree": 1, "one_camera": True},
                              {**result, "outside": True, "why": "beside the board, one camera"})
        self._one = (cam, tip["px"])
        self._handled = False
        self._retry_at = t + 0.3
        return []

    def _outside_dart(self, result):
        """Whether a change that would block the board is a dart beside it (in the surround, outside the plane of the board): every
        camera that sees it puts its lower end off the board, each at another place, and that end stays where it is in every camera for
        `outside_looks` looks without any movement between them. An arm that is held still at the edge for that long looks the same."""
        if result is None or self.count >= self.s.max_darts or result["cams"] < 2 or self._beside(result) < result["cams"]:
            self._outside = None
            return False
        tips = {c: v["px"] for c, v in result["tips"].items()}
        first = self._outside[0] if self._outside else None
        if first is not None and first.keys() == tips.keys() and all(math.dist(tips[c], first[c]) <= self.s.outside_px * self._k[c] for c in tips):
            self._outside[1] += 1
        else:
            self._outside = [tips, 1]
        return self._outside[1] >= self.s.outside_looks

    def _small_outside(self, t, frames, prepared, hp, result, seen, changed):
        """A small change on a still board that every camera that sees it puts beside the board, each at another place: a dart that
        sticks in the surround, outside the plane of the board. None: it is not one (or it did not stay in place, so it goes the
        usual way). []: look again. Else the event of the miss, counted when it stayed in place for `outside_looks` looks (see
        `_outside_dart`) and something appeared in two cameras (a dart pulled out of the surround is no new miss)."""
        if self._beside(result) < result["cams"] or self.count >= self.s.max_darts:
            self._outside_tries = 0
            return None
        appeared = sum(1 for c in seen if detector.appeared(self.model.masks[c], self.ref[c], self.empty_hp[c], hp[c],
                                                            ref_hp=detector.highpass(self.ref[c], self._k[c]), k=self._k[c]) >= 0.5)
        if appeared < 2:
            self._outside_tries = 0
            return None
        if self._outside_dart(result):
            self._outside_tries = 0
            return self._miss(t, frames, prepared, {"cams": result["cams"], "agree": result["agree"]},
                              {**result, "outside": True, "changed": changed, "why": "beside the board"})
        self._outside_tries += 1
        if self._outside_tries > self.s.outside_looks + 1:     # it does not stay in place: not a dart that sticks
            self._outside_tries = 0
            return None
        self._handled = False
        self._retry_at = t + 0.3
        return []

    def _outside_or_blocked(self, t, frames, prepared, result, info):
        """A change that looks like a hand or an arm: the board is blocked, unless it is a dart beside the board (`_outside_dart`). That one
        is counted as a miss and marked as uncertain. It has no place on the board, so nothing checks it against the pictures; it goes
        with the takeout, when the board looks empty again."""
        if not self._outside_dart(result):
            return self._blocked_board(t, frames, prepared, info)
        return self._miss(t, frames, prepared, {"cams": result["cams"], "agree": result["agree"]},
                          {**result, "outside": True, **info, "why": "beside the board"})

    def _miss(self, t, frames, prepared, detection, info):
        """Counts a dart that sticks beside the board as a miss, marked as uncertain; the picture is the new reference."""
        self._outside, self._blocked, self._unclear, self._big = None, 0, 0, None
        throw = {"segment": {"name": "M20", "number": 20, "bed": "Outside", "multiplier": 0}, "coords": dict(BOUNCE_COORDS),
                 "detection": {"uncertain": True, "outside": True, **detection}}
        self.count += 1
        self.throws.append(throw)
        self.sup0.append(None)
        before, self.ref, self.ref_raw = self.ref_raw, prepared, frames
        self._handled = True
        self.status = "takeout" if self.count >= 3 else "ready"
        return [Event("dart", t, self.count, throw=throw, info=info, before=before, after=frames)]

    def _surround_moved(self, hp):
        """Whether a big change is the surround that moved (a dart that sticks in it shakes it), not a hand or an arm: outside the board
        a camera sees a change as big as a hand, it is gone in all but one camera when either picture may move by `surround_shift_px` (the
        camera that sees the dart itself keeps it), and no camera sees a hand on the board. The board does not move with the surround,
        and the light of the surround on it is no change in the high-pass pictures."""
        ref_hp = {c: detector.highpass(p, self._k[c]) for c, p in self.ref.items()}
        if any(detector.changed_area(self.model.faces[c], ref_hp[c], hp[c], k=self._k[c]) > self._area(c, self.s.max_area) for c in hp):
            return False
        if not any(detector.changed_area(self._surround[c], ref_hp[c], hp[c], k=self._k[c]) > self._area(c, self.s.max_area) for c in hp):
            return False
        # quiet in both directions: an edge that only moved is gone either way, a plain sleeve in front of the surround is not (beside
        # it the old picture holds a pixel as bright as the sleeve, but the sleeve holds nothing like the old picture)
        shift = {c: detector.px(self.s.surround_shift_px, self._k[c]) for c in hp}
        quiet = sum(1 for c in hp if detector.empty_change(self._surround[c], ref_hp[c], hp[c], shift[c], k=self._k[c]) < self._area(c, self.s.empty_area)
                    and detector.empty_change(self._surround[c], hp[c], ref_hp[c], shift[c], k=self._k[c]) < self._area(c, self.s.empty_area))
        return quiet >= max(1, len(hp) - 1)

    def _surround_miss(self, t, frames, prepared, changed):
        """The surround moved: the dart that sticks in it is a miss, and the picture is the new reference at once. A dart that landed
        on the board in the same look is counted by `_recount` a moment later (the board alone is compared with the empty one)."""
        info = {"changed": changed, "outside": True, "surround": True, "why": "the surround moved"}
        if self.count >= self.s.max_darts:
            self.ref, self.ref_raw = prepared, frames
            self._big, self._blocked = None, 0
            events = [Event("unclear", t, self.count, info={**info, "accepted": True}, after=frames)]
        else:
            events = self._miss(t, frames, prepared, {"surround": True}, info)
        self._handled = False                               # look again soon: `_recount` needs its looks
        self._retry_at = t + 0.3
        return events

    def _blocked_board(self, t, frames, prepared, info):
        """Something is in the way (a hand, an arm): wait and look again, `ref` stays. After `patience` looks the picture is taken as
        it is, so a lasting change (a lamp, a moved camera) does not block the board for good."""
        self._blocked += 1
        self._block_hit = True
        if self._block is None:
            self._block = {"t0": t, "looks": 0, "info": info, "frames": frames, "ref": self.ref_raw, "accepted": False, "trace": []}
        self._block["looks"] += 1
        self._block["trace"].append((t - self._block["t0"], {c: int(a) for c, a in info.get("changed", {}).items()}))
        self.status = "blocked"
        self._handled = False
        self._retry_at = t + 0.3
        if self._blocked >= self.s.patience:
            self._blocked = 0
            self.ref, self.ref_raw = prepared, frames
            self._handled = False                       # look again soon: a dart that landed during the block is counted late (`_recount`)
            self._retry_at = t + 0.3
            self._block["accepted"] = True
            logged = self._end_block(t)
            return logged + [Event("unclear", t, self.count, info={**info, "accepted": True, "why": "blocked for a long time"}, before=None, after=frames)]
        return []

    def _drop_unsupported(self, t, frames, prepared):
        """Counted darts that are not on the board any more (a phantom, a dart that fell out or was pulled): checked against the empty
        board in every camera. Returns the events of the darts that went."""
        if not self.count:
            return []
        hp = {c: detector.highpass(p, self._k[c]) for c, p in prepared.items()}
        keep, keep_sup, events = [], [], []
        for th, sup in zip(self.throws, self.sup0):
            if _not_on_board(th):                           # a dart that never stuck or sticks beside the board is not on it to be checked
                keep.append(th)
                keep_sup.append(sup)
                continue
            x, y = th["coords"]["x"] * 170.0, th["coords"]["y"] * 170.0
            votes = sum(1 for c in self.model.cams
                        if detector.support(self._shape(c), self.model, c, x, y, self.empty_hp[c], hp[c]) >= self.s.support)
            if votes >= min(2, len(self.model.cams)):
                keep.append(th)
                keep_sup.append(sup)
            else:
                events.append(th)
        if not events:
            return []
        if not any(not _not_on_board(th) for th in keep):     # the last dart on the board went: a miss counted only by its guessed
            guessed = [i for i, th in enumerate(keep) if _guessed_miss(th)]   # place goes with it (the darts were pulled)
            events += [keep[i] for i in guessed]
            keep_sup = [sup for i, sup in enumerate(keep_sup) if i not in guessed]
            keep = [th for i, th in enumerate(keep) if i not in guessed]
        self.throws, self.sup0 = keep, keep_sup
        self.count = len(keep)
        self.ref, self.ref_raw = prepared, frames           # the picture as it is now: the missing darts are no new change
        self._handled = True
        self.status = "takeout" if self.count >= 3 else "ready"
        if self.count == 0:
            self.empty, self.empty_hp = prepared, hp
            self.status = "ready"
            return [Event("takeout", t, 0, info={"darts_removed": len(events)}, after=frames)]
        return [Event("removed", t, self.count, info={"field": th["segment"]["name"], "left": self.count, "why": "no longer on the board"}, after=frames)
                for th in events]

    def _recount(self, t, frames, prepared, hp):
        """Counts a dart the picture shows and the count missed. The count drifts when a change was explained away (a dart taken for a
        push, a change accepted after three tries, a dart seen by one camera only): the picture against the empty board then holds
        a dart that no counted one accounts for. It is counted when two cameras put it at the same place, it stands out against the
        empty board in two cameras and the same spot shows it in `recount_looks` settled looks in a row."""
        if not self.s.recount or self.empty_hp is None or self.count >= self.s.max_darts:
            self._missing = None
            return []
        masks = {}
        for c in self.model.cams:
            left, up, down = (v * self._k[c] for v in self.s.recount_window_px)
            h, w = self._shape(c)
            m = self.model.faces[c].copy()                  # the board only: a tip is always on it, and the surround may have moved
            for th in self.throws:
                px, py = self.model.to_pixel(c, th["coords"]["x"] * 170.0, th["coords"]["y"] * 170.0)
                m[max(0, int(py - up)):min(h, int(py + down)), max(0, int(px - left)):min(w, int(px + left))] = 0
            masks[c] = m
        result = detector.locate(self.model, self.empty_hp, hp, min_cams=self.s.min_cams, masks=masks)
        if result is None or result["field"] == "0" or result["agree"] < 2:
            self._missing = None
            return []
        votes = sum(1 for c in self.model.cams
                    if detector.support(self._shape(c), self.model, c, result["x"], result["y"], self.empty_hp[c], hp[c]) >= self.s.support)
        if votes < min(2, len(self.model.cams)):
            self._missing = None
            return []
        if self._missing and ((self._missing[0] - result["x"]) ** 2 + (self._missing[1] - result["y"]) ** 2) ** 0.5 <= self.s.same_spot_mm:
            self._missing[2] += 1
        else:
            self._missing = [result["x"], result["y"], 1]
        if self._missing[2] < self.s.recount_looks:
            self._handled = False                       # look once more a moment later
            self._retry_at = t + self.s.retry_s
            return []
        self._missing = None
        throw = detector.to_throw(result)
        throw["detection"] = {**self._quality(result), "recounted": True, "uncertain": True}     # late and not seen landing
        self.count += 1
        self.throws.append(throw)
        self.sup0.append(self._support_of(result["x"], result["y"], hp))
        self.status = "takeout" if self.count >= 3 else "ready"
        return [Event("dart", t, self.count, throw=throw, info={**result, "recounted": True}, after=frames)]

    def _unclear_change(self, t, frames, prepared, info):
        """A change nobody can explain (a hand, a bounce, a lost dart). Look again a moment later; after three times the picture
        is taken as it is (the count stays) so the same change is not reported again and again. A dart in the surround that only one
        camera sees is counted as a miss instead (see `_one_camera_miss`)."""
        one = self._one_camera_miss(t, frames, prepared)
        if one is not None:
            return one
        self._unclear += 1
        before = self.ref_raw
        if self._unclear >= 3:
            self._unclear = 0
            self.ref, self.ref_raw = prepared, frames
            self._handled = True
            info = {**info, "accepted": True}
        else:
            self._handled = False
            self._retry_at = t + self.s.retry_s
        return [Event("unclear", t, self.count, info=info, before=before, after=frames)]

    def add_bouncer(self):
        """A dart bounced off the board (reported by the player): a miss takes its place in the turn, so the next dart that sticks is the next
        one. It is no dart on the board: nothing checks it against the pictures, and an empty board is no takeout of it."""
        if self.count >= self.s.max_darts:
            return None
        throw = {"segment": {"name": "M20", "number": 20, "bed": "Outside", "multiplier": 0}, "coords": dict(BOUNCE_COORDS),
                 "detection": {"uncertain": False, "bounce": True, "bundle": None}}
        self.count += 1
        self.throws.append(throw)
        self.sup0.append(None)
        self.status = "takeout" if self.count >= 3 else "ready"
        return throw

    def _face_quiet(self, hp):
        """The board face looks like the empty one in every camera, also when pulling the darts moved the board a little."""
        return all(detector.empty_change(self.model.faces[c], self.empty_hp[c], hp[c], detector.px(self.s.empty_shift_px, self._k[c]), k=self._k[c])
                   < self._area(c, self.s.empty_area) for c in hp)

    def _face_empty(self, hp):
        """The darts were taken out: the face is quiet again after a counted dart had changed it. A dart in the number ring may not
        show on the face at all, and a dart beside the board or a bounce never does: a turn of such darts alone is taken out only after
        a hand was in the picture (see `_pulled`), so two misses that fell to the floor are no takeout."""
        if not any(not _not_on_board(th) for th in self.throws):
            return self._pulled() and self._face_quiet(hp)
        if not self._face_seen:
            return False
        return self._face_quiet(hp)

    def _pulled(self):
        """Something moved in the picture for at least `pull_motion_s` within the last `pull_window_s`: a hand pulling darts, not a
        dart that flew past (a throw moves the picture for one call or two)."""
        if not self._moving_log or self._last_t is None:
            return False
        recent = [d for ts, d in self._moving_log if ts >= self._last_t - self.s.pull_window_s]
        return sum(recent) >= self.s.pull_motion_s

    def _surround_empty(self, hp):
        """No dart sticks in the surround any more: in all but one camera it looks like the empty one. The shining rim is left out
        (light and a small move turn it into a long thin change, and a surround is seldom fixed), and a pixel may differ in
        proportion to how sharp the picture is there (see `detector.edge_change`); a dart in the surround stands out beside the rim."""
        if self._band[0] is not self.empty_hp:              # made once per empty board
            self._band = (self.empty_hp, {c: detector.edge_band(h, self.s.surround_edge, self.s.surround_band_px, self._k[c])
                                          for c, h in self.empty_hp.items()})
        band = self._band[1]
        quiet = sum(1 for c in hp if detector.edge_change(self._surround[c], self.empty_hp[c], hp[c], self.s.surround_tolerance,
                                                          band[c], k=self._k[c]) < self._area(c, self.s.empty_area))
        return quiet >= max(1, len(hp) - 1)

    def _is_empty(self, gone):
        """The board looks like the empty one: all but at most one camera see no difference (one camera may see a reflection or a
        shadow)."""
        quiet = sum(1 for c, a in gone.items() if a < self._area(c, self.s.min_area))
        return quiet >= max(1, len(gone) - 1)

    def _takeout(self, t, frames, prepared):
        n = self.count
        self._face_seen = False
        self._forget(self.throws)
        self.count, self.throws, self.sup0, self._missing, self._outside = 0, [], [], None, None
        self.ref, self.ref_raw, self.empty = prepared, frames, prepared
        self.empty_hp = {c: detector.highpass(p, self._k[c]) for c, p in prepared.items()}
        self._handled = True
        self.status = "ready"
        return [Event("takeout", t, 0, info={"darts_removed": n}, after=frames)]
