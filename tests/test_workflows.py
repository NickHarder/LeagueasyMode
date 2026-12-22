"""What GitHub's workflows publish, and what has to pass before they do.

Read as text, since no dependency of the project reads YAML: the workflows keep one shape, a job's
name two spaces in and its settings four.
"""

import re
from pathlib import Path
from typing import Final

WORKFLOWS_DIRECTORY: Final = Path(__file__).parents[1] / ".github" / "workflows"
JOB_PATTERN: Final = re.compile(r"^  ([\w-]+):\n((?:(?: {4}.*)?\n)*)", re.M)
NEEDS_PATTERN: Final = re.compile(r"^    needs: \[?([\w, -]+)\]?$", re.M)
USES_PATTERN: Final = re.compile(r"^ *(?:- )?uses: (.+)$", re.M)
PINNED_ACTION_PATTERN: Final = re.compile(r"[\w./-]+@[0-9a-f]{40}  # v\d+\.\d+\.\d+")


def workflow_text(name: str) -> str:
    return (WORKFLOWS_DIRECTORY / name).read_text(encoding="utf-8")


def jobs_of(workflow_name: str) -> dict[str, str]:
    """Each job's settings, as text, by the job's name."""
    return dict(JOB_PATTERN.findall(workflow_text(workflow_name).split("\njobs:\n")[1]))


def needs_of(job: str) -> set[str]:
    needs_match = NEEDS_PATTERN.search(job)
    return set(needs_match[1].split(", ")) if needs_match else set()


def triggers_of(workflow_name: str) -> str:
    return workflow_text(workflow_name).split("\non:\n")[1].split("\n\n")[0]


def test_a_prerelease_waits_for_every_other_job() -> None:
    # The secret scan and the app's own build were left out: a push to main that failed either
    # was still offered to the app (review of 2026-12-22, S-new1).
    jobs = jobs_of("ci.yml")
    assert len(jobs) > 10
    assert needs_of(jobs["prerelease"]) == jobs.keys() - {"prerelease"}


def test_the_secret_scan_runs_wherever_something_is_published() -> None:
    # A job skipped skips the jobs that need it, and a scan that never ran proves nothing.
    assert "\n    if:" not in "\n" + jobs_of("ci.yml")["gitleaks"]


def test_a_release_waits_for_every_check_of_its_own_commit() -> None:
    jobs = jobs_of("release.yml")
    assert needs_of(jobs["release"]) == {"checks"}
    assert "needs.checks.result == 'success'" in jobs["release"]
    assert "uses: ./.github/workflows/ci.yml\n" in jobs["checks"]


def test_only_the_dependency_audit_runs_by_the_week() -> None:
    scheduled = [
        path.name for path in WORKFLOWS_DIRECTORY.iterdir() if "schedule:" in triggers_of(path.name)
    ]
    assert scheduled == ["dependency-audit.yml"]
    assert "gh release" not in workflow_text("dependency-audit.yml")


def test_only_the_try_of_open_with_league_may_fail_and_only_on_a_push() -> None:
    # It waits for a Mac's launchd: its timing must never hold up a release, and a pull request that
    # breaks the switch must still fail. The script's own waits can come to a little over three
    # minutes (185 seconds), and it is not to be cut off before it says which step failed.
    ci_text = workflow_text("ci.yml")
    assert ci_text.count("continue-on-error") == 1
    try_step = (
        "      - run: overlay/macos/scripts/try_open_with_league.sh "
        '"$RUNNER_TEMP/app/LeagueasyMode.app"\n'
        "        timeout-minutes: 5\n"
        "        continue-on-error: ${{ github.event_name == 'push' }}\n"
    )
    assert try_step in jobs_of("ci.yml")["macos-app"]
    assert ci_text.count("try_open_with_league.sh") == 1
    assert "try_open_with_league.sh" not in workflow_text("release.yml")
    assert "continue-on-error" not in workflow_text("release.yml")


def test_every_action_is_named_by_its_commit() -> None:
    for workflow_path in WORKFLOWS_DIRECTORY.iterdir():
        for action in USES_PATTERN.findall(workflow_text(workflow_path.name)):
            is_own_workflow = action.startswith("./.github/workflows/")
            assert is_own_workflow or PINNED_ACTION_PATTERN.fullmatch(action), action
