"""The automatic fit of the board model on the picture of the empty board.

Start: the model in use (one homography per camera, the ring radii). It is moved until the projected rings and wires lie on the
wires of the picture: coarse to fine over three blur sizes, a pattern search on the four reference points of every camera (pixels)
and on the ring radii (mm). Ported from `data/detection/calib_auto.py`, which agreed with 51 wire crossings clicked by hand.
The pixel values (blur, steps, shifts) are those of a picture 800 pixels wide and grow with a wider one.

The fit follows the wires as thin lines, not the edges of the picture: next to a wire the strongest edge is often the dark band on its
inner side or, at the outer double ring, the black number ring, which put the inner wires of the treble and double ring about 1.5 mm
too far in. Under the board light the wires are brighter than the board next to them, in a dim picture darker; which one a camera
shows is told where the model lies on them.

A calibration belongs to the size of a camera's pictures. Every one that is saved is also kept in `calib_store.json` next to the
model, per camera and size, so switching a camera back to a size it had brings its calibration back (`adapt`).
"""
import json
import math
import shutil
from pathlib import Path

import cv2
import numpy as np

from breakfast.detection.geometry import ANGLES, BASE_WIDTH, RING_R, R_OUT, BoardModel, board_pt

FITTED = (162.0, 107.0, 99.0)                  # radii that are fitted; 170 stays the reference
SCALES = ((4.0, 3.0, 0.4), (2.5, 1.5, 0.15), (1.5, 0.8, 0.05))       # blur of the edge map, start step px, end step px
START_SIZES = (0.9, 0.94, 0.97, 1.0, 1.03, 1.06, 1.1)      # sizes of the whole model tried first (a model a tenth too small fits a ring next to the right one)
START_SHIFTS = (-16, -8, 0, 8, 16)                       # and shifts in x and y (pixels)
STARTS_KEPT = 6                                          # the best of these are moved by the search
STORE_NAME = "calib_store.json"


def _scale(img):
    """How much wider the picture is than one of 800 pixels."""
    return img.shape[1] / BASE_WIDTH


def wire_map(gray, sigma, k=1.0, bright=True):
    """How much every pixel lies on a thin line, a wire: the curvature of the brightness across the line (the eigenvalue of the
    Hessian), bright lines on a darker board or, with `bright` false, dark lines on a lighter one; blurred by `sigma`."""
    g = cv2.GaussianBlur(gray.astype(np.float32), (0, 0), 1.0 * k)
    xx = cv2.Sobel(g, cv2.CV_32F, 2, 0, ksize=3)
    yy = cv2.Sobel(g, cv2.CV_32F, 0, 2, ksize=3)
    xy = cv2.Sobel(g, cv2.CV_32F, 1, 1, ksize=3)
    d = np.sqrt(0.25 * (xx - yy) ** 2 + xy ** 2)
    line = np.maximum(d - 0.5 * (xx + yy), 0) if bright else np.maximum(0.5 * (xx + yy) + d, 0)
    line = np.minimum(line, np.percentile(line, 99))
    return cv2.GaussianBlur(line, (0, 0), sigma)


def wires_bright(gray, Hm, radii, k=1.0):
    """Whether the wires of a camera's picture are brighter than the board next to them (under the board light) or darker: the kind
    of line that stands out more along the rings and wires of the model, against its mean over the picture."""
    def contrast(bright):
        m = wire_map(gray, SCALES[-1][0] * k, k, bright)
        return score(m, Hm, radii) / (float(m.mean()) + 1e-9)
    return contrast(True) >= contrast(False)


def curve_points(radii):
    """Board points (mm) on all rings and wires, one array of (x, y)."""
    pts = []
    for r in RING_R:
        rr = radii.get(r, r)
        a = np.radians(np.linspace(0, 360, 360, endpoint=False))
        pts.append(np.stack([rr * np.sin(a), rr * np.cos(a)], 1))
    for k in range(20):
        a = math.radians(9 + 18 * k)
        r = np.linspace(radii.get(99.0, 99.0) * 0.2, radii.get(170.0, 170.0), 60)
        pts.append(np.stack([r * math.sin(a), r * math.cos(a)], 1))
    return np.concatenate(pts)


