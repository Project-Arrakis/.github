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
import shutil
import subprocess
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
        data.update(error_map={}, errors=0, successful=2)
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
        data.update(error_map={}, errors=0, successful=0, total=0)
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
        data.update(error_map={}, errors=0, successful=0, total=0)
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


COUNTERS = ("successful", "unknown", "unsupported", "timeouts", "excludes", "errors")
ALL_REPORTS = ("dup503", "dupmissing", "http404", "http503", "mixed", "misc", "missing-file", "nist",
               "redirect404", "sameline", "timeout")


class Counters(RunCase):
    """lychee's own counters. Read from lychee v0.24.2 (lychee-bin/src/formatters/stats/response.rs): every response
    increments `total` and exactly one of successful, unknown, unsupported, timeouts, excludes, errors (`cached` is an overlay
    for answers read from an on-disk cache and `redirects` counts redirected links; neither is a status class). Exit code 2
    (a link check failure) is chosen when errors or timeouts is not zero (check.rs). Unknown statuses come only from mail
    addresses (UnknownMailStatus) and are not reachable with the flags this workflow passes, so any is unexpected."""

    def test_the_counter_identity_holds_on_every_real_report(self):
        for name in ALL_REPORTS:
            with self.subTest(name=name):
                data = real(name)
                self.assertEqual(data["total"], sum(data[k] for k in COUNTERS))

    def test_a_failure_that_sits_in_no_map_cannot_be_explained_by_a_warning(self):
        # the reviewer's example: total 3, successful 1, errors 1, unknown 1, timeouts 0; one 503 in error_map; exit 2
        data = real("http503")
        data.update(total=3, successful=1, unknown=1, errors=1, timeouts=0)
        code, out, _ = self.run_check(data, 2)
        self.assertEqual(code, 1)
        self.assertIn("unknown status", out)

    def test_counters_that_do_not_add_up_to_total_fail(self):
        data = real("nist")
        data["total"] = 3
        code, out, _ = self.run_check(data, 2)
        self.assertEqual(code, 1)
        self.assertIn("do not add up", out)
        data = real("nist")
        data["successful"] = 2
        self.assertEqual(self.run_check(data, 2)[0], 1)

    def test_a_failure_counted_but_in_no_map_fails(self):
        # total 3 adds up (successful 1, errors 1, timeouts 1) but the timeout is in no map and the 503 is
        data = real("nist")
        data.update(total=3, timeouts=1)
        self.assertEqual(self.run_check(data, 2)[0], 1)

    def test_a_missing_or_malformed_counter_fails(self):
        for counter in COUNTERS + ("total",):
            for bad in ("missing", "1", True, -1, 1.5, None):
                with self.subTest(counter=counter, bad=bad):
                    data = real("nist")
                    if bad == "missing":
                        del data[counter]
                    else:
                        data[counter] = bad
                    self.assertEqual(self.run_check(data, 2)[0], 1)

    def test_unknown_statuses_fail_but_only_warn_in_report_only_mode(self):
        data = real("misc")
        data.update(unknown=1, excludes=3)
        self.assertEqual(self.run_check(data, 0)[0], 1)
        self.assertEqual(self.run_check(data, 0, fail_on_error=False)[0], 0)

    def test_exit_codes_that_contradict_the_counters_fail(self):
        self.assertEqual(self.run_check(real("nist"), 0)[0], 1)  # failures counted, lychee says success
        data = real("misc")
        self.assertEqual(self.run_check(data, 2)[0], 1)  # lychee says failure, nothing counted
        self.assertEqual(self.run_check(data, 0)[0], 0)

    def test_excluded_and_unsupported_links_are_benign(self):
        code, out, summary = self.run_check(real("misc"), 0)
        self.assertEqual((code, out), (0, ""))
        self.assertIn("0 broken, 0 unreachable", summary)

    def test_the_same_503_linked_from_two_files_warns_twice_and_passes(self):
        code, out, _ = self.run_check(real("dup503"), 2)
        self.assertEqual(code, 0)
        self.assertEqual(out.count("::warning"), 2)
        self.assertEqual(self.outputs, "broken-links=0\nunreachable-links=2\n")

    def test_the_same_missing_file_linked_from_two_files_fails_twice(self):
        code, out, _ = self.run_check(real("dupmissing"), 2)
        self.assertEqual(code, 1)
        self.assertEqual(out.count("::error"), 2)

    def test_repeats_in_one_file_and_on_one_line_are_each_counted(self):
        code, out, _ = self.run_check(real("sameline"), 2)
        self.assertEqual(code, 1)
        self.assertEqual(self.outputs, "broken-links=2\nunreachable-links=3\n")

    def test_a_redirect_chain_ending_in_404_fails(self):
        code, out, _ = self.run_check(real("redirect404"), 2)
        self.assertEqual(code, 1)
        self.assertIn("404", out)
        self.assertEqual(self.outputs, "broken-links=1\nunreachable-links=0\n")

    def test_a_source_in_a_note_is_a_code_span(self):
        data = real("nist")
        source, _ = only_error(data)
        data["error_map"]["docs/`x`.md"] = {"url": "https://x.test/"}
        data["errors"] = 2
        data["total"] = 3
        data["successful"] = 1
        _, _, summary = self.run_check(data, 2)
        self.assertIn("has an entry for `docs/%60x%60.md` that is not a list", summary)


