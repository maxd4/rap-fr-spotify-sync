import unittest
from pathlib import Path


class SpotifySyncReusableWorkflowTests(unittest.TestCase):
    def test_runner_routing_keeps_history_on_shared_windows_runner(self):
        workflow = Path(".github/workflows/spotify-sync-reusable.yml").read_text(encoding="utf-8")

        self.assertIn(
            "runs-on: ${{ inputs.workflow_mode == 'playlist' && 'spotify' || inputs.workflow_mode == 'audit' && 'spotify' || 'windows-2025-vs2026' }}",
            workflow,
        )
        expected_runners = {
            "playlist": "spotify",
            "audit": "spotify",
            "history": "windows-2025-vs2026",
            "background_history": "windows-2025-vs2026",
        }
        for workflow_mode, expected_runner in expected_runners.items():
            selected_runner = (
                "spotify"
                if workflow_mode in {"playlist", "audit"}
                else "windows-2025-vs2026"
            )
            self.assertEqual(selected_runner, expected_runner, workflow_mode)

    def test_playlist_and_manual_history_have_distinct_target_contracts(self):
        workflow = Path(".github/workflows/spotify-sync-reusable.yml").read_text(encoding="utf-8")

        self.assertIn('$playlistId = "${{ inputs.playlist_id }}"', workflow)
        self.assertIn('$productionPlaylistId = $env:SPOTIFY_PLAYLIST_ID', workflow)
        self.assertIn('$playlistId = $productionPlaylistId', workflow)
        self.assertIn('$workflowMode = "${{ inputs.workflow_mode }}"', workflow)
        self.assertIn('if ($workflowMode -eq "background_history")', workflow)
        self.assertIn('history_mode=background_history', workflow)
        self.assertIn('py -3.11 history_catchup.py --force', workflow)
        self.assertIn("SPOTIFY_PLAYLIST_ID: ${{ secrets.SPOTIFY_PLAYLIST_ID }}", workflow)
        self.assertIn(
            "SPOTIFY_PLAYLIST_ID: ${{ steps.resolve_target.outputs.playlist_id }}",
            workflow,
        )

    def test_playlist_secret_is_required_only_for_playlist_mode_before_sync(self):
        workflow = Path(".github/workflows/spotify-sync-reusable.yml").read_text(encoding="utf-8")

        validation_start = workflow.index("- name: validate required secrets")
        validation_end = workflow.index("- name: restore cache", validation_start)
        validation_block = workflow[validation_start:validation_end]
        sync_start = workflow.index("- name: run sync")

        self.assertIn("WORKFLOW_MODE: ${{ inputs.workflow_mode }}", validation_block)
        self.assertIn("SPOTIFY_PLAYLIST_ID: ${{ secrets.SPOTIFY_PLAYLIST_ID }}", validation_block)
        self.assertIn(
            'if "%WORKFLOW_MODE%"=="playlist" if "%SPOTIFY_PLAYLIST_ID%"=="" set MISSING=%MISSING% SPOTIFY_PLAYLIST_ID',
            validation_block,
        )
        self.assertIn(
            'if "%WORKFLOW_MODE%"=="background_history" if "%SPOTIFY_PLAYLIST_ID%"=="" set MISSING=%MISSING% SPOTIFY_PLAYLIST_ID',
            validation_block,
        )
        self.assertLess(validation_start, sync_start)

    def test_reusable_workflow_contains_shared_job_logic(self):
        workflow = Path(".github/workflows/spotify-sync-reusable.yml").read_text(encoding="utf-8")

        self.assertIn("name: Internal - Spotify Sync Reusable", workflow)
        self.assertIn("workflow_call:", workflow)
        self.assertIn("permissions:\n  contents: write", workflow)
        self.assertIn("ensure git tools in path", workflow)
        self.assertIn("actions/checkout@v7", workflow)
        self.assertIn("actions/cache@v6", workflow)
        self.assertIn("check python", workflow)
        self.assertIn("resolve execution target", workflow)
        self.assertIn("validate required secrets", workflow)
        self.assertIn("restore cache", workflow)
        self.assertIn("install dependencies", workflow)
        self.assertIn("QUALITY GATE", workflow)
        self.assertIn("py -3.11 scripts\\quality_gate.py", workflow)
        self.assertNotIn("name: run tests", workflow)
        self.assertNotIn("py -3.11 -m pytest -q", workflow)
        self.assertIn("configure backfill window", workflow)
        self.assertIn("run sync", workflow)
        self.assertIn("advance scheduler", workflow)
        self.assertIn("commit state", workflow)
        self.assertIn("scripts\\stage_canonical_state.py", workflow)
        self.assertIn("scripts\\stage_canonical_state.py --require-runtime", workflow)
        self.assertNotIn("state\\*.json", workflow)
        self.assertNotIn("reports\\*.txt", workflow)
        self.assertNotIn("reports\\*.json", workflow)
        self.assertIn("spotify-auto-${{ runner.os }}-", workflow)
        self.assertIn("SPOTIFY_NOT_FOUND_COOLDOWN_DAYS: \"6\"", workflow)
        self.assertIn("group: rap-playlist-canonical-${{ github.ref }}", workflow)
        self.assertIn("cancel-in-progress: false", workflow)
        self.assertIn("inputs.workflow_mode != 'background_history'", workflow)
        self.assertIn("FORCE_BACKGROUND: ${{ inputs.force_background }}", workflow)
        self.assertIn("AUDIT_LIVE_RUN_ID: ${{ inputs.audit_live_run_id }}", workflow)
        self.assertIn("scripts\\audit_spotify_readonly.py", workflow)
        self.assertIn("actions/upload-artifact@v7", workflow)
        self.assertIn("inputs.workflow_mode == 'audit'", workflow)
        audit_upload_start = workflow.index("- name: upload read-only audit artifact")
        audit_upload_end = workflow.index("- name: advance scheduler", audit_upload_start)
        self.assertNotIn("stage_canonical_state.py", workflow[audit_upload_start:audit_upload_end])
        self.assertIn("SPOTIFY_SKIP_CLEANUP: ${{ inputs.workflow_mode == 'playlist' && '1' || '' }}", workflow)
        self.assertIn("STRICT_SOURCE_FAILURE: ${{ inputs.workflow_mode == 'playlist' && 'true' || '' }}", workflow)
        self.assertIn("-r requirements-dev.txt", workflow)

    def test_quality_gate_precedes_live_sync_and_history(self):
        workflow = Path(".github/workflows/spotify-sync-reusable.yml").read_text(encoding="utf-8")

        gate_start = workflow.index("- name: QUALITY GATE")
        gate_command = workflow.index("run: py -3.11 scripts\\quality_gate.py", gate_start)
        sync_start = workflow.index("- name: run sync")
        self.assertLess(gate_command, sync_start)

        sync_block = workflow[sync_start : workflow.index("- name: advance scheduler", sync_start)]
        self.assertIn("steps.quality_gate.outcome == 'success'", sync_block)
        self.assertLess(gate_start, workflow.index("py -3.11 history_liked_songs.py"))
        self.assertLess(gate_start, workflow.index("py -3.11 history_playlist_snapshot.py"))
        self.assertLess(gate_start, workflow.index("py -3.11 history_catchup.py"))

    def test_state_commits_require_successful_live_run(self):
        workflow = Path(".github/workflows/spotify-sync-reusable.yml").read_text(encoding="utf-8")
        first_commit = workflow.index("- name: commit state")
        second_commit = workflow.index("- name: commit state", first_commit + 1)
        playlist_commit_block = workflow[first_commit:second_commit]
        history_commit_block = workflow[second_commit:]

        self.assertIn("if: success() && steps.quality_gate.outcome == 'success' && inputs.workflow_mode == 'playlist'", playlist_commit_block)
        self.assertNotIn("always()", playlist_commit_block)
        self.assertIn("if: success() && steps.quality_gate.outcome == 'success' && inputs.workflow_mode == 'history'", history_commit_block)

        background_start = workflow.index("- name: commit background history state")
        background_commit_block = workflow[background_start:]
        self.assertIn("inputs.workflow_mode == 'background_history'", background_commit_block)
        self.assertIn("git add -- state/listening_history.json state/listening_history_progress.json", background_commit_block)
        self.assertNotIn("stage_canonical_state.py", background_commit_block)


if __name__ == "__main__":
    unittest.main()
