"""Dependency-free interactive bar chart drawn on a Tkinter Canvas."""
from __future__ import annotations

import math
import tkinter as tk
import tkinter.font as tkfont
from typing import Callable, Optional

from .core import TimeBucket, format_detailed, format_hms

FONT = "Microsoft YaHei UI"
FONT_NUM = "Segoe UI"

CANVAS_BG = "#FFFFFF"
TEXT = "#101828"
TEXT_SECONDARY = "#475467"
MUTED = "#667085"
GRID = "#EAECF0"
BASELINE = "#D0D5DD"
ACCENT = "#4F46E5"
ACCENT_SOFT = "#6366F1"
HOVER = "#4338CA"
DIM = "#A5B4FC"
SELECTED = "#F59E0B"
TOOLTIP_BG = "#101828"


def _nice_step(raw: float) -> float:
    """Return a visually pleasant axis step at least as large as raw."""
    if raw <= 0 or not math.isfinite(raw):
        return 1.0
    exponent = 10 ** math.floor(math.log10(raw))
    fraction = raw / exponent
    for candidate in (1.0, 1.25, 1.5, 2.0, 2.5, 3.0, 4.0, 5.0, 6.0, 8.0, 10.0):
        if fraction <= candidate + 1e-12:
            return candidate * exponent
    return 10.0 * exponent


def _format_number(value: float) -> str:
    if abs(value - round(value)) < 1e-9:
        return str(int(round(value)))
    return f"{value:.2f}".rstrip("0").rstrip(".")


def compact_duration(ms: int) -> str:
    """Compact label for a bar top, e.g. '102.3h', '45.2m', '12.5s'."""
    if ms <= 0:
        return "0h"
    if ms >= 3_600_000:
        return f"{ms / 3_600_000:.1f}h"
    if ms >= 60_000:
        return f"{ms / 60_000:.1f}m"
    return f"{ms / 1000:.1f}s"


