#!/usr/bin/env python3
"""
Validates `gh pr create` and `gh pr merge` Bash invocations against the
Git Flow base-branch matrix:

    feature/*  ->  develop               (direct merge only)
    hotfix/*   ->  main OR develop       (release PR + back-merge)
    release/*  ->  main OR develop       (release PR + back-merge)

Reads PreToolUse JSON from stdin. Emits a deny payload to stdout when the
command would create or merge a PR with the wrong base or exceeds the scan's
nesting limit.

Exit code is always 0 — the deny decision is conveyed via JSON on stdout
(PreToolUse's `permissionDecision` contract), not via exit code. Internal
exceptions fall through to a no-op (fail open) so a hook bug never blocks
legitimate work.
Spec: docs/superpowers/specs/2026-05-02-pr-base-enforcement-design.md
"""
from __future__ import annotations

import json
import os
import re
import shlex
import subprocess
import sys
from dataclasses import dataclass
from typing import Iterator, Optional


# ---------------------------------------------------------------------------
# Pure helpers
# ---------------------------------------------------------------------------

def expected_bases_for(branch: str) -> Optional[frozenset[str]]:
    """Return the set of allowed PR bases for a Git Flow branch, or None if not Git Flow.

    feature/* -> frozenset({"develop"})          (direct merge only)
    hotfix/*  -> frozenset({"main", "develop"})  (release PR + back-merge)
    release/* -> frozenset({"main", "develop"})  (release PR + back-merge)
    else       -> None  (sentinel: not Git Flow — pass through)
    """
    if branch.startswith("feature/"):
        return frozenset({"develop"})
    if branch.startswith("hotfix/"):
        return frozenset({"main", "develop"})
    if branch.startswith("release/"):
        return frozenset({"main", "develop"})
    return None


def canonical_base(bases: frozenset[str]) -> str:
    """Return the primary/canonical base from an allowed-bases set.

    Used for remediation hints so release/* and hotfix/* still suggest
    --base main (the release PR target) rather than develop (the back-merge).
    """
    return "main" if "main" in bases else "develop"


# Match --base VAL, --base=VAL, -B VAL. Captures VAL with surrounding quotes
# stripped. VAL stops at whitespace or end of string.
_BASE_FLAG_RE = re.compile(
    r"""(?:--base[=\s]+|-B\s+)        # flag form
        (?:(['"])(?P<quoted>[^'"]+)\1 # quoted value -> 'quoted'
          |(?P<bare>\S+))             # or bare value -> 'bare'
    """,
    re.VERBOSE,
)


def parse_base_flag(cmd: str) -> Optional[str]:
    """Extract the value of --base / --base= / -B from `cmd`.

    Returns None if the flag is absent. Quotes (single or double) are stripped.
    Shell expansions like $VAR are returned as the literal string '$VAR' so the
    caller can decide whether to enforce or fall through.
    """
    m = _BASE_FLAG_RE.search(cmd)
    if not m:
        return None
    return m.group("quoted") or m.group("bare")


# Match a whitespace-isolated integer (e.g. "42") or a /pull/<n> URL fragment.
# Whitespace lookarounds reject digits adjacent to non-whitespace, which
# happens to skip most flag tokens (--commit-id=abc123, etc.). Does NOT
# actively parse flags — see issue tracker for shlex-based hardening.
_PR_NUM_RE = re.compile(r"/pull/(\d+)|(?<!\S)(\d+)(?!\S)")


def parse_pr_number(cmd: str) -> Optional[str]:
    """Extract the PR number from a `gh pr merge` command.

    Recognizes bare integers (`gh pr merge 42`) and PR URLs (`.../pull/42`).
    Returns None if no number is present (gh would resolve from current branch).
    """
    # Strip the "gh pr merge" prefix and look at the rest.
    idx = cmd.find("gh pr merge")
    if idx < 0:
        return None
    tail = cmd[idx + len("gh pr merge"):]
    # Filter out tokens that start with `-` (flags) by matching only standalone
    # numeric tokens or /pull/<num>.
    for m in _PR_NUM_RE.finditer(tail):
        return m.group(1) or m.group(2)
    return None


