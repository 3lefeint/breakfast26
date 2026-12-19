"""The first setup of the dart detection: the search for the board in a picture, the turn by the click on the 20, and the steps of the
setup session. The pictures are a board drawn from above and warped to a camera view."""
import math
import threading
import time

import cv2
import numpy as np
import pytest

from breakfast.detection import boardsearch, calibration, setup, worker
from breakfast.detection.geometry import BoardModel, board_pt

PX_PER_MM = 3.0
CENTER = 350


def top_view():
    """The board from above, 700 x 700 px: light and dark single fields (20 dark), duller rings in the same order, a dark surround."""
    img = np.full((700, 700), 12, np.uint8)
    for k in range(20):
        a0, a1 = 18 * k - 9, 18 * k + 9
        for r0, r1, ring in ((16, 99, False), (99, 107, True), (107, 162, False), (162, 170, True)):
            shade = (30 if k % 2 == 0 else 225) if not ring else (70 if k % 2 == 0 else 160)       # the rings are red and green: duller, same order
            pts = [board_pt(r0, a) for a in np.linspace(a0, a1, 6)] + [board_pt(r1, a) for a in np.linspace(a1, a0, 6)]
            poly = np.array([[CENTER + x * PX_PER_MM, CENTER - y * PX_PER_MM] for x, y in pts], np.int32)
            cv2.fillPoly(img, [poly], int(shade))
    cv2.circle(img, (CENTER, CENTER), int(15.9 * PX_PER_MM), 120, -1)
    return img


def camera_view(quad, size=(800, 600)):
    """The board picture seen from a camera: returns (BGR picture, board millimetres to pixels)."""
    src = np.float32([[0, 0], [700, 0], [700, 700], [0, 700]])
    Hview = cv2.getPerspectiveTransform(src, np.float32(quad))
    picture = cv2.warpPerspective(top_view(), Hview, size, borderValue=10)
    picture = cv2.GaussianBlur(picture, (0, 0), 1.2)
    Htop = np.array([[PX_PER_MM, 0, CENTER], [0, -PX_PER_MM, CENTER], [0, 0, 1.0]])
    return cv2.cvtColor(picture, cv2.COLOR_GRAY2BGR), Hview @ Htop


QUAD = [[190, 150], [610, 140], [680, 480], [120, 470]]          # a view from the side and a little to one side


@pytest.fixture(scope="module")
def view():
    return camera_view(QUAD)


def wires_error(H, truth):
    """Mean distance of the four reference points, for the best turn by a multiple of 18 degrees."""
    r = boardsearch.reference_points(truth)
    return min(float(np.linalg.norm(boardsearch.reference_points(boardsearch._turn(H, 18 * k)) - r, axis=1).mean()) for k in range(20))


def test_the_search_finds_a_board_without_a_model(view):
    """A board drawn from above is much simpler than a real one (nothing pins down its size), so only the place is checked here; on
    pictures of a real board the reference points came out within 2 to 5 pixels of a model made by hand."""
    picture, truth = view
    found = boardsearch.find_board(picture)
    assert found is not None
    assert boardsearch.is_board(found["score"], found["agree"])
    cx, cy = calibration.project(found["H"], np.array([[0.0, 0.0]]))[0]
    tx, ty = calibration.project(truth, np.array([[0.0, 0.0]]))[0]
    assert math.hypot(cx - tx, cy - ty) < 30


def test_the_click_on_the_20_turns_the_board_to_its_place(view):
    _, truth = view
    for turn in (0, 36, -90, 162, 18 * 7):                           # whichever of the 20 positions the search left
        H = boardsearch._turn(truth, turn)
        x, y = calibration.project(truth, np.array([board_pt(110, 0)]))[0]       # the middle of the 20, a little off
        fixed = boardsearch.turn_for_click(H, (x + 6, y + 4))
        assert float(np.linalg.norm(boardsearch.reference_points(fixed) - boardsearch.reference_points(truth), axis=1).mean()) < 1e-6


