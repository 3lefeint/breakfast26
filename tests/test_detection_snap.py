"""Snapping a point of the fine adjustment onto the middle of its wire."""
import math

import cv2
import numpy as np
import pytest

from breakfast.detection import calibration
from breakfast.detection.geometry import BoardModel
from breakfast.detection.snap import snap
from tests.test_detection_setup import WIRES, board_with_wires

S = 1.6
C = ((1600 - 1.5) / 4, (1200 - 1.5) / 4)                    # the center of the drawn board in the shrunk picture
NOMINAL = {170.0: 170.0, 162.0: 162.0, 107.0: 107.0, 99.0: 99.0}


def front_model():
    """The model of the drawn board, seen from the front, with the standard ring sizes."""
    H = np.array([[S, 0, C[0]], [0, -S, C[1]], [0, 0, 1]], float)
    return BoardModel({0: H}, NOMINAL, size=(800, 600))


def truth(r, a):
    """Where the wires of the drawing cross (pixels)."""
    r = WIRES.get(r, r)
    return np.array([C[0] + r * math.sin(math.radians(a)) * S, C[1] - r * math.cos(math.radians(a)) * S])


def target(pid):
    return next(t for t in calibration.targets() if t["id"] == pid)


def with_bull(frame, bright):
    img = frame.copy()
    for r in (15.9, 6.35):
        cv2.circle(img, (int(round(C[0] * 16)), int(round(C[1] * 16))), int(round(r * S * 16)), (230,) * 3 if bright else (10,) * 3, 1,
                   cv2.LINE_AA, shift=4)
    return img


@pytest.mark.parametrize("bright", [True, False])
@pytest.mark.parametrize("pid", ["170@45", "162@99", "107@225", "99@315", "162@9"])
def test_a_dropped_crossing_snaps_onto_the_middle_of_both_wires(bright, pid):
    """Within 0.4 px on bright wires (the step between the fields beside a wire pulls a little); dark wires next to a dark field (or the black number ring) hardly stand out on that
    side, 0.6 px."""
    frame = board_with_wires(bright)
    tol = 0.4 if bright else 0.6
    t = target(pid)
    true = truth(t["r"], t["a"])
    for off in ([2.5, -2.0], [-3.0, 1.5], [0.0, 3.5]):
        xy, kind = snap(frame, front_model(), 0, t, (true + off).tolist())
        assert kind == "wire" and np.linalg.norm(np.array(xy) - true) < tol, (off, xy, true)


@pytest.mark.parametrize("bright", [True, False])
def test_the_center_snaps_onto_the_middle_of_the_bull_rings(bright):
    frame = with_bull(board_with_wires(bright), bright)
    xy, kind = snap(frame, front_model(), 0, target("center"), [C[0] + 3.0, C[1] - 2.5])
    assert kind == "wire" and np.linalg.norm(np.array(xy) - np.array(C)) < 0.5, xy


def test_without_a_wire_the_point_stays_where_it_was_dropped():
    flat = np.full((600, 800, 3), 128, np.uint8)
    for pid in ("162@99", "center"):
        xy, kind = snap(flat, front_model(), 0, target(pid), [500.0, 250.0])
        assert kind is None and xy == [500.0, 250.0]


@pytest.mark.parametrize("blur", [1.5, 2.5])
def test_where_no_wire_can_be_made_out_the_edge_between_the_fields_takes_its_place(blur):
    """A blurred picture of two fields without a wire to be seen between them: the ring snaps onto the step of the brightness."""
    img = np.full((600, 800), 40, np.uint8)
    edge = C[0] + 107.0 * S                                  # the 107 ring at 90 degrees: a vertical step at that x
    img[:, int(round(edge)):] = 200
    img = cv2.cvtColor(cv2.GaussianBlur(img, (0, 0), blur), cv2.COLOR_GRAY2BGR)
    t = {"id": "107@99", "r": 107.0, "a": 90}
    for off in (2.5, -3.0):
        xy, kind = snap(img, front_model(), 0, t, [edge + off, C[1]])
        assert kind == "edge" and abs(xy[0] - (round(edge) - 0.5)) < 0.4 and xy[1] == round(C[1], 2), xy


