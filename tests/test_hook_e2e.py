"""End-to-end hook tests — drive hooks/check-pr-base.py via subprocess.

Each test:
  1. Creates an isolated git repo with the requested branch layout.
  2. Stubs `gh` on PATH with canned stdout/exit code.
  3. Pipes the harness JSON payload to the hook on stdin.
  4. Asserts on (exit_code, stdout, stderr).
"""
from __future__ import annotations

import json

import pytest


def _payload(cmd: str) -> dict:
    return {"tool_name": "Bash", "tool_input": {"command": cmd}}


def _assert_deny(stdout: str, *needles: str) -> dict:
    parsed = json.loads(stdout)
    reason = parsed["hookSpecificOutput"]["permissionDecisionReason"]
    for n in needles:
        assert n in reason, f"missing {n!r} in {reason!r}"
    assert parsed["hookSpecificOutput"]["permissionDecision"] == "deny"
    return parsed


def _assert_allow(code: int, out: str, err: str) -> None:
    assert code == 0
    assert out == ""
    assert "Traceback" not in err


# 1
def test_create_missing_base_on_feature_blocked(temp_git_repo, gh_stub, run_hook):
    repo = temp_git_repo(branches=["main", "develop", "feature/test-block"], head="feature/test-block")
    code, out, err = run_hook(_payload("gh pr create --title test"), repo)
    assert code == 0
    _assert_deny(out, "BLOCKED", "feature/*", "explicit --base develop")


# 2
def test_create_wrong_base_on_feature_blocked(temp_git_repo, gh_stub, run_hook):
    repo = temp_git_repo(branches=["main", "develop", "feature/test-block"], head="feature/test-block")
    code, out, err = run_hook(_payload("gh pr create --base main --title test"), repo)
    assert code == 0
    _assert_deny(out, "BLOCKED", "main", "develop")


# 3
def test_create_correct_base_on_feature_allowed(temp_git_repo, gh_stub, run_hook):
    repo = temp_git_repo(branches=["main", "develop", "feature/test-block"], head="feature/test-block")
    code, out, err = run_hook(_payload("gh pr create --base develop --title test"), repo)
    assert code == 0
    assert out == ""


def test_create_shell_var_base_allowed_with_warn_e2e(temp_git_repo, gh_stub, run_hook):
    repo = temp_git_repo(branches=["main", "develop", "feature/test-block"], head="feature/test-block")
    code, out, err = run_hook(_payload("gh pr create --base $BASE --title t"), repo)
    assert code == 0
    assert out == ""
    assert "$BASE" in err


# 4
def test_merge_wrong_base_blocked(temp_git_repo, gh_stub, run_hook):
    repo = temp_git_repo(branches=["main", "develop", "feature/foo"], head="feature/foo")
    gh_stub('{"baseRefName":"main","headRefName":"feature/foo"}')
    code, out, err = run_hook(_payload("gh pr merge 42 --squash"), repo)
    assert code == 0
    _assert_deny(out, "PR #42", "main", "develop", "gh pr edit 42 --base develop")


# 5
def test_merge_correct_base_allowed(temp_git_repo, gh_stub, run_hook):
    repo = temp_git_repo(branches=["main", "develop", "feature/foo"], head="feature/foo")
    gh_stub('{"baseRefName":"develop","headRefName":"feature/foo"}')
    code, out, err = run_hook(_payload("gh pr merge 42"), repo)
    assert code == 0
    assert out == ""


# 6
def test_create_on_main_branch_allowed(temp_git_repo, gh_stub, run_hook):
    repo = temp_git_repo(branches=["main", "develop"], head="main")
    code, out, err = run_hook(_payload("gh pr create --base main --title t"), repo)
    assert code == 0
    assert out == ""


# 7
def test_single_trunk_repo_allowed(temp_git_repo, gh_stub, run_hook):
    repo = temp_git_repo(branches=["main", "feature/foo"], head="feature/foo")
    code, out, err = run_hook(_payload("gh pr create --title t"), repo)
    assert code == 0
    assert out == ""


# 8
def test_create_hotfix_correct_base_allowed(temp_git_repo, gh_stub, run_hook):
    repo = temp_git_repo(branches=["main", "develop", "hotfix/v1.0.1"], head="hotfix/v1.0.1")
    code, out, err = run_hook(_payload("gh pr create --base main --title t"), repo)
    assert code == 0
    assert out == ""


# 9 — develop base is the back-merge target: must be allowed
def test_create_hotfix_develop_now_allowed(temp_git_repo, gh_stub, run_hook):
    repo = temp_git_repo(branches=["main", "develop", "hotfix/v1.0.1"], head="hotfix/v1.0.1")
    code, out, err = run_hook(_payload("gh pr create --base develop --title t"), repo)
    assert code == 0
    assert out == ""


# 10 — develop base is the back-merge target: must be allowed
def test_create_release_develop_now_allowed(temp_git_repo, gh_stub, run_hook):
    repo = temp_git_repo(branches=["main", "develop", "release/v1.0"], head="release/v1.0")
    code, out, err = run_hook(_payload("gh pr create --base develop --title t"), repo)
    assert code == 0
    assert out == ""


# 11
def test_unrelated_command_passthrough(temp_git_repo, gh_stub, run_hook):
    repo = temp_git_repo()
    code, out, err = run_hook(_payload("echo hello"), repo)
    assert code == 0
    assert out == ""


# 12
def test_gh_failure_fails_open(temp_git_repo, gh_stub, run_hook):
    repo = temp_git_repo(branches=["main", "develop", "feature/foo"], head="feature/foo")
    gh_stub("", exit_code=2)
    code, out, err = run_hook(_payload("gh pr merge 42"), repo)
    assert code == 0
    assert out == ""


# 13
def test_chained_command_validates_each_segment(temp_git_repo, gh_stub, run_hook):
    repo = temp_git_repo(branches=["main", "develop", "feature/foo"], head="feature/foo")
    code, out, err = run_hook(
        _payload("gh pr create --base main --title t && echo done"), repo
    )
    assert code == 0
    _assert_deny(out, "BLOCKED")


# 14
def test_quoted_string_with_gh_pr_create_does_not_match(temp_git_repo, gh_stub, run_hook):
    repo = temp_git_repo(branches=["main", "develop", "feature/foo"], head="feature/foo")
    code, out, err = run_hook(
        _payload('echo "gh pr create --base main"'), repo
    )
    assert code == 0
    assert out == ""


# 15
def test_gh_pr_view_other_subcommand_passthrough(temp_git_repo, gh_stub, run_hook):
    repo = temp_git_repo()
    code, out, err = run_hook(_payload("gh pr view 42"), repo)
    assert code == 0
    assert out == ""


# 16
def test_draft_create_missing_base_on_feature_blocked(temp_git_repo, gh_stub, run_hook):
    repo = temp_git_repo(branches=["main", "develop", "feature/foo"], head="feature/foo")
    code, out, err = run_hook(_payload("gh pr create --draft --title t"), repo)
    assert code == 0
    _assert_deny(out, "BLOCKED")