@pytest.mark.parametrize("make", [lambda: np.random.default_rng(0).integers(0, 255, (600, 800, 3), dtype=np.uint8),
                                  lambda: np.full((600, 800, 3), 5, np.uint8)])
def test_a_picture_without_a_board_finds_nothing(make):
    assert boardsearch.find_board(make()) is None


@pytest.mark.parametrize("score, agree, board", [(0.25, 1, True), (0.15, 2, True), (0.12, 3, True), (0.12, 2, False),
                                                 (0.05, 7, True), (0.03, 9, False)])
def test_a_clear_pattern_needs_no_agreeing_starts(score, agree, board):
    """On real pictures a board scores about 0.25 and a picture without one at most about 0.05; at 1280 pixels the starts of a clear
    board often end apart, so only a weak pattern has to be confirmed by them."""
    assert boardsearch.is_board(score, agree) is board


def test_the_drawing_marks_the_20(view):
    picture, truth = view
    plain, marked = boardsearch.draw(picture, truth), boardsearch.draw(picture, truth, marked=True)
    assert plain.shape == picture.shape
    assert not np.array_equal(plain, marked)


# ---------------------------------------------------------------------- the session


class Out:
    def __init__(self):
        self.messages = []

    def put(self, msg):
        self.messages.append(msg)


@pytest.fixture
def session(tmp_path, view):
    """A setup session on a folder of pictures as its three cameras."""
    picture, truth = view
    devices = []
    for i in range(3):
        folder = tmp_path / f"cam{i}"
        folder.mkdir()
        cv2.imwrite(str(folder / "0.jpg"), picture)
        devices.append(str(folder))
    s = setup.SetupSession({"devices": devices, "dir": str(tmp_path / "det")}, tmp_path / "det" / "calib_model.json", Out())
    deadline = time.time() + 5
    while len(s.cams.latest_frames()) < 3 and time.time() < deadline:
        time.sleep(0.05)
    yield s, truth
    s.cams.stop()


def wait(s):
    deadline = time.time() + 120
    while s.busy and time.time() < deadline:
        time.sleep(0.1)
    assert not s.busy


def test_the_steps_of_the_setup(session, monkeypatch):
    s, truth = session
    monkeypatch.setattr(boardsearch, "find_board", lambda frame, progress=None: {"H": boardsearch._turn(truth, 54), "score": 0.3, "agree": 9})
    st = s.status()
    assert st["mode"] == "setup" and st["board"]["status"] == "no_model" and st["setup"]["ready"] is False
    assert s.click(0, 100, 100) is False                           # nothing found yet
    assert s.search() is True
    wait(s)
    st = s.status()["setup"]
    assert [c["found"] for c in st["cameras"]] == [True, True, True] and st["problem"] is None
    assert s.fit() is True                                         # not every picture has its click: refused after the start
    wait(s)
    assert s.status()["setup"]["problem"]["kind"] == "not_ready"
    x, y = calibration.project(truth, np.array([board_pt(110, 0)]))[0]
    for c in range(3):
        assert s.click(c, float(x), float(y))
    st = s.status()["setup"]
    assert st["ready"] is True and all(c["clicked"] for c in st["cameras"])
    assert s.jpeg(0) is not None and s.jpeg(7) is None

    seen = {}

    def fake_fit(homographies, frames, progress=None):
        seen["H"] = homographies
        return BoardModel(homographies, None, (800, 600)), {"kept_search_result": []}

    monkeypatch.setattr(boardsearch, "fit_model", fake_fit)
    assert s.fit() is True
    wait(s)
    assert s.done.is_set() and s.model_path.exists()
    assert wires_error(seen["H"][0], truth) < 1e-6
    assert np.allclose(boardsearch.reference_points(seen["H"][0]), boardsearch.reference_points(truth), atol=1e-6)      # turned back by the click
    assert BoardModel.from_file(s.model_path).cams == [0, 1, 2]


