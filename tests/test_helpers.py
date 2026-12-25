"""Pure-function unit tests for hooks/check-pr-base.py."""
from __future__ import annotations

import importlib.util
import subprocess
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent
HOOK_SCRIPT = REPO_ROOT / "hooks" / "check-pr-base.py"


def _load_hook_module():
    spec = importlib.util.spec_from_file_location("check_pr_base", HOOK_SCRIPT)
    module = importlib.util.module_from_spec(spec)
    sys.modules["check_pr_base"] = module
    spec.loader.exec_module(module)
    return module


hook = _load_hook_module()


# expected_bases_for ----------------------------------------------------------

def test_expected_bases_for_feature():
    assert hook.expected_bases_for("feature/foo") == frozenset({"develop"})
    assert hook.expected_bases_for("feature/sub/path") == frozenset({"develop"})


def test_expected_bases_for_hotfix():
    assert hook.expected_bases_for("hotfix/v1.0.1") == frozenset({"main", "develop"})


def test_expected_bases_for_release():
    assert hook.expected_bases_for("release/v2.0.0") == frozenset({"main", "develop"})


def test_expected_bases_for_non_git_flow_returns_none():
    assert hook.expected_bases_for("main") is None
    assert hook.expected_bases_for("develop") is None
    assert hook.expected_bases_for("chore/xyz") is None
    assert hook.expected_bases_for("") is None
    assert hook.expected_bases_for("feature") is None  # no slash, not feature/*


# parse_base_flag -----------------------------------------------------------

def test_parse_base_flag_long():
    assert hook.parse_base_flag("gh pr create --base develop --title t") == "develop"


def test_parse_base_flag_equals_form():
    assert hook.parse_base_flag("gh pr create --base=develop") == "develop"


def test_parse_base_flag_short():
    assert hook.parse_base_flag("gh pr create -B develop") == "develop"


def test_parse_base_flag_double_quoted():
    assert hook.parse_base_flag('gh pr create --base "develop"') == "develop"


def test_parse_base_flag_single_quoted():
    assert hook.parse_base_flag("gh pr create --base 'develop'") == "develop"


def test_parse_base_flag_missing_returns_none():
    assert hook.parse_base_flag("gh pr create --title t") is None


def test_parse_base_flag_shell_var_returns_literal():
    """Caller decides what to do with a $VAR value (currently: allow + warn)."""
    assert hook.parse_base_flag('gh pr create --base "$BASE"') == "$BASE"
    assert hook.parse_base_flag("gh pr create --base $BASE") == "$BASE"


# parse_pr_number -----------------------------------------------------------

def test_parse_pr_number_bare():
    assert hook.parse_pr_number("gh pr merge 42") == "42"


def test_parse_pr_number_with_flags_after():
    assert hook.parse_pr_number("gh pr merge 42 --squash --delete-branch") == "42"


def test_parse_pr_number_with_flags_before():
    assert hook.parse_pr_number("gh pr merge --squash 42") == "42"


def test_parse_pr_number_url_form():
    assert hook.parse_pr_number("gh pr merge https://github.com/o/r/pull/7") == "7"


def test_parse_pr_number_missing_returns_none():
    assert hook.parse_pr_number("gh pr merge") is None
    assert hook.parse_pr_number("gh pr merge --squash") is None


# _decode_ansi_c ------------------------------------------------------------

@pytest.mark.parametrize("text, expected", [
    (r"\n\t\r\a\b\f\v", "\n\t\r\a\b\f\v"),
    (r"\e\E", "\x1b\x1b"),
    (r"""\\\'\"\?""", """\\'"?"""),
    (r"\x41\x9z", "A\tz"),
    (r"\u41\u00e9\U1F600", "A\u00e9\U0001F600"),
    (r"\101\7x\501", "A\x07xA"),
    (r"\cA\ca\c?", "\x01\x01\x7f"),
    (r"\c\\x", "\x1cx"),
    (r"\z\x" + "\\", "\\z\\x\\"),
    (r"\ud800\UFFFFFFFF", "\ufffd\ufffd"),
    (r"a\0b", "a"),
    (r"a\400b", "a"),
    (r"a\c@b", "a"),
], ids=[
    "control", "escape", "quoting", "hex", "unicode", "octal", "control-letter",
    "control-backslash", "unknown", "out-of-range", "nul", "octal-nul", "control-nul",
])
def test_decode_ansi_c(text, expected):
    assert hook._decode_ansi_c(text) == expected


