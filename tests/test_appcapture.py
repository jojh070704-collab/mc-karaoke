import gc
import subprocess
import sys
import time

import comtypes
import numpy as np
import pytest

from karaoke import appcapture
from karaoke.appcapture import AppCapture, AppCaptureError, StallWatch, auto_live_comp_ms

# 헤드폰(USB)으로 -80 dBFS(들리지 않는 크기) 사인파를 내는 자식 프로세스.
# 친구가 듣고 있을 수 있는 CABLE 로는 내지 않는다.
TONE_CODE = r'''
import sys, numpy as np, sounddevice as sd
secs, freq = float(sys.argv[1]), float(sys.argv[2])
dev = None
for i, d in enumerate(sd.query_devices()):
    api = sd.query_hostapis()[d["hostapi"]]["name"]
    if api == "Windows WASAPI" and d["max_output_channels"] > 0 and "USB Advanced Audio Device" in d["name"]:
        dev = i
        break
t = np.arange(int(48000 * secs)) / 48000
x = (10 ** (-80 / 20) * np.sin(2 * np.pi * freq * t)).astype("float32")
kw = {"extra_settings": sd.WasapiSettings(auto_convert=True)} if dev is not None else {}
sd.play(np.column_stack([x, x]), 48000, device=dev, blocking=True, **kw)
'''


def tone_process(seconds, freq):
    p = subprocess.Popen([sys.executable, "-c", TONE_CODE, str(seconds), str(freq)])
    time.sleep(0.8)
    return p


def collect(pid, seconds=1.5):
    got = []
    cap = AppCapture(got.append)
    cap.start(pid)
    time.sleep(seconds)
    cap.stop()
    return (np.concatenate(got) if got else np.zeros(0, np.float32)), cap


def test_capture_child_tone():
    child = tone_process(4.0, 1000)
    try:
        audio, cap = collect(child.pid)
    finally:
        child.wait()
    assert cap.error is None and len(audio) > 48000
    peak_db = 20 * np.log10(np.max(np.abs(audio)))
    assert -81.5 < peak_db < -78.5
    spec = np.abs(np.fft.rfft(audio[-24000:]))
    assert abs(np.argmax(spec) * 48000 / 24000 - 1000) <= 4


def test_capture_silent_process_keeps_frames_flowing():
    child = tone_process(4.0, 1000)
    sleeper = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(4)"])
    try:
        audio, cap = collect(sleeper.pid)
    finally:
        child.wait()
        sleeper.wait()
    assert cap.frames > 48000 and np.all(audio == 0)


def test_start_on_dead_pid_raises_or_is_silent():
    p = subprocess.Popen([sys.executable, "-c", "pass"])
    p.wait()
    got = []
    cap = AppCapture(got.append)
    try:
        cap.start(p.pid)
    except AppCaptureError:
        return
    time.sleep(0.3)
    cap.stop()
    assert all(np.all(g == 0) for g in got)


def test_com_pointers_released_before_couninitialize(monkeypatch):
    # COM을 끈 뒤에 COM 객체를 놓으면 앱이 갑자기 꺼질 수 있으므로, 놓는 것이 먼저여야 한다
    events = []
    real_uninit = comtypes.CoUninitialize

    def uninit():
        events.append("uninit")
        real_uninit()

    monkeypatch.setattr(comtypes, "CoUninitialize", uninit)
    for cls in (appcapture.IAudioClient, appcapture.IAudioCaptureClient):
        real_release = cls.Release

        def release(self, _real=real_release):
            events.append("release")
            return _real(self)

        monkeypatch.setattr(cls, "Release", release)
    sleeper = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(3)"])
    try:
        cap = AppCapture(lambda a: None)
        cap.start(sleeper.pid)
        time.sleep(0.3)
        cap.stop()
    finally:
        sleeper.wait()
    gc.collect()
    assert "uninit" in events and "release" in events
    last_release = max(i for i, e in enumerate(events) if e == "release")
    assert last_release < events.index("uninit")


def test_stop_twice_is_safe():
    cap = AppCapture(lambda a: None)
    cap.stop()
    cap.stop()


def test_stall_watch():
    w = StallWatch(1.0)
    assert w.check(0, 0.0) is False and w.check(480, 0.5) is False
    assert w.check(480, 1.4) is False and w.check(480, 1.6) is True
    w.reset()
    assert w.check(480, 5.0) is False


def test_auto_live_comp():
    assert auto_live_comp_ms(54.0) == pytest.approx(14.0)
    assert auto_live_comp_ms(20.0) == pytest.approx(-20.0)
