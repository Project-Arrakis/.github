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
- a report that does not add up: lychee counts every response in `total` and in exactly one of `successful`, `unknown`,
  `unsupported`, `timeouts`, `excludes` and `errors` (read from lychee v0.24.2's source and true on all eleven real reports here), and
  the script fails on a counter that is missing, not a whole number or negative, on counters that do not add up to `total`, on
  `errors` or `timeouts` that differ from the entries listed, on `error_map` or `timeout_map` missing or of the wrong type, on an
  entry that cannot be read, and on a lychee exit code that contradicts the counters (lychee exits 2 exactly when `errors` or
  `timeouts` is not zero). So a warning can never hide a failure that sits in no map;
- any link with an `unknown` status (lychee could not tell if it works; in v0.24.2 this only comes from mail addresses, which this
  workflow does not ask lychee to check, so one is unexpected);
- a run that found no links (unless `fail-if-empty` is false).

With `fail-on-error` false (report only) none of those, and no broken link, fails the job: they are all warnings. The job can still
fail for other reasons, and callers should expect them: an empty run (when `fail-if-empty` is true), an invalid
`transient-status-codes`, a failing lychee step (for instance its binary cannot be downloaded), the job's time limit (see below), and
a crash of the deciding script. Those fail closed on purpose. Before this change a missing report could not happen; now that the
script reads the report, a report-only caller whose lychee run is cut short sees a warning, not a red job.

Counted links: lychee counts every occurrence. The same 503 linked from two files, or twice in one file, is two warnings (the real
reports `dup503` and `sameline`), and the same missing file linked from two files is two errors (`dupmissing`); a redirect chain that
ends in a 404 is one error (`redirect404`). Excluded links, `mailto:` and `tel:` links and unsupported schemes are counted but never
fail the job (`misc`). The `cached` counter only counts answers read from lychee's on-disk cache, which this workflow does not use, so a
cached duplicate cannot produce a false failure here.

## Inputs and outputs

`paths`, `fail-on-error`, `fail-if-empty` and `exclude` are as before. New and optional: `transient-errors-as-warnings` (default true;
false makes the transient results fail as before), `transient-status-codes` (default `429,502,503,504`; a code listed here never fails
the job, so only 408, 429 and 5xx codes are accepted, and the list is checked as one whole string, newlines included) and
`timeout-minutes` (default 20). Outputs: `broken-links` and `unreachable-links`, the two counts.

**Behaviour change: time.** Before this change lychee retried three times one second apart, so a link that never answered cost less, and
the job had GitHub's six-hour limit. Now such a link takes about two minutes (measured: 125 seconds) and the job is cancelled after `timeout-minutes` (20), also in report-only mode, so a
caller with many slow dead links on one host may need a larger value.

lychee retries 5xx, 408, 429 and timeouts (four retries, five seconds apart here; each request times out after 20 seconds, so one link
that never answers takes about two minutes, measured at 125 seconds on a runner). It already limits each host to 10 requests at once,
50 ms apart (`--host-concurrency`, `--host-request-interval`), so many dead links on one host take longer.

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
v0.24.2 output captured on GitHub's runners from small fixture runs: a 503 (httpbin and the NIST page that started this), a timeout
(an address that never answers), a 404, a missing internal file, a 503 next to a missing file, the same 503 and the same missing file
linked from two files (`dup503`, `dupmissing`), repeats in one file and on one line (`sameline`), a redirect chain ending in a 404
(`redirect404`) and a run with an excluded link, a mail link, a telephone link and an unsupported scheme (`misc`). Two strings were
replaced by placeholders before committing so the public-text scan passes: the host name of the never-answering address in
`timeout.json` and the mail address in `misc.json`. Re-capture them when lychee is upgraded.

The tests also run the whole `run:` block of the "Decide the result" step under `bash -e` with the environment the workflow gives it,
and the "Check the inputs" step, so the command line, the flag parsing and the heredoc are exercised, not only the script's
functions. One test mutates the command line five ways (drops or hard-codes an argument) and requires each mutation to change a
result the other tests assert.