def homography_from(ref_px):
    """Board to pixel from the four reference points (the wires on the outer double ring) in pixels."""
    dst = np.float32([board_pt(R_OUT, a) for a in ANGLES])
    return cv2.getPerspectiveTransform(dst, np.float32(ref_px).reshape(4, 2))


def project(Hm, pts):
    v = np.c_[pts, np.ones(len(pts))] @ Hm.T
    return (v[:, :2] / v[:, 2:3]).astype(np.float32)


def score(emap, Hm, radii):
    p = project(Hm, curve_points(radii))
    h, w = emap.shape
    ok = (p[:, 0] > 1) & (p[:, 0] < w - 2) & (p[:, 1] > 1) & (p[:, 1] < h - 2)
    if ok.sum() < len(p) * 0.9:
        return -1e9
    v = cv2.remap(emap, p[:, 0:1].reshape(-1, 1), p[:, 1:2].reshape(-1, 1), cv2.INTER_LINEAR)
    return float(v.mean())


def _within(t, anchor, limit):
    return limit is None or float(np.abs(t - anchor).max()) <= limit


def _search_h(gray, ref, radii, scales, anchor=None, limit=None, k=1.0, bright=True):
    ref = ref.copy()
    for sigma, step0, step1 in scales:
        emap = wire_map(gray, sigma * k, k, bright)
        step = step0 * k
        while step >= step1 * k:
            improved = False
            for i in range(4):
                for j in range(2):
                    best = score(emap, homography_from(ref), radii)
                    for d in (step, -step):
                        t = ref.copy(); t[i, j] += d
                        if not _within(t, anchor, limit):
                            continue
                        sc = score(emap, homography_from(t), radii)
                        if sc > best + 1e-6:
                            best, ref, improved = sc, t, True
            if not improved:
                step /= 2
    return ref, score(emap, homography_from(ref), radii)


def fit(frames, ref0, radii0, progress=None, limit=None, fixed_radii=False):
    """frames: camera -> BGR picture of the empty board; ref0: camera -> 4 reference points (pixels). Returns the reference points
    and the radii after the fit. `progress(fraction, text)` is called as it goes (the first part, the search of several starts per
    camera, counts for 60 %, the three fine scales for the rest). `limit`: how far (pixels of a picture 800 pixels wide) a reference
    point may go from its start. `fixed_radii`: the radii stay as given (one camera calibrated alone)."""
    report = progress or (lambda fraction, text: None)
    ref = {c: np.array(ref0[c], float).reshape(4, 2) for c in ref0}
    ks = {c: _scale(frames[c]) for c in ref}
    lim = {c: None if limit is None else limit * ks[c] for c in ref}
    radii = dict(radii0)
    anchor = {c: ref[c].copy() for c in ref}
    grays = {c: cv2.cvtColor(frames[c], cv2.COLOR_BGR2GRAY) for c in ref}
    bright = {c: True for c in ref}
    total = len(ref) * STARTS_KEPT
    done = 0

    def first_search(c, counted):
        """The best of several starts of camera c, so a start a few wires away or a ring next to the right one does not win."""
        nonlocal done
        k = ks[c]
        center = project(homography_from(anchor[c]), np.array([[0.0, 0.0]]))[0]
        coarse = wire_map(grays[c], SCALES[0][0] * k, k, bright[c])
        starts = []
        for size in START_SIZES:
            for dx in START_SHIFTS:
                for dy in START_SHIFTS:
                    start = center + (anchor[c] - center) * size + [dx * k, dy * k]
                    if _within(start, anchor[c], lim[c]):
                        starts.append((score(coarse, homography_from(start), radii), start))
        starts.sort(key=lambda s: -s[0])
        results = []
        for _, start in starts[:STARTS_KEPT]:
            if counted:
                report(0.6 * done / total, f"camera {c + 1}: first search {done % STARTS_KEPT + 1} of {STARTS_KEPT}")
                done += 1
            results.append(_search_h(grays[c], start, radii, SCALES[:2], anchor[c], lim[c], k, bright[c]))
        if counted:
            done += STARTS_KEPT - len(results)
        if results:
            ref[c] = max(results, key=lambda r: r[1])[0]

    for c in ref:                                                   # bright wires first; whether they are dark is only told well
        first_search(c, True)                                       # where the model lies on them, so the search runs once more then
        if not wires_bright(grays[c], homography_from(ref[c]), radii, ks[c]):
            bright[c] = False
            first_search(c, False)
    for k, (sigma, step0, step1) in enumerate(SCALES):
        report(0.6 + 0.4 * k / len(SCALES), f"fine adjustment {k + 1} of {len(SCALES)}")
        emaps = {c: wire_map(grays[c], sigma * ks[c], ks[c], bright[c]) for c in ref}
        step = step0
        while step >= step1:
            improved = False
            for c in ref:
                for i in range(4):
                    for j in range(2):
                        best = score(emaps[c], homography_from(ref[c]), radii)
                        for d in (step * ks[c], -step * ks[c]):
                            t = ref[c].copy(); t[i, j] += d
                            if not _within(t, anchor[c], lim[c]):
                                continue
                            s = score(emaps[c], homography_from(t), radii)
                            if s > best + 1e-6:
                                best, ref[c], improved = s, t, True
            for r in () if fixed_radii else FITTED:                 # radii are shared: the sum over the cameras decides
                cur = sum(score(emaps[c], homography_from(ref[c]), radii) for c in ref)
                for d in (step / 3, -step / 3):
                    t = dict(radii); t[r] = radii[r] + d
                    s = sum(score(emaps[c], homography_from(ref[c]), t) for c in ref)
                    if s > cur + 1e-6:
                        cur, radii, improved = s, t, True
            if not improved:
                step /= 2
    return ref, radii


