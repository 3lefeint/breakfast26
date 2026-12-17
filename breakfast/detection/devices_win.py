"""The board cameras on Windows, by USB port. OpenCV opens a DirectShow camera by its index, the place it has in the list of video
devices, and that order can change after a restart or when a camera is plugged in again. Identical cameras also share name and serial
number, so they can only be told apart by the USB port they are plugged into, the same as on Linux.

`cameras()` lists the video devices in the order OpenCV counts them and reads for each the location path Windows keeps for the device
(`PCIROOT(0)#PCI(1400)#USBROOT(0)#USB(1)#USB(3)#USBMI(0)`); the USB ports in it give the port in the form Linux uses (`1.3`).
Only the parsing runs on other systems (for the tests)."""
import ctypes
import logging
import re
import uuid

log = logging.getLogger(__name__)

_USB_RE = re.compile(r"#USB\((\d+)\)")


def port_of_location(paths):
    """The USB port (`1.3`) in the location paths of a device, None when none of them leads through a USB root hub."""
    for path in paths:
        root = path.upper().find("USBROOT(")
        if root < 0:
            continue
        ports = _USB_RE.findall(path.upper(), root)
        if ports:
            return ".".join(ports)
    return None


def instance_id_of(device_path):
    """The device instance id in a DirectShow device path: `\\\\?\\usb#vid_046d&pid_0825&mi_00#7&1a2b&0&0000#{guid}\\global` ->
    `USB\\VID_046D&PID_0825&MI_00\\7&1A2B&0&0000`. None for a path of another form (a virtual camera has none)."""
    if not device_path or not device_path.startswith("\\\\?\\"):
        return None
    body = device_path[4:]
    end = body.rfind("#{")
    if end < 0:
        return None
    return body[:end].replace("#", "\\").upper()


_last = None                             # the last list of cameras that was logged


def cameras():
    """{USB port: OpenCV DirectShow index} of the cameras plugged in now. A camera whose port cannot be read is left out; when two
    report the same port (two USB controllers) only the first is kept, with a warning."""
    out = {}
    paths = _directshow_paths()
    for index, path in enumerate(paths):
        port = _port_of_device(path) if path else None
        if port is None:
            continue
        if port in out:
            log.warning("two cameras on USB port %s (another USB controller); only the first can be used", port)
            continue
        out[port] = index
    global _last
    if out != _last:
        _last = out
        log.info("cameras found: %s (%d video devices)", ", ".join(f"port {p} = index {i}" for p, i in sorted(out.items())) or "none", len(paths))
    return out


# ---------------------------------------------------------------------- Windows only

class GUID(ctypes.Structure):
    _fields_ = [("Data1", ctypes.c_uint32), ("Data2", ctypes.c_ushort), ("Data3", ctypes.c_ushort), ("Data4", ctypes.c_ubyte * 8)]


class DEVPROPKEY(ctypes.Structure):
    _fields_ = [("fmtid", GUID), ("pid", ctypes.c_uint32)]


class VARIANT(ctypes.Structure):
    _fields_ = [("vt", ctypes.c_ushort), ("r1", ctypes.c_ushort), ("r2", ctypes.c_ushort), ("r3", ctypes.c_ushort),
                ("val", ctypes.c_void_p), ("rest", ctypes.c_void_p)]


def _guid(text):
    return GUID.from_buffer_copy(uuid.UUID(text).bytes_le)


CLSID_SystemDeviceEnum = "62BE5D10-60EB-11d0-BD3B-00A0C911CE86"
IID_ICreateDevEnum = "29840822-5B84-11D0-BD3B-00A0C911CE86"
CLSID_VideoInputDeviceCategory = "860BB310-5D01-11d0-BD3B-00A0C911CE86"
IID_IPropertyBag = "55272A00-42CB-11CE-8135-00AA004BB851"
COINIT_MULTITHREADED = 0
CLSCTX_INPROC_SERVER = 1
S_OK = 0
VT_BSTR = 8


def _call(obj, slot, argtypes=(), *args):
    """Call the method in `slot` of the vtable of the COM object `obj` with `args` of the ctypes types `argtypes`; returns the HRESULT."""
    vtable = ctypes.cast(obj, ctypes.POINTER(ctypes.POINTER(ctypes.c_void_p)))[0]
    proto = ctypes.WINFUNCTYPE(ctypes.c_long, ctypes.c_void_p, *argtypes)
    return proto(vtable[slot])(obj, *args)


def _release(obj):
    if obj:
        _call(obj, 2)                    # IUnknown::Release
    return ctypes.c_void_p()


