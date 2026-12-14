"""재부팅 뒤 가상 마이크 시험: CABLE Input 으로 보낸 소리가 CABLE Output 에 도착하는지.

종료 코드: 0 도착함, 1 신호 안 옴, 2 CABLE 장치 없음.
"""

from __future__ import annotations

import sys
import time

import numpy as np

from .devices import DEFAULT_HINT, pick_devices, wasapi_devices
from .dsp import SR, db_to_gain


def measure_delay(sent: np.ndarray, recorded: np.ndarray, sr: int) -> tuple[float, float]:
    """recorded 안에서 sent 가 시작하는 위치(ms)와 그 자리의 정규화 상관값."""
    sent = np.asarray(sent, dtype=np.float64)
    recorded = np.asarray(recorded, dtype=np.float64)
    if len(sent) == 0 or len(recorded) == 0:
        return 0.0, 0.0
    nfft = 1 << (len(sent) + len(recorded) - 1).bit_length()
    xc = np.fft.irfft(np.fft.rfft(recorded, nfft) * np.conj(np.fft.rfft(sent, nfft)), nfft)[:len(recorded)]
    lag = int(np.argmax(np.abs(xc)))
    seg = recorded[lag:lag + len(sent)]
    ref = sent[:len(seg)]
    denom = float(np.sqrt(np.dot(ref, ref) * np.dot(seg, seg)))
    corr = float(np.dot(ref, seg) / denom) if denom > 0 else 0.0
    return lag * 1000.0 / sr, corr


def main() -> int:
    import sounddevice as sd

    devs = wasapi_devices()
    choice = pick_devices(devs, DEFAULT_HINT, DEFAULT_HINT)
    rec_dev = next((d for d in devs if d.inputs > 0 and "CABLE Output" in d.name), None)
    if choice.cable_out is None or rec_dev is None:
        print("CABLE 장치 없음 (VB-Cable 설치·재부팅 필요)")
        return 2

    rng = np.random.default_rng(1)
    sent = np.clip(rng.standard_normal(SR // 2) * db_to_gain(-12), -1, 1).astype(np.float32)
    chunks: list[np.ndarray] = []

    def on_input(indata, frames, time_info, status):
        chunks.append(indata[:, 0].copy())

    wait_s = 0.2
    with sd.InputStream(device=rec_dev.index, samplerate=SR, channels=1, dtype="float32",
                        extra_settings=sd.WasapiSettings(auto_convert=True), callback=on_input):
        time.sleep(wait_s)
        sd.play(np.column_stack([sent, sent]), samplerate=SR, device=choice.cable_out.index,
                extra_settings=sd.WasapiSettings(auto_convert=True), blocking=True)
        time.sleep(1.3)
    recorded = np.concatenate(chunks) if chunks else np.zeros(0, np.float32)
    ms, corr = measure_delay(sent, recorded, SR)
    if corr >= 0.5:
        print(f"도착함: 지연 약 {max(ms - wait_s * 1000, 0):.0f} ms (상관 {corr:.2f})")
        return 0
    print(f"신호가 오지 않았어요 (상관 {corr:.2f}). VB-Cable 설치와 재부팅을 확인해 주세요.")
    return 1


if __name__ == "__main__":
    sys.exit(main())