def shell_available():
    bash = shutil.which("bash")
    if not bash or not shutil.which("python3"):
        return False
    probe = subprocess.run([bash, "-c", "command -v python3"], capture_output=True, text=True)
    return probe.returncode == 0


def run_block(step_name):
    """The text GitHub would run for the named step (its `run: |` block, dedented)."""
    lines = workflow_text().split("\n")
    start = next(i for i, line in enumerate(lines) if line.strip() == "- name: " + step_name)
    begin = next(i for i in range(start, len(lines)) if lines[i].strip() == "run: |") + 1
    block = []
    for line in lines[begin:]:
        if line.strip() and not line.startswith("          "):
            break
        block.append(line)
    return textwrap.dedent("\n".join(block)) + "\n"


@unittest.skipUnless(shell_available(), "needs bash and python3")
class TheDecideStepAsGithubRunsIt(unittest.TestCase):
    """Runs the whole `run:` block of the step under bash -e with the environment the workflow gives it, so the heredoc, the
    command line, the flag parsing and the arguments passed are all exercised, not only the script's functions."""

    def decide(self, report, exit_code, script=None, **env):
        with tempfile.TemporaryDirectory() as folder:
            temp = os.path.join(folder, "runner-temp").replace("\\", "/")
            os.makedirs(temp + "/lychee")
            if report is not None:
                text = report if isinstance(report, str) else json.dumps(report)
                with open(temp + "/lychee/out.json", "w", encoding="utf-8") as handle:
                    handle.write(text)
            variables = dict(os.environ, RUNNER_TEMP=temp, GITHUB_STEP_SUMMARY=temp + "/summary.md",
                             GITHUB_OUTPUT=temp + "/outputs", EXIT_CODE=str(exit_code), FAIL_ON_ERROR="true",
                             FAIL_IF_EMPTY="true", TRANSIENT_AS_WARNINGS="true", TRANSIENT_CODES="429,502,503,504")
            variables.update(env)
            path = os.path.join(folder, "step.sh")
            with open(path, "w", encoding="utf-8", newline="\n") as handle:
                handle.write(script if script is not None else run_block("Decide the result"))
            done = subprocess.run([shutil.which("bash"), "-e", path.replace("\\", "/")], env=variables, capture_output=True, text=True)
            outputs = ""
            if os.path.exists(temp + "/outputs"):
                with open(temp + "/outputs", encoding="utf-8") as handle:
                    outputs = handle.read()
            return done.returncode, done.stdout, outputs

    def test_failing_reports_fail_the_step(self):
        for name in ("http404", "mixed", "missing-file", "dupmissing", "redirect404", "sameline"):
            with self.subTest(name=name):
                self.assertEqual(self.decide(real(name), 2)[0], 1)

    def test_warning_only_reports_pass_the_step(self):
        for name in ("nist", "timeout", "http503", "dup503"):
            with self.subTest(name=name):
                code, out, _ = self.decide(real(name), 2)
                self.assertEqual(code, 0)
                self.assertIn("::warning", out)

    def test_a_clean_run_with_excluded_links_passes(self):
        self.assertEqual(self.decide(real("misc"), 0)[0], 0)

    def test_report_only_mode_does_not_fail_on_a_broken_link(self):
        code, out, outputs = self.decide(real("http404"), 2, FAIL_ON_ERROR="false")
        self.assertEqual(code, 0)
        self.assertNotIn("::error", out)
        self.assertEqual(outputs, "broken-links=1\nunreachable-links=0\n")

    def test_an_unreadable_or_missing_report_fails_the_step(self):
        self.assertEqual(self.decide("not json", 0)[0], 1)
        self.assertEqual(self.decide(None, 0)[0], 1)
        self.assertEqual(self.decide(None, 0, FAIL_ON_ERROR="false")[0], 0)

    def test_an_empty_exit_code_counts_as_a_failure(self):
        self.assertEqual(self.decide(real("nist"), "")[0], 1)

    def test_the_inputs_reach_the_script(self):
        self.assertEqual(self.decide(real("nist"), 2, TRANSIENT_AS_WARNINGS="false")[0], 1)
        self.assertEqual(self.decide(real("nist"), 2, TRANSIENT_CODES="429")[0], 1)
        self.assertEqual(self.decide(real("http404"), 2, TRANSIENT_CODES="404,429")[0], 0)
        empty = real("http503")
        empty.update(total=0, successful=0, errors=0, error_map={})
        self.assertEqual(self.decide(empty, 0)[0], 1)
        self.assertEqual(self.decide(empty, 0, FAIL_IF_EMPTY="false")[0], 0)
        self.assertEqual(self.decide(real("nist"), 2, TRANSIENT_CODES="abc")[0], 2)
        self.assertEqual(self.decide(real("nist"), 2, FAIL_ON_ERROR="maybe")[0], 2)

    def test_a_mutated_command_line_is_caught(self):
        """Each mutation below must change an outcome that the tests above assert; otherwise a wrong command line could ship."""
        original = run_block("Decide the result")
        mutations = (
            ('--fail-on-error "$FAIL_ON_ERROR"', "--fail-on-error false", "http404", 2, {}, 1),
            ('--fail-if-empty "$FAIL_IF_EMPTY"', '--fail-if-empty "$FAIL_ON_ERROR"', "empty", 0, {"FAIL_IF_EMPTY": "false"}, 0),
            ('--transient-as-warnings "$TRANSIENT_AS_WARNINGS"', "--transient-as-warnings true", "nist", 2, {"TRANSIENT_AS_WARNINGS": "false"}, 1),
            ('--transient-codes "$TRANSIENT_CODES"', "", "nist", 2, {"TRANSIENT_CODES": "429"}, 1),
            ('--exit-code "${EXIT_CODE:-99}"', "--exit-code 0", "nist", 2, {}, 0),
        )
        empty = real("http503")
        empty.update(total=0, successful=0, errors=0, error_map={})
        for old, new, name, exit_code, env, expected in mutations:
            with self.subTest(mutation=old):
                self.assertIn(old, original)
                report = empty if name == "empty" else real(name)
                self.assertEqual(self.decide(report, exit_code, **env)[0], expected)  # the real step
                mutated = original.replace(old, new)
                self.assertNotEqual(self.decide(report, exit_code, script=mutated, **env)[0], expected)


