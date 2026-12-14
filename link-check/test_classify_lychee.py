import io
import json
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import classify_lychee as c


def resp(url, text, code=None, line=3):
    status = {"text": text}
    if code is not None:
        status["code"] = code
    return {"url": url, "status": status, "span": {"line": line, "column": 1}}


def report(errors=(), timeouts=(), total=10):
    return {
        "total": total,
        "error_map": {"docs/a.md": list(errors)} if errors else {},
        "timeout_map": {"docs/a.md": list(timeouts)} if timeouts else {},
    }


class RunCase(unittest.TestCase):
    def run_check(self, data, exit_code, **flags):
        with tempfile.TemporaryDirectory() as folder:
            path = os.path.join(folder, "out.json")
            summary = os.path.join(folder, "summary.md")
            if data is not None:
                with open(path, "w", encoding="utf-8") as handle:
                    handle.write(data if isinstance(data, str) else json.dumps(data))
            out = io.StringIO()
            code = c.run(path, exit_code, flags.get("fail_on_error", True), flags.get("fail_if_empty", True),
                         flags.get("transient_as_warnings", True), summary, out)
            text = ""
            if os.path.exists(summary):
                with open(summary, encoding="utf-8") as handle:
                    text = handle.read()
            return code, out.getvalue(), text


class Classification(RunCase):
    def test_clean_run_passes(self):
        code, out, _ = self.run_check(report(), 0)
        self.assertEqual((code, out), (0, ""))

    def test_503_is_a_warning_and_the_job_passes(self):
        data = report(errors=[resp("https://csrc.nist.gov/x", "503 Service Unavailable", 503)])
        code, out, summary = self.run_check(data, 2)
        self.assertEqual(code, 0)
        self.assertIn("::warning file=docs/a.md,line=3::", out)
        self.assertNotIn("::error", out)
        self.assertIn("1 unreachable for now", summary)

    def test_every_5xx_and_429_are_warnings(self):
        for status in (500, 502, 503, 504, 429, 599):
            with self.subTest(status=status):
                code, _, _ = self.run_check(report(errors=[resp("https://x.test/", "err", status)]), 2)
                self.assertEqual(code, 0)

    def test_timeout_is_a_warning(self):
        data = report(timeouts=[{"url": "https://slow.test/", "status": {"text": "Timeout", "details": "Request timed out"}, "span": {"line": 9}}])
        code, out, _ = self.run_check(data, 2)
        self.assertEqual(code, 0)
        self.assertIn("Timeout", out)

    def test_404_fails(self):
        code, out, summary = self.run_check(report(errors=[resp("https://x.test/gone", "404 Not Found", 404)]), 2)
        self.assertEqual(code, 1)
        self.assertIn("::error file=docs/a.md,line=3::Broken link: https://x.test/gone", out)
        self.assertIn("1 broken", summary)

    def test_other_4xx_fail(self):
        for status in (400, 401, 403, 410, 451):
            with self.subTest(status=status):
                code, _, _ = self.run_check(report(errors=[resp("https://x.test/", "err", status)]), 2)
                self.assertEqual(code, 1)

    def test_a_missing_internal_file_fails(self):
        code, _, _ = self.run_check(report(errors=[resp("file:///repo/docs/gone.md", "Cannot find file")]), 2)
        self.assertEqual(code, 1)

    def test_a_link_with_no_status_code_fails(self):
        code, _, _ = self.run_check(report(errors=[resp("https://nodomain.invalid/", "Network error")]), 2)
        self.assertEqual(code, 1)

    def test_a_real_break_next_to_a_warning_still_fails(self):
        data = report(errors=[resp("https://csrc.nist.gov/x", "503", 503), resp("./gone.md", "Cannot find file")])
        code, out, _ = self.run_check(data, 2)
        self.assertEqual(code, 1)
        self.assertIn("::warning", out)
        self.assertIn("::error", out)

    def test_switching_the_warnings_off_makes_them_fail(self):
        code, _, _ = self.run_check(report(errors=[resp("https://x.test/", "503", 503)]), 2, transient_as_warnings=False)
        self.assertEqual(code, 1)

    def test_report_only_mode_never_fails_on_links(self):
        data = report(errors=[resp("https://x.test/gone", "404", 404)])
        code, out, _ = self.run_check(data, 2, fail_on_error=False)
        self.assertEqual(code, 0)
        self.assertIn("::warning", out)
        self.assertNotIn("::error", out)


class FailClosed(RunCase):
    def test_missing_report_fails(self):
        code, out, _ = self.run_check(None, 0)
        self.assertEqual(code, 1)
        self.assertIn("cannot read", out)

    def test_unreadable_report_fails(self):
        self.assertEqual(self.run_check("not json", 0)[0], 1)
        self.assertEqual(self.run_check("[1, 2]", 0)[0], 1)

    def test_a_lychee_crash_fails_even_with_an_empty_report(self):
        for exit_code in (1, 3, 101, 137):
            with self.subTest(exit_code=exit_code):
                self.assertEqual(self.run_check(report(), exit_code)[0], 1)

    def test_exit_2_that_the_report_does_not_explain_fails(self):
        self.assertEqual(self.run_check(report(), 2)[0], 1)

    def test_no_links_fails_unless_allowed(self):
        self.assertEqual(self.run_check(report(total=0), 0)[0], 1)
        self.assertEqual(self.run_check(report(total=0), 0, fail_if_empty=False)[0], 0)


class Escaping(RunCase):
    def test_a_url_cannot_inject_a_workflow_command(self):
        evil = "https://x.test/\n::error::forged"
        code, out, summary = self.run_check(report(errors=[resp(evil, "404", 404)]), 2)
        self.assertEqual(code, 1)
        self.assertEqual([line for line in out.splitlines() if not line.startswith("::error file=")], [])
        self.assertNotIn("\n::error::forged", summary)

    def test_summary_lists_are_capped(self):
        many = [resp(f"https://x.test/{n}", "404", 404) for n in range(c.MAX_LISTED + 5)]
        _, _, summary = self.run_check(report(errors=many), 2)
        self.assertIn("and 5 more", summary)


class Cli(unittest.TestCase):
    def test_a_bad_flag_value_is_refused(self):
        with self.assertRaises(SystemExit):
            c.main(["--report", "x", "--exit-code", "0", "--fail-on-error", "maybe"])


if __name__ == "__main__":
    unittest.main()
