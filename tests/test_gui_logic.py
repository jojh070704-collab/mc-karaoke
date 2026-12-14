import tkinter as tk
from pathlib import Path

import numpy as np
import pytest

from fxhelp import rms_db, sine
from karaoke import gui, svc_config
from karaoke.appcapture import LIVE_RING_TARGET, AppCaptureError
from karaoke.browsers import Browser
from karaoke.devices import MSG_CABLE_LOST, MSG_MAIN_LOST
from karaoke.fxparams import FX_DEFAULTS
from karaoke.settings import default_settings


class StubAudio:
    def __init__(self, mixer):
        self.mixer = mixer
        self.practice = True
        self.latency_ms = 20.0
        self.frames_done = 0
        self.errors = []
        self.msg = None

    def start(self, choice):
        pass

    def stop(self):
        pass

    def check(self, now):
        return self.msg


class BrokenAudio(StubAudio):
    def check(self, now):
        raise RuntimeError("일부러 낸 오류")


class FakeCapture:
    instances = []

    def __init__(self, on_audio):
        self.on_audio = on_audio
        self.started = None
        self.stopped = False
        self.frames = 0
        self.error = None
        FakeCapture.instances.append(self)

    def start(self, pid):
        self.started = pid

    def stop(self):
        self.stopped = True


@pytest.fixture
def make_app(tmp_path, monkeypatch):
    monkeypatch.setattr(svc_config, "SVC_PATH", tmp_path / "v.properties")
    monkeypatch.setattr(gui, "BACKUP_PATH", tmp_path / "b.json")
    monkeypatch.setattr(gui, "ERROR_LOG", tmp_path / "err.txt")
    roots = []

    def make(audio_cls, browsers=None, alive=True, capture=FakeCapture):
        s = default_settings()
        s.mr_folder = str(tmp_path / "MR")
        s.cover_folder = str(tmp_path / "cover")
        root = tk.Tk()
        root.withdraw()
        roots.append(root)
        return gui.KaraokeApp(root, s, audio_cls, lambda rescan=False: [], save=False, interactive=False,
                              capture_factory=capture, browsers_fn=lambda: list(browsers or []),
                              alive_fn=lambda pid: alive, presets_path=tmp_path / "p.json")

    yield make
    for r in roots:
        try:
            r.destroy()
        except tk.TclError:
            pass


def _window_icon(root):
    # Windows의 Tk는 아이콘 이름을 돌려주지 않으므로 창에 붙은 아이콘 핸들을 직접 묻는다
    import ctypes
    user32 = ctypes.windll.user32
    user32.SendMessageW.restype = ctypes.c_ssize_t
    user32.SendMessageW.argtypes = [ctypes.c_void_p, ctypes.c_uint, ctypes.c_size_t, ctypes.c_ssize_t]
    root.update_idletasks()
    return user32.SendMessageW(int(root.wm_frame(), 16), 0x7F, 1, 0)  # WM_GETICON, ICON_BIG


def test_window_uses_app_icon(make_app):
    plain = tk.Tk()
    plain.withdraw()
    try:
        assert _window_icon(plain) == 0  # 아이콘을 안 넣은 창
    finally:
        plain.destroy()
    app = make_app(StubAudio)
    assert _window_icon(app.root) != 0


def test_lost_device_turns_dots_red_and_shows_message(make_app):
    app = make_app(StubAudio)
    app.audio.msg = MSG_MAIN_LOST
    app._tick()
    assert all(app.dev_labels[k][0].cget("fg") == "#c33" for k in ("mic", "hp", "send"))
    assert MSG_MAIN_LOST in app.status.cget("text")


def test_lost_cable_marks_only_send(make_app):
    app = make_app(StubAudio)
    app.audio.msg = MSG_CABLE_LOST
    app._tick()
    assert app.dev_labels["send"][0].cget("fg") == "#c33"
    assert MSG_CABLE_LOST in app.status.cget("text")


CHROME = Browser("chrome.exe", "크롬", 1234)


def test_start_live_with_browser(make_app):
    app = make_app(StubAudio, browsers=[CHROME])
    app.start_live()
    cap = FakeCapture.instances[-1]
    assert cap.started == 1234 and app.mixer.live and "크롬" in app.now_label.cget("text")


def test_live_stops_when_browser_exits(make_app):
    app = make_app(StubAudio, browsers=[CHROME], alive=False)
    app.start_live()
    app._tick()
    assert not app.mixer.live and FakeCapture.instances[-1].stopped
    assert "브라우저" in app.status.cget("text")


def test_playing_file_stops_capture(make_app):
    app = make_app(StubAudio, browsers=[CHROME])
    app.start_live()
    app._load_q.put((Path("a.mp3"), "mr", np.zeros((480, 2), np.float32), None, 0.0))
    app._tick()
    assert FakeCapture.instances[-1].stopped and not app.mixer.live and app.mixer.kind == "mr"


def test_live_ring_resyncs_after_audio_restart(make_app):
    app = make_app(StubAudio, browsers=[CHROME])
    app.start_live()
    ring, cap = app.live_ring, FakeCapture.instances[-1]
    app.audio.stop()                      # [장치]가 먼저 하는 일
    for _ in range(200):                  # 대화상자가 열린 2초 동안에도 캡처는 계속 쓴다
        cap.on_audio(np.zeros(480, np.float32))
    app._start_audio(rescan=False)        # [확인] / [취소]
    app.mixer.process(np.zeros(480, np.float32))
    assert ring.fill <= LIVE_RING_TARGET + 480


