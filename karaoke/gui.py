"""마크 노래방 창 (tkinter).

다른 스레드(곡 불러오기, 오디오 콜백)는 Tk를 직접 건드리지 않는다.
곡 불러오기 결과는 큐로, 곡 끝 알림은 플래그로 넘기고 50 ms마다 화면 스레드가 확인한다.
"""

from __future__ import annotations

import argparse
import os
import queue
import sys
import threading
import time
import traceback
import tkinter as tk
from pathlib import Path
from tkinter import filedialog, messagebox, ttk

import numpy as np

from . import svc_config
from .appcapture import LIVE_RING_TARGET, AppCapture, AppCaptureError, StallWatch, auto_live_comp_ms
from .audiofile import AudioLoadError, list_songs, load_audio
from .browsers import Browser, find_browsers, list_processes, process_alive
from .devices import (MSG_CABLE_LOST, AudioIO, AudioIOError, DeviceChoice, pick_devices,
                      wasapi_devices)
from .dsp import SR
from .fx import loudness_gain
from .fxwindow import FxWindow
from .mixer import Mixer
from .presets import PresetStore
from .ring import DriftRing
from .settings import Settings, load_settings, save_settings

APP_DIR = Path(__file__).resolve().parents[1]
SETTINGS_PATH = APP_DIR / "settings.json"
PRESETS_PATH = APP_DIR / "presets.json"
BACKUP_PATH = APP_DIR / "svc_backup.json"
ERROR_LOG = APP_DIR / "오류기록.txt"
ICON_PATH = APP_DIR / "assets" / "karaoke.ico"
APP_ID = "MC.Karaoke.App"
FONT = ("맑은 고딕", 10)

GAME_APPLY_STEPS = ("게임 안에서 바꾸는 방법 (V키로 보이스챗 설정 열기):\n"
                    "① 마이크 장치 → CABLE Output\n"
                    "② 소음 제거 끄기\n"
                    "③ 음성 감지 → 수동(Manual)\n"
                    "④ 자동 음량 조절이 보이면 끄기")
GAME_RESTORE_STEPS = ("게임 안에서 되돌리는 방법 (V키로 보이스챗 설정 열기):\n"
                      "① 마이크 장치 → 마이크(USB Advanced Audio Device)\n"
                      "② 소음 제거 켜기\n"
                      "③ 음성 감지 → 자동(Auto)\n"
                      "④ 자동 음량 조절이 보이면 켜기")
SVC_MESSAGES = {
    "applied": "바꿨어요. 마크를 켜면 적용돼요.",
    "restored": "원래대로 돌렸어요. 마크를 켜면 적용돼요.",
    "already": "이미 노래방 설정이에요.",
    "no-backup": "되돌릴 백업이 없어요.",
    "missing-file": "보이스챗 설정 파일을 찾지 못했어요. 마크를 보이스챗 모드와 한 번 켜 주세요.",
}
MSG_NO_BROWSER = "켜져 있는 브라우저가 없어요 — 유튜브를 브라우저로 열고 [다시 찾기]를 눌러 주세요"
MSG_LIVE_LOST = "브라우저가 꺼졌거나 소리 받기가 멈췄어요 — [받기 시작]을 다시 눌러 주세요"


class FakeAudioIO:
    """--smoke 용: 장치를 열지 않는다."""

    def __init__(self, mixer: Mixer):
        self.mixer = mixer
        self.practice = True
        self.latency_ms = 20.0
        self.frames_done = 0
        self.errors: list[str] = []

    def start(self, choice: DeviceChoice) -> None:
        pass

    def stop(self) -> None:
        pass

    def check(self, now: float) -> str | None:
        return None


def _fmt_time(samples: int) -> str:
    sec = int(samples / SR)
    return f"{sec // 60:02d}:{sec % 60:02d}"


