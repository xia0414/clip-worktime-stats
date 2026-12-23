"""Read-only parser and statistics for CLIP STUDIO PAINT `.clip` files.

A `.clip` file is a CSFCHUNK container. Its CHNKSQLi chunk embeds a regular
SQLite database; the Canvas table's CanvasWorkTime column stores the per-canvas
work time in milliseconds. This module reads only that metadata. It never writes
to a .clip file.

The container layout is proprietary and undocumented by CELSYS; this parser is
deliberately defensive and reports unsupported/corrupt files as individual
errors instead of stopping a scan.
"""
from __future__ import annotations

import csv
import os
import sqlite3
import struct
import tempfile
from collections import defaultdict
from dataclasses import dataclass
from datetime import datetime
from typing import Callable, Iterable, Optional

APP_NAME = "CLIP 工时统计"
APP_VERSION = "1.1.0"
# Optional convenience for local use: set CLIP_WORKTIME_FOLDER to a folder path.
# The public build ships with no personal default folder.
DEFAULT_FOLDER = os.environ.get("CLIP_WORKTIME_FOLDER", "").strip()

CLIP_MAGIC = b"CSFCHUNK"
SQLITE_MAGIC = b"SQLite format 3\x00"
CHUNK_HEADER_SIZE = 16
ROOT_HEADER_SIZE = 24
MAX_SQLITE_CHUNK = 1024 * 1024 * 1024  # sanity limit: 1 GiB

STATUS_OK = "ok"
STATUS_NO_RECORD = "no_record"
STATUS_ERROR = "error"

STATUS_LABELS = {
    STATUS_OK: "已记录",
    STATUS_NO_RECORD: "未记录",
    STATUS_ERROR: "读取失败",
}


class ClipFormatError(Exception):
    """Raised when a file is not a supported or readable .clip container."""


@dataclass(frozen=True)
class ClipResult:
    path: str
    root: str
    status: str
    work_ms: Optional[int] = None
    canvas_count: int = 0
    recorded_canvases: int = 0
    error: str = ""
    file_size: int = 0
    modified_ns: int = 0
    created_ns: int = 0

    @property
    def filename(self) -> str:
        return os.path.basename(self.path)

    @property
    def folder(self) -> str:
        """Folder relative to the scanned root ('' for the root itself)."""
        rel = os.path.relpath(os.path.dirname(self.path), self.root)
        return "" if rel in (".", "") else rel

    @property
    def folder_display(self) -> str:
        return display_folder(self.folder)

    @property
    def modified_text(self) -> str:
        if not self.modified_ns:
            return ""
        try:
            return datetime.fromtimestamp(self.modified_ns / 1_000_000_000).strftime("%Y-%m-%d %H:%M:%S")
        except (OverflowError, OSError, ValueError):
            return ""

    @property
    def created_text(self) -> str:
        if not self.created_ns:
            return ""
        try:
            return datetime.fromtimestamp(self.created_ns / 1_000_000_000).strftime("%Y-%m-%d %H:%M:%S")
        except (OverflowError, OSError, ValueError):
            return ""

    @property
    def created_local(self) -> Optional[datetime]:
        if not self.created_ns:
            return None
        try:
            return datetime.fromtimestamp(self.created_ns / 1_000_000_000)
        except (OverflowError, OSError, ValueError):
            return None


@dataclass(frozen=True)
class Summary:
    total_files: int
    recorded_files: int
    no_record_files: int
    error_files: int
    total_ms: int
    average_ms: float
    max_ms: int
    max_file: str


@dataclass(frozen=True)
class FolderSummary:
    folder: str
    files: int
    recorded_files: int
    error_files: int
    total_ms: int
    average_ms: float


@dataclass(frozen=True)
class TimeBucket:
    """One year or one month of files grouped by their creation time."""

    period: str
    label: str
    year: int
    month: Optional[int]
    total_ms: int
    files: int
    recorded_files: int
    no_record_files: int
    error_files: int
    average_ms: float


def display_folder(relative_folder: str) -> str:
    if relative_folder in ("", "."):
        return "（根目录）"
    return relative_folder


def format_hms(ms: Optional[int]) -> str:
    """Format milliseconds as H:MM:SS, truncating sub-second precision."""
    if ms is None:
        return "—"
    negative = ms < 0
    ms = abs(int(ms))
    hours, rem = divmod(ms, 3_600_000)
    minutes, rem = divmod(rem, 60_000)
    seconds = rem // 1000
    text = f"{hours}:{minutes:02d}:{seconds:02d}"
    return "-" + text if negative else text