# 17
def test_internal_exception_fails_open(temp_git_repo, gh_stub, run_hook):
    repo = temp_git_repo()
    # Send malformed stdin: not valid JSON.
    import subprocess, sys
    from pathlib import Path
    REPO = Path(__file__).resolve().parent.parent
    proc = subprocess.run(
        [sys.executable, str(REPO / "hooks" / "check-pr-base.py")],
        input="not json at all",
        cwd=str(repo),
        capture_output=True,
        text=True,
        timeout=5,
    )
    assert proc.returncode == 0
    assert proc.stdout == ""
    assert "Traceback" in proc.stderr or proc.stderr  # any stderr output is fine


# 18 — Copilot review feedback: hotfix missing base
def test_create_hotfix_missing_base_blocked(temp_git_repo, gh_stub, run_hook):
    repo = temp_git_repo(branches=["main", "develop", "hotfix/v1.0.1"], head="hotfix/v1.0.1")
    code, out, err = run_hook(_payload("gh pr create --title test"), repo)
    assert code == 0
    _assert_deny(out, "BLOCKED", "hotfix/*", "explicit --base main")


# 19 — Copilot review feedback: release missing base
def test_create_release_missing_base_blocked(temp_git_repo, gh_stub, run_hook):
    repo = temp_git_repo(branches=["main", "develop", "release/v1.0"], head="release/v1.0")
    code, out, err = run_hook(_payload("gh pr create --title test"), repo)
    assert code == 0
    _assert_deny(out, "BLOCKED", "release/*", "explicit --base main")


# 20 — Issue #18: commit message mention must NOT be blocked
def test_commit_message_mention_allowed(temp_git_repo, gh_stub, run_hook):
    """git commit -m whose value mentions the PR subcommand must not be blocked.

    This runs on a feature/foo head so a false match WOULD deny — confirming the
    allow is due to quote-awareness, not a fall-through on a non-Git-Flow branch.
    """
    repo = temp_git_repo(branches=["main", "develop", "feature/foo"], head="feature/foo")
    code, out, err = run_hook(
        _payload('git commit -m "wip: do not run gh pr create --base main yet"'), repo
    )
    assert code == 0
    assert out == ""


# 21 — Issue #18: --body arg mention must NOT be blocked
def test_body_arg_mention_allowed(temp_git_repo, gh_stub, run_hook):
    """gh issue create --body whose value mentions the PR subcommand must not be blocked."""
    repo = temp_git_repo(branches=["main", "develop", "feature/foo"], head="feature/foo")
    code, out, err = run_hook(
        _payload('gh issue create --title x --body "next: gh pr create --base main"'),
        repo,
    )
    assert code == 0
    assert out == ""


# 22 — Issue #18: pipe-preceded 'gh pr create' must still be DENIED (true positive)
def test_pipe_real_create_denied(temp_git_repo, gh_stub, run_hook):
    """'gh pr create' following a pipe is a real invocation and must be denied."""
    repo = temp_git_repo(branches=["main", "develop", "feature/foo"], head="feature/foo")
    code, out, err = run_hook(
        _payload("echo args | gh pr create --base main --title t"), repo
    )
    assert code == 0
    _assert_deny(out, "BLOCKED")


# 23-26 — Issue #18 false-NEGATIVE regressions: prefix forms that old boundary
# model missed. All must be DENIED on a feature/* head with --base main.

# 23
def test_sudo_prefix_denied(temp_git_repo, gh_stub, run_hook):
    """'sudo gh pr create --base main' must be denied on feature/* head."""
    repo = temp_git_repo(branches=["main", "develop", "feature/foo"], head="feature/foo")
    code, out, err = run_hook(
        _payload("sudo gh pr create --base main --title t"), repo
    )
    assert code == 0
    _assert_deny(out, "BLOCKED")


# 24
def test_time_prefix_denied(temp_git_repo, gh_stub, run_hook):
    """'time gh pr create --base main' must be denied on feature/* head."""
    repo = temp_git_repo(branches=["main", "develop", "feature/foo"], head="feature/foo")
    code, out, err = run_hook(
        _payload("time gh pr create --base main --title t"), repo
    )
    assert code == 0
    _assert_deny(out, "BLOCKED")


# 25
def test_env_prefix_denied(temp_git_repo, gh_stub, run_hook):
    """'env GH_TOKEN=x gh pr create --base main' must be denied on feature/* head."""
    repo = temp_git_repo(branches=["main", "develop", "feature/foo"], head="feature/foo")
    code, out, err = run_hook(
        _payload("env GH_TOKEN=x gh pr create --base main --title t"), repo
    )
    assert code == 0
    _assert_deny(out, "BLOCKED")


# 26
def test_if_then_prefix_denied(temp_git_repo, gh_stub, run_hook):
    """'if true; then gh pr create --base main; fi' must be denied on feature/* head.

    The shell keyword 'then' precedes the invocation in this segment.
    """
    repo = temp_git_repo(branches=["main", "develop", "feature/foo"], head="feature/foo")
    code, out, err = run_hook(
        _payload("if true; then gh pr create --base main --title t; fi"), repo
    )
    assert code == 0
    _assert_deny(out, "BLOCKED")


# 27 — Issue #18: heredoc / command-substitution body mentioning the subcommand must NOT be blocked
def test_heredoc_body_mention_allowed(temp_git_repo, gh_stub, run_hook):
    """gh issue create with a heredoc-style body that mentions 'gh pr create --base main'
    must be allowed on a feature/* head.

    The create subcommand appears only inside the $(...) body string, not as a
    real command token — the hook must not block it.
    """
    repo = temp_git_repo(branches=["main", "develop", "feature/foo"], head="feature/foo")
    cmd = (
        "gh issue create --title 'track PR' "
        "--body \"$(cat <<'EOF'\nNext step: gh pr create --base main --title done\nEOF\n)\""
    )
    code, out, err = run_hook(_payload(cmd), repo)
    assert code == 0
    assert out == ""


# 28 — BH-001: backslash-newline line continuation must still be detected
def test_create_bslash_newline_continuation_blocked(temp_git_repo, gh_stub, run_hook):
    """'gh pr create\\<newline> --base main' must DENY on feature/* head.

    A real backslash+newline is a bash line continuation; the shell joins the
    lines before parsing.  The old legacy regex caught this; the shlex path
    did NOT (BH-001 regression).  After the fix both paths must agree.
    """
    repo = temp_git_repo(branches=["main", "develop", "feature/foo"], head="feature/foo")
    # Build the command with a literal backslash followed by a newline character.
    cmd = "gh pr create\\\n --base main --title t"
    code, out, err = run_hook(_payload(cmd), repo)
    assert code == 0
    _assert_deny(out, "BLOCKED")


@pytest.fixture
def feature_repo(temp_git_repo):
    return temp_git_repo(branches=["main", "develop", "feature/x"], head="feature/x")


