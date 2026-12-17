"""Which video devices the board cameras are. On the Linux board host the udev rule of `tools/detection_host/install.sh` puts one node per
camera into `VIDEO_DIR`, named after its USB port without the bus number (`1.1.1`); `[cameras] ports` in config.toml names the three
cameras, in the order of the board, by that port. Without `ports` the list `devices` is used, without that `DEFAULT_DEVICES`.

On Windows there is no such folder: `devices_win` finds the cameras by the USB port in the location path Windows keeps for them, in
the same form, and a camera is named `usb:<port>`; it is opened with DirectShow by the index it has at that moment.

`[cameras] resolutions` gives the picture size of every camera (`"1280x720"`, in the order of the board); a camera without one takes
`width` x `height` (800 x 600). `formats` lists the sizes a camera offers."""
import contextlib
import logging
import math
import os
import re
import socket
import struct
import sys
import threading
import time

log = logging.getLogger(__name__)
VIDEO_DIR = "/dev/breakfast-video"
DEFAULT_DEVICES = ["/dev/cam0", "/dev/cam1", "/dev/cam2"]     # the names the compose files of older installations give the cameras in the container
PORT_RE = re.compile(r"^[0-9]+(\.[0-9]+)*$")
SIZE_RE = re.compile(r"^([1-9][0-9]{1,4})x([1-9][0-9]{1,4})$")
DEFAULT_SIZE = (800, 600)
MIN_FPS = 30                        # a size is offered when the camera gives MJPG pictures at least this often
WINDOWS = sys.platform == "win32"
USB_PREFIX = "usb:"                 # a Windows camera named by its USB port
DIAG_HOST = "127.0.0.1" if WINDOWS else "0.0.0.0"   # the diagnostics page of the worker: on Windows only for Breakfast itself (no firewall prompt)
PROBE_SIZES = [(640, 480), (800, 600), (1024, 768), (1280, 720), (1280, 960), (1920, 1080)]     # what is tried on Windows
PROBE_FRAMES = 12                   # pictures read to measure the rate of a size on Windows
_DSHOW_LOCK = threading.RLock()     # OpenCV keeps the DirectShow cameras of a process in one shared object that is not thread-safe


def dshow_lock():
    """Held while a camera is opened, set up or closed: on Windows two threads doing that at once crash the process (OpenCV's
    DirectShow layer has one state for all cameras); elsewhere a lock that is not needed."""
    return _DSHOW_LOCK if WINDOWS else contextlib.nullcontext()


def valid_ports(ports):
    """True for three different USB ports like `1.1.1`."""
    return isinstance(ports, list) and len(ports) == 3 and all(isinstance(p, str) and PORT_RE.match(p) for p in ports) and len(set(ports)) == 3


def found():
    """The USB ports of the cameras that are plugged in (the nodes of `VIDEO_DIR`, on Windows the ports `devices_win` reads), sorted."""
    if WINDOWS:
        from breakfast.detection import devices_win
        return sorted(devices_win.cameras())
    try:
        return sorted(n for n in os.listdir(VIDEO_DIR) if PORT_RE.match(n))
    except OSError:
        return []


def path_of(port):
    return USB_PREFIX + port if WINDOWS else os.path.join(VIDEO_DIR, port)


def _windows_index(path):
    """The DirectShow index of a Windows camera: by its USB port (`usb:1.3`), or a plain number in `[cameras] devices`."""
    if path.startswith(USB_PREFIX):
        from breakfast.detection import devices_win
        return devices_win.cameras().get(path[len(USB_PREFIX):])
    return int(path) if path.isdigit() else None


def present(path):
    """Whether the camera at `path` is plugged in (so one that cannot be opened is held by another program)."""
    return _windows_index(path) is not None if WINDOWS else os.path.exists(path)


