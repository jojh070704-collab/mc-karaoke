"""Windows 앱별 소리 캡처(process loopback)로 한 프로그램(과 자식 프로세스)의 소리만 받는다.

- 브라우저 소리는 Windows가 평소처럼 헤드폰으로 들려주고, 여기서는 그 복사본만 받는다.
- 다른 프로그램(디스코드·마크 친구 목소리)의 소리는 섞이지 않는다.
- COM 호출은 모두 캡처 스레드(MTA) 안에서 한다.
"""

from __future__ import annotations

import ctypes
import threading
import time
from ctypes import POINTER, Structure, Union, byref, c_int, c_int64, c_long, c_ubyte, c_uint64
from ctypes import wintypes as wt
from typing import Callable

import comtypes
import numpy as np
from comtypes import COMMETHOD, GUID, HRESULT, COMObject, IUnknown

SR = 48000
CAPTURE_MS = 10.0
LIVE_RING_TARGET = 1440
_AUDCLNT_STREAMFLAGS = 0x00020000 | 0x80000000 | 0x08000000  # LOOPBACK | AUTOCONVERTPCM | SRC_DEFAULT_QUALITY
_BUFFERFLAGS_SILENT = 0x2


def auto_live_comp_ms(latency_ms: float) -> float:
    """실시간 모드의 박자 보정 기본값.

    목소리는 (헤드폰 출력 + 마이크 입력) 지연만큼 늦게 오고, 받은 브라우저 소리는
    (캡처 + 버퍼) 지연만큼 늦게 온다. 그 차이만큼 MR을 늦춘다(음수면 목소리를 늦춘다).
    """
    return latency_ms - 1000.0 * LIVE_RING_TARGET / SR - CAPTURE_MS


class StallWatch:
    """값이 stall_s 초 넘게 그대로면 멈춘 것으로 본다."""

    def __init__(self, stall_s: float = 1.0):
        self.stall_s = stall_s
        self._last: tuple[int, float] | None = None

    def reset(self) -> None:
        self._last = None

    def check(self, value: int, now: float) -> bool:
        if self._last is None or self._last[0] != value:
            self._last = (value, now)
            return False
        return now - self._last[1] > self.stall_s


class AppCaptureError(Exception):
    """소리 받기를 시작하지 못했을 때. 메시지는 화면에 그대로 보여 준다."""


# ---------- COM 정의 ----------
class _WAVEFORMATEX(Structure):
    _fields_ = [("wFormatTag", wt.WORD), ("nChannels", wt.WORD), ("nSamplesPerSec", wt.DWORD),
                ("nAvgBytesPerSec", wt.DWORD), ("nBlockAlign", wt.WORD), ("wBitsPerSample", wt.WORD),
                ("cbSize", wt.WORD)]


class _LOOPBACK_PARAMS(Structure):
    _fields_ = [("TargetProcessId", wt.DWORD), ("ProcessLoopbackMode", c_int)]


class _ACTIVATION_PARAMS(Structure):
    _fields_ = [("ActivationType", c_int), ("ProcessLoopbackParams", _LOOPBACK_PARAMS)]


class _BLOB(Structure):
    _fields_ = [("cbSize", wt.ULONG), ("pBlobData", POINTER(c_ubyte))]


class _PVU(Union):
    _fields_ = [("blob", _BLOB), ("pad", c_ubyte * 16)]


class _PROPVARIANT(Structure):
    _fields_ = [("vt", wt.USHORT), ("r1", wt.WORD), ("r2", wt.WORD), ("r3", wt.WORD), ("u", _PVU)]


class IAudioCaptureClient(IUnknown):
    _iid_ = GUID("{C8ADBD64-E71E-48a0-A4DE-185C395CD317}")
    _methods_ = [
        COMMETHOD([], HRESULT, "GetBuffer",
                  (["out"], POINTER(POINTER(c_ubyte)), "ppData"),
                  (["out"], POINTER(wt.UINT), "pNumFramesToRead"),
                  (["out"], POINTER(wt.DWORD), "pdwFlags"),
                  (["out"], POINTER(c_uint64), "pu64DevicePosition"),
                  (["out"], POINTER(c_uint64), "pu64QPCPosition")),
        COMMETHOD([], HRESULT, "ReleaseBuffer", (["in"], wt.UINT, "NumFramesRead")),
        COMMETHOD([], HRESULT, "GetNextPacketSize", (["out"], POINTER(wt.UINT), "pNumFramesInNextPacket")),
    ]