def format_detailed(ms: Optional[int]) -> str:
    """Format milliseconds as H:MM:SS.mmm (exact stored value)."""
    if ms is None:
        return "—"
    negative = ms < 0
    ms = abs(int(ms))
    hours, rem = divmod(ms, 3_600_000)
    minutes, rem = divmod(rem, 60_000)
    seconds, millis = divmod(rem, 1000)
    text = f"{hours}:{minutes:02d}:{seconds:02d}.{millis:03d}"
    return "-" + text if negative else text


def format_human(ms: int) -> str:
    """Human friendly Chinese duration, e.g. '1,234 小时 05 分 09 秒'."""
    negative = ms < 0
    ms = abs(int(ms))
    hours, rem = divmod(ms, 3_600_000)
    minutes, rem = divmod(rem, 60_000)
    seconds = rem / 1000.0
    if abs(seconds - round(seconds)) < 1e-9:
        sec_text = f"{int(round(seconds)):02d}"
    else:
        sec_text = f"{seconds:06.3f}"
    sign = "-" if negative else ""
    return f"{sign}{hours:,} 小时 {minutes:02d} 分 {sec_text} 秒"


def _read_sqlite_payload(path: str) -> bytes:
    """Walk the outer CSFCHUNK container and return CHNKSQLi's payload."""
    try:
        file_size = os.path.getsize(path)
    except OSError as exc:
        raise ClipFormatError(f"无法访问文件：{exc}") from exc
    if file_size < ROOT_HEADER_SIZE + CHUNK_HEADER_SIZE:
        raise ClipFormatError("文件过小，不是有效的 .clip 文件")
    with open(path, "rb") as stream:
        root = stream.read(ROOT_HEADER_SIZE)
        if len(root) < ROOT_HEADER_SIZE or root[:8] != CLIP_MAGIC:
            raise ClipFormatError("文件头不是 CSFCHUNK，可能不是 CSP 原生 .clip 格式")
        pos = ROOT_HEADER_SIZE
        while pos + CHUNK_HEADER_SIZE <= file_size:
            stream.seek(pos)
            header = stream.read(CHUNK_HEADER_SIZE)
            if len(header) < CHUNK_HEADER_SIZE:
                break
            tag = header[:8]
            length = struct.unpack(">Q", header[8:16])[0]
            payload_start = pos + CHUNK_HEADER_SIZE
            payload_end = payload_start + length
            if payload_end > file_size:
                raise ClipFormatError("容器区块长度超出文件末尾，文件可能被截断")
            if tag == b"CHNKSQLi":
                if length == 0:
                    raise ClipFormatError("内嵌数据库区块为空")
                if length > MAX_SQLITE_CHUNK:
                    raise ClipFormatError("内嵌数据库区块异常过大")
                stream.seek(payload_start)
                payload = stream.read(length)
                if len(payload) != length:
                    raise ClipFormatError("读取内嵌数据库区块失败")
                return payload
            if tag == b"CHNKFoot":
                break
            if length == 0 and tag not in (b"CHNKHead", b"CHNKExta"):
                break
            pos = payload_end
    raise ClipFormatError("未找到内嵌 SQLite 数据库（CHNKSQLi）")


def _query_work_times(payload: bytes) -> list[Optional[int]]:
    """Read CanvasWorkTime values from a serialized SQLite database."""
    if not payload.startswith(SQLITE_MAGIC):
        index = payload.find(SQLITE_MAGIC, 0, 4096)
        if index < 0:
            raise ClipFormatError("CHNKSQLi 区块中未找到 SQLite 数据库")
        payload = payload[index:]

    temp_path = None
    connection = None
    try:
        if hasattr(sqlite3.Connection, "deserialize"):
            try:
                connection = sqlite3.connect(":memory:")
                connection.deserialize(payload)
            except sqlite3.Error:
                if connection is not None:
                    connection.close()
                    connection = None
                raise
        else:
            # Compatibility fallback for Python < 3.11.
            handle = tempfile.NamedTemporaryFile(prefix="clip_meta_", suffix=".sqlite", delete=False)
            temp_path = handle.name
            handle.write(payload)
            handle.close()
            connection = sqlite3.connect("file:" + temp_path.replace("\\", "/") + "?mode=ro", uri=True)
        has_canvas = connection.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='Canvas'"
        ).fetchone()
        if not has_canvas:
            raise ClipFormatError("内嵌数据库中没有 Canvas 表")
        try:
            rows = connection.execute("SELECT CanvasWorkTime FROM Canvas ORDER BY _PW_ID").fetchall()
        except sqlite3.OperationalError as exc:
            raise ClipFormatError("该文件的 Canvas 表没有 CanvasWorkTime 字段（可能来自旧版本 CSP）") from exc
        return [row[0] for row in rows]
    except sqlite3.Error as exc:
        raise ClipFormatError(f"内嵌数据库损坏或无法读取：{exc}") from exc
    finally:
        if connection is not None:
            try:
                connection.close()
            except sqlite3.Error:
                pass
        if temp_path:
            try:
                os.remove(temp_path)
            except OSError:
                pass