def reference_points(model):
    """The four reference points of every camera in pixels, from the model in use."""
    return {c: [model.to_pixel(c, *board_pt(R_OUT, a)) for a in ANGLES] for c in model.cams}


RING_IDS = (162.0, 107.0, 99.0)             # fitted radii; the outer double ring (170) stays the reference
POINT_RINGS = (170.0, 162.0, 107.0, 99.0)
EXTRA_ANGLES = (45, 135, 225, 315)          # wires 18|4, 15|2, 7|16, 9|12: the points of "eight wires" in between


def targets():
    """The 33 points per camera: the center and the crossings of the eight sector wires 20|1, 18|4, 6|10, 15|2, 3|19, 7|16, 11|14 and
    9|12 with the four outer rings. The points on the four wires in between are `extra`: the fit takes them only once they were moved."""
    out = [{"id": "center", "r": 0.0, "a": 0, "extra": False}]
    for r in POINT_RINGS:
        for a in sorted(ANGLES + EXTRA_ANGLES):
            out.append({"id": f"{r:g}@{a}", "r": r, "a": a, "extra": a in EXTRA_ANGLES})
    return out


def model_points(model):
    """Where a model puts the 33 points in every camera's picture: {camera: {id: [x, y]}} in pixels."""
    pts = {}
    for c in model.cams:
        pts[c] = {}
        for t in targets():
            x, y = model.to_pixel(c, *board_pt(model.radii.get(t["r"], t["r"]), t["a"])) if t["id"] != "center" else model.to_pixel(c, 0.0, 0.0)
            pts[c][t["id"]] = [round(float(x), 2), round(float(y), 2)]
    return pts


def _project(Hm, r, deg):
    v = Hm @ np.array([r * math.sin(math.radians(deg)), r * math.cos(math.radians(deg)), 1.0])
    return v[:2] / v[2]


