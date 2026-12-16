"""The dart detection on synthetic pictures: a textured background and dark bars as darts, three cameras with the same view."""
import math

import cv2
import numpy as np
import pytest

from breakfast.detection import detector
from breakfast.detection.geometry import BoardModel
from breakfast.detection.tracker import BoardTracker, Settings

W, H = 800, 600
MATRIX = [[1.6, 0, 400], [0, -1.6, 330], [0, 0, 1]]           # board mm -> pixel: 1.6 px per mm, center at (400, 330)
RNG = np.random.default_rng(7)


def model():
    return BoardModel({0: MATRIX, 1: MATRIX, 2: MATRIX}, size=(W, H))


def background():
    img = RNG.normal(128, 25, (H // 8, W // 8)).astype(np.float32)
    img = cv2.resize(img, (W, H), interpolation=cv2.INTER_CUBIC)
    return cv2.cvtColor(np.clip(img, 0, 255).astype(np.uint8), cv2.COLOR_GRAY2BGR)


BACKGROUNDS = {c: background() for c in range(3)}
# Sensor noise drawn from a bank built once: drawing it per picture cost about 80 ms per scene.
NOISE_BANK = RNG.standard_normal((6, H, W, 3), dtype=np.float32)


def scene(darts=(), hand=False, noise=2.0):
    """The three pictures of the board with darts at the given board points (mm)."""
    out = {}
    for c in range(3):
        img = BACKGROUNDS[c].copy()
        for x, y in darts:
            px, py = int(400 + 1.6 * x), int(330 - 1.6 * y)
            cv2.line(img, (px, py - 4), (px, py - 120), (15, 15, 15), 7)
        if hand is True or (hand and c in hand):
            cv2.rectangle(img, (200, 50), (500, 300), (60, 90, 200), -1)
        frame = img.astype(np.float32) + NOISE_BANK[RNG.integers(len(NOISE_BANK))] * np.float32(noise)
        out[c] = np.clip(frame, 0, 255).astype(np.uint8)
    return out


@pytest.fixture(autouse=True)
def _same_noise_draws_for_every_test():
    """Each test draws its noise from the same seed, so its result does not depend on the tests that ran before it."""
    global RNG
    RNG = np.random.default_rng(7)


def prepared(frames):
    return {c: detector.prepare(f) for c, f in frames.items()}


@pytest.mark.parametrize("point,field", [((0, 103), "T20"), ((0, 166), "D20"), ((0, 130), "S20"), ((0, 0), "50"),
                                         ((103 * 0.309, 103 * 0.951), "T1")])
def test_locate_finds_the_field(point, field):
    m = model()
    result = detector.locate(m, prepared(scene()), prepared(scene([point])))
    assert result["field"] == field
    assert result["cams"] == 3


def test_locate_none_without_a_dart():
    assert detector.locate(model(), prepared(scene()), prepared(scene())) is None


def test_locate_outside_is_a_miss():
    # 195 mm from the center: beyond the 190 mm off-board limit, and the tip is still in the picture (at 200 mm the tip is not found)
    result = detector.locate(model(), prepared(scene()), prepared(scene([(0, 195)])))
    assert result["field"] == "0"
    assert detector.to_throw(result)["segment"]["multiplier"] == 0


def test_throw_has_the_shape_of_the_board_manager():
    result = detector.locate(model(), prepared(scene()), prepared(scene([(0, 103)])))
    throw = detector.to_throw(result)
    assert throw["segment"] == {"name": "T20", "number": 20, "bed": "Triple", "multiplier": 3}
    assert abs(throw["coords"]["y"] - 103 / 170) < 0.03 and abs(throw["coords"]["x"]) < 0.03


def run(tracker, frames_list, dt=0.05, start=0.0):
    events, t = [], start
    for frames in frames_list:
        events += tracker.feed(t, frames)
        t += dt
    return events, t


def test_tracker_follows_three_darts_and_the_takeout():
    tr = BoardTracker(model(), Settings())
    events, t = run(tr, [scene() for _ in range(20)])
    assert [e.kind for e in events] == ["baseline"]
    darts = [(0, 103), (50, 100), (-60, 150)]
    got = []
    for i in range(3):
        steps = [scene(darts[:i]) , scene(darts[:i], hand=True), scene(darts[:i + 1])] + [scene(darts[:i + 1]) for _ in range(12)]
        events, t = run(tr, steps, start=t)
        got += [e for e in events if e.kind == "dart"]
    assert [e.count for e in got] == [1, 2, 3]
    assert all(set(e.info["timing"]) == {"moving_s", "still_s", "work_ms"} and e.info["timing"]["still_s"] >= tr.s.settle_s for e in got)
    assert [e.throw["segment"]["name"] for e in got] == ["T20", detector.to_throw(detector.locate(model(), prepared(scene()), prepared(scene([darts[1]]))))["segment"]["name"], got[2].throw["segment"]["name"]]
    assert tr.status == "takeout"
    events, t = run(tr, [scene(darts, hand=True)] + [scene() for _ in range(12)], start=t)
    assert [e.kind for e in events] == ["takeout"]
    assert tr.count == 0 and tr.status == "ready"


def test_tracker_pulling_one_dart_is_not_a_new_dart():
    tr = BoardTracker(model(), Settings())
    events, t = run(tr, [scene() for _ in range(20)])
    darts = [(0, 103), (50, 100)]
    for i in range(2):
        events, t = run(tr, [scene(darts[:i + 1]) for _ in range(14)], start=t)
        assert events and events[0].kind == "dart"
    events, t = run(tr, [scene(darts[1:], hand=True)] + [scene(darts[1:]) for _ in range(14)], start=t)
    assert [e.kind for e in events] == ["removed"]
    assert tr.count == 1


def test_tracker_keeps_the_pulled_darts_for_a_late_correction():
    tr = BoardTracker(model(), Settings())
    events, t = run(tr, [scene() for _ in range(20)])
    darts = [(0, 103), (50, 100)]
    for i in range(2):
        events, t = run(tr, [scene(darts[:i + 1]) for _ in range(14)], start=t)
    counted = [th["coords"] for th in tr.throws]
    events, t = run(tr, [scene(darts[1:], hand=True)] + [scene(darts[1:]) for _ in range(14)], start=t)
    assert [e.kind for e in events] == ["removed"] and [th["coords"] for th in tr.gone] == counted[:1]
    events, t = run(tr, [scene(darts[1:], hand=True)] + [scene() for _ in range(14)], start=t)
    assert [e.kind for e in events] == ["takeout"] and [th["coords"] for th in tr.gone] == counted
    tr.gone = [{"n": i} for i in range(20)]
    tr._forget([{"n": 20}])
    assert len(tr.gone) == 12 and tr.gone[-1] == {"n": 20}


def shifted(frames, dx=1, dy=1):
    """The pictures of a board that moved a little (pulling the darts does that)."""
    return {c: np.roll(np.roll(f, dy, axis=0), dx, axis=1) for c, f in frames.items()}


def test_the_empty_board_check_allows_a_board_that_moved_a_little():
    m = model()
    hp = {c: detector.highpass(p) for c, p in prepared(scene()).items()}
    moved = {c: detector.highpass(p) for c, p in prepared(shifted(scene())).items()}
    dart = {c: detector.highpass(p) for c, p in prepared(scene([(0, 103)])).items()}
    assert all(detector.empty_change(m.faces[c], hp[c], moved[c]) < Settings().empty_area for c in m.cams)
    assert all(detector.empty_change(m.faces[c], hp[c], dart[c]) >= Settings().empty_area for c in m.cams)


def test_tracker_sees_the_takeout_when_pulling_moved_the_board_and_a_dart_beside_it_goes_too():
    tr = BoardTracker(model(), Settings())
    events, t = run(tr, [scene() for _ in range(20)])
    darts = [(0, 103), (50, 100)]
    for i in range(2):
        events, t = run(tr, [scene(darts[:i + 1]) for _ in range(14)], start=t)
    beside = {"segment": {"name": "M20"}, "coords": {"x": 0.0, "y": 1.2}, "detection": {"outside": True}}
    tr.throws.append(beside)
    tr.sup0.append({})
    tr.count += 1
    events, t = run(tr, [scene(darts, hand=True)] + [shifted(scene()) for _ in range(14)], start=t)
    assert [e.kind for e in events] == ["takeout"] and tr.count == 0 and tr.gone[-1] is beside


def test_a_dart_that_does_not_show_on_the_board_face_is_no_takeout():
    tr = BoardTracker(model(), Settings())
    events, t = run(tr, [scene() for _ in range(20)])
    tr.throws.append({"segment": {"name": "M20"}, "coords": {"x": 0.0, "y": 1.15}, "detection": {}})   # a dart high in the number ring
    tr.sup0.append({})
    tr.count = 1
    empty = {c: detector.highpass(p) for c, p in prepared(scene()).items()}
    assert not tr._face_empty(empty)
    tr._face_seen = True                                          # a dart that showed on the face: its going is a takeout
    assert tr._face_empty(empty)


def test_tracker_ignores_a_hand_that_goes_away_again():
    tr = BoardTracker(model(), Settings())
    events, t = run(tr, [scene() for _ in range(20)])
    events, t = run(tr, [scene(hand=True)] * 3 + [scene() for _ in range(14)], start=t)
    assert events == [] and tr.count == 0


def test_tracker_waits_while_a_hand_stays_in_the_picture():
    tr = BoardTracker(model(), Settings())
    events, t = run(tr, [scene() for _ in range(20)])
    events, t = run(tr, [scene(hand=True) for _ in range(80)], start=t)          # a hand that holds still for four seconds
    assert events == [] and tr.count == 0 and tr.status == "blocked"
    events, t = run(tr, [scene() for _ in range(14)], start=t)
    assert [e.kind for e in events] == ["blocked"] and tr.count == 0 and tr.status == "ready"
    assert events[0].info["seconds"] >= 3 and events[0].after
    events, t = run(tr, [scene([(0, 103)]) for _ in range(14)], start=t)
    assert [e.kind for e in events] == ["dart"]


def test_a_dart_is_counted_while_an_arm_covers_one_camera():
    tr = BoardTracker(model(), Settings())
    events, t = run(tr, [scene() for _ in range(20)])
    events, t = run(tr, [scene([(0, 103)], hand=(1,)) for _ in range(14)], start=t)
    assert [e.kind for e in events] == ["dart"] and tr.count == 1
    assert events[0].throw["detection"]["cams"] == 2 and events[0].throw["detection"]["uncertain"]
    assert tr.status != "blocked"


def test_a_block_that_is_taken_as_it_is_is_logged_with_its_trace():
    tr = BoardTracker(model(), Settings())
    events, t = run(tr, [scene() for _ in range(20)])
    events, t = run(tr, [scene(hand=True) for _ in range(400)], start=t)
    kinds = [e.kind for e in events]
    assert "blocked" in kinds and "unclear" in kinds and tr.status == "ready"
    b = next(e for e in events if e.kind == "blocked")
    assert b.info["accepted"] and b.info["looks"] == tr.s.patience and b.info["peak"] and b.info["trace"] and b.before and b.after


def test_a_short_block_is_not_logged_but_the_state_goes_back():
    tr = BoardTracker(model(), Settings(block_log_s=60.0))
    events, t = run(tr, [scene() for _ in range(20)])
    events, t = run(tr, [scene(hand=True) for _ in range(80)], start=t)
    assert tr.status == "blocked"
    events, t = run(tr, [scene() for _ in range(14)], start=t)
    assert events == [] and tr.status == "ready"


def test_tracker_drops_a_counted_dart_that_is_not_there():
    tr = BoardTracker(model(), Settings())
    events, t = run(tr, [scene() for _ in range(20)])
    darts = [(0, 103), (50, 100)]
    events, t = run(tr, [scene(darts[:1]) for _ in range(14)], start=t)
    events, t = run(tr, [scene(darts) for _ in range(14)], start=t)
    assert tr.count == 2
    tr.throws.append(tr.throws[0] | {"coords": {"x": -0.5, "y": -0.5}})          # a phantom the picture does not show
    tr.sup0.append(tr.sup0[0])
    tr.count = 3
    events, t = run(tr, [scene(darts, hand=True)] + [scene(darts) for _ in range(14)], start=t)       # the next movement at the board
    assert tr.count == 2
    events2, t = run(tr, [scene(darts[:1], hand=True)] + [scene(darts[:1]) for _ in range(14)], start=t)
    assert tr.count == 1


def test_tracker_a_pushed_dart_is_not_a_new_dart():
    tr = BoardTracker(model(), Settings())
    events, t = run(tr, [scene() for _ in range(20)])
    events, t = run(tr, [scene([(0, 103)]) for _ in range(14)], start=t)
    assert tr.count == 1
    events, t = run(tr, [scene([(4, 106)], hand=True)] + [scene([(4, 106)]) for _ in range(14)], start=t)       # the same dart, 5 mm further
    assert tr.count == 1 and [e.kind for e in events] == ["moved"]


def test_tracker_a_dart_next_to_a_counted_one_is_a_new_dart():
    tr = BoardTracker(model(), Settings())
    events, t = run(tr, [scene() for _ in range(20)])
    events, t = run(tr, [scene([(0, 103)]) for _ in range(14)], start=t)
    tr.sup0[0] = {0: 0.3, 1: 0.3, 2: 0.3}                  # the synthetic pictures saturate the support; real darts give 0.2 to 0.7
    tr._support_of = lambda x, y, hp: {0: 0.6, 1: 0.6, 2: 0.6}       # and a second body next to it doubles it
    events, t = run(tr, [scene([(0, 103), (6, 104)], hand=True)] + [scene([(0, 103), (6, 104)]) for _ in range(14)], start=t)
    assert tr.count == 2 and [e.kind for e in events] == ["dart"]


def test_tracker_reset_takes_the_next_picture_as_the_empty_board():
    tr = BoardTracker(model(), Settings())
    events, t = run(tr, [scene() for _ in range(20)])
    events, t = run(tr, [scene([(0, 103)]) for _ in range(14)], start=t)
    assert tr.count == 1
    tr.reset()
    assert tr.count == 0 and tr.throws == [] and tr.sup0 == []
    events, t = run(tr, [scene([(0, 103)]) for _ in range(14)], start=t)       # the dart is still in the board: it is part of the "empty" picture now
    assert [e.kind for e in events] == ["baseline"] and tr.count == 0


def test_clips_are_recorded_during_movement_and_replay_to_the_same_events(tmp_path):
    from breakfast.detection.clips import ClipRecorder
    from breakfast.detection.replay import replay_clip
    m = model()
    rec = ClipRecorder(tmp_path, rate=20.0, pre_s=0.5, post_s=0.5, max_gb=1.0)
    tr = BoardTracker(m, Settings())
    live, t = [], 0.0
    for frames in [scene() for _ in range(20)] + [scene([(0, 103)], hand=True)] + [scene([(0, 103)]) for _ in range(30)]:
        ev = tr.feed(t, frames)
        live += ev
        rec.offer(t, frames, tr.moving, {"count": tr.count, "status": tr.status})
        t += 0.05
    rec.close()                                                       # waits for the writer thread
    clips = sorted(tmp_path.glob("session-*/clip-*"))
    assert clips and (clips[0] / "clip.json").exists()
    # replay: the clip starts on the empty board, so a fresh tracker finds the same dart
    events, _ = replay_clip(m, clips[0])
    assert [e.kind for e in events if e.kind == "dart"] == ["dart"]
    assert [e.kind for e in live if e.kind == "dart"] == ["dart"]


def test_a_dart_next_to_a_wire_is_marked_uncertain_and_one_in_the_middle_is_not():
    for point, uncertain in (((0, 130), False), ((0, 99.4), True)):         # the middle of the single, 0.4 mm over the inner edge of the triple
        tr = BoardTracker(model(), Settings())
        events, t = run(tr, [scene() for _ in range(20)])
        events, t = run(tr, [scene([point]) for _ in range(14)], start=t)
        dart = [e for e in events if e.kind == "dart"][0]
        assert dart.throw["detection"]["uncertain"] is uncertain, dart.throw["detection"]


def test_a_dart_just_off_the_board_is_marked_uncertain_and_one_further_off_is_not():
    for point, uncertain in (((0, 171.0), True), ((-170, 60), False)):       # 1 mm outside the double, 10 mm outside it and next to a wire (the wires do not count out there)
        tr = BoardTracker(model(), Settings())
        events, t = run(tr, [scene() for _ in range(20)])
        events, t = run(tr, [scene([point]) for _ in range(14)], start=t)
        dart = [e for e in events if e.kind == "dart"][0]
        assert dart.throw["segment"]["multiplier"] == 0 and dart.throw["detection"]["uncertain"] is uncertain, dart.throw["detection"]


def test_the_calibration_reports_its_progress():
    from breakfast.detection import calibration
    m = model()
    frames = {c: scene()[c] for c in range(3)}
    steps = []
    calibration.fit(frames, calibration.reference_points(m), m.radii, lambda f, text: steps.append((f, text)))
    fractions = [f for f, _ in steps]
    assert fractions == sorted(fractions) and fractions[0] == 0.0 and 0.6 <= fractions[-1] < 1.0
    assert "camera 1" in steps[0][1] and "fine adjustment" in steps[-1][1]


def test_the_17_points_fit_back_to_the_same_model_and_follow_a_moved_point():
    from breakfast.detection import calibration
    m = model()
    pts = calibration.model_points(m)
    assert len(pts[0]) == 17 and "center" in pts[0] and "99@189" in pts[2]
    same, report = calibration.fit_points(pts, m)
    assert max(report["rms_px"].values()) < 0.05 and abs(same.to_pixel(1, 30, 40)[0] - m.to_pixel(1, 30, 40)[0]) < 0.2
    pts[0]["162@99"] = [pts[0]["162@99"][0] + 5, pts[0]["162@99"][1]]           # one point pulled 5 px away: the fit stays close to all the others
    moved, report = calibration.fit_points(pts, m)
    assert 0.1 < report["rms_px"]["0"] < 3.0 and max(report["rms_px"][c] for c in ("1", "2")) < 0.3


def test_the_previous_model_can_be_taken_back(tmp_path):
    from breakfast.detection import calibration
    m = model()
    path = tmp_path / "calib_model.json"
    calibration.save(m, path)
    assert calibration.revert(path) is None
    other = calibration.BoardModel({c: m.H[c] @ __import__("numpy").array([[1, 0, 10], [0, 1, 0], [0, 0, 1]]) for c in m.cams}, m.radii, m.sizes)
    calibration.save(other, path)
    back = calibration.revert(path)
    assert abs(back.to_pixel(0, 0, 0)[0] - m.to_pixel(0, 0, 0)[0]) < 0.5


def _board_with(darts, **settings):
    """A tracker that has seen the empty board and counted the darts (each thrown on its own)."""
    tr = BoardTracker(model(), Settings(**settings))
    events, t = run(tr, [scene() for _ in range(20)])
    for i in range(len(darts)):
        events, t = run(tr, [scene(darts[:i]), scene(darts[:i], hand=True), scene(darts[:i + 1])] + [scene(darts[:i + 1]) for _ in range(12)], start=t)
    assert tr.count == len(darts)
    return tr, t


def _forget_last_dart(tr):
    tr.throws.pop(), tr.sup0.pop()
    tr.count -= 1


class TestRecount:
    DARTS = [(0, 103), (50, 100)]

    def test_a_dart_the_count_missed_is_counted_when_the_picture_keeps_showing_it(self):
        tr, t = _board_with(self.DARTS)
        _forget_last_dart(tr)                                       # the count lost the second dart, the board still has it
        events, t = run(tr, [scene(self.DARTS, hand=True)] + [scene(self.DARTS) for _ in range(60)], start=t)
        darts = [e for e in events if e.kind == "dart"]
        assert len(darts) == 1 and darts[0].info["recounted"] and darts[0].count == 2
        assert darts[0].throw["detection"]["recounted"] is True and darts[0].throw["detection"]["uncertain"] is True
        assert abs(darts[0].throw["coords"]["x"] - 50 / 170) < 0.03 and abs(darts[0].throw["coords"]["y"] - 100 / 170) < 0.03
        assert tr.count == 2

    def test_one_look_is_not_enough(self):
        tr, t = _board_with(self.DARTS)
        _forget_last_dart(tr)
        events, t = run(tr, [scene(self.DARTS, hand=True)] + [scene(self.DARTS) for _ in range(12)], start=t)    # about 0.6 s of stillness: one look
        assert [e for e in events if e.kind == "dart"] == [] and tr.count == 1

    def test_counted_darts_are_not_counted_again(self):
        tr, t = _board_with(self.DARTS)
        events, t = run(tr, [scene(self.DARTS, hand=True)] + [scene(self.DARTS) for _ in range(80)], start=t)
        assert [e for e in events if e.kind == "dart"] == [] and tr.count == 2

    def test_nothing_is_counted_with_the_switch_off(self):
        tr, t = _board_with(self.DARTS, recount=False)
        _forget_last_dart(tr)
        events, t = run(tr, [scene(self.DARTS, hand=True)] + [scene(self.DARTS) for _ in range(60)], start=t)
        assert [e for e in events if e.kind == "dart"] == [] and tr.count == 1

    def test_nothing_is_counted_beyond_the_most_darts_on_the_board(self):
        tr, t = _board_with(self.DARTS, max_darts=1)
        _forget_last_dart(tr)
        events, t = run(tr, [scene(self.DARTS, hand=True)] + [scene(self.DARTS) for _ in range(60)], start=t)
        assert [e for e in events if e.kind == "dart"] == [] and tr.count == 1


def test_the_field_comes_from_the_median_of_the_cameras_not_from_the_weighted_fusion():
    # camera 2 sees the dart 2.5 mm further out; the weighted fusion would follow it a little, the median stays with the other two
    after = scene([(0, 130)])
    shifted = scene([(0, 132.5)])
    after[2] = shifted[2]
    result = detector.locate(model(), prepared(scene()), prepared(after))
    assert (result["x"], result["y"]) == tuple(result["median"])
    near = sorted(result["tips"][c]["mm"][1] for c in (0, 1))
    assert near[0] - 0.05 <= result["y"] <= near[1] + 0.05 and result["used"] == 3


def test_the_field_all_cameras_agree_on_counts_when_the_median_lies_in_another(caplog):
    # like a recorded case: all three cameras put the dart in S10, x from one and y from another give a point in T10
    pts = [(94.3, -29.0), (90.6, -32.6), (104.6, -47.3)]
    with caplog.at_level("INFO", logger="breakfast.detection"):
        assert detector._unanimous(model(), pts, 94.3, -32.6) == (94.3, -29.0, "S10")
    assert "all 3 cameras put the dart in S10, the median (94.3, -32.6) lies in T10" in caplog.text


def test_two_cameras_in_one_triple_count_the_triple_even_when_their_midpoint_falls_inside_the_ring():
    a, b = [(99.8 * math.sin(math.radians(d)), 99.8 * math.cos(math.radians(d))) for d in (-8.8, 8.8)]
    mid = ((a[0] + b[0]) / 2, (a[1] + b[1]) / 2)
    assert model().field(*mid) == "S20"
    assert detector._unanimous(model(), [a, b], *mid)[2] == "T20"


@pytest.mark.parametrize("pts", [[(94.3, -29.0), (90.6, -32.6), (104.6, -47.3), (195.0, 0.0)],   # one camera off the board
                                 [(94.3, -29.0), (98.5, -32.6)],                                   # the cameras disagree
                                 [(94.3, -29.0)]])                                                 # one camera only
def test_the_median_stays_when_the_cameras_do_not_agree_on_one_field(pts, caplog):
    with caplog.at_level("INFO", logger="breakfast.detection"):
        assert detector._unanimous(model(), pts, 94.3, -32.6) == (94.3, -32.6, "T10")
    assert caplog.text == ""


def test_a_dart_that_only_two_cameras_saw_is_marked_uncertain_even_in_the_middle_of_a_field():
    for cameras, uncertain in ((3, False), (2, True)):
        tr = BoardTracker(model(), Settings())
        events, t = run(tr, [scene() for _ in range(20)])
        frames = []
        for _ in range(14):
            f = scene([(0, 130)])
            if cameras == 2:
                f[2] = scene()[2]
            frames.append(f)
        events, t = run(tr, frames, start=t)
        dart = [e for e in events if e.kind == "dart"][0]
        assert dart.throw["detection"]["cams"] == cameras
        assert dart.throw["detection"]["uncertain"] is uncertain, dart.throw["detection"]


def test_a_bounce_takes_a_place_in_the_turn_and_an_empty_board_is_no_takeout_of_it():
    tr = BoardTracker(model(), Settings())
    events, t = run(tr, [scene() for _ in range(20)])
    events, t = run(tr, [scene([(0, 103)]) for _ in range(14)], start=t)
    assert [e.count for e in events if e.kind == "dart"] == [1]
    throw = tr.add_bouncer()                                         # the second dart bounced off
    assert tr.count == 2 and throw["segment"]["multiplier"] == 0 and throw["detection"]["bounce"] is True
    events, t = run(tr, [scene([(0, 103)]) for _ in range(20)], start=t)
    assert tr.count == 2 and not [e for e in events if e.kind in ("removed", "takeout")]      # the miss is not checked against the pictures
    events, t = run(tr, [scene([(0, 103), (50, 100)]) for _ in range(14)], start=t)
    assert [e.count for e in events if e.kind == "dart"] == [3] and tr.status == "takeout"      # the next dart that sticks is the third
    assert tr.add_bouncer() is None                                  # the turn is full
    events, t = run(tr, [scene([(0, 103), (50, 100)], hand=True)] + [scene() for _ in range(12)], start=t)
    assert [e.kind for e in events] == ["takeout"] and tr.count == 0 and tr.throws == []


def test_a_bounce_alone_on_an_empty_board_stays_counted():
    tr = BoardTracker(model(), Settings())
    events, t = run(tr, [scene() for _ in range(20)])
    tr.add_bouncer()
    events, t = run(tr, [scene() for _ in range(30)], start=t)
    assert tr.count == 1 and events == []


def test_cameras_that_disagree_on_a_still_board_do_not_block_it(monkeypatch):
    tr = BoardTracker(model(), Settings())
    events, t = run(tr, [scene() for _ in range(20)])
    real = detector.locate
    monkeypatch.setattr(detector, "locate", lambda *a, **k: (lambda r: r and {**r, "agree": 1, "spread": 300.0})(real(*a, **k)))
    events, t = run(tr, [scene([(0, 103)]) for _ in range(14)], start=t)
    assert [e.kind for e in events] == ["unclear"] and events[0].info["why"] == "the cameras disagree" and events[0].before and events[0].after
    assert tr.count == 0 and tr.status == "ready"                                # nothing is counted and nothing waits
    events, t = run(tr, [scene([(0, 103)]) for _ in range(14)], start=t)
    assert tr.status == "ready" and not [e for e in events if e.kind == "blocked"]


def test_cameras_that_disagree_while_a_big_change_is_in_the_picture_still_block(monkeypatch):
    tr = BoardTracker(model(), Settings())
    events, t = run(tr, [scene() for _ in range(20)])
    real = detector.locate
    monkeypatch.setattr(detector, "locate", lambda *a, **k: (lambda r: r and {**r, "agree": 1, "spread": 300.0})(real(*a, **k)))
    monkeypatch.setattr(detector, "changed_area", lambda *a, **k: 8000)          # not yet an arm (13000), but far more than a dart
    monkeypatch.setattr(detector, "empty_change", lambda *a, **k: 8000)          # on the edges too: no light
    events, t = run(tr, [scene([(0, 103)]) for _ in range(14)], start=t)
    assert tr.status == "blocked" and tr.count == 0 and not [e for e in events if e.kind == "unclear"]
    events, t = run(tr, [scene([(0, 103)]) for _ in range(400)], start=t)          # the patience runs out, as it does for an arm
    assert tr.status != "blocked" and [e for e in events if e.kind == "blocked" or (e.kind == "unclear" and e.info.get("accepted"))]


def test_the_tip_is_the_end_of_the_shaft_not_a_speck_next_to_it():
    before = scene()[0]
    after = before.copy()
    cv2.line(after, (400, 300), (400, 180), (15, 15, 15), 7)                    # the dart, its lower end at y = 303
    cv2.rectangle(after, (391, 309), (394, 313), (15, 15, 15), -1)              # a speck below and beside the tip, joined to the blob
    tip, info = detector.find_tip(model().masks[0], detector.prepare(before), detector.prepare(after))
    assert abs(tip[0] - 400) <= 2 and tip[1] <= 307


def test_the_tip_is_the_edge_of_the_point_not_where_its_blur_fades():
    before = scene()[0]
    after = before.copy()
    cv2.line(after, (400, 300), (400, 180), (15, 15, 15), 7)                    # the dart: its last row is y = 303, its edge at 303.5
    b, a = detector.prepare(before), detector.prepare(after)
    found = detector.explain_tip(model().masks[0], b, a)
    py, xs = np.nonzero(found["blob"] & found["changed"])
    (_, end_y), _ = detector._shaft_end(xs, py)
    assert abs(found["tip"][1] - 303.5) <= 0.4 and found["tip"][1] < end_y


def test_the_tip_of_a_blob_without_a_shaft_is_its_lowest_point():
    before = scene()[0]
    after = before.copy()
    cv2.rectangle(after, (380, 290), (440, 300), (15, 15, 15), -1)              # wide and flat: no line that points down
    tip, info = detector.find_tip(model().masks[0], detector.prepare(before), detector.prepare(after))
    assert 380 <= tip[0] <= 440 and 298 <= tip[1] <= 304


def test_a_blob_without_a_shaft_has_no_tip_when_a_line_is_needed():
    before = scene()[0]
    after = before.copy()
    cv2.rectangle(after, (380, 290), (440, 300), (15, 15, 15), -1)
    tip, reason = detector.find_tip(model().masks[0], detector.prepare(before), detector.prepare(after), need_line=True)
    assert tip is None and reason == "no shaft"


def _shaft(x=400, top=180, end=300, width=7, shape=(H, W)):
    """(changed pixels, blob) of a straight dart from `top` down to `end` and its tip with the line along it."""
    blob = np.zeros(shape, bool)
    blob[top:end + 1, x - width // 2:x + width // 2 + 1] = True
    return blob.copy(), blob, (float(x), float(end)), (float(x), float(top), 0.0, 1.0)


def test_the_tip_follows_the_pieces_of_the_point_beyond_the_shaft():
    changed, blob, tip, line = _shaft()
    changed[305:309, 399:401] = True                                            # the point, faded to two pieces on the line
    changed[314:318, 400:402] = True
    (x, y), _ = detector._extend(changed, blob, tip, line)
    assert abs(x - 400.5) < 1 and 316 <= y <= 318


def test_the_tip_does_not_follow_a_wire_across_the_line_or_a_speck():
    changed, blob, tip, line = _shaft()
    changed[305:307, 385:416] = True                                            # a wire across the line
    assert detector._extend(changed, blob, tip, line) is None
    changed, blob, tip, line = _shaft()
    changed[305:307, 400:402] = True                                            # four pixels: a speck
    assert detector._extend(changed, blob, tip, line) is None


def test_the_tip_does_not_follow_a_piece_off_the_line_or_too_far_below():
    changed, blob, tip, line = _shaft()
    changed[305:309, 405:407] = True                                            # five pixels beside the line
    assert detector._extend(changed, blob, tip, line) is None
    changed, blob, tip, line = _shaft()
    changed[312:316, 399:401] = True                                            # more than EXT_GAP below the tip
    assert detector._extend(changed, blob, tip, line) is None


def test_the_tip_moves_at_most_ext_max_along_the_shaft():
    changed, blob, tip, line = _shaft()
    changed[301:360, 399:402] = True                                            # a thin line far below the tip
    (_, y), _ = detector._extend(changed, blob, tip, line)
    assert abs(y - (300 + detector.EXT_MAX)) < 0.5


def _locate_with(monkeypatch, found):
    """detector.locate with the tip and the extended tip of each camera given: `found` is camera -> (tip, extended or None), board mm."""
    m = model()
    masks = {c: m.masks[c].copy() for c in m.cams}
    by_mask = {id(masks[c]): c for c in m.cams}

    def fake(mask, before, after, exclude=None, need_line=False, k=1.0):
        if by_mask[id(mask)] not in found:
            return None, "no change"
        tip, ext = found[by_mask[id(mask)]]
        return m.to_pixel(0, *tip), {"area": 500, "bbox": [0, 0, 1, 1], "extended": None if ext is None else m.to_pixel(0, *ext)}
    monkeypatch.setattr(detector, "find_tip", fake)
    return detector.locate(m, prepared(scene()), prepared(scene()), masks=masks)


def test_a_camera_takes_its_extended_tip_when_it_is_closer_to_the_others(monkeypatch):
    result = _locate_with(monkeypatch, {0: ((0, 112), (0, 104)), 1: ((0, 103), None), 2: ((0, 104), None)})
    assert result["tips"][0]["extended"] and abs(result["tips"][0]["mm"][1] - 104) < 0.5
    assert not result["tips"][1]["extended"]


def test_a_camera_keeps_its_tip_when_the_extension_moves_it_away_from_the_others(monkeypatch):
    result = _locate_with(monkeypatch, {0: ((0, 110), (0, 101)), 1: ((0, 110), None), 2: ((0, 111), None)})
    assert not result["tips"][0]["extended"] and abs(result["tips"][0]["mm"][1] - 110) < 0.5 and result["field"] == "S20"


def test_a_camera_alone_keeps_its_tip(monkeypatch):
    result = _locate_with(monkeypatch, {0: ((0, 112), (0, 104))})
    assert not result["tips"][0]["extended"] and abs(result["tips"][0]["mm"][1] - 112) < 0.5


def test_locate_leaves_out_the_blob_at_an_excluded_point():
    m = model()
    result = detector.locate(m, prepared(scene()), prepared(scene([(0, 103), (60, 100)])), exclude=(0, 103))
    assert abs(result["x"] - 60) < 3 and abs(result["y"] - 100) < 3 and result["cams"] == 3
    assert detector.locate(m, prepared(scene()), prepared(scene([(0, 103)])), exclude=(0, 103)) is None


def _two_darts_in_one_look(counted, landing, **settings):
    """A tracker that counted `counted` one by one, then `landing` all land before the board is still again."""
    tr, t = _board_with(counted, **settings)
    now = counted + landing
    events, t = run(tr, [scene(counted, hand=True), scene(now)] + [scene(now) for _ in range(12)], start=t)
    return tr, [e for e in events if e.kind == "dart"]


def test_two_darts_that_land_in_one_look_are_both_counted_and_the_second_is_uncertain():
    tr, darts = _two_darts_in_one_look([], [(0, 130), (60, 100)])
    assert [e.count for e in darts] == [1, 2] and tr.count == 2
    points = sorted((round(e.throw["coords"]["x"] * 170), round(e.throw["coords"]["y"] * 170)) for e in darts)
    assert abs(points[0][0]) <= 3 and abs(points[0][1] - 130) <= 3 and abs(points[1][0] - 60) <= 3 and abs(points[1][1] - 100) <= 3
    first, second = (e.throw["detection"] for e in darts)
    assert "second" not in first and second["second"] is True and second["uncertain"] is True
    assert darts[1].info["second"] is True and darts[0].before is darts[1].before and darts[0].after is darts[1].after


def test_two_darts_closer_than_the_pair_distance_stay_one():
    tr, darts = _two_darts_in_one_look([], [(0, 130), (15, 130)])
    assert len(darts) == 1 and tr.count == 1


def test_a_second_dart_next_to_a_counted_one_is_not_counted():
    # a counted dart that wobbles changes the picture at its place too: that is no second dart
    m = model()
    tr = BoardTracker(m, Settings())
    tr.ref = prepared(scene())
    now = prepared(scene([(0, 130), (60, 100)]))
    first = detector.locate(m, tr.ref, now, exclude=(60, 100))
    assert tr._second_dart(first, tr.ref, now, m.masks) is not None
    tr.throws, tr.count = [detector.to_throw({"x": 70.0, "y": 100.0, "field": m.field(70.0, 100.0)})], 1
    assert tr._second_dart(first, tr.ref, now, m.masks) is None


def test_two_darts_in_one_look_never_go_beyond_the_most_darts_on_the_board():
    tr, darts = _two_darts_in_one_look([(0, 103), (-60, 150)], [(0, 130), (60, 100)])
    assert len(darts) == 1 and tr.count == 3


def _areas_of_a_big_dart(monkeypatch, tr):
    real, real_edges = detector.changed_area, detector.empty_change
    monkeypatch.setattr(detector, "changed_area", lambda *a, **k: 15000 if tr.count == 0 else real(*a, **k))
    monkeypatch.setattr(detector, "empty_change", lambda *a, **k: 15000 if tr.count == 0 else real_edges(*a, **k))   # on the edges too


def test_a_dart_as_big_as_a_hand_in_the_picture_is_counted_and_marked_uncertain(monkeypatch):
    tr = BoardTracker(model(), Settings())
    events, t = run(tr, [scene() for _ in range(20)])
    _areas_of_a_big_dart(monkeypatch, tr)                                        # a dart in the number ring, close to the cameras
    events, t = run(tr, [scene([(0, 130)]) for _ in range(30)], start=t)
    assert [e.kind for e in events] == ["dart"] and tr.count == 1 and tr.status == "ready"
    assert events[0].throw["segment"]["name"] == "S20" and events[0].throw["detection"]["uncertain"]


def test_a_big_change_the_cameras_put_at_different_places_blocks_the_board(monkeypatch):
    tr = BoardTracker(model(), Settings())
    events, t = run(tr, [scene() for _ in range(20)])
    _areas_of_a_big_dart(monkeypatch, tr)
    real = detector.locate
    monkeypatch.setattr(detector, "locate", lambda *a, **k: (lambda r: r and {**r, "agree": 1, "spread": 300.0})(real(*a, **k)))
    events, t = run(tr, [scene([(0, 130)]) for _ in range(30)], start=t)
    assert events == [] and tr.count == 0 and tr.status == "blocked"


def test_a_still_change_all_cameras_put_beside_the_board_is_a_miss_until_the_takeout(monkeypatch):
    tr = BoardTracker(model(), Settings())
    events, t = run(tr, [scene() for _ in range(20)])
    _areas_of_a_big_dart(monkeypatch, tr)                                        # a dart in the surround, outside the plane of the board
    real = detector.locate
    monkeypatch.setattr(detector, "locate", lambda *a, **k: (lambda r: r and {**r, "agree": 1, "spread": 300.0, "off": r["cams"],
                                                                              "tips": _far_beside(r["tips"])})(real(*a, **k)))
    events, t = run(tr, [scene([(0, 130)]) for _ in range(40)], start=t)
    assert [e.kind for e in events] == ["dart"] and tr.count == 1 and tr.status == "ready"
    throw = events[0].throw
    assert throw["segment"]["name"] == "M20" and throw["detection"]["uncertain"] and throw["detection"]["outside"]
    monkeypatch.setattr(detector, "locate", real)
    events, t = run(tr, _pulling(14) + [scene() for _ in range(20)], start=t)
    assert [e.kind for e in events] == ["takeout"] and tr.count == 0


def test_the_debug_view_explains_a_dart_with_its_tip_per_camera_and_a_picture():
    from breakfast.detection import debug
    m, before, after = model(), scene(), scene([(0, 130)])
    info, pictures = debug.explain(m, prepared(before), prepared(after), after)
    found = detector.locate(m, prepared(before), prepared(after))
    assert info["fused"]["field"] == found["field"] == "S20" and info["fused"]["cams"] == 3
    for cam in m.cams:
        assert info["cams"][cam]["tip"] == found["tips"][cam]["px"] and info["cams"][cam]["off"] is False
        assert cv2.imdecode(np.frombuffer(pictures[cam], np.uint8), cv2.IMREAD_COLOR).shape == after[cam].shape
    info, pictures = debug.explain(m, prepared(before), prepared(before), before)
    assert info["fused"] is None and info["cams"][0]["tip"] is None and pictures[0]


def test_the_debug_view_shows_the_tip_followed_along_the_point(monkeypatch):
    from breakfast.detection import debug
    m, before, after = model(), scene(), scene([(0, 130)])
    monkeypatch.setattr(detector, "_extend", lambda changed, blob, tip, line, k=1.0: ((tip[0], tip[1] + 8), line))
    info, pictures = debug.explain(m, prepared(before), prepared(after), after)
    for cam in m.cams:
        row = info["cams"][cam]
        assert row["ext"]["tip"] == [row["tip"][0], round(row["tip"][1] + 8, 1)] and row["ext"]["used"] is False
        assert row["ext"]["mm"][1] < row["mm"][1] - 4                               # 8 px lower in the picture: about 5 mm further down
        assert pictures[cam]


def _brighter(frames, cam, step):
    return {c: (np.clip(f.astype(np.int16) + step, 0, 255).astype(np.uint8) if c == cam else f) for c, f in frames.items()}


def test_a_camera_that_turns_brighter_with_the_dart_does_not_block_the_board():
    tr = BoardTracker(model(), Settings())
    events, t = run(tr, [scene() for _ in range(20)])
    events, t = run(tr, [_brighter(scene([(0, 103)]), 0, 14) for _ in range(14)], start=t)
    assert [e.kind for e in events] == ["dart"] and events[0].throw["segment"]["name"] == "T20"
    assert events[0].info["cams"] == 3 and events[0].info["agree"] == 3 and tr.status == "ready"


def test_level_takes_the_step_of_the_whole_picture_out_and_leaves_the_dart():
    m = model()
    before, after = prepared(scene()), prepared(_brighter(scene([(0, 103)]), 0, 14))
    assert detector.changed_area(m.masks[0], before[0], after[0]) > 50000
    assert detector.changed_area(m.masks[0], before[0], detector.level(m.masks[0], before[0], after[0])) < 3000


def test_a_takeout_read_as_one_dart_pulled_out_does_not_leave_the_others_counted(monkeypatch):
    tr, t = _board_with([(0, 103), (50, 100), (-60, 150)])
    monkeypatch.setattr(tr, "_is_empty", lambda gone: False)        # the look comes too early: the board does not pass as empty yet
    monkeypatch.setattr(tr, "_face_empty", lambda hp: False)
    events, t = run(tr, [scene([(0, 103), (50, 100), (-60, 150)], hand=True)] + [scene() for _ in range(14)], start=t)
    assert events[0].kind == "removed" and events[-1].kind == "takeout"
    assert tr.count == 0 and tr.status == "ready"


def _cameras_disagree_next_to(monkeypatch, point):
    """`locate` as for a dart whose tip another dart hides: one camera puts it at `point`, the others far away."""
    real = detector.locate

    def locate(*a, **k):
        r = real(*a, **k)
        if r is None:
            return None
        tips = {c: {**v, "mm": list(point) if c == 1 else [300.0, -40.0 * (c + 1)]} for c, v in r["tips"].items()}
        return {**r, "agree": 1, "spread": 300.0, "tips": tips}
    monkeypatch.setattr(detector, "locate", locate)


def test_a_dart_behind_a_counted_one_is_counted_as_uncertain_at_the_point_next_to_it(monkeypatch):
    tr, t = _board_with([(0, 103)])
    _cameras_disagree_next_to(monkeypatch, (20.0, 120.0))
    events, t = run(tr, [scene([(0, 103), (20, 120)]) for _ in range(20)], start=t)
    darts = [e for e in events if e.kind == "dart"]
    assert len(darts) == 1 and tr.count == 2 and not [e for e in events if e.kind == "unclear"]
    assert darts[0].throw["detection"] == {"uncertain": True, "hidden": True, "cams": 3, "agree": 1}
    assert darts[0].throw["segment"]["name"] == "S1" and darts[0].info["why"] == "behind another dart"
    events, t = run(tr, [scene([(0, 103), (20, 120)]) for _ in range(20)], start=t)
    assert tr.count == 2 and not events                                      # its place is a guess: nothing checks it against the pictures
    events, t = run(tr, [scene([(0, 103), (20, 120)], hand=True)] + [scene() for _ in range(14)], start=t)
    assert [e.kind for e in events] == ["takeout"] and tr.count == 0


def test_cameras_that_disagree_far_from_every_counted_dart_count_nothing(monkeypatch):
    tr, t = _board_with([(0, 103)])
    _cameras_disagree_next_to(monkeypatch, (-90.0, -100.0))
    events, t = run(tr, [scene([(0, 103), (-90, -100)]) for _ in range(20)], start=t)
    assert tr.count == 1 and [e.kind for e in events][0] == "unclear"


def test_the_debug_view_marks_every_dart_of_the_turn_on_one_picture_per_camera():
    import threading
    from breakfast.detection.worker import Worker
    w = object.__new__(Worker)
    w.model, w._debug, w._debug_lock = model(), {}, threading.Lock()
    w.detect = w.model
    darts = [(0, 130), (50, 100)]
    w.turn = [{"entry": {"n": 7 + i, "count": i + 1, "field": "x"}, "before": scene(darts[:i]), "after": scene(darts[:i + 1])} for i in range(2)]
    w.turn.append({"entry": {"n": 9, "count": 3, "field": "S5"}, "before": None, "after": scene(darts)})    # counted late: no picture from before
    out, pictures = w.debug_darts()
    assert [d["event"]["n"] for d in out["darts"]] == [7, 8, 9]
    assert out["darts"][0]["fused"]["field"] == "S20" and len(out["darts"][0]["cams"]) == 3 and out["darts"][0]["cams"][0]["mm"]
    assert out["darts"][1]["fused"]["cams"] == 3 and out["darts"][2]["fused"] is None and out["darts"][2]["cams"] == {}
    assert sorted(pictures) == [0, 1, 2] and all(pictures[c] for c in pictures)         # one picture per camera with all the darts in it
    assert w.debug_darts()[0] is out                                              # kept until another dart is counted
    w.turn = []
    assert w.debug_darts() == ({"darts": []}, {})


def test_the_debug_view_without_marks_gives_the_plain_picture_of_every_camera():
    from breakfast.detection import debug
    m, frames = model(), scene([(0, 130)])
    assert sorted(debug.plain(m, frames)) == [0, 1, 2]


def _surround(frames, dx=0, hand=False):
    """The pictures with bright rings in the surround (outside the board face), moved by `dx` pixels: a dart that sticks in the
    surround shakes it. `hand`: an arm in front of the surround, above the board."""
    m, out = model(), {}
    for c, f in frames.items():
        drawn = f.copy()
        for r in (300, 315, 330, 345):
            cv2.circle(drawn, (400 + dx, 330 + dx), r, (235, 235, 235), 3)
        if hand:
            cv2.rectangle(drawn, (150, 0), (650, 45), (60, 90, 200), -1)
        around = (m.masks[c] > 0) & (m.faces[c] == 0)
        out[c] = np.where(around[..., None], drawn, f)
    return out


def test_a_dart_that_shakes_the_surround_is_a_miss_at_once_and_the_board_is_not_blocked():
    tr = BoardTracker(model(), Settings())
    events, t = run(tr, [_surround(scene()) for _ in range(20)])
    events, t = run(tr, [_surround(scene(), dx=2) for _ in range(14)], start=t)
    assert [e.kind for e in events] == ["dart"] and tr.count == 1 and tr.status == "ready"
    d = events[0].throw["detection"]
    assert events[0].throw["segment"]["name"] == "M20" and d["uncertain"] and d["outside"] and d["surround"]
    events, t = run(tr, [_surround(scene([(0, 103)]), dx=2) for _ in range(14)], start=t)     # the next dart is counted as usual
    assert [e.kind for e in events] == ["dart"] and events[0].throw["segment"]["name"] == "T20" and tr.count == 2


def test_a_dart_on_the_board_in_the_same_look_as_the_shaken_surround_is_counted_a_moment_later():
    tr = BoardTracker(model(), Settings())
    events, t = run(tr, [_surround(scene()) for _ in range(20)])
    events, t = run(tr, [_surround(scene([(0, 103)]), dx=2) for _ in range(80)], start=t)
    assert [e.throw["segment"]["name"] for e in events if e.kind == "dart"] == ["M20", "T20"] and tr.count == 2
    assert events[-1].throw["detection"]["recounted"]


def test_an_arm_in_front_of_the_surround_still_blocks_the_board():
    tr = BoardTracker(model(), Settings())
    events, t = run(tr, [_surround(scene()) for _ in range(20)])
    events, t = run(tr, [_surround(scene(), hand=True) for _ in range(14)], start=t)
    assert events == [] and tr.count == 0 and tr.status == "blocked"


def test_the_darts_pulled_after_the_surround_moved_again_are_a_takeout():
    tr = BoardTracker(model(), Settings())
    events, t = run(tr, [_surround(scene()) for _ in range(20)])
    events, t = run(tr, [_surround(scene([(0, 103)])) for _ in range(14)], start=t)
    events, t = run(tr, [_surround(scene(), dx=2) for _ in range(14)], start=t)       # the board itself was not moved
    assert [e.kind for e in events] == ["takeout"] and tr.count == 0


def test_the_empty_board_check_does_not_grow_a_change_at_the_edge_of_the_mask():
    mask = np.zeros((H, W), np.uint8)
    cv2.circle(mask, (400, 300), 150, 255, -1)
    empty = detector.highpass(prepared(scene())[0])
    areas = []
    for y in (300, 446):                                          # the middle of the mask and its lower edge
        current = empty.copy()
        current[y - 3:y + 3, 397:403] = 255
        areas.append(detector.empty_change(mask, empty, current, 3))
    assert areas[1] <= areas[0] + 10


def test_a_miss_that_sticks_in_the_surround_is_no_takeout_until_it_is_pulled():
    tr = BoardTracker(model(), Settings())
    events, t = run(tr, [_surround(scene()) for _ in range(20)])
    tr.throws.append({"segment": {"name": "M20"}, "coords": {"x": 0.0, "y": 1.25}, "detection": {}})     # counted beside the board
    tr.sup0.append({})
    tr.count = 1
    stuck = {c: f.copy() for c, f in _surround(scene()).items()}
    for f in stuck.values():
        cv2.line(f, (140, 5), (175, 45), (15, 15, 15), 9)                    # the dart in the surround, above the board, beside the rings
        cv2.ellipse(f, (138, 8), (22, 10), 40, 0, 360, (15, 15, 15), -1)      # and its flight
    events, t = run(tr, [scene(hand=True)] + [_surround(stuck, dx=2) for _ in range(14)], start=t)
    assert [e.kind for e in events if e.kind == "takeout"] == [] and tr.count >= 1
    events, t = run(tr, [scene(hand=True)] + [_surround(scene(), dx=2) for _ in range(14)], start=t)
    assert [e.kind for e in events] == ["takeout"] and tr.count == 0


def _far_beside(tips):
    """The cameras' points of a dart in the surround: each far beside the board, at another place."""
    return {c: {**v, "mm": [250.0 * math.cos(2.0 * c), 250.0 * math.sin(2.0 * c)]} for c, v in tips.items()}


def _beside_the_board(monkeypatch):
    """`locate` as for a dart in the surround, outside the plane of the board: every camera puts it beside the board, each at
    another place."""
    real = detector.locate

    def locate(*a, **k):
        r = real(*a, **k)
        if r is None:
            return None
        return {**r, "field": "0", "agree": 1, "off": r["cams"], "spread": 300.0, "tips": _far_beside(r["tips"])}
    monkeypatch.setattr(detector, "locate", locate)


def test_a_small_change_every_camera_puts_beside_the_board_is_a_miss_after_two_looks(monkeypatch):
    tr, t = _board_with([(0, 103)])
    _beside_the_board(monkeypatch)
    events, t = run(tr, [scene([(0, 103), (60, 60)]) for _ in range(20)], start=t)
    darts = [e for e in events if e.kind == "dart"]
    assert len(darts) == 1 and tr.count == 2 and not [e for e in events if e.kind == "unclear"]
    d = darts[0].throw["detection"]
    assert darts[0].throw["segment"]["name"] == "M20" and d["uncertain"] and d["outside"] and darts[0].info["why"] == "beside the board"


def test_a_dart_pulled_out_of_the_surround_is_no_new_miss(monkeypatch):
    tr, t = _board_with([(0, 103), (60, 60)])
    _beside_the_board(monkeypatch)
    events, t = run(tr, [scene([(0, 103)]) for _ in range(20)], start=t)     # the second one goes: nothing appeared
    assert not [e for e in events if e.kind == "dart"]


def test_a_counted_miss_is_not_checked_against_the_pictures_at_its_guessed_place():
    tr, t = _board_with([(0, 103)])
    tr.throws[0]["segment"] = {"name": "M7", "number": 7, "bed": "Outside", "multiplier": 0}   # a miss the cameras put beside the board
    tr.throws[0]["coords"] = {"x": -0.68, "y": -1.28}                                          # where nothing of it shows
    events, t = run(tr, [scene([(0, 103)], hand=True)] + [scene([(0, 103)]) for _ in range(20)], start=t)
    assert not [e for e in events if e.kind in ("removed", "takeout")] and tr.count == 1


def test_a_counted_miss_goes_with_the_last_dart_on_the_board():
    tr, t = _board_with([(0, 103), (40, -60)])
    tr.throws[1]["segment"] = {"name": "M7", "number": 7, "bed": "Outside", "multiplier": 0}
    tr.throws[1]["coords"] = {"x": -0.68, "y": -1.28}
    events, t = run(tr, [scene(hand=True)] + [scene() for _ in range(20)], start=t)
    assert tr.count == 0 and "takeout" in [e.kind for e in events]


def _light_step(frames, step=40):
    """The pictures with a soft brightness step over a large part of the board (the exposure follows a flight close to a camera):
    a big change in the plain picture, none in the edges."""
    out = {}
    for c, f in frames.items():
        glow = np.zeros(f.shape[:2], np.float32)
        cv2.circle(glow, (400, 330), 220, step, -1)
        glow = cv2.GaussianBlur(glow, (0, 0), 60)
        out[c] = np.clip(f.astype(np.float32) + glow[..., None], 0, 255).astype(np.uint8)
    return out


def test_light_that_steps_is_no_hand_and_does_not_block_the_board():
    tr = BoardTracker(model(), Settings())
    events, t = run(tr, [scene() for _ in range(20)])
    plain = detector.changed_area(tr.model.masks[0], tr.ref[0], detector.prepare(_light_step(scene())[0]))
    assert plain > Settings().max_area // 2                                       # the plain picture sees far more than a dart
    events, t = run(tr, [scene(hand=True)] + [_light_step(scene()) for _ in range(14)], start=t)
    assert tr.status == "ready" and tr.count == 0 and not [e for e in events if e.kind in ("blocked", "dart")]
    events, t = run(tr, [scene(hand=True)] + [_light_step(scene([(0, 130)])) for _ in range(14)], start=t)
    assert [e.kind for e in events] == ["dart"] and events[0].throw["segment"]["name"] == "S20"     # a dart in the same light is counted


def test_the_darts_pulled_after_the_surround_moved_for_good_are_a_takeout():
    tr = BoardTracker(model(), Settings())
    events, t = run(tr, [_surround(scene()) for _ in range(20)])
    events, t = run(tr, [scene(hand=True)] + [_surround(scene([(0, 103)])) for _ in range(14)], start=t)
    assert tr.count == 1
    events, t = run(tr, [scene(hand=True)] + [_surround(scene(), dx=4) for _ in range(14)], start=t)     # pulling moved it by 4 px
    assert [e.kind for e in events] == ["takeout"] and tr.count == 0


def _pulling(n):
    """A hand that moves in front of the board for `n` pictures (about n / 20 seconds)."""
    return [scene(hand=True) if i % 2 else scene(hand=(0,)) for i in range(n)]


def _misses_only(tr, n):
    for _ in range(n):
        tr.throws.append({"segment": {"name": "M20", "number": 20, "multiplier": 0}, "coords": {"x": 0.0, "y": 1.25}, "detection": {}})
        tr.sup0.append(None)
    tr.count = n


def test_a_turn_of_misses_only_is_taken_out_after_a_hand_pulled_them():
    tr = BoardTracker(model(), Settings())
    events, t = run(tr, [scene() for _ in range(20)])
    _misses_only(tr, 3)
    events, t = run(tr, _pulling(14) + [scene() for _ in range(14)], start=t)                             # 0.7 s of a hand
    assert [e.kind for e in events] == ["takeout"] and tr.count == 0


def test_misses_that_fell_to_the_floor_are_no_takeout():
    tr = BoardTracker(model(), Settings())
    events, t = run(tr, [scene() for _ in range(20)])
    _misses_only(tr, 2)
    events, t = run(tr, [scene(hand=True)] + [scene() for _ in range(14)], start=t)                        # a dart flew past
    assert not [e for e in events if e.kind == "takeout"] and tr.count == 2


def _in_front_of_the_board(monkeypatch, inner_mm):
    """`locate` as for a dart in the surround that one camera puts close to the board, `inner_mm` from the center, the others far beside it."""
    real = detector.locate
    places = {0: (-0.6 * inner_mm, -0.8 * inner_mm), 1: (250.0, 40.0), 2: (-230.0, 90.0)}

    def locate(*a, **k):
        r = real(*a, **k)
        if r is None:
            return None
        tips = {c: {**v, "mm": list(places[c])} for c, v in r["tips"].items()}
        off = sum(1 for c in tips if math.hypot(*places[c]) > detector.OFF_MM)
        return {**r, "tips": tips, "field": "0", "agree": 1, "off": off, "spread": 300.0}
    monkeypatch.setattr(detector, "locate", locate)


def test_a_dart_in_the_surround_that_one_camera_puts_just_beyond_the_double_ring_is_a_miss(monkeypatch):
    tr, t = _board_with([(0, 103)])
    _in_front_of_the_board(monkeypatch, 180.0)
    events, t = run(tr, [scene([(0, 103), (60, 60)]) for _ in range(20)], start=t)
    darts = [e for e in events if e.kind == "dart"]
    assert len(darts) == 1 and darts[0].info["why"] == "beside the board" and darts[0].throw["detection"]["outside"] and tr.count == 2


def test_a_change_that_one_camera_puts_on_the_double_ring_is_no_miss_beside_the_board(monkeypatch):
    tr, t = _board_with([(0, 103)])
    _in_front_of_the_board(monkeypatch, 160.0)
    events, t = run(tr, [scene([(0, 103), (60, 60)]) for _ in range(20)], start=t)
    assert not [e for e in events if e.kind == "dart"] and tr.count == 1


def _only_in_camera(frames, cam, draw):
    out = {c: f.copy() for c, f in frames.items()}
    draw(out[cam])
    return out


def _surround_dart(img):
    cv2.line(img, (140, 5), (175, 45), (15, 15, 15), 9)                       # a dart in the surround, above the board, beside the rings
    cv2.ellipse(img, (138, 8), (22, 10), 40, 0, 360, (15, 15, 15), -1)         # and its flight


def test_a_dart_in_the_surround_that_only_one_camera_sees_is_an_uncertain_miss():
    tr, t = _board_with([(0, 103)])
    events, t = run(tr, [_only_in_camera(scene([(0, 103)]), 1, _surround_dart) for _ in range(30)], start=t)
    darts = [e for e in events if e.kind == "dart"]
    assert len(darts) == 1 and tr.count == 2 and darts[0].info["why"] == "beside the board, one camera"
    d = darts[0].throw["detection"]
    assert darts[0].throw["segment"]["name"] == "M20" and d["uncertain"] and d["outside"] and d["one_camera"]


def test_a_dart_on_the_board_that_only_one_camera_sees_is_no_miss():
    tr, t = _board_with([(0, 103)])
    on_board = lambda img: cv2.line(img, (496, 330 - 96), (496, 330 - 216), (15, 15, 15), 7)     # at (60, 60) mm
    events, t = run(tr, [_only_in_camera(scene([(0, 103)]), 1, on_board) for _ in range(30)], start=t)
    assert not [e for e in events if e.kind == "dart"] and tr.count == 1