_PR_ARGUMENT_RE = re.compile(r"#?([0-9]+)|.*/pull/([0-9]+)(?:[/?#].*)?", re.DOTALL)
# `gh pr merge` flags whose value is the next word. In a short cluster, only
# when the first of these letters is also the last letter.
_MERGE_VALUE_FLAG_RE = re.compile(
    r"--(?:author-email|body|body-file|subject|match-head-commit|repo)|-[^-AbFtR]*[AbFtR]"
)


def _merge_pr(cmd: str) -> Optional[tuple[str, str]]:
    """Return the PR number a `gh pr merge` command names, and what to look it up by.

    Only the command's arguments count, not text in a flag's value. A full URL is
    looked up whole, because its PR can be in another repository.
    """
    try:
        args = iter(shlex.split(cmd)[3:])
    except ValueError:
        number = parse_pr_number(cmd)  # Raw command from the parse-failure fallback.
        return (number, number) if number else None
    for arg in args:
        if arg.startswith("-"):
            if _MERGE_VALUE_FLAG_RE.fullmatch(arg):
                next(args, None)
        elif match := _PR_ARGUMENT_RE.fullmatch(arg):
            number = match[1] or match[2]
            # gh runs without a shell here, so it would not find a URL that holds a $.
            whole = arg.startswith(("https://", "http://")) and "$" not in arg
            return number, arg if whole else number
    return None


_BACKTICK_RE = re.compile(r"`(?:\\.|[^`\\])*`", re.DOTALL)
# A delimiter can mix plain, escaped and quoted parts, as in <<E'O'F.
_HEREDOC_RE = re.compile(
    r"""<<(-?)[ \t]*((?:\$?'[^'\n]*'|\$?"[^"\n]*"|\\.|\$(?!['"])|[^\s;&|()<>\\"'$])+)"""
    r"""(?=[\s;&|()<>]|$)"""
)
_HEREDOC_QUOTE_RE = re.compile(r"""\$?'([^']*)'|\$?"([^"]*)"|\\(.)""")
_REDIRECT_RE = re.compile(r"&>>?|>>|>&|<&|<>|>\||[<>]")
_ANSI_C_RE = re.compile(r"\$'(?:\\.|[^'\\])*'", re.DOTALL)
_ANSI_C_ESCAPE_RE = re.compile(
    r"\\(x[0-9A-Fa-f]{1,2}|u[0-9A-Fa-f]{1,4}|U[0-9A-Fa-f]{1,8}|[0-7]{1,3}|c(?:\\\\|.)|.)",
    re.DOTALL,
)
_ANSI_C_ESCAPES = {
    "a": "\a", "b": "\b", "e": "\x1b", "E": "\x1b", "f": "\f", "n": "\n", "r": "\r",
    "t": "\t", "v": "\v", "\\": "\\", "'": "'", '"': '"', "?": "?",
}
_MAX_SCAN_DEPTH = 32


class _ScanTooDeep(Exception):
    """The command exceeds the heredoc and substitution nesting limit."""


def _ansi_c_char(match: re.Match) -> str:
    """Return the character for one backslash escape of a $'...' string."""
    escape = match[1]
    head, rest = escape[0], escape[1:]
    if head in "xuU" and rest:
        code = int(rest, 16)
    elif head in "01234567":
        code = int(escape, 8) & 0xFF  # Bash keeps one byte.
    elif head == "c" and rest:
        code = 0x7F if rest[0] == "?" else ord(rest[0]) & 0x1F
    else:
        return _ANSI_C_ESCAPES.get(escape, match[0])
    # A surrogate or too large a value would raise later and allow the command.
    if code > 0x10FFFF or 0xD800 <= code <= 0xDFFF:
        return "\ufffd"
    return chr(code)


def _decode_ansi_c(text: str) -> str:
    """Decode the text between the quotes of $'...'. Bash ends the string at a NUL."""
    return _ANSI_C_ESCAPE_RE.sub(_ansi_c_char, text).split("\0", 1)[0]


