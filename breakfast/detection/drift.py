"""Has a camera or the board moved? The picture of the empty board is compared with the one that was taken when the model was made
(the reference): shift and rotation between the two (a search over rotations with a phase correlation for the shift, then an ECC
alignment of the high-pass pictures inside the board area), carried through the calibration into how far the double ring now lies
from where the model has it, in mm.

Measured on the recordings of a match evening (2026-12-18): stable periods stay within 0.5 mm with a correlation of 0.98 and more; a
camera turned by 1 to 1.5 degrees reads 8 to 11 mm, also with darts left on the board (correlation 0.84 and more). A picture the
alignment cannot match (other light, something in front of the camera) has a low correlation; then nothing is said ("unknown")
instead of an offset that means nothing."""
import cv2
import numpy as np

from breakfast.detection import detector
from breakfast.detection.geometry import board_pt

MIN_CC = 0.6            # correlation below this after the alignment: the picture is not the empty board of the reference
RINGS = (162.0, 170.0)  # the double ring: where the offset is measured


def _signal(prepared, k=1.0):
    return detector.highpass(prepared, k).astype(np.float32) - 128.0


def _ring_points(model, cam):
    board = np.array([board_pt(model.radii.get(r, r), a) for r in RINGS for a in range(0, 360, 9)], dtype=np.float64)
    return board, np.array([model.to_pixel(cam, x, y) for x, y in board], dtype=np.float64)


def offset_mm(model, cam, warp):
    """How far (mm, the most along the double ring) the model reads a ring point once the picture moved by `warp` (2x3, reference
    pixels -> pixels of now)."""
    board, px = _ring_points(model, cam)
    moved = px @ np.asarray(warp, np.float64)[:, :2].T + np.asarray(warp, np.float64)[:, 2]
    read = np.array([model.to_board(cam, x, y) for x, y in moved])
    return float(np.max(np.linalg.norm(read - board, axis=1)))


COARSE = 4                                      # the search for the rotation runs on pictures this many times smaller ...
SEARCH_DEG = np.arange(-8.0, 8.01, 1.0)         # ... over these rotations about the middle of the board area
CRITERIA = (cv2.TERM_CRITERIA_COUNT | cv2.TERM_CRITERIA_EPS, 100, 1e-5)


def _ecc(a, b, warp, mask, blur):
    try:
        return cv2.findTransformECC(a, b, np.float32(warp), cv2.MOTION_EUCLIDEAN, CRITERIA, mask, blur)
    except cv2.error:
        return None


def _align(a, b, mask):
    """(correlation, 2x3 warp from reference pixels to pixels of now) of the best alignment of the high-pass pictures `a` (reference)
    and `b` within `mask`, or (0, None). On pictures made smaller, `b` is turned back by each rotation of `SEARCH_DEG` and the shift
    that remains is found by a phase correlation; the two best starts are aligned (ECC) there and then on the full pictures."""
    h, w = a.shape
    ys, xs = np.nonzero(mask)
    center = (float(xs.mean()), float(ys.mean())) if len(xs) else (w / 2.0, h / 2.0)
    small = (max(8, w // COARSE), max(8, h // COARSE))
    f = small[0] / w
    sa, sb = cv2.resize(a, small, interpolation=cv2.INTER_AREA), cv2.resize(b, small, interpolation=cv2.INTER_AREA)
    smask = (cv2.resize(mask, small, interpolation=cv2.INTER_NEAREST) > 0).astype(np.float32)
    window = cv2.createHanningWindow(small, cv2.CV_32F)
    starts = []
    for deg in SEARCH_DEG:
        R = cv2.getRotationMatrix2D((center[0] * f, center[1] * f), float(deg), 1.0)
        back = cv2.warpAffine(sb, R, small, flags=cv2.INTER_LINEAR | cv2.WARP_INVERSE_MAP)    # back(x) = b(R x)
        (tx, ty), response = cv2.phaseCorrelate(sa * smask, back * smask, window)            # back(x) = a(x - t)
        W = R.copy()
        W[:, 2] += R[:, :2] @ np.array([tx, ty])                                             # b(W x) = a(x): W x = R (x + t)
        starts.append((response, W))
    starts.sort(key=lambda s: -s[0])
    best = (0.0, None)
    for _, W in starts[:2]:
        coarse = _ecc(sa, sb, W, smask.astype(np.uint8), 3)
        warp = (coarse[1] if coarse is not None else W).astype(np.float32)
        warp[:, 2] /= f
        found = _ecc(a, b, warp, mask, 5)
        if found is not None and found[0] > best[0]:
            best = (float(found[0]), found[1])
    return best


def measure(model, reference, prepared, limit_mm=3.0):
    """Per camera {mm, px, deg, cc, level}: how far the picture lies from the reference (both `detector.prepare`d empty-board pictures,
    camera -> picture). `mm` is the offset at the double ring, `px` the shift and `deg` the rotation of the picture. `level` is ok,
    moved (`mm` from `limit_mm` on) or unknown."""
    out = {}
    for cam in model.cams:
        if cam not in reference or cam not in prepared:
            continue
        h, w = prepared[cam].shape[:2]
        unknown = {"mm": None, "px": None, "deg": None, "cc": 0.0, "level": "unknown"}
        if reference[cam].shape[:2] != (h, w):              # the reference is of another resolution: it says nothing
            out[cam] = unknown
            continue
        k = model.scale(cam)
        mask = (model.masks[cam] > 0).astype(np.uint8)
        cc, warp = _align(_signal(reference[cam], k), _signal(prepared[cam], k), mask)
        if warp is None:                                    # the alignment did not converge
            out[cam] = unknown
            continue
        if cc < MIN_CC:
            out[cam] = {**unknown, "cc": round(float(cc), 2)}
            continue
        mm = offset_mm(model, cam, warp)
        out[cam] = {"mm": round(mm, 1), "px": round(float(np.hypot(warp[0, 2], warp[1, 2])), 2),
                    "deg": round(float(np.degrees(np.arctan2(warp[1, 0], warp[0, 0]))), 2), "cc": round(float(cc), 2),
                    "level": "moved" if mm >= limit_mm else "ok"}
    return out


def save_reference(folder, prepared):
    folder.mkdir(parents=True, exist_ok=True)
    for cam, img in prepared.items():
        cv2.imwrite(str(folder / f"cam{cam}.png"), img)


def load_reference(folder, cams):
    """camera -> reference picture, or None when it is missing for a camera."""
    out = {}
    for cam in cams:
        img = cv2.imread(str(folder / f"cam{cam}.png"), cv2.IMREAD_GRAYSCALE)
        if img is None:
            return None
        out[cam] = img
    return out
