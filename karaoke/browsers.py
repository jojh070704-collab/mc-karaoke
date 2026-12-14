"""실행 중인 브라우저의 최상위 프로세스 찾기. 프로세스는 목록과 생존 여부만 읽는다."""

from __future__ import annotations

import ctypes
from ctypes import wintypes as wt
from dataclasses import dataclass

BROWSER_LABELS: dict[str, str] = {
    "chrome.exe": "크롬",
    "msedge.exe": "엣지",
    "whale.exe": "웨일",
    "firefox.exe": "파이어폭스",
    "brave.exe": "브레이브",
    "opera.exe": "오페라",
}

_TH32CS_SNAPPROCESS = 0x2
_PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
_STILL_ACTIVE = 259
_ERROR_ACCESS_DENIED = 5


@dataclass(frozen=True)
class ProcInfo:
    pid: int
    ppid: int
    name: str
    created: int = 0  # 생긴 시각(FILETIME 정수), 모르면 0


@dataclass(frozen=True)
class Browser:
    exe: str
    label: str
    pid: int


class _PROCESSENTRY32W(ctypes.Structure):
    _fields_ = [("dwSize", wt.DWORD), ("cntUsage", wt.DWORD), ("th32ProcessID", wt.DWORD),
                ("th32DefaultHeapID", ctypes.c_size_t), ("th32ModuleID", wt.DWORD),
                ("cntThreads", wt.DWORD), ("th32ParentProcessID", wt.DWORD),
                ("pcPriClassBase", ctypes.c_long), ("dwFlags", wt.DWORD),
                ("szExeFile", ctypes.c_wchar * 260)]


def _kernel32():
    k = ctypes.WinDLL("kernel32", use_last_error=True)
    k.CreateToolhelp32Snapshot.restype = wt.HANDLE
    k.CreateToolhelp32Snapshot.argtypes = [wt.DWORD, wt.DWORD]
    k.Process32FirstW.argtypes = [wt.HANDLE, ctypes.POINTER(_PROCESSENTRY32W)]
    k.Process32NextW.argtypes = [wt.HANDLE, ctypes.POINTER(_PROCESSENTRY32W)]
    k.OpenProcess.restype = wt.HANDLE
    k.OpenProcess.argtypes = [wt.DWORD, wt.BOOL, wt.DWORD]
    k.GetExitCodeProcess.argtypes = [wt.HANDLE, ctypes.POINTER(wt.DWORD)]
    k.GetProcessTimes.argtypes = [wt.HANDLE] + [ctypes.POINTER(wt.FILETIME)] * 4
    k.CloseHandle.argtypes = [wt.HANDLE]
    return k


def process_created(pid: int) -> int:
    """프로세스가 생긴 시각(FILETIME 정수). 열 수 없거나 없는 프로세스면 0."""
    k = _kernel32()
    handle = k.OpenProcess(_PROCESS_QUERY_LIMITED_INFORMATION, False, int(pid))
    if not handle:
        return 0
    try:
        times = [wt.FILETIME() for _ in range(4)]
        if not k.GetProcessTimes(handle, *[ctypes.byref(t) for t in times]):
            return 0
        return (times[0].dwHighDateTime << 32) | times[0].dwLowDateTime
    finally:
        k.CloseHandle(handle)


def list_processes() -> list[ProcInfo]:
    k = _kernel32()
    snap = k.CreateToolhelp32Snapshot(_TH32CS_SNAPPROCESS, 0)
    if not snap or snap == ctypes.c_void_p(-1).value:
        return []
    out: list[ProcInfo] = []
    try:
        entry = _PROCESSENTRY32W()
        entry.dwSize = ctypes.sizeof(_PROCESSENTRY32W)
        ok = k.Process32FirstW(snap, ctypes.byref(entry))
        while ok:
            out.append(ProcInfo(int(entry.th32ProcessID), int(entry.th32ParentProcessID), entry.szExeFile))
            ok = k.Process32NextW(snap, ctypes.byref(entry))
    finally:
        k.CloseHandle(snap)
    # 부모 번호가 재사용됐는지 가리려고 브라우저 프로세스만 생긴 시각을 붙인다
    return [ProcInfo(p.pid, p.ppid, p.name, process_created(p.pid)) if p.name.lower() in BROWSER_LABELS else p
            for p in out]


def find_browsers(procs: list[ProcInfo]) -> list[Browser]:
    """알려진 브라우저 중, 부모가 같은 브라우저가 아닌 최상위 프로세스만 고른다."""
    by_pid = {p.pid: p for p in procs}
    roots: dict[str, list[int]] = {}
    for p in procs:
        name = p.name.lower()
        if name not in BROWSER_LABELS:
            continue
        parent = by_pid.get(p.ppid)
        stale = (parent is not None and p.created and parent.created and parent.created > p.created)
        if parent is not None and parent.name.lower() == name and not stale:
            continue  # 같은 브라우저의 자식 프로세스
        roots.setdefault(name, []).append(p.pid)
    found: list[Browser] = []
    for exe, label in BROWSER_LABELS.items():
        for i, pid in enumerate(sorted(roots.get(exe, []))):
            found.append(Browser(exe, label if i == 0 else f"{label} {i + 1}", pid))
    return found


def process_alive(pid: int) -> bool:
    k = _kernel32()
    handle = k.OpenProcess(_PROCESS_QUERY_LIMITED_INFORMATION, False, int(pid))
    if not handle:
        return ctypes.get_last_error() == _ERROR_ACCESS_DENIED  # 있지만 열 수 없음 = 살아 있음
    try:
        code = wt.DWORD()
        if not k.GetExitCodeProcess(handle, ctypes.byref(code)):
            return True
        return code.value == _STILL_ACTIVE
    finally:
        k.CloseHandle(handle)