class IAudioClient(IUnknown):
    _iid_ = GUID("{1CB9AD4C-DBFA-4c32-B178-C2F568A703B2}")
    _methods_ = [
        COMMETHOD([], HRESULT, "Initialize", (["in"], c_int, "ShareMode"), (["in"], wt.DWORD, "StreamFlags"),
                  (["in"], c_int64, "hnsBufferDuration"), (["in"], c_int64, "hnsPeriodicity"),
                  (["in"], POINTER(_WAVEFORMATEX), "pFormat"), (["in"], POINTER(GUID), "AudioSessionGuid")),
        COMMETHOD([], HRESULT, "GetBufferSize", (["out"], POINTER(wt.UINT), "pNumBufferFrames")),
        COMMETHOD([], HRESULT, "GetStreamLatency", (["out"], POINTER(c_int64), "phnsLatency")),
        COMMETHOD([], HRESULT, "GetCurrentPadding", (["out"], POINTER(wt.UINT), "pNumPaddingFrames")),
        COMMETHOD([], HRESULT, "IsFormatSupported", (["in"], c_int, "ShareMode"),
                  (["in"], POINTER(_WAVEFORMATEX), "pFormat"),
                  (["out"], POINTER(POINTER(_WAVEFORMATEX)), "ppClosestMatch")),
        COMMETHOD([], HRESULT, "GetMixFormat", (["out"], POINTER(POINTER(_WAVEFORMATEX)), "ppDeviceFormat")),
        COMMETHOD([], HRESULT, "GetDevicePeriod", (["out"], POINTER(c_int64), "phnsDefault"),
                  (["out"], POINTER(c_int64), "phnsMinimum")),
        COMMETHOD([], HRESULT, "Start"),
        COMMETHOD([], HRESULT, "Stop"),
        COMMETHOD([], HRESULT, "Reset"),
        COMMETHOD([], HRESULT, "SetEventHandle", (["in"], wt.HANDLE, "eventHandle")),
        COMMETHOD([], HRESULT, "GetService", (["in"], POINTER(GUID), "riid"),
                  (["out"], POINTER(POINTER(IUnknown)), "ppv")),
    ]


class IActivateAudioInterfaceAsyncOperation(IUnknown):
    _iid_ = GUID("{72A22D78-CDE4-431D-B8CC-843A71199B6D}")
    _methods_ = [
        COMMETHOD([], HRESULT, "GetActivateResult", (["out"], POINTER(c_long), "activateResult"),
                  (["out"], POINTER(POINTER(IUnknown)), "activatedInterface")),
    ]


class IActivateAudioInterfaceCompletionHandler(IUnknown):
    _iid_ = GUID("{41D949AB-9862-444A-80F6-C261334DA5EB}")
    _methods_ = [
        COMMETHOD([], HRESULT, "ActivateCompleted",
                  (["in"], POINTER(IActivateAudioInterfaceAsyncOperation), "activateOperation")),
    ]


class IAgileObject(IUnknown):
    _iid_ = GUID("{94EA2B94-E9CC-49E0-C0FF-EE64CA8F5B90}")
    _methods_ = []


class _CompletionHandler(COMObject):
    _com_interfaces_ = [IActivateAudioInterfaceCompletionHandler, IAgileObject]

    def __init__(self):
        super().__init__()
        self.done = threading.Event()
        self.client = None
        self.error: str | None = None

    def ActivateCompleted(self, activateOperation):
        try:
            hr, unk = activateOperation.GetActivateResult()
            if hr < 0:
                self.error = f"오류 코드 0x{hr & 0xFFFFFFFF:08X}"
            else:
                self.client = unk.QueryInterface(IAudioClient)
        except Exception as exc:  # 콜백 밖으로 예외가 나가면 안 된다
            self.error = str(exc)
        finally:
            self.done.set()
        return 0


