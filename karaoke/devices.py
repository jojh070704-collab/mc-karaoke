"""WASAPI 장치 목록·고르기와 오디오 스트림.

마이크와 헤드폰은 가능하면 한 듀플렉스 스트림(같은 시계)으로 열고, 안 되면
입력·출력을 따로 연다. CABLE Input 은 따로 연 출력 스트림이고, 없으면 연습 모드다.
모든 장치는 공유 모드로만 연다.
"""

from __future__ import annotations

import argparse
import sys
import time
from dataclasses import dataclass

import numpy as np

from .dsp import BLOCK, SR
from .mixer import Mixer
from .ring import DriftRing

DEFAULT_HINT = "USB Advanced Audio Device"
_FALLBACK_SKIP = ("CABLE", "NVIDIA RTX Voice")
STALL_S = 1.0
MSG_MAIN_LOST = "장치 연결이 끊겼어요 — [장치]를 눌러 다시 연결해 주세요"
MSG_CABLE_LOST = "가상 마이크 연결이 끊겼어요 — [장치]를 눌러 다시 연결해 주세요"


@dataclass
class DeviceInfo:
    index: int
    name: str
    inputs: int
    outputs: int


@dataclass
class DeviceChoice:
    mic: DeviceInfo | None
    headphone: DeviceInfo | None
    cable_out: DeviceInfo | None
    cable_rec_name: str | None


class AudioIOError(Exception):
    """장치를 열지 못했을 때. 메시지는 화면에 그대로 보여 준다."""


def _sd():
    import sounddevice as sd
    return sd


def wasapi_settings(sd, raw: bool = False):
    """WASAPI 공유 모드 설정.

    raw=True 면 Windows 소리 효과(음성 선명도의 AI 잡음 제거 등)를 건너뛴 원음으로 연다.
    그 잡음 제거는 노래의 길게 끄는 음을 잡음으로 보고 깎아서 목소리가 중간에 끊긴다.
    """
    settings = sd.WasapiSettings(auto_convert=True)
    if raw:
        try:
            settings._streaminfo.streamOption = sd._lib.eStreamOptionRaw
        except Exception:
            pass
    return settings


def wasapi_devices(rescan: bool = False) -> list[DeviceInfo]:
    """WASAPI 장치 목록. rescan=True 이면 PortAudio를 다시 시작해 새로 꽂은 장치도 찾는다
    (열린 스트림이 없을 때만 부른다)."""
    sd = _sd()
    if rescan:
        try:
            sd._terminate()
            sd._initialize()
        except Exception:
            pass
    api = next((i for i, a in enumerate(sd.query_hostapis()) if a["name"] == "Windows WASAPI"), None)
    if api is None:
        return []
    return [DeviceInfo(i, d["name"], int(d["max_input_channels"]), int(d["max_output_channels"]))
            for i, d in enumerate(sd.query_devices()) if d["hostapi"] == api]


def _pick(devs: list[DeviceInfo], hint: str, want_input: bool) -> DeviceInfo | None:
    cands = [d for d in devs if (d.inputs if want_input else d.outputs) > 0]
    for d in cands:
        if hint and hint in d.name and "CABLE" not in d.name:
            return d
    for d in cands:
        if not any(skip in d.name for skip in _FALLBACK_SKIP):
            return d
    return None


def pick_devices(devs: list[DeviceInfo], mic_hint: str, hp_hint: str) -> DeviceChoice:
    return DeviceChoice(
        mic=_pick(devs, mic_hint, True),
        headphone=_pick(devs, hp_hint, False),
        cable_out=next((d for d in devs if d.outputs > 0 and "CABLE Input" in d.name), None),
        cable_rec_name=next((d.name for d in devs if d.inputs > 0 and "CABLE Output" in d.name), None),
    )