def open_capture(path, width, height, fps=None):
    """The opened `cv2.VideoCapture` of the camera at `path`, asked for MJPG at `width` x `height`; check `isOpened()`. On Windows
    DirectShow sets up the stream anew for each of these settings, so the order there is rate, size, then MJPG: the size alone would
    give the camera's uncompressed format, which is slow at large sizes."""
    import cv2
    if WINDOWS:
        with dshow_lock():
            index = _windows_index(path)
            if index is None:
                return cv2.VideoCapture()
            try:
                cap = cv2.VideoCapture(index, cv2.CAP_DSHOW)
                if cap.isOpened():
                    if fps:
                        cap.set(cv2.CAP_PROP_FPS, fps)
                    cap.set(cv2.CAP_PROP_FRAME_WIDTH, width)
                    cap.set(cv2.CAP_PROP_FRAME_HEIGHT, height)
                    cap.set(cv2.CAP_PROP_FOURCC, cv2.VideoWriter_fourcc(*"MJPG"))
                return cap
            except cv2.error as e:
                log.warning("camera %s (index %s): DirectShow failed to open it: %s", path, index, e)
                return cv2.VideoCapture()
    cap = cv2.VideoCapture(path, cv2.CAP_V4L2)
    cap.set(cv2.CAP_PROP_FOURCC, cv2.VideoWriter_fourcc(*"MJPG"))
    cap.set(cv2.CAP_PROP_FRAME_WIDTH, width)
    cap.set(cv2.CAP_PROP_FRAME_HEIGHT, height)
    if fps:
        cap.set(cv2.CAP_PROP_FPS, fps)
    return cap


def close_capture(cap):
    with dshow_lock():
        cap.release()


def diag_server(port, handler):
    """The HTTP server of the worker's diagnostics page on `DIAG_HOST`. On Windows it binds the port exclusively: with the usual
    SO_REUSEADDR a second process binds the same port without an error there, and Breakfast then talks to the first one (a worker left
    over from before). A port in use ends the worker with a clear line instead."""
    from http.server import ThreadingHTTPServer

    class Server(ThreadingHTTPServer):
        allow_reuse_address = not WINDOWS

        def server_bind(self):
            if WINDOWS:
                self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
            super().server_bind()
    try:
        return Server((DIAG_HOST, port), handler)
    except OSError as e:
        log.error("port %s of the detection page is in use (a detection worker left over from before?): %s", port, e)
        raise


def exposure_value(units):
    """The exposure for OpenCV from units of 100 microseconds: as it is for V4L2, on Windows the DirectShow scale (log2 of seconds,
    -7 is 1/128 s), rounded to the nearest step."""
    return round(math.log2(units * 1e-4)) if WINDOWS else units


def device_paths(cfg):
    """The devices of the three cameras for the `[cameras]` section `cfg`: by `ports`, else `devices`, else the default names."""
    ports = cfg.get("ports")
    if valid_ports(ports):
        return [path_of(p) for p in ports]
    return cfg.get("devices") or DEFAULT_DEVICES


def parse_size(text):
    """(width, height) of a size like `1280x720`, None for anything else."""
    m = SIZE_RE.match(text) if isinstance(text, str) else None
    return (int(m.group(1)), int(m.group(2))) if m else None


def size_key(size):
    return f"{int(size[0])}x{int(size[1])}"


def valid_resolutions(values):
    """True for a list of three sizes like `1280x720` (one per camera)."""
    return isinstance(values, list) and len(values) == 3 and all(parse_size(v) for v in values)


def sizes(cfg, count=3):
    """The picture size of every camera for the `[cameras]` section `cfg`: `resolutions`, else `width` x `height` for all."""
    base = (int(cfg.get("width", DEFAULT_SIZE[0])), int(cfg.get("height", DEFAULT_SIZE[1])))
    chosen = cfg.get("resolutions") if isinstance(cfg.get("resolutions"), list) else []
    return [parse_size(chosen[i]) if i < len(chosen) and parse_size(chosen[i]) else base for i in range(count)]


def detect_full(cfg):
    """Whether the darts are looked for in the whole picture (`[cameras] detect_full`), not in one made 800 pixels wide."""
    return cfg.get("detect_full") is True


# V4L2: the formats of a capture device, read with three ioctls (Linux only). The structs are those of linux/videodev2.h.
_BUF_TYPE_VIDEO_CAPTURE = 1
_FRMSIZE_DISCRETE = 1
_FRMIVAL_DISCRETE = 1
_MJPG = struct.unpack("<I", b"MJPG")[0]


def _iowr(nr, size):
    return (3 << 30) | (size << 16) | (ord("V") << 8) | nr


_ENUM_FRAMESIZES = _iowr(74, 44)       # struct v4l2_frmsizeenum
_ENUM_FRAMEINTERVALS = _iowr(75, 52)   # struct v4l2_frmivalenum


