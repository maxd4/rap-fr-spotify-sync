import unittest
from pathlib import Path


class PlaylistHistoryWorkflowTests(unittest.TestCase):
    def test_playlist_history_workflow_has_scheduled_background_and_manual_compatibility(self):
        workflow = Path(".github/workflows/playlist-history.yml").read_text(encoding="utf-8")
        reusable = Path(".github/workflows/spotify-sync-reusable.yml").read_text(encoding="utf-8")

        self.assertIn("name: Operations - Playlist History", workflow)
        self.assertIn("schedule:", workflow)
        self.assertIn('cron: "0 6 * * *"', workflow)
        self.assertIn("workflow_dispatch:", workflow)
        self.assertIn(
            "workflow_mode: ${{ github.event_name == 'workflow_dispatch' && github.event.inputs.audit == 'true' && 'audit' || github.event_name == 'schedule' && 'background_history' || (github.event.inputs.background_catchup == 'true' && 'background_history' || 'history') }}",
            workflow,
        )
        self.assertIn(
            "playlist_id: ${{ github.event_name == 'workflow_dispatch' && github.event.inputs.playlist_id || '' }}",
            workflow,
        )
        self.assertIn(
            "history_namespace: ${{ github.event_name == 'workflow_dispatch' && (github.event.inputs.history_namespace || github.event.inputs.playlist_id) || '' }}",
            workflow,
        )
        self.assertIn("background_catchup:", workflow)
        self.assertIn("audit:", workflow)
        self.assertIn("audit_live_run_id:", workflow)
        self.assertIn("force_background:", workflow)
        self.assertIn("playlist_id:", workflow)
        self.assertIn("history_namespace:", workflow)
        self.assertIn("uses: ./.github/workflows/spotify-sync-reusable.yml", workflow)
        self.assertIn("secrets: inherit", workflow)
        self.assertIn("manual", workflow.lower())
        self.assertIn("workflow_call:", reusable)
        self.assertIn("resolve execution target", reusable)
        self.assertIn("history_scheduler.py --select", reusable)
        self.assertIn("history_scheduler.py --advance", reusable)
        self.assertIn("background_history", reusable)
        self.assertIn("py -3.11 history_catchup.py", reusable)
        self.assertIn("py -3.11 history_liked_songs.py", reusable)
        self.assertIn("py -3.11 history_playlist_snapshot.py", reusable)
        self.assertIn("py -3.11 scripts\\quality_gate.py", reusable)
        self.assertNotIn("py -3.11 -m pytest -q", reusable)
        self.assertIn("py -3.11 -m pip install --disable-pip-version-check --no-warn-script-location -r requirements-dev.txt", reusable)
        self.assertIn("validate required secrets", reusable)
        self.assertIn("SPOTIFY_SKIP_CLEANUP: ${{ inputs.workflow_mode == 'playlist' && '1' || '' }}", reusable)
        self.assertNotIn("runs-on: windows-2025-vs2026", workflow)
        self.assertNotIn("history_scheduler.py --select", workflow)
        self.assertNotIn("py -3.11 history_playlist_snapshot.py", workflow)
        self.assertNotIn("SPOTIFY_SKIP_CLEANUP", workflow)
        self.assertNotIn(".\\.venv\\Scripts\\python.exe", workflow)


if __name__ == "__main__":
    unittest.main()
