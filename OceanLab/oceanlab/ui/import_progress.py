"""Let Tk process events between files while the importer owns a single batch."""
from __future__ import annotations

import time
import tkinter as tk
from pathlib import Path
from tkinter import ttk

from .dialogs import center_dialog, close_modal
from .history_widgets import EllipsisLabel


def load_with_progress(app, paths, load, **options):
    paths = tuple(map(Path, paths))
    total = len(paths)
    if total < 8:
        return load(paths, **options)

    window = tk.Toplevel(app.root)
    window.title("读取光谱文件")
    window.transient(app.root)
    panel = ttk.Frame(window, padding=16, style="Card.TFrame")
    panel.pack(fill="both", expand=True)
    label = tk.StringVar(window)
    EllipsisLabel(panel, textvariable=label, style="Card.TLabel").pack(fill="x")
    bar = ttk.Progressbar(panel, maximum=total, length=400)
    bar.pack(fill="x", pady=10)
    ttk.Label(panel, text="停止后保留已读完的文件", style="Hint.TLabel").pack(side="left")
    cancelled = False
    completed = 0

    def cancel(_event=None):
        nonlocal cancelled
        cancelled = True

    ttk.Button(panel, text="停止读取", command=cancel).pack(side="right")
    window.protocol("WM_DELETE_WINDOW", cancel)
    window.bind("<Escape>", cancel)
    center_dialog(app.root, window)
    window.grab_set()
    window.focus_set()

    def pending_paths():
        nonlocal completed
        resume = tk.BooleanVar(window)
        next_refresh = 0.
        for path in paths:
            if time.monotonic() >= next_refresh or completed % 4 == 0:
                label.set(f"已读取 {completed} / {total}    正在读取 {path.name}")
                bar.configure(value=completed)
                # A modal wait lets acquisition polling and cancel events run on
                # the Tk thread. The importer finalizes AB offsets only once.
                window.after_idle(resume.set, True)
                window.wait_variable(resume)
                if cancelled or app.closing:
                    break
                next_refresh = time.monotonic() + .04
            yield path
            completed += 1

    try:
        result = load(pending_paths(), **options)
    except tk.TclError:
        if not app.closing:
            raise
        return None
    finally:
        if not app.closing:
            close_modal(window)
    if app.closing:
        return None
    if cancelled:
        app.status_var.set(f"已停止读取，已处理 {completed} / {total} 个文件，成功读取的光谱已保留。")
    return result
