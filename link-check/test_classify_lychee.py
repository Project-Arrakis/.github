"""Tests of the classifier that reusable-link-check.yml writes out and runs.

The classifier lives only inside the workflow (so pinning the workflow pins it); these tests pull that exact text out of the
workflow file and run it, so they test what ships. The reports in link-check/fixtures/reports are real lychee v0.24.2 output,
captured from real runs on GitHub's runners (see the README there), not hand-written shapes.
"""

import copy
import io
import json
import os
import re
import tempfile
import textwrap
import types
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
WORKFLOW = os.path.join(HERE, "..", ".github", "workflows", "reusable-link-check.yml")
REPORTS = os.path.join(HERE, "fixtures", "reports")


def workflow_text():
    with open(WORKFLOW, encoding="utf-8") as handle:
        return handle.read()


def load_classifier():
    match = re.search(r"<<'PYTHON'\n(.*?)\n[ ]*PYTHON\n", workflow_text(), re.S)
    if not match:
        raise AssertionError("the workflow has no classifier between <<'PYTHON' and PYTHON")
    module = types.ModuleType("classify_lychee")
    module.__file__ = "classify_lychee.py (from reusable-link-check.yml)"
    exec(compile(textwrap.dedent(match.group(1)) + "\n", module.__file__, "exec"), module.__dict__)
    return module


c = load_classifier()
DEFAULT_CODES = {429, 502, 503, 504}


def real(name):
    with open(os.path.join(REPORTS, name + ".json"), encoding="utf-8") as handle:
        return json.load(handle)


def only_error(report):
    (source, entries), = report["error_map"].items()
    return source, entries[0]


class RunCase(unittest.TestCase):
    def run_check(self, data, exit_code, **flags):
        with tempfile.TemporaryDirectory() as folder:
            path = os.path.join(folder, "out.json")
            summary = os.path.join(folder, "summary.md")
            if data is not None:
                with open(path, "w", encoding="utf-8") as handle:
                    handle.write(data if isinstance(data, str) else json.dumps(data))
            out = io.StringIO()
            self.outputs_path = os.path.join(folder, "outputs")
            code = c.run(path, exit_code, flags.get("fail_on_error", True), flags.get("fail_if_empty", True),
                         flags.get("transient_as_warnings", True), flags.get("codes", DEFAULT_CODES), summary, out,
                         self.outputs_path)
            self.outputs = ""
            if os.path.exists(self.outputs_path):
                with open(self.outputs_path, encoding="utf-8") as handle:
                    self.outputs = handle.read()
            text = ""
            if os.path.exists(summary):
                with open(summary, encoding="utf-8") as handle:
                    text = handle.read()
            return code, out.getvalue(), text


class RealReports(RunCase):
    def test_the_nist_503_warns_and_the_job_passes(self):
        code, out, summary = self.run_check(real("nist"), 2)
        self.assertEqual(code, 0)
        self.assertIn("::warning file=link-check/fixtures/scratch/nist/a.md,line=2::", out)
        self.assertNotIn("::error", out)
        self.assertIn("1 unreachable for now", summary)

    def test_another_503_warns_and_passes(self):
        self.assertEqual(self.run_check(real("http503"), 2)[0], 0)

    def test_a_timeout_warns_and_passes(self):
        code, out, _ = self.run_check(real("timeout"), 2)
        self.assertEqual(code, 0)
        self.assertIn("Timeout", out)

    def test_a_404_fails(self):
        code, out, summary = self.run_check(real("http404"), 2)
        self.assertEqual(code, 1)
        self.assertIn("::error file=", out)
        self.assertIn("1 broken", summary)

    def test_a_missing_internal_file_fails(self):
        code, out, _ = self.run_check(real("missing-file"), 2)
        self.assertEqual(code, 1)
        self.assertIn("Broken link:", out)

    def test_a_503_next_to_a_missing_file_fails_and_lists_both(self):
        code, out, _ = self.run_check(real("mixed"), 2)
        self.assertEqual(code, 1)
        self.assertIn("::warning", out)
        self.assertIn("::error", out)

    def test_a_clean_report_passes(self):
        data = real("http503")
        data["error_map"], data["errors"] = {}, 0
        code, out, _ = self.run_check(data, 0)
        self.assertEqual((code, out), (0, ""))