def test_stop_button_also_stops_live(make_app):
    app = make_app(StubAudio, browsers=[CHROME])
    app.start_live()
    app._on_stop()
    assert not app.mixer.live and FakeCapture.instances[-1].stopped


def test_capture_error_shows_message(make_app):
    class Failing(FakeCapture):
        def start(self, pid):
            raise AppCaptureError("브라우저 소리를 받을 수 없어요: 시험")

    app = make_app(StubAudio, browsers=[Browser("chrome.exe", "크롬", 1)], capture=Failing)
    app.start_live()
    assert not app.mixer.live and "받을 수 없어요" in app.status.cget("text")


def test_no_browser_running_shows_hint(make_app):
    app = make_app(StubAudio, browsers=[])
    app.start_live()
    assert not app.mixer.live and "브라우저" in app.status.cget("text")


def test_fx_window_slider_changes_engine(make_app):
    app = make_app(StubAudio)
    win = app.open_fx()
    win.set_value(("comp", "ratio"), 8.0)
    assert app.s.fx["comp"]["ratio"] == 8.0 and app.mixer.fx["comp"]["ratio"] == 8.0


def test_preset_load_keeps_mic_settings(make_app):
    app = make_app(StubAudio)
    win = app.open_fx()
    win.set_value(("input_gain_db",), 6.0)
    win.load_preset("라이브")
    assert app.s.fx["input_gain_db"] == 6.0 and app.s.fx["reverb"] != FX_DEFAULTS["reverb"]
    assert app.mixer.fx["reverb"] == app.s.fx["reverb"]


def _drag(scale, value):
    # 숨긴 창의 Scale 은 Tk가 명령을 부르지 않으므로, 끌었을 때 Tk가 하듯 슬라이더 명령을 값과 함께 부른다
    scale.set(value)
    scale.tk.call(scale.cget("command"), str(value))


def test_main_reverb_slider_is_fx_reverb_mix(make_app):
    app = make_app(StubAudio)
    _drag(app.scales["reverb_mix"], 50)
    assert app.s.fx["reverb"]["mix"] == pytest.approx(0.5) and app.mixer.fx["reverb"]["mix"] == pytest.approx(0.5)
    win = app.open_fx()
    assert win.controls[("reverb", "mix")].entry.get() == "50"


def test_loaded_song_is_leveled_and_label_shows_it(make_app, monkeypatch):
    app = make_app(StubAudio)
    loud = np.column_stack([sine(-12, seconds=3)] * 2)
    monkeypatch.setattr(gui, "load_audio", lambda path: loud)
    app._load_song(Path("a.mp3"), "cover")  # 로더 스레드가 하는 일
    app._tick()
    assert "· 크기 -6.0 dB 맞춤" in app.now_label.cget("text")
    assert rms_db(app.mixer._song[:, 0]) == pytest.approx(-18.0, abs=0.5)


def test_level_off_plays_original(make_app, monkeypatch):
    app = make_app(StubAudio)
    app.s.fx["level"]["on"] = False
    loud = np.column_stack([sine(-12, seconds=3)] * 2)
    monkeypatch.setattr(gui, "load_audio", lambda path: loud)
    app._load_song(Path("a.mp3"), "cover")
    app._tick()
    assert "크기" not in app.now_label.cget("text")
    assert rms_db(app.mixer._song[:, 0]) == pytest.approx(-12.0, abs=0.1)


def test_gate_off_shows_warning(make_app):
    app = make_app(StubAudio)
    win = app.open_fx()
    win.set_value(("gate", "on"), False)
    assert "잡음이 친구에게" in win.gate_warning.cget("text")


def test_fx_entry_takes_percent_and_reverts_bad_text(make_app):
    app = make_app(StubAudio)
    win = app.open_fx()
    ctl = win.controls[("reverb", "mix")]
    ctl.entry.delete(0, "end")
    ctl.entry.insert(0, "45")
    ctl.apply_entry()  # Enter
    assert app.s.fx["reverb"]["mix"] == pytest.approx(0.45) and app.scales["reverb_mix"].get() == 45
    ctl.entry.delete(0, "end")
    ctl.entry.insert(0, "abc")
    ctl.apply_entry()
    assert app.s.fx["reverb"]["mix"] == pytest.approx(0.45) and ctl.entry.get() == "45"
    gain = win.controls[("input_gain_db",)]
    gain.entry.delete(0, "end")
    gain.entry.insert(0, "99")  # 범위(-24~24) 밖은 잘린다
    gain.apply_entry()
    assert app.s.fx["input_gain_db"] == 24.0 and gain.entry.get() == "24.0"


def test_tick_survives_errors_and_keeps_running(make_app, tmp_path):
    app = make_app(BrokenAudio)  # 생성 중 첫 갱신에서 오류가 나도 창이 만들어져야 한다
    assert app.root.tk.call("after", "info")  # 다음 갱신이 예약돼 있다
    assert "오류" in app.status.cget("text")
    assert (tmp_path / "err.txt").exists()
