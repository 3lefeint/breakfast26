"""Which video devices the board cameras are. On the Linux board host the udev rule of `tools/detection_host/install.sh` puts one node per
camera into `VIDEO_DIR`, named after its USB port without the bus number (`1.1.1`); `[cameras] ports` in config.toml names the three
cameras, in the order of the board, by that port. Without `ports` the list `devices` is used, without that `DEFAULT_DEVICES`.

`[cameras] resolutions` gives the picture size of every camera (`"1280x720"`, in the order of the board); a camera without one takes
`width` x `height` (800 x 600). `formats` lists the sizes a camera offers."""
import os
import re
import struct

VIDEO_DIR = "/dev/breakfast-video"
DEFAULT_DEVICES = ["/dev/cam0", "/dev/cam1", "/dev/cam2"]     # the names the compose files of older installations give the cameras in the container
PORT_RE = re.compile(r"^[0-9]+(\.[0-9]+)*$")
SIZE_RE = re.compile(r"^([1-9][0-9]{1,4})x([1-9][0-9]{1,4})$")
DEFAULT_SIZE = (800, 600)
MIN_FPS = 30                        # a size is offered when the camera gives MJPG pictures at least this often


def valid_ports(ports):
    """True for three different USB ports like `1.1.1`."""
    return isinstance(ports, list) and len(ports) == 3 and all(isinstance(p, str) and PORT_RE.match(p) for p in ports) and len(set(ports)) == 3


def found():
    """The USB ports of the cameras that are plugged in (the nodes of `VIDEO_DIR`), sorted."""
    try:
        return sorted(n for n in os.listdir(VIDEO_DIR) if PORT_RE.match(n))
    except OSError:
        return []


def path_of(port):
    return os.path.join(VIDEO_DIR, port)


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
    """The picture sizes the camera at `path` gives in MJPG at `MIN_FPS` or more, as `1280x720`, smallest first. Empty where it
    cannot be asked (another system than Linux, no such device)."""
    if ioctl is None:
        try:
            import fcntl
        except ImportError:
            return []
        ioctl = fcntl.ioctl
    try:
        fd = os.open(path, os.O_RDWR | os.O_NONBLOCK)
    except OSError:
        return []
    try:
        found = [s for s in _frame_sizes(fd, ioctl) if _fastest(fd, s, ioctl) >= MIN_FPS - 0.5]
    finally:
        os.close(fd)
    return [f"{w}x{h}" for w, h in sorted(set(found), key=lambda s: (s[0] * s[1], s[0]))]


def snapshot(path, width=800, height=600):
    """One JPEG picture of the camera at `path`, None when it cannot be opened (missing, or held by another program)."""
    import cv2
    cap = cv2.VideoCapture(path, cv2.CAP_V4L2)
    try:
        if not cap.isOpened():
            return None
        cap.set(cv2.CAP_PROP_FOURCC, cv2.VideoWriter_fourcc(*"MJPG"))
        cap.set(cv2.CAP_PROP_FRAME_WIDTH, width)
        cap.set(cv2.CAP_PROP_FRAME_HEIGHT, height)
        for _ in range(5):                    # the first pictures of a camera that was just opened are dark
            ok, frame = cap.read()
        if not ok or frame is None:
            return None
        ok, jpg = cv2.imencode(".jpg", frame, [cv2.IMWRITE_JPEG_QUALITY, 70])
        return jpg.tobytes() if ok else None
    finally:
        cap.release()