def _activate(pid: int):
    """pid(와 자식)의 소리를 받는 IAudioClient를 연다. 캡처 스레드(MTA)에서만 부른다."""
    fn = ctypes.WinDLL("Mmdevapi.dll").ActivateAudioInterfaceAsync
    fn.argtypes = [wt.LPCWSTR, POINTER(GUID), POINTER(_PROPVARIANT),
                   POINTER(IActivateAudioInterfaceCompletionHandler),
                   POINTER(POINTER(IActivateAudioInterfaceAsyncOperation))]
    fn.restype = HRESULT
    params = _ACTIVATION_PARAMS(1, _LOOPBACK_PARAMS(pid, 0))  # PROCESS_LOOPBACK, 자식 포함
    pv = _PROPVARIANT()
    pv.vt = 65  # VT_BLOB
    pv.u.blob.cbSize = ctypes.sizeof(params)
    pv.u.blob.pBlobData = ctypes.cast(ctypes.pointer(params), POINTER(c_ubyte))
    handler = _CompletionHandler()
    handler_ptr = handler.QueryInterface(IActivateAudioInterfaceCompletionHandler)
    operation = POINTER(IActivateAudioInterfaceAsyncOperation)()
    iid = IAudioClient._iid_
    fn("VAD\\Process_Loopback", byref(iid), byref(pv), handler_ptr, byref(operation))
    if not handler.done.wait(5.0):
        raise AppCaptureError("Windows가 응답하지 않아요")
    if handler.error or handler.client is None:
        raise AppCaptureError(handler.error or "알 수 없는 오류")
    client = handler.client
    handler.client = None  # 핸들러가 오래 살아남아도 COM 객체를 붙잡고 있지 않게 한다
    is_float = True
    for tag, bits in ((3, 32), (1, 16)):  # float32 먼저, 안 되면 PCM16
        fmt = _WAVEFORMATEX(tag, 2, SR, SR * 2 * bits // 8, 2 * bits // 8, bits, 0)
        try:
            client.Initialize(0, _AUDCLNT_STREAMFLAGS, 200000, 0, byref(fmt), None)
            is_float = tag == 3
            break
        except comtypes.COMError:
            continue
    else:
        raise AppCaptureError("소리 형식을 맞출 수 없어요")
    capture = client.GetService(byref(IAudioCaptureClient._iid_)).QueryInterface(IAudioCaptureClient)
    client.Start()
    return client, capture, is_float


class AppCapture:
    def __init__(self, on_audio: Callable[[np.ndarray], None]):
        self.on_audio = on_audio
        self.frames = 0
        self.error: str | None = None
        self._thread: threading.Thread | None = None
        self._stop = threading.Event()
        self._ready = threading.Event()
        self._start_error: str | None = None

    @property
    def running(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    def start(self, pid: int) -> None:
        self.stop()
        self._stop.clear()
        self._ready.clear()
        self._start_error = None
        self.error = None
        self.frames = 0
        self._thread = threading.Thread(target=self._run, args=(int(pid),), daemon=True, name="app-capture")
        self._thread.start()
        if not self._ready.wait(6.0):
            self.stop()
            raise AppCaptureError("브라우저 소리를 받을 수 없어요: 시작이 너무 오래 걸려요")
        if self._start_error is not None:
            message = self._start_error
            self.stop()
            raise AppCaptureError(f"브라우저 소리를 받을 수 없어요: {message}")

    def stop(self) -> None:
        self._stop.set()
        thread = self._thread
        if thread is not None and thread is not threading.current_thread():
            thread.join(timeout=3.0)
        self._thread = None

    def _run(self, pid: int) -> None:
        comtypes.CoInitializeEx(comtypes.COINIT_MULTITHREADED)
        try:
            # COM 객체는 모두 _session 안에서만 살아서, 돌아오면 CoUninitialize 전에 놓인다
            self._session(pid)
        finally:
            comtypes.CoUninitialize()

    def _session(self, pid: int) -> None:
        client = None
        try:
            try:
                client, capture, is_float = _activate(pid)
            except Exception as exc:
                self._start_error = str(exc)
                return
            finally:
                self._ready.set()
            self._loop(capture, is_float)
        finally:
            if client is not None:
                try:
                    client.Stop()
                except Exception:
                    pass

    def _loop(self, capture, is_float: bool) -> None:
        try:
            while not self._stop.is_set():
                time.sleep(0.005)
                while capture.GetNextPacketSize():
                    data, frames, flags, _, _ = capture.GetBuffer()
                    if frames:
                        if flags & _BUFFERFLAGS_SILENT:
                            mono = np.zeros(frames, dtype=np.float32)
                        else:
                            addr = ctypes.cast(data, ctypes.c_void_p).value
                            if is_float:
                                raw = np.frombuffer((ctypes.c_float * (frames * 2)).from_address(addr),
                                                    dtype=np.float32)
                            else:
                                raw = np.frombuffer((ctypes.c_int16 * (frames * 2)).from_address(addr),
                                                    dtype=np.int16).astype(np.float32) / 32768.0
                            stereo = raw.reshape(-1, 2)
                            mono = ((stereo[:, 0] + stereo[:, 1]) * np.float32(0.5)).astype(np.float32)
                        self.on_audio(mono)
                        self.frames += frames
                    capture.ReleaseBuffer(frames)
        except Exception as exc:
            self.error = f"브라우저 소리 받기가 멈췄어요: {exc}"