def fit_points(points, model, edited=None):
    """The board model that fits the clicked points best: one homography per camera and one effective radius per ring (shared by all
    cameras), least squares on the pixel error (Levenberg-Marquardt), started from `model`. `points`: {camera: {id: [x, y]}}.
    `edited`: {camera as text: [ids moved by hand]}; with it an extra point counts only once it was moved (where the model put it, it
    would only hold the fit to the model it came from). Returns (new model, report with rms and max error per camera, the radii and
    warnings about unusual radii)."""
    tg = {t["id"]: t for t in targets()}
    cams = list(model.cams)

    def counts(c, i):
        return i in tg and (edited is None or not tg[i]["extra"] or i in edited.get(str(c), ()))
    data = {c: [(tg[i]["r"], tg[i]["a"], xy) for i, xy in points[c].items() if xy and counts(c, i)] for c in cams}
    H0 = {c: model.H[c] / model.H[c][2, 2] for c in cams}

    def unpack(x):
        H = {c: np.append(x[8 * k:8 * k + 8], 1.0).reshape(3, 3) for k, c in enumerate(cams)}
        radii = dict(zip(RING_IDS, x[8 * len(cams):8 * len(cams) + len(RING_IDS)]))
        radii[170.0] = 170.0
        return H, radii

    def residual(x):
        H, radii = unpack(x)
        out = []
        for c in cams:
            for r, a, xy in data[c]:
                out.extend(_project(H[c], radii.get(r, r), a) - np.array(xy))
        return np.array(out)

    x = np.concatenate([np.concatenate([H0[c].flatten()[:8] for c in cams]), [model.radii.get(r, r) for r in RING_IDS]])
    lam = 1e-2
    cost = float(residual(x) @ residual(x))
    for _ in range(80):
        r0 = residual(x)
        J = np.empty((len(r0), len(x)))
        for j in range(len(x)):
            d = np.zeros(len(x)); d[j] = 1e-6 * max(1.0, abs(x[j]))
            J[:, j] = (residual(x + d) - r0) / d[j]
        A = J.T @ J
        step = np.linalg.solve(A + lam * np.diag(np.diag(A) + 1e-9), -J.T @ r0)
        c2 = float(residual(x + step) @ residual(x + step))
        if c2 < cost:
            x, cost, lam = x + step, c2, lam * 0.5
            if np.max(np.abs(step)) < 1e-9:
                break
        else:
            lam *= 4
    H, radii = unpack(x)
    report = {"radii_mm": {f"{r:g}": round(float(v), 2) for r, v in sorted(radii.items())}, "rms_px": {}, "max_px": {}}
    for c in cams:
        e = [float(np.linalg.norm(_project(H[c], radii.get(r, r), a) - np.array(xy))) for r, a, xy in data[c]]
        report["rms_px"][str(c)] = round(float(np.sqrt(np.mean(np.square(e)))), 2) if e else None
        report["max_px"][str(c)] = round(max(e), 2) if e else None
    report["unusual"] = [{"ring": r, "delta_mm": round(float(radii[r] - r), 1)} for r in RING_IDS if abs(radii[r] - r) > 6.0]
    return BoardModel(H, radii, model.sizes, model.plane_height), report


def calibrate(model, frames, progress=None, limit=None, fixed_radii=False):
    """Fit the model on the empty-board pictures, starting from `model` (see `fit`). Returns (new model, report).
    `limit`: how far (pixels of a picture 800 pixels wide) a reference point may go from where the model has it."""
    ref0 = reference_points(model)
    ref, radii = fit(frames, ref0, model.radii, progress, limit, fixed_radii)
    moves = {c: float(np.max(np.linalg.norm(np.array(ref[c]) - np.array(ref0[c]), axis=1))) for c in ref}
    scores = {}
    for c in ref:
        k = _scale(frames[c])
        gray = cv2.cvtColor(frames[c], cv2.COLOR_BGR2GRAY)
        emap = wire_map(gray, 2.5 * k, k, wires_bright(gray, homography_from(ref[c]), radii, k))
        scores[c] = (score(emap, model.H[c], model.radii), score(emap, homography_from(ref[c]), radii))
    report = {"moved_px": {str(c): round(v, 2) for c, v in moves.items()},
              "score_before_after": {str(c): [round(a, 2), round(b, 2)] for c, (a, b) in scores.items()},
              "radii": {str(r): round(v, 2) for r, v in radii.items()}}
    new = BoardModel({c: homography_from(ref[c]) for c in ref}, radii, model.sizes, model.plane_height)
    return new, report


