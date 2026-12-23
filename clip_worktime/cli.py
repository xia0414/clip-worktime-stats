"""Command-line interface for CLIP 工时统计."""
from __future__ import annotations

import argparse
import os
import sys
import time

from .core import (
    APP_NAME,
    APP_VERSION,
    DEFAULT_FOLDER,
    STATUS_ERROR,
    STATUS_OK,
    display_folder,
    export_csv,
    format_detailed,
    format_hms,
    format_human,
    group_by_folder,
    scan_folder,
    summarize,
)


def _setup_console() -> None:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8")
        except (AttributeError, ValueError):
            pass


def main(argv: list[str] | None = None) -> int:
    _setup_console()
    parser = argparse.ArgumentParser(
        prog="clip-worktime",
        description="只读统计文件夹中所有 .clip 文件的累计工作时间（CanvasWorkTime）。",
    )
    parser.add_argument("folder", nargs="?", default=None, help="要递归扫描的文件夹")
    parser.add_argument("--csv", metavar="文件", help="将明细导出为 UTF-8 CSV")
    parser.add_argument("--no-color", action="store_true", help="保留参数；输出本身不含颜色控制符")
    parser.add_argument("--version", action="version", version=f"{APP_NAME} {APP_VERSION}")
    args = parser.parse_args(argv)

    folder_arg = args.folder if args.folder is not None else DEFAULT_FOLDER
    if not folder_arg:
        print("错误：请指定要扫描的文件夹。\n用法：clip-worktime <文件夹路径> [--csv 输出.csv]", file=sys.stderr)
        return 2
    root = os.path.abspath(os.path.expanduser(folder_arg))
    if not os.path.isdir(root):
        print(f"错误：文件夹不存在或不可访问：{root}", file=sys.stderr)
        return 2

    started = time.perf_counter()
    print(f"{APP_NAME} {APP_VERSION}")
    print(f"扫描目录：{root}")
    print("仅读取每个 .clip 内嵌数据库的 CanvasWorkTime 字段，不会修改原文件。\n")

    last_len = 0
    interactive = bool(getattr(sys.stdout, "isatty", lambda: False)())

    def on_progress(done: int, total: int, path: str) -> None:
        nonlocal last_len
        if not interactive:
            return
        text = f"\r正在读取：{done}/{total}  {os.path.basename(path)}"
        pad = max(0, last_len - len(text))
        sys.stdout.write(text + " " * pad)
        sys.stdout.flush()
        last_len = len(text)

    try:
        records = scan_folder(root, progress=on_progress)
    except NotADirectoryError as exc:
        print(f"\n错误：{exc}", file=sys.stderr)
        return 2
    if records and interactive:
        sys.stdout.write("\n")
    elapsed = time.perf_counter() - started
    summary = summarize(records)
    if not records:
        print("没有找到任何 .clip 文件。")
        return 0

    print(f"\n{'累计工作时间':<10} {format_human(summary.total_ms)}   [{format_detailed(summary.total_ms)}]")
    print(
        f"文件 {summary.total_files} 个：已记录 {summary.recorded_files}，"
        f"未记录 {summary.no_record_files}，读取失败 {summary.error_files}"
    )
    if summary.recorded_files:
        print(f"平均 {format_human(round(summary.average_ms))}；单文件最长 {format_hms(summary.max_ms)}（{summary.max_file}）")

    print("\n=== 文件明细（按累计工作时间从高到低） ===")
    print(f"{'累计工作时间':<16} {'创建时间':<19} {'文件夹':<20} 文件名")
    print("-" * 96)
    ordered = sorted(
        records,
        key=lambda r: (0 if r.status == STATUS_OK else 1, -(r.work_ms or 0), r.folder.casefold(), r.filename.casefold()),
    )
    for r in ordered:
        duration = format_detailed(r.work_ms) if r.status == STATUS_OK else ("未记录" if r.error == "" else "读取失败")
        created = r.created_text or "—"
        location = display_folder(r.folder)
        if len(location) > 18:
            location = "…" + location[-17:]
        name = r.filename if len(r.filename) <= 42 else r.filename[:39] + "…"
        print(f"{duration:<16} {created:<19} {location:<20} {name}")

    print("\n=== 按文件夹汇总 ===")
    print(f"{'累计工作时间':<16} {'文件数':>5} {'已记录':>5}  平均      文件夹")
    for g in group_by_folder(records):
        print(
            f"{format_detailed(g.total_ms):<16} {g.files:>5} {g.recorded_files:>5}  "
            f"{format_hms(round(g.average_ms)):<9} {display_folder(g.folder)}"
        )

    errors = [r for r in records if r.status == STATUS_ERROR]
    if errors:
        print("\n=== 读取失败的文件 ===")
        for r in errors:
            print(f"{r.path}\n    原因：{r.error}")

    if args.csv:
        target = os.path.abspath(os.path.expanduser(args.csv))
        parent = os.path.dirname(target)
        if parent and not os.path.isdir(parent):
            os.makedirs(parent, exist_ok=True)
        export_csv(records, target)
        print(f"\n已导出 CSV：{target}")

    print(f"\n扫描耗时 {elapsed:.2f} 秒。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
