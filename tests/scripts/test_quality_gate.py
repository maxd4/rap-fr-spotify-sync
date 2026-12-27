import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from scripts.quality_gate import (
    canonical_artifact_changes,
    _pip_audit_status,
    canonical_not_found_report_payload_diagnostics,
    coverage_regressed,
    load_baseline,
    metric_trend,
    not_found_entry_count,
    snapshot_canonical_artifacts,
)


class QualityGateTests(unittest.TestCase):
    def test_baseline_requires_all_ratchet_metrics(self):
        with TemporaryDirectory() as temp_dir:
            path = Path(temp_dir) / "baseline.json"
            path.write_text(json.dumps({"line_coverage": 80}), encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "branch_coverage"):
                load_baseline(path)

    def test_coverage_ratchet_never_accepts_a_regression(self):
        self.assertFalse(coverage_regressed(80.0, 80.0))
        self.assertTrue(coverage_regressed(79.99, 80.0))

    def test_advisory_trend_reports_improvement_stability_and_regression(self):
        self.assertEqual(metric_trend(2, 3), "improvement")
        self.assertEqual(metric_trend(3, 3), "stable")
        self.assertEqual(metric_trend(4, 3), "regression")

    def test_pip_audit_network_failure_is_blocked_not_failed(self):
        self.assertEqual(
            _pip_audit_status(1, "Temporary failure in name resolution"),
            "BLOCKED (network unavailable)",
        )

    def test_quality_gate_detects_inconsistent_canonical_not_found_report(self):
        with TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            (root / "state").mkdir()
            (root / "reports").mkdir()
            (root / "state/processed_albums.json").write_text(
                '{"artist|album": {"skipped_reason": "not_found"}}',
                encoding="utf-8",
            )
            (root / "reports/not_found_retries.json").write_text(
                '{"entries": []}',
                encoding="utf-8",
            )

            diagnostics = canonical_not_found_report_payload_diagnostics(
                json.loads((root / "state/processed_albums.json").read_text(encoding="utf-8")),
                json.loads((root / "reports/not_found_retries.json").read_text(encoding="utf-8")),
            )

            self.assertIn("NOT_FOUND_REPORT_INCONSISTENT", diagnostics)
            self.assertIn("missing_from_report=['artist|album']", diagnostics)

    def test_semantic_gate_uses_committed_payloads_not_dirty_report(self):
        state = {
            f"artist|album-{index}": {"skipped_reason": "not_found"}
            for index in range(18)
        }
        committed_report = {"entries": [{"state_key": key} for key in state]}
        dirty_report = {"entries": []}

        self.assertEqual(canonical_not_found_report_payload_diagnostics(state, committed_report), [])
        self.assertNotEqual(
            canonical_not_found_report_payload_diagnostics(state, dirty_report),
            [],
        )

    def test_isolation_gate_fails_when_pytest_changes_dirty_artifact(self):
        with TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            report = root / "reports/not_found_retries.json"
            report.parent.mkdir()
            report.write_text('{"entries": [{"state_key": "one"}]}', encoding="utf-8")
            before = snapshot_canonical_artifacts(root)
            report.write_text('{"entries": []}', encoding="utf-8")
            after = snapshot_canonical_artifacts(root)

            self.assertEqual(
                canonical_artifact_changes(before, after),
                ["reports/not_found_retries.json"],
            )

    def test_preexisting_18_entry_report_remains_stable_for_test_isolation(self):
        with TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            report = root / "reports/not_found_retries.json"
            report.parent.mkdir()
            report.write_text(
                json.dumps({"entries": [{"state_key": str(index)} for index in range(18)]}),
                encoding="utf-8",
            )

            before = snapshot_canonical_artifacts(root)
            before_count = not_found_entry_count(root)
            after = snapshot_canonical_artifacts(root)

            self.assertEqual(before_count, 18)
            self.assertEqual(not_found_entry_count(root), 18)
            self.assertEqual(canonical_artifact_changes(before, after), [])

    def test_canonical_artifact_guard_reports_a_changed_retry_report(self):
        with TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            report = root / "reports/not_found_retries.json"
            report.parent.mkdir()
            report.write_text(
                json.dumps({"entries": [{"state_key": str(index)} for index in range(18)]}),
                encoding="utf-8",
            )
            before = snapshot_canonical_artifacts(root)
            report.write_text('{"entries": []}', encoding="utf-8")
            after = snapshot_canonical_artifacts(root)

            self.assertEqual(canonical_artifact_changes(before, after), ["reports/not_found_retries.json"])


if __name__ == "__main__":
    unittest.main()
