"""Plane height of the calibration: dart points are moved away from the camera by the height times cot(elevation)."""
import json
import math

import numpy as np
import pytest

from breakfast.detection import calibration, planeheight
from breakfast.detection.geometry import PLANE_HEIGHT, BoardModel


def _camera(azimuth_deg, elevation_deg, dist=600.0, f=700.0, size=(800, 600)):
    """3x4 projection of a pinhole camera in front of the board (board z = 0, z towards the player), below the board centre turned by
    `azimuth_deg`, looking at the centre from `elevation_deg` above the board plane."""
    a, e = math.radians(azimuth_deg), math.radians(elevation_deg)
    C = np.array([dist * math.cos(e) * math.sin(a), -dist * math.cos(e) * math.cos(a), dist * math.sin(e)])
    z = -C / np.linalg.norm(C)
    x = np.cross(z, [0.0, 0.0, 1.0])
    x /= np.linalg.norm(x)
    y = np.cross(z, x)
    R = np.stack([x, y, z])
    K = np.array([[f, 0, size[0] / 2], [0, f, size[1] / 2], [0, 0, 1.0]])
    return K @ np.column_stack([R, -R @ C])


def _project(P, pt):
    v = P @ np.array([pt[0], pt[1], pt[2], 1.0])
    return v[0] / v[2], v[1] / v[2]


def _model(cams, height=PLANE_HEIGHT):
    P = {c: _camera(az, el) for c, (az, el) in cams.items()}
    return BoardModel({c: p[:, [0, 1, 3]] for c, p in P.items()}, None, (800, 600), height), P


CAMS = {0: (0, 35), 1: (120, 30), 2: (240, 40)}


def test_near_side_is_picture_bottom():
    m, _ = _model({0: (0, 35)})
    assert m.to_pixel(0, 0, -100)[1] > m.to_pixel(0, 0, 100)[1]


@pytest.mark.parametrize("az,el", [(0, 35), (120, 30), (240, 40), (0, 60)])
def test_dart_point_undoes_the_plane_height(az, el):
    m, P = _model({0: (az, el)}, height=0.8)
    for x, y in ((0, 0), (40, 120), (-150, -30)):
        px = _project(P[0], (x, y, -0.8))
        if (x, y) == (0, 0):                                  # the elevation of the camera is the one at the centre
            assert math.dist(m.to_board(0, *px), (x, y)) == pytest.approx(0.8 / math.tan(math.radians(el)), rel=0.05)
        assert math.dist(m.dart_point(0, *px), (x, y)) < 0.1


def test_zero_height_is_the_plane():
    m, P = _model({0: (0, 35)}, height=0.0)
    px = _project(P[0], (30, 50, 0))
    assert m.dart_point(0, *px) == m.to_board(0, *px)


def test_estimate_finds_the_height():
    m, P = _model(CAMS)
    rng = np.random.default_rng(3)
    est = planeheight.Estimator()
    out = None
    for i in range(planeheight.EVERY):
        x, y = rng.uniform(-150, 150, 2)
        tips = {c: tuple(np.array(_project(P[c], (x, y, -0.7))) + rng.normal(0, 0.3, 2)) for c in CAMS}
        out = est.add(m, tips)
        if i < planeheight.EVERY - 1:
            assert out is None
    assert out == pytest.approx(0.7, abs=0.15)


def test_estimate_needs_three_cameras():
    m, P = _model(CAMS)
    est = planeheight.Estimator()
    for _ in range(planeheight.EVERY):
        assert est.add(m, {0: _project(P[0], (0, 50, -1)), 1: _project(P[1], (0, 50, -1))}) is None
    assert len(est.samples) == 0


def test_model_file_keeps_the_height(tmp_path):
    m, _ = _model(CAMS, height=0.65)
    path = tmp_path / "calib_model.json"
    path.write_text(json.dumps(m.to_json()))
    back = BoardModel.from_file(path)
    assert back.plane_height == 0.65
    assert back.resized({0: (640, 480)}).plane_height == 0.65
    assert calibration.adapt(back, {0: (640, 480)}, {})[0].plane_height == 0.65


def test_old_model_file_gets_the_default(tmp_path):
    m, _ = _model(CAMS)
    data = m.to_json()
    del data["plane_height"]
    path = tmp_path / "calib_model.json"
    path.write_text(json.dumps(data))
    assert BoardModel.from_file(path).plane_height == PLANE_HEIGHT


def test_save_plane_height_changes_only_the_height(tmp_path):
    m, _ = _model(CAMS)
    path = tmp_path / "calib_model.json"
    calibration.save(m, path, {"source": "test"})
    calibration.save(m, path, {"source": "test"})
    prev = path.with_suffix(".prev.json").read_text()
    before = json.loads(path.read_text())
    calibration.save_plane_height(path, 0.45)
    after = json.loads(path.read_text())
    assert after.pop("plane_height") == 0.45
    before.pop("plane_height")
    assert after == before
    assert path.with_suffix(".prev.json").read_text() == prev


def test_fit_points_keeps_the_height():
    m, _ = _model(CAMS, height=0.55)
    points = calibration.model_points(m)
    fitted, _ = calibration.fit_points(points, m)
    assert fitted.plane_height == 0.55


def test_worker_uses_and_saves_a_new_estimate(tmp_path):
    from types import SimpleNamespace
    from breakfast.detection.worker import Worker
    m, P = _model(CAMS)
    path = tmp_path / "calib_model.json"
    calibration.save(m, path, {"source": "test"})
    w = SimpleNamespace(uncalibrated=[], height=planeheight.Estimator(), detect=m, model=m, clips=None, model_path=path)
    rng = np.random.default_rng(5)
    for _ in range(planeheight.EVERY):
        x, y = rng.uniform(-150, 150, 2)
        tips = {c: {"px": list(_project(P[c], (x, y, -0.4)))} for c in CAMS}
        Worker._learn_height(w, SimpleNamespace(info={"tips": tips}))
        Worker._learn_height(w, SimpleNamespace(info={"tips": tips, "hidden": True}))     # not counted
    assert len(w.height.samples) == planeheight.EVERY
    assert m.plane_height == pytest.approx(0.4, abs=0.1)
    assert BoardModel.from_file(path).plane_height == m.plane_height
