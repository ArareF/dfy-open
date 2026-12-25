"""按程序排除地录电脑里的声音（Windows 10 2004 起系统的"按进程回环"，11-28）：录系统放出来的全部声音，只排除某个程序
和它起的子程序。耳朵拿它排除桌宠客户端：她的声音是客户端放的，录不进来，她说话时也不用停听。

录到的是各程序调音量之前的声音（不跟着系统音量变），也不分哪个输出设备。只用 ctypes，不加依赖。
11-28 在他的电脑上试过（build/proc_loopback_trial.py）：排除掉的程序放的测试音录不到，视频照样录到，中间不断。
"""

import ctypes
import ctypes.wintypes as wt
import threading
import uuid
from ctypes import POINTER, WINFUNCTYPE, byref, c_int, c_int64, c_long, c_uint32, c_uint64, c_ulong, c_void_p

ole32 = ctypes.WinDLL("ole32")
kernel32 = ctypes.WinDLL("kernel32")
mmdevapi = ctypes.WinDLL("Mmdevapi")
kernel32.CreateEventW.restype = wt.HANDLE
kernel32.CreateEventW.argtypes = [c_void_p, wt.BOOL, wt.BOOL, ctypes.c_wchar_p]
kernel32.WaitForSingleObject.argtypes = [wt.HANDLE, wt.DWORD]


class GUID(ctypes.Structure):
    _fields_ = [("Data1", c_ulong), ("Data2", wt.WORD), ("Data3", wt.WORD), ("Data4", ctypes.c_ubyte * 8)]


def _guid(s: str) -> GUID:
    return GUID.from_buffer_copy(uuid.UUID(s).bytes_le)


IID_IUnknown = _guid("00000000-0000-0000-C000-000000000046")
IID_IAgileObject = _guid("94ea2b94-e9cc-49e0-c0ff-ee64ca8f5b90")
IID_Handler = _guid("41D949AB-9862-444A-80F6-C261334DA5EB")
IID_IAudioClient = _guid("1CB9AD4C-DBFA-4c32-B178-C2F568A703B2")
IID_IAudioCaptureClient = _guid("C8ADBD64-E71E-48a0-A4DE-185C395CD317")
PROCESS_LOOPBACK = "VAD\\Process_Loopback"


class BLOB(ctypes.Structure):
    _fields_ = [("cbSize", c_ulong), ("pBlobData", c_void_p)]


class PROPVARIANT(ctypes.Structure):
    _fields_ = [("vt", wt.WORD), ("r1", wt.WORD), ("r2", wt.WORD), ("r3", wt.WORD), ("blob", BLOB)]


class ACTIVATION_PARAMS(ctypes.Structure):
    _fields_ = [("ActivationType", c_int), ("TargetProcessId", wt.DWORD), ("ProcessLoopbackMode", c_int)]


class WAVEFORMATEX(ctypes.Structure):
    _fields_ = [("wFormatTag", wt.WORD), ("nChannels", wt.WORD), ("nSamplesPerSec", wt.DWORD),
                ("nAvgBytesPerSec", wt.DWORD), ("nBlockAlign", wt.WORD), ("wBitsPerSample", wt.WORD),
                ("cbSize", wt.WORD)]


VT_BLOB = 65
ACTIVATION_TYPE_PROCESS_LOOPBACK = 1
MODE_INCLUDE, MODE_EXCLUDE = 0, 1
STREAMFLAGS = 0x00020000 | 0x00040000 | 0x80000000 | 0x08000000  # 回环、事件、自动转格式、默认质量的重采样
BUFFERFLAGS_SILENT = 0x2
E_NOINTERFACE = -2147467262

QI = WINFUNCTYPE(c_long, c_void_p, POINTER(GUID), POINTER(c_void_p))
REF = WINFUNCTYPE(c_ulong, c_void_p)
DONE = WINFUNCTYPE(c_long, c_void_p, c_void_p)


class _Vtbl(ctypes.Structure):
    _fields_ = [("QueryInterface", QI), ("AddRef", REF), ("Release", REF), ("ActivateCompleted", DONE)]


class _Handler(ctypes.Structure):
    _fields_ = [("lpVtbl", POINTER(_Vtbl))]


_ALIVE: list = []  # 交给系统的回调对象


def _same(a: GUID, b: GUID) -> bool:
    return bytes(a) == bytes(b)


def _call(obj: c_void_p, index: int, *argtypes):
    """COM 对象的第 index 个方法（失败时 ctypes 按 HRESULT 抛 OSError）。"""
    vtbl = ctypes.cast(obj, POINTER(POINTER(c_void_p)))[0]
    return WINFUNCTYPE(ctypes.HRESULT, c_void_p, *argtypes)(vtbl[index])


