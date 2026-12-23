"""Tkinter desktop interface for CLIP 工时统计."""
from __future__ import annotations

import ctypes
import os
import queue
import subprocess
import sys
import threading
import time
import tkinter as tk
import tkinter.font as tkfont
from tkinter import filedialog, messagebox, ttk
from typing import Optional

from .charts import BarChart
from .core import (
    APP_NAME,
    APP_VERSION,
    DEFAULT_FOLDER,
    STATUS_ERROR,
    STATUS_LABELS,
    STATUS_NO_RECORD,
    STATUS_OK,
    ClipResult,
    FolderSummary,
    TimeBucket,
    aggregate_by_month,
    aggregate_by_year,
    available_creation_years,
    export_csv,
    format_detailed,
    format_hms,
    format_human,
    group_by_folder,
    scan_folder,
    summarize,
)

# ----------------------------------------------------------------------------- palette
BG = "#F3F5FA"
SURFACE = "#FFFFFF"
HEADER_BG = "#1E1B4B"
ACCENT = "#4F46E5"
ACCENT_DARK = "#4338CA"
ACCENT_SOFT = "#EEF2FF"
ACCENT_LIGHT = "#C7D2FE"
TEXT = "#101828"
TEXT_SECONDARY = "#475467"
MUTED = "#667085"
BORDER = "#E4E7EC"
ROW_ALT = "#F9FAFB"
DANGER = "#B42318"
WARNING = "#B54708"
FONT = "Microsoft YaHei UI"
FONT_NUM = "Segoe UI"

FILE_COLUMNS = ("name", "folder", "work", "modified", "status")
FOLDER_COLUMNS = ("folder", "files", "recorded", "total", "average", "share")


def resource_path(relative_path: str) -> str:
    base = getattr(sys, "_MEIPASS", None)
    if base is None:
        base = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    return os.path.join(base, relative_path)


def enable_dpi_awareness() -> None:
    if os.name != "nt":
        return
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(1)
    except Exception:
        try:
            ctypes.windll.user32.SetProcessDPIAware()
        except Exception:
            pass


def truncate_text(text: str, limit: int) -> str:
    if len(text) <= limit:
        return text
    return text[: limit - 1].rstrip() + "…"


