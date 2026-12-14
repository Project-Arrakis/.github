# Link check

`reusable-link-check.yml` runs [lychee](https://github.com/lycheeverse/lychee) over a repository's markdown and decides the result with
`link-check/classify_lychee.py`, from lychee's JSON report.

## What fails and what only warns

| Link result | Job |
|---|---|
| answers 200-series or a redirect | passes |
| answers 5xx or 429, or times out (after four retries five seconds apart) | passes, with a warning annotation and a line in the job summary |
| answers 404 or another 4xx, an internal file that is missing or moved, a link that cannot be resolved | **fails** |

A server having a bad moment (a government site answering 503 for a day) is not a dead link, so it no longer turns every run red. A
link that stays in the warnings list for weeks is still worth reading by hand: the warning names it.

The classifier also fails closed: lychee's report missing or unreadable, a lychee exit code other than 0 or 2, an exit code 2 that the
report does not explain, and a run that found no links (unless `fail-if-empty` is false) all fail the job.

## Inputs

`paths`, `fail-on-error`, `fail-if-empty` and `exclude` are as before. `transient-errors-as-warnings` (default true) turns the
warning behaviour off. `tools-ref` (default `main`) is where `classify_lychee.py` is read from; pass the SHA the workflow is pinned at
to pin the script too.

## Pins

`lycheeverse/lychee-action` is pinned to a commit SHA (v2.9.0), and the lychee version it downloads is set in the workflow
(`lycheeVersion`) instead of following the action's default. The action downloads the lychee binary from the project's releases
without checking a checksum; that is the action's behaviour, not something this workflow changes.

## Tests

`python3 -I link-check/test_classify_lychee.py` (also run by `link-check-test.yml`).
