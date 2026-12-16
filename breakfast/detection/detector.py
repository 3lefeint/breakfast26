"""Locate one new dart from the pictures before and after it landed.

Per camera: the difference image of before and after, the biggest changed blob is the dart, the lower end of its shaft is the
tip (see `find_tip`, `_edge_of_point`; `_extend` follows the point beyond it, used where the other cameras agree), and the board model maps that pixel to a point on the board. The points of the cameras are fused by their median (the field and the
position are the median's); the fusion weighted by the uncertainty of every pixel only gives the `sigma`, because on the reviewed
throws it was wrong more often than the median. Ported from the evaluation tools in `data/detection/detect.py`, which measured it against the
hand reviews of the throws.

The pixel values below were tuned on pictures 800 pixels wide. Every function takes `k`, how much wider the picture is
(`BoardModel.scale`): lengths grow with `k`, areas with `k` squared, so a sharper camera sees the same dart the same way. At `k` = 1
nothing changes.
"""
import functools
import logging
import math
import statistics

import cv2
import numpy as np

from breakfast.dartboard import SEGMENT_ORDER
from breakfast.detection.geometry import R_OUT

log = logging.getLogger("breakfast.detection")

THRESHOLD = 10              # gray-level difference that counts as changed
CLOSE = (5, 25)             # closing kernel (width, height) that joins the parts of one dart
MIN_AREA = 120              # smallest blob in pixels that is taken for a dart
OFF_MM = 190.0              # a camera point farther from the center than this is off the board
REJECT_D2 = 12.0            # squared Mahalanobis distance from the median above which a camera is ignored in the fusion
AGREE_MM = 25.0             # cameras whose points lie within this of the median agree on where the dart is
SIGMA_PX = 2.0              # assumed uncertainty of a tip pixel
AXIS_SPAN = 70              # rows above the lowest changed pixel that the line of the shaft is fitted to (barrel and tip)
AXIS_KEEP = 5.0             # pixels farther than this from the first fit are left out of the second
AXIS_NEAR = 3.0             # changed pixels within this of the line belong to the shaft
AXIS_GAP = 30.0             # the shaft ends where no changed pixel follows within this many pixels along the line
AXIS_MIN = 25               # fewer changed pixels than this give no line: the lowest point of the blob is the tip
EDGE_LEVEL = (10.0, 3.0)    # pixels above the shaft end whose strongest difference is the level of the point (see `_edge_of_point`)
EDGE_SHARE = 0.5            # the tip is where the difference along the shaft falls below this share of that level
EDGE_AHEAD = 6.0            # pixels below the shaft end that are searched for that
EDGE_MOVE = 2.0             # the tip moves at most this many pixels along the shaft from the shaft end
EDGE_STEP = 0.25            # sampling step along the shaft in pixels
EXCLUDE_PX = 12             # a blob that reaches within this many pixels of an excluded point is left out (see `explain_tip`)
EXT_MAX = 35.0              # the tip is moved at most this many pixels along the shaft beyond the shaft end (see `_extend`)
EXT_GAP = 10.0              # a piece of the point starts at most this many pixels beyond the current end
EXT_WIDTH = 8.0             # changed pixels farther than this from the line are no part of the point
EXT_NEAR = 3.0              # the middle of a piece lies at most this many pixels from the current line
EXT_AREA = 6                # smallest piece in pixels: a smaller one is a speck
EXT_RATIO = 2.0             # a piece this much longer than wide ...
EXT_ANGLE = 45.0            # ... and turned more than this many degrees from the line lies across it: a wire or the edge of a ring
EXT_ANCHOR = 10.0           # pixels of the dart up to this far above the tip carry the refitted line
EXT_MOVED = 0.4             # an extension shorter than this many pixels leaves the tip where it is


def odd(n):
    """The odd whole number nearest to `n` (at least 1): the size of a filter kernel."""
    n = max(1, int(round(n)))
    return n if n % 2 else n + 1