class KaraokeApp:
    def __init__(self, root: tk.Tk, settings: Settings, audio_factory, devices_fn,
                 save: bool = True, interactive: bool = True, capture_factory=AppCapture,
                 browsers_fn=None, alive_fn=process_alive, presets_path: Path = PRESETS_PATH):
        self.root = root
        self.s = settings
        self.presets = PresetStore(presets_path)
        self.fx_win: FxWindow | None = None
        self.save_enabled = save
        self.interactive = interactive
        self.devices_fn = devices_fn
        self.capture_factory = capture_factory
        self.browsers_fn = browsers_fn or (lambda: find_browsers(list_processes()))
        self.alive_fn = alive_fn
        self.capture = None
        self.live_ring: DriftRing | None = None
        self.live_browser: Browser | None = None
        self.browsers: list[Browser] = []
        self._live_watch = StallWatch(1.0)
        self.mixer = Mixer()
        self.mixer.voice_vol = settings.voice_vol
        self.mixer.mr_send_vol = settings.mr_send_vol
        self.mixer.hp_mr_vol = settings.hp_mr_vol
        self.mixer.monitor_vol = settings.monitor_vol
        self.mixer.set_fx(settings.fx)
        self._ended = False
        self.mixer.on_end = self._mark_ended
        self.audio = audio_factory(self.mixer)
        self.choice = DeviceChoice(None, None, None, None)
        self.audio_ok = False
        self.loaded: tuple[Path, str] | None = None
        self._load_q: queue.Queue = queue.Queue()
        self._loading = False
        self._save_job = None
        self._shown_errors = 0
        self._health_msg: str | None = None
        self._closed = False
        self._tick_errors = 0
        self.songs: dict[str, list[Path]] = {"mr": [], "cover": []}

        try:
            Path(self.s.mr_folder).mkdir(parents=True, exist_ok=True)
        except OSError:
            pass

        root.title("마크 노래방")
        if ICON_PATH.exists():
            try:
                root.iconbitmap(str(ICON_PATH))
            except tk.TclError:
                pass
        root.option_add("*Font", FONT)
        ttk.Style().configure(".", font=FONT)
        root.protocol("WM_DELETE_WINDOW", self.on_close)
        self._build()
        self._start_audio()
        self._refresh_lists()
        if not self.songs["mr"] and self.songs["cover"]:
            self.tabs.select(1)  # MR이 아직 없으면 커버곡부터 보여 준다
        self._refresh_browsers()
        self._refresh_svc()
        self._tick()

    # ---------- 화면 만들기 ----------
    def _build(self) -> None:
        r = self.root
        pad = dict(padx=6, pady=3)

        dev = ttk.Frame(r)
        dev.pack(fill="x", **pad)
        self.dev_labels = {}
        for key, title in (("mic", "마이크"), ("hp", "헤드폰"), ("send", "보내는 곳")):
            f = ttk.Frame(dev)
            f.pack(side="left", padx=(0, 12))
            dot = tk.Label(f, text="●", fg="gray")
            dot.pack(side="left")
            lab = ttk.Label(f, text=f"{title}: -")
            lab.pack(side="left")
            self.dev_labels[key] = (dot, lab, title)
        ttk.Button(dev, text="장치", command=self._device_dialog).pack(side="right")

        body = ttk.Frame(r)
        body.pack(fill="both", expand=True, **pad)

        left = ttk.Frame(body)
        left.pack(side="left", fill="both", expand=False)
        self.tabs = ttk.Notebook(left)
        self.tabs.pack(fill="both", expand=True)
        self.lists = {}
        for kind, title in (("mr", "MR"), ("cover", "커버곡")):
            f = ttk.Frame(self.tabs)
            lb = tk.Listbox(f, width=30, height=14, activestyle="dotbox", exportselection=False)
            sb = ttk.Scrollbar(f, orient="vertical", command=lb.yview)
            lb.configure(yscrollcommand=sb.set)
            lb.pack(side="left", fill="both", expand=True)
            sb.pack(side="right", fill="y")
            lb.bind("<Double-Button-1>", lambda e, k=kind: self._play_selected(k))
            self.tabs.add(f, text=title)
            self.lists[kind] = lb
        btns = ttk.Frame(left)
        btns.pack(fill="x", pady=(4, 0))
        ttk.Button(btns, text="폴더 열기", command=self._open_folder).pack(side="left")
        ttk.Button(btns, text="폴더 바꾸기", command=self._change_folder).pack(side="left", padx=4)
        ttk.Button(btns, text="새로고침", command=self._refresh_lists).pack(side="left")

        right = ttk.Frame(body)
        right.pack(side="left", fill="both", expand=True, padx=(10, 0))
        self.now_label = ttk.Label(right, text="지금: 없음", font=("맑은 고딕", 11, "bold"))
        self.now_label.pack(anchor="w")

        tr = ttk.Frame(right)
        tr.pack(fill="x", pady=4)
        ttk.Button(tr, text="▶", width=4, command=self._on_play).pack(side="left")
        ttk.Button(tr, text="❚❚", width=4, command=self.mixer.pause).pack(side="left", padx=2)
        ttk.Button(tr, text="■", width=4, command=self._on_stop).pack(side="left")
        self.time_label = ttk.Label(tr, text="00:00 / 00:00")
        self.time_label.pack(side="right")
        self.progress = tk.Canvas(right, height=14, bg="#e6e6e6", highlightthickness=0, cursor="hand2")
        self.progress.pack(fill="x")
        self.progress.bind("<Button-1>", self._on_seek)

        mic_row = ttk.Frame(right)
        mic_row.pack(anchor="w", pady=6)
        self.mic_btn = tk.Button(mic_row, text="마이크 켜짐", width=14, command=self._toggle_mic)
        self.mic_btn.pack(side="left")
        ttk.Button(mic_row, text="효과", width=8, command=self.open_fx).pack(side="left", padx=8)

        sliders = ttk.Frame(right)
        sliders.pack(fill="x")
        self.scales = {}
        specs = [
            ("voice_vol", "보내기 · 내 목소리 (%)", 0, 150, 0, 0),
            ("mr_send_vol", "보내기 · 곡 (%)", 0, 150, 0, 1),
            ("hp_mr_vol", "헤드폰 · 곡 (%)", 0, 150, 1, 0),
            ("monitor_vol", "헤드폰 · 내 목소리 듣기 (%)", 0, 100, 1, 1),
            ("reverb_mix", "리버브 양 (%)", 0, 100, 2, 0),
        ]
        for key, label, lo, hi, row, col in specs:
            sc = tk.Scale(sliders, from_=lo, to=hi, orient="horizontal", length=220, label=label,
                          command=lambda v, k=key: self._on_scale(k, v))
            value = self.s.fx["reverb"]["mix"] if key == "reverb_mix" else getattr(self.s, key)
            sc.set(round(value * 100))
            sc.grid(row=row, column=col, sticky="w", padx=(0, 10))
            self.scales[key] = sc
        comp_box = ttk.Frame(sliders)
        comp_box.grid(row=2, column=1, sticky="w")
        self.comp_scale = tk.Scale(comp_box, from_=-150, to=300, orient="horizontal", length=170,
                                   label="박자 보정 (ms)", command=self._on_comp)
        self.comp_scale.pack(side="left")
        ttk.Button(comp_box, text="자동", width=5, command=self._comp_auto).pack(side="left", anchor="s")
        ttk.Label(sliders, text="곡 = MR·커버곡·유튜브", foreground="#555").grid(row=3, column=0, columnspan=2,
                                                                          sticky="w")

        meters = ttk.Frame(right)
        meters.pack(fill="x", pady=(6, 0))
        ttk.Label(meters, text="마이크").grid(row=0, column=0, sticky="w")
        self.mic_meter = tk.Canvas(meters, width=240, height=12, bg="#222", highlightthickness=0)
        self.mic_meter.grid(row=0, column=1, padx=6, pady=2)
        ttk.Label(meters, text="보내는 소리").grid(row=1, column=0, sticky="w")
        self.send_meter = tk.Canvas(meters, width=240, height=12, bg="#222", highlightthickness=0)
        self.send_meter.grid(row=1, column=1, padx=6, pady=2)

        yt = ttk.LabelFrame(r, text="유튜브(브라우저) — TJ노래방 영상을 브라우저에서 틀고, 헤드폰으로 들으며 부르세요")
        yt.pack(fill="x", **pad)
        yt_row = ttk.Frame(yt)
        yt_row.pack(fill="x", padx=6, pady=4)
        ttk.Label(yt_row, text="브라우저").pack(side="left")
        self.browser_cb = ttk.Combobox(yt_row, width=14, state="readonly")
        self.browser_cb.pack(side="left", padx=4)
        ttk.Button(yt_row, text="다시 찾기", command=self._refresh_browsers).pack(side="left")
        self.live_btn = ttk.Button(yt_row, text="받기 시작", command=self._toggle_live)
        self.live_btn.pack(side="left", padx=4)
        ttk.Label(yt_row, text="브라우저 소리").pack(side="left", padx=(12, 4))
        self.live_meter = tk.Canvas(yt_row, width=200, height=12, bg="#222", highlightthickness=0)
        self.live_meter.pack(side="left")
        ttk.Label(yt, text="디스코드를 같은 브라우저(웹)로 쓰면 친구 목소리도 섞여요. "
                           "유튜브 광고·다른 탭 소리도 친구에게 들려요.",
                  foreground="#555").pack(anchor="w", padx=6, pady=(0, 4))

        svc = ttk.LabelFrame(r, text="보이스챗 (마크를 끈 상태에서 바꿔요)")
        svc.pack(fill="x", **pad)
        row = ttk.Frame(svc)
        row.pack(fill="x", padx=6, pady=4)
        self.svc_apply_btn = ttk.Button(row, text="노래방 설정으로 바꾸기", command=self._svc_apply)
        self.svc_apply_btn.pack(side="left")
        ttk.Button(row, text="원래대로", command=self._svc_restore).pack(side="left", padx=4)
        self.svc_label = ttk.Label(row, text="")
        self.svc_label.pack(side="left", padx=8)
        ttk.Label(svc, text="친구들과 보이스챗 그룹에 들어가면 거리와 상관없이 들려요. "
                            "헤드폰을 꼭 쓰세요 (스피커면 MR이 마이크로 다시 들어가요).",
                  foreground="#555").pack(anchor="w", padx=6, pady=(0, 4))

        self.status = ttk.Label(r, text="", foreground="#a33")
        self.status.pack(fill="x", padx=6, pady=(0, 6))

    # ---------- 장치 ----------
    def _start_audio(self, rescan: bool = True) -> None:
        self.audio.stop()
        self._health_msg = None
        try:
            devs = self.devices_fn(rescan=rescan)
        except Exception as exc:
            devs = []
            self._set_status(f"장치 목록을 읽지 못했어요: {exc}")
        self.devs = devs
        self.choice = pick_devices(devs, self.s.mic_hint, self.s.hp_hint)
        self.audio_ok = False
        try:
            self.audio.start(self.choice)
            self.audio_ok = True
        except AudioIOError as exc:
            self._set_status(str(exc))
            if self.interactive:
                messagebox.showerror("장치 오류", f"{exc}\n[장치] 버튼에서 다른 장치를 골라 보세요.")
        self._apply_comp()
        if self.mixer.live and self.live_ring is not None:
            # 오디오가 멈춘 동안에도 브라우저 소리는 계속 쌓이므로, 다시 시작할 때 밀린 소리를 버린다
            self.live_ring.reset()
        self._refresh_devices()
        self._refresh_svc()

    def _refresh_devices(self) -> None:
        def show(key, ok, text):
            dot, lab, title = self.dev_labels[key]
            dot.configure(fg="#2a2" if ok else "#c33")
            lab.configure(text=f"{title}: {text}")
        c = self.choice
        show("mic", self.audio_ok and c.mic is not None, c.mic.name if c.mic else "없음")
        show("hp", self.audio_ok and c.headphone is not None, c.headphone.name if c.headphone else "없음")
        if self.audio_ok and not self.audio.practice and c.cable_out is not None:
            show("send", True, c.cable_out.name)
        else:
            show("send", False, "가상 마이크 없음 — 연습 모드")

    def _device_dialog(self) -> None:
        # 새로 꽂은 장치도 보이도록 소리를 잠깐 멈추고 장치를 다시 찾는다
        self.audio.stop()
        try:
            devs = self.devices_fn(rescan=True)
        except Exception as exc:
            messagebox.showerror("장치 오류", f"장치 목록을 읽지 못했어요: {exc}")
            self._start_audio(rescan=False)
            return
        ins = [d.name for d in devs if d.inputs > 0 and "CABLE" not in d.name]
        outs = [d.name for d in devs if d.outputs > 0 and "CABLE" not in d.name]
        win = tk.Toplevel(self.root)
        win.title("장치 고르기")
        win.transient(self.root)
        ttk.Label(win, text="마이크").grid(row=0, column=0, sticky="w", padx=8, pady=6)
        mic_cb = ttk.Combobox(win, values=ins, width=44, state="readonly")
        mic_cb.grid(row=0, column=1, padx=8)
        ttk.Label(win, text="헤드폰").grid(row=1, column=0, sticky="w", padx=8, pady=6)
        hp_cb = ttk.Combobox(win, values=outs, width=44, state="readonly")
        hp_cb.grid(row=1, column=1, padx=8)
        if self.choice.mic and self.choice.mic.name in ins:
            mic_cb.set(self.choice.mic.name)
        if self.choice.headphone and self.choice.headphone.name in outs:
            hp_cb.set(self.choice.headphone.name)

        def ok():
            if mic_cb.get():
                self.s.mic_hint = mic_cb.get()
            if hp_cb.get():
                self.s.hp_hint = hp_cb.get()
            win.destroy()
            self._start_audio(rescan=False)
            self._schedule_save()

        def cancel():
            win.destroy()
            self._start_audio(rescan=False)

        win.protocol("WM_DELETE_WINDOW", cancel)
        buttons = ttk.Frame(win)
        buttons.grid(row=2, column=1, sticky="e", padx=8, pady=8)
        ttk.Button(buttons, text="취소", command=cancel).pack(side="right")
        ttk.Button(buttons, text="확인", command=ok).pack(side="right", padx=4)

    # ---------- 곡 목록 ----------
    def _folder(self, kind: str) -> Path:
        return Path(self.s.mr_folder if kind == "mr" else self.s.cover_folder)

    def _current_kind(self) -> str:
        return "mr" if self.tabs.index(self.tabs.select()) == 0 else "cover"

    def _refresh_lists(self) -> None:
        for kind, lb in self.lists.items():
            self.songs[kind] = list_songs(self._folder(kind))
            lb.delete(0, "end")
            for p in self.songs[kind]:
                lb.insert("end", p.stem)
            if not self.songs[kind]:
                lb.insert("end", "(곡 없음 — [폴더 열기]로 넣어 주세요)")

    def _open_folder(self) -> None:
        folder = self._folder(self._current_kind())
        try:
            folder.mkdir(parents=True, exist_ok=True)
            os.startfile(folder)
        except OSError as exc:
            self._set_status(f"폴더를 열 수 없어요: {exc}")

    def _change_folder(self) -> None:
        kind = self._current_kind()
        chosen = filedialog.askdirectory(initialdir=str(self._folder(kind)), title="곡 폴더 고르기")
        if not chosen:
            return
        if kind == "mr":
            self.s.mr_folder = chosen
        else:
            self.s.cover_folder = chosen
        self._refresh_lists()
        self._schedule_save()

    # ---------- 재생 ----------
    def _selected(self, kind: str) -> Path | None:
        sel = self.lists[kind].curselection()
        if not sel or sel[0] >= len(self.songs[kind]):
            return None
        return self.songs[kind][sel[0]]

    def _play_selected(self, kind: str) -> None:
        path = self._selected(kind)
        if path is None or self._loading:
            return
        self._loading = True
        self._set_status(f"불러오는 중: {path.stem}", error=False)
        threading.Thread(target=self._load_song, args=(path, kind), daemon=True).start()

    def _load_song(self, path: Path, kind: str) -> None:
        """로더 스레드: 곡을 읽고, 켜져 있으면 크기를 맞춰 큐에 넣는다 (path, kind, audio, 오류, 맞춘 dB)."""
        try:
            audio = load_audio(path)
            db = 0.0
            level = self.s.fx["level"]
            if level["on"]:
                gain, db = loudness_gain(audio, level["target_db"])
                if gain != 1.0:
                    audio = audio * np.float32(gain)
            self._load_q.put((path, kind, audio, None, db))
        except AudioLoadError as exc:
            self._load_q.put((path, kind, None, str(exc), 0.0))
        except Exception as exc:  # 예상 못 한 오류도 화면에 알린다
            self._load_q.put((path, kind, None, f"읽을 수 없는 파일: {path.name} ({exc})", 0.0))

    def _on_play(self) -> None:
        kind = self._current_kind()
        path = self._selected(kind)
        if path is not None and (self.loaded is None or self.loaded[0] != path):
            self._play_selected(kind)
        elif self.loaded is not None:
            self.mixer.play()

    def _on_stop(self) -> None:
        """■: 파일 재생도, 브라우저 받기도 멈춘다."""
        self.mixer.stop()
        self.stop_live()

    def _on_seek(self, event) -> None:
        width = max(self.progress.winfo_width(), 1)
        self.mixer.seek(max(0.0, min(1.0, event.x / width)) * self.mixer.length / SR)

    def _toggle_mic(self) -> None:
        self.mixer.mic_on = not self.mixer.mic_on

    def _mark_ended(self) -> None:  # 오디오 스레드
        self._ended = True

    # ---------- 슬라이더 ----------
    def _on_scale(self, key: str, value: str) -> None:
        v = float(value) / 100.0
        if key == "reverb_mix":  # 효과 창의 리버브 양과 같은 값
            if abs(v - self.s.fx["reverb"]["mix"]) < 0.005:
                return  # 지금 값을 보여 준 것뿐
            self.s.fx["reverb"]["mix"] = v
            self.on_fx_changed()
            if self.fx_win is not None:
                self.fx_win.refresh()
            return
        setattr(self.s, key, v)
        setattr(self.mixer, key, v)
        self._schedule_save()

    # ---------- 효과 ----------
    def on_fx_changed(self) -> None:
        """효과 값(self.s.fx)이 바뀌었다: 엔진에 넘기고, 저장을 예약하고, 메인 '리버브 양'을 맞춘다."""
        self.mixer.set_fx(self.s.fx)
        self._schedule_save()
        want = round(self.s.fx["reverb"]["mix"] * 100)
        if round(float(self.scales["reverb_mix"].get())) != want:
            self.scales["reverb_mix"].set(want)

    def open_fx(self) -> FxWindow:
        """효과 창을 연다. 이미 열려 있으면 그 창을 앞으로 가져온다."""
        win = self.fx_win
        if win is not None and win.winfo_exists():
            if self.interactive:
                win.deiconify()
                win.lift()
                win.focus_set()
            return win
        self.fx_win = FxWindow(self.root, self)
        return self.fx_win

    # 박자 보정: 파일 재생과 브라우저 받기는 따로 저장한다(받는 길의 지연이 달라서)
    def _comp_key(self) -> str:
        return "live_comp_ms" if self.mixer.live else "comp_ms"

    def _auto_comp(self) -> float:
        latency = float(getattr(self.audio, "latency_ms", 0.0))
        return auto_live_comp_ms(latency) if self.mixer.live else latency

    def _apply_comp(self) -> None:
        value = getattr(self.s, self._comp_key())
        auto = value is None
        v = self._auto_comp() if auto else float(value)
        self.mixer.comp_ms = v
        self.comp_scale.set(round(v))
        self.comp_scale.configure(label="박자 보정 (ms, 자동)" if auto else "박자 보정 (ms)")

    def _on_comp(self, value: str) -> None:
        v = float(value)
        key = self._comp_key()
        if getattr(self.s, key) is None and abs(v - round(self._auto_comp())) < 0.5:
            return  # 자동값을 화면에 보여 준 것뿐
        setattr(self.s, key, v)
        self.mixer.comp_ms = v
        self.comp_scale.configure(label="박자 보정 (ms)")
        self._schedule_save()

    def _comp_auto(self) -> None:
        setattr(self.s, self._comp_key(), None)
        self._apply_comp()
        self._schedule_save()

    # ---------- 유튜브(브라우저) 소리 받기 ----------
    def _refresh_browsers(self) -> None:
        previous = self.browser_cb.get()
        try:
            self.browsers = list(self.browsers_fn())
        except Exception as exc:
            self.browsers = []
            self._set_status(f"브라우저 목록을 읽지 못했어요: {exc}")
        labels = [b.label for b in self.browsers]
        self.browser_cb.configure(values=labels)
        if not labels:
            self.browser_cb.set("")
            return
        if previous in labels:
            self.browser_cb.set(previous)
        else:
            idx = next((i for i, b in enumerate(self.browsers) if b.exe == self.s.browser), 0)
            self.browser_cb.current(idx)

    def _selected_browser(self) -> Browser | None:
        self._refresh_browsers()  # 브라우저를 껐다 켰으면 번호가 바뀌므로 매번 새로 찾는다
        label = self.browser_cb.get()
        return next((b for b in self.browsers if b.label == label), None)

    def _toggle_live(self) -> None:
        if self.capture is not None:
            self.stop_live()
        else:
            self.start_live()

    def start_live(self) -> None:
        if self.capture is not None:
            return
        browser = self._selected_browser()
        if browser is None:
            self._set_status(MSG_NO_BROWSER)
            return
        ring = DriftRing(target=LIVE_RING_TARGET)
        capture = self.capture_factory(ring.write)
        try:
            capture.start(browser.pid)
        except AppCaptureError as exc:
            self._set_status(str(exc))
            return
        self.mixer.start_live(ring)
        self.capture = capture
        self.live_ring = ring
        self.live_browser = browser
        self.loaded = None
        self._live_watch.reset()
        self.s.browser = browser.exe
        self._apply_comp()
        self.now_label.configure(text=f"지금: 유튜브({browser.label})에서 받는 중")
        self.live_btn.configure(text="그만 받기")
        self._set_status(f"{browser.label} 소리를 받고 있어요", error=False)
        self._schedule_save()

    def stop_live(self, reason: str | None = None) -> None:
        if self.capture is None and not self.mixer.live:
            return
        if self.capture is not None:
            try:
                self.capture.stop()
            except Exception:
                pass
        self.capture = None
        self.live_ring = None
        self.live_browser = None
        self.mixer.stop_live()
        self._apply_comp()
        self.now_label.configure(text="지금: 없음")
        self.live_btn.configure(text="받기 시작")
        if reason:
            self._set_status(reason)

    def _check_live(self) -> None:
        cap, browser = self.capture, self.live_browser
        if cap is None:
            return
        if cap.error:
            self.stop_live(cap.error)
        elif (browser is not None and not self.alive_fn(browser.pid)) or \
                self._live_watch.check(cap.frames, time.monotonic()):
            self.stop_live(MSG_LIVE_LOST)

    def _schedule_save(self) -> None:
        if not self.save_enabled:
            return
        if self._save_job is not None:
            self.root.after_cancel(self._save_job)
        self._save_job = self.root.after(500, self._save_now)

    def _save_now(self) -> None:
        self._save_job = None
        if self.save_enabled:
            try:
                save_settings(SETTINGS_PATH, self.s)
            except OSError as exc:
                self._set_status(f"설정을 저장하지 못했어요: {exc}")

    # ---------- 보이스챗 설정 ----------
    def _refresh_svc(self) -> None:
        st = svc_config.read_state(svc_config.SVC_PATH, BACKUP_PATH)
        parts = ["노래방 설정 켜짐" if st.karaoke else "노래방 설정 꺼짐"]
        if st.muted:
            parts.append("게임에서 음소거를 풀어 주세요")
        if self.choice.cable_rec_name is None:
            parts.append("VB-Cable 설치·재부팅 뒤 쓸 수 있어요")
            self.svc_apply_btn.state(["disabled"])
        else:
            self.svc_apply_btn.state(["!disabled"])
        self.svc_label.configure(text=" · ".join(parts))

    def _svc_apply(self) -> None:
        if self.choice.cable_rec_name is None:
            return
        self._set_status("마크가 켜져 있는지 확인하는 중…", error=False)
        self.root.update_idletasks()
        result = svc_config.apply_karaoke(svc_config.SVC_PATH, BACKUP_PATH, self.choice.cable_rec_name,
                                          svc_config.minecraft_running)
        self._show_svc_result(result, GAME_APPLY_STEPS)

    def _svc_restore(self) -> None:
        self._set_status("마크가 켜져 있는지 확인하는 중…", error=False)
        self.root.update_idletasks()
        result = svc_config.restore(svc_config.SVC_PATH, BACKUP_PATH, svc_config.minecraft_running)
        self._show_svc_result(result, GAME_RESTORE_STEPS)

    def _show_svc_result(self, result: str, game_steps: str) -> None:
        self._refresh_svc()
        if result == "game-running":
            msg = "마크가 켜져 있어서 설정 파일을 바꾸지 않았어요.\n마크를 끈 뒤 다시 누르거나,\n\n" + game_steps
        elif result == "no-backup" and svc_config.read_state(svc_config.SVC_PATH, BACKUP_PATH).karaoke:
            msg = "되돌릴 원래 값이 없어요 (게임 안에서 바꾼 것 같아요).\n\n" + game_steps
        else:
            msg = SVC_MESSAGES.get(result, result)
        self._set_status(msg.splitlines()[0], error=result not in ("applied", "restored", "already"))
        if self.interactive:
            messagebox.showinfo("보이스챗 설정", msg)

    # ---------- 주기적 갱신 ----------
    def _set_status(self, text: str, error: bool = True) -> None:
        self.status.configure(text=text, foreground="#a33" if error else "#264")

    def _draw_meter(self, canvas: tk.Canvas, db: float, red: bool) -> None:
        canvas.delete("all")
        w = int(canvas["width"])
        frac = max(0.0, min(1.0, (db + 60.0) / 60.0))
        color = "#d33" if red else ("#dd3" if db > -12 else "#3c3")
        canvas.create_rectangle(0, 0, int(w * frac), 12, fill=color, width=0)

    def _tick(self) -> None:
        """50 ms마다 화면을 갱신한다. 한 번 오류가 나도 다음 갱신은 꼭 예약한다."""
        if self._closed:
            return
        try:
            self._tick_body()
        except Exception:
            self._tick_errors += 1
            if self._tick_errors <= 3:
                _log_error(traceback.format_exc())
            self._set_status(f"화면 갱신 중 오류가 났어요 ({ERROR_LOG.name}에 적었어요)")
        finally:
            if not self._closed:
                self.root.after(50, self._tick)

    def _tick_body(self) -> None:
        try:
            while True:
                path, kind, audio, err, level_db = self._load_q.get_nowait()
                self._loading = False
                if err:
                    self._set_status(err)
                else:
                    self.stop_live()  # 파일을 틀면 브라우저 받기는 멈춘다
                    self.mixer.load(audio, kind)
                    self.mixer.play()
                    self.loaded = (path, kind)
                    label = "MR" if kind == "mr" else "커버곡"
                    text = f"지금: {path.stem} ({label})"
                    if abs(level_db) >= 0.05:
                        text += f" · 크기 {level_db:+.1f} dB 맞춤"
                    self.now_label.configure(text=text)
                    self._set_status("", error=False)
        except queue.Empty:
            pass
        if self._ended:
            self._ended = False
            self._set_status("곡이 끝났어요", error=False)

        m = self.mixer
        self.mic_btn.configure(text="마이크 켜짐" if m.mic_on else "마이크 꺼짐",
                               bg="#cfe8cf" if m.mic_on else "#f1d0d0")
        self.time_label.configure(text=f"{_fmt_time(m.position)} / {_fmt_time(m.length)}")
        self.progress.delete("all")
        w = max(self.progress.winfo_width(), 1)
        if m.length:
            self.progress.create_rectangle(0, 0, int(w * m.position / m.length), 14, fill="#4a7", width=0)
        self._draw_meter(self.mic_meter, m.mic_db, m.mic_db > -1.0)
        self._draw_meter(self.send_meter, m.send_db, m.clipping)
        self._draw_meter(self.live_meter, m.live_db if m.live else -120.0, False)
        if self.fx_win is not None and self.fx_win.winfo_exists():
            self.fx_win.update_meters()
        self._check_live()
        errors = getattr(self.audio, "errors", [])
        if len(errors) > self._shown_errors:
            self._shown_errors = len(errors)
            self._set_status(errors[-1])
        self._check_health()

    def _check_health(self) -> None:
        """장치가 뽑히는 등으로 소리 콜백이 멈추면 점을 빨갛게 하고 안내한다."""
        msg = self.audio.check(time.monotonic()) if hasattr(self.audio, "check") else None
        if msg == self._health_msg:
            return
        self._health_msg = msg
        if msg is None:
            self._refresh_devices()
            self._set_status("", error=False)
            return
        keys = ("send",) if msg == MSG_CABLE_LOST else ("mic", "hp", "send")
        for key in keys:
            self.dev_labels[key][0].configure(fg="#c33")
        self._set_status(msg)

    # ---------- 닫기 ----------
    def close_now(self) -> None:
        self._closed = True
        if self.capture is not None:
            try:
                self.capture.stop()
            except Exception:
                pass
            self.capture = None
        self.audio.stop()
        self.root.destroy()

    def on_close(self) -> None:
        todo = "none"
        if self.interactive:
            todo = svc_config.close_reminder(svc_config.read_state(svc_config.SVC_PATH, BACKUP_PATH))
        if todo == "restore":
            answer = messagebox.askyesnocancel(
                "노래방 설정이 켜져 있어요",
                "보이스챗을 원래대로 돌릴까요?\n(아니오: 노래방 설정 그대로 두고 닫기)")
            if answer is None:
                return
            if answer:
                result = svc_config.restore(svc_config.SVC_PATH, BACKUP_PATH, svc_config.minecraft_running)
                if result == "game-running":
                    messagebox.showinfo("보이스챗 설정",
                                        "마크가 켜져 있어서 파일은 그대로예요.\n"
                                        "다음에 이 창을 열어 [원래대로]를 누르거나,\n\n" + GAME_RESTORE_STEPS)
        elif todo == "steps":
            messagebox.showinfo("보이스챗이 아직 가상 마이크를 쓰고 있어요",
                                "게임 안에서 보이스챗 마이크를 원래대로 돌려 주세요.\n\n" + GAME_RESTORE_STEPS)
        if self._save_job is not None:
            self.root.after_cancel(self._save_job)
            self._save_now()
        self.close_now()

    def screenshot_and_close(self, out: Path) -> None:
        from PIL import ImageGrab
        self.root.lift()
        self.root.update()
        x, y = self.root.winfo_rootx(), self.root.winfo_rooty()
        w, h = self.root.winfo_width(), self.root.winfo_height()
        ImageGrab.grab(bbox=(x, y, x + w, y + h)).save(out)
        self.close_now()


