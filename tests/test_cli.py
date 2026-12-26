"""CLI integration: exit codes, state diff, output files."""

import io
import json
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path

from draincheck.cli import main

SAMPLE = Path(__file__).parent.parent / "examples" / "sample.csv"


def run(argv):
    out, err = io.StringIO(), io.StringIO()
    with redirect_stdout(out), redirect_stderr(err):
        code = main(argv)
    return code, out.getvalue(), err.getvalue()


class TestCli(unittest.TestCase):
    def test_sample_ok(self):
        code, out, _ = run([str(SAMPLE)])
        self.assertEqual(code, 0)
        self.assertIn("active recurring charges", out)
        self.assertIn("If you want out:", out)

    def test_missing_file_exit_2(self):
        code, _, err = run(["/nonexistent/statement.csv"])
        self.assertEqual(code, 2)
        self.assertIn("no such file", err)

    def test_garbage_exit_2(self):
        with tempfile.NamedTemporaryFile(
            "w", suffix=".csv", delete=False
        ) as f:
            f.write("hello world\n")
            path = f.name
        code, _, err = run([path])
        self.assertEqual(code, 2)
        self.assertIn("header row", err)

    def test_bad_min_confidence_exit_2(self):
        code, _, _ = run([str(SAMPLE), "--min-confidence", "2"])
        self.assertEqual(code, 2)

    def test_bad_as_of_exit_2(self):
        code, _, _ = run([str(SAMPLE), "--as-of", "Dec 2026"])
        self.assertEqual(code, 2)

    def test_state_diff_round_trip(self):
        with tempfile.TemporaryDirectory() as tmp:
            state = str(Path(tmp) / "state.json")
            code, out, _ = run([str(SAMPLE), "--state", state])
            self.assertEqual(code, 0)
            self.assertNotIn("Since your last check", out)
            self.assertTrue(Path(state).exists())
            code, out, _ = run([str(SAMPLE), "--state", state])
            self.assertEqual(code, 0)
            self.assertIn("Since your last check", out)

    def test_output_files(self):
        with tempfile.TemporaryDirectory() as tmp:
            json_path = Path(tmp) / "r.json"
            html_path = Path(tmp) / "r.html"
            ics_path = Path(tmp) / "r.ics"
            code, _, _ = run([str(SAMPLE), "--json", str(json_path),
                              "--html", str(html_path),
                              "--ics", str(ics_path)])
            self.assertEqual(code, 0)
            payload = json.loads(json_path.read_text())
            self.assertEqual(payload["summary"]["active_count"], 10)
            self.assertIn("DrainCheck", html_path.read_text())
            self.assertIn("BEGIN:VCALENDAR", ics_path.read_text())

    def test_no_recurring_still_exit_0(self):
        with tempfile.NamedTemporaryFile(
            "w", suffix=".csv", delete=False
        ) as f:
            f.write("Date,Description,Amount\n"
                    "2026-01-05,COFFEE SHOP,-5.00\n"
                    "2026-02-11,BOOKSTORE,-22.00\n")
            path = f.name
        code, out, _ = run([path])
        self.assertEqual(code, 0)
        self.assertIn("No recurring charges", out)


if __name__ == "__main__":
    unittest.main()
