"""CLI behavior tests."""
import io
import os
import sys
import unittest
from contextlib import redirect_stderr, redirect_stdout

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from clip_worktime import cli  # noqa: E402


class CliTests(unittest.TestCase):
    def test_no_argument_without_default_is_usage_error(self):
        original = cli.DEFAULT_FOLDER
        cli.DEFAULT_FOLDER = ""
        try:
            out, err = io.StringIO(), io.StringIO()
            with redirect_stdout(out), redirect_stderr(err):
                code = cli.main([])
            self.assertEqual(code, 2)
            self.assertIn("请指定要扫描的文件夹", err.getvalue())
            self.assertEqual(out.getvalue(), "")
        finally:
            cli.DEFAULT_FOLDER = original

    def test_missing_folder_is_reported(self):
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            code = cli.main([r"Z:\definitely-not-an-existing-clip-folder"])
        self.assertEqual(code, 2)
        self.assertIn("文件夹不存在", err.getvalue())

    def test_version_flag(self):
        out = io.StringIO()
        with redirect_stdout(out), self.assertRaises(SystemExit) as raised:
            cli.main(["--version"])
        self.assertEqual(raised.exception.code, 0)
        self.assertIn("1.1.0", out.getvalue())


if __name__ == "__main__":
    unittest.main(verbosity=2)
