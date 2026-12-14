"""곡 목록과 ffmpeg 디코드.

곡을 불러오는 동안에도 오디오 콜백(10 ms마다)이 멈추지 않도록, ffmpeg 출력은
1 MiB 단위로 GIL 없이 읽어 들이고, 큰 복사는 GIL을 풀어 주는 numpy 연산으로만 한다.
"""

from __future__ import annotations

import struct
import subprocess
from pathlib import Path

import numpy as np

AUDIO_EXTS = {".mp3", ".wav", ".m4a", ".flac", ".ogg", ".aac", ".wma"}
_CHUNK = 1 << 20
_HEADER_PREFIX = 1 << 16


class AudioLoadError(Exception):
    """곡 파일을 읽지 못했을 때. 메시지는 화면에 그대로 보여 준다."""


def list_songs(folder: Path) -> list[Path]:
    """폴더 바로 아래의 음악 파일을 이름순으로. 폴더가 없으면 빈 목록."""
    folder = Path(folder)
    if not folder.is_dir():
        return []
    songs = [p for p in folder.iterdir() if p.is_file() and p.suffix.lower() in AUDIO_EXTS]
    return sorted(songs, key=lambda p: p.name.casefold())


def _run_ffmpeg(ffmpeg: str, path: Path, out_args: list[str]) -> list[np.ndarray]:
    """ffmpeg 표준 출력을 1 MiB uint8 덩어리 목록으로 받는다."""
    cmd = [ffmpeg, "-v", "error", "-nostdin", "-i", str(path), *out_args, "-"]
    try:
        proc = subprocess.Popen(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                stderr=subprocess.DEVNULL, bufsize=0,
                                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except FileNotFoundError as exc:
        raise AudioLoadError("ffmpeg를 찾을 수 없어요") from exc
    chunks: list[np.ndarray] = []
    try:
        buf = np.empty(_CHUNK, dtype=np.uint8)
        filled = 0
        while True:
            n = proc.stdout.readinto(memoryview(buf)[filled:])
            if not n:
                if filled:
                    chunks.append(buf[:filled])
                break
            filled += n
            if filled == _CHUNK:
                chunks.append(buf)
                buf = np.empty(_CHUNK, dtype=np.uint8)
                filled = 0
    finally:
        proc.stdout.close()
        returncode = proc.wait()
    if returncode != 0 or not chunks:
        raise AudioLoadError(f"읽을 수 없는 파일: {path.name}")
    return chunks


def _parse_wav_header(prefix: bytes) -> tuple[int, int]:
    """ffmpeg가 파이프로 낸 float32 WAV 앞부분에서 (채널 수, 샘플 시작 위치)를 찾는다."""
    if len(prefix) < 12 or prefix[:4] != b"RIFF" or prefix[8:12] != b"WAVE":
        raise ValueError("WAV 머리말 없음")
    pos, channels = 12, 0
    while pos + 8 <= len(prefix):
        cid = prefix[pos:pos + 4]
        size = struct.unpack("<I", prefix[pos + 4:pos + 8])[0]
        if cid == b"fmt ":
            channels = struct.unpack("<H", prefix[pos + 10:pos + 12])[0]
        elif cid == b"data":
            # 파이프 출력은 길이를 모르므로(0xFFFFFFFF) 나머지 전부가 샘플이다.
            return channels, pos + 8
        pos += 8 + size + (size & 1)
    raise ValueError("data 덩어리 없음")


def _join(chunks: list[np.ndarray], skip: int = 0) -> np.ndarray:
    """앞의 skip 바이트를 빼고 하나로 잇는다. 새로 할당된(정렬된) 버퍼가 나온다."""
    parts = []
    for c in chunks:
        if skip >= len(c):
            skip -= len(c)
            continue
        parts.append(c[skip:])
        skip = 0
    if not parts:
        return np.zeros(0, dtype=np.uint8)
    return np.concatenate(parts)


def load_audio(path: Path, sr: int = 48000, ffmpeg: str = "ffmpeg") -> np.ndarray:
    """파일 전체를 sr Hz 스테레오 float32 (n, 2) 배열로 읽는다.

    ffmpeg의 `-ac 2`는 모노를 스테레오로 바꿀 때 -3 dB 줄이므로, 원래 채널 그대로
    받아서 모노는 직접 두 채널로 복사한다. 3채널 이상만 ffmpeg가 섞는다.
    """
    path = Path(path)
    chunks = _run_ffmpeg(ffmpeg, path, ["-ar", str(sr), "-c:a", "pcm_f32le", "-f", "wav"])
    prefix = bytearray()
    for c in chunks:
        prefix += c[:_HEADER_PREFIX - len(prefix)].tobytes()
        if len(prefix) >= _HEADER_PREFIX:
            break
    try:
        channels, offset = _parse_wav_header(bytes(prefix))
    except ValueError as exc:
        raise AudioLoadError(f"읽을 수 없는 파일: {path.name}") from exc
    if channels > 2:
        data = _join(_run_ffmpeg(ffmpeg, path, ["-ar", str(sr), "-ac", "2", "-f", "f32le"]))
        channels = 2
    else:
        data = _join(chunks, offset)
    del chunks
    frame_bytes = 4 * max(channels, 1)
    usable = len(data) // frame_bytes * frame_bytes
    if channels < 1 or usable == 0:
        raise AudioLoadError(f"읽을 수 없는 파일: {path.name}")
    audio = data[:usable].view(np.float32).reshape(-1, channels)
    if channels == 1:
        stereo = np.empty((len(audio), 2), dtype=np.float32)
        stereo[:, 0] = audio[:, 0]
        stereo[:, 1] = audio[:, 0]
        return stereo
    return audio