def px(value, k):
    """A length in pixels at the scale `k`, as a whole number (at least 1 for a value of at least 1)."""
    return max(1 if value >= 1 else 0, int(round(value * k)))


@functools.lru_cache(maxsize=16)
def _kernels(k):
    """(opening kernel, closing kernel) at the scale `k`: 3 x 3 and `CLOSE` at 1."""
    return np.ones((odd(3 * k), odd(3 * k)), np.uint8), np.ones((odd(CLOSE[1] * k), odd(CLOSE[0] * k)), np.uint8)


def _clean(bw, k):
    """Opening (specks go) and closing (the parts of one dart join) of a black and white picture."""
    opening, closing = _kernels(k)
    return cv2.morphologyEx(cv2.morphologyEx(bw, cv2.MORPH_OPEN, opening), cv2.MORPH_CLOSE, closing)


def prepare(frame, k=1.0):
    """The gray, blurred picture the differences are made of."""
    n = odd(5 * k)
    return cv2.GaussianBlur(cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY), (n, n), 0)


def highpass(prepared, k=1.0):
    """The picture without its slow brightness changes (daylight, a shadow far from the dart): what is left is edges and thin
    things like darts. Used to compare a picture with the empty board taken a long time ago."""
    g = prepared.astype(np.float32)
    return np.clip(g - cv2.GaussianBlur(g, (0, 0), 12 * k) + 128, 0, 255).astype(np.uint8)


def empty_change(mask, empty_hp, current_hp, shift=2, threshold=THRESHOLD, k=1.0):
    """Area in pixels of the biggest blob that differs from the empty board (both high-pass pictures, see `highpass`), when the board
    may have moved by up to `shift` pixels: pulling the darts moves it a little, and an edge that moved one pixel is no change. Each
    pixel is compared with the empty board around it; a dart is still a change."""
    # only the part of the picture the mask covers, with a margin wider than the closing: the closing takes the edge of the cut as
    # changed, and a blob that reaches a cut too close to the mask grows there
    x, y, w, h = cv2.boundingRect(mask)
    m = shift + odd(max(CLOSE) * k)
    x0, y0 = max(0, x - m), max(0, y - m)
    x1, y1 = min(mask.shape[1], x + w + m), min(mask.shape[0], y + h + m)
    mask, empty_hp, current_hp = mask[y0:y1, x0:x1], empty_hp[y0:y1, x0:x1], current_hp[y0:y1, x0:x1]
    h, w = current_hp.shape[:2]
    best = None
    for dy in range(-shift, shift + 1):
        for dx in range(-shift, shift + 1):
            moved = cv2.warpAffine(empty_hp, np.float32([[1, 0, dx], [0, 1, dy]]), (w, h), borderMode=cv2.BORDER_REPLICATE)
            d = cv2.absdiff(moved, current_hp)
            best = d if best is None else np.minimum(best, d)
    best = cv2.bitwise_and(best, best, mask=mask)
    _, bw = cv2.threshold(best, threshold, 255, cv2.THRESH_BINARY)
    bw = _clean(bw, k)
    n, _, stats, _ = cv2.connectedComponentsWithStats(bw, 8)
    return max((int(stats[q, cv2.CC_STAT_AREA]) for q in range(1, n)), default=0)


def edge_strength(hp):
    """How sharp the picture is at each pixel (gray levels per pixel): where an edge that moves by a fraction of a pixel, or flickers in
    the light, changes the picture the most."""
    g = hp.astype(np.float32)
    gx, gy = cv2.Sobel(g, cv2.CV_32F, 1, 0), cv2.Sobel(g, cv2.CV_32F, 0, 1)
    return np.sqrt(gx * gx + gy * gy) / 8.0


def edge_band(hp, strength, width, k=1.0):
    """The pixels within about `width` / 2 of a strong edge (sharper than `strength`, gray levels per pixel at 800 pixels) of a
    high-pass picture: the shining rim of the surround, which a little light or a small move turns into a long thin change. `width` is
    in pixels at 800 pixels too."""
    n = px(width, k)
    return cv2.dilate((edge_strength(hp) * k > strength).astype(np.uint8), np.ones((n, n), np.uint8))