class BarChart(tk.Canvas):
    """A responsive, interactive bar chart for TimeBucket data."""

    def __init__(self, parent: tk.Widget, on_select: Optional[Callable[[int], None]] = None, **kwargs):
        super().__init__(parent, bg=CANVAS_BG, highlightthickness=0, bd=0, **kwargs)
        self.on_select = on_select
        self.buckets: list[TimeBucket] = []
        self.mode = "year"
        self.selected_index: Optional[int] = None
        self.hover_index: Optional[int] = None
        self._slots: list[tuple[float, float]] = []
        self._pointer: tuple[int, int] = (0, 0)
        self._tooltip_bbox: Optional[tuple[float, float, float, float]] = None
        self._font_axis = tkfont.Font(root=self, family=FONT_NUM, size=9)
        self._font_x = tkfont.Font(root=self, family=FONT, size=10)
        self._font_x_bold = tkfont.Font(root=self, family=FONT, size=10, weight="bold")
        self._font_value = tkfont.Font(root=self, family=FONT_NUM, size=9, weight="bold")
        self._font_unit = tkfont.Font(root=self, family=FONT, size=9)
        self._font_empty = tkfont.Font(root=self, family=FONT, size=11)
        self._font_empty_bold = tkfont.Font(root=self, family=FONT, size=13, weight="bold")
        self._font_tip_title = tkfont.Font(root=self, family=FONT, size=10, weight="bold")
        self._font_tip = tkfont.Font(root=self, family=FONT, size=9)
        self.bind("<Configure>", self._on_configure)
        self.bind("<Motion>", self._on_motion)
        self.bind("<Leave>", self._on_leave)
        self.bind("<Button-1>", self._on_click)

    # ------------------------------------------------------------------ public API
    def set_data(self, buckets: list[TimeBucket], mode: str, selected_index: Optional[int] = None) -> None:
        self.buckets = list(buckets)
        self.mode = mode
        self.selected_index = selected_index
        self.hover_index = None
        self.configure(cursor="")
        self.redraw()

    def set_selected(self, index: Optional[int]) -> None:
        self.selected_index = index
        self.redraw()

    # ------------------------------------------------------------------ events
    def _on_configure(self, _event=None) -> None:
        self.redraw()

    def _on_motion(self, event) -> None:
        index = self._index_at(event.x, event.y)
        if index != self.hover_index:
            self.hover_index = index
            self._pointer = (event.x, event.y)
            self.configure(cursor="hand2" if index is not None else "")
            self.redraw()
        else:
            self._pointer = (event.x, event.y)

    def _on_leave(self, _event=None) -> None:
        if self.hover_index is not None:
            self.hover_index = None
            self.configure(cursor="")
            self.redraw()

    def _on_click(self, event) -> None:
        index = self._index_at(event.x, event.y)
        if index is not None and self.on_select is not None:
            self.on_select(index)

    def _index_at(self, x: int, y: int) -> Optional[int]:
        if not self._slots:
            return None
        width = self.winfo_width()
        height = self.winfo_height()
        # Allow hovering/clicking anywhere vertically in the plot or its value labels.
        if y < 28 or y > height - 26 or x < 0 or x > width:
            return None
        for index, (x0, x1) in enumerate(self._slots):
            if x0 <= x <= x1:
                return index
        return None

    # ------------------------------------------------------------------ drawing helpers
    @staticmethod
    def _arc_points(cx: float, cy: float, r: float, start_deg: float, end_deg: float, steps: int = 5):
        points = []
        for step in range(steps + 1):
            angle = math.radians(start_deg + (end_deg - start_deg) * step / steps)
            points.append((cx + r * math.cos(angle), cy + r * math.sin(angle)))
        return points

    def _rounded_rect(self, x0: float, y0: float, x1: float, y1: float, r: float, fill: str):
        r = max(0.0, min(r, (x1 - x0) / 2.0, (y1 - y0) / 2.0))
        if r <= 0:
            return self.create_rectangle(x0, y0, x1, y1, fill=fill, outline="")
        points = []
        points += self._arc_points(x1 - r, y0 + r, r, -90, 0)
        points += self._arc_points(x1 - r, y1 - r, r, 0, 90)
        points += self._arc_points(x0 + r, y1 - r, r, 90, 180)
        points += self._arc_points(x0 + r, y0 + r, r, 180, 270)
        flat = [coord for point in points for coord in point]
        return self.create_polygon(flat, fill=fill, outline="", smooth=False)

    def _rounded_top_bar(self, x0: float, y0: float, x1: float, y1: float, r: float, fill: str):
        height = y1 - y0
        if height <= 0.4:
            return None
        r = max(0.0, min(r, (x1 - x0) / 2.0, height))
        points = []
        points += self._arc_points(x1 - r, y0 + r, r, -90, 0)
        points.append((x1, y1))
        points.append((x0, y1))
        points += self._arc_points(x0 + r, y0 + r, r, 180, 270)
        flat = [coord for point in points for coord in point]
        return self.create_polygon(flat, fill=fill, outline="", smooth=False)

    # ------------------------------------------------------------------ rendering
    def redraw(self) -> None:
        self.delete("all")
        self._slots = []
        self._tooltip_bbox = None
        width = self.winfo_width()
        height = self.winfo_height()
        if width < 80 or height < 80:
            return
        if not self.buckets:
            self._draw_empty(width, height)
            return

        left, right, top, bottom = 82.0, 36.0, 48.0, 58.0
        plot_w = max(10.0, width - left - right)
        plot_h = max(10.0, height - top - bottom)
        baseline_y = top + plot_h

        max_ms = max(b.total_ms for b in self.buckets)
        if max_ms >= 3_600_000:
            divisor, suffix, unit_label = 3_600_000.0, "h", "累计工作时间（小时）"
        elif max_ms >= 60_000:
            divisor, suffix, unit_label = 60_000.0, "m", "累计工作时间（分钟）"
        elif max_ms > 0:
            divisor, suffix, unit_label = 1000.0, "s", "累计工作时间（秒）"
        else:
            divisor, suffix, unit_label = 3_600_000.0, "h", "累计工作时间（小时）"

        max_units = max_ms / divisor
        if max_ms <= 0:
            step = 1.0
            axis_max = 4.0
        else:
            step = _nice_step(max_units / 4.5)
            axis_max = math.ceil(max_units / step - 1e-12) * step
            if axis_max <= 0:
                axis_max = step
        tick_count = int(round(axis_max / step))

        # Y axis unit and grid lines.
        self.create_text(left, 17, text=unit_label, anchor="w", font=self._font_unit, fill=MUTED)
        for tick in range(tick_count + 1):
            value = tick * step
            y = baseline_y - (value / axis_max) * plot_h
            if tick == 0:
                self.create_line(left, y, left + plot_w, y, fill=BASELINE, width=1)
            else:
                self.create_line(left, y, left + plot_w, y, fill=GRID, width=1, dash=(3, 4))
            label = f"{_format_number(value)}{suffix}"
            self.create_text(left - 12, y, text=label, anchor="e", font=self._font_axis, fill=MUTED)

        # Bars.
        count = len(self.buckets)
        slot = plot_w / count
        bar_w = min(76.0, max(12.0, slot * 0.56))
        if count == 1:
            bar_w = min(96.0, max(46.0, slot * 0.22))
        for index, bucket in enumerate(self.buckets):
            center_x = left + slot * (index + 0.5)
            self._slots.append((left + slot * index, left + slot * (index + 1)))
            x0 = center_x - bar_w / 2.0
            x1 = center_x + bar_w / 2.0
            value_units = bucket.total_ms / divisor
            bar_h = (value_units / axis_max) * plot_h if axis_max else 0.0
            y0 = baseline_y - bar_h

            selected = index == self.selected_index
            hovered = index == self.hover_index
            if selected:
                color = SELECTED
            elif self.selected_index is not None:
                color = HOVER if hovered else DIM
            else:
                color = HOVER if hovered else ACCENT_SOFT

            if bucket.total_ms > 0:
                self._rounded_top_bar(x0, y0, x1, baseline_y, 9.0, color)
                value_label = compact_duration(bucket.total_ms)
                label_color = "#B45309" if selected else TEXT_SECONDARY
                self.create_text(center_x, y0 - 11, text=value_label, anchor="s", font=self._font_value, fill=label_color)
            else:
                value_label = "0"
                self.create_text(center_x, baseline_y - 9, text=value_label, anchor="s", font=self._font_value, fill="#98A2B3")

            x_label = bucket.label
            label_color = "#B45309" if selected else (ACCENT if hovered else TEXT_SECONDARY)
            if bucket.files == 0 and not selected:
                label_color = "#98A2B3"
            self.create_text(center_x, baseline_y + 21, text=x_label, anchor="center", font=self._font_x_bold if selected else self._font_x, fill=label_color)

        # Tooltip last so it floats above everything.
        if self.hover_index is not None and 0 <= self.hover_index < count:
            self._draw_tooltip(width, height, self.hover_index)

    def _draw_empty(self, width: int, height: int) -> None:
        cx, cy = width / 2.0, height / 2.0 - 12
        # Faint illustrative bars.
        for i, bar_h in enumerate((28, 48, 36, 62)):
            x = cx - 60 + i * 32
            self._rounded_top_bar(x, cy - 14 - bar_h, x + 18, cy - 14, 5, "#EEF2FF")
        self.create_text(cx, cy + 42, text="暂无创建时间数据", font=self._font_empty_bold, fill=TEXT_SECONDARY)
        self.create_text(cx, cy + 68, text="扫描完成后，这里会按文件创建时间显示年度/月度工时柱状图", font=self._font_empty, fill=MUTED)

    def _draw_tooltip(self, width: int, height: int, index: int) -> None:
        bucket = self.buckets[index]
        title = f"{bucket.year}年" if bucket.month is None else f"{bucket.year}年{bucket.month}月"
        visible_total = sum(b.total_ms for b in self.buckets)
        share = (bucket.total_ms / visible_total * 100.0) if visible_total else 0.0
        lines = [
            f"累计工时   {format_detailed(bucket.total_ms)}",
            f"文件数量   {bucket.files} 个（已记录 {bucket.recorded_files}）",
            f"平均工时   {format_hms(round(bucket.average_ms)) if bucket.recorded_files else '—'}",
            f"本图占比   {share:.1f}%",
        ]
        pad_x, pad_y, gap = 14, 11, 4
        title_h = self._font_tip_title.metrics("linespace")
        line_h = self._font_tip.metrics("linespace")
        text_w = max([self._font_tip_title.measure(title)] + [self._font_tip.measure(line) for line in lines])
        tip_w = text_w + pad_x * 2
        tip_h = pad_y * 2 + title_h + gap + line_h * len(lines) + 2 * (len(lines) - 1)
        px, py = self._pointer
        x = px + 18
        y = py + 18
        if x + tip_w > width - 8:
            x = px - tip_w - 18
        if y + tip_h > height - 8:
            y = py - tip_h - 18
        x = max(8.0, min(x, width - tip_w - 8.0))
        y = max(8.0, min(y, height - tip_h - 8.0))
        self._rounded_rect(x + 2, y + 3, x + tip_w + 2, y + tip_h + 3, 10, "#D0D5DD")
        self._rounded_rect(x, y, x + tip_w, y + tip_h, 10, TOOLTIP_BG)
        self.create_text(x + pad_x, y + pad_y, text=title, anchor="nw", font=self._font_tip_title, fill="#FFFFFF")
        line_y = y + pad_y + title_h + gap
        for line in lines:
            self.create_text(x + pad_x, line_y, text=line, anchor="nw", font=self._font_tip, fill="#E5E7EB")
            line_y += line_h + 2
        self._tooltip_bbox = (x, y, x + tip_w, y + tip_h)
