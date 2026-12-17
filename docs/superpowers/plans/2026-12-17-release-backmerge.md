# Release Back-merge Implementation Plan

> **For agentic workers:** Use superpowers:executing-plans to implement this plan task-by-task.

**Goal:** Make the published `main` history reachable from `develop` on a completed release or hotfix.

**Architecture:** Use the published `main` ref in the local merge. Prefer the existing direct push when allowed. When a protected branch rejects that push, use a main-headed PR and verify remote ancestry after completion.

**Tech Stack:** Bash, Git, GitHub CLI, pytest.

**Spec:** `docs/superpowers/specs/2026-12-17-release-backmerge-design.md`.

## Global Constraints

Keep `--no-tag`, `--no-delete`, dry runs and both checkout modes usable. Tests use local Git remotes and stubbed GitHub calls.

## Review Focus

- Strict status blocks the merge, retains the PR URL, and prevents cleanup.
- A GitHub success response alone cannot establish remote ancestry.
- A transport or stale-ref push failure must retain Git's error and stop.
- A conflicting merge stops before advancing remote develop.
- A PR fallback must never reset or discard unrelated local develop commits.

### Task 1 — Change the executable release path

Delegate: codex — contained shell change with offline end-to-end tests, implemented natively on this host.

- [ ] Extend `tests/test_finish_live_e2e.py` and `tests/test_finish_worktree_e2e.py`. In both checkout modes, assert `git log origin/develop..origin/main` is empty after the finish. Test GitHub merge method, non-protection push error, and `BEHIND` with PR URL and retained release branch.
- [ ] Run those tests and verify the regressions fail.
- [ ] In `scripts/git-flow-finish.sh`, merge the fetched main tip directly. On a develop branch-protection rejection, reuse or open the exact same-repository `main` → `develop` PR. Verify the base and pin the head before the merge-commit operation. Let a `BEHIND` PR remain open. Verify ancestry before cleanup.
- [ ] Run `python3 -m pytest -q tests/test_finish_live_e2e.py tests/test_finish_worktree_e2e.py`.

### Task 2 — Align the manual command and release notes

Delegate: codex — contained template and documentation edits with an offline check, implemented natively on this host.

- [ ] Update the manual non-linked and linked examples in `commands/finish.md`. Take the back-merge from fetched main, cover the protected PR and strict stop, and keep cleanup after ancestry verification.
- [ ] Extend `tests/test_finish_md_worktree.py` to catch a return to a release-headed back-merge. Add a CHANGELOG entry.
- [ ] Run `python3 -m pytest -q tests/test_finish_md_worktree.py tests/test_finish_md_deploy_check.py`, then `./scripts/commit-preflight.sh` before committing.

## Failure Modes

- Fail-open paths. Abort on conflicts and failed fetches. Test that an old tracking ref cannot authorize cleanup.
- Exit codes. Distinguish a protection rejection from transport and stale-ref failures. Exercise `BEHIND` and the ordinary success path.
- Date boundaries. Release inputs here are branch refs, with no date-dependent logic.
- Doc counts. The command and changelog claim no counts.
- Broken Markdown. Keep both manual shell blocks executable and test the linked workflow.
- Unrelated changes. Verify branch protection and release files stay outside the diff.
- Inputs. Read the published branch refs from `origin`; read the PR head, base and state from GitHub. Test stale or missing refs and mismatched PRs.
- Bypass routes. A stale or incorrectly merged PR must not permit cleanup. Require ancestry of the fetched main commit on published develop before cleanup.
- Principles. Boundary discipline keeps Git push and GitHub error handling at their call sites. Idempotency reuses the exact open PR and skips an already integrated main. Tests assert published history and CLI effects.