@unittest.skipUnless(shell_available(), "needs bash and python3")
class TheInputCheckStep(unittest.TestCase):
    def check(self, codes):
        with tempfile.TemporaryDirectory() as folder:
            path = os.path.join(folder, "step.sh")
            with open(path, "w", encoding="utf-8", newline="\n") as handle:
                handle.write(run_block("Check the inputs"))
            variables = dict(os.environ, TRANSIENT_CODES=codes)
            return subprocess.run([shutil.which("bash"), "-e", path.replace("\\", "/")], env=variables,
                                  capture_output=True, text=True).returncode

    def test_server_error_codes_and_408_429_are_accepted(self):
        for codes in ("429,502,503,504", "408", "503", "500,501", "429,503,599"):
            with self.subTest(codes=codes):
                self.assertEqual(self.check(codes), 0)

    def test_everything_else_is_refused(self):
        for codes in ("404", "200", "301", "403,503", "", "503,", ",503", " 503", "503 ", "5xx", "50", "5033", "503\n", "503\n404",
                      "503\n429", "429,\n503", "abc", "503;ls"):
            with self.subTest(codes=codes):
                self.assertEqual(self.check(codes), 1)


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
        self.assertRegex(self.text, r"\n    timeout-minutes: \$\{\{ inputs\.timeout-minutes \}\}\n")
        self.assertRegex(self.text, r'timeout-minutes:\n(?:.*\n)*?        type: number\n        default: 20\n')

    def test_the_checkout_keeps_no_credentials(self):
        self.assertRegex(self.text, r"actions/checkout@[0-9a-f]{40} # v[\d.]+\n        with:\n          persist-credentials: false\n")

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