def _directshow_paths():
    """The device path of every DirectShow video input device, in the order OpenCV counts them (None where a device has none, such as
    a virtual camera: it still takes its place in the count)."""
    P = ctypes.c_void_p
    ole32, oleaut32 = ctypes.windll.ole32, ctypes.windll.oleaut32
    init = ole32.CoInitializeEx(None, COINIT_MULTITHREADED)
    paths = []
    dev_enum, enum, moniker, bag = ctypes.c_void_p(), ctypes.c_void_p(), ctypes.c_void_p(), ctypes.c_void_p()
    try:
        hr = ole32.CoCreateInstance(ctypes.byref(_guid(CLSID_SystemDeviceEnum)), None, CLSCTX_INPROC_SERVER,
                                    ctypes.byref(_guid(IID_ICreateDevEnum)), ctypes.byref(dev_enum))
        if hr != S_OK:
            log.warning("cannot list the cameras (DirectShow: 0x%08x)", hr & 0xFFFFFFFF)
            return []
        category = _guid(CLSID_VideoInputDeviceCategory)
        if _call(dev_enum, 3, (P, P, ctypes.c_ulong), ctypes.addressof(category), ctypes.addressof(enum), 0) != S_OK or not enum:
            return []                    # S_FALSE: no video device at all
        iid_bag = _guid(IID_IPropertyBag)
        fetched = ctypes.c_ulong()
        while _call(enum, 3, (ctypes.c_ulong, P, P), 1, ctypes.addressof(moniker), ctypes.addressof(fetched)) == S_OK:  # IEnumMoniker::Next
            path = None
            if _call(moniker, 9, (P, P, P, P), None, None, ctypes.addressof(iid_bag), ctypes.addressof(bag)) == S_OK:  # BindToStorage
                var = VARIANT()
                if _call(bag, 3, (ctypes.c_wchar_p, P, P), "DevicePath", ctypes.addressof(var), None) == S_OK and var.vt == VT_BSTR:
                    path = ctypes.wstring_at(var.val)
                oleaut32.VariantClear(ctypes.byref(var))
                bag = _release(bag)
            paths.append(path)
            moniker = _release(moniker)
        return paths
    finally:
        _release(bag)
        _release(moniker)
        _release(enum)
        _release(dev_enum)
        if init >= 0:                    # S_OK or S_FALSE: this call has to be paired
            ole32.CoUninitialize()


DEVPKEY_Device_InstanceId = ("78c34fc8-104a-4aca-9ea4-524d52996e57", 256)
DEVPKEY_Device_LocationPaths = ("a45c254e-df1c-4efd-8020-67d146a850e0", 37)
CR_SUCCESS = 0
CR_BUFFER_SMALL = 0x1A


def _devpropkey(key):
    return DEVPROPKEY(_guid(key[0]), key[1])


def _property(getter, target, key):
    """A property read with one of the `CM_Get_..._PropertyW` calls, as the raw bytes; None when it is not there."""
    kind, size = ctypes.c_ulong(), ctypes.c_ulong(0)
    pkey = _devpropkey(key)
    cr = getter(target, ctypes.byref(pkey), ctypes.byref(kind), None, ctypes.byref(size), 0)
    if cr != CR_BUFFER_SMALL or not size.value:
        return None
    buf = (ctypes.c_ubyte * size.value)()
    if getter(target, ctypes.byref(pkey), ctypes.byref(kind), buf, ctypes.byref(size), 0) != CR_SUCCESS:
        return None
    return bytes(buf)


def _strings(raw):
    """A UTF-16 string or list of strings (`REG_MULTI_SZ`) as a list."""
    return [s for s in raw.decode("utf-16-le").split("\x00") if s] if raw else []


def _port_of_device(device_path):
    """The USB port of the device behind a DirectShow device path: the location paths of its device node, or of the first parent that
    has one through a USB root hub (the composite device above a camera's video interface)."""
    cfg = ctypes.windll.cfgmgr32
    raw = _property(cfg.CM_Get_Device_Interface_PropertyW, ctypes.c_wchar_p(device_path), DEVPKEY_Device_InstanceId)
    instance = (_strings(raw) or [None])[0] or instance_id_of(device_path)
    if not instance:
        return None
    node = ctypes.c_ulong()
    if cfg.CM_Locate_DevNodeW(ctypes.byref(node), ctypes.c_wchar_p(instance), 0) != CR_SUCCESS:
        return None
    for _ in range(4):
        port = port_of_location(_strings(_property(cfg.CM_Get_DevNode_PropertyW, node, DEVPKEY_Device_LocationPaths)))
        if port:
            return port
        parent = ctypes.c_ulong()
        if cfg.CM_Get_Parent(ctypes.byref(parent), node, 0) != CR_SUCCESS:
            return None
        node = parent
    return None