# dispatch ------------------------------------------------------------------

@pytest.mark.parametrize("subcommand", ["create", "merge"])
def test_dispatch_checks_a_repeated_target_once(subcommand, monkeypatch):
    seen = []

    def check(target, cwd=None):
        seen.append(target)
        return hook.Decision(allow=True)

    monkeypatch.setattr(hook, f"check_{subcommand}", check)
    hook.dispatch(f"eval gh pr {subcommand} 42")
    assert seen == [f"gh pr {subcommand} 42"]


# split_command_chain -------------------------------------------------------

def test_split_chain_bare():
    assert hook.split_command_chain("gh pr create --base develop") == ["gh pr create --base develop"]


def test_split_chain_and():
    parts = hook.split_command_chain("gh pr create --base develop && echo done")
    assert [p.strip() for p in parts] == ["gh pr create --base develop", "echo done"]


def test_split_chain_semicolon():
    parts = hook.split_command_chain("a ; b ; c")
    assert [p.strip() for p in parts] == ["a", "b", "c"]


def test_split_chain_or():
    parts = hook.split_command_chain("a || b")
    assert [p.strip() for p in parts] == ["a", "b"]


def test_split_chain_ansi_c_string():
    cmd = "echo $'a\\\n\\'; b'"
    assert hook.split_command_chain(cmd) == [cmd]


def test_split_chain_mixed():
    parts = hook.split_command_chain("a && b ; c || d")
    assert [p.strip() for p in parts] == ["a", "b", "c", "d"]


# current_branch / has_develop_branch ---------------------------------------

def test_current_branch_on_feature(temp_git_repo, monkeypatch):
    repo = temp_git_repo(branches=["main", "develop", "feature/foo"], head="feature/foo")
    monkeypatch.chdir(repo)
    assert hook.current_branch() == "feature/foo"


def test_current_branch_detached_returns_none(temp_git_repo, monkeypatch):
    repo = temp_git_repo()
    # Detach HEAD by checking out the commit hash directly.
    sha = subprocess.check_output(
        ["git", "rev-parse", "HEAD"], cwd=repo, text=True
    ).strip()
    subprocess.check_call(["git", "-C", str(repo), "checkout", sha], stderr=subprocess.DEVNULL)
    monkeypatch.chdir(repo)
    assert hook.current_branch() is None


def test_has_develop_branch_true(temp_git_repo, monkeypatch):
    repo = temp_git_repo(branches=["main", "develop"], head="main")
    monkeypatch.chdir(repo)
    assert hook.has_develop_branch() is True


def test_has_develop_branch_false_single_trunk(temp_git_repo, monkeypatch):
    repo = temp_git_repo(branches=["main"], head="main")
    monkeypatch.chdir(repo)
    assert hook.has_develop_branch() is False


# pr_refs_for / pr_for_branch -----------------------------------------------

def test_pr_refs_for_returns_tuple(gh_stub, monkeypatch, tmp_path):
    gh_stub('{"baseRefName":"main","headRefName":"feature/foo"}')
    monkeypatch.chdir(tmp_path)
    assert hook.pr_refs_for("42") == ("main", "feature/foo")


def test_pr_refs_for_gh_failure_returns_none(gh_stub, monkeypatch, tmp_path):
    gh_stub("", exit_code=2)
    monkeypatch.chdir(tmp_path)
    assert hook.pr_refs_for("42") is None


