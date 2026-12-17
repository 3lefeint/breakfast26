"""The dart detection on Windows, without Windows: the cameras by USB port, opening them with DirectShow, the sizes they offer, the
exposure scale and the worker process of the standalone build. The Windows calls themselves are replaced."""
import multiprocessing

import cv2
import numpy as np
import pytest

from breakfast.detection import cameras, devices, devices_win


@pytest.fixture
def windows(monkeypatch):
    monkeypatch.setattr(devices, "WINDOWS", True)


def test_the_port_is_read_from_the_location_path_like_on_linux():
    assert devices_win.port_of_location(["PCIROOT(0)#PCI(1400)#USBROOT(0)#USB(1)#USB(3)#USBMI(0)"]) == "1.3"
    assert devices_win.port_of_location(["PCIROOT(0)#PCI(1400)#USBROOT(0)#USB(2)"]) == "2"
    assert devices_win.port_of_location(["ACPI(_SB_)#ACPI(PCI0)", "PCIROOT(0)#PCI(1400)#USBROOT(0)#USB(1)#USB(1)#USB(4)"]) == "1.1.4"
    assert devices_win.port_of_location(["ACPI(_SB_)#ACPI(PCI0)"]) is None
    assert devices_win.port_of_location([]) is None


def test_the_device_instance_is_read_from_a_directshow_path():
    path = "\\\\?\\usb#vid_046d&pid_0825&mi_00#7&1a2b3c4&0&0000#{65e8773d-8f56-11d0-a3b9-00a0c9223196}\\global"
    assert devices_win.instance_id_of(path) == "USB\\VID_046D&PID_0825&MI_00\\7&1A2B3C4&0&0000"
    assert devices_win.instance_id_of("OBS Virtual Camera") is None
    assert devices_win.instance_id_of(None) is None


def test_the_index_counts_every_device_also_one_without_a_port(monkeypatch, caplog):
    paths = ["virtual", None, "a", "b", "c", "d"]
    ports = {"virtual": None, "a": "1.3", "b": "1.1", "c": "1.2", "d": "1.3"}
    monkeypatch.setattr(devices_win, "_directshow_paths", lambda: paths)
    monkeypatch.setattr(devices_win, "_port_of_device", lambda path: ports[path])
    assert devices_win.cameras() == {"1.3": 2, "1.1": 3, "1.2": 4}
    assert "two cameras on USB port 1.3" in caplog.text


def test_on_windows_a_camera_is_named_and_found_by_its_port(windows, monkeypatch):
    monkeypatch.setattr(devices_win, "cameras", lambda: {"1.3": 2, "1.1": 0})
    assert devices.found() == ["1.1", "1.3"]
    assert devices.path_of("1.3") == "usb:1.3"
    assert devices.device_paths({"ports": ["1.1", "1.3", "1.2"]}) == ["usb:1.1", "usb:1.3", "usb:1.2"]
    assert devices._windows_index("usb:1.3") == 2 and devices._windows_index("usb:1.2") is None
    assert devices._windows_index("1") == 1                         # a number in `[cameras] devices`
    assert devices.present("usb:1.1") and not devices.present("usb:1.2")


class FakeCapture:
    calls = []

    def __init__(self, *args):
        self.opened = bool(args) and args[0] is not None
        FakeCapture.calls.append(("open", *args))

    def isOpened(self):
        return self.opened

    def set(self, prop, value):
        FakeCapture.calls.append((prop, value))


def test_directshow_is_opened_by_the_index_and_given_the_size_before_mjpg(windows, monkeypatch):
    monkeypatch.setattr(devices_win, "cameras", lambda: {"1.3": 2})
    monkeypatch.setattr(cv2, "VideoCapture", FakeCapture)
    FakeCapture.calls = []
    assert devices.open_capture("usb:1.3", 1280, 720, 30).isOpened()
    assert FakeCapture.calls == [("open", 2, cv2.CAP_DSHOW), (cv2.CAP_PROP_FPS, 30), (cv2.CAP_PROP_FRAME_WIDTH, 1280),
                                 (cv2.CAP_PROP_FRAME_HEIGHT, 720), (cv2.CAP_PROP_FOURCC, cv2.VideoWriter_fourcc(*"MJPG"))]
    FakeCapture.calls = []
    assert not devices.open_capture("usb:1.2", 1280, 720, 30).isOpened()      # unplugged: a capture that is not open
    assert FakeCapture.calls == [("open",)]


def test_on_windows_a_camera_that_is_there_but_cannot_be_opened_is_in_use(windows, monkeypatch):
    monkeypatch.setattr(devices_win, "cameras", lambda: {"1.3": 2})
    monkeypatch.setattr(cv2, "VideoCapture", lambda *a: type("Closed", (), {"isOpened": lambda self: False, "release": lambda self: None,
                                                                           "set": lambda self, *a: None})())
    for path, reason in (("usb:1.3", "in use"), ("usb:1.2", "not found")):
        cam = cameras.DeviceCamera(path).start()
        cam._stop.wait(0.3)
        cam.stop()
        assert cam.error == reason


def test_the_exposure_is_given_on_the_directshow_scale(windows):
    assert devices.exposure_value(78) == -7                 # 7.8 ms is 1/128 s
    assert devices.exposure_value(100) == -7                # 10 ms: the nearest step
    assert devices.exposure_value(10) == -10
    assert devices.exposure_value(5000) == -1               # half a second


