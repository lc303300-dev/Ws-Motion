"""Windows process loopback. No endpoint fallback and no changes to system audio."""
import ctypes as C
from contextlib import contextmanager
import sys
import threading
import uuid

P, U, H, I = C.c_void_p, C.c_uint32, C.c_int32, C.c_int64


def live_pid():
    """Resolve the local OSC listener, never accept an arbitrary capture PID."""
    from pathlib import Path
    import socket
    from .host import installation

    table = C.WinDLL("iphlpapi").GetExtendedUdpTable
    size = U()
    if table(None, C.byref(size), 0, 2, 1, 0) != 122:
        raise OSError("Unable to size the UDP owner table")
    buf = (U * ((size.value + 3) // 4))()
    if table(buf, C.byref(size), 0, 2, 1, 0):
        raise OSError("Unable to read the UDP owner table")
    owners = [buf[i+2] for i in range(1, 1+3*buf[0], 3)
              if buf[i] == 0x0100007f and socket.ntohs(buf[i+1] & 0xffff) == 11000]
    if len(owners) != 1:
        raise ValueError("Expected one local WsMusicOSC listener")
    kernel = C.WinDLL("kernel32")
    kernel.OpenProcess.restype = P
    handle = kernel.OpenProcess(0x1000, False, owners[0])
    if not handle:
        raise OSError("Cannot verify Live process")
    try:
        length = U(32768)
        image = C.create_unicode_buffer(length.value)
        if not kernel.QueryFullProcessImageNameW(P(handle), 0, image, C.byref(length)):
            raise OSError("Cannot verify Live executable")
        if not Path(image.value).samefile(installation()["default_executable"]):
            raise ValueError("OSC listener is not the installed Live 12 Suite executable")
    finally:
        kernel.CloseHandle(P(handle))
    return owners[0]


def _guid(text):
    return (C.c_ubyte * 16).from_buffer_copy(uuid.UUID(text).bytes_le)


def _check(hr, method):
    if hr < 0:
        raise OSError(f"{method} failed (HRESULT 0x{hr & 0xffffffff:08x})")


def _method(ptr, slot, *types, result=H):
    addr = C.cast(ptr, C.POINTER(C.POINTER(P)))[0][slot]
    return C.WINFUNCTYPE(result, P, *types)(addr)


def _release(ptr):
    if ptr:
        _method(ptr, 2, result=U)(ptr)


class _Blob(C.Structure):
    _fields_ = [("size", U), ("data", P)]


class _Variant(C.Structure):
    _fields_ = [("type", C.c_uint64), ("blob", _Blob)]


class _Format(C.Structure):
    _pack_ = 1
    _fields_ = [("tag", C.c_ushort), ("channels", C.c_ushort), ("rate", U),
                ("bps", U), ("align", C.c_ushort), ("bits", C.c_ushort),
                ("extra", C.c_ushort)]


_pending = set()


class _Activation:
    """Keep COM callbacks alive until the asynchronous operation releases them."""
    def __init__(self, pid):
        self.event = threading.Event()
        self.refs = 1
        self.callbacks = (
            C.WINFUNCTYPE(H, P, P, C.POINTER(P))(self.query),
            C.WINFUNCTYPE(U, P)(self.addref),
            C.WINFUNCTYPE(U, P)(self.release),
            C.WINFUNCTYPE(H, P, P)(self.complete),
        )
        self.vtbl = (P * 4)(*[C.cast(f, P) for f in self.callbacks])
        self.obj = P(C.addressof(self.vtbl))
        self.params = (U * 3)(1, pid, 0)  # INCLUDE_TARGET_PROCESS_TREE
        self.variant = _Variant(65, _Blob(C.sizeof(self.params), C.addressof(self.params)))
        self.result = H(-1)
        self.interface = P()

    def query(self, this, iid, out):
        for name in ("00000000-0000-0000-c000-000000000046",
                     "94ea2b94-e9cc-49e0-c0ff-ee64ca8f5b90",
                     "41d949ab-9862-444a-80f6-c261334da5eb"):
            if C.string_at(iid, 16) == bytes(_guid(name)):
                out[0] = this
                self.addref(this)
                return 0
        out[0] = None
        return -2147467262

    def addref(self, this):
        self.refs += 1
        return self.refs

    def release(self, this):
        self.refs -= 1
        if not self.refs:
            _pending.discard(self)
        return self.refs

    def complete(self, this, operation):
        self.hr = _method(operation, 3, P, P)(
            operation, C.byref(self.result), C.byref(self.interface))
        self.event.set()
        return 0

    def open(self):
        activate = C.WinDLL("Mmdevapi").ActivateAudioInterfaceAsync
        activate.argtypes = [C.c_wchar_p, P, P, P, P]
        activate.restype = H
        operation = P()
        _pending.add(self)
        try:
            _check(activate(r"VAD\Process_Loopback",
                            _guid("1cb9ad4c-dbfa-4c32-b178-c2f568a703b2"),
                            C.byref(self.variant), C.byref(self.obj), C.byref(operation)),
                   "ActivateAudioInterfaceAsync")
            if not self.event.wait(8):
                raise TimeoutError("Process loopback activation timed out")
            _check(self.hr, "GetActivateResult")
            _check(self.result.value, "Process loopback")
            return self.interface
        finally:
            _release(operation)
            self.release(None)


@contextmanager
def process_audio(pid, rate):
    """Yield a nonblocking buffer drain function. Samples are stereo float32."""
    if sys.platform != "win32" or sys.getwindowsversion().build < 20348 or pid <= 0:
        raise RuntimeError("Process loopback requires Windows build 20348+ and a Live PID")
    ole = C.OleDLL("ole32")
    ole.CoInitializeEx(None, 0)
    client, capture, started = P(), P(), False
    try:
        client = _Activation(pid).open()
        fmt = _Format(3, 2, rate, rate * 8, 8, 32, 0)
        # Shared, loopback, auto-convert, high quality sample-rate conversion.
        init = _method(client, 3, U, U, I, I, P, P)
        _check(init(client, 0, 0x88020000, 2000000, 0, C.byref(fmt), None), "Initialize")
        _check(_method(client, 14, P, P)(client,
               _guid("c8adbd64-e71e-48a0-a4de-185c395cd317"), C.byref(capture)), "GetService")
        packet = _method(capture, 5, P)
        get = _method(capture, 3, P, P, P, P, P)
        release = _method(capture, 4, U)
        _check(_method(client, 10)(client), "Start")
        started = True

        def drain():
            data, size, flags = P(), U(), U()
            while True:
                _check(packet(capture, C.byref(size)), "GetNextPacketSize")
                if not size.value:
                    return
                _check(get(capture, C.byref(data), C.byref(size), C.byref(flags), None, None),
                       "GetBuffer")
                try:
                    n = size.value * 8
                    chunk = bytes(n) if flags.value & 2 else C.string_at(data, n)
                finally:
                    _check(release(capture, size), "ReleaseBuffer")
                yield chunk, flags.value
        yield drain
    finally:
        if started:
            _method(client, 11)(client)
        _release(capture)
        _release(client)
        ole.CoUninitialize()