def read_work_time(path: str, root: Optional[str] = None) -> ClipResult:
    """Read accumulated work time for one `.clip` file. Never modifies it."""
    path = os.path.abspath(path)
    root = os.path.abspath(root) if root is not None else os.path.dirname(path)
    try:
        stat = os.stat(path)
    except OSError as exc:
        return ClipResult(path=path, root=root, status=STATUS_ERROR, error=f"无法访问文件：{exc}")
    modified_ns = getattr(stat, "st_mtime_ns", int(stat.st_mtime * 1_000_000_000))
    # Windows exposes file creation time through st_birthtime_ns (Python 3.12+)
    # and st_ctime_ns. Prefer the explicit birth time where available.
    created_ns = getattr(stat, "st_birthtime_ns", 0) or getattr(stat, "st_ctime_ns", 0) or int(getattr(stat, "st_birthtime", getattr(stat, "st_ctime", 0)) * 1_000_000_000)
    size = stat.st_size
    try:
        payload = _read_sqlite_payload(path)
        values = _query_work_times(payload)
        if not values:
            return ClipResult(path=path, root=root, status=STATUS_NO_RECORD, work_ms=None, file_size=size, modified_ns=modified_ns, created_ns=created_ns)
        valid: list[int] = []
        for value in values:
            if value is None:
                continue
            if isinstance(value, bool) or not isinstance(value, (int, float)):
                raise ClipFormatError("CanvasWorkTime 数据类型异常")
            if int(value) != value or value < 0:
                raise ClipFormatError("CanvasWorkTime 数值异常")
            valid.append(int(value))
        if not valid:
            return ClipResult(path=path, root=root, status=STATUS_NO_RECORD, work_ms=None, canvas_count=len(values), file_size=size, modified_ns=modified_ns, created_ns=created_ns)
        return ClipResult(
            path=path,
            root=root,
            status=STATUS_OK,
            work_ms=sum(valid),
            canvas_count=len(values),
            recorded_canvases=len(valid),
            error="",
            file_size=size,
            modified_ns=modified_ns,
            created_ns=created_ns,
        )
    except ClipFormatError as exc:
        return ClipResult(path=path, root=root, status=STATUS_ERROR, error=str(exc), file_size=size, modified_ns=modified_ns, created_ns=created_ns)
    except (OSError, PermissionError) as exc:
        return ClipResult(path=path, root=root, status=STATUS_ERROR, error=f"读取文件失败：{exc}", file_size=size, modified_ns=modified_ns, created_ns=created_ns)
    except Exception as exc:  # keep a whole batch alive if one project is unusual
        return ClipResult(path=path, root=root, status=STATUS_ERROR, error=f"解析失败：{type(exc).__name__}: {exc}", file_size=size, modified_ns=modified_ns, created_ns=created_ns)


def find_clip_files(root: str) -> list[tuple[str, str]]:
    """Return (absolute_path, relative_folder) for all files ending in .clip."""
    root = os.path.abspath(root)
    found: list[tuple[str, str]] = []
    for dirpath, dirnames, filenames in os.walk(root, followlinks=False):
        dirnames.sort(key=str.casefold)
        for name in sorted(filenames, key=str.casefold):
            if name.casefold().endswith(".clip"):
                rel = os.path.relpath(dirpath, root)
                found.append((os.path.join(dirpath, name), rel))
    return found


def scan_folder(
    root: str,
    progress: Optional[Callable[[int, int, str], None]] = None,
    should_cancel: Optional[Callable[[], bool]] = None,
) -> list[ClipResult]:
    """Recursively scan every .clip file below root.

    progress(done, total, path) is called after each file. If should_cancel()
    returns True the scan stops and returns results collected so far.
    """
    root = os.path.abspath(root)
    if not os.path.isdir(root):
        raise NotADirectoryError(f"文件夹不存在或不可访问：{root}")
    files = find_clip_files(root)
    total = len(files)
    results: list[ClipResult] = []
    for index, (path, _rel) in enumerate(files, start=1):
        if should_cancel is not None and should_cancel():
            break
        results.append(read_work_time(path, root))
        if progress is not None:
            progress(index, total, path)
    return results


