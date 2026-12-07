#!/usr/bin/env python3
"""Desktop GUI for the manga image downloader."""

from __future__ import annotations

import subprocess
import sys
import threading
import tkinter as tk
from pathlib import Path
from tkinter import filedialog, messagebox, ttk

from download_image import (
    DEFAULT_BASE_URL,
    ChapterSpec,
    DownloadError,
    build_series_url,
    download_chapters,
    parse_chapter_spec,
    parse_decimal_interval,
    suggested_interval_for_specs,
)

# Active palette for tooltips and non-ttk widgets (updated by apply_theme).
_THEME: dict[str, str] = {}

LIGHT_THEME = {
    "bg": "#f3f3f3",
    "fg": "#1a1a1a",
    "field_bg": "#ffffff",
    "field_fg": "#1a1a1a",
    "disabled_fg": "#8a8a8a",
    "border": "#c4c4c4",
    "select_bg": "#0078d4",
    "select_fg": "#ffffff",
    "button_bg": "#e5e5e5",
    "button_active": "#d0d0d0",
    "muted": "#5a5a5a",
    "tooltip_bg": "#ffffe0",
    "tooltip_fg": "#222222",
    "log_bg": "#ffffff",
    "log_fg": "#1a1a1a",
}

DARK_THEME = {
    "bg": "#202020",
    "fg": "#f0f0f0",
    "field_bg": "#2d2d2d",
    "field_fg": "#f0f0f0",
    "disabled_fg": "#808080",
    "border": "#3f3f3f",
    "select_bg": "#4cc2ff",
    "select_fg": "#000000",
    "button_bg": "#323232",
    "button_active": "#3c3c3c",
    "muted": "#b0b0b0",
    "tooltip_bg": "#2b2b2b",
    "tooltip_fg": "#f0f0f0",
    "log_bg": "#1a1a1a",
    "log_fg": "#e8e8e8",
}


def system_prefers_dark() -> bool:
    """Return True when the OS app theme is dark (Windows AppsUseLightTheme)."""
    if sys.platform == "win32":
        try:
            import winreg

            with winreg.OpenKey(
                winreg.HKEY_CURRENT_USER,
                r"Software\Microsoft\Windows\CurrentVersion\Themes\Personalize",
            ) as key:
                value, _ = winreg.QueryValueEx(key, "AppsUseLightTheme")
                return int(value) == 0
        except OSError:
            return False
    # Non-Windows: no reliable built-in signal; default light.
    return False


def apply_theme(root: tk.Tk, style: ttk.Style, dark: bool) -> dict[str, str]:
    """Apply light/dark colors to ttk + root. Returns the active palette."""
    colors = DARK_THEME if dark else LIGHT_THEME
    _THEME.clear()
    _THEME.update(colors)

    # clam exposes background/field colors reliably across platforms.
    try:
        style.theme_use("clam")
    except tk.TclError:
        pass

    root.configure(background=colors["bg"])

    style.configure(
        ".",
        background=colors["bg"],
        foreground=colors["fg"],
        fieldbackground=colors["field_bg"],
        bordercolor=colors["border"],
        darkcolor=colors["border"],
        lightcolor=colors["bg"],
        troughcolor=colors["field_bg"],
        focuscolor=colors["select_bg"],
    )
    style.configure("TFrame", background=colors["bg"])
    style.configure(
        "TLabel",
        background=colors["bg"],
        foreground=colors["fg"],
    )
    style.configure(
        "Help.TLabel",
        background=colors["bg"],
        foreground=colors["muted"],
    )
    style.configure(
        "TButton",
        background=colors["button_bg"],
        foreground=colors["fg"],
        bordercolor=colors["border"],
        focusthickness=1,
        focuscolor=colors["select_bg"],
    )
    style.map(
        "TButton",
        background=[
            ("disabled", colors["bg"]),
            ("pressed", colors["button_active"]),
            ("active", colors["button_active"]),
        ],
        foreground=[("disabled", colors["disabled_fg"])],
    )
    style.configure(
        "TEntry",
        fieldbackground=colors["field_bg"],
        foreground=colors["field_fg"],
        insertcolor=colors["field_fg"],
        bordercolor=colors["border"],
        lightcolor=colors["border"],
        darkcolor=colors["border"],
    )
    style.map(
        "TEntry",
        fieldbackground=[("disabled", colors["bg"])],
        foreground=[("disabled", colors["disabled_fg"])],
    )
    style.configure(
        "TCombobox",
        fieldbackground=colors["field_bg"],
        foreground=colors["field_fg"],
        background=colors["button_bg"],
        arrowcolor=colors["fg"],
        bordercolor=colors["border"],
        lightcolor=colors["border"],
        darkcolor=colors["border"],
    )
    style.map(
        "TCombobox",
        fieldbackground=[
            ("readonly", colors["field_bg"]),
            ("disabled", colors["bg"]),
        ],
        foreground=[
            ("readonly", colors["field_fg"]),
            ("disabled", colors["disabled_fg"]),
        ],
        background=[("readonly", colors["button_bg"])],
    )
    style.configure(
        "Vertical.TScrollbar",
        background=colors["button_bg"],
        troughcolor=colors["field_bg"],
        bordercolor=colors["border"],
        arrowcolor=colors["fg"],
    )
    style.map(
        "Vertical.TScrollbar",
        background=[("active", colors["button_active"])],
    )

    root.option_add("*TCombobox*Listbox.background", colors["field_bg"])
    root.option_add("*TCombobox*Listbox.foreground", colors["field_fg"])
    root.option_add("*TCombobox*Listbox.selectBackground", colors["select_bg"])
    root.option_add("*TCombobox*Listbox.selectForeground", colors["select_fg"])

    return colors