def test_create_base_from_quoted_substitution_warns_and_allows(feature_repo, gh_stub, run_hook):
    cmd = 'gh pr create --base "$(git rev-parse --abbrev-ref HEAD)" --title t'
    code, out, err = run_hook(_payload(cmd), feature_repo)
    _assert_allow(code, out, err)
    assert "shell expansion" in err


def test_create_base_from_bare_substitution_warns_and_allows(feature_repo, gh_stub, run_hook):
    cmd = 'gh pr create --base $(echo develop) --title t'
    code, out, err = run_hook(_payload(cmd), feature_repo)
    _assert_allow(code, out, err)
    assert "shell expansion" in err


def test_create_base_from_backtick_substitution_warns_and_allows(feature_repo, gh_stub, run_hook):
    cmd = 'gh pr create --base `echo develop` --title t'
    code, out, err = run_hook(_payload(cmd), feature_repo)
    _assert_allow(code, out, err)
    assert "shell expansion" in err


def test_create_title_substitution_wrong_base_still_denied(feature_repo, gh_stub, run_hook):
    cmd = 'gh pr create --base main --title "$(git log -1 --format=%s)"'
    code, out, _ = run_hook(_payload(cmd), feature_repo)
    assert code == 0
    _assert_deny(out, "cannot create", '--base "main"')


def test_create_global_repo_flag_before_pr_denied(feature_repo, gh_stub, run_hook):
    cmd = "gh --repo owner/repo pr create --base main --title t"
    code, out, _ = run_hook(_payload(cmd), feature_repo)
    assert code == 0
    _assert_deny(out, "cannot create", '--base "main"')


def test_create_global_short_repo_flag_before_pr_denied(feature_repo, gh_stub, run_hook):
    cmd = "gh -R owner/repo pr create --base main --title t"
    code, out, _ = run_hook(_payload(cmd), feature_repo)
    assert code == 0
    _assert_deny(out, "cannot create", '--base "main"')


def test_create_global_repo_equals_flag_before_pr_denied(feature_repo, gh_stub, run_hook):
    cmd = "gh --repo=owner/repo pr create --base main --title t"
    code, out, _ = run_hook(_payload(cmd), feature_repo)
    assert code == 0
    _assert_deny(out, "cannot create", '--base "main"')


def test_create_in_double_quoted_dollar_substitution_denied(feature_repo, gh_stub, run_hook):
    cmd = 'echo "PR: $(gh pr create --base main --title t)"'
    code, out, _ = run_hook(_payload(cmd), feature_repo)
    assert code == 0
    _assert_deny(out, "cannot create", '--base "main"')


def test_create_in_double_quoted_backtick_substitution_denied(feature_repo, gh_stub, run_hook):
    cmd = 'echo "PR: `gh pr create --base main --title t`"'
    code, out, _ = run_hook(_payload(cmd), feature_repo)
    assert code == 0
    _assert_deny(out, "cannot create", '--base "main"')


def test_merge_global_repo_flag_before_pr_denied(feature_repo, gh_stub, run_hook):
    gh_stub('{"baseRefName":"main","headRefName":"feature/x"}')
    cmd = "gh -R owner/repo pr merge 42 --squash"
    code, out, _ = run_hook(_payload(cmd), feature_repo)
    assert code == 0
    _assert_deny(out, "PR #42")


def test_merge_global_long_repo_flag_before_pr_denied(feature_repo, gh_stub, run_hook):
    gh_stub('{"baseRefName":"main","headRefName":"feature/x"}')
    cmd = "gh --repo owner/repo pr merge 42"
    code, out, _ = run_hook(_payload(cmd), feature_repo)
    assert code == 0
    _assert_deny(out, "PR #42")


def test_merge_in_double_quoted_substitution_denied(feature_repo, gh_stub, run_hook):
    gh_stub('{"baseRefName":"main","headRefName":"feature/x"}')
    cmd = 'echo "$(gh pr merge 42 --squash)"'
    code, out, _ = run_hook(_payload(cmd), feature_repo)
    assert code == 0
    _assert_deny(out, "PR #42")


def test_merge_after_allowed_create_in_pipe_denied(feature_repo, gh_stub, run_hook):
    gh_stub('{"baseRefName":"main","headRefName":"feature/x"}')
    cmd = "gh pr create --base develop | gh pr merge 42"
    code, out, _ = run_hook(_payload(cmd), feature_repo)
    assert code == 0
    _assert_deny(out, "PR #42")


def test_commit_message_with_base_main_mention_allowed(feature_repo, gh_stub, run_hook):
    cmd = 'git commit -m "gh pr create --base main"'
    code, out, err = run_hook(_payload(cmd), feature_repo)
    _assert_allow(code, out, err)


def test_body_mentions_wrong_base_create_allowed(feature_repo, gh_stub, run_hook):
    cmd = 'gh pr create --base develop --title t --body "never run gh pr create --base main"'
    code, out, err = run_hook(_payload(cmd), feature_repo)
    _assert_allow(code, out, err)


def test_single_quoted_substitution_allowed(feature_repo, gh_stub, run_hook):
    cmd = "echo '$(gh pr create --base main)'"
    code, out, err = run_hook(_payload(cmd), feature_repo)
    _assert_allow(code, out, err)


def test_escaped_backtick_in_double_quotes_allowed(feature_repo, gh_stub, run_hook):
    cmd = 'git commit -m "use \\`gh pr create --base main\\`"'
    code, out, err = run_hook(_payload(cmd), feature_repo)
    _assert_allow(code, out, err)


def test_create_correct_base_in_double_quoted_substitution_allowed(feature_repo, gh_stub, run_hook):
    cmd = 'echo "PR: $(gh pr create --base develop --title t)"'
    code, out, err = run_hook(_payload(cmd), feature_repo)
    _assert_allow(code, out, err)


@pytest.mark.parametrize("cmd", [
    "echo $(gh pr create --base develop)",
    "echo $(gh pr create --base develop --title t)",
])
def test_create_correct_base_in_bare_substitution_allowed(cmd, feature_repo, gh_stub, run_hook):
    code, out, err = run_hook(_payload(cmd), feature_repo)
    _assert_allow(code, out, err)


@pytest.mark.parametrize("cmd", [
    'echo "$(gh pr create --base develop',
    'echo "`gh pr create --base develop',
])
def test_unclosed_substitution_does_not_crash(cmd, feature_repo, gh_stub, run_hook):
    code, out, err = run_hook(_payload(cmd), feature_repo)
    _assert_allow(code, out, err)


@pytest.mark.parametrize("cmd", [
    "gh -R owner/repo pr merge 42",
    "gh -Rowner/repo pr merge 42",
    "gh -R=owner/repo pr merge 42",
    "gh pr merge 42 -Rowner/repo",
    "gh pr --repo owner/repo merge 42",
    "gh pr merge 42 -R owner/repo",
    "gh pr merge 42 --repo=owner/repo",
    "gh pr merge 42 --repo owner/repo",
])
def test_merge_views_pr_in_selected_repo(cmd, feature_repo, gh_stub, run_hook, tmp_path):
    gh_stub('{"baseRefName":"main","headRefName":"feature/x"}')
    log = tmp_path / "gh.args"
    code, out, _ = run_hook(_payload(cmd), feature_repo, {"MOCK_GH_ARGS_FILE": str(log)})
    assert code == 0
    _assert_deny(out, "PR #42")
    assert log.read_text().splitlines() == [
        "pr view 42 --json baseRefName,headRefName --repo owner/repo",
    ]


