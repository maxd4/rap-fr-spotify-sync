import os
import subprocess
import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from scripts.stage_canonical_state import (
    validate_not_found_report_files,
    validate_not_found_report_membership,
)


# STAGEABILITY: files already produced by a run are accepted only through the
# explicit canonical allowlist.
STAGEABLE_CANONICAL_ARTIFACTS = (
    "state/processed_albums.json",
    "state/processed_tracks.json",
    "state/listening_history.json",
    "state/listening_history_progress.json",
    "state/rejected_tracks.json",
    "reports/run_report.txt",
    "reports/run_summary.json",
    "reports/not_found_retries.json",
)

# REPOSITORY_COMPLETENESS: these are the non-namespaced runtime artifacts that
# must be present in a real checkout of the current repository.
REQUIRED_RUNTIME_ARTIFACTS = (
    "state/processed_albums.json",
    "state/processed_tracks.json",
    "state/listening_history.json",
    "state/listening_history_progress.json",
    "state/rejected_tracks.json",
    "reports/run_report.txt",
    "reports/run_summary.json",
    "reports/not_found_retries.json",
)

PUBLIC_RUNTIME_ARTIFACT_PREFIXES = ("state/", "reports/", "cache/")
PUBLIC_RUNTIME_ARTIFACTS = (".env", "PRIVATE.txt")


class StageabilityTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Path(".artifacts").mkdir(exist_ok=True)

    def _write_stageable_gitignore(self, repo):
        (repo / ".gitignore").write_text(
            "state/*\n"
            "!state/processed_albums*.json\n"
            "!state/processed_tracks*.json\n"
            "!state/listening_history*.json\n"
            "!state/history_library_liked*.json\n"
            "!state/rejected_tracks.json\n"
            "reports/*\n"
            "!reports/*.txt\n"
            "!reports/*.json\n",
            encoding="utf-8",
        )

    def _run_stager(self, repo, *, namespace=None):
        environment = os.environ.copy()
        if namespace is None:
            environment.pop("HISTORY_NAMESPACE", None)
        else:
            environment["HISTORY_NAMESPACE"] = namespace
        return subprocess.run(
            [sys.executable, str(Path("scripts/stage_canonical_state.py").resolve())],
            cwd=repo,
            env=environment,
            capture_output=True,
            text=True,
            check=False,
        )

    def _run_strict_stager(self, repo):
        environment = os.environ.copy()
        environment.pop("HISTORY_NAMESPACE", None)
        return subprocess.run(
            [
                sys.executable,
                str(Path("scripts/stage_canonical_state.py").resolve()),
                "--require-runtime",
            ],
            cwd=repo,
            env=environment,
            capture_output=True,
            text=True,
            check=False,
        )

    def _initialize_repo(self, repo):
        subprocess.run(["git", "init", "-q"], cwd=repo, check=True)
        subprocess.run(["git", "config", "user.email", "test@example.invalid"], cwd=repo, check=True)
        subprocess.run(["git", "config", "user.name", "Stageability Test"], cwd=repo, check=True)

    def test_allowlist_does_not_unignore_arbitrary_state_or_report_files(self):
        for relative_path in ("state/unlisted.json", "reports/unlisted.txt"):
            result = subprocess.run(
                ["git", "check-ignore", "--no-index", "--", relative_path],
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(result.returncode, 0, relative_path)

    def test_allowlisted_existing_artifacts_are_stageable(self):
        with TemporaryDirectory(dir=Path(".artifacts")) as temp_dir:
            repo = Path(temp_dir)
            self._initialize_repo(repo)
            for relative_path in STAGEABLE_CANONICAL_ARTIFACTS:
                path = repo / relative_path
                path.parent.mkdir(parents=True, exist_ok=True)
                content = '{"entries": []}\n' if relative_path == "reports/not_found_retries.json" else "{}\n"
                path.write_text(content, encoding="utf-8")

            (repo / ".gitignore").write_text("state/*\nreports/\n", encoding="utf-8")
            old_contract = self._run_stager(repo)
            self.assertNotEqual(old_contract.returncode, 0)
            self.assertEqual(
                subprocess.run(
                    ["git", "diff", "--cached", "--name-only"],
                    cwd=repo,
                    capture_output=True,
                    text=True,
                    check=True,
                ).stdout.strip(),
                "",
            )

            self._write_stageable_gitignore(repo)
            current_contract = self._run_stager(repo)
            self.assertEqual(current_contract.returncode, 0, current_contract.stderr)
            staged = set(
                subprocess.run(
                    ["git", "diff", "--cached", "--name-only"],
                    cwd=repo,
                    capture_output=True,
                    text=True,
                    check=True,
                ).stdout.splitlines()
            )
            self.assertEqual(staged, set(STAGEABLE_CANONICAL_ARTIFACTS))

    def test_strict_runtime_staging_rejects_a_missing_output(self):
        with TemporaryDirectory(dir=Path(".artifacts")) as temp_dir:
            repo = Path(temp_dir)
            self._initialize_repo(repo)
            for relative_path in REQUIRED_RUNTIME_ARTIFACTS[:-1]:
                path = repo / relative_path
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text("{}\n", encoding="utf-8")
            (repo / ".gitignore").write_text(
                Path(".gitignore").read_text(encoding="utf-8"),
                encoding="utf-8",
            )

            result = self._run_strict_stager(repo)

            self.assertNotEqual(result.returncode, 0)
            self.assertIn(REQUIRED_RUNTIME_ARTIFACTS[-1], result.stderr)
            self.assertEqual(
                subprocess.run(
                    ["git", "diff", "--cached", "--name-only"],
                    cwd=repo,
                    capture_output=True,
                    text=True,
                    check=True,
                ).stdout.strip(),
                "",
            )

    def test_supported_namespace_variants_are_staged_by_exact_names(self):
        namespace = "playlist/demo"
        expected = {
            "state/processed_albums__playlist_demo.json",
            "state/processed_tracks__playlist_demo.json",
            "state/history_library_liked__playlist_demo.json",
            "reports/run_report__playlist_demo.txt",
            "reports/run_summary__playlist_demo.json",
            "reports/not_found_retries__playlist_demo.json",
        }
        with TemporaryDirectory(dir=Path(".artifacts")) as temp_dir:
            repo = Path(temp_dir)
            self._initialize_repo(repo)
            self._write_stageable_gitignore(repo)
            for relative_path in expected:
                path = repo / relative_path
                path.parent.mkdir(parents=True, exist_ok=True)
                if relative_path == "state/processed_albums__playlist_demo.json":
                    content = '{"artist|album": {"skipped_reason": "not_found"}}\n'
                elif relative_path == "reports/not_found_retries__playlist_demo.json":
                    content = '{"entries": [{"state_key": "artist|album"}]}\n'
                else:
                    content = "{}\n"
                path.write_text(content, encoding="utf-8")

            result = self._run_stager(repo, namespace=namespace)
            self.assertEqual(result.returncode, 0, result.stderr)
            staged = set(
                subprocess.run(
                    ["git", "diff", "--cached", "--name-only"],
                    cwd=repo,
                    capture_output=True,
                    text=True,
                    check=True,
                ).stdout.splitlines()
            )
            self.assertEqual(staged, expected)

    def test_strict_runtime_staging_rejects_inconsistent_report_without_staging(self):
        with TemporaryDirectory(dir=Path(".artifacts")) as temp_dir:
            repo = Path(temp_dir)
            self._initialize_repo(repo)
            for relative_path in REQUIRED_RUNTIME_ARTIFACTS:
                path = repo / relative_path
                path.parent.mkdir(parents=True, exist_ok=True)
                if relative_path == "state/processed_albums.json":
                    content = '{"artist|album": {"skipped_reason": "not_found"}}\n'
                elif relative_path == "reports/not_found_retries.json":
                    content = '{"entries": []}\n'
                else:
                    content = "{}\n"
                path.write_text(content, encoding="utf-8")
            (repo / ".gitignore").write_text(
                Path(".gitignore").read_text(encoding="utf-8"),
                encoding="utf-8",
            )

            result = self._run_strict_stager(repo)

            self.assertNotEqual(result.returncode, 0)
            self.assertIn("NOT_FOUND_REPORT_INCONSISTENT", result.stderr)
            self.assertIn("artist|album", result.stderr)
            self.assertEqual(
                subprocess.run(
                    ["git", "diff", "--cached", "--name-only"],
                    cwd=repo,
                    capture_output=True,
                    text=True,
                    check=True,
                ).stdout.strip(),
                "",
            )


class RepositoryCompletenessTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Path(".artifacts").mkdir(exist_ok=True)

    def test_real_public_repository_has_no_private_runtime_artifacts(self):
        repo = Path(__file__).resolve().parents[2]
        tracked = set(
            subprocess.run(
                ["git", "ls-tree", "-r", "--name-only", "HEAD"],
                cwd=repo,
                capture_output=True,
                text=True,
                check=True,
            ).stdout.splitlines()
        )
        self.assertTrue((repo / "scripts/stage_canonical_state.py").is_file())
        self.assertIn("scripts/stage_canonical_state.py", tracked)
        self.assertFalse(
            any(
                path.startswith(PUBLIC_RUNTIME_ARTIFACT_PREFIXES)
                or path in PUBLIC_RUNTIME_ARTIFACTS
                for path in tracked
            ),
            sorted(tracked),
        )

        artifacts_root = repo / ".artifacts"
        artifacts_root.mkdir(exist_ok=True)
        with TemporaryDirectory(dir=artifacts_root) as temp_dir:
            fresh_checkout = Path(temp_dir) / "fresh-checkout"
            subprocess.run(
                ["git", "clone", "-q", "--no-local", str(repo), str(fresh_checkout)],
                check=True,
            )
            self.assertFalse(
                any(
                    (fresh_checkout / path).exists()
                    for path in (*PUBLIC_RUNTIME_ARTIFACT_PREFIXES, *PUBLIC_RUNTIME_ARTIFACTS)
                )
            )


class NotFoundReportValidationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Path(".artifacts").mkdir(exist_ok=True)

    def test_zero_not_found_and_empty_report_pass(self):
        self.assertEqual(
            validate_not_found_report_membership({}, {"entries": []}),
            [],
        )

    def test_same_membership_passes_regardless_of_order(self):
        state = {
            "artist-a|album-a": {"skipped_reason": "not_found"},
            "artist-b|album-b": {"skipped_reason": "not_found"},
            "artist-c|album-c": {"skipped_reason": "not_found"},
        }
        report = {
            "entries": [
                {"state_key": "artist-c|album-c"},
                {"state_key": "artist-a|album-a"},
                {"state_key": "artist-b|album-b"},
            ]
        }
        self.assertEqual(validate_not_found_report_membership(state, report), [])

    def test_missing_unexpected_and_duplicate_membership_fails(self):
        state = {
            "artist-a|album-a": {"skipped_reason": "not_found"},
            "artist-b|album-b": {"skipped_reason": "not_found"},
        }
        diagnostics = validate_not_found_report_membership(
            state,
            {
                "entries": [
                    {"state_key": "artist-a|album-a"},
                    {"state_key": "artist-a|album-a"},
                    {"state_key": "unexpected|album"},
                ]
            },
        )
        self.assertIn("NOT_FOUND_REPORT_INCONSISTENT", diagnostics)
        self.assertIn("missing_from_report=['artist-b|album-b']", diagnostics)
        self.assertIn("unexpected_in_report=['unexpected|album']", diagnostics)
        self.assertIn("duplicate_state_keys=['artist-a|album-a']", diagnostics)

    def test_invalid_json_and_shapes_fail(self):
        with TemporaryDirectory(dir=Path(".artifacts")) as temp_dir:
            root = Path(temp_dir)
            state_file = root / "processed_albums.json"
            report_file = root / "not_found_retries.json"
            state_file.write_text("{invalid", encoding="utf-8")
            report_file.write_text('{"entries": []}', encoding="utf-8")
            self.assertTrue(validate_not_found_report_files(state_file, report_file))

            state_file.write_text("[]", encoding="utf-8")
            report_file.write_text("{invalid", encoding="utf-8")
            diagnostics = validate_not_found_report_files(state_file, report_file)
            self.assertIn("invalid_not_found_retries_json", " ".join(diagnostics))

            state_file.write_text("[]", encoding="utf-8")
            report_file.write_text('{"entries": [{"state_key": "  "}]}', encoding="utf-8")
            diagnostics = validate_not_found_report_files(state_file, report_file)
            self.assertIn("processed_albums_not_object", diagnostics)
            self.assertIn("invalid_state_key_entries=[0]", diagnostics)

            state_file.write_text("{}", encoding="utf-8")
            report_file.write_text('{"entries": {}}', encoding="utf-8")
            diagnostics = validate_not_found_report_files(state_file, report_file)
            self.assertIn("not_found_retries_entries_not_list", diagnostics)


if __name__ == "__main__":
    unittest.main()