def _sharpness(ref_hp, current_hp, k):
    """How sharp either picture is at each pixel (the reference one a little widened), in gray levels per pixel at the scale of 800
    pixels: an edge spreads over `k` times as many pixels in a wider picture, so its gray levels per pixel are `k` times smaller."""
    n = odd(3 * k)
    return np.maximum(cv2.dilate(edge_strength(ref_hp), np.ones((n, n), np.uint8)), edge_strength(current_hp)) * k


def edge_change(mask, ref_hp, current_hp, tolerance, band=None, threshold=THRESHOLD, k=1.0):
    """Area in pixels of the biggest blob that differs between two high-pass pictures when a pixel may differ by `tolerance` times
    how sharp the picture is there (a sharp edge that shifts a little is no change), leaving out `band` (see `edge_band`). A dart
    on a plain part of the picture is a change at the plain threshold."""
    d = cv2.absdiff(ref_hp, current_hp).astype(np.float32)
    sharp = _sharpness(ref_hp, current_hp, k)
    bw = ((d > threshold + tolerance * sharp) & (mask > 0)).astype(np.uint8) * 255
    if band is not None:
        bw[band > 0] = 0
    bw = _clean(bw, k)
    n, _, stats, _ = cv2.connectedComponentsWithStats(bw, 8)
    return max((int(stats[q, cv2.CC_STAT_AREA]) for q in range(1, n)), default=0)


def without_shine(ref_hp, current_hp, tolerance, threshold=THRESHOLD, k=1.0):
    """`current_hp` with every pixel that differs from `ref_hp` by less than `tolerance` times how sharp the picture is there (see
    `edge_change`) set back to `ref_hp`: the shine of a rim and a sharp edge that shifts a little are gone, a dart on a plain part stays."""
    d = cv2.absdiff(ref_hp, current_hp).astype(np.float32)
    sharp = _sharpness(ref_hp, current_hp, k)
    return np.where(d > threshold + tolerance * sharp, current_hp, ref_hp).astype(current_hp.dtype)


def level(mask, ref, current):
    """`current` with its brightness moved to that of `ref`: a camera whose exposure steps (a bright flight comes into the picture) turns
    the whole picture a few gray levels brighter or darker, and that is no change on the board. The step is the median difference inside
    `mask`, so a dart or an arm, which cover less than half of it, do not move it."""
    inside = mask > 0
    if not inside.any():
        return current
    step = int(round(float(np.median(current[inside].astype(np.int16) - ref[inside].astype(np.int16)))))
    if step == 0:
        return current
    return cv2.subtract(current, step) if step > 0 else cv2.add(current, -step)


def _shaft_end(xs, py, k=1.0):
    """The lower end of the shaft among the changed pixels of a blob and the line it lies on (x0, y0, vx, vy), or None if they give
    no line. A line is fitted to the lower
    part of the dart (twice, the second time without the pixels far from the first); the tip is the last changed pixel on that line
    going down from the body, and it lies on the line. A shadow or a speck next to the tip, which the closing joins to the blob, is
    off the line and does not move the tip."""
    least = AXIS_MIN * k * k
    if len(py) < least:
        return None
    low = py >= py.max() - AXIS_SPAN * k
    pts = np.stack([xs[low], py[low]], axis=1).astype(np.float32)
    if len(pts) < least:
        return None
    for _ in range(2):
        vx, vy, x0, y0 = (float(v) for v in cv2.fitLine(pts, cv2.DIST_HUBER, 0, 0.01, 0.01).ravel())
        if vy < 0:
            vx, vy = -vx, -vy
        kept = pts[np.abs((pts[:, 0] - x0) * vy - (pts[:, 1] - y0) * vx) <= AXIS_KEEP * k]
        if len(kept) < least:
            break
        pts = kept
    if vy < 0.5:                                            # nearly flat in the picture: no shaft that points down
        return None
    across = np.abs((xs - x0) * vy - (py - y0) * vx)
    along = np.sort(((xs - x0) * vx + (py - y0) * vy)[across <= AXIS_NEAR * k])
    if len(along) < 5:
        return None
    end = float(np.median(along))
    for a in along[along >= end]:
        if a - end > AXIS_GAP * k:
            break
        end = float(a)
    return (x0 + end * vx, y0 + end * vy), (x0, y0, vx, vy)