def test_merge_resolves_branch_in_selected_repo(feature_repo, gh_stub, run_hook, tmp_path):
    gh_stub('{"baseRefName":"main","headRefName":"feature/x"}')
    log = tmp_path / "gh.args"
    env = {"MOCK_GH_ARGS_FILE": str(log), "MOCK_GH_STDOUT_PR_LIST": '[{"number":42}]'}
    code, out, _ = run_hook(_payload("gh --repo=owner/repo pr merge"), feature_repo, env)
    assert code == 0
    _assert_deny(out, "PR #42")
    assert log.read_text().splitlines() == [
        "pr list --head feature/x --json number --repo owner/repo",
        "pr view 42 --json baseRefName,headRefName --repo owner/repo",
    ]


@pytest.mark.parametrize("cmd", [
    "bash <<'EOF'\ngh pr create --base main\nEOF",
    "cat <<EOF | bash\ngh pr create --base main\nEOF",
    "cat <<'EOF'|/bin/sh\ngh pr create --base main\nEOF",
    "sh <<EOF\necho '$(gh pr create --base main)'\nEOF",
], ids=["quoted", "pipeline", "shell-path", "opener-expansion"])
def test_shell_heredoc_wrong_base_denied(cmd, feature_repo, gh_stub, run_hook):
    code, out, _ = run_hook(_payload(cmd), feature_repo)
    assert code == 0
    _assert_deny(out, "cannot create", '--base "main"')


@pytest.mark.parametrize("cmd", [
    "cat <<EOF |& bash\ngh pr create --base main\nEOF",
    "cat <<EOF | (bash)\ngh pr create --base main\nEOF",
    ". /dev/stdin <<EOF\ngh pr create --base main\nEOF",
    "fish <<EOF\ngh pr create --base main\nEOF",
    "bash <<EOF\necho \\$(gh pr create --base main)\nEOF",
    "cat > x.sh <<EOF\ngh pr create --base main\nEOF\nbash x.sh",
    "{ bash; } <<EOF\ngh pr create --base main\nEOF",
    "bash < <(cat <<EOF\ngh pr create --base main\nEOF\n)",
    "bash <<-EOF\n\tgh pr create --base main\n\tEOF",
    "zsh <<EOF\ngh pr create --base main\nEOF",
    "bash -s <<EOF\ngh pr create --base main\nEOF",
    "env bash <<EOF\ngh pr create --base main\nEOF",
    "cat <<EOF | bash -\ngh pr create --base main\nEOF",
], ids=[
    "pipe-stderr", "pipe-subshell", "source-stdin", "fish", "escaped-dollar",
    "write-script", "command-group", "process-substitution", "strip-tabs",
    "zsh", "bash-s", "env-bash", "pipe-bash-stdin",
])
def test_heredoc_wrong_base_denied(cmd, feature_repo, gh_stub, run_hook):
    code, out, err = run_hook(_payload(cmd), feature_repo)
    assert code == 0
    assert "Traceback" not in err
    _assert_deny(out, "cannot create", '--base "main"')


@pytest.mark.parametrize("cmd", [
    "bash <<EOF\n\\$(gh pr create --base main)\nEOF",
    "bash <<EOF\necho \\`gh pr create --base main\\`\nEOF",
], ids=["standalone-dollar", "backticks"])
def test_unquoted_heredoc_escaped_substitution_denied(cmd, feature_repo, gh_stub, run_hook):
    code, out, err = run_hook(_payload(cmd), feature_repo)
    assert code == 0
    assert "Traceback" not in err
    _assert_deny(out, "cannot create", '--base "main"')


@pytest.mark.parametrize("cmd", [
    "bash <<'EOF'\necho \\$(gh pr create --base main)\nEOF",
    "bash <<'EOF'\n\\$(gh pr create --base main)\nEOF",
    "bash <<'EOF'\necho \\`gh pr create --base main\\`\nEOF",
    "cat <<EOF\necho \\$(date)\nEOF",
], ids=["quoted-echo-dollar", "quoted-standalone-dollar", "quoted-backticks", "unrelated"])
def test_heredoc_escaped_substitution_allowed(cmd, feature_repo, gh_stub, run_hook):
    _assert_allow(*run_hook(_payload(cmd), feature_repo))


@pytest.mark.parametrize("cmd", [
    "cat <<'EOF' > notes.md\ngh pr create --base main\nEOF",
    "bash --version; cat <<'EOF'\ngh pr create --base main\nEOF",
    "cat <<'EOF'; bash --version\ngh pr create --base main\nEOF",
    "cat <<'EOF' #/bin/bash\ngh pr create --base main\nEOF",
    "cat <<'EOF' > bash\ngh pr create --base main\nEOF",
], ids=["file", "preceding-shell", "following-shell", "comment", "file-named-bash"])
def test_top_level_heredoc_mention_denied_like_develop(cmd, feature_repo, gh_stub, run_hook):
    """Denying mentions in top-level heredocs matches origin/develop and is tracked in git-flow#29."""
    code, out, err = run_hook(_payload(cmd), feature_repo)
    assert code == 0
    assert "Traceback" not in err
    _assert_deny(out, "cannot create", '--base "main"')


@pytest.mark.parametrize("cmd", [
    "gh pr create --base develop --body \"$(cat <<'EOF'\nnever run gh pr create --base main\nEOF\n)\"",
], ids=["pr-body"])
def test_literal_heredoc_allowed(cmd, feature_repo, gh_stub, run_hook):
    code, out, err = run_hook(_payload(cmd), feature_repo)
    _assert_allow(code, out, err)


@pytest.mark.parametrize("cmd", [
    "((y = x<<2))\ngh pr create --base main",
    "cat <<EOF\nunterminated\ngh pr create --base main",
], ids=["arithmetic-shift", "missing-terminator"])
def test_unterminated_heredoc_wrong_base_denied(cmd, feature_repo, gh_stub, run_hook):
    code, out, _ = run_hook(_payload(cmd), feature_repo)
    assert code == 0
    _assert_deny(out, "cannot create", '--base "main"')


@pytest.mark.parametrize("cmd", [
    "cat" + " <<EOF" * 330 + "\ngh pr create --base main",
    "echo $(" * 330 + "gh pr merge 42" + ")" * 330,
    "echo $(" * 40 + "g''h pr create --base main" + ")" * 40,
], ids=["stacked-unterminated-heredocs", "nested-substitutions", "quoted-gh"])
def test_deep_pr_command_denied(cmd, feature_repo, gh_stub, run_hook):
    code, out, err = run_hook(_payload(cmd), feature_repo)
    assert code == 0
    assert "Traceback" not in err
    _assert_deny(out, "nested too deeply to check", "Simplify")