def test_the_fit_starts_from_other_sizes_of_the_model_too(monkeypatch):
    """A model a tenth too small sits on the ring next to the right one: the search must start from larger and smaller ones too."""
    ref = np.array([[300.0, 200.0], [500.0, 220.0], [480.0, 400.0], [280.0, 380.0]])
    center = calibration.project(calibration.homography_from(ref), np.array([[0.0, 0.0]]))[0]
    target = center + (ref - center) * 1.1                           # where the board really is
    started = []
    corners = np.array([board_pt(170, a) for a in (9, 99, 189, 279)])
    monkeypatch.setattr(calibration, "score", lambda emap, H, radii: -float(np.abs(calibration.project(H, corners) - target).mean()))
    monkeypatch.setattr(calibration, "wire_map", lambda gray, sigma, k=1.0, bright=True: gray)
    monkeypatch.setattr(calibration, "_search_h", lambda gray, start, radii, scales, anchor=None, limit=None, k=1.0, bright=True: (started.append(start) or (start, 0.0)))
    frames = {0: np.zeros((600, 800, 3), np.uint8)}
    try:
        calibration.fit(frames, {0: ref}, {170.0: 170.0, 162.0: 162.0, 107.0: 107.0, 99.0: 99.0})
    except Exception:
        pass                                                         # the fine scales run on the fake maps: only the starts matter
    assert len(started) == calibration.STARTS_KEPT
    assert min(float(np.abs(st - target).mean()) for st in started) < 3.0        # a start at the 1.1 times larger model is among them


def test_a_camera_the_fit_moved_far_keeps_its_search_result(view, monkeypatch):
    _, truth = view
    frames = {0: view[0], 1: view[0]}
    homographies = {0: truth, 1: truth}
    moved = boardsearch._turn(truth, 5)
    fitted = BoardModel({0: moved, 1: moved}, None, (800, 600))
    monkeypatch.setattr(calibration, "calibrate", lambda model, f, progress=None, limit=None, fixed_radii=False: (fitted, {"moved_px": {"0": 3.0, "1": 15.9}}))
    monkeypatch.setattr(boardsearch, "pattern_score", lambda img, H: 1.0)        # the pattern does not object: only the length of the move
    model, report = boardsearch.fit_model(homographies, frames)
    assert report["kept_search_result"] == [1]
    assert np.allclose(model.H[0], moved) and np.allclose(model.H[1], truth)


def test_the_pictures_of_a_search_are_kept(session, monkeypatch):
    s, truth = session
    monkeypatch.setattr(boardsearch, "find_board", lambda frame, progress=None: {"H": truth, "score": 0.3, "agree": 9})
    s.search()
    wait(s)
    assert len(list((s.model_path.parent / "setup").glob("*-cam*.jpg"))) == 3


def test_a_second_job_is_refused_while_one_runs(session, monkeypatch):
    s, _ = session
    release = threading.Event()
    monkeypatch.setattr(boardsearch, "find_board", lambda frame, progress=None: release.wait(5) and None)
    assert s.search() is True
    assert s.search() is False
    release.set()
    wait(s)


def test_a_board_that_is_not_found_is_reported_per_camera(session, monkeypatch):
    s, _ = session
    monkeypatch.setattr(boardsearch, "find_board", lambda frame, progress=None: None)
    s.search()
    wait(s)
    assert s.status()["setup"]["problem"] == {"kind": "not_found", "cams": [0, 1, 2]}


def test_the_worker_sets_up_first_when_there_is_no_model(tmp_path, monkeypatch):
    calls = []
    model_file = tmp_path / "calib_model.json"

    def fake_setup(cfg, path, out):
        calls.append(path)
        model_file.write_text('{"H": {}}')

    monkeypatch.setattr(setup, "run_setup", fake_setup)
    monkeypatch.setattr(worker, "wait_for_model", lambda cfg, out, stop=None: True)

    class Stop(Exception):
        pass

    def no_worker(cfg, out):
        raise Stop

    monkeypatch.setattr(worker, "Worker", no_worker)
    with pytest.raises(Stop):
        worker.run({"model": str(model_file)}, Out())
    assert calls == [model_file]
    calls.clear()
    with pytest.raises(Stop):                                      # a model exists: no setup
        worker.run({"model": str(model_file)}, Out())
    assert calls == []


