"""Run the repository's blocking and advisory Python quality checks."""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import subprocess
import sys
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
ARTIFACT_DIR = ROOT / ".artifacts" / "quality"
BASELINE_FILE = ROOT / "quality-baseline.json"
CANONICAL_ARTIFACTS = (
    "state/processed_albums.json",
    "state/processed_tracks.json",
    "state/listening_history.json",
    "state/listening_history_progress.json",
    "state/rejected_tracks.json",
    "reports/run_report.txt",
    "reports/run_summary.json",
    "reports/not_found_retries.json",
)


def snapshot_canonical_artifacts(root=ROOT):
    """Return existence and content hashes without requiring a clean worktree."""
    root = Path(root)
    snapshot = {}
    for relative_path in CANONICAL_ARTIFACTS:
        path = root / relative_path
        if path.is_file():
            snapshot[relative_path] = {
                "exists": True,
                "sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
            }
        else:
            snapshot[relative_path] = {"exists": False, "sha256": None}
    return snapshot


def canonical_artifact_changes(before, after):
    return sorted(
        relative_path
        for relative_path in CANONICAL_ARTIFACTS
        if before.get(relative_path) != after.get(relative_path)
    )


def not_found_entry_count(root=ROOT):
    path = Path(root) / "reports/not_found_retries.json"
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    entries = payload.get("entries")
    return len(entries) if isinstance(entries, list) else None


def canonical_not_found_report_diagnostics(root=ROOT):
    """Validate the committed canonical state/report, never dirty worktree files."""
    try:
        processed_albums = json.loads(
            subprocess.check_output(
                ["git", "show", "HEAD:state/processed_albums.json"],
                cwd=Path(root),
                text=True,
                encoding="utf-8",
            )
        )
        not_found_report = json.loads(
            subprocess.check_output(
                ["git", "show", "HEAD:reports/not_found_retries.json"],
                cwd=Path(root),
                text=True,
                encoding="utf-8",
            )
        )
    except (OSError, subprocess.CalledProcessError, json.JSONDecodeError):
        return []
    return canonical_not_found_report_payload_diagnostics(processed_albums, not_found_report)


def canonical_not_found_report_payload_diagnostics(processed_albums, not_found_report):
    """Validate not-found membership from already loaded JSON payloads."""
    try:
        from scripts.stage_canonical_state import validate_not_found_report_membership
    except ModuleNotFoundError:
        from stage_canonical_state import validate_not_found_report_membership

    return validate_not_found_report_membership(processed_albums, not_found_report)


def committed_not_found_counts(root=ROOT):
    """Return committed not-found counts for explicit quality-gate evidence."""
    try:
        processed_albums = json.loads(
            subprocess.check_output(
                ["git", "show", "HEAD:state/processed_albums.json"],
                cwd=Path(root),
                text=True,
                encoding="utf-8",
            )
        )
        not_found_report = json.loads(
            subprocess.check_output(
                ["git", "show", "HEAD:reports/not_found_retries.json"],
                cwd=Path(root),
                text=True,
                encoding="utf-8",
            )
        )
    except (OSError, subprocess.CalledProcessError, json.JSONDecodeError):
        return None, None
    state_count = sum(
        isinstance(value, dict) and value.get("skipped_reason") == "not_found"
        for value in processed_albums.values()
    )
    entries = not_found_report.get("entries")
    return state_count, len(entries) if isinstance(entries, list) else None


def _configure_output():
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, OSError):
            pass


_configure_output()


def load_baseline(path=BASELINE_FILE):
    with Path(path).open(encoding="utf-8") as handle:
        baseline = json.load(handle)
    required = {
        "line_coverage",
        "branch_coverage",
        "max_cyclomatic_complexity",
        "vulture_findings",
        "deptry_findings",
        "bandit_low_medium_findings",
    }
    missing = sorted(required.difference(baseline))
    if missing:
        raise ValueError(f"quality baseline missing keys: {', '.join(missing)}")
    return baseline


def coverage_regressed(current, baseline):
    return current + 1e-9 < baseline


def metric_trend(current, baseline, *, lower_is_better=True):
    if current == baseline:
        return "stable"
    if lower_is_better:
        return "improvement" if current < baseline else "regression"
    return "improvement" if current > baseline else "regression"


def _run(label, args):
    print(f"\n== {label} ==")
    completed = subprocess.run(
        [sys.executable, *args],
        cwd=ROOT,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
    )
    output = "\n".join(part for part in (completed.stdout, completed.stderr) if part)
    if output.strip():
        print(output.rstrip())
    return completed.returncode, output


def _bandit_metrics(path):
    try:
        with Path(path).open(encoding="utf-8") as handle:
            results = json.load(handle).get("results", [])
    except (OSError, json.JSONDecodeError):
        return 0, 0
    high = sum(item.get("issue_severity") == "HIGH" for item in results)
    low_medium = sum(item.get("issue_severity") in {"LOW", "MEDIUM"} for item in results)
    return high, low_medium


def _count_vulture_findings(output):
    return len(re.findall(r"\(\d+% confidence\)", output))


def _count_deptry_findings(output):
    return len(re.findall(r"\bDEP\d{3}\b", output))


def _max_radon_complexity(path):
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return 0
    values = [
        item["complexity"]
        for items in payload.values()
        if isinstance(items, list)
        for item in items
        if "complexity" in item
    ]
    return max(values, default=0)


def _pip_audit_status(returncode, output):
    if returncode == 0:
        return "PASS"
    network_markers = (
        "connection",
        "network",
        "temporary failure",
        "timed out",
        "name or service not known",
        "could not resolve",
        "proxy",
    )
    if any(marker in output.lower() for marker in network_markers):
        return "BLOCKED (network unavailable)"
    return "ADVISORY FAIL"