def test_pr_refs_for_malformed_json_returns_none(gh_stub, monkeypatch, tmp_path):
    gh_stub("not json")
    monkeypatch.chdir(tmp_path)
    assert hook.pr_refs_for("42") is None


def test_pr_for_branch_returns_number(gh_stub, monkeypatch, tmp_path):
    gh_stub('[{"number":42}]')
    monkeypatch.chdir(tmp_path)
    assert hook.pr_for_branch("feature/foo") == "42"


def test_pr_for_branch_no_pr_returns_none(gh_stub, monkeypatch, tmp_path):
    gh_stub("[]")
    monkeypatch.chdir(tmp_path)
    assert hook.pr_for_branch("feature/foo") is None


def test_pr_for_branch_malformed_json_returns_none(gh_stub, monkeypatch, tmp_path):
    gh_stub("not json")
    monkeypatch.chdir(tmp_path)
    assert hook.pr_for_branch("feature/foo") is None


# Decision dataclass --------------------------------------------------------

def test_decision_allow_default():
    d = hook.Decision(allow=True)
    assert d.allow is True
    assert d.reason == ""


def test_decision_deny_with_reason():
    d = hook.Decision(allow=False, reason="oops")
    assert d.allow is False
    assert d.reason == "oops"


# Diagnostic templates ------------------------------------------------------

def test_diagnostic_wrong_base_pr_exists():
    msg = hook.diag_wrong_base_pr(pr_num="42", actual="main", expected="develop", branch_type="feature")
    assert "PR #42" in msg
    assert "ABORTING" in msg
    assert 'has base "main"' in msg
    assert 'expected "develop"' in msg
    assert "gh pr edit 42 --base develop" in msg


def test_diagnostic_wrong_base_create():
    msg = hook.diag_wrong_base_create(actual="main", expected="develop", branch_type="feature", rest_of_args="--title t")
    assert "BLOCKED" in msg
    assert "feature" in msg
    assert "gh pr create --base develop --title t" in msg


def test_diagnostic_missing_base_create():
    msg = hook.diag_missing_base_create(expected="develop", branch_type="feature", rest_of_args="--title t")
    assert "BLOCKED" in msg
    assert "explicit --base develop" in msg
    assert "gh pr create --base develop --title t" in msg


def test_strip_create_args_for_remediation_removes_long_base():
    assert hook._strip_create_args_for_remediation(
        "gh pr create --base develop --title t"
    ) == "--title t"


def test_strip_create_args_for_remediation_removes_equals_base():
    assert hook._strip_create_args_for_remediation(
        "gh pr create --base=main --title t"
    ) == "--title t"


def test_strip_create_args_for_remediation_removes_short_base():
    assert hook._strip_create_args_for_remediation(
        "gh pr create -B develop --title t"
    ) == "--title t"


def test_strip_create_args_for_remediation_keeps_args_without_base():
    assert hook._strip_create_args_for_remediation(
        "gh pr create --title t --draft"
    ) == "--title t --draft"


def test_strip_create_args_for_remediation_preserves_non_create_command():
    assert hook._strip_create_args_for_remediation("echo hello") == "echo hello"


from unittest.mock import patch


# check_create --------------------------------------------------------------

def _patch_branch_state(*, branch, has_develop=True):
    """Convenience: patch both shell wrappers with a single context manager."""
    return patch.multiple(
        hook,
        current_branch=lambda **kw: branch,
        has_develop_branch=lambda **kw: has_develop,
    )


def test_check_create_feature_missing_base_denied():
    with _patch_branch_state(branch="feature/foo"):
        d = hook.check_create("gh pr create --title t")
    assert d.allow is False
    assert "BLOCKED" in d.reason
    assert "explicit --base develop" in d.reason


def test_check_create_feature_wrong_base_denied():
    with _patch_branch_state(branch="feature/foo"):
        d = hook.check_create("gh pr create --base main --title t")
    assert d.allow is False
    assert "main" in d.reason
    assert "develop" in d.reason