def _dpi_aware() -> None:
    try:
        import ctypes
        ctypes.windll.shcore.SetProcessDpiAwareness(1)
    except Exception:
        pass
    try:
        # 작업 표시줄에서 파이썬이 아니라 '마크 노래방' 앱(창 아이콘)으로 보이게 한다
        import ctypes
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(APP_ID)
    except Exception:
        pass


def _log_error(text: str) -> None:
    try:
        with open(ERROR_LOG, "a", encoding="utf-8") as f:
            f.write(text + "\n")
    except OSError:
        pass


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(description="마크 노래방")
    parser.add_argument("--smoke", action="store_true")
    parser.add_argument("--screenshot")
    args = parser.parse_args(argv)
    _dpi_aware()
    root = tk.Tk()

    def report(exc_type, exc, tb):
        text = "".join(traceback.format_exception(exc_type, exc, tb))
        _log_error(text)
        if args.smoke:
            raise exc
        messagebox.showerror("오류", f"오류가 났어요: {exc}\n자세한 내용은 {ERROR_LOG.name}에 적었어요.")

    root.report_callback_exception = report
    settings = load_settings(SETTINGS_PATH)
    if args.smoke:
        app = KaraokeApp(root, settings, FakeAudioIO, lambda rescan=False: [], save=False, interactive=False)
        root.after(300, app.close_now)
    elif args.screenshot:
        app = KaraokeApp(root, settings, AudioIO, wasapi_devices, save=False, interactive=False)
        root.attributes("-topmost", True)
        root.after(1500, lambda: app.screenshot_and_close(Path(args.screenshot)))
    else:
        KaraokeApp(root, settings, AudioIO, wasapi_devices)
    root.mainloop()
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
