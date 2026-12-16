"""Snapping a point of the fine adjustment onto the middle of its wire, on the current picture of its camera.

A crossing of a ring with a sector wire is found in two searches that do not disturb each other: across the ring (along the radius) the
curvature of the brightness in that direction shows the ring wire and not the sector wire, which runs along the search; across the
sector wire (along the ring) the curvature in that direction shows the sector wire and not the ring wire. Each search averages a few
lines on both sides of the crossing, a little away from it. The center is found by moving the two bull rings of the model over the
picture until they lie on the most wire.

Where no wire stands out, the strongest edge between the fields takes its place (the brightness step in the same direction); with
nothing found either the point stays where it was dropped. The window is a few pixels of a picture 800 pixels wide and grows with a
wider one, but never reaches beyond 3 mm on the board: a camera far from the board sees the treble ring only a few pixels wide.
"""
import cv2
import numpy as np

from breakfast.detection.calibration import _scale, wire_map, wires_bright
from breakfast.detection.geometry import board_pt

WINDOW = 6.0            # px, how far from the dropped point the wire is looked for, at the most
WINDOW_MM = 3.0         # mm on the board, at the most: below half the width of the treble and double ring, so the wire next to it is not reached
STEP = 0.25             # px between the samples of a search
BLUR = 0.7              # px, blur of the picture before the derivatives
SIDE_MM = (1.2, 1.8, 2.4)  # mm, the lines on each side of a crossing that are averaged
PEAK = 2.0              # a peak counts when it is this many times the median of the search
EDGE_PEAK = 1.5         # the same for an edge, which a blurred picture spreads wider
LOBE = 2.0              # px searched beyond the window, so a peak at its edge is still told from one outside it
LINE = 0.28             # curvature of a wire against the strongest edge nearby, at the least (a plain step: below)
BULL = (15.9, 6.35)


def _crop(gray, p, half):
    h, w = gray.shape
    x0, y0 = max(0, int(p[0] - half)), max(0, int(p[1] - half))
    x1, y1 = min(w, int(p[0] + half) + 1), min(h, int(p[1] + half) + 1)
    return gray[y0:y1, x0:x1].astype(np.float32), np.array([x0, y0], float)


