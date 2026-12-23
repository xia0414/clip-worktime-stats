"""Unit tests for the CLIP work-time reader and statistics. No real artwork needed."""
import csv
import os
import sqlite3
import struct
import sys
import tempfile
import unittest
from datetime import datetime

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from clip_worktime.core import (  # noqa: E402
    ClipResult,
    ClipFormatError,
    _query_work_times,
    _read_sqlite_payload,
    aggregate_by_month,
    aggregate_by_year,
    available_creation_years,
    export_csv,
    format_detailed,
    format_hms,
    format_human,
    group_by_folder,
    read_work_time,
    scan_folder,
    summarize,
)


def make_payload(values, table="Canvas", column="CanvasWorkTime"):
    con = sqlite3.connect(":memory:")
    con.execute(f"CREATE TABLE {table} (_PW_ID INTEGER PRIMARY KEY, {column} INTEGER)")
    if table == "Canvas":
        for index, value in enumerate(values, start=1):
            con.execute(f"INSERT INTO Canvas (_PW_ID, {column}) VALUES (?, ?)", (index, value))
    con.commit()
    data = con.serialize()
    con.close()
    return data


def make_clip(values=(15235160,), **kwargs):
    payload = make_payload(values, **kwargs)
    head = b"CHNKHead" + struct.pack(">Q", 40) + b"\x00" * 40
    extra = b"CHNKExta" + struct.pack(">Q", 12) + b"hello world!"
    sqli = b"CHNKSQLi" + struct.pack(">Q", len(payload)) + payload
    foot = b"CHNKFoot" + struct.pack(">Q", 0)
    return b"CSFCHUNK" + b"\x00" * 16 + head + extra + sqli + foot


class FormattingTests(unittest.TestCase):
    def test_hms(self):
        self.assertEqual(format_hms(15235160), "4:13:55")
        self.assertEqual(format_hms(0), "0:00:00")
        self.assertEqual(format_hms(3600000), "1:00:00")
        self.assertEqual(format_hms(None), "—")

    def test_detailed(self):
        self.assertEqual(format_detailed(15235160), "4:13:55.160")
        self.assertEqual(format_detailed(695), "0:00:00.695")
        self.assertEqual(format_detailed(3600000), "1:00:00.000")

    def test_human(self):
        self.assertEqual(format_human(572 * 3600000 + 25 * 60000 + 45695), "572 小时 25 分 45.695 秒")
        self.assertEqual(format_human(0), "0 小时 00 分 00 秒")


class PayloadTests(unittest.TestCase):
    def test_single_value(self):
        self.assertEqual(_query_work_times(make_payload([15235160])), [15235160])

    def test_multiple_and_null(self):
        self.assertEqual(_query_work_times(make_payload([1000, None, 2500])), [1000, None, 2500])

    def test_zero_is_not_null(self):
        self.assertEqual(_query_work_times(make_payload([0])), [0])

    def test_not_sqlite(self):
        with self.assertRaises(ClipFormatError):
            _query_work_times(b"not a database")

    def test_missing_canvas(self):
        with self.assertRaises(ClipFormatError):
            _query_work_times(make_payload([], table="Other", column="CanvasWorkTime"))

    def test_missing_column(self):
        with self.assertRaises(ClipFormatError):
            _query_work_times(make_payload(["x"], column="OtherColumn"))


class ReaderTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)

    def write(self, name, data):
        path = os.path.join(self.tmp.name, name)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "wb") as handle:
            handle.write(data)
        return path

    def test_valid_clip(self):
        path = self.write("a.clip", make_clip())
        result = read_work_time(path)
        self.assertEqual(result.status, "ok")
        self.assertEqual(result.work_ms, 15235160)
        self.assertEqual(result.canvas_count, 1)
        self.assertGreater(result.created_ns, 0)
        self.assertTrue(result.created_text)

    def test_multiple_canvases_are_summed(self):
        path = self.write("multi.clip", make_clip([1000, None, 2500]))
        result = read_work_time(path)
        self.assertEqual(result.status, "ok")
        self.assertEqual(result.work_ms, 3500)
        self.assertEqual(result.canvas_count, 3)
        self.assertEqual(result.recorded_canvases, 2)

    def test_no_record(self):
        result = read_work_time(self.write("null.clip", make_clip([None])))
        self.assertEqual(result.status, "no_record")
        self.assertIsNone(result.work_ms)

    def test_zero_is_recorded(self):
        result = read_work_time(self.write("zero.clip", make_clip([0])))
        self.assertEqual(result.status, "ok")
        self.assertEqual(result.work_ms, 0)

    def test_negative_is_error(self):
        result = read_work_time(self.write("neg.clip", make_clip([-5])))
        self.assertEqual(result.status, "error")

    def test_not_clip(self):
        result = read_work_time(self.write("fake.clip", b"hello world" * 10))
        self.assertEqual(result.status, "error")
        self.assertIn("CSFCHUNK", result.error)

    def test_truncated(self):
        data = make_clip()
        result = read_work_time(self.write("cut.clip", data[:-20]))
        self.assertEqual(result.status, "error")
        self.assertIn("截断", result.error)

    def test_scan_and_statistics(self):
        self.write("b.clip", make_clip([2000]))
        self.write(os.path.join("sub", "a.CLIP"), make_clip([60000]))
        self.write(os.path.join("sub", "deeper", "c.clip"), make_clip([None]))
        self.write(os.path.join("sub", "not-clip.psd"), b"ignored")
        self.write("bad.clip", b"bad")
        self.write("ignore.txt", b"ignored")
        records = scan_folder(self.tmp.name)
        self.assertEqual(len(records), 4)
        summary = summarize(records)
        self.assertEqual(summary.total_files, 4)
        self.assertEqual(summary.recorded_files, 2)
        self.assertEqual(summary.no_record_files, 1)
        self.assertEqual(summary.error_files, 1)
        self.assertEqual(summary.total_ms, 62000)
        self.assertEqual(summary.average_ms, 31000)
        self.assertEqual(summary.max_ms, 60000)
        groups = {g.folder: g for g in group_by_folder(records)}
        self.assertEqual(groups[""].files, 2)
        self.assertEqual(groups["sub"].total_ms, 60000)
        self.assertEqual(groups["sub"].recorded_files, 1)
        self.assertEqual(groups[os.path.join("sub", "deeper")].files, 1)
        self.assertEqual(groups[os.path.join("sub", "deeper")].recorded_files, 0)
        self.assertEqual(groups[os.path.join("sub", "deeper")].total_ms, 0)

    def test_progress_and_cancel(self):
        for i in range(4):
            self.write(f"{i}.clip", make_clip([i * 1000]))
        seen = []
        records = scan_folder(self.tmp.name, progress=lambda done, total, path: seen.append((done, total)))
        self.assertEqual(len(records), 4)
        self.assertEqual(seen[0], (1, 4))
        self.assertEqual(seen[-1], (4, 4))
        records = scan_folder(self.tmp.name, should_cancel=lambda: True)
        self.assertEqual(records, [])

    def test_export_csv(self):
        self.write("a.clip", make_clip([15235160]))
        self.write("bad.clip", b"bad")
        records = scan_folder(self.tmp.name)
        out = os.path.join(self.tmp.name, "out.csv")
        export_csv(records, out)
        with open(out, "rb") as handle:
            raw = handle.read()
        self.assertTrue(raw.startswith(b"\xef\xbb\xbf"))
        with open(out, newline="", encoding="utf-8-sig") as handle:
            rows = list(csv.DictReader(handle))
        self.assertEqual(len(rows), 2)
        ok = next(r for r in rows if r["文件名"] == "a.clip")
        self.assertEqual(ok["累计工作时间"], "4:13:55.160")
        self.assertEqual(ok["工作时间(毫秒)"], "15235160")
        self.assertEqual(ok["状态"], "已记录")
        self.assertTrue(ok["创建时间"])
        bad = next(r for r in rows if r["文件名"] == "bad.clip")
        self.assertEqual(bad["状态"], "读取失败")
        self.assertTrue(bad["错误信息"])

    def test_source_file_is_untouched(self):
        path = self.write("a.clip", make_clip())
        before = os.stat(path)
        with open(path, "rb") as handle:
            raw_before = handle.read()
        read_work_time(path)
        after = os.stat(path)
        with open(path, "rb") as handle:
            raw_after = handle.read()
        self.assertEqual(raw_before, raw_after)
        self.assertEqual(before.st_size, after.st_size)
        self.assertEqual(before.st_mtime_ns, after.st_mtime_ns)