def test_on_linux_the_exposure_stays_in_units_of_100_microseconds():
    assert devices.exposure_value(200) == 200


class Cap:
    def __init__(self):
        self.calls = []

    def set(self, prop, value):
        self.calls.append((prop, value))


def test_directshow_gets_the_exposure_first_then_the_automatic_off(windows):
    cam, cap = cameras.DeviceCamera("usb:1.1"), Cap()
    cam.set_controls(78, 4600)
    cam._apply_controls(cap)
    assert cap.calls == [(cv2.CAP_PROP_EXPOSURE, -7), (cv2.CAP_PROP_AUTO_EXPOSURE, 0), (cv2.CAP_PROP_AUTO_WB, 0),
                         (cv2.CAP_PROP_WB_TEMPERATURE, 4600)]
    cap.calls.clear()
    cam.set_controls(0, 0)
    cam._apply_controls(cap)
    assert cap.calls == [(cv2.CAP_PROP_AUTO_EXPOSURE, 1), (cv2.CAP_PROP_AUTO_WB, 1)]


class ProbeCapture:
    """A camera that gives 640x480 and 1280x720 at 30 pictures a second, 1920x1080 at 5, and 1024x768 as 1280x720."""
    RATES = {(640, 480): 30, (1280, 720): 30, (1920, 1080): 5}

    def __init__(self, clock, w, h, opened=True):
        self.clock, self.opened = clock, opened
        self.size = (1280, 720) if (w, h) == (1024, 768) else (w, h)
        self.rate = self.RATES.get(self.size, 30)

    def isOpened(self):
        return self.opened

    def read(self):
        self.clock.t += 1.0 / self.rate
        return True, np.zeros((self.size[1], self.size[0], 3), np.uint8)

    def release(self):
        pass


class Clock:
    t = 0.0

    def __call__(self):
        return self.t


def test_the_sizes_a_windows_camera_offers_are_found_by_trying_them():
    clock = Clock()
    sizes = [(640, 480), (1024, 768), (1280, 720), (1920, 1080)]
    opened = []

    def opener(path, w, h, fps):
        opened.append((path, w, h, fps))
        return ProbeCapture(clock, w, h)

    assert devices.probe_formats("usb:1.1", sizes, opener, clock) == ["640x480", "1280x720"]
    assert opened == [("usb:1.1", w, h, 30) for w, h in sizes]


def test_a_camera_held_by_another_program_offers_no_sizes():
    clock = Clock()
    tries = []

    def opener(path, w, h, fps):
        tries.append((w, h))
        return ProbeCapture(clock, w, h, opened=False)

    assert devices.probe_formats("usb:1.1", opener=opener, clock=clock) is None          # asked again later
    assert len(tries) == 1


def test_on_windows_two_cameras_are_never_opened_or_tried_at_once(windows):
    """OpenCV's DirectShow layer has one state for all cameras of a process: two threads opening at once crashed Breakfast."""
    import threading
    import time as time_mod
    busy, overlaps = [0], []

    class Slow:
        def __init__(self, w, h):
            self.size = (w, h)

        def isOpened(self):
            return True

        def read(self):
            return True, np.zeros((self.size[1], self.size[0], 3), np.uint8)

        def release(self):
            busy[0] -= 1

    def opener(path, w, h, fps):
        busy[0] += 1
        if busy[0] > 1:
            overlaps.append(path)
        time_mod.sleep(0.01)
        return Slow(w, h)

    threads = [threading.Thread(target=devices.probe_formats, args=(f"usb:1.{i}", [(640, 480), (800, 600)], opener)) for i in range(3)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert overlaps == []


def test_an_opencv_error_while_opening_is_a_camera_that_is_not_open(windows, monkeypatch):
    monkeypatch.setattr(devices_win, "cameras", lambda: {"1.3": 2})

    def broken(*args):
        if args:
            raise cv2.error("Unknown C++ exception from OpenCV code")
        return FakeCapture()

    monkeypatch.setattr(cv2, "VideoCapture", broken)
    assert not devices.open_capture("usb:1.3", 800, 600, 30).isOpened()


def test_on_windows_the_sizes_are_tried(windows, monkeypatch):
    monkeypatch.setattr(devices, "probe_formats", lambda path: ["640x480"] if path == "usb:1.1" else [])
    assert devices.formats("usb:1.1") == ["640x480"]


def test_a_process_started_by_multiprocessing_does_not_start_the_app_again(monkeypatch):
    """The standalone build starts the detection worker as itself: `freeze_support` has to come before anything of the app."""
    import main
    from breakfast import frozen

    class Stop(Exception):
        pass

    def freeze_support():
        raise Stop

    monkeypatch.setattr(multiprocessing, "freeze_support", freeze_support)
    monkeypatch.setattr(frozen, "is_frozen", lambda: pytest.fail("the app went on"))
    with pytest.raises(Stop):
        main.main()


def test_a_diagnostics_port_in_use_is_an_error_not_a_second_listener(caplog):
    """On Windows SO_REUSEADDR let a new worker bind the port of a hung one, and Breakfast talked to the hung one."""
    from http.server import BaseHTTPRequestHandler
    first = devices.diag_server(0, BaseHTTPRequestHandler)
    port = first.server_address[1]
    try:
        with pytest.raises(OSError):
            devices.diag_server(port, BaseHTTPRequestHandler)
        assert "is in use" in caplog.text
    finally:
        first.server_close()