def _sample(img, pts):
    """Bilinear samples of `img` at the points (x, y), as many as there are."""
    pts = np.asarray(pts, np.float32).reshape(-1, 2)
    n, w = len(pts), 1024                                    # remap takes maps of fewer than 32767 rows: lay the points out in rows
    pad = np.zeros(((n + w - 1) // w * w, 2), np.float32)
    pad[:n] = pts
    pad = pad.reshape(-1, w, 2)
    v = cv2.remap(img, pad[..., 0].copy(), pad[..., 1].copy(), cv2.INTER_LINEAR, borderMode=cv2.BORDER_REPLICATE)
    return v.ravel()[:n]


def _peak(profile, inner, peak=None):
    """The index of a clear peak of `profile` within the samples `inner` (a slice), to a fraction of a sample, or None. `peak`: how
    many times the median of the search the peak must be."""
    part = profile[inner]
    i = inner.start + int(np.argmax(part))
    if i in (inner.start, inner.stop - 1) or profile[i] <= 0:
        return None
    if profile[i] < (peak or PEAK) * (float(np.median(np.abs(part))) + 1e-6):
        return None
    a, b, c = profile[i - 1], profile[i], profile[i + 1]
    den = a - 2 * b + c
    return i + (0.5 * (a - c) / den if den < 0 else 0.0)


def _unit(v):
    v = np.asarray(v, float)
    return v / (np.linalg.norm(v) + 1e-12)


def _search(wire, edge, p, u, v, sides, window, k):
    """The offset along `u` (px, at most `window`) where the wire, or else the edge, lies, from lines through `p` shifted along `v` by
    `sides` (px); and which one it was. wire, edge: the curvature and the brightness step along u, in pixels of the crop around p.

    The curvature also has a peak beside a plain step between two fields, on its bright side. A wire curves the brightness much more
    for the step it makes than a step does (against its strongest edge nearby): below `LINE` the peak is taken for a step, and the
    edge decides."""
    n = int(round(LOBE / STEP))
    reach = window + LOBE * k
    offs = np.arange(-reach, reach + 1e-9, STEP * k)
    inner = slice(n, len(offs) - n)
    lines = [p + s * v + offs[:, None] * u for s in sides]
    w = sum(_sample(wire, line) for line in lines)
    e = sum(_sample(edge, line) for line in lines)
    i = _peak(w, inner)
    kind = "wire"
    if i is None or w[int(round(i))] < LINE * float(e[inner].max()):
        i, kind = _peak(e, inner, EDGE_PEAK), "edge"
    if i is None:
        return 0.0, None
    return float(np.interp(i, np.arange(len(offs)), offs)), kind


def _derivatives(crop, k):
    g = cv2.GaussianBlur(crop, (0, 0), BLUR * k)
    return (cv2.Sobel(g, cv2.CV_32F, 1, 0, ksize=3), cv2.Sobel(g, cv2.CV_32F, 0, 1, ksize=3),
            cv2.Sobel(g, cv2.CV_32F, 2, 0, ksize=3), cv2.Sobel(g, cv2.CV_32F, 0, 2, ksize=3), cv2.Sobel(g, cv2.CV_32F, 1, 1, ksize=3))


def _directional(d, u, bright):
    gx, gy, xx, yy, xy = d
    curve = u[0] * u[0] * xx + 2 * u[0] * u[1] * xy + u[1] * u[1] * yy
    return (-curve if bright else curve), np.abs(u[0] * gx + u[1] * gy)


def snap(frame, model, cam, target, xy):
    """Where the point `target` ({id, r, a}) of camera `cam`, dropped at `xy` (pixels), lies on its wire in `frame`. `model`: the board
    model drawn on the page. Returns ([x, y], kind): kind 'wire', 'edge' (an edge took the place of a wire somewhere) or None (nothing
    found, the point is `xy`)."""
    gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY) if frame.ndim == 3 else frame
    k = _scale(gray)
    p = np.array(xy, float)
    bright = wires_bright(gray, model.H[cam], model.radii, k)
    if target["id"] == "center":
        return _snap_center(gray, model, cam, p, bright, k)
    r, a = model.radii.get(target["r"], target["r"]), target["a"]
    at = lambda rr, aa: np.array(model.to_pixel(cam, *board_pt(rr, aa)), float)
    dr, dt = at(r + 1, a) - at(r - 1, a), at(r, a + 0.3) - at(r, a - 0.3)
    ur, ut = _unit(dr), _unit(dt)                            # across the ring, across the sector wire
    mm_r = np.linalg.norm(dr) / 2.0                          # pixels per mm in those directions
    mm_t = np.linalg.norm(dt) / (r * np.radians(0.6))
    win_r, win_t = min(WINDOW * k, WINDOW_MM * mm_r), min(WINDOW * k, WINDOW_MM * mm_t)
    half = max(win_r, win_t) + LOBE * k + max(SIDE_MM) * max(mm_r, mm_t) + 6
    crop, origin = _crop(gray, p, half)
    if crop.size == 0:
        return [round(float(p[0]), 2), round(float(p[1]), 2)], None
    d = _derivatives(crop, k)
    q = p - origin
    along_t = [s * mm_t for s in SIDE_MM] + [-s * mm_t for s in SIDE_MM]
    along_r = [-s * mm_r for s in SIDE_MM]                                    # the sector wires end at the outer double ring
    if target["r"] < 170.0:
        along_r += [s * mm_r for s in SIDE_MM]
    s_r, kind_r = _search(*_directional(d, ur, bright), q, ur, ut, along_t, win_r, k)
    s_t, kind_t = _search(*_directional(d, ut, bright), q, ut, ur, along_r, win_t, k)
    kinds = {kind_r, kind_t} - {None}
    out = p + s_r * ur + s_t * ut
    kind = None if not kinds else ("edge" if "edge" in kinds else "wire")
    return [round(float(out[0]), 2), round(float(out[1]), 2)], kind


def _snap_center(gray, model, cam, p, bright, k):
    """The center: the shift of the two bull rings, as the model draws them around `p`, that puts them on the most wire."""
    c0 = np.array(model.to_pixel(cam, 0.0, 0.0), float)
    ring = np.array([model.to_pixel(cam, *board_pt(r, deg)) for r in BULL for deg in np.arange(0, 360, 5)], float) - c0
    mm = (np.linalg.norm(np.array(model.to_pixel(cam, 1.0, 0.0)) - c0) + np.linalg.norm(np.array(model.to_pixel(cam, 0.0, 1.0)) - c0)) / 2
    window = min(WINDOW * k, WINDOW_MM * mm)
    half = window + float(np.abs(ring).max()) + 8
    crop, origin = _crop(gray, p, half)
    if crop.size == 0:
        return [round(float(p[0]), 2), round(float(p[1]), 2)], None
    offs = np.arange(-window, window + 1e-9, STEP * k)
    sx, sy = np.meshgrid(offs, offs)
    shifts = np.stack([sx.ravel(), sy.ravel()], 1)
    base = p - origin
    g = cv2.GaussianBlur(crop, (0, 0), 1.0 * k)
    edge = np.hypot(cv2.Sobel(g, cv2.CV_32F, 1, 0, ksize=3), cv2.Sobel(g, cv2.CV_32F, 0, 1, ksize=3))
    for img, kind in ((wire_map(crop, 0.5 * k, k, bright), "wire"), (edge, "edge")):
        pts = base + shifts[:, None, :] + ring[None, :, :]
        score = _sample(img, pts.reshape(-1, 2)).reshape(len(shifts), len(ring)).mean(1)
        i = int(np.argmax(score))
        row, col = divmod(i, len(offs))
        if 0 < row < len(offs) - 1 and 0 < col < len(offs) - 1 and score[i] >= 1.3 * float(np.median(score)):
            out = p + shifts[i]
            return [round(float(out[0]), 2), round(float(out[1]), 2)], kind
    return [round(float(p[0]), 2), round(float(p[1]), 2)], None
