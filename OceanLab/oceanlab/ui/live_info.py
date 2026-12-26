"""Displayed frame, acquisition presets and save target."""
from __future__ import annotations

from datetime import datetime
from decimal import Decimal, DecimalException
from pathlib import Path
from tkinter import ttk

from ..config import SAVE_FORMAT_TXT
from .history_widgets import EllipsisLabel


class LiveInfo:
    def __init__(self, app):
        self.app = app
        self.frame = app.tk.StringVar()
        self.next_capture = app.tk.StringVar()
        self.saved_paths: dict[int, Path] = {}
        self.saved_frames = {}
        self._pending = None
        self._last_frame = None

    def build_frame_bar(self, parent):
        self.bar = ttk.Frame(parent, style="Card.TFrame")
        self.bar.columnconfigure((0, 1), weight=2, uniform="frame")
        self.current_label = EllipsisLabel(self.bar, textvariable=self.frame, style="RunPending.TLabel")
        self.current_label.grid(row=0, column=0, sticky="ew")
        self.next_label = EllipsisLabel(self.bar, textvariable=self.next_capture, style="Hint.TLabel")
        self.next_label.grid(row=0, column=1, sticky="ew")
        self.switch_capture = ttk.Button(
            self.bar, style="History.TButton", command=self.app.switch_retained_capture,
        )
        self.app.attach_tooltip(self.current_label, self.frame.get)
        self.app.attach_tooltip(self.next_label, lambda: self.next_capture.get() + "\n" + self.app.settings_state_var.get())

    def build_filename(self, parent):
        self.filename = EllipsisLabel(parent, textvariable=self.app.save_context_var, style="Hint.TLabel")
        self.filename.pack(fill="x", pady=(4, 0))
        self.app.attach_tooltip(self.filename, self.filename_hint, max_width=None)

    def record_save(self, preset_index, frame, path):
        self.saved_paths[preset_index] = path
        self.saved_frames[preset_index] = frame
        self.schedule()

    def matches_saved_frame(self, preset_index):
        return (preset_index not in self.saved_frames
                or self.saved_frames[preset_index] is self.app.spectrum_service.current)

    def filename_hint(self):
        app = self.app
        last = self.saved_paths.get(app._active_integration_preset)
        if app.save_verified and last:
            return str(last)
        folder = app.save_directory_var.get().strip() or "保存时选择位置"
        return f"{app.save_context_var.get()}\n{folder}\n时间后缀及重名编号在保存时确定"

    def preset_hint(self, index):
        app = self.app
        item = app.acquisition_presets[index].copy()
        if index == app._active_integration_preset:
            item.update(integration_value=app.integration_var.get(), integration_unit=app.integration_unit_var.get(),
                        averages=app.averages_var.get(), base_name=app.base_name_var.get(),
                        save_format=app.save_format_var.get(), save_directory=app.save_directory_var.get(),
                        suffix_mode=app.save_suffix_var.get())
        variable = app.base_name_var.get() if app.share_variable_name_var.get() else item["base_name"]
        fmt = "TXT" if item["save_format"] == SAVE_FORMAT_TXT else "CSV"
        return (f"预设 {index + 1}　{item['integration_value']} {item['integration_unit']} × {item['averages']} 次\n"
                f"{variable} · {fmt} · {item['suffix_mode']}\n{item['save_directory'] or '保存时选择位置'}")

    def schedule(self, *_args):
        if self._pending is None and not self.app.closing:
            self._pending = self.app.root.after_idle(self.refresh)

    def show_workspace(self, workspace):
        if workspace in ("采集", "处理"):
            if not self.bar.winfo_manager():
                self.bar.pack(fill="x", padx=3, pady=(0, 5), before=self.app.plot.canvas)
            self.schedule()
        else:
            self.bar.pack_forget()

    def frame_changed(self):
        app = self.app
        # Avoid font measurement and filename work for every frame of a burst.
        stamp = (app.connected, app.displaying_previous_connection, app.frame_context, int(app.last_timestamp or 0))
        if stamp != self._last_frame:
            self._last_frame = stamp
            self.schedule()

    def refresh(self):
        self._pending = None
        app = self.app
        ctx = app.frame_context
        if ctx:
            exposure = app.decimal_text(Decimal(ctx.integration_us) / 1000)
            clock = datetime.fromtimestamp(app.last_timestamp).strftime("%H:%M:%S") if app.last_timestamp else ""
            label = "当前帧"
            if app.displaying_previous_connection:
                state = "上次连接" if app.connected else "已断开"
                kind = "单次" if app.displayed_capture.capture_id is not None else "连续末帧"
                label = f"{state} · {kind}  {ctx.serial}"
            current = f"{label}  {exposure} ms × {ctx.averages} 次    {clock}"
        else:
            current = "当前帧  等待采集" if app.connected else "当前帧  未连接"
        if current != self.frame.get():
            style = "NextChanged.TLabel" if app.displaying_previous_connection else "RunPending.TLabel"
            self.bar.columnconfigure(0, weight=3 if app.displaying_previous_connection else 2)
            self.current_label.configure(style=style)
            self.frame.set(current)
        if app.can_switch_retained_capture and app.current_workspace() == "采集":
            text = "查看断开前连续帧" if app.displayed_capture.capture_id is not None else "查看单次记录"
            self.switch_capture.configure(text=text)
            self.switch_capture.grid(row=0, column=2, padx=(4, 0))
        else:
            self.switch_capture.grid_remove()
        try:
            settings = app.acquisition_payload(app.parse_setting_values())
            keys = ["integration_us", "averages", "boxcar"]
            if not app.simulation_mode:
                for key in ("trigger_mode", "electric_dark", "nonlinearity", "light_source"):
                    flag = "apply_trigger" if key == "trigger_mode" else "apply_" + key
                    if settings[flag]:
                        keys.append(key)
            changed = ctx and any(settings[k] != getattr(ctx, k) for k in keys)
            summary = f"下次采集  {app.integration_var.get()} {app.integration_unit_var.get()} × {settings['averages']} 次"
            if changed:
                summary += " · 与当前帧不同"
        except (ValueError, OverflowError, DecimalException):
            changed = True
            summary = "下次采集  请检查输入参数"
        if summary != self.next_capture.get():
            self.next_label.configure(style="NextChanged.TLabel" if changed else "Hint.TLabel")
            self.next_capture.set(summary)
        self._refresh_filename()

    def _refresh_filename(self):
        app = self.app
        saved = self.saved_paths.get(app._active_integration_preset)
        if app.save_verified and saved:
            text = "已保存  " + saved.name
        else:
            try:
                text = "文件预览  " + app.build_save_filename(preview=True)
            except (ValueError, DecimalException, OverflowError):
                text = "文件预览  请检查保存参数"
        if text != app.save_context_var.get():
            self.filename.configure(style="RunActive.TLabel" if app.save_verified and saved else "Hint.TLabel")
            app.save_context_var.set(text)