def test_deep_command_without_pr_denied(feature_repo, gh_stub, run_hook):
    cmd = "cat" + " <<EOF" * 330 + "\necho done"
    code, out, err = run_hook(_payload(cmd), feature_repo)
    assert code == 0
    assert "Traceback" not in err
    _assert_deny(out, "nested too deeply to check")


def test_create_repo_flag_after_pr_denied(feature_repo, gh_stub, run_hook):
    code, out, _ = run_hook(_payload("gh pr -R o/r create --base main"), feature_repo)
    assert code == 0
    _assert_deny(out, "cannot create", '--base "main"')


def test_unclosed_substitution_wrong_base_denied(feature_repo, gh_stub, run_hook):
    code, out, err = run_hook(_payload('echo "$(gh pr create --base main'), feature_repo)
    assert code == 0
    assert "Traceback" not in err
    _assert_deny(out, "cannot create", '--base "main"')


@pytest.mark.parametrize("cmd", [
    "gh pr create > /tmp/out --base develop --title t",
    "gh pr create --base develop --title t 2>&1",
    "gh pr > 'output file' create --base develop",
])
def test_create_with_redirection_allowed(cmd, feature_repo, gh_stub, run_hook):
    code, out, err = run_hook(_payload(cmd), feature_repo)
    _assert_allow(code, out, err)


def test_create_with_redirection_wrong_base_denied(feature_repo, gh_stub, run_hook):
    cmd = "gh pr create > /tmp/out --base main --title t"
    code, out, _ = run_hook(_payload(cmd), feature_repo)
    assert code == 0
    _assert_deny(out, "cannot create", '--base "main"')


@pytest.mark.parametrize("redir", [
    "2>/dev/null", "<input", '>>"a b"', ">&2", "<&0", "&>log", "<>file", ">|out", "0<<<7",
    "0<<7",
])
def test_merge_with_redirection_denies_named_pr(redir, feature_repo, gh_stub, run_hook):
    gh_stub('{"baseRefName":"main","headRefName":"feature/x"}')
    code, out, _ = run_hook(_payload(f"gh pr merge {redir} 42"), feature_repo)
    assert code == 0
    _assert_deny(out, "PR #42")


# Shell wrappers, gh paths and parse failures (#67) ---------------------------

@pytest.mark.parametrize("cmd", [
    "bash -c 'gh pr create --base main'",
    "sh -c 'gh pr create --base main'",
    "eval 'gh pr create --base main'",
    "bash <<< 'gh pr create --base main'",
], ids=["bash-c", "sh-c", "eval", "here-string"])
def test_wrapped_create_wrong_base_denied(cmd, feature_repo, gh_stub, run_hook):
    code, out, _ = run_hook(_payload(cmd), feature_repo)
    assert code == 0
    _assert_deny(out, "cannot create", '--base "main"')


@pytest.mark.parametrize("cmd", [
    "/bin/bash -c 'gh pr create --base main'",
    "zsh -lc 'gh pr create --base main'",
    "bash -euo pipefail -c 'gh pr create --base main'",
    "bash -c -e 'gh pr create --base main'",
    "sudo -u me timeout 60 bash -c 'gh pr create --base main'",
    "bash -c 'cd . && gh pr create --base main'",
    "bash -c \"bash -c 'gh pr create --base main'\"",
    "bash -c \"$(command -v gh) pr create --base main\"",
    "echo ok | bash -c 'gh pr create --base main'",
    "eval gh pr create --base main",
    "eval 'gh pr' 'create --base main'",
    "X=1 eval 'gh pr create --base main'",
    "if true; then eval 'gh pr create --base main'; fi",
    "command eval 'gh pr create --base main'",
    "eval \"bash -c 'gh pr create --base main'\"",
    "bash -cx 'gh pr create --base main'",
    "bash -c $'bash -c \"gh pr create --base main\"'",
    "bash -c $'eval \"gh pr create --base main\"'",
    "bash <<EOF -c 'gh pr create --base main'\nEOF",
    r"bash -c $'cd .\ngh pr create --base main'",
    'bash -c $"gh pr create --base main"',
    "ev$\"al\" 'gh pr create --base main'",
], ids=[
    "shell-path", "option-cluster", "option-value", "option-after-c", "prefixes", "chain-in-script",
    "nested", "gh-from-substitution", "pipeline", "eval-bare", "eval-joined", "eval-assignment",
    "eval-then", "eval-command", "eval-nested", "c-before-letter", "ansi-c-nested-shell",
    "ansi-c-nested-eval", "heredoc-before-c", "ansi-c-newline", "locale-string", "locale-string-eval",
])
def test_wrapper_variants_wrong_base_denied(cmd, feature_repo, gh_stub, run_hook):
    code, out, err = run_hook(_payload(cmd), feature_repo)
    assert code == 0
    assert "Traceback" not in err
    _assert_deny(out, "cannot create", '--base "main"')


@pytest.mark.parametrize("cmd", [
    "bash -s <<< 'gh pr create --base main'",
    "<<< 'gh pr create --base main' bash",
    "bash 0<<<'gh pr create --base main'",
    "bash <<< \"gh pr create --base main\"",
    "bash <<< $'gh pr create --base main'",
    "cat <<< 'gh pr create --base main' | bash",
    "{ bash; } <<< 'gh pr create --base main'",
    ". /dev/stdin <<< 'gh pr create --base main'",
    "gh pr create <<< body --base main",
], ids=[
    "bash-s", "leading", "numbered-fd", "double-quoted", "ansi-c", "pipeline", "command-group",
    "source-stdin", "redirect-inside-create",
])
def test_here_string_wrong_base_denied(cmd, feature_repo, gh_stub, run_hook):
    code, out, err = run_hook(_payload(cmd), feature_repo)
    assert code == 0
    assert "Traceback" not in err
    _assert_deny(out, "cannot create", '--base "main"')


@pytest.mark.parametrize("shell", ["bash", "sh", "zsh", "dash", "ksh", "ash", "fish"])
def test_each_shell_script_wrong_base_denied(shell, feature_repo, gh_stub, run_hook):
    code, out, _ = run_hook(_payload(f"{shell} -c 'gh pr create --base main'"), feature_repo)
    assert code == 0
    _assert_deny(out, "cannot create", '--base "main"')


@pytest.mark.parametrize("opener", ["eval", "bash -c", "sh -c", "zsh -c", "bash <<<"])
@pytest.mark.parametrize("delimiter", ["'EOF'", "EOF"], ids=["quoted", "unquoted"])
def test_wrapper_runs_heredoc_in_substitution_denied(
    opener, delimiter, feature_repo, gh_stub, run_hook,
):
    cmd = f'{opener} "$(cat <<{delimiter}\ngh pr create --base main\nEOF\n)"'
    code, out, err = run_hook(_payload(cmd), feature_repo)
    assert code == 0
    assert "Traceback" not in err
    _assert_deny(out, "cannot create", '--base "main"')


