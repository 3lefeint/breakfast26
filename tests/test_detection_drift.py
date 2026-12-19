from types import SimpleNamespace

import cv2
import numpy as np

from breakfast.detection import detector, drift
from breakfast.detection.tracker import Settings
from breakfast.detection.worker import Worker
from tests.test_detection import model, scene


def prep(frames):
    return {c: detector.prepare(f) for c, f in frames.items()}


def moved(frames, warp, cams=(0, 1, 2)):
    """The same pictures with the cameras `cams` moved by the 2x3 `warp` (reference pixels -> pixels of now)."""
    return {c: cv2.warpAffine(f, np.float32(warp), (f.shape[1], f.shape[0]), borderMode=cv2.BORDER_REFLECT) if c in cams else f
            for c, f in frames.items()}


def shift(dx, dy):
    return [[1, 0, dx], [0, 1, dy]]


def turn(deg):
    return cv2.getRotationMatrix2D((400.0, 330.0), deg, 1.0)          # about the middle of the board of the test pictures


class TestMeasure:
    def test_the_same_board_is_ok(self):
        result = drift.measure(model(), prep(scene(noise=0.0)), prep(scene(noise=2.0)))
        assert all(r["level"] == "ok" and r["mm"] < 0.5 for r in result.values())

    def test_a_shift_is_given_in_mm_at_the_double_ring(self):
        m = model()
        result = drift.measure(m, prep(scene(noise=0.0)), prep(moved(scene(noise=0.0), shift(6, 0))), limit_mm=3.0)
        expected = drift.offset_mm(m, 0, shift(6, 0))
        assert 3.0 < expected < 5.0
        assert all(abs(r["px"] - 6.0) < 0.3 and abs(r["mm"] - expected) < 0.3 and r["level"] == "moved" for r in result.values())

    def test_a_turned_camera_is_found_with_its_offset(self):
        m = model()
        base = scene(noise=0.0)
        result = drift.measure(m, prep(base), prep(moved(base, turn(1.5), cams=(2,))), limit_mm=3.0)
        expected = drift.offset_mm(m, 2, turn(1.5))
        assert expected > 4.0
        assert [result[c]["level"] for c in (0, 1, 2)] == ["ok", "ok", "moved"]
        assert abs(abs(result[2]["deg"]) - 1.5) < 0.1 and abs(result[2]["mm"] - expected) < 0.5

    def test_the_threshold_decides(self):
        base = scene(noise=0.0)
        result = drift.measure(model(), prep(base), prep(moved(base, shift(6, 0))), limit_mm=8.0)
        assert all(r["level"] == "ok" for r in result.values())

    def test_a_different_picture_says_nothing(self):
        other = {c: np.random.default_rng(c).integers(0, 255, f.shape, dtype=np.uint8) for c, f in scene(noise=0.0).items()}
        result = drift.measure(model(), prep(scene(noise=0.0)), prep(other))
        assert all(r["level"] == "unknown" and r["mm"] is None for r in result.values())

    def test_a_reference_of_another_size_says_nothing(self):
        base = prep(scene(noise=0.0))
        small = {c: cv2.resize(p, (400, 300)) for c, p in base.items()}
        assert all(r["level"] == "unknown" for r in drift.measure(model(), small, base).values())

    def test_the_reference_is_stored_and_read_back(self, tmp_path):
        base = prep(scene(noise=0.0))
        assert drift.load_reference(tmp_path / "reference", [0, 1, 2]) is None
        drift.save_reference(tmp_path / "reference", base)
        back = drift.load_reference(tmp_path / "reference", [0, 1, 2])
        assert all((back[c] == base[c]).all() for c in base)


