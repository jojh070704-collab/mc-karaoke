"""바탕화면·시작 메뉴에 '마크 노래방' 바로가기(.lnk)를 만든다.

- 대상은 pythonw.exe(검은 창 없음) + app.pyw, 아이콘은 assets/karaoke.ico.
- 바로가기에 창과 같은 AppUserModelID를 넣어, 작업 표시줄에 고정해도 아이콘이 하나로 묶인다.
- PowerShell 은 -EncodedCommand 로 부르고 값은 환경 변수로 넘겨 한글 경로도 안전하다.

실행: python -m karaoke.shortcuts
"""

from __future__ import annotations

import base64
import os
import subprocess
import sys
from pathlib import Path

from .gui import APP_ID

APP_DIR = Path(__file__).resolve().parents[1]
SHORTCUT_NAME = "마크 노래방.lnk"
ICON = APP_DIR / "assets" / "karaoke.ico"
DESCRIPTION = "마크 노래방 — MR과 커버곡을 보이스챗으로"

_CSHARP = r'''
using System;
using System.Runtime.InteropServices;
namespace KaraokeLnk {
  [StructLayout(LayoutKind.Sequential, Pack = 4)]
  public struct PROPERTYKEY { public Guid fmtid; public uint pid; }
  [StructLayout(LayoutKind.Explicit)]
  public struct PROPVARIANT { [FieldOffset(0)] public ushort vt; [FieldOffset(8)] public IntPtr p; [FieldOffset(16)] public IntPtr p2; }
  [ComImport, Guid("886D8EEB-8CF2-4446-8D02-CDBA1DBDCF99"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
  public interface IPropertyStore {
    [PreserveSig] int GetCount(out uint c);
    [PreserveSig] int GetAt(uint i, out PROPERTYKEY k);
    [PreserveSig] int GetValue(ref PROPERTYKEY k, out PROPVARIANT v);
    [PreserveSig] int SetValue(ref PROPERTYKEY k, ref PROPVARIANT v);
    [PreserveSig] int Commit();
  }
  public static class Lnk {
    [DllImport("shell32.dll", CharSet = CharSet.Unicode, PreserveSig = false)]
    static extern void SHGetPropertyStoreFromParsingName(string path, IntPtr pbc, int flags, ref Guid riid,
        [MarshalAs(UnmanagedType.Interface)] out IPropertyStore store);
    static PROPERTYKEY Key() {
      var k = new PROPERTYKEY(); k.fmtid = new Guid("9F4C2855-9F79-4B39-A8D0-E1D42DE1D5F3"); k.pid = 5; return k;
    }
    public static void SetAppId(string path, string id) {
      Guid iid = typeof(IPropertyStore).GUID; IPropertyStore s;
      SHGetPropertyStoreFromParsingName(path, IntPtr.Zero, 2, ref iid, out s);
      var k = Key(); var v = new PROPVARIANT(); v.vt = 31; v.p = Marshal.StringToCoTaskMemUni(id);
      try {
        int hr = s.SetValue(ref k, ref v); if (hr != 0) Marshal.ThrowExceptionForHR(hr);
        hr = s.Commit(); if (hr != 0) Marshal.ThrowExceptionForHR(hr);
      } finally { Marshal.FreeCoTaskMem(v.p); Marshal.ReleaseComObject(s); }
    }
    public static string GetAppId(string path) {
      Guid iid = typeof(IPropertyStore).GUID; IPropertyStore s;
      SHGetPropertyStoreFromParsingName(path, IntPtr.Zero, 0, ref iid, out s);
      try {
        var k = Key(); PROPVARIANT v; s.GetValue(ref k, out v);
        return v.vt == 31 ? Marshal.PtrToStringUni(v.p) : "";
      } finally { Marshal.ReleaseComObject(s); }
    }
  }
}
'''


def _ps(script: str, env: dict[str, str]) -> str:
    full = "$ErrorActionPreference='Stop'; [Console]::OutputEncoding=[Text.Encoding]::UTF8; " + script
    encoded = base64.b64encode(full.encode("utf-16-le")).decode("ascii")
    result = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-EncodedCommand", encoded],
                            capture_output=True, env={**os.environ, **env}, timeout=60,
                            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    if result.returncode != 0:
        raise OSError(result.stderr.decode("utf-8", "replace").strip() or "PowerShell 오류")
    return result.stdout.decode("utf-8", "replace").strip()


def _csharp_env() -> dict[str, str]:
    return {"K_CS": _CSHARP}


def pythonw_path() -> Path:
    exe = Path(sys.executable)
    candidate = exe.with_name("pythonw.exe")
    return candidate if candidate.exists() else exe


def create_shortcut(lnk: Path, target: Path, arguments: str, workdir: Path, icon: Path,
                    description: str, app_id: str) -> None:
    _ps("$s=(New-Object -ComObject WScript.Shell).CreateShortcut($env:K_LNK); "
        "$s.TargetPath=$env:K_TARGET; $s.Arguments=$env:K_ARGS; $s.WorkingDirectory=$env:K_DIR; "
        "$s.IconLocation=$env:K_ICON + ',0'; $s.Description=$env:K_DESC; $s.Save(); "
        "Add-Type -TypeDefinition $env:K_CS; [KaraokeLnk.Lnk]::SetAppId($env:K_LNK, $env:K_APPID)",
        {"K_LNK": str(lnk), "K_TARGET": str(target), "K_ARGS": arguments, "K_DIR": str(workdir),
         "K_ICON": str(icon), "K_DESC": description, "K_APPID": app_id, **_csharp_env()})


def read_shortcut(lnk: Path) -> dict[str, str]:
    out = _ps("$s=(New-Object -ComObject WScript.Shell).CreateShortcut($env:K_LNK); "
              "Add-Type -TypeDefinition $env:K_CS; "
              "@($s.TargetPath, $s.Arguments, $s.WorkingDirectory, $s.IconLocation, "
              "[KaraokeLnk.Lnk]::GetAppId($env:K_LNK)) -join [Environment]::NewLine",
              {"K_LNK": str(lnk), **_csharp_env()})
    values = (out.splitlines() + [""] * 5)[:5]
    return dict(zip(("target", "arguments", "workdir", "icon", "app_id"), values))


def special_folders() -> list[Path]:
    """바탕화면과 시작 메뉴(프로그램) 폴더."""
    out = _ps("[Environment]::GetFolderPath('Desktop'); [Environment]::GetFolderPath('Programs')", {})
    return [Path(line) for line in out.splitlines()[:2]]


def install(folders: list[Path] | None = None) -> list[Path]:
    made = []
    for folder in folders if folders is not None else special_folders():
        lnk = Path(folder) / SHORTCUT_NAME
        create_shortcut(lnk, pythonw_path(), f'"{APP_DIR / "app.pyw"}"', APP_DIR, ICON, DESCRIPTION, APP_ID)
        made.append(lnk)
    return made


def main() -> int:
    for path in install():
        print("만듦:", path)
    return 0


if __name__ == "__main__":
    sys.exit(main())