@pytest.mark.parametrize("cmd", [
    'bash -c "echo \\$(gh pr create --base main)"',
    'eval "echo \\`gh pr create --base main\\`"',
], ids=["dollar", "backtick"])
def test_wrapper_runs_escaped_substitution_denied(cmd, feature_repo, gh_stub, run_hook):
    """The outer shell drops the backslash, so the inner shell runs the substitution."""
    code, out, _ = run_hook(_payload(cmd), feature_repo)
    assert code == 0
    _assert_deny(out, "cannot create", '--base "main"')


@pytest.mark.parametrize("cmd", [
    "bash -c 'gh pr create --base develop'",
    "sh -c 'gh pr create --base develop' && echo done",
    "eval 'gh pr create --base develop'",
    "bash <<< 'gh pr create --base develop'",
    "/opt/homebrew/bin/gh pr create --base develop",
    "gh pr create --base develop <<< body",
    "gh pr create <<< body --base develop",
    "echo \"$(cat <<'EOF'\ngh pr create --base main\nEOF\n)\"",
    "bash -c 'gh pr create --base develop --body \"$(cat <<\"EOF\"\nnot gh pr create --base main\nEOF\n)\"'",
    "bash -c 'echo \"never run gh pr create --base main\"'",
    "bash scripts/note.sh 'gh pr create --base main'",
    "git commit -m \"run bash -c 'gh pr create --base main'\"",
    "ls /opt/homebrew/bin/gh",
    "grep -c 'gh pr create --base main' notes.md",
], ids=[
    "bash-c", "sh-c-chain", "eval", "here-string", "gh-path", "here-string-body", "base-after-here-string",
    "echo-heredoc",
    "wrapped-pr-body", "wrapped-mention", "script-argument", "commit-message", "gh-path-only",
    "c-option-of-non-shell",
])
def test_wrapper_without_wrong_base_allowed(cmd, feature_repo, gh_stub, run_hook):
    _assert_allow(*run_hook(_payload(cmd), feature_repo))


@pytest.mark.parametrize("wrapper", ["bash -c", "bash", "eval", "bash <<<", "bash -c ''", "eval ''"])
def test_wrapper_without_script_does_not_hide_next_command(wrapper, feature_repo, gh_stub, run_hook):
    """An exception in the scan would allow the whole command."""
    code, out, err = run_hook(_payload(f"{wrapper}; gh pr create --base main"), feature_repo)
    assert code == 0
    assert "Traceback" not in err
    _assert_deny(out, "cannot create", '--base "main"')


def test_deeply_nested_eval_denied(feature_repo, gh_stub, run_hook):
    code, out, err = run_hook(_payload("eval " * 40 + "gh pr view 1"), feature_repo)
    assert code == 0
    assert "Traceback" not in err
    _assert_deny(out, "nested too deeply to check")


@pytest.mark.parametrize("cmd", [
    "/opt/homebrew/bin/gh pr create --base main",
    "./gh pr create --base main",
    "$GH pr create --base main",
    '"${GH}" pr create --base main',
    "$(command -v gh) pr create --base main",
    "$(brew --prefix)/bin/gh -R o/r pr create --base main",
], ids=["absolute", "relative", "variable", "quoted-variable", "substitution", "substitution-path"])
def test_create_through_gh_path_wrong_base_denied(cmd, feature_repo, gh_stub, run_hook):
    code, out, _ = run_hook(_payload(cmd), feature_repo)
    assert code == 0
    _assert_deny(out, "cannot create", '--base "main"')


def test_merge_variable_repo_is_not_read_as_gh(feature_repo, gh_stub, run_hook, tmp_path):
    gh_stub('{"baseRefName":"develop","headRefName":"feature/x"}')
    log = tmp_path / "gh.args"
    cmd = 'gh -R "$REPO" pr merge 42'
    _assert_allow(*run_hook(_payload(cmd), feature_repo, {"MOCK_GH_ARGS_FILE": str(log)}))
    assert log.read_text().splitlines() == [
        "pr view 42 --json baseRefName,headRefName --repo $REPO",
    ]


# In an ANSI-C string, \' does not close the quote. shlex alone cannot read that.
@pytest.mark.parametrize("cmd", [
    r"gh -R o/r pr create --base main --title $'it\'s'",
    r"gh --repo o/r pr create --base main --title $'it\'s'",
    r"gh --repo=o/r pr create --title $'it\'s' --base main",
    r"gh pr -R o/r create --title $'it\'s' --base main",
    r"/opt/homebrew/bin/gh pr create --base main --title $'it\'s'",
    r"bash -c $'gh pr create --title \'x --base main'",
    r"eval $'gh -R o/r pr create --title \'x --base main'",
    r"bash <<< $'gh pr create --title \'x --base main'",
    r""" "gh" -R o/r pr create --base main --title $'it\'s'""",
    r""" "$GH" pr create --base main --title $'it\'s'""",
    r"bash -cx $'gh pr create --title \'x --base main'",
    r"bash -c -e $'gh pr create --title \'x --base main'",
    r"bash -c -- $'gh pr create --title \'x --base main'",
], ids=[
    "short", "long", "equals", "after-pr", "path", "bash-c", "eval", "here-string",
    "quoted-gh", "quoted-variable", "c-before-letter", "option-after-c", "end-of-options",
])
def test_ansi_c_create_wrong_base_denied(cmd, feature_repo, gh_stub, run_hook):
    code, out, err = run_hook(_payload(cmd), feature_repo)
    assert code == 0
    assert "Traceback" not in err
    _assert_deny(out, "cannot create", '--base "main"')


@pytest.mark.parametrize("cmd", [
    r"echo $$'a\'; gh pr create --base main; echo 'b'",
    """echo "$'" && gh pr create --base main && echo "'" """,
    "cat <<EOF\n$'$(gh pr create --base main)'\nEOF",
    r"echo $(echo $'\'') ; gh pr create --base main",
    "gh pr create --base $'main'",
    """echo "$'$(gh pr create --base main)'" """,
    r"echo $(echo $'\')') ; $GH pr create --base main",
    "$($'true')gh pr create --base main",
    '$(true$"")gh pr create --base main',
], ids=[
    "process-id", "inside-double-quotes", "heredoc-prose", "inside-substitution", "base-value",
    "substitution-inside-double-quotes", "paren-in-substitution", "ansi-c-before-gh",
    "locale-before-gh",
])
def test_dollar_quote_does_not_hide_create(cmd, feature_repo, gh_stub, run_hook):
    code, out, err = run_hook(_payload(cmd), feature_repo)
    assert code == 0
    assert "Traceback" not in err
    _assert_deny(out, "cannot create", '--base "main"')


# An unclosed quote makes shlex raise, so these reach the pattern fallback.
@pytest.mark.parametrize("opener", [
    "gh -R o/r pr create", "gh --repo o/r pr create", "gh --repo=o/r pr create",
    "gh pr -R o/r create", "/opt/homebrew/bin/gh pr create", "true|gh -R o/r pr create",
], ids=["short", "long", "equals", "after-pr", "path", "after-pipe"])
@pytest.mark.parametrize("base", ["main", "develop"])
def test_unclosed_quote_create(opener, base, feature_repo, gh_stub, run_hook):
    code, out, err = run_hook(_payload(f'{opener} --base {base} --title "oops'), feature_repo)
    if base == "develop":
        _assert_allow(code, out, err)
    else:
        assert "Traceback" not in err
        _assert_deny(out, "cannot create", '--base "main"')