class JobOutputs(RunCase):
    def test_counts_of_broken_and_unreachable_links(self):
        self.run_check(real("mixed"), 2)
        self.assertEqual(self.outputs, "broken-links=1\nunreachable-links=1\n")
        self.run_check(real("nist"), 2)
        self.assertEqual(self.outputs, "broken-links=0\nunreachable-links=1\n")
        self.run_check(real("http404"), 2, fail_on_error=False)
        self.assertEqual(self.outputs, "broken-links=1\nunreachable-links=0\n")

    def test_switching_the_warnings_off_counts_them_as_broken(self):
        self.run_check(real("nist"), 2, transient_as_warnings=False)
        self.assertEqual(self.outputs, "broken-links=1\nunreachable-links=0\n")


class WhichStatusesWarn(RunCase):
    def with_code(self, code, base="http503"):
        data = real(base)
        _, entry = only_error(data)
        entry["status"]["code"] = code
        return data

    def test_the_default_set_warns(self):
        for code in (429, 502, 503, 504):
            with self.subTest(code=code):
                self.assertEqual(self.run_check(self.with_code(code), 2)[0], 0)

    def test_dead_origins_and_server_bugs_stay_hard(self):
        for code in (500, 501, 505, 507, 508, 511, 520, 521, 522, 523, 524, 530, 599):
            with self.subTest(code=code):
                self.assertEqual(self.run_check(self.with_code(code), 2)[0], 1)

    def test_client_errors_fail(self):
        for code in (400, 401, 403, 404, 410, 451):
            with self.subTest(code=code):
                self.assertEqual(self.run_check(self.with_code(code), 2)[0], 1)

    def test_the_set_is_an_input(self):
        self.assertEqual(self.run_check(self.with_code(500), 2, codes={500, 503})[0], 0)
        self.assertEqual(self.run_check(self.with_code(429), 2, codes={503})[0], 1)

    def test_a_status_code_that_is_a_string_is_hard(self):
        self.assertEqual(self.run_check(self.with_code("503"), 2)[0], 1)

    def test_a_boolean_status_code_is_hard(self):
        self.assertEqual(self.run_check(self.with_code(True), 2)[0], 1)

    def test_a_timeout_inside_error_map_warns(self):
        data = real("timeout")
        (source, entries), = data["timeout_map"].items()
        data["timeout_map"], data["timeouts"] = {}, 0
        data["error_map"], data["errors"] = {source: entries}, 1
        self.assertEqual(self.run_check(data, 2)[0], 0)

    def test_switching_the_warnings_off_makes_them_fail(self):
        self.assertEqual(self.run_check(real("nist"), 2, transient_as_warnings=False)[0], 1)
        self.assertEqual(self.run_check(real("timeout"), 2, transient_as_warnings=False)[0], 1)

    def test_a_warning_is_not_called_a_pass_in_the_summary(self):
        _, _, summary = self.run_check(real("nist"), 2)
        self.assertIn("not a pass", summary)


