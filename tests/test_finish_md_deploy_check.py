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
    env = {**os.environ, "HOME": str(home), "GIT_CONFIG_GLOBAL": os.devnull}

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
    git("commit", "--allow-empty", "-m", "Later commit")
    git("update-ref", "refs/remotes/origin/main", git("rev-parse", "HEAD"))

    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    shim = os.open(bin_dir / "git", os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o700)
    with os.fdopen(shim, "w", encoding="utf-8") as script:
        script.write(
            '#!/bin/sh\nprintf \'%s\\n\' "$1" >> "$GIT_LOG"\n'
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
        return subprocess.run(
            [shell, "-c", block],
            cwd=repo,
            env={
                **env,
                "PATH": f"{bin_dir}{os.pathsep}{env['PATH']}",
                "VERSION": version,
                "STUB_LOG": str(stub_log),
                "GIT_LOG": str(git_log),
                "STUB_EXIT": "5",
            },
            capture_output=True,
            text=True,
        )

    return run, release_sha, stub_log, git_log


def test_step_4c_checks_the_release_tag_commit(deploy_check):
    run, release_sha, stub_log, _ = deploy_check
    result = run()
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
    assert result.stdout == ""
    assert "fetch" not in git_log.read_text(encoding="utf-8").splitlines()


def test_step_4c_skips_without_tag(deploy_check):
    run, _, stub_log, _ = deploy_check
    result = run(version="v0.0.0")
    assert result.returncode == 0, result.stderr
    assert not stub_log.exists()
    assert "repo_deploy skipped: no tag v0.0.0" in result.stdout


def test_step_4c_never_merges_tags_pushes_or_fetches(deploy_check):
    run, _, _, git_log = deploy_check
    result = run()
    assert result.returncode == 0, result.stderr
    commands = set(git_log.read_text(encoding="utf-8").splitlines())
    assert commands & {"fetch", "push", "merge", "tag", "pull", "checkout", "commit"} == set()
    block = re.search(r"```bash\n(.*?)```", _step_4c(), re.S)[1]
    assert "gh " not in block


def test_step_4c_names_every_outcome():
    prose = _step_4c().split("Report each `repo_deploy:` line as it stands:", 1)[1]
    for outcome in (
        "no deploy entry",
        "no main deploy",
        "deploy type none",
        "Exit 0",
        "Exit 1",
        "Exit 2",
        "Exit 3",
        "Exit 4",
        "Exit 5",
        "held",
        "timeout",
        "environment",
        "find_releases",
        "retry it silently",
        "repo_deploy skipped: no tag",
    ):
        assert outcome in prose, outcome


def test_hotfix_finish_names_step_4c():
    text = FINISH.read_text(encoding="utf-8")
    hotfix = text.split("### 5. Hotfix Branch Finish", 1)[1].split("### 6.", 1)[0]
    assert "(step 4c)" in hotfix
