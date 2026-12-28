"""The dart detection is switched on but cannot start: no board model, no cameras, packages missing. Breakfast keeps running."""
import json
import logging
import sys
import threading
import time
from pathlib import Path

from breakfast import source_direct
from breakfast.detection import cameras, source, worker
from tests.test_detection import model

ROOT = Path(__file__).resolve().parent.parent


class Out:
    """The queue to Breakfast; `on_put` runs with every message."""

    def __init__(self, on_put=None):
        self.messages, self.on_put = [], on_put

    def put(self, msg):
        self.messages.append(msg)
        if self.on_put:
            self.on_put(len(self.messages))


def test_a_missing_board_model_is_waited_for_and_reported(tmp_path, monkeypatch, caplog):
    monkeypatch.setattr(worker, "MODEL_WAIT_S", 0.01)
    path = tmp_path / "detection" / "calib_model.json"

    def write_on_third(n):
        if n == 3:
            path.parent.mkdir(parents=True)
            path.write_text(json.dumps(model().to_json()))

    out = Out(write_on_third)
    with caplog.at_level(logging.WARNING, logger="breakfast.detection"):
        assert worker.wait_for_model({"dir": str(tmp_path / "detection")}, out) is True
    assert out.messages == [{"type": "worker", "ok": False, "status": "no_model", "count": 0, "cameras": []}] * 3
    assert len([r for r in caplog.records if "board model" in r.getMessage()]) == 1           # said once, not with every look


def test_a_broken_board_model_does_not_end_the_worker(tmp_path, monkeypatch):
    monkeypatch.setattr(worker, "MODEL_WAIT_S", 0.01)
    path = tmp_path / "calib_model.json"
    path.write_text("{not json")
    stop = threading.Event()
    out = Out(lambda n: stop.set() if n == 2 else None)
    assert worker.wait_for_model({"model": str(path)}, out, stop) is False
    assert [m["status"] for m in out.messages] == ["no_model", "no_model"]


def test_a_model_that_is_there_starts_at_once(tmp_path):
    path = tmp_path / "calib_model.json"
    path.write_text(json.dumps(model().to_json()))
    out = Out()
    assert worker.wait_for_model({"model": str(path)}, out) is True
    assert out.messages == []


def test_a_worker_that_keeps_ending_is_restarted_more_and_more_slowly():
    pause, pauses = source.RESTART_S / 2, []
    for _ in range(7):
        pause = source.next_pause(pause, ran_s=0.5)
        pauses.append(pause)
    assert pauses == [3.0, 6.0, 12.0, 24.0, 48.0, 60.0, 60.0]
    assert source.next_pause(60.0, ran_s=source.STABLE_S + 1) == source.RESTART_S      # it ran fine for a while: quick again


def test_a_detection_that_cannot_be_loaded_leaves_breakfast_running(monkeypatch, caplog):
    monkeypatch.setitem(sys.modules, "breakfast.detection.source", None)               # the import fails, as without OpenCV
    with caplog.at_level(logging.ERROR):
        assert source_direct._camera_source({"enabled": True}, lambda data: None, lambda ok: None) is None
    assert "cannot be loaded" in caplog.text


def test_a_processor_numpy_does_not_support_leaves_breakfast_running(monkeypatch, caplog):
    class Refusing:
        """Fails the import the way numpy does on such a processor."""

        def find_spec(self, name, path=None, target=None):
            if name == "breakfast.detection.source":
                raise RuntimeError("NumPy was built with baseline optimizations: \n(X86_V2) but your machine doesn't support:\n(X86_V2).")

    monkeypatch.delitem(sys.modules, "breakfast.detection.source")
    monkeypatch.setattr(sys, "meta_path", [Refusing(), *sys.meta_path])
    with caplog.at_level(logging.ERROR):
        assert source_direct._camera_source({"enabled": True}, lambda data: None, lambda ok: None) is None
    assert "baseline optimizations: (X86_V2)" in caplog.text and "processor" in caplog.text


def test_a_camera_that_cannot_be_opened_is_logged_once(tmp_path, monkeypatch, caplog):
    monkeypatch.setattr(cameras, "RETRY_S", 0.01)

    class Closed:
        def isOpened(self):
            return False

        def release(self):
            pass

    tries = []
    cam = cameras.DeviceCamera(str(tmp_path / "no-camera"))
    monkeypatch.setattr(cam, "_open", lambda: tries.append(1) or Closed())
    with caplog.at_level(logging.WARNING):
        cam.start()
        deadline = time.monotonic() + 2.0
        while len(tries) < 4 and time.monotonic() < deadline:
            time.sleep(0.01)
        cam.stop()
    assert len(tries) >= 4 and cam.error == "not found"
    assert len([r for r in caplog.records if "cannot open" in r.getMessage()]) == 1


def test_a_camera_that_is_there_but_cannot_be_opened_is_in_use(tmp_path, monkeypatch):
    class Closed:
        def isOpened(self):
            return False

        def release(self):
            pass

    device = tmp_path / "video0"
    device.write_text("")
    cam = cameras.DeviceCamera(str(device))
    monkeypatch.setattr(cam, "_open", lambda: Closed())
    cam.start()
    deadline = time.monotonic() + 2.0
    while cam.error == "starting" and time.monotonic() < deadline:
        time.sleep(0.01)
    cam.stop()
    assert cam.error == "in use"


