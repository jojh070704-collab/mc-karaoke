import numpy as np
import pytest

from karaoke.dsp import db_to_gain
from karaoke.fxparams import neutral_fx
from karaoke.mixer import Mixer


def make():
    # 효과를 모두 끈 값(리미터만 기본) → 결정적
    m = Mixer()
    m.set_fx(neutral_fx())
    return m


def run(m, mic, n=480):
    hp, send = zip(*[m.process(mic[i:i + n]) for i in range(0, len(mic), n)])
    return np.concatenate(hp), np.concatenate(send)


def test_send_mr_is_delayed_by_comp():
    song = np.zeros((4800, 2), np.float32)
    song[1000] = 0.5
    m = make()
    m.comp_ms = 25
    m.mr_send_vol = 1.0
    m.hp_mr_vol = 1.0
    m.load(song, "mr")
    m.mic_on = False
    m.play()
    hp, send = run(m, np.zeros(4800, np.float32))
    assert hp[1000, 0] == pytest.approx(0.5) and np.argmax(np.abs(send)) == 2200


def test_voice_sung_late_lands_on_beat():
    song = np.zeros((4800, 2), np.float32)
    song[1000] = 0.3
    mic = np.zeros(4800, np.float32)
    mic[2200] = 0.3
    m = make()
    m.comp_ms = 25
    m.mr_send_vol = 1.0
    m.voice_vol = 1.0
    m.load(song, "mr")
    m.play()
    _, send = run(m, mic)
    assert send[2200] == pytest.approx(0.6) and np.count_nonzero(send) == 1


def test_load_cover_mutes_mic_and_mr_unmutes():
    m = make()
    m.load(np.zeros((10, 2), np.float32), "cover")
    assert m.mic_on is False
    m.load(np.zeros((10, 2), np.float32), "mr")
    assert m.mic_on is True


def test_song_end_stops_once_and_tail_plays_out():
    calls = []
    m = make()
    m.on_end = lambda: calls.append(1)
    m.comp_ms = 10
    m.mr_send_vol = 1.0
    m.load(np.full((2000, 2), 0.3, np.float32), "cover")
    m.play()
    _, send = run(m, np.zeros(4800, np.float32))
    assert calls == [1] and m.state == "stopped" and m.position == 0
    assert np.all(send[480:2480] == pytest.approx(0.3)) and np.all(send[2480:] == 0)


def test_load_while_playing_resets():
    m = make()
    m.load(np.full((48000, 2), 0.1, np.float32), "mr")
    m.play()
    run(m, np.zeros(4800, np.float32))
    m.load(np.zeros((100, 2), np.float32), "cover")
    assert (m.state, m.position, m.length) == ("stopped", 0, 100)


def test_pause_holds_position_and_silences_headphones():
    m = make()
    m.load(np.full((48000, 2), 0.2, np.float32), "mr")
    m.play()
    run(m, np.zeros(960, np.float32))
    m.pause()
    pos = m.position
    hp, _ = run(m, np.zeros(960, np.float32))
    assert m.position == pos and np.all(hp == 0)


def test_seek_clamps():
    m = make()
    m.load(np.zeros((48000, 2), np.float32), "mr")
    m.seek(-5)
    assert m.position == 0
    m.seek(1e9)
    assert m.position == 48000


def test_idle_send_is_exact_zero_with_default_gate():
    rng = np.random.default_rng(0)
    m = Mixer()  # 기본 효과(게이트 -50 dB, 리버브 20 %)
    mic = (rng.standard_normal(48000 * 3) * db_to_gain(-70)).astype(np.float32)
    _, send = run(m, mic)
    assert np.all(send[-48000:] == 0.0)


class Feed:
    def __init__(self, x):
        self.x, self.i = x, 0

    def read(self, n):
        out = np.zeros(n, np.float32)
        chunk = self.x[self.i:self.i + n]
        out[:len(chunk)] = chunk
        self.i += n
        return out


def test_live_mr_goes_to_send_not_headphones():
    x = np.zeros(4800, np.float32)
    x[1000] = 0.5
    m = make()
    m.comp_ms = 25
    m.mr_send_vol = 1.0
    m.hp_mr_vol = 1.0
    m.monitor_vol = 0.0
    m.start_live(Feed(x))
    hp, send = run(m, np.zeros(4800, np.float32))
    assert np.all(hp == 0) and np.argmax(np.abs(send)) == 2200 and send[2200] == pytest.approx(0.5)


def test_negative_comp_delays_voice_not_mr():
    x = np.zeros(4800, np.float32)
    x[1000] = 0.3
    mic = np.zeros(4800, np.float32)
    mic[1000] = 0.3
    m = make()
    m.comp_ms = -25
    m.mr_send_vol = 1.0
    m.voice_vol = 1.0
    m.start_live(Feed(x))
    _, send = run(m, mic)
    assert send[1000] == pytest.approx(0.3) and send[2200] == pytest.approx(0.3)


def test_start_live_stops_file_and_turns_mic_on():
    m = make()
    m.load(np.full((48000, 2), 0.1, np.float32), "cover")
    m.play()
    run(m, np.zeros(960, np.float32))
    m.start_live(Feed(np.zeros(10, np.float32)))
    assert (m.live, m.state, m.position, m.kind, m.mic_on) == (True, "stopped", 0, "live", True)


def test_load_ends_live():
    m = make()
    m.start_live(Feed(np.zeros(10, np.float32)))
    m.load(np.zeros((100, 2), np.float32), "mr")
    assert m.live is False and m.kind == "mr"


def test_stop_live():
    m = make()
    m.start_live(Feed(np.zeros(10, np.float32)))
    m.stop_live()
    assert m.live is False and m.kind is None


def test_live_meter_reads_peak():
    t = np.arange(4800) / 48000
    m = make()
    m.start_live(Feed((0.1 * np.sin(2 * np.pi * 440 * t)).astype(np.float32)))
    run(m, np.zeros(4800, np.float32))
    assert m.live_db == pytest.approx(-20, abs=0.5)


def test_mic_meter_reads_peak():
    m = make()
    t = np.arange(4800) / 48000
    run(m, (0.1 * np.sin(2 * np.pi * 440 * t)).astype(np.float32))
    assert m.mic_db == pytest.approx(-20, abs=0.5)
