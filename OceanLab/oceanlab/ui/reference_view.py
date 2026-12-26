"""Inspect the original BG and sample without changing the main plot or its export."""
from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import datetime
from tkinter import ttk

from ..domain.reference import SETTING_NAMES, differing_settings, reference_settings
from ..domain.result_processing import wavelength_axes_match
from ..domain.results import PlotSeries
from .dialogs import center_dialog, close_modal
from .history_widgets import EllipsisLabel
from .plot import SpectrumPlot


@dataclass(frozen=True)
class RawSignal:
    name: str
    axis: tuple[float, ...]
    values: tuple[float, ...]
    settings: dict

    @classmethod
    def from_file(cls, spectrum):
        try:
            settings = reference_settings(spectrum)
        except ValueError:
            # Historical files may have nonstandard metadata. Keep the raw plot available.
            settings = {}
        return cls(spectrum.source_path.name, spectrum.wavelengths, spectrum.raw, settings)

    @classmethod
    def from_frame(cls, frame, axis):
        stamp = datetime.fromtimestamp(frame.timestamp).strftime("%H:%M:%S")
        return cls(f"现场采集 {stamp}", tuple(axis), frame.values, frame.context.as_dict())

    def summary(self):
        fields = self.settings
        parts = []
        if "serial" in fields:
            parts.append(str(fields["serial"]))
        if "integration_us" in fields:
            parts.append(f"{fields['integration_us'] / 1000:.12g} ms")
        if "averages" in fields:
            parts.append(f"平均 {fields['averages']} 次")
        parts.append(f"{len(self.axis)} 点")
        return " · ".join(parts)


def live_bg(app):
    service = app.spectrum_service
    if service.reference_file:
        return RawSignal.from_file(service.reference_file)
    if service.baselines.reference:
        return RawSignal.from_frame(service.baselines.reference, service.current_wavelengths)
    return None


def describe_bg(app):
    bg = live_bg(app)
    if bg is None:
        return "先采集背景，或载入原始 TXT / CSV 光谱。", ""
    if not app.spectrum_service.baselines.reference:
        status = "波长一致，待首帧核对参数"
    elif not bg.settings:
        status = "仅核对波长，请确认采集条件"
    elif app.spectrum_service.reference_file:
        status = "已核对可识别参数"
    else:
        status = bg.name
    checked = "、".join(label for key, label in SETTING_NAMES.items() if key in bg.settings)
    details = f"{bg.name}\n{bg.summary()}\n{status}"
    if checked:
        details += f"\n可用参数：{checked}"
    return f"{bg.summary()} · {status}", details


def processing_feedback(app, values):
    if not app.connected and not app.raw_spectrum:
        title, hint = "未连接仪器", "请连接仪器或进入模拟模式"
    elif not app.raw_spectrum:
        title, hint = "等待样品光谱", "请在采集页执行单次或连续采集"
    elif app.mode_var.get() == "峰值归一化" and not values:
        title, hint = "无法归一化", "当前光谱没有可用的正峰值"
    elif not values:
        title, hint = "已有样品，缺少 BG 参考", "请从文件载入 BG，或采集背景后用当前光谱作 BG"
    else:
        invalid = sum(not math.isfinite(value) for value in values)
        if invalid == len(values):
            title, hint = "全部计算点无效", "请检查样品、BG 信号及所选计算模式"
        else:
            title, hint = "当前范围没有数据", "请调整显示范围"
        if invalid:
            return title, hint, f"无效点 {invalid} / {len(values)}（{invalid / len(values):.1%}）"
        return title, hint, ""
    return title, hint, ""


def show_reference(app):
    workspace = app.current_workspace()
    samples = []
    selected = 0
    if workspace == "处理":
        bg = live_bg(app)
        if app.spectrum_service.current:
            samples.append(RawSignal.from_frame(app.spectrum_service.current, app.display_wavelengths))
    else:
        if workspace == "AB吸收":
            service = app.historical_absorbance_service
            group = service.current_group
            reference, entries = group.reference, group.entries
            workspace += " · " + group.name
        else:
            service = app.pl_result_service
            reference, entries = service.background, service.entries
        if reference is None:
            return
        bg = RawSignal.from_file(reference)
        for entry in entries:
            if entry.entry_id == service.active_id:
                selected = len(samples)
            samples.append(RawSignal.from_file(entry.spectrum))
    if not bg:
        return
    window = app.tk.Toplevel(app.root)
    window.title(f"{workspace} · BG 原谱对照")
    window.transient(app.root)
    window.configure(bg="white")
    panel = ttk.Frame(window, style="Card.TFrame", padding=14)
    panel.pack(fill="both", expand=True)
    ttk.Label(panel, text="原始强度 · 打开窗口时的快照", style="Section.TLabel").pack(anchor="w")
    name = app.tk.StringVar(value=f"BG   {bg.name}    {bg.summary()}")
    label = EllipsisLabel(panel, textvariable=name, style="Card.TLabel")
    label.pack(fill="x", pady=6)
    app.attach_tooltip(label, name.get, max_width=None)
    row = ttk.Frame(panel, style="Card.TFrame")
    row.pack(fill="x")
    ttk.Label(row, text="样品", style="Hint.TLabel").pack(side="left", padx=(0, 8))
    combo = ttk.Combobox(row, state="readonly", values=[s.name for s in samples])
    combo.pack(side="left", fill="x", expand=True)
    if samples:
        combo.current(selected)
    else:
        combo.set("尚无样品，仅显示 BG")
        combo.configure(state="disabled")
    info = app.tk.StringVar()
    ttk.Label(panel, textvariable=info, style="Hint.TLabel").pack(anchor="w", pady=5)
    actions = ttk.Frame(panel, style="Card.TFrame")
    actions.pack(side="bottom", fill="x")
    overlay = app.tk.BooleanVar(value=bool(samples))
    canvas = app.tk.Canvas(panel, bg="white", highlightthickness=0)
    canvas.pack(fill="both", expand=True)
    plot = SpectrumPlot(canvas)

    def refresh(_event=None):
        series = [PlotSeries("BG", bg.axis, bg.values, "#0f6cbd")]
        if samples:
            sample = samples[combo.current()]
            different = differing_settings(bg.settings, sample.settings)
            if workspace != "处理" and not wavelength_axes_match(bg.axis, sample.axis):
                different.insert(0, "波长网格")
            note = "不一致：" + "、".join(different) if different else "仅对比原始强度，未做扣除或偏移校正"
            if not different and (not bg.settings or not sample.settings):
                note = "采集参数不全，请自行确认"
            info.set(f"样品   {sample.summary()}    {note}")
            if overlay.get():
                series.append(PlotSeries("样品", sample.axis, sample.values, "#c0392b", active=True))
        else:
            info.set("尚未进行样品对照")
        plot.x_min = plot.x_max = plot.y_min = plot.y_max = None
        plot.set_series(series, "强度 (counts)", "波长 (nm)")

    combo.bind("<<ComboboxSelected>>", refresh)
    ttk.Checkbutton(actions, text="叠加样品", variable=overlay, command=refresh, style="History.TCheckbutton",
                    state="normal" if samples else "disabled").pack(side="left")
    ttk.Button(actions, text="关闭", command=lambda: close_modal(window)).pack(side="right")
    ttk.Button(actions, text="复位", command=plot.reset_view).pack(side="right", padx=6)
    window.bind("<Escape>", lambda _event: close_modal(window))
    center_dialog(app.root, window, min(900, app.root.winfo_screenwidth() - 60),
                  min(580, app.root.winfo_screenheight() - 90))
    refresh()
    window.grab_set()
    return window