def _heredoc_spans(
    text: str, start: int, heredocs: list[tuple[str, str]], in_quoted_substitution: bool,
) -> Iterator[tuple[str, int, int]]:
    """Locate each body and terminator, preserving the delimiter's quoting."""
    for dash, word in heredocs:
        delimiter = _HEREDOC_QUOTE_RE.sub(lambda m: m[1] or m[2] or m[3] or "", word)
        # With a plain delimiter, a line joined to the one before is not a terminator.
        joined = r"(?<!(?<!\\)\\\n)" if word == delimiter else ""
        indent = r"\t*" if dash else ""
        terminator = re.compile("^" + joined + indent + re.escape(delimiter) + "$", re.M)
        end = terminator.search(text, start + 1)
        kind = "data" if end and in_quoted_substitution else "script"
        if word == delimiter:
            kind = "expanding_" + kind
        body_end = end.start() if end else len(text)
        yield kind, start, body_end
        if end is None:
            return
        start = end.end()
        yield "data", body_end, start


def _shell_spans(
    text: str, *, heredoc_body: bool = False, in_quoted_substitution: bool = False,
    depth: int = 0,
) -> Iterator[tuple[str, int, int]]:
    """Locate control operators, redirections, scripts, substitutions and shell data."""
    quote = ""
    # Each $(...) has its own quote context. Bare parentheses in its body
    # (e.g. a subshell) must balance before the substitution can close.
    parens = []
    heredocs = []
    if depth > _MAX_SCAN_DEPTH:
        raise _ScanTooDeep
    word_start = 0
    i = 0
    while i < len(text):
        ch = text[i]
        # Quotes in an expanding heredoc are prose. A substitution within
        # it still opens a fresh shell context with normal quoting rules.
        in_prose = heredoc_body and not parens
        if not (quote or parens or heredoc_body) and (ch.isspace() or ch in "();|&<>"):
            # A numeric word adjacent to a redirect is its file descriptor.
            word = text[word_start:i]
            fd_start = word_start if word.isascii() and word.isdigit() else i
            word_start = i + 1
        if ch == "$" and not quote and not in_prose:
            if text.startswith("$$", i):  # The process id. A quote after it is a normal one.
                i += 2
                continue
            if match := _ANSI_C_RE.match(text, i):
                if not parens:
                    yield "ansi_c", i, match.end()
                i = match.end()
                continue
            if not parens and text.startswith('$"', i):
                yield "dollar_quote", i, i + 1
        if not quote and not in_prose and text.startswith("\\$(", i):
            # The escaped dollar does not open a command substitution. Keep
            # its apparent body out of the search for command words as well.
            parens.append((i, quote, heredocs))
            heredocs = []
            i += 3
            continue
        if ch == "\\" and quote != "'":
            end = i + (3 if text.startswith("\\\r\n", i) else 2)
            if not parens and text[end - 1:end] == "\n":
                yield "continuation", i, end
            i = end
            continue
        if ch == quote:
            quote = ""
        elif not in_prose and not quote and ch in ("'", '"'):
            quote = ch
        elif quote != "'" and text.startswith("$(", i):
            parens.append((i, quote, heredocs))
            quote = ""
            heredocs = []
            i += 2
            continue
        elif quote != "'" and ch == "`":
            match = _BACKTICK_RE.match(text, i)
            if not match:
                break
            if not parens:
                yield "substitution", i, match.end()
            i = match.end()
            continue
        elif not quote and not in_prose:
            if ch == "(" and parens:
                parens.append((i, quote, heredocs))
                heredocs = []
            elif ch == ")" and parens:
                start, quote, heredocs = parens.pop()
                if not parens:
                    kind = "data"
                    if text[start] == "$":
                        kind = "quoted_substitution" if quote == '"' else "substitution"
                    yield kind, start, i + 1
            elif ch == "#" and (i == 0 or text[i - 1].isspace() or text[i - 1] in ";&|()"):
                end = text.find("\n", i)
                if end < 0:
                    end = len(text)
                if not parens:
                    yield "data", i, end
                    word_start = end
                i = end
                continue
            elif text.startswith("<<<", i):  # here-string
                if not parens:
                    yield "here_string", fd_start, i + 3
                    word_start = i + 3
                i += 3
                continue
            elif text.startswith("<<", i):
                match = _HEREDOC_RE.match(text, i)
                if match:
                    if not parens:
                        yield "redirect", fd_start, match.start(2)
                        word_start = match.end()
                    dash, delimiter = match.groups()
                    heredocs.append((dash, delimiter))
                    if depth + len(heredocs) > _MAX_SCAN_DEPTH:
                        raise _ScanTooDeep
                    i = match.end()
                    continue
            elif ch == "\n" and heredocs:
                for kind, start, i in _heredoc_spans(text, i, heredocs, in_quoted_substitution):
                    if not parens:
                        yield kind, start, i
                heredocs.clear()
                if not parens:
                    word_start = i
                continue
            elif not parens and (ch in ";\n" or text.startswith(("&&", "||"), i)):
                end = i + (1 if ch in ";\n" else 2)
                # A pending heredoc belongs to this line even across a ';'.
                yield "operator" if heredocs else "chain", i, end
                word_start = end
                i = end
                continue
            elif not parens and ch in "<>&" and (redirect := _REDIRECT_RE.match(text, i)):
                yield "redirect", fd_start if ch != "&" else i, redirect.end()
                word_start = i = redirect.end()
                continue
            elif not parens and ch in "()|&":
                yield "operator", i, i + 1
        i += 1

    # A missing ')' still leaves a substitution body to validate.
    if parens and text[parens[0][0]] == "$":
        start, outer_quote, _ = parens[0]
        kind = "open_quoted_substitution" if outer_quote == '"' else "open_substitution"
        yield kind, start, len(text)


