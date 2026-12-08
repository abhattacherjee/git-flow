"""Step 4c of /finish runs the production deploy checks after a release or hotfix (#63)."""
from pathlib import Path
import re

FINISH = Path(__file__).resolve().parent.parent / "commands" / "finish.md"


def _step_4c():
    text = FINISH.read_text(encoding="utf-8")
    return text.split("### 4c. Production deploy checks", 1)[1].split("### 5.", 1)[0]


def test_step_4c_runs_repo_deploy_for_main():
    step = _step_4c()
    block = re.search(r"```bash\n(.*?)```", step, re.S)[1]
    assert 'if [ -f "$DEPLOY" ]; then' in block
    assert '--branch main --merge "$(git rev-parse origin/main)" --repo .' in block


def test_step_4c_never_merges_tags_or_pushes():
    block = re.search(r"```bash\n(.*?)```", _step_4c(), re.S)[1]
    for word in ("git merge", "git tag", "git push", "gh pr merge", "gh release"):
        assert word not in block, word
    assert "never merges, tags or pushes" in _step_4c()


def test_step_4c_reports_every_outcome():
    step = _step_4c()
    for outcome in ("no deploy entry", "Exit 0", "Exit 5", "Exit 1", "Exit 2", "retry it"):
        assert outcome in step, outcome


def test_hotfix_finish_names_step_4c():
    text = FINISH.read_text(encoding="utf-8")
    hotfix = text.split("### 5. Hotfix Branch Finish", 1)[1].split("### 6.", 1)[0]
    assert "(step 4c)" in hotfix