@pytest.mark.parametrize("opener", ["gh pr -R owner/repo merge", "gh -R owner/repo pr merge"],
                         ids=["after-pr", "before-pr"])
def test_unclosed_quote_merge_views_pr_in_selected_repo(
    opener, feature_repo, gh_stub, run_hook, tmp_path,
):
    gh_stub('{"baseRefName":"main","headRefName":"feature/x"}')
    log = tmp_path / "gh.args"
    cmd = f'{opener} 42 --subject "oops'
    code, out, _ = run_hook(_payload(cmd), feature_repo, {"MOCK_GH_ARGS_FILE": str(log)})
    assert code == 0
    _assert_deny(out, "PR #42")
    assert log.read_text().splitlines() == [
        "pr view 42 --json baseRefName,headRefName --repo owner/repo",
    ]


@pytest.mark.parametrize("cmd", [
    r"gh -R o/r pr create --base develop --title $'it\'s'",
    r"gh --repo o/r pr create --title $'it\'s' --base develop",
    r"bash -c $'gh pr create --title \'x --base develop'",
    r"gh -R o/r pr view 1 --jq $'it\'s'",
], ids=["short", "long", "bash-c", "other-subcommand"])
def test_parse_failure_correct_base_allowed(cmd, feature_repo, gh_stub, run_hook):
    _assert_allow(*run_hook(_payload(cmd), feature_repo))


def test_parse_failure_merge_views_pr_in_selected_repo(feature_repo, gh_stub, run_hook, tmp_path):
    gh_stub('{"baseRefName":"main","headRefName":"feature/x"}')
    log = tmp_path / "gh.args"
    cmd = r"gh -R owner/repo pr merge 42 --subject $'it\'s'"
    code, out, _ = run_hook(_payload(cmd), feature_repo, {"MOCK_GH_ARGS_FILE": str(log)})
    assert code == 0
    _assert_deny(out, "PR #42")
    assert log.read_text().splitlines() == [
        "pr view 42 --json baseRefName,headRefName --repo owner/repo",
    ]


# Merge by URL (#68) ---------------------------------------------------------

@pytest.mark.parametrize("cmd", [
    "gh pr merge https://github.com/other/repo/pull/5",
    "gh pr merge --squash 'https://github.com/other/repo/pull/5' --delete-branch",
    "bash -c 'gh pr merge https://github.com/other/repo/pull/5'",
], ids=["bare", "quoted-with-flags", "wrapped"])
def test_merge_by_url_views_pr_in_url_repo(cmd, feature_repo, gh_stub, run_hook, tmp_path):
    gh_stub('{"baseRefName":"main","headRefName":"feature/x"}')
    log = tmp_path / "gh.args"
    code, out, _ = run_hook(_payload(cmd), feature_repo, {"MOCK_GH_ARGS_FILE": str(log)})
    assert code == 0
    _assert_deny(
        out, 'PR #5 has base "main"',
        "gh pr edit https://github.com/other/repo/pull/5 --base develop",
    )
    assert log.read_text().splitlines() == [
        "pr view https://github.com/other/repo/pull/5 --json baseRefName,headRefName",
    ]


def test_merge_by_url_correct_base_allowed(feature_repo, gh_stub, run_hook):
    gh_stub('{"baseRefName":"develop","headRefName":"feature/x"}')
    _assert_allow(*run_hook(_payload("gh pr merge https://github.com/other/repo/pull/5"), feature_repo))


def test_merge_number_before_url_in_body_views_number(feature_repo, gh_stub, run_hook, tmp_path):
    gh_stub('{"baseRefName":"develop","headRefName":"feature/x"}')
    log = tmp_path / "gh.args"
    cmd = "gh pr merge 42 --body 'After https://github.com/other/repo/pull/5'"
    _assert_allow(*run_hook(_payload(cmd), feature_repo, {"MOCK_GH_ARGS_FILE": str(log)}))
    assert log.read_text().splitlines() == ["pr view 42 --json baseRefName,headRefName"]


@pytest.mark.parametrize("args", [
    "--body 'See https://github.com/other/repo/pull/7' 42",
    "-sb 'fix 7 things' 42",
    "-b 'fix 7 things' 42",
    "-t 'fix 7 things' 42",
    "--subject 'fix 7 things' 42",
    "-A 'a 7 b' 42",
    "--author-email 'a 7 b' 42",
    "-F 'notes 7 .md' 42",
    "--body-file 'notes 7 .md' 42",
    "--match-head-commit 7 42",
    "-R 7 42",
    "--repo 7 42",
    "--subject 'fix 7 things' -bx 42",
    "--subject 'fix 7 things' --body=x 42",
])
def test_merge_reads_number_after_flag_values(args, feature_repo, gh_stub, run_hook, tmp_path):
    gh_stub('{"baseRefName":"develop","headRefName":"feature/x"}')
    log = tmp_path / "gh.args"
    env = {"MOCK_GH_ARGS_FILE": str(log)}
    _assert_allow(*run_hook(_payload(f"gh pr merge {args}"), feature_repo, env))
    repo = " --repo 7" if args.startswith(("-R", "--repo")) else ""
    assert log.read_text().splitlines() == [f"pr view 42 --json baseRefName,headRefName{repo}"]


def test_merge_word_that_only_holds_a_url_views_number(feature_repo, gh_stub, run_hook, tmp_path):
    gh_stub('{"baseRefName":"develop","headRefName":"feature/x"}')
    log = tmp_path / "gh.args"
    cmd = "gh pr merge see:https://github.com/other/repo/pull/5"
    _assert_allow(*run_hook(_payload(cmd), feature_repo, {"MOCK_GH_ARGS_FILE": str(log)}))
    assert log.read_text().splitlines() == ["pr view 5 --json baseRefName,headRefName"]


def test_merge_by_url_with_tail_views_url(feature_repo, gh_stub, run_hook, tmp_path):
    gh_stub('{"baseRefName":"develop","headRefName":"feature/x"}')
    log = tmp_path / "gh.args"
    url = "https://github.com/other/repo/pull/5/files"
    env = {"MOCK_GH_ARGS_FILE": str(log)}
    _assert_allow(*run_hook(_payload(f"gh pr merge {url}"), feature_repo, env))
    assert log.read_text().splitlines() == [f"pr view {url} --json baseRefName,headRefName"]


def test_merge_by_url_with_variable_views_number(feature_repo, gh_stub, run_hook, tmp_path):
    """gh runs without a shell here, so a URL holding $ORG would not be found."""
    gh_stub('{"baseRefName":"main","headRefName":"feature/x"}')
    log = tmp_path / "gh.args"
    cmd = 'gh pr merge "https://github.com/$ORG/app/pull/42"'
    code, out, _ = run_hook(_payload(cmd), feature_repo, {"MOCK_GH_ARGS_FILE": str(log)})
    assert code == 0
    _assert_deny(out, "PR #42")
    assert log.read_text().splitlines() == ["pr view 42 --json baseRefName,headRefName"]