def test_check_create_feature_correct_base_allowed():
    with _patch_branch_state(branch="feature/foo"):
        d = hook.check_create("gh pr create --base develop --title t")
    assert d.allow is True


def test_check_create_hotfix_main_allowed():
    with _patch_branch_state(branch="hotfix/v1.0.1"):
        d = hook.check_create("gh pr create --base main --title t")
    assert d.allow is True


def test_check_create_hotfix_develop_now_allowed():
    with _patch_branch_state(branch="hotfix/v1.0.1"):
        d = hook.check_create("gh pr create --base develop --title t")
    assert d.allow is True


def test_check_create_release_develop_now_allowed():
    with _patch_branch_state(branch="release/v1.0"):
        d = hook.check_create("gh pr create --base develop --title t")
    assert d.allow is True


def test_check_create_hotfix_missing_base_denied():
    with _patch_branch_state(branch="hotfix/v1.0.1"):
        d = hook.check_create("gh pr create --title t")
    assert d.allow is False
    assert "BLOCKED" in d.reason
    assert "explicit --base main" in d.reason


def test_check_create_release_missing_base_denied():
    with _patch_branch_state(branch="release/v1.0"):
        d = hook.check_create("gh pr create --title t")
    assert d.allow is False
    assert "BLOCKED" in d.reason
    assert "explicit --base main" in d.reason


def test_check_create_non_git_flow_branch_allowed():
    with _patch_branch_state(branch="chore/cleanup"):
        d = hook.check_create("gh pr create --base main --title t")
    assert d.allow is True


def test_check_create_detached_head_allowed():
    with _patch_branch_state(branch=None):
        d = hook.check_create("gh pr create --title t")
    assert d.allow is True


def test_check_create_single_trunk_repo_allowed():
    with _patch_branch_state(branch="feature/foo", has_develop=False):
        d = hook.check_create("gh pr create --title t")
    assert d.allow is True


def test_check_create_shell_var_base_allowed_with_warn(capsys):
    with _patch_branch_state(branch="feature/foo"):
        d = hook.check_create("gh pr create --base $BASE")
    assert d.allow is True
    captured = capsys.readouterr()
    assert "$BASE" in captured.err  # warning written to stderr


def test_check_create_draft_missing_base_denied():
    with _patch_branch_state(branch="feature/foo"):
        d = hook.check_create("gh pr create --draft --title t")
    assert d.allow is False


# check_merge ---------------------------------------------------------------

def _patch_pr_state(*, refs):
    """Patch pr_refs_for to return a fixed (base, head) tuple, or None."""
    return patch.object(hook, "pr_refs_for", lambda pr_num, **kw: refs)


def test_check_merge_wrong_base_denied():
    with _patch_pr_state(refs=("main", "feature/foo")):
        d = hook.check_merge("gh pr merge 42 --squash")
    assert d.allow is False
    assert "PR #42" in d.reason
    assert "main" in d.reason
    assert "develop" in d.reason
    assert "gh pr edit 42 --base develop" in d.reason


def test_check_merge_correct_base_allowed():
    with _patch_pr_state(refs=("develop", "feature/foo")):
        d = hook.check_merge("gh pr merge 42")
    assert d.allow is True


def test_check_merge_release_to_main_allowed():
    with _patch_pr_state(refs=("main", "release/v1.0")):
        d = hook.check_merge("gh pr merge 7")
    assert d.allow is True


def test_check_merge_release_to_develop_back_merge_allowed():
    """release/* back-merge into develop is a valid Git Flow step."""
    with _patch_pr_state(refs=("develop", "release/v1.0")):
        d = hook.check_merge("gh pr merge 8")
    assert d.allow is True


def test_check_merge_hotfix_to_develop_back_merge_allowed():
    """hotfix/* back-merge into develop is a valid Git Flow step."""
    with _patch_pr_state(refs=("develop", "hotfix/v1.0.1")):
        d = hook.check_merge("gh pr merge 9")
    assert d.allow is True