WIRES = {170.0: 170.0, 162.0: 160.5, 107.0: 107.0, 99.0: 97.5}          # where the ring wires of the drawn board are (mm): rings 9.5 mm wide


def board_with_wires(bright_wires):
    """A board seen from the front, 800 x 600 at 1.6 px/mm, drawn four times larger and shrunk: light and dark fields, duller rings,
    the black number ring outside 170 mm and wires 0.65 mm thick at `WIRES`. Bright wires have a dark band of 1 mm on the inner side of
    every ring wire, as under the board light; dark wires (a dim picture) have none."""
    s = 4 * 1.6
    img = np.full((2400, 3200), 15, np.uint8)
    pt = lambda r, a: [int(round(1600 + r * math.sin(math.radians(a)) * s)), int(round(1200 - r * math.cos(math.radians(a)) * s))]
    bounds = (15.9, WIRES[99.0], WIRES[107.0], WIRES[162.0], WIRES[170.0])
    for k in range(20):
        for i, (r0, r1) in enumerate(zip(bounds, bounds[1:])):
            ring = i in (1, 3)
            shade = (70 if k % 2 == 0 else 150) if ring else (40 if k % 2 == 0 else 200)
            a = np.linspace(18 * k - 9, 18 * k + 9, 12)
            cv2.fillPoly(img, [np.array([pt(r0, x) for x in a] + [pt(r1, x) for x in a[::-1]], np.int32)], shade)
    wire, width = (230, 0.65) if bright_wires else (10, 0.65)
    for r in WIRES.values():
        if bright_wires:
            cv2.circle(img, (1600, 1200), int(round((r - 0.83) * s)), 20, max(1, int(round(1.0 * s))))
        cv2.circle(img, (1600, 1200), int(round(r * s)), wire, max(1, int(round(width * s))))
    for k in range(20):
        cv2.line(img, pt(15.9, 9 + 18 * k), pt(WIRES[170.0], 9 + 18 * k), wire, max(1, int(round(width * s))))
    small = cv2.resize(img, (800, 600), interpolation=cv2.INTER_AREA)
    return cv2.cvtColor(small, cv2.COLOR_GRAY2BGR)


@pytest.mark.parametrize("bright_wires", [True, False])
def test_the_fit_puts_the_rings_on_the_wires_not_on_the_edges_next_to_them(bright_wires):
    """Next to a bright wire the dark band on its inner side and the black number ring are stronger edges than the wire: the fit must
    still put every ring on the middle of its wire, also with dark wires in a dim picture."""
    frame = board_with_wires(bright_wires)
    c = (1600 - 1.5) / 4, (1200 - 1.5) / 4                                     # the center of the drawing in the shrunk picture
    true = np.array([[c[0] + 170.0 * math.sin(math.radians(a)) * 1.6, c[1] - 170.0 * math.cos(math.radians(a)) * 1.6] for a in (9, 99, 189, 279)])
    nominal = {170.0: 170.0, 162.0: 162.0, 107.0: 107.0, 99.0: 99.0}
    start = true + [[3.0, -2.0], [-2.0, 2.0], [2.0, 3.0], [-3.0, -1.0]]
    gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
    assert calibration.wires_bright(gray, calibration.homography_from(true), nominal) is bright_wires
    ref, radii = calibration.fit({0: frame}, {0: start}, nominal)
    assert float(np.abs(np.array(ref[0]) - true).max()) < 0.6                   # the outer double wire: about a third of a mm
    for r in (162.0, 107.0, 99.0):
        assert abs(radii[r] - WIRES[r]) < 0.4, radii
