import types

import numpy as np
import pytest

from karaoke.cable_test import measure_delay
from karaoke.devices import (AudioIO, AudioIOError, DeviceChoice, DeviceInfo, pick_devices,
                             wasapi_settings)
from karaoke.mixer import Mixer

PC = [DeviceInfo(0, "스피커(USB Advanced Audio Device)", 0, 2), DeviceInfo(1, "Speakers(NVIDIA RTX Voice)", 0, 2),
      DeviceInfo(2, "마이크(USB Advanced Audio Device)", 1, 0), DeviceInfo(3, "마이크(NVIDIA RTX Voice)", 1, 0)]
CABLE = [DeviceInfo(4, "CABLE Input(VB-Audio Virtual Cable)", 0, 2),
         DeviceInfo(5, "CABLE Output(VB-Audio Virtual Cable)", 2, 0)]
HINT = "USB Advanced Audio Device"


def test_pick_without_cable_is_practice():
    c = pick_devices(PC, HINT, HINT)
    assert c.mic.index == 2 and c.headphone.index == 0 and c.cable_out is None and c.cable_rec_name is None


def test_pick_with_cable():
    c = pick_devices(PC + CABLE, HINT, HINT)
    assert c.cable_out.index == 4 and c.cable_rec_name == "CABLE Output(VB-Audio Virtual Cable)"


def test_fallback_skips_rtx_voice_and_cable():
    c = pick_devices(PC + CABLE, "없는장치", "없는장치")
    assert c.mic.index == 2 and c.headphone.index == 0


def test_pick_empty():
    assert pick_devices([], HINT, HINT) == DeviceChoice(None, None, None, None)


def test_start_failure_raises_audioioerror():
    with pytest.raises(AudioIOError):
        AudioIO(Mixer()).start(DeviceChoice(DeviceInfo(999, "없음", 1, 0), DeviceInfo(998, "없음", 0, 2), None, None))


class FakeStream:
    created = []

    def __init__(self, device=None, channels=None, callback=None, **kw):
        self.device, self.channels, self.callback = device, channels, callback
        self.extra = kw.get("extra_settings")
        self.latency = (0.01, 0.02) if isinstance(channels, tuple) else 0.01
        FakeStream.created.append(self)

    def start(self):
        pass

    def stop(self):
        pass

    def close(self):
        pass


class FakeLib:
    eStreamOptionNone = 0
    eStreamOptionRaw = 1


class FakeSettings:
    def __init__(self, **kw):
        self._streaminfo = types.SimpleNamespace(streamOption=FakeLib.eStreamOptionNone)


class FakeSD:
    Stream = InputStream = OutputStream = FakeStream
    WasapiSettings = FakeSettings
    _lib = FakeLib


def started_io(with_cable=True):
    FakeStream.created = []
    io = AudioIO(Mixer(), sd=FakeSD)
    devs = PC + (CABLE if with_cable else [])
    io.start(pick_devices(devs, HINT, HINT))
    return io


def feed(io, main=True, cable=True):
    duplex = FakeStream.created[0]
    if main:
        duplex.callback(np.zeros((480, 1), np.float32), np.zeros((480, 2), np.float32), 480, None, None)
    if cable and len(FakeStream.created) > 1:
        FakeStream.created[1].callback(np.zeros((480, 2), np.float32), 480, None, None)


def test_check_silent_while_streams_run():
    io = started_io()
    for t in (0.0, 0.5, 1.0, 1.5, 2.0):
        feed(io)
        assert io.check(t) is None


def test_check_reports_lost_headphone_or_mic():
    io = started_io()
    feed(io)
    assert io.check(0.0) is None
    for t in (0.5, 1.0, 1.6):
        feed(io, main=False)
        msg = io.check(t)
    assert msg is not None and "장치 연결이 끊겼어요" in msg


def test_check_reports_lost_cable_only():
    io = started_io()
    feed(io)
    io.check(0.0)
    for t in (0.5, 1.0, 1.6):
        feed(io, cable=False)
        msg = io.check(t)
    assert msg is not None and "가상 마이크 연결이 끊겼어요" in msg


def test_check_ignores_cable_in_practice_mode():
    io = started_io(with_cable=False)
    for t in (0.0, 0.6, 1.2, 1.8):
        feed(io)
        assert io.check(t) is None


def test_check_silent_after_stop():
    io = started_io()
    io.check(0.0)
    io.stop()
    assert io.check(5.0) is None


def _option(settings):
    return settings._streaminfo.streamOption


def test_mic_opened_raw_but_headphones_not():
    # Windows '음성 선명도'(AI 잡음 제거)가 노래의 긴 음을 깎으므로 마이크는 원음(RAW)으로 연다
    io = started_io()
    duplex = FakeStream.created[0]
    mic_settings, hp_settings = duplex.extra
    assert _option(mic_settings) == FakeLib.eStreamOptionRaw
    assert _option(hp_settings) == FakeLib.eStreamOptionNone
    assert io.mic_raw is True


def test_falls_back_to_normal_mic_when_raw_refused():
    class RawRefusing(FakeStream):
        def __init__(self, device=None, channels=None, callback=None, **kw):
            st = kw.get("extra_settings")
            mic_settings = st[0] if isinstance(st, tuple) else st
            if _option(mic_settings) == FakeLib.eStreamOptionRaw:
                raise RuntimeError("RAW not supported")
            super().__init__(device, channels, callback, **kw)

    class SD(FakeSD):
        Stream = InputStream = RawRefusing

    FakeStream.created = []
    io = AudioIO(Mixer(), sd=SD)
    io.start(pick_devices(PC + CABLE, HINT, HINT))
    duplex = [s for s in FakeStream.created if s.channels == (1, 2)][0]
    assert _option(duplex.extra[0]) == FakeLib.eStreamOptionNone and io.mic_raw is False
    assert any("잡음 제거" in e for e in io.errors)


def test_real_wasapi_settings_sets_raw_option():
    import sounddevice as sd
    assert _option(wasapi_settings(sd, raw=True)) == sd._lib.eStreamOptionRaw
    assert _option(wasapi_settings(sd, raw=False)) == sd._lib.eStreamOptionNone


def test_measure_delay_finds_shift():
    rng = np.random.default_rng(0)
    sent = rng.standard_normal(24000).astype(np.float32)
    rec = np.concatenate([np.zeros(1920, np.float32), sent, np.zeros(1000, np.float32)])
    ms, corr = measure_delay(sent, rec, 48000)
    assert ms == pytest.approx(40.0, abs=0.1) and corr > 0.9