class CreationTimeStatisticsTests(unittest.TestCase):
    def setUp(self):
        self.root = r"D:\art"

        def rec(name, created, work_ms=None, status="ok", folder=""):
            return ClipResult(
                path=os.path.join(self.root, folder, name),
                root=self.root,
                status=status,
                work_ms=work_ms,
                created_ns=int(created.timestamp() * 1_000_000_000) if created else 0,
            )

        self.records = [
            rec("a.clip", datetime(2024, 12, 31, 23, 59, 59), 1000),
            rec("b.clip", datetime(2025, 1, 1, 0, 0, 0), 3_600_000),
            rec("c.clip", datetime(2025, 3, 15, 10, 30, 0), 7_200_000, folder="sub"),
            rec("d.clip", datetime(2025, 3, 20, 8, 0, 0), None, status="no_record"),
            rec("e.clip", datetime(2026, 1, 2, 12, 0, 0), None, status="error"),
            rec("f.clip", datetime(2026, 2, 2, 9, 0, 0), 5000),
            rec("no-time.clip", None, 999_999),
        ]

    def test_available_years(self):
        self.assertEqual(available_creation_years(self.records), [2026, 2025, 2024])

    def test_group_by_creation_year(self):
        rows = aggregate_by_year(self.records)
        self.assertEqual([r.period for r in rows], ["2024", "2025", "2026"])
        self.assertEqual([r.label for r in rows], ["2024年", "2025年", "2026年"])
        self.assertEqual([r.files for r in rows], [1, 3, 2])
        self.assertEqual([r.recorded_files for r in rows], [1, 2, 1])
        self.assertEqual([r.total_ms for r in rows], [1000, 10_800_000, 5000])
        self.assertEqual(rows[1].no_record_files, 1)
        self.assertEqual(rows[2].error_files, 1)
        self.assertEqual(rows[1].average_ms, 5_400_000)
        self.assertEqual(sum(r.total_ms for r in rows), 10_806_000)

    def test_group_by_month_only_counts_selected_year(self):
        rows = aggregate_by_month(self.records, 2025)
        self.assertEqual(len(rows), 12)
        self.assertEqual([r.month for r in rows], list(range(1, 13)))
        self.assertEqual([r.period for r in rows][:4], ["2025-01", "2025-02", "2025-03", "2025-04"])
        self.assertEqual([r.label for r in rows][:4], ["1月", "2月", "3月", "4月"])
        self.assertEqual(rows[0].total_ms, 3_600_000)
        self.assertEqual(rows[0].files, 1)
        self.assertEqual(rows[2].total_ms, 7_200_000)
        self.assertEqual(rows[2].files, 2)
        self.assertEqual(rows[2].recorded_files, 1)
        self.assertEqual(rows[2].no_record_files, 1)
        self.assertEqual(rows[2].average_ms, 7_200_000)
        for month in (2, 4, 5, 6, 7, 8, 9, 10, 11, 12):
            self.assertEqual(rows[month - 1].files, 0)
            self.assertEqual(rows[month - 1].total_ms, 0)
        # Files created in 2024 and 2026 must not leak into 2025's monthly view.
        self.assertEqual(sum(r.files for r in rows), 3)
        self.assertEqual(sum(r.total_ms for r in rows), 10_800_000)

    def test_month_view_for_other_years(self):
        rows_2024 = aggregate_by_month(self.records, 2024)
        self.assertEqual(rows_2024[11].files, 1)
        self.assertEqual(rows_2024[11].total_ms, 1000)
        self.assertEqual(sum(r.files for r in rows_2024), 1)
        rows_2026 = aggregate_by_month(self.records, 2026)
        self.assertEqual([r.files for r in rows_2026][:2], [1, 1])
        self.assertEqual(rows_2026[0].error_files, 1)
        self.assertEqual(rows_2026[1].total_ms, 5000)
        self.assertEqual(sum(r.total_ms for r in rows_2026), 5000)
        empty = aggregate_by_month(self.records, 1999)
        self.assertEqual(len(empty), 12)
        self.assertTrue(all(r.files == 0 and r.total_ms == 0 for r in empty))

    def test_yearly_total_equals_sum_of_its_months(self):
        for year_bucket in aggregate_by_year(self.records):
            months = aggregate_by_month(self.records, year_bucket.year)
            self.assertEqual(sum(m.total_ms for m in months), year_bucket.total_ms)
            self.assertEqual(sum(m.files for m in months), year_bucket.files)

    def test_missing_creation_time_is_not_counted(self):
        self.assertEqual(sum(r.total_ms for r in aggregate_by_year(self.records)), 10_806_000)
        self.assertEqual(sum(r.total_ms for r in aggregate_by_month(self.records, 2025)), 10_800_000)


if __name__ == "__main__":
    unittest.main(verbosity=2)
