import subprocess
import threading
import time
import wave
from pathlib import Path

import numpy as np
import pytest

from karaoke.audiofile import AudioLoadError, list_songs, load_audio

COVER_DIR = Path.home() / "Music" / "노래"


def write_wav(path, data_int16, sr, ch):
    with wave.open(str(path), "wb") as w:
        w.setnchannels(ch)
        w.setsampwidth(2)
        w.setframerate(sr)
        w.writeframes(np.asarray(data_int16, dtype="<i2").tobytes())


def test_list_songs_filters_and_sorts(tmp_path):
    for n in ["b.mp3", "a.WAV", "notes.txt"]:
        (tmp_path / n).write_bytes(b"x")
    (tmp_path / "sub").mkdir()
    (tmp_path / "sub" / "c.mp3").write_bytes(b"x")
    assert [p.name for p in list_songs(tmp_path)] == ["a.WAV", "b.mp3"]


def test_list_songs_missing_folder_returns_empty(tmp_path):
    assert list_songs(tmp_path / "없음") == []


def test_load_audio_resamples_mono_44k(tmp_path):
    t = np.arange(44100) / 44100
    write_wav(tmp_path / "m.wav", (0.5 * 32767 * np.sin(2 * np.pi * 440 * t)).astype(np.int16), 44100, 1)
    a = load_audio(tmp_path / "m.wav")
    assert a.dtype == np.float32 and a.shape[1] == 2
    assert abs(a.shape[0] - 48000) <= 64
    np.testing.assert_array_equal(a[:, 0], a[:, 1])
    assert 0.45 < np.max(np.abs(a)) < 0.55


def test_load_audio_bad_file_raises(tmp_path):
    p = tmp_path / "가짜.mp3"
    p.write_text("노래 아님", encoding="utf-8")
    with pytest.raises(AudioLoadError):
        load_audio(p)


def test_load_audio_missing_ffmpeg_raises(tmp_path):
    p = tmp_path / "m.wav"
    write_wav(p, np.zeros(100, np.int16), 48000, 1)
    with pytest.raises(AudioLoadError, match="ffmpeg"):
        load_audio(p, ffmpeg="ffmpeg-없음.exe")


def test_load_audio_does_not_stall_other_threads(tmp_path):
    # 곡을 불러오는 동안에도 오디오 콜백(10 ms마다)이 GIL을 얻을 수 있어야 한다
    sr, n = 44100, 44100 * 180
    data = (np.random.default_rng(0).standard_normal((n, 2)) * 3000).astype(np.int16)
    write_wav(tmp_path / "long.wav", data.reshape(-1), sr, 2)
    gaps, stop = [], threading.Event()

    def probe():
        last = time.perf_counter()
        while not stop.is_set():
            time.sleep(0.001)
            now = time.perf_counter()
            gaps.append(now - last)
            last = now

    t = threading.Thread(target=probe)
    t.start()
    try:
        a = load_audio(tmp_path / "long.wav")
    finally:
        stop.set()
        t.join()
    assert abs(a.shape[0] - 48000 * 180) <= 64
    assert max(gaps) < 0.015, f"최대 멈춤 {max(gaps) * 1000:.1f} ms"


def test_load_audio_three_channels_downmixed(tmp_path):
    n = 48000
    data = np.zeros((n, 3), np.int16)
    data[:, 0] = 8000
    write_wav(tmp_path / "c3.wav", data.reshape(-1), 48000, 3)
    a = load_audio(tmp_path / "c3.wav")
    assert a.shape[1] == 2 and abs(a.shape[0] - n) <= 64 and np.max(np.abs(a)) > 0.05


@pytest.mark.skipif(not COVER_DIR.exists(), reason="커버곡 폴더 없음")
def test_load_real_cover_song():
    # 사용자가 곡을 넣고 빼므로 길이를 고정하지 않고, ffprobe가 잰 길이와 맞는지 본다
    song = list_songs(COVER_DIR)[0]
    a = load_audio(song)
    probe = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration",
                            "-of", "default=nw=1:nk=1", str(song)], capture_output=True, text=True)
    assert abs(a.shape[0] / 48000 - float(probe.stdout.strip())) < 0.1
