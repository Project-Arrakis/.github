# Claude review

`reusable-claude-review.yml` has Claude review a pull request with the `pr-review-toolkit` plugin and post one comment.
It is advice: it does not approve, push or block a merge, and it is not meant to be a required check.

## Setting a repository up

1. Make a token with `claude setup-token` and save it as the Actions secret `CLAUDE_CODE_OAUTH_TOKEN` (repository or
   organisation). The reviews count against that account's plan limits, and the token stops working if the account does.
2. Add the caller shown in the header of the workflow, pinned to a commit SHA of this repository.

Do the secret first: without it the job fails.

## What it will and will not do

- Runs for pull requests from branches of the same repository. Forks and bot authors (Dependabot among them) are skipped,
  and a skipped job shows as passed: it is not a review.
- Fails if the secret is missing or no comment was posted.
- Loads no settings or hooks from the pull request's checkout. The plugin and the actions are pinned by commit.
- Claude reads the changes, so text in a pull request can try to steer it. Its tools are limited to reading files and
  reading and commenting on pull requests; the job token can write to pull requests of that repository and nothing else.
- Anyone who can push a branch can also edit the caller workflow. The token is only as safe as the list of people with
  write access.

## Updating the pins

Change the SHA of the action or the plugins repository in the workflow in a pull request, after reading what changed.
