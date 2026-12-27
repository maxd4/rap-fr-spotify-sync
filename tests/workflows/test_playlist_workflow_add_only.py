import unittest
from pathlib import Path


class PlaylistWorkflowAddOnlyTests(unittest.TestCase):
    def test_production_passes_only_non_secret_inputs_to_reusable_workflow(self):
        workflow = Path(".github/workflows/playlist.yml").read_text(encoding="utf-8")

        with_start = workflow.index("    with:\n")
        secrets_start = workflow.index("    secrets:", with_start)
        with_block = workflow[with_start:secrets_start]

        self.assertNotRegex(with_block, r"\$\{\{\s*secrets\.")
        self.assertNotIn("playlist_id:", with_block)
        self.assertIn("workflow_mode: playlist", with_block)
        self.assertIn("backfill_start_date:", with_block)
        self.assertIn("backfill_end_date:", with_block)

    def test_playlist_workflow_runs_add_only(self):
        workflow = Path(".github/workflows/playlist.yml").read_text(encoding="utf-8")
        reusable = Path(".github/workflows/spotify-sync-reusable.yml").read_text(encoding="utf-8")

        self.assertIn("name: Production - Spotify Playlist", workflow)
        self.assertIn("uses: ./.github/workflows/spotify-sync-reusable.yml", workflow)
        self.assertIn("workflow_mode: playlist", workflow)
        self.assertIn('cron: "0 6 * * 1"', workflow)
        self.assertNotIn('cron: "0 6 * * 6"', workflow)
        self.assertIn("workflow_dispatch:", workflow)
        self.assertIn("secrets: inherit", workflow)
        self.assertIn("backfill_start_date:", workflow)
        self.assertIn("backfill_end_date:", workflow)
        self.assertIn("workflow_call:", reusable)
        self.assertIn("run sync", reusable)
        self.assertIn("py -3.11 main.py", reusable)
        self.assertIn("SPOTIFY_SKIP_CLEANUP: ${{ inputs.workflow_mode == 'playlist' && '1' || '' }}", reusable)
        self.assertIn("STRICT_SOURCE_FAILURE: ${{ inputs.workflow_mode == 'playlist' && 'true' || '' }}", reusable)
        self.assertIn("actions/checkout@v6", reusable)
        self.assertIn("actions/cache@v5", reusable)
        self.assertIn("py -3.11 scripts\\quality_gate.py", reusable)
        self.assertNotIn("py -3.11 -m pytest -q", reusable)
        self.assertIn("py -3.11 -m pip install --disable-pip-version-check --no-warn-script-location -r requirements-dev.txt", reusable)
        self.assertIn("SPOTIFY_NOT_FOUND_COOLDOWN_DAYS: \"6\"", reusable)
        self.assertIn("cache/spotify", reusable)
        self.assertNotIn('cron: "0 * * * *"', workflow)
        self.assertNotIn("runs-on: self-hosted", workflow)
        self.assertNotIn("jobs:\n  test:", workflow)
        self.assertNotIn("needs: test", workflow)
        self.assertNotIn("reconcile", workflow)
        self.assertNotIn("sync_recent_likes_and_cleanup.py", workflow)
        self.assertNotIn("reconcile_playlist_windows.py", workflow)
        self.assertNotIn("push:\n    branches:\n      - main", workflow)
        self.assertNotIn("py -3.11 main.py", workflow)
        self.assertNotIn("actions/cache@v5", workflow)
        self.assertNotIn("SPOTIFY_SKIP_CLEANUP", workflow)


if __name__ == "__main__":
    unittest.main()