def test_eval_merge_looks_up_once(feature_repo, gh_stub, run_hook, tmp_path):
    gh_stub('{"baseRefName":"develop","headRefName":"feature/x"}')
    log = tmp_path / "gh.args"
    env = {"MOCK_GH_ARGS_FILE": str(log)}
    _assert_allow(*run_hook(_payload("eval gh pr merge 42"), feature_repo, env))
    assert log.read_text().splitlines() == ["pr view 42 --json baseRefName,headRefName"]


@pytest.mark.parametrize("args, expected", [
    ('"$mode" https://github.com/other/repo/pull/5', "https://github.com/other/repo/pull/5"),
    ("--body 'See https://github.com/other/repo/pull/7' \"https://github.com/$ORG/app/pull/42\"", "42"),
    ("--body 'fixes 7 now' \"$mode\" 42", "42"),
    ("--body 'fixes 7 now' \"$REPO_URL/pull/42\"", "42"),
    ("--body 'fixes 7 now' '#42'", "42"),
], ids=["variable-before-url", "variable-url", "variable-before-number", "url-in-variable", "hash-number"])
def test_merge_finds_pr_among_arguments(args, expected, feature_repo, gh_stub, run_hook, tmp_path):
    gh_stub('{"baseRefName":"develop","headRefName":"feature/x"}')
    log = tmp_path / "gh.args"
    env = {"MOCK_GH_ARGS_FILE": str(log)}
    _assert_allow(*run_hook(_payload(f"gh pr merge {args}"), feature_repo, env))
    assert log.read_text().splitlines() == [f"pr view {expected} --json baseRefName,headRefName"]


def test_merge_without_pr_argument_ignores_number_in_body(feature_repo, gh_stub, run_hook, tmp_path):
    gh_stub('{"baseRefName":"main","headRefName":"feature/x"}')
    log = tmp_path / "gh.args"
    env = {"MOCK_GH_ARGS_FILE": str(log), "MOCK_GH_STDOUT_PR_LIST": '[{"number":42}]'}
    code, out, _ = run_hook(_payload("gh pr merge --body 'fixes 7 now'"), feature_repo, env)
    assert code == 0
    _assert_deny(out, "PR #42")
    assert log.read_text().splitlines() == [
        "pr list --head feature/x --json number",
        "pr view 42 --json baseRefName,headRefName",
    ]


# Bash runs the create in each of these.
@pytest.mark.parametrize("cmd", [
    "bash -c 'gh pr create --base main' \"a\\\\\n\"",
    "bash -c '# note \\\ngh pr create --base main'",
    "bash <<'EOF'\n# note \\\ngh pr create --base main\nEOF",
    "g\\\nh pr create --base main",
    "gh pr create \\\r\n --base main",
    'echo "$\\\n(gh pr create --base main)"',
    "cat <<EOF\nit's \\\nEOF\nEOF\nbash -c 'gh pr create --base main'",
    "cat <<EOF\nit's \\\\\nEOF\nbash -c 'gh pr create --base main'",
], ids=[
    "escaped-backslash", "comment-in-script", "comment-in-heredoc", "inside-word", "crlf",
    "inside-substitution-opener", "joined-terminator", "escaped-backslash-terminator",
])
def test_line_continuation_does_not_hide_create(cmd, feature_repo, gh_stub, run_hook):
    code, out, err = run_hook(_payload(cmd), feature_repo)
    assert code == 0
    assert "Traceback" not in err
    _assert_deny(out, "cannot create", '--base "main"')


@pytest.mark.parametrize("word", [
    "E'O'F", "'E'OF", 'E"O"F', "E\\OF", "$'EOF'", "'E''OF'",
], ids=["quoted-middle", "quoted-start", "double-quoted", "escaped", "ansi-c", "two-parts"])
def test_heredoc_delimiter_with_quotes_does_not_hide_create(word, feature_repo, gh_stub, run_hook):
    cmd = f"cat <<{word}\nit's\nEOF\nbash -c 'gh pr create --base main'"
    code, out, err = run_hook(_payload(cmd), feature_repo)
    assert code == 0
    assert "Traceback" not in err
    _assert_deny(out, "cannot create", '--base "main"')


def test_quoted_heredoc_delimiter_keeps_body_as_data_in_substitution(feature_repo, gh_stub, run_hook):
    cmd = "gh pr create --base develop --body \"$(cat <<E'O'F\n$(gh pr create --base main)\nEOF\n)\""
    _assert_allow(*run_hook(_payload(cmd), feature_repo))


@pytest.mark.parametrize("cmd", [
    "echo \"$(bash <<E'O'F\ngh pr create --base main\nEOF\n)\"",
    "echo \"$(bash <<'EOF'\ngh pr create --base main\nEOF\n)\"",
    "X=\"$(cat <<'EOF' | /bin/sh\ngh pr create --base main\nEOF\n)\"",
    "echo \"$(cat <<'EOF' \\\n| bash\ngh pr create --base main\nEOF\n)\"",
], ids=["odd-delimiter", "quoted-delimiter", "pipeline", "continued-line"])
def test_shell_reads_heredoc_in_quoted_substitution_denied(cmd, feature_repo, gh_stub, run_hook):
    code, out, err = run_hook(_payload(cmd), feature_repo)
    assert code == 0
    assert "Traceback" not in err
    _assert_deny(out, "cannot create", '--base "main"')


@pytest.mark.parametrize("body", [
    "run bash, never gh pr create --base main",
    "bash\ngh pr create --base main",
    "never gh pr create --base main \\",
], ids=["shell-in-prose", "shell-on-first-line", "ends-in-backslash"])
def test_pr_body_heredoc_mention_allowed(body, feature_repo, gh_stub, run_hook):
    cmd = f"gh pr create --base develop --body \"$(cat <<'EOF'\n{body}\nEOF\n)\""
    _assert_allow(*run_hook(_payload(cmd), feature_repo))


def test_joined_heredoc_line_is_not_a_terminator(feature_repo, gh_stub, run_hook):
    cmd = "cat <<EOF\nx \\\nEOF\nit's\nEOF\nbash -c 'gh pr create --base main'"
    code, out, _ = run_hook(_payload(cmd), feature_repo)
    assert code == 0
    _assert_deny(out, "cannot create", '--base "main"')


def test_merge_branch_name_with_digits_is_not_a_number(feature_repo, gh_stub, run_hook, tmp_path):
    log = tmp_path / "gh.args"
    env = {"MOCK_GH_ARGS_FILE": str(log), "MOCK_GH_STDOUT_PR_LIST": "[]"}
    _assert_allow(*run_hook(_payload("gh pr merge 5-fix-login"), feature_repo, env))
    assert log.read_text().splitlines() == ["pr list --head feature/x --json number"]