class ClipWorkTimeApp:
    def __init__(self, root: tk.Tk, initial_folder: str = DEFAULT_FOLDER) -> None:
        self.root = root
        self.records: list[ClipResult] = []
        self.folder_rows: list[FolderSummary] = []
        self.total_ms = 0
        self.scanning = False
        self.scan_started_at = 0.0
        self.scan_folder_path = ""
        self.cancel_event = threading.Event()
        self.messages: "queue.Queue[tuple]" = queue.Queue()
        self.file_sort_column = "work"
        self.file_sort_desc = True
        self.folder_sort_column = "total"
        self.folder_sort_desc = True
        self._poll_job: Optional[str] = None
        self.chart_mode = "year"
        self.chart_years: list[int] = []
        self.chart_buckets: list[TimeBucket] = []
        self.chart_selected: Optional[int] = None

        # The factory default points to this machine's artwork folder. On another
        # computer that path will not exist, so start in a friendly empty state
        # instead of warning about a missing folder.
        launch_folder = initial_folder if initial_folder and os.path.isdir(initial_folder) else ""
        self.folder_var = tk.StringVar(value=launch_folder)
        self.search_var = tk.StringVar()
        self.total_value_var = tk.StringVar(value="—")
        self.total_human_var = tk.StringVar(value="选择文件夹后开始统计")
        self.files_value_var = tk.StringVar(value="0")
        self.files_sub_var = tk.StringVar(value="等待扫描")
        self.average_value_var = tk.StringVar(value="—")
        self.average_sub_var = tk.StringVar(value="每个有效文件")
        self.max_value_var = tk.StringVar(value="—")
        self.max_sub_var = tk.StringVar(value="最长单文件")
        self.status_var = tk.StringVar(value="就绪")
        self.match_var = tk.StringVar(value="")
        self.folder_hint_var = tk.StringVar(value="按所在子文件夹汇总 · 双击文件可定位到资源管理器")
        self.chart_year_var = tk.StringVar(value="")
        self.chart_scope_title_var = tk.StringVar(value="按创建时间统计")
        self.chart_scope_sub_var = tk.StringVar(value="选择“按年统计”或“按月统计”查看柱状图")
        self.chart_total_var = tk.StringVar(value="—")
        self.chart_avg_var = tk.StringVar(value="—")
        self.chart_total_caption_var = tk.StringVar(value="累计工作时间")

        self._configure_window()
        self._configure_styles()
        self._build_ui()
        self.search_var.trace_add("write", self._on_search_changed)
        self.root.protocol("WM_DELETE_WINDOW", self._on_close)
        if launch_folder:
            self.root.after(250, self.start_scan)
        else:
            self.status_var.set("请点击“选择…”找到含 .clip 的文件夹，然后点击“开始统计”")

    # ------------------------------------------------------------------ window & styles
    def _configure_window(self) -> None:
        self.root.title(f"{APP_NAME}  v{APP_VERSION}")
        width, height = 1340, 980
        try:
            screen_w = self.root.winfo_screenwidth()
            screen_h = self.root.winfo_screenheight()
            width = min(width, max(1040, screen_w - 120))
            height = min(height, max(760, screen_h - 160))
        except Exception:
            pass
        x = max(0, (self.root.winfo_screenwidth() - width) // 2)
        y = max(0, (self.root.winfo_screenheight() - height) // 2 - 16)
        self.root.geometry(f"{width}x{height}+{x}+{y}")
        self.root.minsize(1040, 760)
        self.root.configure(bg=BG)
        try:
            icon = resource_path(os.path.join("assets", "app.ico"))
            if os.path.isfile(icon):
                self.root.iconbitmap(default=icon)
        except tk.TclError:
            pass

    def _configure_styles(self) -> None:
        style = ttk.Style(self.root)
        try:
            style.theme_use("clam")
        except tk.TclError:
            pass
        style.configure(
            "Clip.Treeview",
            background=SURFACE,
            fieldbackground=SURFACE,
            foreground=TEXT,
            rowheight=31,
            font=(FONT, 9),
            borderwidth=0,
            relief="flat",
        )
        style.map(
            "Clip.Treeview",
            background=[("selected", ACCENT_SOFT)],
            foreground=[("selected", TEXT)],
        )
        style.configure(
            "Clip.Treeview.Heading",
            background="#F4F3FF",
            foreground="#344054",
            font=(FONT, 10, "bold"),
            relief="flat",
            padding=(10, 9),
            borderwidth=0,
        )
        style.map(
            "Clip.Treeview.Heading",
            background=[("active", "#E9E7FF")],
            foreground=[("active", ACCENT_DARK)],
        )
        style.configure(
            "Clip.TNotebook",
            background=SURFACE,
            borderwidth=0,
            tabmargins=(10, 6, 0, 0),
        )
        style.configure(
            "Clip.TNotebook.Tab",
            background="#F2F4F7",
            foreground=TEXT_SECONDARY,
            padding=(18, 9),
            font=(FONT, 10),
            borderwidth=0,
            focuscolor=SURFACE,
        )
        style.map(
            "Clip.TNotebook.Tab",
            background=[("selected", SURFACE), ("active", "#E9E7FF")],
            foreground=[("selected", ACCENT_DARK), ("active", ACCENT_DARK)],
            expand=[("selected", (0, 0, 0, 2))],
        )
        style.configure(
            "Clip.Horizontal.TProgressbar",
            troughcolor="#E4E7EC",
            background=ACCENT,
            bordercolor="#E4E7EC",
            lightcolor=ACCENT,
            darkcolor=ACCENT,
            thickness=6,
        )
        style.configure(
            "Clip.Vertical.TScrollbar",
            background="#D0D5DD",
            troughcolor=SURFACE,
            bordercolor=SURFACE,
            arrowcolor="#667085",
            relief="flat",
            width=12,
        )
        style.map("Clip.Vertical.TScrollbar", background=[("active", "#98A2B3")])
        style.configure(
            "Clip.TCombobox",
            fieldbackground=SURFACE,
            background=SURFACE,
            foreground=TEXT,
            arrowcolor=TEXT_SECONDARY,
            bordercolor=BORDER,
            lightcolor=BORDER,
            darkcolor=BORDER,
            padding=5,
        )
        style.map(
            "Clip.TCombobox",
            fieldbackground=[("readonly", SURFACE)],
            selectbackground=[("readonly", SURFACE)],
            selectforeground=[("readonly", TEXT)],
        )

    # ------------------------------------------------------------------ UI construction
    def _build_ui(self) -> None:
        self._build_header()
        self._build_footer()
        self.content = tk.Frame(self.root, bg=BG)
        self.content.pack(fill="both", expand=True)
        self._build_folder_bar(self.content)
        self._build_summary(self.content)
        self._build_panel(self.content)
        self.root.bind("<Control-o>", lambda _event: self.choose_folder())
        self.root.bind("<F5>", lambda _event: self.start_scan())
        self.root.bind("<Control-e>", lambda _event: self.export_csv_dialog())

    def _build_header(self) -> None:
        header = tk.Frame(self.root, bg=HEADER_BG, height=122)
        header.pack(fill="x")
        header.pack_propagate(False)

        # Small clock emblem drawn on a Canvas so the app has no external image dependency.
        emblem = tk.Canvas(header, width=54, height=54, bg=HEADER_BG, highlightthickness=0)
        emblem.pack(side="left", padx=(28, 14), pady=34)
        emblem.create_oval(4, 4, 50, 50, outline=ACCENT_LIGHT, width=3)
        emblem.create_line(27, 27, 27, 14, fill="#FFFFFF", width=3, capstyle="round")
        emblem.create_line(27, 27, 37, 33, fill=ACCENT_LIGHT, width=3, capstyle="round")
        emblem.create_oval(24, 24, 30, 30, fill="#FFFFFF", outline="")

        text_box = tk.Frame(header, bg=HEADER_BG)
        text_box.pack(side="left", pady=10)
        tk.Label(
            text_box, text="CLIP 工时统计", font=(FONT, 20, "bold"), fg="#FFFFFF", bg=HEADER_BG
        ).pack(anchor="w")
        tk.Label(
            text_box,
            text="只读解析 Clip Studio Paint 的 .clip 文件，汇总每个画布的累计有效工作时间",
            font=(FONT, 9),
            fg="#C7D2FE",
            bg=HEADER_BG,
        ).pack(anchor="w", pady=(4, 0))

        badge = tk.Label(
            header,
            text=f"v{APP_VERSION}",
            font=(FONT_NUM, 9, "bold"),
            fg="#E0E7FF",
            bg="#312E81",
            padx=10,
            pady=4,
        )
        badge.pack(side="right", padx=28)

        tk.Label(
            header,
            text="只读 · 离线",
            font=(FONT, 9),
            fg=ACCENT_LIGHT,
            bg=HEADER_BG,
        ).pack(side="right", padx=(0, 14))

    def _make_button(
        self,
        parent: tk.Widget,
        text: str,
        command,
        style: str = "secondary",
        width: Optional[int] = None,
    ) -> tk.Button:
        palette = {
            "primary": dict(bg=ACCENT, fg="#FFFFFF", activebackground=ACCENT_DARK, activeforeground="#FFFFFF"),
            "secondary": dict(bg=SURFACE, fg=TEXT, activebackground=ACCENT_SOFT, activeforeground=ACCENT_DARK),
            "ghost": dict(bg=BG, fg=TEXT_SECONDARY, activebackground="#E4E7EC", activeforeground=TEXT),
        }[style]
        options = dict(
            text=text,
            command=command,
            font=(FONT, 10, "bold" if style == "primary" else "normal"),
            relief="flat",
            bd=0,
            padx=14,
            pady=9,
            cursor="hand2",
            highlightthickness=1,
            highlightbackground=ACCENT if style == "primary" else (BORDER if style == "secondary" else BG),
            highlightcolor=ACCENT,
            disabledforeground="#98A2B3",
            **palette,
        )
        if width is not None:
            options["width"] = width
        button = tk.Button(parent, **options)
        button.bind("<Enter>", lambda _e: button.configure(bg=palette["activebackground"]) if str(button["state"]) != "disabled" else None)
        button.bind("<Leave>", lambda _e: button.configure(bg=palette["bg"]) if str(button["state"]) != "disabled" else None)
        return button

    def _build_folder_bar(self, parent: tk.Widget) -> None:
        bar = tk.Frame(parent, bg=BG)
        bar.pack(fill="x", padx=24, pady=(14, 10))
        tk.Label(bar, text="文件夹", font=(FONT, 10, "bold"), fg=TEXT, bg=BG).pack(side="left", padx=(0, 10))

        entry_wrap = tk.Frame(bar, bg=SURFACE, highlightbackground=BORDER, highlightcolor=ACCENT, highlightthickness=1, height=40)
        entry_wrap.pack(side="left", fill="x", expand=True)
        entry_wrap.pack_propagate(False)
        self.folder_entry = tk.Entry(
            entry_wrap,
            textvariable=self.folder_var,
            font=(FONT, 9),
            fg=TEXT,
            bg=SURFACE,
            insertbackground=ACCENT,
            relief="flat",
            bd=0,
        )
        self.folder_entry.pack(fill="both", expand=True, padx=12, pady=8)
        self.folder_entry.bind("<Return>", lambda _event: self.start_scan())

        self.choose_button = self._make_button(bar, "选择…", self.choose_folder, "secondary")
        self.choose_button.pack(side="left", padx=(10, 0))
        self.scan_button = self._make_button(bar, "开始统计", self.start_scan, "primary")
        self.scan_button.pack(side="left", padx=(8, 0))
        self.export_button = self._make_button(bar, "导出 CSV…", self.export_csv_dialog, "secondary")
        self.export_button.pack(side="left", padx=(8, 0))
        self.export_button.configure(state="disabled")

    def _make_card(self, parent: tk.Widget, bg: str, border: str) -> tk.Frame:
        return tk.Frame(parent, bg=bg, highlightbackground=border, highlightcolor=border, highlightthickness=1)

    def _build_summary(self, parent: tk.Widget) -> None:
        row = tk.Frame(parent, bg=BG)
        row.pack(fill="x", padx=24, pady=(2, 12))
        for i, weight in enumerate((6, 3, 4, 4)):
            row.grid_columnconfigure(i, weight=weight, uniform="cards")
        row.grid_rowconfigure(0, weight=1)

        # Primary accent card: total accumulated time
        total_card = self._make_card(row, ACCENT_DARK, ACCENT_DARK)
        total_card.grid(row=0, column=0, sticky="nsew", padx=(0, 6))
        total_card.grid_propagate(False)
        total_card.configure(height=124)
        inner = tk.Frame(total_card, bg=ACCENT_DARK)
        inner.pack(fill="both", expand=True, padx=20, pady=11)
        tk.Label(inner, text="累计工作时间", font=(FONT, 10), fg="#E0E7FF", bg=ACCENT_DARK).pack(anchor="w")
        self.total_value_label = tk.Label(inner, textvariable=self.total_value_var, font=(FONT_NUM, 26, "bold"), fg="#FFFFFF", bg=ACCENT_DARK)
        self.total_value_label.pack(anchor="w", pady=(2, 0))
        tk.Label(inner, textvariable=self.total_human_var, font=(FONT, 9), fg="#E0E7FF", bg=ACCENT_DARK).pack(anchor="w", pady=(2, 0))

        cards = [
            ("CLIP 文件总数", self.files_value_var, self.files_sub_var),
            ("平均工作时间", self.average_value_var, self.average_sub_var),
            ("最长单文件", self.max_value_var, self.max_sub_var),
        ]
        for offset, (label, value_var, sub_var) in enumerate(cards, start=1):
            card = self._make_card(row, SURFACE, BORDER)
            card.grid(row=0, column=offset, sticky="nsew", padx=(6, 0))
            card.grid_propagate(False)
            card.configure(height=124)
            inner = tk.Frame(card, bg=SURFACE)
            inner.pack(fill="both", expand=True, padx=20, pady=11)
            tk.Label(inner, text=label, font=(FONT, 10), fg=MUTED, bg=SURFACE).pack(anchor="w")
            tk.Label(inner, textvariable=value_var, font=(FONT_NUM, 25, "bold"), fg=TEXT, bg=SURFACE).pack(anchor="w", pady=(4, 2))
            sub = tk.Label(inner, textvariable=sub_var, font=(FONT, 9), fg=MUTED, bg=SURFACE, anchor="w")
            sub.pack(anchor="w", fill="x")
            if offset == 3:
                self.max_sub_label = sub

    def _make_tree(self, parent: tk.Widget, columns: tuple[str, ...]) -> tuple[tk.Frame, ttk.Treeview]:
        wrap = tk.Frame(parent, bg=SURFACE)
        tree = ttk.Treeview(wrap, columns=columns, show="headings", style="Clip.Treeview", selectmode="browse")
        scroll = ttk.Scrollbar(wrap, orient="vertical", command=tree.yview, style="Clip.Vertical.TScrollbar")
        tree.configure(yscrollcommand=scroll.set)
        tree.pack(side="left", fill="both", expand=True)
        scroll.pack(side="right", fill="y", padx=(0, 4), pady=4)
        return wrap, tree

    def _build_panel(self, parent: tk.Widget) -> None:
        panel = tk.Frame(parent, bg=SURFACE, highlightbackground=BORDER, highlightthickness=1)
        panel.pack(fill="both", expand=True, padx=24, pady=(0, 14))
        self.notebook = ttk.Notebook(panel, style="Clip.TNotebook")
        self.notebook.pack(fill="both", expand=True, padx=6, pady=(0, 4))

        # ---- file details tab
        self.file_tab = tk.Frame(self.notebook, bg=SURFACE)
        self.notebook.add(self.file_tab, text="  文件明细  ")
        toolbar = tk.Frame(self.file_tab, bg=SURFACE)
        toolbar.pack(fill="x", padx=12, pady=(10, 6))
        tk.Label(toolbar, text="筛选", font=(FONT, 9), fg=MUTED, bg=SURFACE).pack(side="left", padx=(2, 6))
        search_wrap = tk.Frame(toolbar, bg=SURFACE, highlightbackground=BORDER, highlightcolor=ACCENT, highlightthickness=1, height=32)
        search_wrap.pack(side="left")
        search_wrap.pack_propagate(False)
        self.search_entry = tk.Entry(
            search_wrap,
            textvariable=self.search_var,
            width=34,
            font=(FONT, 9),
            fg=TEXT,
            bg=SURFACE,
            insertbackground=ACCENT,
            relief="flat",
            bd=0,
        )
        self.search_entry.pack(fill="both", expand=True, padx=9, pady=5)
        self.match_label = tk.Label(toolbar, textvariable=self.match_var, font=(FONT, 9), fg=MUTED, bg=SURFACE)
        self.match_label.pack(side="left", padx=(12, 0))
        tk.Label(toolbar, text="单击列标题排序  ·  双击定位文件  ·  时间格式 时:分:秒.毫秒", font=(FONT, 9), fg="#98A2B3", bg=SURFACE).pack(side="right", padx=(0, 4))

        self.file_wrap, self.file_tree = self._make_tree(self.file_tab, FILE_COLUMNS)
        self.file_wrap.pack(fill="both", expand=True, padx=8, pady=(0, 8))
        headings = {
            "name": ("文件名", 330, "w"),
            "folder": ("所在文件夹", 240, "w"),
            "work": ("累计工作时间", 225, "center"),
            "modified": ("最后修改时间", 280, "center"),
            "status": ("状态", 96, "center"),
        }
        for col in FILE_COLUMNS:
            text, width, anchor = headings[col]
            self.file_tree.heading(col, text=text, anchor=anchor, command=lambda c=col: self.sort_files(c))
            self.file_tree.column(col, width=width, minwidth=80, anchor=anchor, stretch=(col in ("name", "folder")))
        self.file_tree.tag_configure("even", background=SURFACE)
        self.file_tree.tag_configure("odd", background=ROW_ALT)
        self.file_tree.tag_configure("error", foreground=DANGER)
        self.file_tree.tag_configure("no_record", foreground=WARNING)
        self.file_tree.bind("<Double-1>", self._on_file_double_click)

        # ---- folder aggregation tab
        self.folder_tab = tk.Frame(self.notebook, bg=SURFACE)
        self.notebook.add(self.folder_tab, text="  文件夹汇总  ")
        folder_toolbar = tk.Frame(self.folder_tab, bg=SURFACE)
        folder_toolbar.pack(fill="x", padx=12, pady=(10, 6))
        tk.Label(folder_toolbar, text="按文件所在的子文件夹分组统计；根目录指所选统计文件夹本身", font=(FONT, 9), fg=MUTED, bg=SURFACE).pack(side="left", padx=(2, 0))
        self.folder_wrap, self.folder_tree = self._make_tree(self.folder_tab, FOLDER_COLUMNS)
        self.folder_wrap.pack(fill="both", expand=True, padx=8, pady=(0, 8))
        folder_headings = {
            "folder": ("文件夹", 270, "w"),
            "files": ("文件数", 112, "center"),
            "recorded": ("已记录", 112, "center"),
            "total": ("累计工作时间", 225, "center"),
            "average": ("平均工作时间", 182, "center"),
            "share": ("占全部工时", 132, "center"),
        }
        for col in FOLDER_COLUMNS:
            text, width, anchor = folder_headings[col]
            self.folder_tree.heading(col, text=text, anchor=anchor, command=lambda c=col: self.sort_folders(c))
            self.folder_tree.column(col, width=width, minwidth=70, anchor=anchor, stretch=(col == "folder"))
        self.folder_tree.tag_configure("even", background=SURFACE)
        self.folder_tree.tag_configure("odd", background=ROW_ALT)
        self.folder_tree.tag_configure("total_row", font=(FONT, 10, "bold"), foreground=ACCENT_DARK, background="#F4F3FF")

        # ---- creation-time bar chart tab
        self.time_tab = tk.Frame(self.notebook, bg=SURFACE)
        self.notebook.add(self.time_tab, text="  时间图表  ")
        self._build_time_tab()

        self._refresh_headings()

    def _build_time_tab(self) -> None:
        controls = tk.Frame(self.time_tab, bg=SURFACE)
        controls.pack(fill="x", padx=12, pady=(8, 4))
        tk.Label(controls, text="创建时间", font=(FONT, 10, "bold"), fg=TEXT, bg=SURFACE).pack(side="left", padx=(2, 12))

        def mode_button(text: str, command) -> tk.Button:
            return tk.Button(
                controls,
                text=text,
                command=command,
                font=(FONT, 10),
                relief="flat",
                bd=0,
                padx=16,
                pady=6,
                cursor="hand2",
                highlightthickness=0,
            )

        self.year_mode_button = mode_button("按年统计", lambda: self.set_chart_mode("year"))
        self.year_mode_button.pack(side="left")
        self.month_mode_button = mode_button("按月统计", lambda: self.set_chart_mode("month"))
        self.month_mode_button.pack(side="left", padx=(4, 0))

        self.chart_year_label = tk.Label(controls, text="年份", font=(FONT, 10), fg=TEXT_SECONDARY, bg=SURFACE)
        self.year_combo = ttk.Combobox(
            controls,
            textvariable=self.chart_year_var,
            state="readonly",
            width=7,
            font=(FONT_NUM, 10),
            style="Clip.TCombobox",
            values=[],
        )
        self.year_combo.bind("<<ComboboxSelected>>", self._on_chart_year_changed)
        self.chart_year_label.pack(side="left", padx=(22, 6))
        self.year_combo.pack(side="left")
        # Start in year mode, so the month-mode year picker is hidden initially.
        self.chart_year_label.pack_forget()
        self.year_combo.pack_forget()

        self.chart_reset_button = tk.Button(
            controls,
            text="重置选择",
            command=self.reset_chart_selection,
            font=(FONT, 9),
            fg=ACCENT_DARK,
            bg=SURFACE,
            activeforeground=ACCENT_DARK,
            activebackground=ACCENT_SOFT,
            disabledforeground="#98A2B3",
            relief="flat",
            bd=0,
            padx=10,
            pady=6,
            cursor="hand2",
            highlightthickness=1,
            highlightbackground=BORDER,
        )
        self.chart_reset_button.pack(side="left", padx=(16, 0))
        self.chart_reset_button.configure(state="disabled")
        tk.Label(
            controls,
            text="点击柱子筛选周期 · 再次点击取消",
            font=(FONT, 9),
            fg="#98A2B3",
            bg=SURFACE,
        ).pack(side="right", padx=(0, 4))

        scope = tk.Frame(self.time_tab, bg="#F8FAFC", highlightbackground=BORDER, highlightthickness=1)
        scope.pack(fill="x", padx=12, pady=(0, 4))
        left = tk.Frame(scope, bg="#F8FAFC")
        left.pack(side="left", fill="x", expand=True, padx=16, pady=8)
        tk.Label(left, textvariable=self.chart_scope_title_var, font=(FONT, 12, "bold"), fg=TEXT, bg="#F8FAFC", anchor="w").pack(anchor="w")
        tk.Label(left, textvariable=self.chart_scope_sub_var, font=(FONT, 9), fg=MUTED, bg="#F8FAFC", anchor="w").pack(anchor="w", pady=(2, 0))

        metrics = tk.Frame(scope, bg="#F8FAFC")
        metrics.pack(side="right", padx=10, pady=6)

        def metric_block(caption_var, value_var, value_fg=TEXT, value_size=17):
            block = tk.Frame(metrics, bg="#F8FAFC")
            block.pack(side="left", padx=10)
            tk.Label(block, textvariable=caption_var, font=(FONT, 9), fg=MUTED, bg="#F8FAFC", anchor="w").pack(anchor="w")
            tk.Label(block, textvariable=value_var, font=(FONT_NUM, value_size, "bold"), fg=value_fg, bg="#F8FAFC", anchor="w").pack(anchor="w", pady=(2, 0))
            return block

        metric_block(self.chart_total_caption_var, self.chart_total_var, ACCENT_DARK, 15)
        self.chart_avg_caption_var = tk.StringVar(value="平均工时/文件")
        self.chart_avg_block = metric_block(self.chart_avg_caption_var, self.chart_avg_var, TEXT, 14)

        chart_holder = tk.Frame(self.time_tab, bg=SURFACE)
        chart_holder.pack(fill="both", expand=True, padx=8, pady=(0, 6))
        self.bar_chart = BarChart(chart_holder, on_select=self._on_chart_bar_clicked, height=320)
        self.bar_chart.pack(fill="both", expand=True)
        self._update_chart_mode_buttons()

    def _build_footer(self) -> None:
        footer = tk.Frame(self.root, bg="#E9ECF3", height=34)
        footer.pack(side="bottom", fill="x")
        footer.pack_propagate(False)
        self.progress = ttk.Progressbar(footer, style="Clip.Horizontal.TProgressbar", mode="determinate", length=170)
        self.progress.pack(side="left", padx=(24, 12), pady=14)
        self.status_label = tk.Label(footer, textvariable=self.status_var, font=(FONT, 9), fg=TEXT_SECONDARY, bg="#E9ECF3", anchor="w")
        self.status_label.pack(side="left", fill="x", expand=True)
        tk.Label(footer, text="数据仅在本机读取，不上传任何文件", font=(FONT, 9), fg=MUTED, bg="#E9ECF3").pack(side="right", padx=24)

    # ------------------------------------------------------------------ scanning
    def choose_folder(self) -> None:
        if self.scanning:
            return
        current = self.folder_var.get().strip()
        initial = current if os.path.isdir(current) else os.path.expanduser("~")
        chosen = filedialog.askdirectory(parent=self.root, title="选择要统计的文件夹", initialdir=initial, mustexist=True)
        if chosen:
            self.folder_var.set(os.path.normpath(chosen))
            self.start_scan()

    def start_scan(self) -> None:
        if self.scanning:
            return
        folder = self.folder_var.get().strip().strip('"')
        if not folder:
            messagebox.showwarning("未选择文件夹", "请先选择或输入要统计的文件夹路径。", parent=self.root)
            return
        folder = os.path.abspath(os.path.expanduser(folder))
        if not os.path.isdir(folder):
            messagebox.showwarning("找不到文件夹", f"这个文件夹不存在或当前无法访问：\n\n{folder}", parent=self.root)
            return
        self.folder_var.set(folder)
        try:
            self.folder_entry.xview_moveto(1.0)
        except tk.TclError:
            pass
        self.scanning = True
        self.scan_started_at = time.perf_counter()
        self.scan_folder_path = folder
        self.cancel_event.clear()
        while not self.messages.empty():
            try:
                self.messages.get_nowait()
            except queue.Empty:
                break
        self._set_busy(True)
        self.progress.configure(value=0, maximum=100)
        self.status_var.set("正在查找 .clip 文件…")
        self.records = []
        self.folder_rows = []
        self.total_ms = 0
        self._clear_tree(self.file_tree)
        self._clear_tree(self.folder_tree)
        self.match_var.set("")
        self._reset_cards_loading()
        self.refresh_time_chart(reset=True)
        worker = threading.Thread(target=self._scan_worker, args=(folder,), daemon=True)
        worker.start()
        self._poll_job = self.root.after(50, self._poll_messages)

    def _scan_worker(self, folder: str) -> None:
        try:
            def on_progress(done: int, total: int, path: str) -> None:
                self.messages.put(("progress", done, total, path))

            records = scan_folder(folder, progress=on_progress, should_cancel=self.cancel_event.is_set)
            elapsed = time.perf_counter() - self.scan_started_at
            self.messages.put(("done", records, elapsed, self.cancel_event.is_set()))
        except Exception as exc:
            self.messages.put(("fatal", str(exc)))

    def _poll_messages(self) -> None:
        self._poll_job = None
        finished = False
        try:
            while True:
                message = self.messages.get_nowait()
                kind = message[0]
                if kind == "progress":
                    _, done, total, path = message
                    self.progress.configure(value=(done / total * 100.0) if total else 0, maximum=100)
                    self.status_var.set(f"正在读取 {done}/{total}  ·  {truncate_text(os.path.basename(path), 48)}")
                elif kind == "done":
                    _, records, elapsed, cancelled = message
                    self.scanning = False
                    finished = True
                    self._finish_scan(records, elapsed, cancelled)
                elif kind == "fatal":
                    self.scanning = False
                    finished = True
                    self._set_busy(False)
                    self.status_var.set("扫描失败")
                    messagebox.showerror("扫描失败", str(message[1]), parent=self.root)
        except queue.Empty:
            pass
        if not finished and self.scanning:
            self._poll_job = self.root.after(50, self._poll_messages)

    def _finish_scan(self, records: list[ClipResult], elapsed: float, cancelled: bool) -> None:
        self.records = records
        self.folder_rows = group_by_folder(records)
        summary = summarize(records)
        self.total_ms = summary.total_ms
        self._set_busy(False)
        if cancelled:
            self.status_var.set(f"已停止扫描 · 已读取 {summary.total_files} 个文件")
            self.progress.configure(value=0)
        else:
            self.progress.configure(value=100)
            if not records:
                self.status_var.set(f"未找到任何 .clip 文件 · 耗时 {elapsed:.2f} 秒")
            else:
                tail = ""
                if summary.error_files:
                    tail += f" · {summary.error_files} 个读取失败"
                if summary.no_record_files:
                    tail += f" · {summary.no_record_files} 个未记录工时"
                self.status_var.set(
                    f"统计完成 · {summary.total_files} 个 .clip 文件 · 耗时 {elapsed:.2f} 秒{tail}"
                )
        self.export_button.configure(state="normal" if records else "disabled")
        self._update_cards(summary)
        self.refresh_file_table()
        self.refresh_folder_table()
        self.refresh_time_chart(reset=True)
        if not records and not cancelled:
            messagebox.showinfo("没有找到文件", f"所选文件夹及其子文件夹中没有 .clip 文件：\n\n{self.scan_folder_path}", parent=self.root)

    def _set_busy(self, busy: bool) -> None:
        self.scan_button.configure(text="统计中…" if busy else "开始统计", state="disabled" if busy else "normal")
        self.choose_button.configure(state="disabled" if busy else "normal")
        self.folder_entry.configure(state="disabled" if busy else "normal")
        self.export_button.configure(state="disabled")
        if not busy:
            self.export_button.configure(state="normal" if self.records else "disabled")

    def _reset_cards_loading(self) -> None:
        self._set_total_value("…")
        self.total_human_var.set("正在读取文件，请稍候")
        self.files_value_var.set("…")
        self.files_sub_var.set("正在扫描")
        self.average_value_var.set("…")
        self.average_sub_var.set("每个有效文件")
        self.max_value_var.set("…")
        self.max_sub_var.set("最长单文件")

    def _set_total_value(self, text: str) -> None:
        self.total_value_var.set(text)
        # Keep the headline number inside its card at any display scaling and
        # for very large totals by measuring the real rendered font width.
        try:
            self.root.update_idletasks()
            available = self.total_value_label.master.winfo_width()
        except tk.TclError:
            available = 380
        if available <= 1:
            available = 380
        chosen = 16
        for size in range(26, 15, -1):
            probe = tkfont.Font(root=self.root, family=FONT_NUM, size=size, weight="bold")
            if probe.measure(text) <= available - 6:
                chosen = size
                break
        self.total_value_label.configure(font=(FONT_NUM, chosen, "bold"))

    def _update_cards(self, summary) -> None:
        if summary.total_files == 0:
            self._set_total_value("0:00:00.000")
            self.total_human_var.set("未找到 .clip 文件")
            self.files_value_var.set("0")
            self.files_sub_var.set("等待扫描")
            self.average_value_var.set("—")
            self.average_sub_var.set("每个有效文件")
            self.max_value_var.set("—")
            self.max_sub_var.set("最长单文件")
            return
        self._set_total_value(format_detailed(summary.total_ms))
        self.total_human_var.set(format_human(summary.total_ms))
        self.files_value_var.set(str(summary.total_files))
        parts = [f"已记录 {summary.recorded_files}"]
        if summary.no_record_files:
            parts.append(f"未记录 {summary.no_record_files}")
        if summary.error_files:
            parts.append(f"失败 {summary.error_files}")
        self.files_sub_var.set(" · ".join(parts))
        if summary.recorded_files:
            self.average_value_var.set(format_hms(round(summary.average_ms)))
            self.average_sub_var.set(f"基于 {summary.recorded_files} 个有效文件")
            self.max_value_var.set(format_hms(summary.max_ms))
            self.max_sub_var.set("最长：" + truncate_text(summary.max_file, 24))
        else:
            self.average_value_var.set("—")
            self.average_sub_var.set("没有有效记录")
            self.max_value_var.set("—")
            self.max_sub_var.set("没有有效记录")

    # ------------------------------------------------------------------ tables
    @staticmethod
    def _clear_tree(tree: ttk.Treeview) -> None:
        children = tree.get_children()
        if children:
            tree.delete(*children)

    def _on_search_changed(self, *_args) -> None:
        if hasattr(self, "file_tree"):
            self.refresh_file_table()

    def _refresh_headings(self) -> None:
        file_labels = {"name": "文件名", "folder": "所在文件夹", "work": "累计工作时间", "modified": "最后修改时间", "status": "状态"}
        for col, label in file_labels.items():
            arrow = ""
            if col == self.file_sort_column and self.records:
                arrow = "  ▼" if self.file_sort_desc else "  ▲"
            self.file_tree.heading(col, text=label + arrow)
        folder_labels = {"folder": "文件夹", "files": "文件数", "recorded": "已记录", "total": "累计工作时间", "average": "平均工作时间", "share": "占全部工时"}
        for col, label in folder_labels.items():
            arrow = ""
            if col == self.folder_sort_column and self.folder_rows:
                arrow = "  ▼" if self.folder_sort_desc else "  ▲"
            self.folder_tree.heading(col, text=label + arrow)

    def sort_files(self, column: str) -> None:
        if column == self.file_sort_column:
            self.file_sort_desc = not self.file_sort_desc
        else:
            self.file_sort_column = column
            self.file_sort_desc = column in ("work", "modified")
        self._refresh_headings()
        self.refresh_file_table()

    def sort_folders(self, column: str) -> None:
        if column == self.folder_sort_column:
            self.folder_sort_desc = not self.folder_sort_desc
        else:
            self.folder_sort_column = column
            self.folder_sort_desc = column in ("files", "recorded", "total", "average", "share")
        self._refresh_headings()
        self.refresh_folder_table()

    @staticmethod
    def _file_sort_key(record: ClipResult, column: str):
        if column == "name":
            return (record.filename.casefold(), record.folder.casefold())
        if column == "folder":
            return (record.folder_display.casefold(), record.filename.casefold())
        if column == "work":
            return (0 if record.status == STATUS_ERROR else 1, record.work_ms if record.work_ms is not None else -1)
        if column == "modified":
            return record.modified_ns if record.modified_ns else -1
        if column == "status":
            order = {STATUS_OK: 0, STATUS_NO_RECORD: 1, STATUS_ERROR: 2}
            return order.get(record.status, 3)
        return 0

    def refresh_file_table(self) -> None:
        if not hasattr(self, "file_tree"):
            return
        self._clear_tree(self.file_tree)
        if not self.records:
            self.match_var.set("")
            return
        query = self.search_var.get().strip().casefold()
        rows = self.records
        if query:
            rows = [r for r in rows if query in r.filename.casefold() or query in r.folder.casefold()]
            self.match_var.set(f"匹配 {len(rows)} / {len(self.records)} 个文件")
        else:
            self.match_var.set(f"共 {len(rows)} 个文件")
        rows = sorted(rows, key=lambda r: self._file_sort_key(r, self.file_sort_column), reverse=self.file_sort_desc)
        for index, record in enumerate(rows):
            tags = ["even" if index % 2 == 0 else "odd"]
            if record.status == STATUS_ERROR:
                tags.append("error")
            elif record.status == STATUS_NO_RECORD:
                tags.append("no_record")
            work_text = format_detailed(record.work_ms) if record.status == STATUS_OK else "—"
            self.file_tree.insert(
                "",
                "end",
                iid=f"record-{index}",
                values=(
                    record.filename,
                    record.folder_display,
                    work_text,
                    record.modified_text or "—",
                    STATUS_LABELS.get(record.status, record.status),
                ),
                tags=tuple(tags),
            )
        self._refresh_headings()
        if not rows and query:
            self.status_var.set(f"没有匹配“{self.search_var.get().strip()}”的文件，按退格键清除筛选")
        elif not query and self.records:
            pass

    def refresh_folder_table(self) -> None:
        if not hasattr(self, "folder_tree"):
            return
        self._clear_tree(self.folder_tree)
        if not self.folder_rows:
            self._refresh_headings()
            return
        rows = list(self.folder_rows)
        reverse = self.folder_sort_desc

        def key(row: FolderSummary):
            if self.folder_sort_column in ("folder",):
                return row.folder.casefold()
            if self.folder_sort_column == "files":
                return (row.files, row.total_ms)
            if self.folder_sort_column == "recorded":
                return (row.recorded_files, row.total_ms)
            if self.folder_sort_column == "average":
                return (row.average_ms, row.total_ms)
            if self.folder_sort_column == "share":
                return row.total_ms
            return (row.total_ms, row.files)

        rows.sort(key=key, reverse=reverse)
        if self.folder_sort_column == "folder" and reverse:
            rows.sort(key=lambda row: row.folder.casefold(), reverse=True)
        for index, row in enumerate(rows):
            share = (row.total_ms / self.total_ms * 100.0) if self.total_ms else 0.0
            self.folder_tree.insert(
                "",
                "end",
                iid=f"folder-{index}",
                values=(
                    "（根目录）" if row.folder in ("", ".") else row.folder,
                    row.files,
                    row.recorded_files,
                    format_detailed(row.total_ms),
                    format_hms(round(row.average_ms)) if row.recorded_files else "—",
                    f"{share:.1f}%",
                ),
                tags=("even" if index % 2 == 0 else "odd",),
            )
        if rows:
            self.folder_tree.insert(
                "",
                "end",
                iid="folder-total",
                values=(
                    f"合计（{len(rows)} 个文件夹）",
                    sum(r.files for r in rows),
                    sum(r.recorded_files for r in rows),
                    format_detailed(self.total_ms),
                    "—",
                    "100.0%" if self.total_ms else "0.0%",
                ),
                tags=("total_row",),
            )
        self._refresh_headings()

    # ------------------------------------------------------------------ creation-time bar chart
    def _update_chart_mode_buttons(self) -> None:
        for button, mode in ((self.year_mode_button, "year"), (self.month_mode_button, "month")):
            if self.chart_mode == mode:
                button.configure(bg=ACCENT, fg="#FFFFFF", activebackground=ACCENT_DARK, activeforeground="#FFFFFF")
            else:
                button.configure(bg="#F2F4F7", fg=TEXT_SECONDARY, activebackground=ACCENT_SOFT, activeforeground=ACCENT_DARK)

    def set_chart_mode(self, mode: str) -> None:
        if mode not in ("year", "month") or mode == self.chart_mode:
            return
        self.chart_mode = mode
        self.chart_selected = None
        self._update_chart_mode_buttons()
        if mode == "month":
            self.chart_year_label.pack(side="left", padx=(22, 6), before=self.chart_reset_button)
            self.year_combo.pack(side="left", before=self.chart_reset_button)
        else:
            self.chart_year_label.pack_forget()
            self.year_combo.pack_forget()
        self.refresh_time_chart()

    def _on_chart_year_changed(self, _event=None) -> None:
        if self.chart_mode == "month":
            self.chart_selected = None
            self.refresh_time_chart()

    def _on_chart_bar_clicked(self, index: int) -> None:
        if not (0 <= index < len(self.chart_buckets)):
            return
        self.chart_selected = None if self.chart_selected == index else index
        self.bar_chart.set_selected(self.chart_selected)
        self._update_chart_scope()
        self._update_chart_reset_button()

    def reset_chart_selection(self) -> None:
        if self.chart_selected is None:
            return
        self.chart_selected = None
        if hasattr(self, "bar_chart"):
            self.bar_chart.set_selected(None)
        self._update_chart_scope()
        self._update_chart_reset_button()

    def _update_chart_reset_button(self) -> None:
        if hasattr(self, "chart_reset_button"):
            self.chart_reset_button.configure(state="normal" if self.chart_selected is not None else "disabled")

    def refresh_time_chart(self, reset: bool = False) -> None:
        """Recompute creation-time buckets and redraw the independent chart page."""
        if not hasattr(self, "bar_chart"):
            return
        if reset:
            self.chart_selected = None
            self.chart_years = available_creation_years(self.records)
            year_values = [str(year) for year in self.chart_years]
            self.year_combo.configure(values=year_values)
            if self.chart_year_var.get() not in year_values:
                self.chart_year_var.set(year_values[0] if year_values else "")
        if self.chart_mode == "year":
            self.chart_buckets = aggregate_by_year(self.records)
        else:
            selected_year = self.chart_year_var.get().strip()
            if selected_year:
                try:
                    self.chart_buckets = aggregate_by_month(self.records, int(selected_year))
                except ValueError:
                    self.chart_buckets = []
            else:
                self.chart_buckets = []
        if self.chart_selected is not None and not (0 <= self.chart_selected < len(self.chart_buckets)):
            self.chart_selected = None
        self.bar_chart.set_data(self.chart_buckets, self.chart_mode, self.chart_selected)
        self._update_chart_scope()
        self._update_chart_reset_button()

    @staticmethod
    def _bucket_counts_text(buckets: list[TimeBucket]) -> str:
        files = sum(b.files for b in buckets)
        recorded = sum(b.recorded_files for b in buckets)
        no_record = sum(b.no_record_files for b in buckets)
        errors = sum(b.error_files for b in buckets)
        parts = [f"{files} 个文件"]
        if recorded != files:
            parts.append(f"已记录 {recorded}")
        if no_record:
            parts.append(f"未记录 {no_record}")
        if errors:
            parts.append(f"读取失败 {errors}")
        return " · ".join(parts)

    def _update_chart_scope(self) -> None:
        if not self.chart_buckets:
            self.chart_scope_title_var.set("暂无创建时间数据")
            self.chart_scope_sub_var.set(
                "当前扫描结果中没有可用的创建时间信息" if self.records else "请选择包含 .clip 文件的文件夹并开始统计"
            )
            self.chart_total_caption_var.set("累计工作时间")
            self.chart_total_var.set("—")
            self.chart_avg_var.set("—")
            return
        buckets = self.chart_buckets
        selected_bucket = buckets[self.chart_selected] if self.chart_selected is not None else None
        display = [selected_bucket] if selected_bucket is not None else buckets
        counts_text = self._bucket_counts_text(display)
        if self.chart_mode == "year":
            if selected_bucket is not None:
                title = f"{selected_bucket.year}年"
                subtitle = f"按文件创建时间 · 仅统计该年度 · {counts_text}"
                caption = "所选年度累计工时"
            else:
                title = "全部年份 · 按年统计"
                subtitle = f"按文件创建时间 · 按年度汇总 · {len(buckets)} 个年度 · {counts_text}"
                caption = "全部年度累计工时"
        else:
            year = buckets[0].year
            if selected_bucket is not None:
                title = f"{selected_bucket.year}年{selected_bucket.month}月"
                subtitle = f"按文件创建时间 · 仅统计该月份 · {counts_text}"
                caption = "所选月份累计工时"
            else:
                active_months = sum(1 for bucket in buckets if bucket.files > 0)
                title = f"{year}年 · 按月统计"
                subtitle = f"按文件创建时间 · 仅统计 {year} 年 · {active_months} 个月有工时 · {counts_text}"
                caption = f"{year} 年累计工时"
        total_ms = sum(bucket.total_ms for bucket in display)
        files = sum(bucket.files for bucket in display)
        recorded = sum(bucket.recorded_files for bucket in display)
        self.chart_scope_title_var.set(title)
        self.chart_scope_sub_var.set(subtitle)
        self.chart_total_caption_var.set(caption)
        self.chart_total_var.set(format_detailed(total_ms))
        self.chart_avg_var.set(format_detailed(round(total_ms / recorded)) if recorded else "—")

    def _on_file_double_click(self, event) -> None:
        row_id = self.file_tree.identify_row(event.y)
        if not row_id or not row_id.startswith("record-"):
            return
        try:
            index = int(row_id.split("-", 1)[1])
        except ValueError:
            return
        # Resolve through the same filtered/sorted list used for display.
        query = self.search_var.get().strip().casefold()
        rows = self.records
        if query:
            rows = [r for r in rows if query in r.filename.casefold() or query in r.folder.casefold()]
        rows = sorted(rows, key=lambda r: self._file_sort_key(r, self.file_sort_column), reverse=self.file_sort_desc)
        if index >= len(rows):
            return
        path = rows[index].path
        self._reveal_in_explorer(path)

    def _reveal_in_explorer(self, path: str) -> None:
        if not os.path.exists(path):
            messagebox.showwarning("文件不存在", f"找不到该文件：\n{path}", parent=self.root)
            return
        try:
            subprocess.Popen(["explorer", "/select,", os.path.normpath(path)])
        except OSError as exc:
            messagebox.showerror("无法打开资源管理器", str(exc), parent=self.root)

    # ------------------------------------------------------------------ export
    def export_csv_dialog(self) -> None:
        if self.scanning or not self.records:
            return
        folder_name = os.path.basename(self.scan_folder_path.rstrip("\\/")) or "CLIP"
        initial_name = f"CLIP工作时间统计_{folder_name}.csv"
        chosen = filedialog.asksaveasfilename(
            parent=self.root,
            title="导出工作时间明细",
            initialdir=self.scan_folder_path if os.path.isdir(self.scan_folder_path) else os.path.expanduser("~"),
            initialfile=initial_name,
            defaultextension=".csv",
            filetypes=[("CSV 文件（Excel 可直接打开）", "*.csv"), ("所有文件", "*.*")],
        )
        if not chosen:
            return
        try:
            export_csv(self.records, chosen)
        except OSError as exc:
            messagebox.showerror("导出失败", f"无法写入文件：\n{chosen}\n\n{exc}", parent=self.root)
            return
        self.status_var.set(f"已导出 {len(self.records)} 条文件记录  ·  {chosen}")
        if messagebox.askyesno("导出成功", f"已导出 {len(self.records)} 条文件记录到：\n\n{chosen}\n\n是否打开所在文件夹？", parent=self.root):
            try:
                subprocess.Popen(["explorer", "/select,", os.path.normpath(chosen)])
            except OSError:
                pass

    # ------------------------------------------------------------------ lifecycle
    def _on_close(self) -> None:
        self.cancel_event.set()
        if self._poll_job is not None:
            try:
                self.root.after_cancel(self._poll_job)
            except tk.TclError:
                pass
        self.root.destroy()


def main() -> int:
    enable_dpi_awareness()
    root = tk.Tk()
    initial = DEFAULT_FOLDER
    args = [arg for arg in sys.argv[1:] if not arg.startswith("-")]
    if args:
        initial = args[0]
    ClipWorkTimeApp(root, initial_folder=initial)
    root.mainloop()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