def _join_lines(text: str, **scan) -> str:
    """Remove line continuations, as Bash does before it reads words."""
    parts = []
    start = 0
    for kind, left, right in _shell_spans(text, **scan):
        if kind == "continuation":
            parts.append(text[start:left])
            start = right
    parts.append(text[start:])
    return "".join(parts)


def split_command_chain(cmd: str) -> list[str]:
    """Split at unquoted &&, ||, semicolons and newlines outside substitutions."""
    parts = []
    start = 0
    for kind, left, right in _shell_spans(cmd):
        if kind == "chain":
            part = cmd[start:left]
            if part.strip():
                parts.append(part)
            start = right
    if cmd[start:].strip():
        parts.append(cmd[start:])
    return parts


# Extract a leading `cd <path>` from a command chain so we can run git/gh in
# the right directory. Mirrors the pattern in .claude/hooks/prevent-direct-push.py.
# Handles quoted paths and ~/$VAR expansions via os.path.expanduser/expandvars.
_CD_PREFIX_RE = re.compile(
    r"""(?:^|[;&|]\s*)        # at start of command or after a connector
        cd\s+
        (?:'(?P<sq>[^']+)'    # single-quoted path
          |"(?P<dq>[^"]+)"    # double-quoted path
          |(?P<bare>\S+))     # or bare (no whitespace)
    """,
    re.VERBOSE,
)


def extract_cwd(cmd: str) -> Optional[str]:
    """Return the first `cd <path>` target in the command, or None.

    Performs ~ and $VAR expansion. Returns None if no cd prefix found, or if
    the expanded path doesn't exist (caller should fall back to default CWD).
    """
    m = _CD_PREFIX_RE.search(cmd)
    if not m:
        return None
    path = m.group("sq") or m.group("dq") or m.group("bare")
    path = os.path.expanduser(os.path.expandvars(path))
    if not os.path.isdir(path):
        return None
    return path


# ---------------------------------------------------------------------------
# Shell I/O wrappers — tests can patch these or use temp_git_repo / gh_stub.
# All wrappers fail open: any non-zero exit or exception returns None / False.
# ---------------------------------------------------------------------------

def _run(cmd: list[str], timeout: float = 5.0, cwd: Optional[str] = None) -> Optional[str]:
    """Run a command; return stdout stripped, or None on any failure."""
    try:
        result = subprocess.run(
            cmd, capture_output=True, text=True, timeout=timeout, check=False, cwd=cwd
        )
    except (subprocess.TimeoutExpired, FileNotFoundError, OSError, UnicodeDecodeError):
        return None
    if result.returncode != 0:
        return None
    return result.stdout.strip()


def current_branch(cwd: Optional[str] = None) -> Optional[str]:
    """Return the current branch name, or None on detached HEAD / git failure."""
    return _run(["git", "symbolic-ref", "--short", "HEAD"], cwd=cwd)