def run_gate():
    baseline = load_baseline()
    ARTIFACT_DIR.mkdir(parents=True, exist_ok=True)
    blocking_failures = []

    consistency_diagnostics = canonical_not_found_report_diagnostics()
    head_state_count, head_report_count = committed_not_found_counts()
    print(
        "\n== committed canonical state/report counts ==\n"
        f"HEAD_STATE_NOT_FOUND={head_state_count}\n"
        f"HEAD_REPORT_ENTRIES={head_report_count}"
    )
    if consistency_diagnostics:
        print("\n== canonical state/report consistency ==")
        print("\n".join(consistency_diagnostics))
        blocking_failures.append("not_found report inconsistent with processed albums")
    else:
        print("NOT_FOUND_REPORT_CONSISTENT=true")

    canonical_before = snapshot_canonical_artifacts()
    not_found_before = not_found_entry_count()
    pytest_code, _ = _run(
        "pytest + coverage",
        [
            "-m",
            "pytest",
            "-q",
            "--cov=spotify_automation",
            "--cov-branch",
            f"--cov-report=json:{ARTIFACT_DIR / 'coverage.json'}",
            "--cov-report=term-missing",
        ],
    )
    canonical_after = snapshot_canonical_artifacts()
    changed_artifacts = canonical_artifact_changes(canonical_before, canonical_after)
    not_found_after = not_found_entry_count()
    print(
        "\n== canonical artifact isolation ==\n"
        f"CANONICAL_ARTIFACTS_CHANGED_BY_TESTS={len(changed_artifacts)}\n"
        f"NOT_FOUND_ENTRIES_BEFORE={not_found_before}\n"
        f"NOT_FOUND_ENTRIES_AFTER={not_found_after}"
    )
    if changed_artifacts:
        print("Changed canonical artifacts: " + ", ".join(changed_artifacts))
        blocking_failures.append("pytest modified canonical artifacts")
    if pytest_code:
        blocking_failures.append(f"pytest exit={pytest_code}")

    ruff_code, _ = _run("ruff", ["-m", "ruff", "check", "."])
    if ruff_code:
        blocking_failures.append(f"ruff exit={ruff_code}")

    coverage_path = ARTIFACT_DIR / "coverage.json"
    if coverage_path.exists():
        with coverage_path.open(encoding="utf-8") as handle:
            totals = json.load(handle)["totals"]
        line_coverage = (
            100 * totals.get("covered_lines", 0) / totals.get("num_statements", 1)
        )
        num_branches = totals.get("num_branches", 0)
        covered_branches = totals.get("covered_branches", 0)
        branch_coverage = 100 * covered_branches / num_branches if num_branches else 100.0
        print(f"\n== coverage ratchet ==\nline={line_coverage:.2f}% baseline={baseline['line_coverage']:.2f}%")
        print(f"branch={branch_coverage:.2f}% baseline={baseline['branch_coverage']:.2f}%")
        if coverage_regressed(line_coverage, baseline["line_coverage"]):
            blocking_failures.append("line coverage regressed")
        if coverage_regressed(branch_coverage, baseline["branch_coverage"]):
            blocking_failures.append("branch coverage regressed")
    else:
        blocking_failures.append("coverage report missing")

    bandit_path = ARTIFACT_DIR / "bandit.json"
    bandit_code, bandit_output = _run(
        "bandit",
        ["-m", "bandit", "-r", "src/spotify_automation", "-f", "json", "-o", str(bandit_path)],
    )
    high, low_medium = _bandit_metrics(bandit_path)
    print(f"Bandit: HIGH={high} LOW_MEDIUM={low_medium}")
    if not bandit_path.exists():
        blocking_failures.append("Bandit report missing")
    if high:
        blocking_failures.append(f"Bandit HIGH findings={high}")
    if bandit_code and not bandit_output:
        print(f"Bandit advisory command exit={bandit_code}")
    bandit_trend = metric_trend(low_medium, baseline["bandit_low_medium_findings"])
    print(f"Bandit LOW/MEDIUM trend={bandit_trend}")

    _, vulture_output = _run("vulture (advisory)", ["-m", "vulture", "src/spotify_automation"])
    vulture_findings = _count_vulture_findings(vulture_output)
    print(
        f"Vulture findings={vulture_findings} "
        f"trend={metric_trend(vulture_findings, baseline['vulture_findings'])}"
    )

    _, deptry_output = _run("deptry (advisory)", ["-m", "deptry", "."])
    deptry_findings = _count_deptry_findings(deptry_output)
    print(
        f"deptry findings={deptry_findings} "
        f"trend={metric_trend(deptry_findings, baseline['deptry_findings'])}"
    )

    radon_path = ARTIFACT_DIR / "radon.json"
    _run("radon (advisory)", ["-m", "radon", "cc", "src/spotify_automation", "-j", "-O", str(radon_path)])
    radon_complexity = _max_radon_complexity(radon_path)
    print(
        f"Radon max complexity={radon_complexity} "
        f"trend={metric_trend(radon_complexity, baseline['max_cyclomatic_complexity'])}"
    )

    pip_audit_code, pip_audit_output = _run(
        "pip-audit (advisory)", ["-m", "pip_audit", "-r", "requirements.txt"]
    )
    print(f"pip-audit status={_pip_audit_status(pip_audit_code, pip_audit_output)}")

    if blocking_failures:
        print("\nQUALITY GATE: FAIL")
        for failure in blocking_failures:
            print(f"BLOCKING: {failure}")
        return 1
    print("\nQUALITY GATE: PASS (advisories reported above)")
    return 0


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.parse_args()
    return run_gate()


if __name__ == "__main__":
    raise SystemExit(main())
