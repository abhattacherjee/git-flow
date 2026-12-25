# check-pr-base: wrapped commands and PR URLs (#67, #68)

**Goal:** the PR-base guard sees a PR create or merge inside a shell wrapper, through a path to `gh`, or after a tokenizing failure. A merge by URL is checked in the URL's repository.

**Code:** `hooks/check-pr-base.py` only. **Tests:** `tests/test_hook_e2e.py`, all with the `gh` stub.

## Design

Each rule errs towards scanning too much. A guard that guesses who runs a string is easy to slip past.

1. `gh` matches by basename, so `/opt/homebrew/bin/gh` and `./gh` count. So does any word that starts with `$` right before `pr create` or `pr merge`. `$'...'` and `$"..."` are read as Bash reads them, so their words are not mistaken for variables.
2. After a command is tokenized, words that a shell may run are scanned as commands, one level deeper:
   - every word after a `-c` option (also `-lc`, `-ec`) of `bash`, `sh`, `zsh`, `dash`, `ksh`, `ash` or `fish`;
   - the words after `eval`, joined with spaces;
   - every `<<<` word, whatever command reads it, as heredoc bodies are today.
3. A double-quoted `$(...)` is scanned once, after the words of its pipeline are known. If any command of the pipeline has a script word, heredoc bodies inside the substitution are commands. If not, they stay data, as today, unless a shell name is on the line that opens the heredoc.
4. Script words lose the backslash in `\$` and `` \` `` before the scan. `shlex` does not say which quotes a word had, so a single-quoted `\$(...)` is scanned too.
5. Line continuations are removed by the scanner, which knows quotes, comments and heredocs. A heredoc delimiter can mix plain, escaped and quoted parts. When `shlex` still fails, as on an unclosed quote, the existing pattern still runs. A second pattern adds flags around `pr` and a path to `gh`. It yields `gh pr <sub>` plus the rest of the text, so `--base` still counts.
6. `gh pr merge` names its PR with its first argument that is a number or holds `/pull/N`. Text in a flag's value never counts. A full URL is passed whole to `gh pr view`. A URL that holds a `$` is looked up by its number. With no such argument, the hook uses the current branch.

**Principles:** none changed the design.

## Task 1: Find wrapped commands and `gh` paths

Delegate: claude — no Codex builds until Dec 29, and it edits a guard.

- [x] E2E deny tests: `bash -c`, `sh -c`, `eval`, `bash <<<`, an absolute path, and the quoted-heredoc forms.
- [x] E2E allow tests: the same wrappers with the right base, and wrapper text that is data.
- [x] Implement design points 1 to 4.

## Task 2: Parse-failure fallback

Delegate: claude — no Codex builds until Dec 29, and it edits a guard.

- [x] E2E tests with `-R` and `--repo` after an ANSI-C string, for create and merge. The merge test checks the stub's argument log.
- [x] Implement design point 5.

## Task 3: Merge by URL

Delegate: claude — no Codex builds until Dec 29, and it edits a guard.

- [x] E2E tests: the lookup names `other/repo`, a merge into `main` by URL is denied, and a number before a URL in `--body` still wins.
- [x] Implement design point 6.

## Task 4: Docs and decision comparison

Delegate: claude — short prose, and a check of the whole branch.

- [x] CHANGELOG and README.
- [x] Run every e2e test command inside `bash -c`, `eval` and `bash <<<`. The decision must match the bare command. Explain each exception.

## Failure modes

- **Fail-open paths:** an exception in the new code allows the whole command. Tests: a bare `bash -c`, `eval` or `<<<` before a wrong-base create is still denied, with no traceback.
- **Exit codes:** the hook always exits 0 and denies through JSON. No change.
- **Date boundaries:** no dates.
- **Doc counts:** none planned. Check the CHANGELOG text against the diff.
- **Broken Markdown:** CHANGELOG lines go inside the existing `### Fixed` list.
- **Unrelated changes:** only the files named above.
- **Inputs:** the payload on stdin, `git` and `gh`. No new file is read.
- **Bypass routes:**
  - Cheapest: `bash -c "$(cat <<'EOF' ...)"`. Planned test: denied.
  - `bash -c "echo \$(...)"` hides the command behind an escape. Planned test: denied.
  - Nested wrappers past the depth limit. Planned test: denied as too deep.

## Stricter than today

- `cat <<< '...'` with a wrong-base PR command in the string is denied, as a heredoc is.
- `bash -c '... \$(...)'` in single quotes is denied, though the inner shell would not run it.
- A wrong-base PR command in any word after a shell's `-c` is denied, even a word the script only prints.

## Looser than today

A `<<<` word no longer splits its command in two. `gh pr create <<< body --base develop` is allowed, because its base is `develop`. `cat <<< gh pr create` is allowed, because only the word `gh` is the string and no PR command runs. A heredoc opener no longer splits its command either. `gh pr merge --body 'fixes 7'` now checks the current branch's PR, as `gh` does, not PR 7.

## Known limits

These still pass: a script piped from `echo` or `printf`, `su -c`, `ssh`, `python -c`, `env -S`, a script in a variable, and a script file. A heredoc body is also missed when `eval` wraps two nested quoted `$(...)`, and when a shell reads a heredoc in a quoted `$(...)` but its name is not on the opening line. A `cd` inside a wrapped script does not change where the hook looks up the branch.