def _edge_of_point(before, after, tip, line, k=1.0):
    """The tip on the shaft line at the edge of the point: where the difference along the line falls to `EDGE_SHARE` of its level
    just above the shaft end (the strongest difference `EDGE_LEVEL` pixels above it, the most of three pixels across the line).
    The shaft end itself is where the blurred difference falls below `THRESHOLD`, which lies further down the stronger the point
    stands out, and so towards the camera. Moves the tip at most `EDGE_MOVE` pixels; keeps it when the point is too faint."""
    _, _, vx, vy = line
    far, near = EDGE_LEVEL[0] * k, EDGE_LEVEL[1] * k
    steps = np.arange(-far - 4, EDGE_AHEAD * k + 0.01, EDGE_STEP, dtype=np.float32)
    across = np.array([-1.0, 0.0, 1.0], np.float32)
    mx = (tip[0] + steps[:, None] * vx + across[None, :] * vy).astype(np.float32)
    my = (tip[1] + steps[:, None] * vy - across[None, :] * vx).astype(np.float32)
    diff = cv2.absdiff(before, after).astype(np.float32)
    prof = cv2.remap(diff, mx, my, cv2.INTER_LINEAR, borderMode=cv2.BORDER_REPLICATE).max(axis=1)
    above = (steps >= -far) & (steps <= -near)
    if not above.any():
        return tip
    cut = EDGE_SHARE * float(prof[above].max())
    if cut <= THRESHOLD / 2:
        return tip
    start = int(np.argmax(steps >= -near))
    below = np.nonzero(prof[start:] < cut)[0]
    if not len(below) or start + below[0] == 0:
        return tip
    i = start + int(below[0])
    a, b = float(prof[i - 1]), float(prof[i])
    s = float(steps[i - 1]) + EDGE_STEP * (a - cut) / max(1e-6, a - b)
    s = max(-EDGE_MOVE * k, min(EDGE_MOVE * k, s))
    return (tip[0] + s * vx, tip[1] + s * vy)


def _axis(pts):
    """(centre, unit vector of the long axis, length, width) of a set of pixels (x, y)."""
    c = pts.mean(0)
    cov = np.cov((pts - c).T) if len(pts) > 1 else np.eye(2)
    w, v = np.linalg.eigh(cov)
    return c, v[:, 1], math.sqrt(max(w[1], 1e-9)), math.sqrt(max(w[0], 1e-9))


