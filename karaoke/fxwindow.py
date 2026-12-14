"""효과 창: 목소리 | 반주 | 마스터 탭, EQ 곡선, 미터, 프리셋 줄.

값은 app.s.fx(설정의 효과 값)를 직접 고치고, 바꿀 때마다 app.on_fx_changed()로 엔진에 넘기고 저장을 예약한다.
창을 닫아도 값은 그대로 남는다.
"""

from __future__ import annotations

import math
import tkinter as tk
from tkinter import messagebox, simpledialog, ttk

import numpy as np
from scipy import signal

from .dsp import SR
from .fx import eq_sos
from .fxparams import BUILTIN_PRESETS, FX_RANGES, VOICE_PRESET_KEYS, apply_preset

GATE_WARNING = "게이트를 끄면 말 안 할 때도 잡음이 친구에게 가요"
BAND_TITLES = ("① 로우셸프", "② 피킹", "③ 피킹", "④ 하이셸프")
HINT = "#555"

# 컨트롤 표: 묶음 → [(경로, 라벨, 간격, 단위)]. 최소·최대는 FX_RANGES 에서 가져온다.
# 단위가 "%"면 화면 숫자 = 저장값 × 100.
CONTROLS: dict[str, list[tuple]] = {
    "gain": [(("input_gain_db",), "입력 게인", 0.5, "dB")],
    "gate": [(("gate", "threshold_db"), "문턱", 1, "dB"),
             (("gate", "depth_db"), "닫힘 깊이", 1, "dB"),
             (("gate", "attack_ms"), "어택", 0.1, "ms"),
             (("gate", "hold_ms"), "유지", 10, "ms"),
             (("gate", "release_ms"), "릴리즈", 10, "ms")],
    "comp": [(("comp", "threshold_db"), "문턱", 1, "dB"),
             (("comp", "ratio"), "비율", 0.1, ": 1"),
             (("comp", "attack_ms"), "어택", 0.1, "ms"),
             (("comp", "release_ms"), "릴리즈", 10, "ms"),
             (("comp", "knee_db"), "니", 0.5, "dB"),
             (("comp", "makeup_db"), "메이크업", 0.5, "dB")],
    "delay": [(("delay", "time_ms"), "시간", 10, "ms"),
              (("delay", "feedback"), "피드백", 1, "%"),
              (("delay", "mix"), "양", 1, "%")],
    "reverb": [(("reverb", "mix"), "양", 1, "%"),
               (("reverb", "size"), "방 크기", 1, "%"),
               (("reverb", "damping"), "감쇠(어둡게)", 1, "%"),
               (("reverb", "predelay_ms"), "시작 지연", 1, "ms")],
    "level": [(("level", "target_db"), "목표 크기", 0.5, "dB")],
    "voice_space": [(("voice_space", "freq"), "가운데", 10, "Hz"),
                    (("voice_space", "cut_db"), "깎는 양", 0.5, "dB"),
                    (("voice_space", "q"), "폭(Q)", 0.1, "")],
    "duck": [(("duck", "amount_db"), "낮추는 양", 0.5, "dB"),
             (("duck", "threshold_db"), "문턱", 1, "dB"),
             (("duck", "attack_ms"), "어택", 1, "ms"),
             (("duck", "release_ms"), "릴리즈", 10, "ms")],
    "limiter": [(("limiter", "ceiling_db"), "천장", 0.5, "dB"),
                (("limiter", "release_ms"), "릴리즈", 10, "ms")],
    # EQ 표의 칸: 밴드마다 주파수·게인·Q(피킹만)
    "eq_freq": [(("hpf", "freq"), "", 1, "Hz")] + [(("eq", "bands", i, "freq"), "", 1, "Hz") for i in range(4)],
    "eq_gain": [(("eq", "bands", i, "gain_db"), "", 0.5, "dB") for i in range(4)],
    "eq_q": [(("eq", "bands", i, "q"), "", 0.1, "") for i in (1, 2)],
}


def _range(path: tuple) -> tuple[float, float]:
    r = FX_RANGES
    for key in path[:-1]:
        if not isinstance(key, int):
            r = r[key]
    return r[path[-1]]


def _get(fx: dict, path: tuple):
    d = fx
    for key in path:
        d = d[key]
    return d


def _set(fx: dict, path: tuple, value) -> None:
    d = fx
    for key in path[:-1]:
        d = d[key]
    d[path[-1]] = value