def has_develop_branch(cwd: Optional[str] = None) -> bool:
    """Return True if the local repo has a 'develop' branch."""
    return _run(["git", "rev-parse", "--verify", "--quiet", "develop"], cwd=cwd) is not None


def pr_refs_for(
    pr: str, cwd: Optional[str] = None, repo: Optional[str] = None
) -> Optional[tuple[str, str]]:
    """Return (baseRefName, headRefName) for a PR number or URL, or None on failure."""
    args = ["gh", "pr", "view", pr, "--json", "baseRefName,headRefName"]
    if repo is not None:
        args.extend(["--repo", repo])
    raw = _run(args, timeout=10.0, cwd=cwd)
    if raw is None:
        return None
    try:
        data = json.loads(raw)
        return (data["baseRefName"], data["headRefName"])
    except (json.JSONDecodeError, KeyError, TypeError):
        return None


def pr_for_branch(
    branch: str, cwd: Optional[str] = None, repo: Optional[str] = None
) -> Optional[str]:
    """Resolve the open PR number for a branch name, or None if not found."""
    args = ["gh", "pr", "list", "--head", branch, "--json", "number"]
    if repo is not None:
        args.extend(["--repo", repo])
    raw = _run(args, timeout=10.0, cwd=cwd)
    if raw is None:
        return None
    try:
        data = json.loads(raw)
        if not data:
            return None
        return str(data[0]["number"])
    except (json.JSONDecodeError, KeyError, IndexError, TypeError):
        return None


# ---------------------------------------------------------------------------
# Decision + diagnostic templates
# ---------------------------------------------------------------------------

@dataclass
class Decision:
    allow: bool
    reason: str = ""


def diag_wrong_base_pr(
    *, pr_num: str, actual: str, expected: str, branch_type: str, lookup: Optional[str] = None,
) -> str:
    return (
        f'✗ ABORTING: PR #{pr_num} has base "{actual}", expected "{expected}".\n'
        f"{branch_type} branches must merge to {expected}, not {actual}.\n\n"
        f"To fix:\n"
        f"  gh pr edit {lookup or pr_num} --base {expected}\n\n"
        f"Then re-run."
    )


def diag_wrong_base_create(*, actual: str, expected: str, branch_type: str, rest_of_args: str) -> str:
    return (
        f'✗ BLOCKED: cannot create {branch_type} PR with --base "{actual}".\n'
        f"{branch_type} branches must merge to {expected} per Git Flow.\n\n"
        f"To fix, re-run with:\n"
        f"  gh pr create --base {expected} {rest_of_args}".rstrip()
    )


def diag_missing_base_create(*, expected: str, branch_type: str, rest_of_args: str) -> str:
    return (
        f"✗ BLOCKED: gh pr create on {branch_type} branch requires explicit --base {expected}.\n\n"
        f"The repo default branch is typically main, which would silently create a wrong-base PR.\n"
        f"Always pass --base explicitly per Git Flow.\n\n"
        f"To fix, re-run with:\n"
        f"  gh pr create --base {expected} {rest_of_args}".rstrip()
    )


# ---------------------------------------------------------------------------
# Subcommand handlers
# ---------------------------------------------------------------------------

def _branch_type_label(branch: str) -> str:
    """e.g. 'feature/foo' -> 'feature/*'. Used in diagnostic messages."""
    if "/" in branch:
        return branch.split("/", 1)[0] + "/*"
    return branch


def _strip_create_args_for_remediation(cmd: str) -> str:
    """Strip 'gh pr create' and any --base/-B flag from cmd, leaving the rest."""
    s = cmd
    idx = s.find("gh pr create")
    if idx >= 0:
        s = s[idx + len("gh pr create"):].strip()
    s = _BASE_FLAG_RE.sub("", s).strip()
    return s