def _activate(pid: int, mode: int) -> c_void_p:
    """要一个只录（或不录）pid 那一树程序的 IAudioClient。系统在别的线程回调，这里等它。"""
    done = threading.Event()

    def qi(this, riid, ppv):
        if any(_same(riid.contents, g) for g in (IID_IUnknown, IID_Handler, IID_IAgileObject)):
            ppv[0] = this
            return 0
        ppv[0] = None
        return E_NOINTERFACE

    def completed(this, op):
        done.set()
        return 0

    funcs = [QI(qi), REF(lambda this: 1), REF(lambda this: 1), DONE(completed)]
    vtbl = _Vtbl(*funcs)
    handler = _Handler(ctypes.pointer(vtbl))
    _ALIVE.append((funcs, vtbl, handler))  # 系统手里可能还留着它：一直不放，一次启动就一个

    params = ACTIVATION_PARAMS(ACTIVATION_TYPE_PROCESS_LOOPBACK, pid, mode)
    prop = PROPVARIANT(vt=VT_BLOB)
    prop.blob.cbSize = ctypes.sizeof(params)
    prop.blob.pBlobData = ctypes.cast(ctypes.pointer(params), c_void_p)
    op = c_void_p()
    fn = mmdevapi.ActivateAudioInterfaceAsync
    fn.argtypes = [ctypes.c_wchar_p, POINTER(GUID), POINTER(PROPVARIANT), c_void_p, POINTER(c_void_p)]
    fn.restype = ctypes.HRESULT
    fn(PROCESS_LOOPBACK, byref(IID_IAudioClient), byref(prop), ctypes.addressof(handler), byref(op))
    if not done.wait(5):
        raise OSError("系统 5 秒内没回调")
    hr, client = c_long(), c_void_p()
    _call(op, 3, POINTER(c_long), POINTER(c_void_p))(op, byref(hr), byref(client))
    if hr.value < 0:
        raise OSError(f"激活没成：0x{hr.value & 0xFFFFFFFF:08X}")
    WINFUNCTYPE(c_ulong, c_void_p)(ctypes.cast(op, POINTER(POINTER(c_void_p)))[0][2])(op)  # 用完放掉
    return client


class ProcessLoopback:
    """录系统的全部声音，排除（或只录）pid 那一树。on_pcm(bytes) 在录音线程里收 16 位交错 PCM（rate、channels 是要的格式，
    系统替我们转）；中途读不了了调一次 on_error(原因)。start 开不起来直接抛 OSError。"""

    def __init__(self, pid: int, on_pcm, on_error=lambda why: None, mode: int = MODE_EXCLUDE, rate: int = 48000,
                 channels: int = 2):
        self.pid, self.mode, self.rate, self.channels = pid, mode, rate, channels
        self.on_pcm = on_pcm
        self.on_error = on_error
        self._stop = threading.Event()
        self._ready = threading.Event()
        self.error = ""
        self._thread = threading.Thread(target=self._run, daemon=True)

    def start(self) -> None:
        self._thread.start()
        if not self._ready.wait(10):
            self.error = "10 秒还没开好"
        if self.error:
            raise OSError(self.error)

    def stop(self) -> None:
        self._stop.set()
        self._thread.join(2)

    def _run(self) -> None:
        ole32.CoInitializeEx(None, 0)  # 多线程套间
        try:
            client = _activate(self.pid, self.mode)
            block = self.channels * 2
            fmt = WAVEFORMATEX(1, self.channels, self.rate, self.rate * block, block, 16, 0)
            _call(client, 3, c_int, c_uint32, c_int64, c_int64, POINTER(WAVEFORMATEX), c_void_p)(
                client, 0, STREAMFLAGS, 200_000, 0, byref(fmt), None)  # 共享模式，缓冲 20 毫秒
            event = kernel32.CreateEventW(None, False, False, None)
            _call(client, 13, wt.HANDLE)(client, event)
            capture = c_void_p()
            _call(client, 14, POINTER(GUID), POINTER(c_void_p))(client, byref(IID_IAudioCaptureClient), byref(capture))
            _call(client, 10)(client)
        except OSError as e:
            self.error = f"{type(e).__name__}: {e}"
            self._ready.set()
            return
        self._ready.set()
        get = _call(capture, 3, POINTER(c_void_p), POINTER(c_uint32), POINTER(wt.DWORD), POINTER(c_uint64),
                    POINTER(c_uint64))
        release = _call(capture, 4, c_uint32)
        size = _call(capture, 5, POINTER(c_uint32))
        n, data, frames, flags = c_uint32(), c_void_p(), c_uint32(), wt.DWORD()
        try:
            while not self._stop.is_set():
                kernel32.WaitForSingleObject(event, 200)
                while True:
                    size(capture, byref(n))
                    if n.value == 0:
                        break
                    get(capture, byref(data), byref(frames), byref(flags), None, None)
                    count = frames.value
                    if flags.value & BUFFERFLAGS_SILENT:
                        raw = bytes(count * block)
                    else:
                        raw = ctypes.string_at(data, count * block)
                    release(capture, count)
                    self.on_pcm(raw)
        except OSError as e:
            self.error = f"{type(e).__name__}: {e}"
            self.on_error(self.error)
        finally:
            try:
                _call(client, 11)(client)
            except OSError:
                pass
