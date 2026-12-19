"""Cameras at other resolutions (#231): a picture size per camera in the board model, the calibrations kept per camera and size, the
detection on pictures wider than 800 pixels, the sizes a camera offers, and auto calibrate that searches the board anew."""
import json
import math
import struct
import time

import cv2
import numpy as np
import pytest

from breakfast.detection import boardsearch, calibration, detector, devices, worker
from breakfast.detection.geometry import BoardModel, board_pt
from breakfast.detection.tracker import BoardTracker, Settings
from tests.test_detection import MATRIX, model, prepared, run, scene


def doubled(frames):
    return {c: cv2.resize(f, None, fx=2, fy=2, interpolation=cv2.INTER_LINEAR) for c, f in frames.items()}


def big_model():
    return model().resized({c: (1600, 1200) for c in range(3)})


# ---------------------------------------------------------------------- the model

def test_a_model_has_a_size_per_camera_and_reads_the_one_size_of_older_files(tmp_path):
    m = BoardModel({0: MATRIX, 1: MATRIX}, size={0: (1280, 720), 1: (800, 600)})
    assert m.sizes == {0: (1280, 720), 1: (800, 600)} and m.scale(0) == 1.6 and m.scale(1) == 1.0
    assert m.masks[0].shape == (720, 1280) and m.faces[1].shape == (600, 800)
    path = tmp_path / "m.json"
    path.write_text(json.dumps(m.to_json()))
    assert BoardModel.from_file(path).sizes == m.sizes
    path.write_text(json.dumps({"H": {"0": MATRIX}, "size": [640, 480]}))
    assert BoardModel.from_file(path).sizes == {0: (640, 480)}


def test_a_resized_model_puts_every_board_point_where_the_scaled_picture_has_it():
    m = model()
    big = m.resized({0: (1600, 1200)})
    for pt in ((0.0, 0.0), (100.0, -40.0)):
        x, y = m.to_pixel(0, *pt)
        assert np.allclose(big.to_pixel(0, *pt), (2 * x, 2 * y))
    assert big.sizes[0] == (1600, 1200) and big.sizes[1] == (800, 600)


# ---------------------------------------------------------------------- detection on wider pictures

def test_a_dart_is_found_in_the_same_field_in_a_picture_twice_as_wide():
    small = detector.locate(model(), prepared(scene()), prepared(scene([(0, 103)])))
    m = big_model()
    before = {c: detector.prepare(f, 2.0) for c, f in doubled(scene()).items()}
    after = {c: detector.prepare(f, 2.0) for c, f in doubled(scene([(0, 103)])).items()}
    big = detector.locate(m, before, after)
    assert big["field"] == small["field"] == "T20"
    assert math.dist((big["x"], big["y"]), (small["x"], small["y"])) < 2.0
    assert all(tip["area"] > 3 * small["tips"][c]["area"] for c, tip in big["tips"].items())        # the blob is about four times as big


def test_the_tracker_counts_and_takes_out_darts_on_pictures_twice_as_wide():
    tr = BoardTracker(big_model(), Settings())
    events, t = run(tr, [doubled(scene()) for _ in range(20)])
    assert [e.kind for e in events] == ["baseline"]
    events, t = run(tr, [doubled(scene([(0, 103)])) for _ in range(14)], start=t)
    assert [e.kind for e in events] == ["dart"] and events[0].throw["segment"]["name"] == "T20"
    events, t = run(tr, [doubled(scene([(0, 103), (60, 60)])) for _ in range(14)], start=t)
    assert [e.kind for e in events] == ["dart"] and tr.count == 2
    events, t = run(tr, [doubled(scene()) for _ in range(20)], start=t)
    assert [e.kind for e in events] == ["takeout"] and tr.count == 0


def test_the_pixel_values_grow_with_the_picture():
    assert detector.odd(5 * 1.0) == 5 and detector.odd(5 * 1.6) == 9 and detector.odd(3 * 1.6) == 5
    assert detector.px(1, 1.6) == 2 and detector.px(15, 1.0) == 15 and detector.px(0, 2.0) == 0


# ---------------------------------------------------------------------- calibrations per camera and size