def _extend(changed, blob, tip, line, k=1.0):
    """(tip, line) with the tip moved along the shaft to where the point enters the board, or None when nothing follows the tip.
    Where the point lies over a dark ring or ends at a wire its change fades, and the difference shows it only as small separate
    pieces on the line beyond the shaft end. A piece is taken when its middle lies on the current line (`EXT_NEAR`), it is no speck
    (`EXT_AREA`), it does not lie across the line (`EXT_RATIO`, `EXT_ANGLE`) and it starts within `EXT_GAP` of the current end; after
    each piece the line is fitted anew through the pieces and the dart just above the tip (`EXT_ANCHOR`), and the end is the far end
    of the piece on that line. At most `EXT_MAX` beyond the tip. `changed`: the changed pixels (before the opening), `blob`: the
    blob of the dart, `line`: (x0, y0, vx, vy) of the shaft."""
    _, _, vx, vy = line
    ys, xs = np.nonzero(blob)
    t0, d = np.array(tip, float), np.array([vx, vy], float)
    if (t0 - (xs.mean(), ys.mean())) @ d < 0:
        d = -d
    bp = np.column_stack([xs, ys]).astype(float)
    along = (bp - t0) @ d
    anchor = bp[(along > -EXT_ANCHOR * k) & (along <= 0)]
    # only the part of the picture the point can lie in
    r = int(math.ceil((EXT_MAX + EXT_GAP + EXT_WIDTH) * k)) + 2
    h, w = changed.shape
    x0, y0 = max(0, int(t0[0]) - r), max(0, int(t0[1]) - r)
    x1, y1 = min(w, int(t0[0]) + r + 1), min(h, int(t0[1]) + r + 1)
    yy, xx = np.nonzero(changed[y0:y1, x0:x1])
    pts = np.column_stack([xx + x0, yy + y0]).astype(float)
    along = (pts - t0) @ d
    side = np.array([-d[1], d[0]])
    sel = (along > 0.5) & (along < (EXT_MAX + EXT_GAP) * k) & (np.abs((pts - t0) @ side) < EXT_WIDTH * k)
    if not sel.any():
        return None
    img = np.zeros((y1 - y0, x1 - x0), np.uint8)
    q = pts[sel].astype(int)
    img[q[:, 1] - y0, q[:, 0] - x0] = 1
    n, lab = cv2.connectedComponents(img, connectivity=8)
    pieces = []
    for i in range(1, n):
        py, px_ = np.nonzero(lab == i)
        pieces.append(np.column_stack([px_ + x0, py + y0]).astype(float))
    end, used, acc, fit = t0.copy(), set(), [anchor] if len(anchor) else [], None
    while True:
        best = None
        side = np.array([-d[1], d[0]])
        for i, pc in enumerate(pieces):
            if i in used:
                continue
            c, a, length, width = _axis(pc)
            if abs((c - end) @ side) > EXT_NEAR * k:                            # off the line
                continue
            s = (pc - end) @ d
            if s.min() > EXT_GAP * k or s.max() <= 0:                           # not next to the end
                continue
            if len(pc) < EXT_AREA * k * k:                                      # a speck
                continue
            if length / width >= EXT_RATIO and math.degrees(math.acos(min(1.0, abs(a @ d)))) > EXT_ANGLE:   # a wire or a ring edge
                continue
            if best is None or s.min() < best[1]:
                best = (i, s.min())
        if best is None:
            break
        i = best[0]
        used.add(i)
        acc.append(pieces[i])
        c, a, _, _ = _axis(np.vstack(acc))
        d = a if a @ d >= 0 else -a
        fit = (float(c[0]), float(c[1]), float(d[0]), float(d[1]))
        far = pieces[i][np.argmax((pieces[i] - c) @ d)]
        end = c + ((far - c) @ d) * d                                           # the far end of the piece, on the new line
        if (end - t0) @ d > EXT_MAX * k:
            end = t0 + EXT_MAX * k * d
            break
    if fit is None or math.dist(end, t0) <= EXT_MOVED:
        return None
    return (float(end[0]), float(end[1])), fit