def check_create(cmd: str, cwd: Optional[str] = None) -> Decision:
    """Validate a single `gh pr create ...` command segment."""
    branch = current_branch(cwd=cwd)
    if branch is None:
        return Decision(allow=True)  # detached HEAD — pass through

    bases = expected_bases_for(branch)
    if bases is None:
        return Decision(allow=True)  # not Git Flow — pass through

    # Single-trunk repo without 'develop' is not a Git Flow repo even if the
    # branch happens to start with 'feature/'. Pass-through.
    if bases == frozenset({"develop"}) and not has_develop_branch(cwd=cwd):
        return Decision(allow=True)

    actual = parse_base_flag(cmd)
    rest = _strip_create_args_for_remediation(cmd)
    branch_type = _branch_type_label(branch)
    hint_base = canonical_base(bases)

    if actual is None:
        return Decision(
            allow=False,
            reason=diag_missing_base_create(
                expected=hint_base, branch_type=branch_type, rest_of_args=rest
            ),
        )
    if actual.startswith("$"):
        # Shell expansion — can't evaluate. Allow + warn.
        print(
            f"⚠️  check-pr-base: --base value is shell expansion ({actual}); "
            f"skipping enforcement. Verify the resolved base is one of {sorted(bases)}.",
            file=sys.stderr,
        )
        return Decision(allow=True)
    if actual not in bases:
        return Decision(
            allow=False,
            reason=diag_wrong_base_create(
                actual=actual, expected=hint_base, branch_type=branch_type, rest_of_args=rest
            ),
        )
    return Decision(allow=True)


_REPO_FLAG_RE = re.compile(r"-R|--repo|(?:-R=?|--repo=)(.*)", re.DOTALL)


def _merge_repo(cmd: str) -> Optional[str]:
    """Read the repository flag as an argument, including after the PR number."""
    try:
        args = shlex.split(cmd)
    except ValueError:
        args = cmd.split()  # Raw command from the legacy detection fallback.
    for i, arg in enumerate(args):
        match = _REPO_FLAG_RE.fullmatch(arg)
        if match:
            if match[1] is not None:
                return match[1]
            if i + 1 < len(args):
                return args[i + 1]
    return None


def check_merge(cmd: str, cwd: Optional[str] = None) -> Decision:
    """Validate a single `gh pr merge ...` command segment."""
    repo = _merge_repo(cmd)
    pr = _merge_pr(cmd)
    if pr is None:
        # gh resolves from current branch when the number is omitted.
        branch = current_branch(cwd=cwd)
        if branch is None:
            return Decision(allow=True)
        pr_num = pr_for_branch(branch, cwd=cwd, repo=repo)
        if pr_num is None:
            return Decision(allow=True)  # gh would fail naturally
        pr = pr_num, pr_num

    pr_num, lookup = pr
    refs = pr_refs_for(lookup, cwd=cwd, repo=repo)
    if refs is None:
        return Decision(allow=True)  # gh failure — fail open
    actual_base, head = refs

    bases = expected_bases_for(head)
    if bases is None:
        return Decision(allow=True)  # PR is not from a Git Flow branch

    if actual_base not in bases:
        return Decision(
            allow=False,
            reason=diag_wrong_base_pr(
                pr_num=pr_num,
                lookup=lookup,
                actual=actual_base,
                expected=canonical_base(bases),
                branch_type=_branch_type_label(head),
            ),
        )
    return Decision(allow=True)


_CMDSUB_PLACEHOLDER = "$__cmdsub__"
# Preserve legacy detection on shlex parse failures.
_GH_PR_CREATE_RE = re.compile(r"(?:^|[\s;&|])gh\s+pr\s+create\b")
_GH_PR_MERGE_RE = re.compile(r"(?:^|[\s;&|])gh\s+pr\s+merge\b")
_FLAGS = r"(?:\s+-\S+(?:\s+[^-\s]\S*)?)*"
# After a parse failure, also match gh by path or with global flags.
_GH_PR_FALLBACK_RE = re.compile(
    r"""(?:^|[\s;&|])(?:[^\s;&|()'"`]*/)?gh"""
    rf"""(?P<gh_flags>{_FLAGS})\s+pr(?P<pr_flags>{_FLAGS})\s+(?P<subcommand>create|merge)\b"""
)
_SHELLS = frozenset({"bash", "sh", "zsh", "dash", "ksh", "ash", "fish"})
_SHELL_WORD_RE = re.compile(rf"(?<![\w.-])(?:{'|'.join(sorted(_SHELLS))})(?![\w.-])")
_COMMAND_OPTION_RE = re.compile(r"-[A-Za-z]*c[A-Za-z]*")