def test_a_camera_that_cannot_be_read_shows_as_no_cameras():
    fine, broken = {"error": None, "fps": 30.0}, {"error": "cannot open", "fps": 0.0}
    assert worker.board_status("ready", [fine, fine, fine]) == "ready"
    assert worker.board_status("starting", [fine, broken, fine]) == "no_cameras"


def test_no_default_fits_one_machine_only():
    assert worker.DEFAULT_DEVICES == ["/dev/cam0", "/dev/cam1", "/dev/cam2"]
    for name in ("config.toml.example", "docker-compose.detection.yml", "tools/detection_deploy.sh"):
        text = (ROOT / name).read_text()
        assert "pci-0000" not in text and "/dev/video1" not in text, name


def test_the_cameras_come_from_the_ports_then_the_devices_then_the_default_names(monkeypatch):
    from breakfast.detection import devices
    monkeypatch.setattr(devices, "VIDEO_DIR", "/video")
    assert devices.device_paths({"ports": ["1.1.1", "1.1.2", "1.1.3"], "devices": ["/dev/a"]}) == ["/video/1.1.1", "/video/1.1.2", "/video/1.1.3"]
    assert devices.device_paths({"devices": ["/dev/a", "/dev/b", "/dev/c"]}) == ["/dev/a", "/dev/b", "/dev/c"]
    assert devices.device_paths({"ports": ["1.1.1", "1.1.1", "1.1.3"]}) == devices.DEFAULT_DEVICES
    assert devices.device_paths({}) == devices.DEFAULT_DEVICES


class FakeParent:
    def __init__(self, checks_alive):
        self.left = checks_alive

    def is_alive(self):
        self.left -= 1
        return self.left >= 0


def test_the_worker_ends_when_breakfast_is_gone():
    left = []
    worker.watch_parent(FakeParent(3), interval=0, leave=lambda: left.append(True))
    assert left == [True]


def test_without_a_parent_process_nothing_is_watched():
    left = []
    worker.watch_parent(None, interval=0, leave=lambda: left.append(True))       # pytest itself was not started by multiprocessing
    assert left == []


def _orphan(beat):
    threading.Thread(target=worker.watch_parent, kwargs={"interval": 0.05}, daemon=True).start()
    while True:
        Path(beat).write_text(str(time.monotonic()))
        time.sleep(0.05)


def _backend(beat):
    import multiprocessing
    multiprocessing.get_context("spawn").Process(target=_orphan, args=(beat,), daemon=True).start()
    while True:
        time.sleep(1)


def test_a_killed_backend_takes_its_worker_with_it(tmp_path):
    import multiprocessing
    beat = tmp_path / "beat"
    backend = multiprocessing.get_context("spawn").Process(target=_backend, args=(str(beat),))
    backend.start()
    deadline = time.monotonic() + 30
    while not beat.exists() and time.monotonic() < deadline:
        time.sleep(0.05)
    assert beat.exists(), "the worker did not start"
    backend.kill()                                         # no clean exit: `daemon` cannot end the worker
    backend.join(5)
    time.sleep(1.0)
    last = beat.read_text()
    time.sleep(0.5)
    assert beat.read_text() == last, "the worker still runs"


class FakeContext:
    """The spawn context of `CameraSource` without processes: a worker that stays alive until it is terminated."""

    def __init__(self):
        self.procs = []

    def Queue(self):
        import queue
        return queue.Queue()

    def Process(self, **kwargs):
        ctx = self

        class Proc:
            alive, joined = False, False

            def start(self):
                self.alive = True
                ctx.procs.append(self)

            def is_alive(self):
                return self.alive

            def terminate(self):
                self.alive = False

            def join(self, timeout=None):
                self.joined = True
        return Proc()


def test_stopping_the_detection_ends_its_worker_and_starts_no_new_one(monkeypatch):
    monkeypatch.setattr(source, "RESTART_S", 0.02)
    monkeypatch.setattr(source, "SILENT_S", 0.2)
    cs = source.CameraSource({}, lambda data: None, lambda ok: None)
    cs._ctx = FakeContext()
    cs.start()
    deadline = time.monotonic() + 2
    while not cs._ctx.procs and time.monotonic() < deadline:
        time.sleep(0.01)
    cs.stop()
    first = cs._ctx.procs[0]
    assert not first.alive and first.joined
    time.sleep(0.5)                                     # the supervisor would have started another one by now
    assert len(cs._ctx.procs) == 1


def test_restart_and_update_end_the_worker_before_breakfast_ends(monkeypatch):
    from breakfast import self_update
    from breakfast.web import server
    stopped, exits = [], []

    class Running:
        def stop(self):
            stopped.append(True)

    monkeypatch.setattr(source_direct, "_camera_source_running", Running())
    monkeypatch.setattr(server.os, "_exit", lambda code: exits.append(code))
    server._end_now()
    assert stopped == [True] and exits == [0]

    class Now:
        def __init__(self, delay, fn):
            self.fn = fn

        def start(self):
            self.fn()

    monkeypatch.setattr(self_update.threading, "Timer", Now)
    monkeypatch.setattr(self_update.os, "_exit", lambda code: exits.append(code))
    self_update._leave_for_handoff()
    assert stopped == [True, True] and exits == [0, 0]