def explain_tip(mask, before, after, threshold=THRESHOLD, min_area=None, exclude=None, need_line=False, k=1.0):
    """How the tip of the biggest changed blob is found, step by step: `changed` (the changed pixels), `blob` (the biggest blob after
    the closing), `area`, `bbox`, `line` (of the shaft, None if the blob gives none) and `tip` (None with a `reason` if there is no
    blob that can be a dart), and `extended` (the tip moved to where the point enters the board, see `_extend`, with the line through
    the point, or None). `before` and `after` come from `prepare`. `exclude` (a pixel): the blob around it is left out, the
    biggest other one is taken (the second of two darts that landed in one look). `need_line`: a blob without a shaft line has no tip.
    `min_area`: in pixels of this picture (default `MIN_AREA` at the scale `k`)."""
    if min_area is None:
        min_area = MIN_AREA * k * k
    opening, closing = _kernels(k)
    diff = cv2.absdiff(before, after)
    diff = cv2.bitwise_and(diff, diff, mask=mask)
    _, raw = cv2.threshold(diff, threshold, 255, cv2.THRESH_BINARY)
    opened = cv2.morphologyEx(raw, cv2.MORPH_OPEN, opening)
    bw = cv2.morphologyEx(opened, cv2.MORPH_CLOSE, closing)
    n, lab, stats, _ = cv2.connectedComponentsWithStats(bw, 8)
    out = {"changed": opened > 0, "blob": None, "area": 0, "line": None, "tip": None, "extended": None, "reason": None}
    blobs = range(1, n)
    if exclude is not None:
        x, y, e = int(round(exclude[0])), int(round(exclude[1])), px(EXCLUDE_PX, k)
        near = lab[max(0, y - e):max(0, y + e + 1), max(0, x - e):max(0, x + e + 1)]
        blobs = [q for q in blobs if q not in set(np.unique(near).tolist())]
    if not blobs:
        out["reason"] = "no change"
        return out
    big = max(blobs, key=lambda q: int(stats[q, cv2.CC_STAT_AREA]))
    out["blob"], out["area"] = lab == big, int(stats[big, cv2.CC_STAT_AREA])
    out["bbox"] = [int(stats[big, 0]), int(stats[big, 1]), int(stats[big, 2]), int(stats[big, 3])]
    if out["area"] < min_area:
        out["reason"] = "blob too small"
        return out
    py, xs = np.nonzero(out["blob"] & out["changed"])
    end = _shaft_end(xs, py, k)
    if end is None and need_line:
        out["reason"] = "no shaft"
        return out
    if end is None:
        ys, xs = np.nonzero(out["blob"])
        ymax = ys.max()
        out["tip"] = (float(xs[ys >= ymax - 3 * k].mean()), float(ymax))
    else:
        out["tip"], out["line"] = end
        out["tip"] = _edge_of_point(before, after, *end, k)
        out["extended"] = _extend(raw > 0, out["blob"], out["tip"], out["line"], k)
    return out


def find_tip(mask, before, after, threshold=THRESHOLD, min_area=None, exclude=None, need_line=False, k=1.0):
    """(tip pixel, info) of the biggest changed blob, or (None, reason). `before` and `after` come from `prepare`. The tip is the
    lower end of the shaft (`_shaft_end`), set to the edge of the point (`_edge_of_point`); a blob that gives no line has it at its lowest point. `exclude`, `need_line`, `min_area`:
    see `explain_tip`."""
    found = explain_tip(mask, before, after, threshold, min_area, exclude, need_line, k)
    if found["tip"] is None:
        return None, found["reason"]
    extended = found["extended"][0] if found["extended"] is not None else None
    return found["tip"], {"area": found["area"], "bbox": found["bbox"], "extended": extended}


def changed_area(mask, before, after, threshold=THRESHOLD, k=1.0):
    """Area in pixels of the biggest changed blob between two prepared pictures (0 for none)."""
    diff = cv2.bitwise_and(cv2.absdiff(before, after), cv2.absdiff(before, after), mask=mask)
    _, bw = cv2.threshold(diff, threshold, 255, cv2.THRESH_BINARY)
    bw = _clean(bw, k)
    n, _, stats, _ = cv2.connectedComponentsWithStats(bw, 8)
    return max((int(stats[q, cv2.CC_STAT_AREA]) for q in range(1, n)), default=0)


def appeared(mask, ref, empty, current, threshold=THRESHOLD, ref_hp=None, k=1.0):
    """Whether the biggest change between `ref` and `current` is something that *appeared*: the share of its pixels that also
    differ from the empty board. A dart that was taken out leaves a blob that looks like the empty board again (share near 0),
    a new dart does not (share near 1). 1.0 if there is no blob."""
    base = ref if ref_hp is None else ref_hp
    diff = cv2.bitwise_and(cv2.absdiff(base, current), cv2.absdiff(base, current), mask=mask)
    _, bw = cv2.threshold(diff, threshold, 255, cv2.THRESH_BINARY)
    bw = _clean(bw, k)
    n, lab, stats, _ = cv2.connectedComponentsWithStats(bw, 8)
    if n <= 1:
        return 1.0
    big = max(range(1, n), key=lambda q: int(stats[q, cv2.CC_STAT_AREA]))
    blob = lab == big
    vs_empty = cv2.absdiff(empty, current) > threshold
    return float((vs_empty & blob).sum()) / max(1, int(blob.sum()))


