"""섞기 엔진: 재생 위치, 헤드폰 소리, 보내는 소리, 박자 보정, 효과, 미터.

화면 스레드는 음량·박자 보정·마이크 켜짐 속성을 쓰고 재생 명령과 set_fx()를 부른다.
오디오 스레드는 process()를 부른다. 상태 변경은 잠금 안에서 한다.
"""

from __future__ import annotations

import threading
from typing import Callable

import numpy as np

from .dsp import SR, DelayLine, peak_db
from .fx import MusicChain, SmoothLimiter, VoiceChain, eq_sos, voice_space_sos
from .fxparams import merge_fx


class Mixer:
    def __init__(self, sr: int = SR, max_comp_ms: float = 300.0):
        self.sr = sr
        self.max_comp_ms = max_comp_ms
        # 화면 스레드가 쓰는 값
        self.voice_vol = 1.0
        self.mr_send_vol = 0.6
        self.hp_mr_vol = 0.8
        self.monitor_vol = 0.0
        self.comp_ms = 30.0
        self.mic_on = True
        # 효과: 목소리 사슬, 반주 사슬(보내는 소리만), 보내는 소리 리미터. 값은 set_fx()로 바꾼다
        self.voice_fx = VoiceChain(sr)
        self.music_fx = MusicChain(sr)
        self.master = SmoothLimiter(sr)
        self.fx: dict = {}
        # 읽기 전용 상태
        self.state = "stopped"
        self.kind: str | None = None
        self.position = 0
        self.length = 0
        self.mic_db = -120.0
        self.send_db = -120.0
        self.clipping = False
        self.gate_open = False
        self.comp_gr_db = 0.0
        self.duck_gr_db = 0.0
        self.limiter_gr_db = 0.0
        self.on_end: Callable[[], None] | None = None

        self.live_db = -120.0
        self._song = np.zeros((0, 2), dtype=np.float32)
        self._live = None  # 실시간 입력(브라우저 소리): read(n) -> 모노 float32
        self._delay = DelayLine(int(round(max_comp_ms * sr / 1000)))   # MR 늦추기
        self._vdelay = DelayLine(int(round(max_comp_ms * sr / 1000)))  # 목소리 늦추기(박자 보정 음수)
        self._lock = threading.Lock()
        self._fx_pending = None
        self.set_fx(None)

    def set_fx(self, fx: dict | None) -> None:
        """효과 값을 바꾼다(화면 스레드). 계수는 여기서 계산하고, 오디오 스레드가 다음 블록 시작에서 바꿔 끼운다."""
        fx = merge_fx(fx)
        prepared = (fx, eq_sos(fx), voice_space_sos(fx))
        with self._lock:
            self.fx = fx
            self._fx_pending = prepared

    @property
    def live(self) -> bool:
        return self._live is not None

    def start_live(self, source) -> None:
        """파일 재생을 멈추고 실시간 입력(브라우저 소리)을 MR로 쓴다. 헤드폰으로는 내보내지 않는다."""
        with self._lock:
            self.state = "stopped"
            self.position = 0
            self._live = source
            self.kind = "live"
            self.mic_on = True

    def stop_live(self) -> None:
        with self._lock:
            self._live = None
            if self.kind == "live":
                self.kind = None
            self.live_db = -120.0

    # ---- 재생 명령 (화면 스레드) ----
    def load(self, song: np.ndarray, kind: str) -> None:
        song = np.ascontiguousarray(song, dtype=np.float32).reshape(-1, 2)
        with self._lock:
            self._live = None
            self.live_db = -120.0
            self._song = song
            self.kind = kind
            self.length = len(song)
            self.position = 0
            self.state = "stopped"
            self.mic_on = (kind == "mr")

    def play(self) -> None:
        with self._lock:
            if self.length > 0:
                self.state = "playing"

    def pause(self) -> None:
        with self._lock:
            if self.state == "playing":
                self.state = "paused"

    def stop(self) -> None:
        with self._lock:
            self.state = "stopped"
            self.position = 0

    def seek(self, seconds: float) -> None:
        with self._lock:
            self.position = int(min(max(round(seconds * self.sr), 0), self.length))

    # ---- 오디오 스레드 ----
    def process(self, mic: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
        mic = np.asarray(mic, dtype=np.float32).reshape(-1)
        n = len(mic)
        ended = False
        with self._lock:
            pending, self._fx_pending = self._fx_pending, None
            live = self._live
            kind = self.kind
            song_blk = np.zeros((n, 2), dtype=np.float32)
            if live is None and self.state == "playing":
                chunk = self._song[self.position:self.position + n]
                song_blk[:len(chunk)] = chunk
                self.position += n
                if self.position >= self.length:
                    self.state = "stopped"
                    self.position = 0
                    ended = True

        if pending is not None:
            fx, eq, space = pending
            self.voice_fx.configure(fx, eq=eq)
            self.music_fx.configure(fx, space=space)
            self.master.configure(fx["limiter"])

        self.mic_db = peak_db(mic)
        voice = self.voice_fx.process(mic if self.mic_on else np.zeros(n, dtype=np.float32))

        if live is not None:
            mr_mono = np.zeros(n, dtype=np.float32)
            got = np.asarray(live.read(n), dtype=np.float32).reshape(-1)[:n]
            mr_mono[:len(got)] = got
            self.live_db = peak_db(mr_mono)
        else:
            mr_mono = song_blk.mean(axis=1, dtype=np.float32)
        music = self.music_fx.eq(mr_mono, apply=kind in ("mr", "live"))

        # 박자 보정: 양수면 MR을, 음수면 보내는 목소리를 그만큼 늦춘다
        comp = min(max(float(self.comp_ms), -self.max_comp_ms), self.max_comp_ms)
        shift = int(round(abs(comp) * self.sr / 1000))
        delayed_mr = self._delay.process(music, shift if comp >= 0 else 0)
        voice_send = self._vdelay.process(voice, shift if comp < 0 else 0)
        # 덕킹: 박자 보정이 끝난 반주를, 박자 보정이 끝난 목소리(보내기 음량 전)를 보고 낮춘다
        music_send = self.music_fx.duck(delayed_mr, key=voice_send)

        send = self.master.process(voice_send * np.float32(self.voice_vol)
                                   + music_send * np.float32(self.mr_send_vol))
        self.send_db = peak_db(send)
        self.limiter_gr_db = self.master.reduction_db
        self.clipping = self.limiter_gr_db > 0.5
        self.gate_open = self.voice_fx.gate_open
        self.comp_gr_db = self.voice_fx.comp_gr_db
        self.duck_gr_db = self.music_fx.duck_gr_db

        hp = song_blk * np.float32(self.hp_mr_vol) + voice[:, None] * np.float32(self.monitor_vol)
        np.clip(hp, -1.0, 1.0, out=hp)

        if ended and self.on_end is not None:
            self.on_end()
        return hp.astype(np.float32, copy=False), send.astype(np.float32, copy=False)
