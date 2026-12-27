import unittest
from pathlib import Path


class QualityWorkflowTests(unittest.TestCase):
    def test_quality_workflow_is_read_only_and_uses_single_gate(self):
        workflow = Path(".github/workflows/quality.yml").read_text(encoding="utf-8")
        self.assertIn("name: CI - Quality", workflow)
        self.assertIn("push:", workflow)
        self.assertIn("- main", workflow)
        self.assertIn("pull_request:", workflow)
        self.assertIn("workflow_dispatch:", workflow)
        self.assertIn("permissions:\n  contents: read", workflow)
        self.assertIn("actions/checkout@v7", workflow)
        self.assertIn("actions/setup-python@v7", workflow)
        self.assertIn('python-version: "3.11"', workflow)
        self.assertIn("-r requirements-dev.txt", workflow)
        self.assertIn("python scripts/quality_gate.py", workflow)
        self.assertIn("cancel-in-progress: true", workflow)
        self.assertNotIn("SPOTIFY_CLIENT_SECRET", workflow)
        self.assertNotIn("GITHUB_TOKEN", workflow)
        self.assertNotIn("spotify", workflow.lower())
        self.assertNotIn("uses: ./.github/workflows/spotify-sync-reusable.yml", workflow)

    def test_repository_keeps_exactly_the_four_authoritative_workflows(self):
        workflow_files = sorted(
            path.name
            for path in Path(".github/workflows").iterdir()
            if path.is_file() and path.suffix in {".yml", ".yaml"}
        )
        self.assertEqual(
            workflow_files,
            [
                "playlist-history.yml",
                "playlist.yml",
                "quality.yml",
                "spotify-sync-reusable.yml",
            ],
        )
        for forbidden in ("ci.yml", "cd.yml", "deploy.yml"):
            self.assertNotIn(forbidden, workflow_files)


if __name__ == "__main__":
    unittest.main()