def test_a_saved_calibration_is_kept_per_camera_and_size_and_comes_back(tmp_path):
    path = tmp_path / "calib_model.json"
    m = model()
    calibration.save(m, path, points={0: {"center": [1, 2]}}, edited={"0": ["center"]})
    store = calibration.load_store(path)
    assert set(store) == {0, 1, 2} and set(store[0]) == {"800x600"} and store[0]["800x600"]["points"] == {"center": [1, 2]}
    wide = m.resized({0: (1280, 720)})
    shifted = BoardModel({**wide.H, 0: wide.H[0] @ np.array([[1, 0, 3], [0, 1, 0], [0, 0, 1]])}, wide.radii, wide.sizes)
    calibration.save(shifted, path)                                     # camera 1 calibrated at 1280 x 720
    store = calibration.load_store(path)
    assert set(store[0]) == {"800x600", "1280x720"}
    back, missing = calibration.adapt(BoardModel.from_file(path), {0: (800, 600), 1: (800, 600), 2: (800, 600)}, store)
    assert missing == [] and calibration.same_matrix(back.H[0], m.H[0])
    assert calibration.kept_points(store, back) == {0: ({"center": [1, 2]}, ["center"])}
    again, missing = calibration.adapt(back, {0: (1280, 720), 1: (800, 600), 2: (800, 600)}, store)
    assert missing == [] and calibration.same_matrix(again.H[0], shifted.H[0])


def test_a_size_without_a_calibration_starts_from_the_old_one_scaled_and_is_reported():
    m = model()
    new, missing = calibration.adapt(m, {0: (1600, 1200), 1: (800, 600), 2: (800, 600)}, {})
    assert missing == [0] and new.sizes[0] == (1600, 1200)
    assert np.allclose(new.to_pixel(0, 0.0, 0.0), 2 * np.array(m.to_pixel(0, 0.0, 0.0)))


# ---------------------------------------------------------------------- the sizes a camera offers

def test_the_resolutions_come_from_the_config_with_800_by_600_for_the_rest():
    assert devices.sizes({}) == [(800, 600)] * 3
    assert devices.sizes({"resolutions": ["1280x720", "bad"]}) == [(1280, 720), (800, 600), (800, 600)]
    assert devices.sizes({"width": 640, "height": 480}) == [(640, 480)] * 3
    assert devices.valid_resolutions(["1280x720", "800x600", "640x480"])
    assert not devices.valid_resolutions(["1280x720", "800x600"]) and not devices.valid_resolutions(["1280x720", "x", "1x1"])
    assert devices.detect_full({"detect_full": True}) and not devices.detect_full({"detect_full": "yes"})


def test_the_sizes_a_camera_offers_are_those_it_gives_at_30_pictures_a_second(tmp_path):
    sizes = [(640, 480), (1280, 720), (1920, 1080)]
    fps = {(640, 480): [30, 15], (1280, 720): [30], (1920, 1080): [10, 5]}

    def ioctl(fd, request, buf):
        if request == devices._ENUM_FRAMESIZES:
            i = struct.unpack_from("<I", buf)[0]
            if i >= len(sizes):
                raise OSError(22, "end")
            struct.pack_into("<III", buf, 8, devices._FRMSIZE_DISCRETE, *sizes[i])
        else:
            i, _, w, h = struct.unpack_from("<IIII", buf)
            if i >= len(fps[(w, h)]):
                raise OSError(22, "end")
            struct.pack_into("<III", buf, 16, devices._FRMIVAL_DISCRETE, 1, fps[(w, h)][i])

    node = tmp_path / "1.1.1"
    node.write_text("")
    assert devices.formats(str(node), ioctl) == ["640x480", "1280x720"]
    assert devices.formats(str(tmp_path / "gone")) is None


# ---------------------------------------------------------------------- auto calibrate: where the 20 is

def turned(H, deg):
    return boardsearch._turn(H, deg)


def test_the_model_from_before_tells_where_the_20_is_also_at_another_size():
    H = np.array(MATRIX, float)
    big = np.diag([2.0, 2.0, 1.0]) @ H                                     # the board in pictures of 1600 x 1200
    found = turned(big, 54.0)                                              # the search knows the board up to a multiple of 18 degrees
    back, sure = boardsearch.turn_like(found, H, (800, 600), (1600, 1200))
    assert sure
    twenty = np.array([board_pt(135, 0)])
    assert np.allclose(calibration.project(back, twenty), calibration.project(big, twenty), atol=1e-3)


def test_a_camera_that_was_turned_half_a_sector_needs_a_click():
    H = np.array(MATRIX, float)
    _, sure = boardsearch.turn_like(H, turned(H, 9.0), (800, 600), (800, 600))
    assert not sure