def test_the_eight_wires_give_33_points_and_an_extra_point_counts_only_once_moved():
    m = front_model()
    pts = calibration.model_points(m)
    assert len(pts[0]) == 33 and "162@45" in pts[0] and "99@315" in pts[0]
    assert {t["a"] for t in calibration.targets() if t.get("extra")} == {45, 135, 225, 315}
    moved = {0: dict(pts[0])}
    moved[0]["170@45"] = [pts[0]["170@45"][0] + 4, pts[0]["170@45"][1]]
    same, rep = calibration.fit_points(moved, m, {"0": []})                    # not moved by hand: left out of the fit
    assert rep["rms_px"]["0"] < 0.05
    pulled, rep = calibration.fit_points(moved, m, {"0": ["170@45"]})
    assert rep["rms_px"]["0"] > 0.1


def test_the_worker_snaps_a_dropped_point_and_completes_points_saved_before_the_eight_wires(tmp_path):
    import json
    import time

    from breakfast.detection import worker
    paths = []
    for c in range(3):
        d = tmp_path / f"cam{c}"
        d.mkdir()
        cv2.imwrite(str(d / "0001.jpg"), board_with_wires(True), [cv2.IMWRITE_JPEG_QUALITY, 100])
        paths.append(str(d))
    base = tmp_path / "det"
    base.mkdir()
    m = BoardModel({c: front_model().H[0] for c in range(3)}, NOMINAL, size=(800, 600))
    (base / "calib_model.json").write_text(json.dumps(m.to_json()))

    class Out:
        def put(self, msg):
            pass

    w = worker.Worker({"devices": paths, "dir": str(base), "diag_port": 0, "clips": {"enabled": False}}, Out())
    try:
        end = time.monotonic() + 10
        while len(w.cams.latest_frames()) < 3 and time.monotonic() < end:
            time.sleep(0.02)
        w._ensure_points()
        old = {c: {i: xy for i, xy in p.items() if not i.endswith(("@45", "@135", "@225", "@315"))} for c, p in w.points.items()}
        assert len(old[0]) == 17
        w.points = old
        w._save_points()
        w.points = None
        w._ensure_points()                                                     # an old file of 17 points gets the other 16
        assert len(w.points[0]) == 33 and w.edited["0"] == []

        true = truth(162.0, 45)
        state = w.move_point(0, "162@45", (true + [2.5, -2.0]).tolist(), snap=True)
        assert state["snapped"] == "wire" and np.linalg.norm(np.array(w.points[0]["162@45"]) - true) < 0.4
        assert w.edited["0"] == ["162@45"] and len(state["targets"]) == 33
        state = w.move_point(0, "99@9", (truth(99.0, 9) + [2.0, 2.0]).tolist())
        assert "snapped" not in state and w.points[0]["99@9"] == [round(float(v), 2) for v in truth(99.0, 9) + [2.0, 2.0]]
    finally:
        w.cams.stop()


@pytest.mark.parametrize("pid", ["99@45", "107@225", "162@315"])
def test_a_board_small_in_a_wide_picture_does_not_snap_onto_the_wire_next_to_it(pid):
    """The board 1.6 px/mm in a picture 1600 wide: the window of a few pixels of a picture 800 wide, grown with it, would reach the
    other wire of the treble or double ring; it stays within 3 mm on the board. (The blur, grown with the picture too, is coarse for
    wires 1 px thick, so the point lands about a pixel off the middle.)"""
    small = board_with_wires(True)
    frame = np.full((1200, 1600, 3), 15, np.uint8)
    frame[300:900, 400:1200] = small
    H = np.array([[S, 0, C[0] + 400], [0, -S, C[1] + 300], [0, 0, 1]], float)
    m = BoardModel({0: H}, NOMINAL, size=(1600, 1200))
    t = target(pid)
    true = truth(t["r"], t["a"]) + [400, 300]
    out = np.array([math.sin(math.radians(t["a"])), -math.cos(math.radians(t["a"]))])
    for side in (1, -1):
        xy, kind = snap(frame, m, 0, t, (true + side * 3.5 * out).tolist())
        assert kind and np.linalg.norm(np.array(xy) - true) < 1.5, (side, kind, xy, true)      # the wire next to it: 15 px away