def test_check_merge_gh_failure_fails_open():
    with _patch_pr_state(refs=None):
        d = hook.check_merge("gh pr merge 42")
    assert d.allow is True


def test_check_merge_no_pr_number_resolves_via_branch(monkeypatch):
    """When PR number is omitted, use pr_for_branch + current_branch."""
    monkeypatch.setattr(hook, "current_branch", lambda **kw: "feature/foo")
    monkeypatch.setattr(hook, "pr_for_branch", lambda b, **kw: "99")
    monkeypatch.setattr(hook, "pr_refs_for", lambda n, **kw: ("main", "feature/foo"))
    d = hook.check_merge("gh pr merge --squash")
    assert d.allow is False
    assert "PR #99" in d.reason


def test_check_merge_no_pr_number_detached_head_allowed(monkeypatch):
    monkeypatch.setattr(hook, "current_branch", lambda **kw: None)
    d = hook.check_merge("gh pr merge --squash")
    assert d.allow is True


def test_check_merge_no_pr_number_branch_has_no_pr_allowed(monkeypatch):
    monkeypatch.setattr(hook, "current_branch", lambda **kw: "feature/foo")
    monkeypatch.setattr(hook, "pr_for_branch", lambda b, **kw: None)
    d = hook.check_merge("gh pr merge --squash")
    assert d.allow is True


def test_check_merge_non_git_flow_head_allowed():
    """If the PR's headRefName is not Git Flow, pass through."""
    with _patch_pr_state(refs=("main", "chore/foo")):
        d = hook.check_merge("gh pr merge 42")
    assert d.allow is True


# dispatch ------------------------------------------------------------------

def test_dispatch_unrelated_command_allows():
    d = hook.dispatch("echo hello")
    assert d.allow is True


def test_dispatch_quoted_echo_does_not_match(monkeypatch):
    """Word-boundary regex: 'gh pr create' inside a quoted echo is not a match."""
    # Even if branch is feature/*, the command shouldn't be parsed as gh pr create.
    monkeypatch.setattr(hook, "current_branch", lambda **kw: "feature/foo")
    monkeypatch.setattr(hook, "has_develop_branch", lambda **kw: True)
    d = hook.dispatch('echo "gh pr create --base main"')
    assert d.allow is True


def test_dispatch_chained_validates_first_failing_segment(monkeypatch):
    monkeypatch.setattr(hook, "current_branch", lambda **kw: "feature/foo")
    monkeypatch.setattr(hook, "has_develop_branch", lambda **kw: True)
    d = hook.dispatch("gh pr create --base main --title t && echo done")
    assert d.allow is False


def test_dispatch_chained_create_then_merge_denies_on_merge_segment(monkeypatch):
    monkeypatch.setattr(hook, "current_branch", lambda **kw: "feature/foo")
    monkeypatch.setattr(hook, "has_develop_branch", lambda **kw: True)
    monkeypatch.setattr(hook, "pr_refs_for", lambda n, **kw: ("main", "feature/foo"))
    d = hook.dispatch("gh pr create --base develop --title t && gh pr merge 42 --squash")
    assert d.allow is False
    assert "PR #42" in d.reason
    assert "main" in d.reason
    assert "develop" in d.reason


def test_dispatch_gh_pr_view_subcommand_passthrough():
    d = hook.dispatch("gh pr view 42")
    assert d.allow is True


def test_dispatch_gh_pr_edit_subcommand_passthrough():
    d = hook.dispatch("gh pr edit 42 --base develop")
    assert d.allow is True


# extract_cwd ---------------------------------------------------------------