def test_a_camera_whose_board_moved_far_needs_a_click():
    H = np.array(MATRIX, float)
    away = np.array([[1, 0, 250], [0, 1, 0], [0, 0, 1]], float) @ H
    _, sure = boardsearch.turn_like(H, away, (800, 600), (800, 600))
    assert not sure


# ---------------------------------------------------------------------- the worker

@pytest.fixture
def folders(tmp_path):
    """Three folder cameras with pictures of 1280 x 720 and a saved model made for 800 x 600."""
    paths = []
    for c in range(3):
        d = tmp_path / f"cam{c}"
        d.mkdir()
        cv2.imwrite(str(d / "0001.jpg"), np.full((720, 1280, 3), 90, np.uint8))
        paths.append(str(d))
    base = tmp_path / "det"
    base.mkdir()
    (base / "calib_model.json").write_text(json.dumps(model().to_json()))
    return {"devices": paths, "dir": str(base), "diag_port": 0, "clips": {"enabled": False}}


class Out:
    def __init__(self):
        self.messages = []

    def put(self, msg):
        self.messages.append(msg)


def wait_for(cond, seconds=10.0):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if cond():
            return True
        time.sleep(0.02)
    return False


def test_a_camera_without_a_calibration_for_its_size_pauses_the_detection(folders):
    w = worker.Worker(folders, Out())
    try:
        assert w.uncalibrated == [0, 1, 2] and w.model.sizes[0] == (1280, 720)
        assert w.detect.sizes[0] == (800, 450)                              # the darts are looked for in the picture made 800 wide
        st = w.status()
        assert st["board"]["status"] == "uncalibrated" and st["uncalibrated"][0] == {"cam": 0, "size": [1280, 720]}
        assert w._send_status() is False and w.out.messages[-1]["status"] == "uncalibrated"
    finally:
        w.cams.stop()


def test_the_calibration_kept_for_a_size_is_used_and_full_detection_keeps_the_size(folders):
    m = model().resized({c: (1280, 720) for c in range(3)})
    calibration.remember(worker.model_path(folders), m)
    w = worker.Worker({**folders, "detect_full": True}, Out())
    try:
        assert w.uncalibrated == [] and w.detect.sizes[0] == (1280, 720) and w.status()["board"]["status"] != "uncalibrated"
    finally:
        w.cams.stop()


def test_auto_calibrate_waits_for_the_click_on_the_20_where_the_model_does_not_tell_it(folders, monkeypatch):
    H = np.diag([1.6, 1.2, 1.0]) @ np.array(MATRIX, float)               # the board at 1280 x 720 where the old model has it
    real = turned(H, 9.0)                                                # camera 2 was turned by half a sector
    found = {0: H, 1: turned(real, 36.0), 2: H}                          # the search knows the board up to a multiple of 18 degrees
    calls = iter(range(3))
    monkeypatch.setattr(boardsearch, "find_board", lambda frame, progress=None: {"H": found[next(calls)], "score": 1.0, "agree": 9})
    fitted = {}

    def fit_model(homographies, frames, progress=None):
        fitted.update(homographies)
        return BoardModel(homographies, None, {c: (f.shape[1], f.shape[0]) for c, f in frames.items()}), {"kept_search_result": []}

    monkeypatch.setattr(boardsearch, "fit_model", fit_model)
    w = worker.Worker(folders, Out())
    try:
        w.calibrate()
        assert wait_for(lambda: w.pending is not None and w.pending["need"])
        assert w.pending["need"] == [1] and w.status()["calibrate"] == {"click": [1]} and w.busy == "calibration"
        assert w.click(0, 1, 1) is False                                  # camera 1 needs no click
        x, y = calibration.project(real, np.array([board_pt(135, 0)]))[0]
        assert w.click(1, float(x), float(y)) is True
        assert wait_for(lambda: w.busy is None)
        assert w.uncalibrated == [] and w.model.sizes[1] == (1280, 720)
        assert set(calibration.load_store(w.model_path)[1]) == {"1280x720"}
        twenty = calibration.project(fitted[1], np.array([board_pt(135, 0)]))[0]
        assert math.dist(twenty, (x, y)) < 1.0
    finally:
        w.cams.stop()