def revert(path):
    """Take the model that `save` kept as `.prev.json` back. Returns the model, or None if there is none."""
    path = Path(path)
    prev = path.with_suffix(".prev.json")
    if not prev.exists():
        return None
    shutil.copy2(prev, path)
    return BoardModel.from_file(path)


def save(model, path, report=None, points=None, edited=None):
    """Write the model; the file it replaces is kept next to it as `.prev`. Every camera's calibration is also kept in the store
    under the size of its pictures, with the points of the adjustment page when they are given (camera -> {id: [x, y]})."""
    path = Path(path)
    if path.exists():
        shutil.copy2(path, path.with_suffix(".prev.json"))
    path.write_text(json.dumps(model.to_json(report=report), indent=1))
    remember(path, model, points, edited)


def save_plane_height(path, height):
    """Write a new plane height into the saved model, nothing else: the calibration and its `.prev` stay as they are."""
    path = Path(path)
    m = json.loads(path.read_text())
    m["plane_height"] = float(height)
    path.write_text(json.dumps(m, indent=1))


# ---------------------------------------------------------------------- calibrations per camera and size

def size_key(size):
    return f"{int(size[0])}x{int(size[1])}"


def store_path(model_path):
    return Path(model_path).with_name(STORE_NAME)


def load_store(model_path):
    """{camera: {size key: {H, points, edited}}} of the calibrations kept so far ({} without any)."""
    try:
        data = json.loads(store_path(model_path).read_text())
        return {int(c): v for c, v in data.get("cams", {}).items()}
    except (OSError, ValueError, AttributeError):
        return {}


def remember(model_path, model, points=None, edited=None):
    """Keep every camera's calibration of `model` in the store, under the size of its pictures."""
    store = load_store(model_path)
    for c in model.cams:
        entry = {"H": model.H[c].tolist()}
        if points and c in points:
            entry["points"] = points[c]
            entry["edited"] = list((edited or {}).get(str(c), []))
        store.setdefault(c, {})[size_key(model.sizes[c])] = entry
    try:
        store_path(model_path).write_text(json.dumps({"cams": {str(c): v for c, v in sorted(store.items())}}, indent=1))
    except OSError:
        pass


def same_matrix(a, b):
    a, b = np.asarray(a, float), np.asarray(b, float)
    return bool(np.allclose(a / a[2, 2], b / b[2, 2], rtol=1e-6, atol=1e-6))


def adapt(model, sizes, store):
    """The model for pictures of `sizes` (camera -> (width, height)): a camera whose size differs from the model's takes the
    calibration the store keeps for that size; without one its model is the old one scaled to the new size (a start for auto calibrate
    and fine adjustment, not good enough to count darts with). Returns (model, cameras without a calibration for their size)."""
    H, out_sizes, missing = {}, {}, []
    for c in model.cams:
        size = tuple(sizes.get(c, model.sizes[c]))
        out_sizes[c] = size
        if size == model.sizes[c]:
            H[c] = model.H[c]
            continue
        kept = store.get(c, {}).get(size_key(size))
        if kept:
            H[c] = np.array(kept["H"], float)
            continue
        w0, h0 = model.sizes[c]
        H[c] = np.diag([size[0] / w0, size[1] / h0, 1.0]) @ model.H[c]
        missing.append(c)
    return BoardModel(H, model.radii, out_sizes, model.plane_height), missing


def kept_points(store, model):
    """camera -> (points, edited) of the cameras whose calibration in the store is the one `model` has and comes with its points."""
    out = {}
    for c in model.cams:
        kept = store.get(c, {}).get(size_key(model.sizes[c]))
        if kept and kept.get("points") and same_matrix(kept["H"], model.H[c]):
            out[c] = (kept["points"], kept.get("edited", []))
    return out
