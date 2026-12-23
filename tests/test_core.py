"""Unit tests for the CLIP work-time reader and statistics. No real artwork needed."""
import csv
import os
import sqlite3
import struct
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from clip_worktime.core import (  # noqa: E402
    ClipFormatError,
    _query_work_times,
    _read_sqlite_payload,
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


if __name__ == "__main__":
    unittest.main(verbosity=2)