class NothingHidesBehindAWarning(RunCase):
    def test_a_hard_error_under_a_key_the_script_does_not_read_fails(self):
        data = real("timeout")
        data["errors"] = 1
        data["fail_map"] = {"docs/a.md": [{"url": "https://x.test/gone", "status": {"text": "404 Not Found", "code": 404}}]}
        code, out, _ = self.run_check(data, 2)
        self.assertEqual(code, 1)
        self.assertIn("does not match", out)

    def test_counts_that_do_not_match_the_entries_fail(self):
        data = real("nist")
        data["errors"] = 3
        self.assertEqual(self.run_check(data, 2)[0], 1)
        data = real("timeout")
        data["timeouts"] = 2
        self.assertEqual(self.run_check(data, 2)[0], 1)

    def test_a_transient_entry_next_to_one_that_cannot_be_read_fails(self):
        data = real("nist")
        source, entry = only_error(data)
        data["error_map"][source] = [entry, "not an object"]
        data["errors"] = 2
        self.assertEqual(self.run_check(data, 2)[0], 1)

    def test_an_entry_that_is_not_an_object_fails_even_when_counts_agree(self):
        data = real("nist")
        source, _ = only_error(data)
        data["error_map"][source] = ["not an object"]
        self.assertEqual(self.run_check(data, 2)[0], 1)

    def test_an_entry_without_a_status_object_fails(self):
        data = real("nist")
        _, entry = only_error(data)
        entry["status"] = "503"
        self.assertEqual(self.run_check(data, 2)[0], 1)

    def test_error_map_missing_or_not_a_dict_fails(self):
        for value in ("missing", [], "x", None):
            with self.subTest(value=value):
                data = real("nist")
                if value == "missing":
                    del data["error_map"]
                else:
                    data["error_map"] = value
                self.assertEqual(self.run_check(data, 2)[0], 1)

    def test_timeout_map_missing_fails(self):
        data = real("nist")
        del data["timeout_map"]
        self.assertEqual(self.run_check(data, 2)[0], 1)

    def test_a_source_whose_list_is_not_a_list_fails(self):
        data = real("nist")
        source, _ = only_error(data)
        data["error_map"][source] = {"url": "https://x.test/"}
        self.assertEqual(self.run_check(data, 2)[0], 1)

    def test_exit_2_that_the_report_does_not_explain_fails(self):
        data = real("nist")
        data["error_map"], data["errors"] = {}, 0
        self.assertEqual(self.run_check(data, 2)[0], 1)

    def test_lychee_exit_codes_that_are_not_link_results_fail(self):
        for exit_code in (1, 3, 101, 137, 99):
            with self.subTest(exit_code=exit_code):
                self.assertEqual(self.run_check(real("http503"), exit_code)[0], 1)

    def test_total_missing_or_wrong_type_fails(self):
        data = real("nist")
        del data["total"]
        self.assertEqual(self.run_check(data, 2)[0], 1)
        data = real("nist")
        data["total"] = "2"
        self.assertEqual(self.run_check(data, 2)[0], 1)

    def test_no_links_fails_unless_allowed(self):
        data = real("http503")
        data["error_map"], data["errors"], data["total"] = {}, 0, 0
        self.assertEqual(self.run_check(data, 0)[0], 1)
        self.assertEqual(self.run_check(data, 0, fail_if_empty=False)[0], 0)

    def test_a_missing_or_unreadable_report_fails(self):
        self.assertEqual(self.run_check(None, 0)[0], 1)
        self.assertEqual(self.run_check("not json", 0)[0], 1)
        self.assertEqual(self.run_check("[1, 2]", 0)[0], 1)


class ReportOnlyMode(RunCase):
    """fail-on-error: false means report only: a red job is never caused by a link or by lychee, only by an empty run."""

    def test_a_404_only_warns(self):
        code, out, _ = self.run_check(real("http404"), 2, fail_on_error=False)
        self.assertEqual(code, 0)
        self.assertNotIn("::error", out)

    def test_a_missing_report_only_warns(self):
        code, out, _ = self.run_check(None, 0, fail_on_error=False)
        self.assertEqual(code, 0)
        self.assertIn("::warning::", out)
        self.assertNotIn("::error", out)

    def test_a_lychee_crash_only_warns(self):
        code, out, _ = self.run_check(real("http503"), 101, fail_on_error=False)
        self.assertEqual(code, 0)
        self.assertNotIn("::error", out)

    def test_an_empty_run_still_fails_when_asked(self):
        data = real("http503")
        data["error_map"], data["errors"], data["total"] = {}, 0, 0
        self.assertEqual(self.run_check(data, 0, fail_on_error=False)[0], 1)


