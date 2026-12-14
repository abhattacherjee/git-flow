"""Step 4c of /finish runs the production deploy checks after a release or hotfix (#63)."""

import json
import os
import re
import shlex
import shutil
import subprocess
from pathlib import Path

import pytest

FINISH = Path(__file__).resolve().parent.parent / "commands" / "finish.md"


def _step_4c():
    text = FINISH.read_text(encoding="utf-8")
    return text.split("### 4c. Production deploy checks", 1)[1].split("### 5.", 1)[0]


@pytest.fixture(params=["bash", "zsh"])
def shell(request):
    if request.param == "zsh" and shutil.which("zsh") is None:
        pytest.skip("zsh is not on PATH")
    return request.param


@pytest.fixture
def deploy_check(tmp_path, shell):
    real_git = shutil.which("git")
    repo = tmp_path / "repo"
    repo.mkdir()
    home = tmp_path / "home"
    helper = home / ".claude" / "skills" / "ship-issue" / "scripts" / "repo_deploy.py"
    helper.parent.mkdir(parents=True)
    env = {key: value for key, value in os.environ.items() if not key.startswith("GIT_")}
    env["GIT_CONFIG_GLOBAL"] = os.devnull
    env["GIT_CONFIG_NOSYSTEM"] = "1"
    env["HOME"] = str(home)

    def git(*args):
        return subprocess.run(
            [real_git, *args], cwd=repo, env=env, check=True, capture_output=True, text=True
        ).stdout.strip()

    git("init", "-b", "main")
    git("config", "user.name", "Test")
    git("config", "user.email", "test@example.com")
    git("commit", "--allow-empty", "-m", "Release commit")
    release_sha = git("rev-parse", "HEAD")
    git("tag", "-a", "v9.9.9", "-m", "Release v9.9.9")
    git("tag", "v8.8.8", release_sha)
    git("commit", "--allow-empty", "-m", "Later commit")
    git("update-ref", "refs/remotes/origin/main", git("rev-parse", "HEAD"))

    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    shim = os.open(bin_dir / "git", os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o700)
    with os.fdopen(shim, "w", encoding="utf-8") as script:
        script.write(
            '#!/bin/sh\nprintf \'%s\\n\' "$*" >> "$GIT_LOG"\n'
            f'exec {shlex.quote(real_git)} "$@"\n'
        )

    stub_log = tmp_path / "stub.json"
    git_log = tmp_path / "git.log"
    git_log.write_text("", encoding="utf-8")
    block = re.search(r"```bash\n(.*?)```", _step_4c(), re.S)[1]

    def run(*, version="v9.9.9", install_helper=True):
        if install_helper:
            helper.write_text(
                "import json\nimport os\nimport sys\n\n"
                'with open(os.environ["STUB_LOG"], "w", encoding="utf-8") as log:\n'
                "    json.dump(sys.argv[1:], log)\n"
                'sys.exit(int(os.environ.get("STUB_EXIT", "0")))\n',
                encoding="utf-8",
            )
        run_env = {
            **env,
            "PATH": f"{bin_dir}{os.pathsep}{env['PATH']}",
            "STUB_LOG": str(stub_log),
            "GIT_LOG": str(git_log),
            "STUB_EXIT": "5",
        }
        if version is None:
            run_env.pop("VERSION", None)
        else:
            run_env["VERSION"] = version
        return subprocess.run(
            [shell, "-c", block],
            cwd=repo,
            env=run_env,
            capture_output=True,
            text=True,
        )

    return run, release_sha, stub_log, git_log


@pytest.mark.parametrize("version", ["v9.9.9", "v8.8.8"], ids=["annotated", "lightweight"])
def test_step_4c_checks_the_release_tag_commit(deploy_check, version):
    run, release_sha, stub_log, _ = deploy_check
    result = run(version=version)
    assert result.returncode == 0, result.stderr
    assert json.loads(stub_log.read_text(encoding="utf-8")) == [
        "--branch", "main", "--merge", release_sha, "--repo", "."
    ]
    assert "repo_deploy exit 5" in result.stdout


def test_step_4c_skips_when_helper_missing(deploy_check):
    run, _, stub_log, git_log = deploy_check
    result = run(install_helper=False)
    assert result.returncode == 0, result.stderr
    assert not stub_log.exists()
    assert "repo_deploy skipped:" in result.stdout
    assert "is not installed" in result.stdout
    assert git_log.read_text(encoding="utf-8") == ""


@pytest.mark.parametrize("version", [None, ""], ids=["unset", "empty"])
def test_step_4c_skips_when_version_empty(deploy_check, version):
    run, _, stub_log, _ = deploy_check
    result = run(version=version)
    assert result.returncode == 0, result.stderr
    assert not stub_log.exists()
    assert "repo_deploy skipped: VERSION is empty" in result.stdout


def test_step_4c_skips_without_tag(deploy_check):
    run, _, stub_log, _ = deploy_check
    result = run(version="v0.0.0")
    assert result.returncode == 0, result.stderr
    assert not stub_log.exists()
    assert "repo_deploy skipped: no tag v0.0.0" in result.stdout


def test_step_4c_runs_only_rev_parse(deploy_check):
    run, _, _, git_log = deploy_check
    result = run()
    assert result.returncode == 0, result.stderr
    commands = git_log.read_text(encoding="utf-8").splitlines()
    assert commands == ['rev-parse --verify --quiet refs/tags/v9.9.9^0']
    block = re.search(r"```bash\n(.*?)```", _step_4c(), re.S)[1]
    assert "gh " not in block


def test_step_4c_block_has_no_commit_word():
    """harden-repo's require-preflight hook blocks an inline Bash call whose text has this word."""
    block = re.search(r"```bash\n(.*?)```", _step_4c(), re.S)[1]
    assert re.search(r"commit", block, re.I) is None


def test_step_4c_sets_no_timeout_cap():
    block = re.search(r"```bash\n(.*?)```", _step_4c(), re.S)[1]
    assert "--timeout" not in block


def test_step_4c_names_this_steps_outcomes():
    step = _step_4c()
    prose = step.split("```", 2)[2]
    for outcome in (
        "Report each `repo_deploy:` line as it stands",
        "repo_deploy skipped",
        "no deploy entry",
        "no main deploy",
        "deploy type none",
        "Exit 1",
        "Exit 3",
        "Exit 4",
        "Exit 5",
        "retry it silently",
        "environment",
        "find_releases",
        "live-deploy.md",
        "step 7",
    ):
        assert outcome in prose, outcome
    for instruction in ("run_in_background", "silence is not a stall", "step 6"):
        assert instruction in step, instruction
    # A silent wait is normal: repo_deploy.py prints nothing until it exits.
    assert "no output for about" not in step


def test_release_finish_names_step_4c_after_script():
    text = FINISH.read_text(encoding="utf-8")
    release = text.split("### 4. Release Branch Finish", 1)[1].split("### 4a.", 1)[0]
    assert "you still run step 4c after it finishes" in release
    assert "--no-tag" in release
    assert "step 4c needs it" in release
    # HEAD after the step 4 block is the develop back-merge, not main.
    assert "`git rev-parse origin/main` right after the push to main" in release


def test_hotfix_finish_names_step_4c():
    text = FINISH.read_text(encoding="utf-8")
    hotfix = text.split("### 5. Hotfix Branch Finish", 1)[1].split("### 6.", 1)[0]
    assert "(step 4c)" in hotfix