def summarize(records: Iterable[ClipResult]) -> Summary:
    items = list(records)
    ok = [r for r in items if r.status == STATUS_OK and r.work_ms is not None]
    no_record = sum(1 for r in items if r.status == STATUS_NO_RECORD)
    errors = sum(1 for r in items if r.status == STATUS_ERROR)
    total_ms = sum(r.work_ms or 0 for r in ok)
    max_record = max(ok, key=lambda r: r.work_ms or 0, default=None)
    return Summary(
        total_files=len(items),
        recorded_files=len(ok),
        no_record_files=no_record,
        error_files=errors,
        total_ms=total_ms,
        average_ms=(total_ms / len(ok)) if ok else 0.0,
        max_ms=(max_record.work_ms or 0) if max_record else 0,
        max_file=max_record.filename if max_record else "",
    )


def group_by_folder(records: Iterable[ClipResult]) -> list[FolderSummary]:
    buckets: dict[str, list[ClipResult]] = defaultdict(list)
    for record in records:
        buckets[record.folder].append(record)
    rows: list[FolderSummary] = []
    for folder, items in buckets.items():
        ok = [r for r in items if r.status == STATUS_OK and r.work_ms is not None]
        total_ms = sum(r.work_ms or 0 for r in ok)
        rows.append(
            FolderSummary(
                folder=folder,
                files=len(items),
                recorded_files=len(ok),
                error_files=sum(1 for r in items if r.status == STATUS_ERROR),
                total_ms=total_ms,
                average_ms=(total_ms / len(ok)) if ok else 0.0,
            )
        )
    rows.sort(key=lambda row: (-row.total_ms, row.folder.casefold()))
    return rows


def _make_time_bucket(period: str, label: str, year: int, month: Optional[int], items: list[ClipResult]) -> TimeBucket:
    recorded = [r for r in items if r.status == STATUS_OK and r.work_ms is not None]
    total_ms = sum(r.work_ms or 0 for r in recorded)
    return TimeBucket(
        period=period,
        label=label,
        year=year,
        month=month,
        total_ms=total_ms,
        files=len(items),
        recorded_files=len(recorded),
        no_record_files=sum(1 for r in items if r.status == STATUS_NO_RECORD),
        error_files=sum(1 for r in items if r.status == STATUS_ERROR),
        average_ms=(total_ms / len(recorded)) if recorded else 0.0,
    )


def available_creation_years(records: Iterable[ClipResult]) -> list[int]:
    """Years that contain at least one file with a usable creation timestamp (newest first)."""
    years: set[int] = set()
    for record in records:
        created = record.created_local
        if created is not None:
            years.add(created.year)
    return sorted(years, reverse=True)


def aggregate_by_year(records: Iterable[ClipResult]) -> list[TimeBucket]:
    """Group by file creation year. Each file contributes to exactly one year."""
    groups: dict[int, list[ClipResult]] = defaultdict(list)
    for record in records:
        created = record.created_local
        if created is None:
            continue
        groups[created.year].append(record)
    return [_make_time_bucket(str(year), f"{year}年", year, None, groups[year]) for year in sorted(groups)]


def aggregate_by_month(records: Iterable[ClipResult], year: int) -> list[TimeBucket]:
    """Return 12 calendar-month buckets for one creation year, January..December.

    Only files whose creation time falls in ``year`` are counted. Months with no
    files are returned with zero totals so the chart always has a complete year.
    """
    groups: dict[int, list[ClipResult]] = {month: [] for month in range(1, 13)}
    for record in records:
        created = record.created_local
        if created is None or created.year != year:
            continue
        groups[created.month].append(record)
    return [
        _make_time_bucket(f"{year}-{month:02d}", f"{month}月", year, month, groups[month])
        for month in range(1, 13)
    ]


CSV_HEADERS = [
    "文件名",
    "相对文件夹",
    "创建时间",
    "累计工作时间",
    "工作时间(毫秒)",
    "画布数",
    "最后修改时间",
    "状态",
    "完整路径",
    "错误信息",
]


def export_csv(records: Iterable[ClipResult], csv_path: str) -> None:
    """Write a UTF-8 BOM CSV (Excel-friendly) with one row per .clip file."""
    with open(csv_path, "w", newline="", encoding="utf-8-sig") as handle:
        writer = csv.writer(handle)
        writer.writerow(CSV_HEADERS)
        for r in records:
            writer.writerow(
                [
                    r.filename,
                    r.folder_display,
                    r.created_text,
                    format_detailed(r.work_ms) if r.status == STATUS_OK else "",
                    r.work_ms if r.status == STATUS_OK else "",
                    r.canvas_count if r.status != STATUS_ERROR else "",
                    r.modified_text,
                    STATUS_LABELS.get(r.status, r.status),
                    r.path,
                    r.error,
                ]
            )