class Escaping(RunCase):
    def test_a_source_with_a_comma_line_or_colons_cannot_add_properties(self):
        data = real("nist")
        source, _ = only_error(data)
        data["error_map"] = {"docs/a,line=99::b.md": data["error_map"][source]}
        code, out, _ = self.run_check(data, 2)
        self.assertEqual(code, 0)
        line = [l for l in out.splitlines() if l.startswith("::warning")][0]
        self.assertRegex(line, r"^::warning file=docs/a%2Cline=99%3A%3Ab\.md,line=2::")
        self.assertEqual(line.count("line="), 2)

    def test_a_url_cannot_inject_a_workflow_command(self):
        data = real("http404")
        _, entry = only_error(data)
        entry["url"] = "https://x.test/\n::error::forged"
        code, out, summary = self.run_check(data, 2)
        self.assertEqual(code, 1)
        self.assertEqual([l for l in out.splitlines() if not l.startswith("::error file=")], [])
        self.assertNotIn("\n::error::forged", summary)

    def test_echoed_status_text_cannot_become_markdown(self):
        data = real("http404")
        _, entry = only_error(data)
        entry["status"]["text"] = "404 [click](https://evil.test) `tick`"
        _, _, summary = self.run_check(data, 2)
        self.assertIn("`404 [click](https://evil.test) %60tick%60`", summary)

    def test_summary_lists_are_capped(self):
        data = real("http404")
        source, entry = only_error(data)
        many = [copy.deepcopy(entry) for _ in range(c.MAX_LISTED + 5)]
        data["error_map"][source], data["errors"] = many, len(many)
        _, _, summary = self.run_check(data, 2)
        self.assertIn("and 5 more", summary)


class TheWorkflowFile(unittest.TestCase):
    """Static checks on the wiring that unit tests of the script cannot see."""

    def setUp(self):
        self.text = workflow_text()

    def test_every_action_is_pinned_to_a_full_commit(self):
        uses = re.findall(r"^\s*(?:-\s+)?uses:\s*(\S+)", self.text, re.M)
        self.assertTrue(uses)
        for ref in uses:
            self.assertRegex(ref, r"@[0-9a-f]{40}$", ref)

    def test_nothing_is_read_from_another_ref_of_this_repository(self):
        self.assertNotIn("repository:", self.text)
        self.assertNotIn("tools-ref", self.text)

    def test_the_job_has_least_permissions_and_a_time_limit(self):
        self.assertRegex(self.text, r"\n    permissions:\n      contents: read\n")
        self.assertRegex(self.text, r"\n    timeout-minutes: \d+\n")

    def test_lychee_writes_json_under_the_runner_temp_folder_and_never_fails_the_step_itself(self):
        self.assertIn("format: json", self.text)
        self.assertIn("output: ${{ runner.temp }}/lychee/out.json", self.text)
        self.assertRegex(self.text, r"\n          fail: false\n")
        self.assertRegex(self.text, r"\n          failIfEmpty: false\n")
        self.assertIn("lycheeVersion: v0.24.2", self.text)

    def test_the_inputs_reach_the_classifier(self):
        for env, value in (("FAIL_ON_ERROR", "inputs.fail-on-error"), ("FAIL_IF_EMPTY", "inputs.fail-if-empty"),
                           ("TRANSIENT_AS_WARNINGS", "inputs.transient-errors-as-warnings"),
                           ("TRANSIENT_CODES", "inputs.transient-status-codes"), ("EXIT_CODE", "steps.lychee.outputs.exit_code")):
            self.assertIn(f"{env}: ${{{{ {value} }}}}", self.text)

    def test_the_outputs_are_wired_from_the_deciding_step_to_the_caller(self):
        self.assertIn("id: decide", self.text)
        for name in ("broken-links", "unreachable-links"):
            self.assertIn(f"value: ${{{{ jobs.link-check.outputs.{name} }}}}", self.text)
            self.assertIn(f"{name}: ${{{{ steps.decide.outputs.{name} }}}}", self.text)

    def test_the_default_status_set(self):
        self.assertRegex(self.text, r'transient-status-codes:\n(?:.*\n)*?        default: "429,502,503,504"\n')


if __name__ == "__main__":
    unittest.main()