def _fuse_weighted(items):
    """items: list of (mm point, covariance). Start from the median, drop the points far from it (in units of their own
    uncertainty), combine the rest weighted by the inverse covariance. Returns (point, sigma_mm, n_used)."""
    pts = np.array([m for m, _ in items])
    med = np.median(pts, axis=0)
    keep = [(m, C) for m, C in items if (np.array(m) - med) @ np.linalg.inv(C) @ (np.array(m) - med) <= REJECT_D2]
    if not keep:
        keep = items
    cov = np.linalg.inv(sum(np.linalg.inv(C) for _, C in keep))
    x = cov @ sum(np.linalg.inv(C) @ np.array(m) for m, C in keep)
    return (float(x[0]), float(x[1])), float(math.sqrt(np.trace(cov) / 2)), len(keep)


def _unanimous(model, points, x, y):
    """When at least two cameras put the dart in one field and the fused point (x, y) lies in another, the cameras' field counts
    and the camera point closest to (x, y) becomes the position, so field and position match: the median per axis can be a
    point no camera saw; each such dart is logged. Returns (x, y, field)."""
    field = model.field(x, y)
    fields = {model.field(*m) for m in points}
    if len(points) < 2 or len(fields) != 1 or field in fields:
        return x, y, field
    best = min(points, key=lambda m: math.dist(m, (x, y)))
    agreed = fields.pop()
    log.info("all %d cameras put the dart in %s, the median (%.1f, %.1f) lies in %s: %s counts at (%.1f, %.1f); camera points %s",
             len(points), agreed, x, y, field, agreed, best[0], best[1], ", ".join(f"({m[0]:.1f}, {m[1]:.1f})" for m in points))
    return float(best[0]), float(best[1]), agreed


def locate(model, befores, afters, min_cams=1, masks=None, exclude=None, need_line=False):
    """The new dart between two picture sets (camera -> prepared picture). Returns a dict with `x`, `y` (mm), `field`, the
    `sigma` of the position, `margin` (distance to the nearest field boundary), `cams` (cameras that saw it), `off` (cameras
    that put it off the board) and `tips`; or None if fewer than `min_cams` cameras saw a new dart. `masks` (camera -> mask)
    replaces the areas of the board model: the parts of a picture to look at. `exclude` (a board point in mm): in every camera the
    blob at that point is left out, and `need_line` takes only blobs with a shaft line (see `explain_tip`).
    A camera takes its tip moved along the shaft (`_extend`) only where that puts it closer to the mean of the other cameras' tips than
    the tip at the shaft end: on its own the extension overshoots as often as it helps.
    The field is that of the median per axis, unless all cameras put the dart in one other field (`_unanimous`)."""
    found = {}
    masks = masks or model.masks
    for cam in model.cams:
        k = model.scale(cam)
        avoid = None if exclude is None else model.to_pixel(cam, *exclude)
        tip, info = find_tip(masks[cam], befores[cam], afters[cam], exclude=avoid, need_line=need_line, k=k)
        if tip is None:
            continue
        ext = info["extended"]
        found[cam] = (tip, model.dart_point(cam, *tip), ext, None if ext is None else model.dart_point(cam, *ext), info["area"])
    pts, tips = [], {}
    for cam, (tip, mm, ext, ext_mm, area) in found.items():
        others = [f[1] for c, f in found.items() if c != cam]
        if ext is not None and others:
            mean = np.mean(np.array(others), axis=0)
            if math.dist(ext_mm, mean) < math.dist(mm, mean):
                tip, mm = ext, ext_mm
        k = model.scale(cam)
        pts.append((mm, model.pixel_cov(cam, tip, SIGMA_PX * k)))
        tips[cam] = {"px": [round(tip[0], 1), round(tip[1], 1)], "mm": [round(mm[0], 1), round(mm[1], 1)], "area": area,
                     "extended": tip is ext}
    if len(pts) < min_cams or not pts:
        return None
    med = np.median(np.array([m for m, _ in pts]), axis=0)
    agree = sum(1 for m, _ in pts if math.dist(m, med) <= AGREE_MM)       # cameras that put the dart at about the same place
    spread = max((math.dist(a[0], b[0]) for i, a in enumerate(pts) for b in pts[i + 1:]), default=0.0)
    hits = [(m, c) for m, c in pts if math.hypot(*m) <= OFF_MM]
    off = len(pts) - len(hits)
    if off > len(hits):                                    # most cameras put it beyond the board: a miss
        mx = statistics.median(m[0] for m, _ in pts)
        my = statistics.median(m[1] for m, _ in pts)
        return {"x": mx, "y": my, "field": "0", "sigma": 0.0, "margin": 99.0, "cams": len(pts), "off": off, "agree": agree, "spread": spread, "tips": tips}
    fx = statistics.median(m[0] for m, _ in hits)
    fy = statistics.median(m[1] for m, _ in hits)
    _, sigma, used = _fuse_weighted(hits)
    x, y, field = _unanimous(model, [m for m, _ in pts], fx, fy)
    # A dart off the board is only close to the outer edge of the double ring; the wires do not run out there.
    margin = abs(math.hypot(x, y) - model.radii[170.0]) if field == "0" else model.edge_distance(x, y)
    return {"x": x, "y": y, "field": field, "sigma": sigma, "margin": margin,
            "cams": len(pts), "off": off, "agree": agree, "spread": spread, "used": used, "median": [fx, fy], "tips": tips}


