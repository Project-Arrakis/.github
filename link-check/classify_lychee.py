#!/usr/bin/env python3
"""Decide whether a lychee run fails the job, from lychee's JSON report.

A link that answers 5xx or 429, or that times out, is a server having a bad moment, not a dead link: it is reported as a
warning (an annotation and a line in the job summary) and does not fail the job. Everything else lychee reports as an
error (404 and other 4xx, a moved or missing internal file, a bad fragment, a link that cannot be resolved) still fails it.
The check fails closed: a missing or unreadable report, a lychee exit code other than 0 or 2, an exit code 2 that the
report does not explain, and (when asked) a run that found no links all fail the job.

Usage: classify_lychee.py --report lychee/out.json --exit-code N [--fail-on-error true|false]
                          [--fail-if-empty true|false] [--transient-as-warnings true|false] [--summary FILE]
"""

import argparse
import json
import os
import sys

TRANSIENT_CODES = {429} | set(range(500, 600))
MAX_LISTED = 50


def _flag(value):
    text = str(value).strip().lower()
    if text in ("true", "1", "yes"):
        return True
    if text in ("false", "0", "no"):
        return False
    raise argparse.ArgumentTypeError(f"expected true or false, got {value!r}")


def clean(text):
    """One line, no control characters: report text comes from files a pull request can change."""
    return "".join(ch if ch.isprintable() else " " for ch in str(text)).strip()


def annotation(level, message, file=None, line=None):
    def esc_data(value):
        return value.replace("%", "%25").replace("\r", "%0D").replace("\n", "%0A")

    def esc_prop(value):
        return esc_data(value).replace(":", "%3A").replace(",", "%2C")

    props = []
    if file:
        props.append(f"file={esc_prop(clean(file))}")
    if line:
        props.append(f"line={esc_prop(str(line))}")
    head = f"::{level} {','.join(props)}::" if props else f"::{level}::"
    return head + esc_data(clean(message))


def entries(report, key):
    """(source, response) for every response in report[key], a map from input file to a list of responses."""
    found = []
    mapping = report.get(key) or {}
    if not isinstance(mapping, dict):
        return found
    for source, responses in mapping.items():
        for response in responses or []:
            if isinstance(response, dict):
                found.append((source, response))
    return found


def is_transient(key, response):
    if key == "timeout_map":
        return True
    status = response.get("status") or {}
    code = status.get("code")
    return isinstance(code, int) and code in TRANSIENT_CODES


def describe(response):
    status = response.get("status") or {}
    text = clean(status.get("text") or "error")
    details = clean(status.get("details") or "")
    return f"{text}: {details}" if details and details not in text else text


def classify(report):
    transient, hard = [], []
    for key in ("error_map", "timeout_map"):
        for source, response in entries(report, key):
            (transient if is_transient(key, response) else hard).append((source, response))
    return transient, hard


def summary_lines(report, transient, hard, notes):
    lines = ["## Link check", ""]
    lines.append(f"{report.get('total', 0)} links checked, {len(hard)} broken, {len(transient)} unreachable for now (warnings).")
    lines.append("")
    for title, group in (("Broken links (fail the job)", hard), ("Unreachable for now (warnings, do not fail the job)", transient)):
        if not group:
            continue
        lines.append(f"### {title}")
        for source, response in group[:MAX_LISTED]:
            url = clean(response.get("url", "")).replace("`", "%60")
            lines.append(f"- `{url}` in `{clean(source).replace('`', '%60')}`: {describe(response).replace('`', '%60')}")
        if len(group) > MAX_LISTED:
            lines.append(f"- and {len(group) - MAX_LISTED} more")
        lines.append("")
    for note in notes:
        lines.append(f"**{note}**")
    return lines


def run(report_path, exit_code, fail_on_error, fail_if_empty, transient_as_warnings, summary_path, out):
    notes = []
    try:
        with open(report_path, encoding="utf-8") as handle:
            report = json.load(handle)
        if not isinstance(report, dict):
            raise ValueError("the report is not a JSON object")
    except (OSError, ValueError) as error:
        print(annotation("error", f"Link check: cannot read lychee's report ({clean(error)}); lychee exit code was {exit_code}."), file=out)
        return 1

    transient, hard = classify(report)
    if not transient_as_warnings:
        hard, transient = hard + transient, []

    failed = False
    if fail_on_error and exit_code not in (0, 2):
        notes.append(f"lychee exited with code {exit_code}, which is not a link result: the job fails.")
        failed = True
    if fail_on_error and exit_code == 2 and not hard and not transient:
        notes.append("lychee reported link failures but the report lists none: the job fails.")
        failed = True
    if fail_if_empty and report.get("total", 0) == 0:
        notes.append("No links were found. This usually means the paths are wrong; set fail-if-empty to false if that is expected.")
        failed = True
    if hard and fail_on_error:
        failed = True

    for source, response in transient:
        print(annotation("warning", f"Link unreachable for now, not counted as broken: {response.get('url', '')} ({describe(response)})", file=source, line=(response.get("span") or {}).get("line")), file=out)
    for source, response in hard:
        print(annotation("error" if fail_on_error else "warning", f"Broken link: {response.get('url', '')} ({describe(response)})", file=source, line=(response.get("span") or {}).get("line")), file=out)
    for note in notes:
        print(annotation("error", note), file=out)

    if summary_path:
        with open(summary_path, "a", encoding="utf-8") as handle:
            handle.write("\n".join(summary_lines(report, transient, hard, notes)) + "\n")
    return 1 if failed else 0


def main(argv=None):
    parser = argparse.ArgumentParser(description=(__doc__ or "").split("\n\n")[0])
    parser.add_argument("--report", required=True)
    parser.add_argument("--exit-code", type=int, required=True)
    parser.add_argument("--fail-on-error", type=_flag, default=True)
    parser.add_argument("--fail-if-empty", type=_flag, default=True)
    parser.add_argument("--transient-as-warnings", type=_flag, default=True)
    parser.add_argument("--summary", default=os.environ.get("GITHUB_STEP_SUMMARY", ""))
    args = parser.parse_args(argv)
    return run(args.report, args.exit_code, args.fail_on_error, args.fail_if_empty, args.transient_as_warnings, args.summary, sys.stdout)


if __name__ == "__main__":
    sys.exit(main())