def single_camera_setup(folders, monkeypatch):
    """A worker with a calibration at 1280 x 720; the search finds camera 2 moved by 6 pixels. Returns (worker, the calls of the fit)."""
    m = model().resized({c: (1280, 720) for c in range(3)})
    calibration.remember(worker.model_path(folders), m)
    calibration.save(m, worker.model_path(folders))
    moved = np.array([[1, 0, 6.0], [0, 1, 0], [0, 0, 1]]) @ m.H[1]
    searched = []
    monkeypatch.setattr(boardsearch, "find_board", lambda frame, progress=None: searched.append(frame.shape) or {"H": moved, "score": 1.0, "agree": 9})
    calls = []

    def fit_model(homographies, frames, progress=None, radii=None):
        calls.append({"cams": sorted(homographies), "radii": radii})
        return BoardModel(homographies, radii, {c: (f.shape[1], f.shape[0]) for c, f in frames.items()}), {"kept_search_result": []}

    monkeypatch.setattr(boardsearch, "fit_model", fit_model)
    w = worker.Worker(folders, Out())
    w.model.radii[162.0] = 161.0                                         # radii of the model in use that a fit of one camera keeps
    return w, m, moved, calls, searched


def test_auto_calibrate_of_one_camera_keeps_the_other_cameras_and_the_radii(folders, monkeypatch):
    w, m, moved, calls, searched = single_camera_setup(folders, monkeypatch)
    try:
        assert w.calibrate(cam=1) is True
        assert wait_for(lambda: w.busy is None)
        assert len(searched) == 1 and calls == [{"cams": [1], "radii": w.model.radii}]
        assert np.allclose(w.model.H[0], m.H[0]) and np.allclose(w.model.H[2], m.H[2]) and np.allclose(w.model.H[1], moved)
        assert w.model.radii[162.0] == 161.0
        assert w._reference_due == {1}                                   # only camera 2 gets a new drift reference
        assert "camera 2 done" in w.notes[-1]["text"]
        assert np.allclose(BoardModel.from_file(w.model_path).H[1], moved)
    finally:
        w.cams.stop()


def test_auto_calibrate_of_one_camera_in_the_fine_adjustment_moves_only_its_points(folders, monkeypatch):
    w, m, moved, calls, _ = single_camera_setup(folders, monkeypatch)
    try:
        w.move_point(0, "center", [640.0, 300.0])                        # a point of camera 1 set by hand
        before = {c: dict(p) for c, p in w.points.items()}
        assert w.calibrate(preview=True, cam=1) is True
        assert wait_for(lambda: w.busy is None)
        assert w.points[0] == before[0] and w.edited["0"] == ["center"] and w.points[2] == before[2]
        assert w.points[1] != before[1] and w.edited["1"] == [] and w.dirty
        assert np.allclose(w.model.H[1], m.H[1])                         # nothing is saved yet
    finally:
        w.cams.stop()


def test_auto_calibrate_of_one_camera_waits_for_an_empty_board(folders, monkeypatch):
    w, *_ = single_camera_setup(folders, monkeypatch)
    try:
        w.tracker.count = 1
        assert w.calibrate(cam=1) is False and w.busy is None
        assert w.calibrate(cam=5) is False
    finally:
        w.cams.stop()


def test_auto_calibrate_can_be_cancelled_while_it_waits_for_a_click(folders, monkeypatch):
    H = np.diag([1.6, 1.2, 1.0]) @ np.array(MATRIX, float)
    monkeypatch.setattr(boardsearch, "find_board", lambda frame, progress=None: {"H": boardsearch._turn(H, 9.0), "score": 1.0, "agree": 9})
    w = worker.Worker(folders, Out())
    try:
        w.calibrate()
        assert wait_for(lambda: w.pending is not None and w.pending["need"])
        assert w.cancel_calibration() is True and w.busy is None and w.pending is None and w.uncalibrated == [0, 1, 2]
    finally:
        w.cams.stop()


def test_a_board_that_is_not_found_ends_auto_calibrate_with_a_note(folders, monkeypatch):
    monkeypatch.setattr(boardsearch, "find_board", lambda frame, progress=None: None)
    w = worker.Worker(folders, Out())
    try:
        w.calibrate()
        assert wait_for(lambda: w.busy is None and any("not found" in n["text"] for n in w.notes))
        assert w.pending is None
    finally:
        w.cams.stop()


def test_new_camera_settings_restart_the_worker_at_once():
    from breakfast.detection import source

    class Proc:
        alive = True

        def is_alive(self):
            return self.alive

        def terminate(self):
            self.alive = False

    s = source.CameraSource({"ports": ["1.1.1", "1.1.2", "1.1.3"]}, lambda d: None, lambda ok: None)
    s._proc = Proc()
    s.restart({"resolutions": ["1280x720", "800x600", "800x600"]})
    assert s.cfg["resolutions"][0] == "1280x720" and s._again and not s._proc.alive