def _targets_in_words(tokens: list[str], subcommand: str) -> Iterator[str]:
    """Match gh with global options before or after pr in one command's argv."""
    j = 0
    for k, token in enumerate(tokens):
        if k < j:
            continue  # Already read as an option of the previous gh.
        # A variable or a substitution can hold the path to gh.
        if os.path.basename(token) != "gh" and not token.startswith("$"):
            continue
        j = k + 1
        repo = None
        for expected in ("pr", subcommand):
            while j < len(tokens) and tokens[j].startswith("-"):
                match = _REPO_FLAG_RE.fullmatch(tokens[j])
                j += 1
                if match:
                    repo = match[1]
                    if repo is None and j < len(tokens):
                        repo = tokens[j]
                        j += 1
            if j == len(tokens) or tokens[j] != expected:
                break
            j += 1
        else:
            args = tokens[j:]
            if repo is not None:
                args.extend(["--repo", repo])
            yield shlex.join(["gh", "pr", subcommand, *args])


def _scripts_in_words(tokens: list[str]) -> Iterator[str]:
    """Find words that eval or a shell's -c option may run as commands.

    Every word after -c counts, so an option between -c and the script hides nothing.
    """
    in_shell = False
    for k, token in enumerate(tokens):
        if token == "eval":
            yield " ".join(tokens[k + 1:])
            return
        if in_shell and _COMMAND_OPTION_RE.fullmatch(token):
            yield from tokens[k + 1:]
            return
        in_shell = in_shell or os.path.basename(token) in _SHELLS


def _fallback_targets(source: str, subcommand: str) -> Iterator[str]:
    """Match commands that shlex cannot parse and the legacy pattern misses."""
    legacy_re = _GH_PR_CREATE_RE if subcommand == "create" else _GH_PR_MERGE_RE
    for m in _GH_PR_FALLBACK_RE.finditer(source):
        if m["subcommand"] != subcommand or legacy_re.fullmatch(m[0]):
            continue
        target = f"gh pr {subcommand}{source[m.end():]}"
        repo = _merge_repo(m["pr_flags"] + m["gh_flags"])
        yield target if repo is None else f"{target} --repo {repo}"


def _script_targets(
    script: str, subcommand: str, *, depth: int, in_quoted_substitution: bool = False,
) -> Iterator[str]:
    """Collect targets from each command in a substitution or heredoc body."""
    for part in split_command_chain(script):
        yield from _gh_pr_targets(
            part, subcommand, depth=depth, in_quoted_substitution=in_quoted_substitution,
        )


def _command_words(chunks: list[tuple[str, str]]) -> tuple[list[str], list[str]]:
    """Read a command split at redirects. Return its words and its here-strings."""
    words = []
    here_strings = []
    for redirect, chunk in chunks:
        lex = shlex.shlex(chunk, posix=True, punctuation_chars=True)
        lex.whitespace_split = True
        lex.commenters = ""  # _shell_spans already removed shell comments.
        if redirect:
            target = next(lex, "")
            if redirect == "here_string":
                here_strings.append(target)
        words.extend(lex)
    return words, here_strings