def test_extract_cwd_bare_path(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    assert hook.extract_cwd(f"cd {tmp_path} && gh pr create") == str(tmp_path)


def test_extract_cwd_no_cd_returns_none():
    assert hook.extract_cwd("gh pr create --base develop") is None


def test_extract_cwd_path_does_not_exist_returns_none():
    assert hook.extract_cwd("cd /nonexistent/path && gh pr create") is None


def test_extract_cwd_with_quoted_path(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    assert hook.extract_cwd(f'cd "{tmp_path}" && gh pr create') == str(tmp_path)


# PR target extraction -------------------------------------------------------

def test_merge_target_preserves_global_repo():
    assert hook._gh_pr_targets("gh -R o/r pr merge 42 --squash", "merge") == [
        "gh pr merge 42 --squash --repo o/r"
    ]


def test_create_target_excludes_substitution_delimiters():
    assert hook._gh_pr_targets("echo $(gh pr create --base develop)", "create") == [
        "gh pr create --base develop"
    ]


def test_view_with_global_repo_has_no_create_target():
    assert hook._gh_pr_targets("gh --repo o/r pr view 1", "create") == []


def test_nested_and_chained_substitutions_preserve_argument_boundaries():
    cmd = '''echo "$(echo "$(gh pr create --title ')' --base develop)"; gh pr create --base main)"'''
    assert hook._gh_pr_targets(cmd, "create") == [
        "gh pr create --title ')' --base develop",
        "gh pr create --base main",
    ]


def test_quoted_chain_separator_does_not_expose_literal_substitution():
    with _patch_branch_state(branch="feature/x"):
        assert hook.dispatch("echo 'text; $(gh pr create --base main)'").allow


def test_completed_substitution_survives_outer_shlex_error():
    cmd = 'echo "$(gh -R o/r pr merge 42)" "'
    assert hook._gh_pr_targets(cmd, "merge") == ["gh pr merge 42 --repo o/r"]


def test_unbalanced_outer_target_preserves_raw_legacy_match():
    cmd = 'gh pr merge 42 --body "$(gh pr merge 7)'
    assert hook._gh_pr_targets(cmd, "merge") == ["gh pr merge 7", cmd]


def test_escaped_dollar_in_double_quotes_is_literal():
    assert hook._gh_pr_targets(r'echo "\$(gh pr create --base main)"', "create") == []


def test_bare_escaped_dollar_is_literal():
    assert hook._gh_pr_targets(r"echo \$(gh pr create --base main)", "create") == []


def test_only_substitutions_run_in_expanding_heredoc():
    """Inside a double-quoted $(...), an unquoted heredoc body is data except its substitutions."""
    cmd = 'echo "$(cat <<EOF\nmention gh pr merge 1; here\'s $(gh pr merge 2) and `gh pr merge 3`\nEOF\n)"'
    assert hook._gh_pr_targets(cmd, "merge") == ["gh pr merge 2", "gh pr merge 3"]


def test_quoted_heredoc_does_not_expand_substitutions():
    """Inside a double-quoted $(...), a quoted heredoc body is pure data."""
    cmd = "echo \"$(cat <<'EOF'\n$(gh pr merge 1)\nEOF\n)\"; gh pr merge 2"
    assert hook._gh_pr_targets(cmd, "merge") == ["gh pr merge 2"]


def test_top_level_heredoc_body_is_scanned_as_commands():
    """Option C (#23): outside a double-quoted $(...), every heredoc body is commands."""
    cmd = "cat <<'EOF'\ngh pr merge 1\nEOF\ngh pr merge 2"
    assert hook._gh_pr_targets(cmd, "merge") == ["gh pr merge 1", "gh pr merge 2"]


# PR target detection (issue #18: quote-aware command boundary detection) -----

def test_invokes_gh_pr_plain_create_true():
    """Bare 'gh pr create' at segment start is detected."""
    assert bool(hook._gh_pr_targets("gh pr create --base develop", "create")) is True


def test_invokes_gh_pr_plain_merge_true():
    """Bare 'gh pr merge' at segment start is detected."""
    assert bool(hook._gh_pr_targets("gh pr merge 42", "merge")) is True


def test_invokes_gh_pr_body_with_title_arg_false():
    """'gh pr create' inside a quoted --body (with --title present) must NOT be detected."""
    assert bool(hook._gh_pr_targets(
        'gh issue create --title x --body "next: gh pr create --base main"', "create"
    )) is False


def test_invokes_gh_pr_env_var_prefix_true():
    """VAR=val prefix before 'gh pr create' is an env assignment, not a command."""
    assert bool(hook._gh_pr_targets("VAR=1 gh pr create", "create")) is True


def test_invokes_gh_pr_pipe_prefix_true():
    """'gh pr create' after a pipe '|' token is at a command boundary."""
    assert bool(hook._gh_pr_targets("foo | gh pr create", "create")) is True


def test_invokes_gh_pr_view_subcommand_false():
    """'gh pr view' does not match 'create' subcommand."""
    assert bool(hook._gh_pr_targets("gh pr view 42", "create")) is False


def test_invokes_gh_pr_edit_subcommand_false():
    """'gh pr edit' does not match 'merge' subcommand."""
    assert bool(hook._gh_pr_targets("gh pr edit 42 --base develop", "merge")) is False


def test_invokes_gh_pr_unbalanced_quotes_falls_back():
    """A shlex ValueError (unbalanced quotes) falls back to the legacy regex.

    When shlex cannot parse the segment (unbalanced quote), the helper falls
    back to the legacy whitespace-anchored regex.  If 'gh pr merge' appears at
    the start (where it IS preceded by a space in ' ' + segment), the legacy
    regex fires and the function returns the raw target.
    """
    # 'gh pr merge 42 --body "unclosed' — shlex fails on the unclosed double
    # quote, but the legacy regex matches 'gh pr merge' at the segment start.
    assert bool(hook._gh_pr_targets('gh pr merge 42 --body "unclosed', "merge")) is True


# dispatch: issue #18 false-positive guards ------------------------------------

def test_dispatch_commit_message_mention_allowed(monkeypatch):
    """A commit -m flag whose value mentions the PR subcommand must not trigger."""
    monkeypatch.setattr(hook, "current_branch", lambda **kw: "feature/foo")
    monkeypatch.setattr(hook, "has_develop_branch", lambda **kw: True)
    d = hook.dispatch('git commit -m "wip: do not run gh pr create --base main yet"')
    assert d.allow is True


def test_dispatch_body_arg_mention_allowed(monkeypatch):
    """A --body argument that mentions the PR subcommand must not trigger."""
    monkeypatch.setattr(hook, "current_branch", lambda **kw: "feature/foo")
    monkeypatch.setattr(hook, "has_develop_branch", lambda **kw: True)
    d = hook.dispatch(
        'gh issue create --title x --body "next: gh pr create --base main"'
    )
    assert d.allow is True


def test_dispatch_pipe_with_real_create_denied(monkeypatch):
    """'gh pr create' after a pipe is at a command boundary and must be denied."""
    monkeypatch.setattr(hook, "current_branch", lambda **kw: "feature/foo")
    monkeypatch.setattr(hook, "has_develop_branch", lambda **kw: True)
    d = hook.dispatch("echo args | gh pr create --base main --title t")
    assert d.allow is False


# PR target detection: issue #18 false-NEGATIVE regressions (prefix forms) ---------
# These must ALL return True — the old boundary model missed them.

def test_invokes_gh_pr_sudo_prefix_true():
    """'sudo gh pr create' — sudo is a prefix, not a control op. Must match."""
    assert bool(hook._gh_pr_targets("sudo gh pr create", "create")) is True


def test_invokes_gh_pr_time_prefix_true():
    """'time gh pr create' — time is a timing prefix. Must match."""
    assert bool(hook._gh_pr_targets("time gh pr create", "create")) is True


def test_invokes_gh_pr_env_token_prefix_true():
    """'env GH_TOKEN=x gh pr create' — env-var token before command. Must match."""
    assert bool(hook._gh_pr_targets("env GH_TOKEN=x gh pr create", "create")) is True


def test_invokes_gh_pr_pipe_glued_true():
    """'foo|gh pr create' — no spaces around pipe. Must match (punctuation_chars splits |)."""
    assert bool(hook._gh_pr_targets("foo|gh pr create", "create")) is True


# These must STILL return False (regression guard for #18 true-negative fixes).

def test_invokes_gh_pr_quoted_commit_message_false():
    """'git commit -m "gh pr create"' — quoted string must NOT match."""
    assert bool(hook._gh_pr_targets('git commit -m "gh pr create"', "create")) is False


def test_invokes_gh_pr_quoted_body_arg_false():
    """'gh issue create --body "see: gh pr create"' — quoted body must NOT match."""
    assert bool(hook._gh_pr_targets('gh issue create --body "see: gh pr create"', "create")) is False


# deny/allow coverage (characterize already-correct behavior) ---------------

def test_check_create_release_wrong_base_denied():
    with _patch_branch_state(branch="release/v1.0"):
        d = hook.check_create("gh pr create --base staging --title t")
    assert d.allow is False
    assert "main" in d.reason  # canonical_base hint points to main


def test_check_create_hotfix_wrong_base_denied():
    with _patch_branch_state(branch="hotfix/v1.0.1"):
        d = hook.check_create("gh pr create --base staging --title t")
    assert d.allow is False
    assert "main" in d.reason  # canonical_base hint points to main


def test_check_merge_release_wrong_base_denied():
    with _patch_pr_state(refs=("staging", "release/v1.0")):
        d = hook.check_merge("gh pr merge 7")
    assert d.allow is False
    assert "main" in d.reason  # canonical_base hint points to main


def test_check_merge_hotfix_to_main_allowed():
    with _patch_pr_state(refs=("main", "hotfix/v1.0.1")):
        d = hook.check_merge("gh pr merge 9")
    assert d.allow is True


def test_invokes_gh_pr_command_substitution_detected():
    # Command substitution $(...) genuinely executes the command, so a
    # gh-PR-create inside it is a REAL invocation and is correctly detected
    # (this is intended behavior, NOT a false positive — and it improves on
    # the legacy regex which missed it).
    assert bool(hook._gh_pr_targets("echo $(gh pr create --base main)", "create")) is True


# PR target detection: BH-001 backslash-newline line-continuation regression --------
# These MUST return True — a backslash+newline is a bash line continuation
# that joins the lines; shlex(posix) does NOT strip it, so without the
# normalize step the triple [gh, pr, <sub>] never forms. Regression vs old regex.

def test_invokes_gh_pr_bslash_nl_after_create_true():
    """'gh pr create\\<nl> --base main' — bash joins the lines; must detect create."""
    assert bool(hook._gh_pr_targets("gh pr create\\\n --base main", "create")) is True


def test_invokes_gh_pr_bslash_nl_after_pr_true():
    """'gh pr\\<nl> create --base main' — backslash-newline after pr token."""
    assert bool(hook._gh_pr_targets("gh pr\\\n create --base main", "create")) is True


def test_invokes_gh_pr_bslash_nl_after_gh_true():
    """'gh\\<nl> pr create --base main' — backslash-newline after gh token."""
    assert bool(hook._gh_pr_targets("gh\\\n pr create --base main", "create")) is True


def test_invokes_gh_pr_bslash_nl_merge_true():
    """'gh pr merge\\<nl> 42' — backslash-newline continuation for merge."""
    assert bool(hook._gh_pr_targets("gh pr merge\\\n 42", "merge")) is True


# Cross-repo cwd integration ------------------------------------------------

def test_dispatch_respects_cd_prefix(temp_git_repo, monkeypatch, tmp_path):
    """If the command does `cd /repo && gh pr create`, the hook should
    inspect the cd'd repo, not the hook's actual CWD."""
    other_repo = temp_git_repo(branches=["main", "develop", "feature/foo"], head="feature/foo")
    monkeypatch.chdir(tmp_path)  # hook's "real" CWD has no git repo
    d = hook.dispatch(f"cd {other_repo} && gh pr create --title t")
    # check_create on feature/foo with no --base should DENY
    assert d.allow is False
    assert "explicit --base develop" in d.reason