class AudioIO:
    def __init__(self, mixer: Mixer, sd=None):
        self.mixer = mixer
        self.ring = DriftRing()
        self.practice = True
        self.latency_ms = 0.0
        self.frames_done = 0
        self.cable_frames = 0
        self.errors: list[str] = []
        self._sd_module = sd
        self._streams: list = []
        self._mic_ring: DriftRing | None = None
        self._send = False
        self._started = False
        self.mic_raw = False
        self._watch: dict[str, tuple[int, float]] = {}

    def check(self, now: float) -> str | None:
        """콜백이 STALL_S 초 넘게 멈췄으면(장치가 뽑힘 등) 한국어 안내를 돌려준다."""
        if not self._started:
            return None
        watch = [("main", self.frames_done, MSG_MAIN_LOST)]
        if self._send:
            watch.append(("cable", self.cable_frames, MSG_CABLE_LOST))
        for key, value, msg in watch:
            last = self._watch.get(key)
            if last is None or last[0] != value:
                self._watch[key] = (value, now)
            elif now - last[1] > STALL_S:
                return msg
        return None

    # ---- 콜백 (오디오 스레드) ----
    def _mix(self, mic: np.ndarray, outdata: np.ndarray, frames: int) -> None:
        try:
            hp, send = self.mixer.process(mic)
            outdata[:] = hp
            if self._send:
                self.ring.write(send)
        except Exception as exc:  # 콜백에서 예외가 나면 스트림이 멈추므로 무음으로 넘긴다
            outdata.fill(0)
            if len(self.errors) < 20:
                self.errors.append(f"소리 처리 오류: {exc}")
        self.frames_done += frames

    def _duplex_cb(self, indata, outdata, frames, time_info, status):
        self._mix(indata[:, 0], outdata, frames)

    def _in_cb(self, indata, frames, time_info, status):
        self._mic_ring.write(indata[:, 0])

    def _hp_cb(self, outdata, frames, time_info, status):
        self._mix(self._mic_ring.read(frames), outdata, frames)

    def _cable_cb(self, outdata, frames, time_info, status):
        y = self.ring.read(frames)
        outdata[:, 0] = y
        outdata[:, 1] = y
        self.cable_frames += frames

    # ---- 시작·정지 (화면 스레드) ----
    def _close_all(self) -> None:
        for s in self._streams:
            try:
                s.stop()
                s.close()
            except Exception:
                pass
        self._streams = []

    def _open_mic_and_headphone(self, sd, choice: DeviceChoice, common: dict, raw: bool) -> None:
        """마이크+헤드폰을 한 듀플렉스로, 안 되면 따로 연다. 둘 다 안 되면 예외를 그대로 낸다."""
        try:
            s = sd.Stream(device=(choice.mic.index, choice.headphone.index), channels=(1, 2),
                          extra_settings=(wasapi_settings(sd, raw), wasapi_settings(sd)),
                          callback=self._duplex_cb, **common)
            self._streams.append(s)
            s.start()
            self.latency_ms = (s.latency[0] + s.latency[1]) * 1000.0
            self._mic_ring = None
        except Exception:
            self._close_all()
            self._mic_ring = DriftRing(target=3 * BLOCK)
            si = sd.InputStream(device=choice.mic.index, channels=1, extra_settings=wasapi_settings(sd, raw),
                                callback=self._in_cb, **common)
            self._streams.append(si)
            so = sd.OutputStream(device=choice.headphone.index, channels=2, extra_settings=wasapi_settings(sd),
                                 callback=self._hp_cb, **common)
            self._streams.append(so)
            si.start()
            so.start()
            self.latency_ms = (si.latency + so.latency) * 1000.0 + 3 * BLOCK * 1000.0 / SR

    def start(self, choice: DeviceChoice) -> None:
        self.stop()
        if choice.mic is None or choice.headphone is None:
            raise AudioIOError("마이크나 헤드폰 장치를 찾지 못했어요")
        sd = self._sd_module or _sd()
        self._watch = {}
        common = dict(samplerate=SR, blocksize=BLOCK, dtype="float32", latency="low")
        self.ring = DriftRing()
        self.errors = []
        self._send = False
        self.mic_raw = False
        last_exc: Exception | None = None
        for raw in (True, False):  # 원음(RAW)이 안 되는 장치면 지금까지 방식으로 연다
            try:
                self._open_mic_and_headphone(sd, choice, common, raw)
                self.mic_raw = raw
                break
            except Exception as exc:
                last_exc = exc
                self._close_all()
        else:
            raise AudioIOError(f"장치를 열 수 없어요: {choice.mic.name} / {choice.headphone.name}") from last_exc
        if not self.mic_raw:
            self.errors.append("마이크를 원음(RAW)으로 열 수 없어 Windows 잡음 제거가 걸린 채예요")

        self.practice = True
        if choice.cable_out is not None:
            try:
                sc = sd.OutputStream(device=choice.cable_out.index, channels=2,
                                     extra_settings=wasapi_settings(sd),
                                     callback=self._cable_cb, **common)
                sc.start()
                self._streams.append(sc)
                self.practice = False
                self._send = True
            except Exception as exc:
                self.errors.append(f"가상 마이크를 열 수 없어요: {choice.cable_out.name} ({exc})")
        self._started = True

    def stop(self) -> None:
        self._started = False
        self._send = False
        self._close_all()


def _describe(choice: DeviceChoice) -> str:
    def name(d):
        return d.name if d else "없음"
    return (f"마이크={name(choice.mic)} | 헤드폰={name(choice.headphone)} | "
            f"보내는 곳={name(choice.cable_out)} | 보이스챗에서 고를 이름={choice.cable_rec_name or '없음'}")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="노래방 장치 확인")
    parser.add_argument("--probe", action="store_true", help="무음으로 2초 동안 장치를 열어 본다")
    args = parser.parse_args(argv)
    devs = wasapi_devices()
    print("WASAPI 장치:")
    for d in devs:
        print(f"  [{d.index}] {d.name} (입력 {d.inputs}, 출력 {d.outputs})")
    choice = pick_devices(devs, DEFAULT_HINT, DEFAULT_HINT)
    print("고른 장치:", _describe(choice))
    if args.probe:
        io = AudioIO(Mixer())
        try:
            io.start(choice)
        except AudioIOError as exc:
            print("오류:", exc)
            return 1
        time.sleep(2.0)
        io.stop()
        print(f"frames_done={io.frames_done} latency_ms={io.latency_ms:.1f} "
              f"연습 모드: {'예' if io.practice else '아니오'} 스트림 수={'듀플렉스' if io._mic_ring is None else '입력·출력 따로'}")
        for e in io.errors:
            print("경고:", e)
    return 0


if __name__ == "__main__":
    sys.exit(main())