class _Control:
    """슬라이더 + 숫자 칸(Enter로 적용) + 단위. 숫자 칸은 늘 지금 값을 보여 준다."""

    def __init__(self, win: "FxWindow", parent, row: int, col: int, path: tuple, label: str,
                 step: float, unit: str, length: int = 150):
        self.win, self.path, self.step = win, path, float(step)
        self.k = 100.0 if unit == "%" else 1.0
        self.decimals = 0 if step >= 1 else (1 if step >= 0.1 else 2)
        lo, hi = _range(path)
        if label:
            ttk.Label(parent, text=label).grid(row=row, column=col, sticky="w", padx=(0, 4))
            col += 1
        self.scale = tk.Scale(parent, from_=lo * self.k, to=hi * self.k, resolution=step, orient="horizontal",
                              length=length, showvalue=False, command=self._on_scale)
        self.scale.grid(row=row, column=col, sticky="we")
        self.entry = ttk.Entry(parent, width=7, justify="right")
        self.entry.grid(row=row, column=col + 1, padx=(4, 2))
        self.entry.bind("<Return>", self.apply_entry)
        self.entry.bind("<KP_Enter>", self.apply_entry)
        self.entry.bind("<FocusOut>", lambda e: self.show())
        ttk.Label(parent, text=unit).grid(row=row, column=col + 2, sticky="w")
        self.show()

    def value(self) -> float:
        return float(_get(self.win.app.s.fx, self.path))

    def show(self) -> None:
        v = self.value() * self.k
        self.scale.set(v)
        self.entry.delete(0, "end")
        self.entry.insert(0, f"{v:.{self.decimals}f}")

    def _on_scale(self, text: str) -> None:
        v = float(text) / self.k
        if abs(v - self.value()) <= self.step / self.k / 2 + 1e-9:
            return  # 지금 값을 보여 준 것뿐(간격에 맞춰 반올림된 값 포함)
        self.win.set_value(self.path, v)

    def apply_entry(self, _event=None) -> None:
        """숫자 칸의 글을 값으로 적용한다(Enter). 숫자가 아니면 지금 값으로 되돌린다."""
        text = self.entry.get().strip().replace("−", "-").replace(",", ".").rstrip("%").strip()
        try:
            v = float(text) / self.k
        except ValueError:
            self.show()
            return
        if not math.isfinite(v):
            self.show()
            return
        self.win.set_value(self.path, v)


