import unittest

from spotify_automation.domain import rejections


class RejectionDomainTests(unittest.TestCase):
    def test_normalize_creates_empty_registry_and_copies_valid_legacy_shape(self):
        self.assertEqual(rejections.normalize_rejected_tracks(None), rejections.empty_rejected_tracks())
        source = {"tracks": {"track-1": {"reason": "duplicate"}}}

        normalized = rejections.normalize_rejected_tracks(source)

        self.assertEqual(normalized["version"], rejections.REGISTRY_VERSION)
        self.assertEqual(normalized["tracks"]["track-1"]["track_id"], "track-1")
        normalized["tracks"]["track-1"]["reason"] = "updated copy"
        self.assertEqual(source["tracks"]["track-1"]["reason"], "duplicate")

    def test_normalize_rejects_invalid_registry_versions_shapes_and_entries(self):
        invalid_registries = (
            [],
            {"version": 2, "tracks": {}},
            {"tracks": []},
            {"tracks": {" ": {}}},
            {"tracks": {"track-1": None}},
        )
        for registry in invalid_registries:
            with self.subTest(registry=registry):
                with self.assertRaises(ValueError):
                    rejections.normalize_rejected_tracks(registry)

    def test_rejected_track_ids_reads_only_valid_explicit_ids(self):
        self.assertEqual(rejections.rejected_track_ids(None), set())
        self.assertEqual(rejections.rejected_track_ids({"tracks": []}), set())
        self.assertEqual(
            rejections.rejected_track_ids(
                {"tracks": {"track-1": {}, " ": {}, 2: {}, "track-2": None}}
            ),
            {"track-1", "track-2"},
        )

    def test_record_rejection_preserves_existing_values_when_update_is_blank(self):
        registry = rejections.record_rejection(
            None,
            "track-1",
            rejected_at="2026-09-01T10:00:00",
            source="manual",
            reason="already owned",
            title="A title",
            artists=["Artist"],
            album="Album",
        )
        updated = rejections.record_rejection(
            registry,
            "track-1",
            rejected_at="2026-09-02T10:00:00",
            source="",
            reason="",
            title="",
            artists=[],
            album="",
        )

        self.assertEqual(
            updated["tracks"]["track-1"],
            {
                "track_id": "track-1",
                "rejected_at": "2026-09-01T10:00:00",
                "source": "manual",
                "reason": "already owned",
                "title": "A title",
                "artists": ["Artist"],
                "album": "Album",
            },
        )
        self.assertEqual(registry["tracks"]["track-1"]["rejected_at"], "2026-09-01T10:00:00")

    def test_record_rejection_validates_required_fields_and_artist_shape(self):
        bad_inputs = (
            {"track_id": " ", "rejected_at": "now", "artists": []},
            {"track_id": "track-1", "rejected_at": " ", "artists": []},
            {"track_id": "track-1", "rejected_at": "now", "artists": "Artist"},
            {"track_id": "track-1", "rejected_at": "now", "artists": ["Artist", 3]},
        )
        for values in bad_inputs:
            with self.subTest(values=values):
                with self.assertRaises(ValueError):
                    rejections.record_rejection(None, **values)

    def test_remove_rejection_reports_whether_an_explicit_entry_existed(self):
        registry = rejections.record_rejection(None, "track-1", rejected_at="now")

        removed_registry, removed = rejections.remove_rejection(registry, "track-1")
        unchanged_registry, missing = rejections.remove_rejection(registry, "missing")

        self.assertTrue(removed)
        self.assertEqual(removed_registry["tracks"], {})
        self.assertFalse(missing)
        self.assertIn("track-1", unchanged_registry["tracks"])


if __name__ == "__main__":
    unittest.main()