def notify_job_done(title: str, message: str) -> None:
    """Show a Windows toast; fall back to a dialog if toast fails."""
    # Escape for PowerShell single-quoted strings: ' -> ''
    safe_title = title.replace("'", "''")
    safe_message = message.replace("'", "''")
    # Use PowerShell's AppId so toast delivery works without a registered app.
    app_id = (
        r"{1AC14E77-02E7-4E5D-B744-2EB1AE5198B7}"
        r"\WindowsPowerShell\v1.0\powershell.exe"
    )
    script = f"""
[Windows.UI.Notifications.ToastNotificationManager, Windows.UI.Notifications, ContentType = WindowsRuntime] | Out-Null
[Windows.Data.Xml.Dom.XmlDocument, Windows.Data.Xml.Dom.XmlDocument, ContentType = WindowsRuntime] | Out-Null
$template = @"
<toast>
  <visual>
    <binding template="ToastGeneric">
      <text>{safe_title}</text>
      <text>{safe_message}</text>
    </binding>
  </visual>
</toast>
"@
$xml = New-Object Windows.Data.Xml.Dom.XmlDocument
$xml.LoadXml($template)
$toast = [Windows.UI.Notifications.ToastNotification]::new($xml)
[Windows.UI.Notifications.ToastNotificationManager]::CreateToastNotifier('{app_id}').Show($toast)
"""
    try:
        completed = subprocess.run(
            [
                "powershell",
                "-NoProfile",
                "-NonInteractive",
                "-WindowStyle",
                "Hidden",
                "-Command",
                script,
            ],
            capture_output=True,
            text=True,
            timeout=15,
            check=False,
            # Keep a console window from flashing up when running as a windowed exe.
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        if completed.returncode != 0:
            messagebox.showinfo(title, message)
    except (OSError, subprocess.TimeoutExpired):
        messagebox.showinfo(title, message)


class Tooltip:
    """Show a tooltip near a widget after a short hover delay."""

    def __init__(self, widget: tk.Widget, text: str, delay_ms: int = 350) -> None:
        self.widget = widget
        self.text = text
        self.delay_ms = delay_ms
        self._tip: tk.Toplevel | None = None
        self._after_id: str | None = None
        widget.bind("<Enter>", self._schedule, add="+")
        widget.bind("<Leave>", self._hide, add="+")
        widget.bind("<ButtonPress>", self._hide, add="+")

    def _schedule(self, _event: tk.Event | None = None) -> None:
        self._cancel()
        self._after_id = self.widget.after(self.delay_ms, self._show)

    def _cancel(self) -> None:
        if self._after_id is not None:
            self.widget.after_cancel(self._after_id)
            self._after_id = None

    def _show(self) -> None:
        self._after_id = None
        if self._tip is not None or not self.text:
            return

        x = self.widget.winfo_rootx() + 16
        y = self.widget.winfo_rooty() + self.widget.winfo_height() + 4

        tip = tk.Toplevel(self.widget)
        tip.wm_overrideredirect(True)
        tip.wm_geometry(f"+{x}+{y}")
        tip.attributes("-topmost", True)

        tip_bg = _THEME.get("tooltip_bg", "#ffffe0")
        tip_fg = _THEME.get("tooltip_fg", "#222222")
        tip.configure(background=tip_bg)
        label = tk.Label(
            tip,
            text=self.text,
            justify=tk.LEFT,
            background=tip_bg,
            foreground=tip_fg,
            relief=tk.SOLID,
            borderwidth=1,
            highlightbackground=_THEME.get("border", "#c4c4c4"),
            padx=8,
            pady=6,
            wraplength=280,
            font=("Segoe UI", 9),
        )
        label.pack()
        self._tip = tip

    def _hide(self, _event: tk.Event | None = None) -> None:
        self._cancel()
        if self._tip is not None:
            self._tip.destroy()
            self._tip = None


def help_mark(parent: tk.Widget, text: str) -> ttk.Label:
    """Create a ? label that shows a tooltip on hover."""
    mark = ttk.Label(
        parent, text="?", cursor="question_arrow", width=2, style="Help.TLabel"
    )
    Tooltip(mark, text)
    return mark


class EntryUndo:
    """Ctrl+Z / Ctrl+Y undo-redo for ttk.Entry (not built in)."""

    def __init__(
        self,
        entry: ttk.Entry,
        variable: tk.StringVar,
        max_depth: int = 100,
    ) -> None:
        self.entry = entry
        self.variable = variable
        self.max_depth = max_depth
        self._undo: list[tuple[str, int]] = []
        self._redo: list[tuple[str, int]] = []
        self._last_text = variable.get()
        self._applying = False

        variable.trace_add("write", self._on_write)
        entry.bind("<Control-z>", self.undo, add="+")
        entry.bind("<Control-Z>", self.undo, add="+")
        entry.bind("<Control-y>", self.redo, add="+")
        entry.bind("<Control-Y>", self.redo, add="+")
        entry.bind("<Control-Shift-Z>", self.redo, add="+")
        entry.bind("<Control-Shift-z>", self.redo, add="+")

    def _cursor(self) -> int:
        try:
            return int(self.entry.index(tk.INSERT))
        except tk.TclError:
            return len(self.variable.get())

    def _on_write(self, *_args: object) -> None:
        if self._applying:
            return
        text = self.variable.get()
        if text == self._last_text:
            return
        self._undo.append((self._last_text, self._cursor()))
        if len(self._undo) > self.max_depth:
            self._undo.pop(0)
        self._redo.clear()
        self._last_text = text

    def _apply(self, text: str, cursor: int) -> None:
        self._applying = True
        try:
            self.variable.set(text)
            self._last_text = text
            pos = max(0, min(cursor, len(text)))
            self.entry.icursor(pos)
            self.entry.selection_clear()
        finally:
            self._applying = False

    def undo(self, _event: tk.Event | None = None) -> str:
        if not self._undo:
            return "break"
        current = (self.variable.get(), self._cursor())
        text, cursor = self._undo.pop()
        self._redo.append(current)
        self._apply(text, cursor)
        return "break"

    def redo(self, _event: tk.Event | None = None) -> str:
        if not self._redo:
            return "break"
        current = (self.variable.get(), self._cursor())
        text, cursor = self._redo.pop()
        self._undo.append(current)
        self._apply(text, cursor)
        return "break"


class DownloaderApp(tk.Tk):
    def __init__(self) -> None:
        super().__init__()
        self.title("Image Downloader")
        self.minsize(520, 420)
        self.geometry("640x480")

        self._busy = False
        self._log_follow = True
        self._style = ttk.Style(self)
        self._dark = system_prefers_dark()
        apply_theme(self, self._style, self._dark)
        self._build()
        self._apply_widget_colors()
        self.after(1500, self._watch_system_theme)

    def _apply_widget_colors(self) -> None:
        """Update non-ttk widgets (log Text) for the active palette."""
        colors = _THEME
        if not colors or not hasattr(self, "log"):
            return
        self.log.configure(
            background=colors["log_bg"],
            foreground=colors["log_fg"],
            insertbackground=colors["log_fg"],
            selectbackground=colors["select_bg"],
            selectforeground=colors["select_fg"],
            highlightbackground=colors["border"],
            highlightcolor=colors["border"],
        )

    def _watch_system_theme(self) -> None:
        """Follow Windows light/dark mode changes while the app is open."""
        dark = system_prefers_dark()
        if dark != self._dark:
            self._dark = dark
            apply_theme(self, self._style, dark)
            self._apply_widget_colors()
        self.after(1500, self._watch_system_theme)

    def _build(self) -> None:
        pad = {"padx": 10, "pady": 6}
        root = ttk.Frame(self, padding=12)
        root.pack(fill=tk.BOTH, expand=True)

        # Base URL + Series on one line (reads like a URL).
        link_block = ttk.Frame(root)
        link_block.grid(row=0, column=0, columnspan=3, sticky=tk.EW, **pad)

        base_col = ttk.Frame(link_block)
        base_col.pack(side=tk.LEFT, anchor=tk.N)
        base_header = ttk.Frame(base_col)
        base_header.pack(anchor=tk.W)
        ttk.Label(base_header, text="Base URL").pack(side=tk.LEFT)
        help_mark(
            base_header,
            "Site manga root ending with /, e.g. https://official.lowee.us/manga/. "
            "Shown beside Series so the pair reads as one link. "
            "Field width follows the text (within limits).",
        ).pack(side=tk.LEFT, padx=(6, 0))
        self.base_url_var = tk.StringVar(value=DEFAULT_BASE_URL)
        self.base_url = ttk.Entry(base_col, textvariable=self.base_url_var)
        self.base_url.pack(anchor=tk.W)
        self.base_url_var.trace_add("write", self._fit_base_url_width)
        self._fit_base_url_width()

        series_col = ttk.Frame(link_block)
        series_col.pack(side=tk.LEFT, fill=tk.BOTH, expand=True, padx=(8, 0))
        series_header = ttk.Frame(series_col)
        series_header.pack(anchor=tk.W, fill=tk.X)
        ttk.Label(series_header, text="Series").pack(side=tk.LEFT)
        help_mark(
            series_header,
            "Series folder name, e.g. Horimiya or Shangri-La-Frontier. "
            "Joined with Base URL as Base + Series + / "
            "(pages are CCCC-PPP.png; extras use CCCC.N-PPP.png).",
        ).pack(side=tk.LEFT, padx=(6, 0))
        self.series_var = tk.StringVar()
        self.series = ttk.Entry(series_col, textvariable=self.series_var)
        self.series.pack(fill=tk.X, expand=True)

        # Chapter
        ttk.Label(root, text="Chapter").grid(row=1, column=0, sticky=tk.W, **pad)
        chapter_row = ttk.Frame(root)
        chapter_row.grid(row=1, column=1, columnspan=2, sticky=tk.W, **pad)
        self.chapter_var = tk.StringVar()
        self.chapter = ttk.Entry(chapter_row, width=12, textvariable=self.chapter_var)
        self.chapter.pack(side=tk.LEFT)
        help_mark(
            chapter_row,
            "Starting chapter. Whole number (50) or decimal (50.5, 122.1). "
            "If End is blank, only this chapter is downloaded. Decimals are "
            "saved as CCCCxN for Explorer sorting (0122.1 → 0122x1). "
            "Entering a decimal auto-selects the decimal interval.",
        ).pack(side=tk.LEFT, padx=(6, 0))

        # End chapter
        ttk.Label(root, text="End chapter").grid(row=2, column=0, sticky=tk.W, **pad)
        end_row = ttk.Frame(root)
        end_row.grid(row=2, column=1, columnspan=2, sticky=tk.W, **pad)
        self.end_chapter_var = tk.StringVar()
        self.end_chapter = ttk.Entry(
            end_row, width=12, textvariable=self.end_chapter_var
        )
        self.end_chapter.pack(side=tk.LEFT)
        help_mark(
            end_row,
            "Optional. Inclusive end (whole or .1–.9). Leave blank for a single "
            "chapter. Must be ≥ Chapter. Entering a decimal auto-selects the "
            "decimal interval.",
        ).pack(side=tk.LEFT, padx=(6, 0))

        # Target folder
        ttk.Label(root, text="Target folder").grid(
            row=3, column=0, sticky=tk.W, **pad
        )
        folder_row = ttk.Frame(root)
        folder_row.grid(row=3, column=1, columnspan=2, sticky=tk.EW, **pad)
        self.target_folder_var = tk.StringVar()
        self.target_folder = ttk.Entry(
            folder_row, textvariable=self.target_folder_var
        )
        self.target_folder.pack(side=tk.LEFT, fill=tk.X, expand=True)
        ttk.Button(folder_row, text="Browse…", command=self._browse).pack(
            side=tk.LEFT, padx=(6, 0)
        )
        help_mark(
            folder_row,
            "Optional. Folder where images are saved. If set, all pages go "
            "directly into this folder. If left blank, each chapter is saved "
            "under ./CCCC/ or ./CCCCxN/ in the current working directory.",
        ).pack(side=tk.LEFT, padx=(6, 0))

        # Undo stacks (ttk.Entry has no built-in Ctrl+Z).
        EntryUndo(self.base_url, self.base_url_var)
        EntryUndo(self.series, self.series_var)
        EntryUndo(self.chapter, self.chapter_var)
        EntryUndo(self.end_chapter, self.end_chapter_var)
        EntryUndo(self.target_folder, self.target_folder_var)

        # Decimal interval
        ttk.Label(root, text="Decimal interval").grid(
            row=4, column=0, sticky=tk.W, **pad
        )
        interval_row = ttk.Frame(root)
        interval_row.grid(row=4, column=1, columnspan=2, sticky=tk.W, **pad)
        self.interval_var = tk.StringVar(value="1")
        self.interval_combo = ttk.Combobox(
            interval_row,
            textvariable=self.interval_var,
            values=["0.1", "0.5", "1"],
            width=8,
            state="readonly",
        )
        self.interval_combo.pack(side=tk.LEFT)
        help_mark(
            interval_row,
            "How finely to probe extra chapters after each whole chapter:\n"
            "• 1 — whole chapters only\n"
            "• 0.5 — try N.5; if missing, skip to N+1\n"
            "• 0.1 — try N.1, N.2, …; when the next decimal 404s, skip to N+1 "
            "and keep probing at 0.1\n"
            "Auto-set when Chapter/End contains a decimal.",
        ).pack(side=tk.LEFT, padx=(6, 0))

        self.chapter_var.trace_add("write", self._sync_interval_from_fields)
        self.end_chapter_var.trace_add("write", self._sync_interval_from_fields)

        self.download_btn = ttk.Button(
            root, text="Download", command=self._start_download
        )
        self.download_btn.grid(row=5, column=0, columnspan=3, sticky=tk.EW, **pad)

        log_header = ttk.Frame(root)
        log_header.grid(row=6, column=0, columnspan=3, sticky=tk.EW, **pad)
        ttk.Label(log_header, text="Log").pack(side=tk.LEFT)
        self.log_follow_btn = ttk.Button(
            log_header,
            text="Jump to latest",
            command=self._resume_log_follow,
            state=tk.DISABLED,
        )
        self.log_follow_btn.pack(side=tk.RIGHT)

        log_frame = ttk.Frame(root)
        log_frame.grid(row=7, column=0, columnspan=3, sticky=tk.NSEW, **pad)

        self.log = tk.Text(log_frame, height=14, wrap=tk.WORD, state=tk.DISABLED)
        scroll = ttk.Scrollbar(log_frame, command=self._on_log_scrollbar)
        self.log.configure(yscrollcommand=self._on_log_scroll)
        self._log_scrollbar = scroll
        self.log.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        scroll.pack(side=tk.RIGHT, fill=tk.Y)

        for widget in (self.log, log_frame, scroll):
            widget.bind("<MouseWheel>", self._on_log_mousewheel, add="+")
            widget.bind("<Button-4>", self._on_log_mousewheel, add="+")
            widget.bind("<Button-5>", self._on_log_mousewheel, add="+")

        self.status = ttk.Label(root, text="Ready")
        self.status.grid(row=8, column=0, columnspan=3, sticky=tk.W, **pad)

        root.columnconfigure(1, weight=1)
        root.rowconfigure(7, weight=1)

    def _fit_base_url_width(self, *_args: object) -> None:
        """Size Base URL to its text so Series stays the flexible part of the link."""
        text = self.base_url_var.get()
        # Character width for ttk.Entry; clamp so the layout doesn't jump wildly.
        width = max(16, min(len(text) + 1, 48))
        self.base_url.configure(width=width)

    def _browse(self) -> None:
        path = filedialog.askdirectory(title="Select target folder")
        if path:
            self.target_folder_var.set(path)

    @staticmethod
    def _parse_field(text: str) -> ChapterSpec | None:
        text = text.strip()
        if not text:
            return None
        try:
            return parse_chapter_spec(text)
        except ValueError:
            return None

    def _sync_interval_from_fields(self, *_args: object) -> None:
        """Auto-select 0.1 / 0.5 when a chapter field uses a decimal."""
        start = self._parse_field(self.chapter_var.get())
        end = self._parse_field(self.end_chapter_var.get())
        suggested = suggested_interval_for_specs(start, end)
        if suggested is None:
            return
        label = "0.1" if suggested == 0.1 else "0.5"
        current = self.interval_var.get()
        # Only tighten the interval (1→0.5/0.1, 0.5→0.1), never loosen.
        order = {"1": 0, "0.5": 1, "0.1": 2}
        if order.get(label, 0) >= order.get(current, 0):
            self.interval_var.set(label)

    def _log_at_bottom(self, y0: float | None = None, y1: float | None = None) -> bool:
        if y0 is None or y1 is None:
            y0, y1 = self.log.yview()
        return y1 >= 0.999

    def _set_log_follow(self, follow: bool) -> None:
        self._log_follow = follow
        self.log_follow_btn.configure(
            state=tk.DISABLED if follow else tk.NORMAL
        )

    def _on_log_scroll(self, first: str, last: str) -> None:
        self._log_scrollbar.set(first, last)
        at_bottom = self._log_at_bottom(float(first), float(last))
        if at_bottom:
            if not self._log_follow:
                self._set_log_follow(True)
        elif self._log_follow:
            self._set_log_follow(False)

    def _on_log_scrollbar(self, *args: object) -> None:
        self.log.yview(*args)
        if not self._log_at_bottom():
            self._set_log_follow(False)

    def _on_log_mousewheel(self, event: tk.Event) -> str | None:
        if getattr(event, "num", None) == 4 or getattr(event, "delta", 0) > 0:
            self.log.yview_scroll(-1, "units")
        elif getattr(event, "num", None) == 5 or getattr(event, "delta", 0) < 0:
            self.log.yview_scroll(1, "units")
        self.after_idle(self._update_follow_after_user_scroll)
        return "break"

    def _update_follow_after_user_scroll(self) -> None:
        if self._log_at_bottom():
            self._set_log_follow(True)
        else:
            self._set_log_follow(False)

    def _resume_log_follow(self) -> None:
        self._set_log_follow(True)
        self.log.configure(state=tk.NORMAL)
        self.log.see(tk.END)
        self.log.configure(state=tk.DISABLED)

    def _clear_log(self) -> None:
        self.log.configure(state=tk.NORMAL)
        self.log.delete("1.0", tk.END)
        self.log.configure(state=tk.DISABLED)
        self._set_log_follow(True)

    def _append_log(self, message: str) -> None:
        self.log.configure(state=tk.NORMAL)
        self.log.insert(tk.END, message + "\n")
        if self._log_follow:
            self.log.see(tk.END)
        self.log.configure(state=tk.DISABLED)

    def _set_busy(self, busy: bool) -> None:
        self._busy = busy
        self.download_btn.configure(state=tk.DISABLED if busy else tk.NORMAL)
        self.status.configure(text="Downloading…" if busy else "Ready")

    def _start_download(self) -> None:
        if self._busy:
            return

        base_url = self.base_url_var.get().strip()
        series = self.series_var.get().strip()
        chapter_text = self.chapter_var.get().strip()
        end_text = self.end_chapter_var.get().strip()
        folder_text = self.target_folder_var.get().strip()

        if not base_url:
            messagebox.showerror("Missing URL", "Enter a base URL.")
            return
        if not series:
            messagebox.showerror("Missing series", "Enter a series.")
            return
        try:
            series_url = build_series_url(base_url, series)
        except ValueError as exc:
            messagebox.showerror("Invalid URL", str(exc))
            return
        if not chapter_text:
            messagebox.showerror("Missing chapter", "Enter a chapter number.")
            return

        try:
            chapter = parse_chapter_spec(chapter_text)
        except ValueError:
            messagebox.showerror(
                "Invalid chapter",
                "Chapter must be a whole number or .1–.9 (e.g. 50, 50.5, 122.1).",
            )
            return

        end_chapter: ChapterSpec | None = None
        if end_text:
            try:
                end_chapter = parse_chapter_spec(end_text)
            except ValueError:
                messagebox.showerror(
                    "Invalid end chapter",
                    "End chapter must be a whole number or .1–.9 "
                    "(e.g. 52, 50.5, 122.1).",
                )
                return
            if end_chapter.index < chapter.index:
                messagebox.showerror(
                    "Invalid range",
                    "End chapter must be greater than or equal to chapter.",
                )
                return

        try:
            interval = parse_decimal_interval(self.interval_var.get())
        except ValueError:
            messagebox.showerror(
                "Invalid interval",
                "Decimal interval must be 0.1, 0.5, or 1.",
            )
            return

        suggested = suggested_interval_for_specs(chapter, end_chapter)
        if suggested is not None and (
            interval == 1.0 or suggested < interval
        ):
            interval = suggested
            self.interval_var.set("0.1" if suggested == 0.1 else "0.5")

        target_folder = Path(folder_text) if folder_text else None

        self._clear_log()
        self._set_busy(True)

        self.after(0, self._append_log, f"Series URL: {series_url}")

        thread = threading.Thread(
            target=self._run_download,
            args=(series_url, chapter, end_chapter, target_folder, interval),
            daemon=True,
        )
        thread.start()

    def _run_download(
        self,
        series_url: str,
        chapter: ChapterSpec,
        end_chapter: ChapterSpec | None,
        target_folder: Path | None,
        decimal_interval: float,
    ) -> None:
        def on_progress(message: str) -> None:
            self.after(0, self._append_log, message)

        try:
            saved = download_chapters(
                series_url,
                chapter,
                end_chapter,
                target_folder,
                on_progress=on_progress,
                decimal_interval=decimal_interval,
            )
            done_msg = f"Done. Saved {saved} image(s)."
            self.after(0, self._append_log, done_msg)
            self.after(
                0,
                lambda: notify_job_done(
                    "Image Downloader",
                    f"Download finished. Saved {saved} image(s).",
                ),
            )
        except DownloadError as exc:
            err_msg = str(exc)
            self.after(0, self._append_log, err_msg)
            self.after(
                0,
                lambda msg=err_msg: messagebox.showerror("Download failed", msg),
            )
            self.after(
                0,
                lambda: notify_job_done(
                    "Image Downloader",
                    "Download stopped due to an error. See the log for details.",
                ),
            )
        except Exception as exc:  # noqa: BLE001 - unexpected failures
            err_msg = f"Unexpected error: {type(exc).__name__}: {exc}"
            self.after(0, self._append_log, err_msg)
            self.after(
                0,
                lambda msg=err_msg: messagebox.showerror("Download failed", msg),
            )
        finally:
            self.after(0, self._set_busy, False)


def main() -> None:
    app = DownloaderApp()
    app.mainloop()


if __name__ == "__main__":
    main()