class FxWindow(tk.Toplevel):
    def __init__(self, parent: tk.Misc, app):
        super().__init__(parent)
        self.app = app
        self.title("효과")
        if not app.interactive:
            self.withdraw()  # 시험·캡처용: 화면에 띄우지 않는다
        self.protocol("WM_DELETE_WINDOW", self.close)
        self.controls: dict[tuple, _Control] = {}
        self.checks: dict[tuple, tk.BooleanVar] = {}
        self._freqs = np.geomspace(20.0, 20000.0, 200)

        self.tabs = tabs = ttk.Notebook(self)
        tabs.pack(fill="both", expand=True, padx=6, pady=6)
        voice, music, master = ttk.Frame(tabs, padding=6), ttk.Frame(tabs, padding=6), ttk.Frame(tabs, padding=6)
        tabs.add(voice, text="목소리")
        tabs.add(music, text="반주")
        tabs.add(master, text="마스터")
        self._build_voice(voice)
        self._build_music(music)
        self._build_master(master)
        self.refresh()

    # ---------- 만들기 ----------
    def _group(self, parent, title: str, on_path: tuple | None = None) -> ttk.LabelFrame:
        if on_path is None:
            return ttk.LabelFrame(parent, text=title, padding=6)
        var = tk.BooleanVar(value=bool(_get(self.app.s.fx, on_path)))
        chk = ttk.Checkbutton(parent, text=title, variable=var,
                              command=lambda p=on_path, v=var: self.set_value(p, v.get()))
        self.checks[on_path] = var
        return ttk.LabelFrame(parent, labelwidget=chk, padding=6)

    def _rows(self, frame, group: str, start: int = 0) -> int:
        for i, (path, label, step, unit) in enumerate(CONTROLS[group]):
            self.controls[path] = _Control(self, frame, start + i, 0, path, label, step, unit)
        frame.columnconfigure(1, weight=1)  # 남는 폭은 슬라이더가 받는다(묶음마다 줄이 맞게)
        return start + len(CONTROLS[group])

    def _check(self, parent, text: str, path: tuple) -> ttk.Checkbutton:
        var = tk.BooleanVar(value=bool(_get(self.app.s.fx, path)))
        self.checks[path] = var
        return ttk.Checkbutton(parent, text=text, variable=var, command=lambda: self.set_value(path, var.get()))

    def _meter(self, frame, row: int, title: str) -> tuple[tk.Canvas, ttk.Label]:
        ttk.Label(frame, text=title).grid(row=row, column=0, sticky="w", pady=(4, 0))
        canvas = tk.Canvas(frame, width=150, height=10, bg="#222", highlightthickness=0)
        canvas.grid(row=row, column=1, sticky="w", pady=(4, 0))
        label = ttk.Label(frame, text="0.0 dB")
        label.grid(row=row, column=2, columnspan=2, sticky="w", pady=(4, 0))
        return canvas, label

    def _build_voice(self, tab) -> None:
        # 프리셋 줄: 목소리 소리 다섯 칸(저음 컷·EQ·컴프·딜레이·리버브)만 바꾼다
        bar = ttk.Frame(tab)
        bar.grid(row=0, column=0, columnspan=2, sticky="we", pady=(0, 6))
        ttk.Label(bar, text="프리셋").pack(side="left")
        self.preset_cb = ttk.Combobox(bar, width=16, state="readonly")
        self.preset_cb.pack(side="left", padx=4)
        ttk.Button(bar, text="불러오기", command=lambda: self.load_preset(self.preset_cb.get())).pack(side="left")
        ttk.Button(bar, text="지금 값 저장…", command=self._save_preset).pack(side="left", padx=4)
        ttk.Button(bar, text="지우기", command=self._delete_preset).pack(side="left")
        ttk.Label(bar, text="저음 컷·EQ·컴프·딜레이·리버브만 바꿔요", foreground=HINT).pack(side="left", padx=8)
        self._refresh_presets()

        left = ttk.Frame(tab)
        left.grid(row=1, column=0, sticky="nwe", padx=(0, 6))
        gain = self._group(left, "입력 게인")
        gain.pack(fill="x")
        self._rows(gain, "gain")
        ttk.Label(gain, text="마이크 소리를 키우거나 줄여요", foreground=HINT).grid(row=1, column=0, columnspan=4,
                                                                         sticky="w")
        gate = self._group(left, "게이트", ("gate", "on"))
        gate.pack(fill="x", pady=(6, 0))
        row = self._rows(gate, "gate")
        self.gate_dot = tk.Label(gate, text="● 닫힘", fg="gray")
        self.gate_dot.grid(row=row, column=0, columnspan=2, sticky="w", pady=(4, 0))
        ttk.Label(gate, text="문턱은 게인 전 마이크 크기 기준", foreground=HINT).grid(row=row + 1, column=0,
                                                                            columnspan=4, sticky="w")
        self.gate_warning = ttk.Label(gate, text="", foreground="#a33")
        self.gate_warning.grid(row=row + 2, column=0, columnspan=4, sticky="w")

        comp = self._group(tab, "컴프레서", ("comp", "on"))
        comp.grid(row=1, column=1, sticky="nwe")
        row = self._rows(comp, "comp")
        self.comp_meter = self._meter(comp, row, "줄인 양")

        eq = self._group(tab, "EQ")
        eq.grid(row=2, column=0, columnspan=2, sticky="we", pady=(6, 0))
        self.eq_canvas = tk.Canvas(eq, width=640, height=120, bg="#fbfbfb", highlightthickness=1,
                                   highlightbackground="#ccc")
        self.eq_canvas.grid(row=0, column=0, columnspan=10, pady=(0, 4))
        for col, title in ((1, "주파수"), (4, "게인"), (7, "Q")):
            ttk.Label(eq, text=title, foreground=HINT).grid(row=1, column=col)
        self._check(eq, "저음 컷", ("hpf", "on")).grid(row=2, column=0, sticky="w")
        freq_specs = CONTROLS["eq_freq"]
        path, _, step, unit = freq_specs[0]
        self.controls[path] = _Control(self, eq, 2, 1, path, "", step, unit, length=130)
        for i in range(4):
            r = 3 + i
            self._check(eq, BAND_TITLES[i], ("eq", "bands", i, "on")).grid(row=r, column=0, sticky="w")
            path, _, step, unit = freq_specs[1 + i]
            self.controls[path] = _Control(self, eq, r, 1, path, "", step, unit, length=130)
            path, _, step, unit = CONTROLS["eq_gain"][i]
            self.controls[path] = _Control(self, eq, r, 4, path, "", step, unit, length=120)
        for j, i in enumerate((1, 2)):
            path, _, step, unit = CONTROLS["eq_q"][j]
            self.controls[path] = _Control(self, eq, 4 + j, 7, path, "", step, unit, length=100)

        delay = self._group(tab, "딜레이(메아리)", ("delay", "on"))
        delay.grid(row=3, column=0, sticky="nwe", pady=(6, 0), padx=(0, 6))
        self._rows(delay, "delay")
        reverb = self._group(tab, "리버브(울림)", ("reverb", "on"))
        reverb.grid(row=3, column=1, sticky="nwe", pady=(6, 0))
        self._rows(reverb, "reverb")

    def _build_music(self, tab) -> None:
        level = self._group(tab, "곡 크기 자동 맞추기", ("level", "on"))
        level.pack(fill="x")
        row = self._rows(level, "level")
        ttk.Label(level, text="MR·커버곡 파일을 틀 때 맞춰요(다음 곡부터). 유튜브는 맞추지 않아요.",
                  foreground=HINT).grid(row=row, column=0, columnspan=4, sticky="w")
        space = self._group(tab, "목소리 자리 EQ", ("voice_space", "on"))
        space.pack(fill="x", pady=(6, 0))
        row = self._rows(space, "voice_space")
        ttk.Label(space, text="반주에서 목소리 자리를 살짝 비워요. MR 파일·유튜브에만 걸려요(커버곡엔 안 걸려요).",
                  foreground=HINT).grid(row=row, column=0, columnspan=4, sticky="w")
        duck = self._group(tab, "덕킹(비켜 주기)", ("duck", "on"))
        duck.pack(fill="x", pady=(6, 0))
        row = self._rows(duck, "duck")
        self.duck_meter = self._meter(duck, row, "낮춘 양")
        ttk.Label(duck, text="내가 부를 때 친구에게 가는 반주를 자동으로 낮춰요.",
                  foreground=HINT).grid(row=row + 1, column=0, columnspan=4, sticky="w")
        ttk.Label(tab, text="반주 EQ와 덕킹은 친구에게 가는 소리에만 걸려요. 헤드폰 반주는 그대로예요.",
                  foreground=HINT).pack(anchor="w", pady=(8, 0))

    def _build_master(self, tab) -> None:
        lim = self._group(tab, "리미터 (친구에게 가는 소리)")
        lim.pack(fill="x")
        row = self._rows(lim, "limiter")
        self.limiter_meter = self._meter(lim, row, "줄인 양")
        ttk.Label(lim, text="천장을 넘는 큰 소리를 부드럽게 눌러 찌그러짐을 막아요.",
                  foreground=HINT).grid(row=row + 1, column=0, columnspan=4, sticky="w")

    # ---------- 값 ----------
    def set_value(self, path: tuple, value) -> None:
        """값을 바꾸고 화면 컨트롤을 맞춘 뒤 엔진에 넘긴다(범위 밖은 자른다)."""
        if path[-1] == "on":
            value = bool(value)
        else:
            lo, hi = _range(path)
            value = float(min(max(float(value), lo), hi))
        _set(self.app.s.fx, path, value)
        if path in self.controls:
            self.controls[path].show()
        if path in self.checks and self.checks[path].get() != value:
            self.checks[path].set(value)
        self._changed(path)

    def load_preset(self, name: str) -> None:
        """목소리 소리 다섯 칸만 프리셋 값으로 바꾼다. 마이크 맞춤·반주·마스터는 그대로."""
        if name not in self.app.presets.names():
            return
        fx = self.app.s.fx
        new = apply_preset(fx, self.app.presets.get(name))
        for key in VOICE_PRESET_KEYS:
            fx[key] = new[key]
        self.refresh()
        self.app.on_fx_changed()

    def refresh(self) -> None:
        """모든 컨트롤을 app.s.fx 값에 맞춘다."""
        for ctl in self.controls.values():
            ctl.show()
        for path, var in self.checks.items():
            var.set(bool(_get(self.app.s.fx, path)))
        self._update_gate_warning()
        self._draw_eq()

    def _changed(self, path: tuple) -> None:
        if path[0] == "gate":
            self._update_gate_warning()
        if path[0] in ("eq", "hpf"):
            self._draw_eq()
        self.app.on_fx_changed()

    def _update_gate_warning(self) -> None:
        self.gate_warning.configure(text="" if self.app.s.fx["gate"]["on"] else GATE_WARNING)

    # ---------- EQ 곡선 ----------
    def _draw_eq(self) -> None:
        c = self.eq_canvas
        c.delete("all")
        w, h = int(c["width"]), int(c["height"])
        lo, hi = math.log10(20.0), math.log10(20000.0)

        def fx_x(f: float) -> float:
            return (math.log10(f) - lo) / (hi - lo) * (w - 1)

        def db_y(db):
            return h / 2 - np.clip(db, -15.0, 15.0) / 15.0 * (h / 2 - 6)

        for f, text in ((100, "100"), (1000, "1k"), (10000, "10k")):
            x = fx_x(f)
            c.create_line(x, 0, x, h, fill="#e2e2e2")
            c.create_text(x + 3, h - 2, text=text, anchor="sw", fill="#999", font=("맑은 고딕", 8))
        for db in (-12, -6, 6, 12):
            c.create_line(0, db_y(db), w, db_y(db), fill="#f0f0f0")
        c.create_line(0, h / 2, w, h / 2, fill="#bbb")
        c.create_text(w - 3, 2, text="+15 dB", anchor="ne", fill="#999", font=("맑은 고딕", 8))
        c.create_text(w - 3, h - 2, text="-15 dB", anchor="se", fill="#999", font=("맑은 고딕", 8))
        _, resp = signal.sosfreqz(eq_sos(self.app.s.fx), worN=self._freqs, fs=SR)
        db = 20.0 * np.log10(np.maximum(np.abs(resp), 1e-9))
        xs = (np.log10(self._freqs) - lo) / (hi - lo) * (w - 1)
        c.create_line(*np.column_stack([xs, db_y(db)]).ravel().tolist(), fill="#2a7f62", width=2, smooth=True)

    # ---------- 미터 ----------
    def update_meters(self) -> None:
        m = self.app.mixer
        self.gate_dot.configure(text="● 열림" if m.gate_open else "● 닫힘", fg="#2a2" if m.gate_open else "gray")
        for (canvas, label), gr, full in ((self.comp_meter, m.comp_gr_db, 20.0),
                                          (self.duck_meter, m.duck_gr_db, 24.0),
                                          (self.limiter_meter, m.limiter_gr_db, 12.0)):
            canvas.delete("all")
            frac = max(0.0, min(1.0, gr / full))
            canvas.create_rectangle(0, 0, int(int(canvas["width"]) * frac), 10, fill="#e0a030", width=0)
            label.configure(text=f"-{gr:.1f} dB" if gr >= 0.05 else "0.0 dB")

    # ---------- 프리셋 ----------
    def _refresh_presets(self, select: str | None = None) -> None:
        names = self.app.presets.names()
        self.preset_cb.configure(values=names)
        current = select or self.preset_cb.get()
        self.preset_cb.set(current if current in names else names[0])

    def _save_preset(self) -> None:
        name = simpledialog.askstring("프리셋 저장", "프리셋 이름 (목소리 소리 다섯 칸만 저장해요):", parent=self)
        if name is None or not name.strip():
            return
        name = name.strip()
        if name in self.app.presets.names() and name not in BUILTIN_PRESETS:
            if not messagebox.askyesno("프리셋 저장", f"'{name}'이(가) 이미 있어요. 덮어쓸까요?", parent=self):
                return
        try:
            self.app.presets.save(name, self.app.s.fx)
        except ValueError as exc:
            messagebox.showwarning("프리셋 저장", str(exc), parent=self)
            return
        except OSError as exc:
            messagebox.showerror("프리셋 저장", f"저장하지 못했어요: {exc}", parent=self)
            return
        self._refresh_presets(select=name)

    def _delete_preset(self) -> None:
        name = self.preset_cb.get()
        if not name:
            return
        if name in BUILTIN_PRESETS:
            messagebox.showinfo("프리셋 지우기", "기본 프리셋은 지울 수 없어요.", parent=self)
            return
        if not messagebox.askyesno("프리셋 지우기", f"'{name}'을(를) 지울까요?", parent=self):
            return
        try:
            self.app.presets.delete(name)
        except OSError as exc:
            messagebox.showerror("프리셋 지우기", f"지우지 못했어요: {exc}", parent=self)
            return
        self._refresh_presets()

    def close(self) -> None:
        self.app.fx_win = None
        self.destroy()