def _enum(fd, request, packed, ioctl):
    """One entry of an enumeration (the struct filled in by the driver), or None after the last one."""
    buf = bytearray(packed)
    try:
        ioctl(fd, request, buf)                  # a mutable buffer is filled in place
    except OSError:
        return None
    return bytes(buf)


def _frame_sizes(fd, ioctl):
    out = []
    for i in range(64):
        buf = _enum(fd, _ENUM_FRAMESIZES, struct.pack("<III8I", i, _MJPG, 0, *([0] * 8)), ioctl)
        if buf is None:
            break
        _, _, kind, w, h = struct.unpack_from("<IIIII", buf)
        if kind != _FRMSIZE_DISCRETE:
            break
        out.append((w, h))
    return out


def _fastest(fd, size, ioctl):
    """The most pictures per second the camera gives at `size` in MJPG, 0 when it says nothing."""
    best = 0.0
    for i in range(32):
        buf = _enum(fd, _ENUM_FRAMEINTERVALS, struct.pack("<IIIII8I", i, _MJPG, size[0], size[1], 0, *([0] * 8)), ioctl)
        if buf is None:
            break
        kind, num, den = struct.unpack_from("<III", buf, 16)
        if kind != _FRMIVAL_DISCRETE:
            break
        if num:
            best = max(best, den / num)
    return best


def formats(path, ioctl=None):
    """The picture sizes the camera at `path` gives in MJPG at `MIN_FPS` or more, as `1280x720`, smallest first. None where it
    cannot be asked (no such device; on Windows also a camera another program holds): ask again later."""
    if WINDOWS:
        return probe_formats(path)
    if ioctl is None:
        try:
            import fcntl
        except ImportError:
            return []
        ioctl = fcntl.ioctl
    try:
        fd = os.open(path, os.O_RDWR | os.O_NONBLOCK)
    except OSError:
        return None
    try:
        found = [s for s in _frame_sizes(fd, ioctl) if _fastest(fd, s, ioctl) >= MIN_FPS - 0.5]
    finally:
        os.close(fd)
    return [f"{w}x{h}" for w, h in sorted(set(found), key=lambda s: (s[0] * s[1], s[0]))]


def probe_formats(path, sizes=PROBE_SIZES, opener=None, clock=time.monotonic):
    """The sizes of `sizes` the camera at `path` gives at `MIN_FPS` or more, found by trying each (Windows has no list a program can
    read without DirectShow's format interfaces): it opens the camera, asks for the size and measures the rate of a few pictures. A
    size the camera does not have comes back as another one and is left out. Takes about a second per size, one camera after the
    other (`dshow_lock`). None when the camera cannot be opened."""
    with dshow_lock():
        return _probe(path, sizes, opener or open_capture, clock)


def _probe(path, sizes, opener, clock):
    out = []
    for w, h in sizes:
        cap = opener(path, w, h, MIN_FPS)
        try:
            if not cap.isOpened():
                return out or None               # gone or held by another program: no use trying the other sizes
            for _ in range(3):                   # the first pictures come late
                cap.read()
            t0, got = clock(), 0
            for _ in range(PROBE_FRAMES):
                ok, frame = cap.read()
                if not ok or frame is None or frame.shape[1] != w or frame.shape[0] != h:
                    break
                got += 1
            took = clock() - t0
            if got == PROBE_FRAMES and took > 0 and got / took >= MIN_FPS - 5:      # a measured rate is never exactly 30
                out.append(f"{w}x{h}")
        finally:
            cap.release()
    return out


def snapshot(path, width=800, height=600):
    """One JPEG picture of the camera at `path`, None when it cannot be opened (missing, or held by another program)."""
    import cv2
    if WINDOWS:                                    # while the sizes of a camera are tried: no picture this time, rather than a queue
        if not _DSHOW_LOCK.acquire(timeout=1.0):
            return None
        try:
            return _snapshot(cv2, path, width, height)
        finally:
            _DSHOW_LOCK.release()
    return _snapshot(cv2, path, width, height)


def _snapshot(cv2, path, width, height):
    cap = open_capture(path, width, height)
    try:
        if not cap.isOpened():
            return None
        for _ in range(5):                    # the first pictures of a camera that was just opened are dark
            ok, frame = cap.read()
        if not ok or frame is None:
            return None
        ok, jpg = cv2.imencode(".jpg", frame, [cv2.IMWRITE_JPEG_QUALITY, 70])
        return jpg.tobytes() if ok else None
    finally:
        cap.release()