def support(mask_shape, model, cam, x_mm, y_mm, empty_hp, current_hp, threshold=THRESHOLD):
    """The share of changed pixels (against the empty board, high-pass pictures) in a window around where a dart at the board point
    would stand in this camera's picture: the dart and its shaft above the tip. Real darts give 0.2 and more, an empty spot 0."""
    h, w = mask_shape
    k = model.scale(cam)
    changed = cv2.absdiff(empty_hp, current_hp) > threshold
    best = 0.0
    for dx in (-10.0, -5.0, 0.0, 5.0, 10.0):                 # a dart can be pushed a little by the next one: the best place nearby counts
        for dy in (-10.0, -5.0, 0.0, 5.0, 10.0):
            tx, ty = model.to_pixel(cam, x_mm + dx, y_mm + dy)
            x0, x1 = max(0, int(tx - 14 * k)), min(w, int(tx + 14 * k))
            y0, y1 = max(0, int(ty - 75 * k)), min(h, int(ty + 6 * k))
            if x1 > x0 and y1 > y0:
                best = max(best, float(changed[y0:y1, x0:x1].mean()))
    return best


def to_throw(result):
    """The throw as the board manager reports it: the segment and the position (unit: the outer edge of the double ring,
    x to the right, y up). A dart off the board has no position."""
    field = result["field"]
    if field == "0":                                        # like the board manager: M<number of the sector it is outside of>
        number = SEGMENT_ORDER[int((math.degrees(math.atan2(result["x"], result["y"])) % 360 + 9) % 360 // 18)]
        coords = {"x": result["x"] / R_OUT, "y": result["y"] / R_OUT}
        return {"segment": {"name": f"M{number}", "number": number, "bed": "Outside", "multiplier": 0}, "coords": coords}
    if field in ("25", "50"):
        seg = {"name": field, "number": 25, "bed": "Single" if field == "25" else "Double", "multiplier": 1 if field == "25" else 2}
    else:
        mult = "SDT".index(field[0]) + 1
        seg = {"name": field, "number": int(field[1:]), "multiplier": mult,
               "bed": {1: "SingleOuter", 2: "Double", 3: "Triple"}[mult]}
    return {"segment": seg, "coords": {"x": result["x"] / R_OUT, "y": result["y"] / R_OUT}}