class TestWorkerCheck:
    def stub(self, tmp_path):
        m = model()
        stub = SimpleNamespace(base=tmp_path, model=m, detect=m, drift=None, _reference_due=set(), _unknown={}, _alerted={}, notes=[],
                               settings=Settings(), sent=[])
        stub.note = stub.notes.append
        stub._send_status = lambda: stub.sent.append(stub.drift and stub.drift.get("alert"))
        stub._forget_drift = lambda cams: Worker._forget_drift(stub, cams)
        stub.check = lambda frames: Worker._check_drift(stub, frames)
        return stub

    def test_the_first_empty_board_is_the_reference_then_a_moved_camera_is_named_and_raised_once(self, tmp_path):
        w = self.stub(tmp_path)
        base = scene(noise=0.0)
        w.check(base)
        assert w.drift["level"] == "ok" and len(w.notes) == 1 and (tmp_path / "reference" / "cam0.png").exists()
        w.check(scene(noise=2.0))
        assert w.drift["level"] == "ok" and not w.drift["warned"] and w.drift["alert"] is None
        w.check(moved(base, turn(1.5), cams=(2,)))
        assert w.drift["level"] == "warn" and list(w.drift["warned"]) == ["2"] and "camera 3" in w.notes[-1]
        assert [a["cam"] for a in w.drift["alert"]["cams"]] == [2] and w.drift["alert"]["cams"][0]["mm"] > 4
        Worker.dismiss_drift(w)
        assert w.drift["alert"] is None
        w.check(moved(base, turn(1.5), cams=(2,)))
        assert w.drift["alert"] is None and w.drift["level"] == "warn"            # the same offset: OK holds

    def test_the_pop_up_comes_back_when_the_offset_grows_or_another_camera_moves(self, tmp_path):
        w = self.stub(tmp_path)
        base = scene(noise=0.0)
        w.check(base)
        w.check(moved(base, turn(1.2), cams=(2,)))
        first = w.drift["alert"]["cams"][0]["mm"]
        Worker.dismiss_drift(w)
        w.check(moved(base, turn(1.5), cams=(2,)))
        assert w.drift["alert"] is None                                           # grown by less than 3 mm
        bigger = turn(1.2 * (first + 3.5) / first)
        w.check(moved(base, bigger, cams=(2,)))
        assert w.drift["alert"] and w.drift["alert"]["cams"][0]["mm"] >= first + 3.0
        Worker.dismiss_drift(w)
        w.check(moved(moved(base, bigger, cams=(2,)), shift(8, 0), cams=(0,)))
        assert [a["cam"] for a in w.drift["alert"]["cams"]] == [0, 2]

    def test_a_camera_named_once_stays_named_until_it_gets_a_new_reference(self, tmp_path):
        w = self.stub(tmp_path)
        base = scene(noise=0.0)
        w.check(base)
        w.check(moved(base, turn(1.5), cams=(0, 2)))
        assert sorted(w.drift["warned"]) == ["0", "2"]
        w.check(base)
        assert sorted(w.drift["warned"]) == ["0", "2"] and w.drift["warned"]["0"]["mm"] < 1.0
        w._reference_due = {2}                                                    # camera 3 was calibrated anew
        w._forget_drift({2})
        assert list(w.drift["warned"]) == ["0"] and [a["cam"] for a in w.drift["alert"]["cams"]] == [0]
        w.check(moved(base, turn(1.5), cams=(2,)))
        assert not w._reference_due and list(w.drift["warned"]) == ["0"]
        w.check(moved(base, turn(1.5), cams=(2,)))
        assert w.drift["cams"]["2"]["mm"] < 0.5                                   # measured against its new reference

    def test_a_camera_that_cannot_be_judged_three_times_in_a_row_is_named(self, tmp_path):
        w = self.stub(tmp_path)
        base = scene(noise=0.0)
        w.check(base)
        other = {**base, 1: np.random.default_rng(1).integers(0, 255, base[1].shape, dtype=np.uint8)}
        w.check(other)
        w.check(other)
        assert not w.drift["warned"]
        w.check(base)                                                             # a clear picture in between starts the count again
        w.check(other)
        w.check(other)
        assert not w.drift["warned"]
        w.check(other)
        assert w.drift["warned"] == {"1": {"mm": None, "mismatch": True}} and w.drift["alert"]["cams"][0]["mismatch"]

    def test_a_new_model_makes_the_next_empty_board_the_reference(self, tmp_path):
        w = self.stub(tmp_path)
        base = scene(noise=0.0)
        w.check(base)
        w._reference_due = {0, 1, 2}
        w.check(moved(base, shift(8, 0)))
        assert w.drift["level"] == "ok" and not w._reference_due
        w.check(moved(base, shift(8, 0)))
        assert w.drift["level"] == "ok"                                           # measured against the new reference