def _gh_pr_targets(
    segment: str, subcommand: str, *, depth: int = 0, in_quoted_substitution: bool = False,
    expanding_body: Optional[str] = None,
) -> list[str]:
    """Collect PR commands, including those in substitutions and heredoc bodies."""
    scan = {
        "heredoc_body": expanding_body is not None,
        "in_quoted_substitution": in_quoted_substitution,
        "depth": depth,
    }
    source = _join_lines(segment, **scan)
    # A shell on the opening line may run a heredoc body that is data otherwise.
    if _SHELL_WORD_RE.search(source.split("\n", 1)[0]):
        scan["in_quoted_substitution"] = False
    targets = []
    commands = []
    chunks = []
    quoted_bodies = []
    redirect = ""
    words = []
    start = 0
    for kind, left, right in _shell_spans(source, **scan):
        words.append(source[start:left])
        if kind in ("chain", "operator", "redirect", "here_string"):
            chunks.append((redirect, "".join(words)))
            words = []
            redirect = kind if kind in ("redirect", "here_string") else ""
            if not redirect:
                commands.append(chunks)
                chunks = []
        elif kind.endswith("substitution"):
            body = source[left:right]
            body = body[2:] if body.startswith("$(") else body[1:]
            if not kind.startswith("open_"):
                body = body[:-1]
            if kind in ("quoted_substitution", "open_quoted_substitution"):
                quoted_bodies.append(body)
            else:
                targets.extend(_script_targets(body, subcommand, depth=depth + 1))
            words.append(_CMDSUB_PLACEHOLDER)
        elif kind == "ansi_c":
            words.append(shlex.quote(_decode_ansi_c(source[left + 2:right - 1])))
        elif kind == "dollar_quote":
            words.append("")  # Drop the $.
        elif kind in ("expanding_script", "expanding_data"):
            targets.extend(_gh_pr_targets(
                source[left:right], subcommand, depth=depth + 1, expanding_body=kind,
            ))
            words.append(" ")
        elif kind == "script":
            targets.extend(_script_targets(source[left:right], subcommand, depth=depth + 1))
            words.append(" ")
        else:
            words.append(" ")
        start = right
    words.append(source[start:])
    if expanding_body:
        # Check expansions first, then read the expanded body if it is a script.
        if expanding_body == "expanding_script":
            # Bash removes one layer of heredoc escapes before the shell reads it.
            body = re.sub(r"\\([$`\\])", r"\1", "".join(words))
            targets.extend(_script_targets(body, subcommand, depth=depth))
        return targets
    chunks.append((redirect, "".join(words)))
    commands.append(chunks)

    outer_targets = []
    scripts = []
    try:
        for chunks in commands:
            tokens, here_strings = _command_words(chunks)
            outer_targets.extend(_targets_in_words(tokens, subcommand))
            scripts.extend(here_strings)
            scripts.extend(_scripts_in_words(tokens))
    except ValueError:
        legacy_re = _GH_PR_CREATE_RE if subcommand == "create" else _GH_PR_MERGE_RE
        outer_targets = [segment] if legacy_re.search(" " + source) else []
        outer_targets.extend(_fallback_targets(source, subcommand))
    for body in quoted_bodies:
        # A heredoc in "$(...)" is data unless its output may become a script.
        targets.extend(_script_targets(
            body, subcommand, depth=depth + 1, in_quoted_substitution=not scripts,
        ))
    for script in scripts:
        # Double quotes drop these backslashes, but shlex keeps them.
        script = re.sub(r"\\([$`])", r"\1", script)
        targets.extend(_script_targets(script, subcommand, depth=depth + 1))
    targets.extend(outer_targets)
    return targets


def dispatch(cmd: str) -> Decision:
    """Validate PR commands in the chain and deny commands that exceed the scan limit."""
    cwd = extract_cwd(cmd)
    try:
        for segment in split_command_chain(cmd):
            for target in dict.fromkeys(_gh_pr_targets(segment, "create")):
                d = check_create(target, cwd=cwd)
                if not d.allow:
                    return d
            for target in dict.fromkeys(_gh_pr_targets(segment, "merge")):
                d = check_merge(target, cwd=cwd)
                if not d.allow:
                    return d
    except _ScanTooDeep:
        return Decision(allow=False, reason="Command is nested too deeply to check. Simplify it and retry.")
    return Decision(allow=True)


# ---------------------------------------------------------------------------
# main
# ---------------------------------------------------------------------------

def main() -> None:
    try:
        payload = json.load(sys.stdin)
        cmd = payload.get("tool_input", {}).get("command", "")
        decision = dispatch(cmd)
    except Exception:
        # Hook bug or malformed payload — fail open with traceback to stderr.
        import traceback
        traceback.print_exc(file=sys.stderr)
        sys.exit(0)

    if decision.allow:
        sys.exit(0)

    print(
        json.dumps(
            {
                "hookSpecificOutput": {
                    "hookEventName": "PreToolUse",
                    "permissionDecision": "deny",
                    "permissionDecisionReason": decision.reason,
                }
            }
        )
    )
    sys.exit(0)


if __name__ == "__main__":
    main()
