# Link check

`.github/workflows/reusable-link-check.yml` runs [lychee](https://github.com/lycheeverse/lychee) over a repository's markdown and
decides the result with a small script (`classify_lychee.py`) from lychee's JSON report. The script is part of the workflow file: the
workflow writes it out and runs it, so a caller that pins the workflow to a commit SHA pins the script, the actions and the lychee
version with it, and nothing is read from another ref of this repository. The tests in this folder extract that very text from the
workflow and run it.

## What fails and what only warns

| Link result | Job |
|---|---|
| answers 200-series or a redirect | passes |
| answers 429, 502, 503 or 504, or times out (after four retries five seconds apart) | passes, with a warning annotation and a line in the job summary |
| answers 404 or another 4xx, 500, 501 or another 5xx, an internal file that is missing or moved, a link that cannot be resolved | **fails** |

A server having a bad moment (a government site answering 503 for a day) is not a dead link, so it no longer turns every run red.
**A warning is not a pass for hygiene.** It names a link nobody could open in that run; a link that stays in the warnings list for
weeks, or that always answers 500 or a 52x code (a dead origin), is a dead link and should be fixed or removed. That is why the default
set is narrow and only the four codes of a busy or briefly unavailable server warn; 500 and the rest stay errors. The set can be changed
with the `transient-status-codes` input.

The script also fails closed. With `fail-on-error` true (the default) all of these fail the job:

- lychee's report missing, unreadable or not a JSON object;
- a lychee exit code other than 0 or 2;
- an exit code 2 that the report does not explain (no entry listed);
- a report that does not add up: lychee's own `errors` and `timeouts` counts differ from the entries read, `total`, `error_map` or
  `timeout_map` is missing or of the wrong type, or an entry cannot be read (so a transient entry can never hide an error the script
  could not read);
- a run that found no links (unless `fail-if-empty` is false).

With `fail-on-error` false (report only) none of those, and no broken link, fails the job: they are all warnings, and only an empty run
(when `fail-if-empty` is true) can still fail it. Before this change a missing report could not happen; now that the script reads the
report, a report-only caller whose lychee run is cut short sees a warning, not a red job.

## Inputs and outputs

`paths`, `fail-on-error`, `fail-if-empty` and `exclude` are as before. New and optional: `transient-errors-as-warnings` (default true;
false makes the transient results fail as before) and `transient-status-codes` (default `429,502,503,504`). Outputs: `broken-links` and
`unreachable-links`, the two counts.

lychee retries 5xx, 408, 429 and timeouts (four retries, five seconds apart here; each request times out after 20 seconds, so one link
that never answers takes about two minutes, measured at 125 seconds on a runner). It already limits each host to 10 requests at once,
50 ms apart (`--host-concurrency`, `--host-request-interval`), so many dead links on one host take longer. The job stops after 20 minutes.

## Pins and the permissions the job has

Both actions are pinned to a commit SHA (`actions/checkout` v4.3.0, `lycheeverse/lychee-action` v2.9.0), and the lychee version it
downloads is set in the workflow (`lycheeVersion`) instead of following the action's default. The action downloads the lychee binary
from the project's releases without checking a checksum; that is the action's behaviour, not something this workflow changes. The job
has `contents: read` and no other permission, and the report is written under the runner's temp folder.

## Callers depend on this repository's name

Callers use `Project-Arrakis/.github/.github/workflows/reusable-link-check.yml@main` (or a SHA). Renaming or moving this repository or
this file, or making the repository private, breaks every caller until each one is edited.

## Tests

`python3 -I link-check/test_classify_lychee.py` (also run by `link-check-test.yml`). The reports in `fixtures/reports` are real lychee
v0.24.2 output captured on GitHub's runners from one-file runs: a 503 (httpbin and the NIST page that started this), a timeout (an
address that never answers; its host name was replaced by a placeholder before committing), a 404, a missing internal file, and a 503 next to a missing file. Re-capture them when lychee is upgraded.
