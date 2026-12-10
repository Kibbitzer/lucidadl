import unittest

from lucidadl import matching


class SplitQueryTests(unittest.TestCase):
    def test_with_separator(self):
        self.assertEqual(matching._split_query("Artist - Title"), ("Artist", "Title"))
        self.assertEqual(matching._split_query("A - T - X"), ("A", "T - X"))

    def test_no_separator(self):
        self.assertEqual(matching._split_query("Just Title"), ("", "Just Title"))
        self.assertEqual(matching._split_query("  spaced  "), ("", "spaced"))


class PrimaryArtistTests(unittest.TestCase):
    def test_ampersand_kept_whole(self):
        self.assertEqual(matching._primary_artist("Simon & Garfunkel"),
                         "Simon & Garfunkel")

    def test_splits_featured_and_credits(self):
        self.assertEqual(matching._primary_artist("A feat. B"), "A")
        self.assertEqual(matching._primary_artist("A ft. B"), "A")
        self.assertEqual(matching._primary_artist("A, B"), "A")
        self.assertEqual(matching._primary_artist("A with B"), "A")


class VariantTests(unittest.TestCase):
    def test_remix_karaoke_rejected_unless_asked(self):
        self.assertTrue(matching._has_unrequested_variant(
            "A - Song", {"title": "Song Remix"}))
        self.assertFalse(matching._has_unrequested_variant(
            "A - Song Remix", {"title": "Song Remix"}))
        self.assertTrue(matching._has_unrequested_variant(
            "A - Song", {"title": "Song Karaoke"}))
        self.assertFalse(matching._has_unrequested_variant(
            "A - Song Karaoke", {"title": "Song Karaoke"}))

    def test_sped_up_phrase_rejected_unless_asked(self):
        self.assertTrue(matching._has_unrequested_variant(
            "A - Song", {"title": "Song Sped Up"}))
        self.assertFalse(matching._has_unrequested_variant(
            "A - Song sped up", {"title": "Song Sped Up"}))


class ScoreTests(unittest.TestCase):
    def test_correct_artist_ranks_above_wrong(self):
        query = "Artist - Song"
        good = {"title": "Song", "artist": "Artist"}
        wrong = {"title": "Song", "artist": "Wrong"}
        self.assertGreater(matching.score(query, good), matching.score(query, wrong))

    def test_bad_token_penalized(self):
        query = "Artist - Song"
        clean = {"title": "Song", "artist": "Artist"}
        remix = {"title": "Song Remix", "artist": "Artist"}
        self.assertGreater(matching.score(query, clean), matching.score(query, remix))


class ArtistMatchesTests(unittest.TestCase):
    def test_primary_artist_match(self):
        self.assertTrue(matching.artist_matches(
            "Artist - Song", {"artist": "Artist"}))

    def test_secondary_only_credit_rejected(self):
        self.assertFalse(matching.artist_matches(
            "Artist - Song", {"artist": "Someone feat. Artist"}))

    def test_no_artist_in_query_is_true(self):
        self.assertTrue(matching.artist_matches("Song", {"artist": "Wrong"}))

    def test_context_fallback_when_no_artist_field(self):
        self.assertTrue(matching.artist_matches(
            "Artist - Song", {"context": "Artist live"}))
        self.assertFalse(matching.artist_matches(
            "Artist - Song", {"context": "Someone else"}))


class PickBestTests(unittest.TestCase):
    def test_empty_returns_none(self):
        self.assertIsNone(matching.pick_best("A - B", []))

    def test_returns_best_url(self):
        items = [{"title": "Song", "artist": "Wrong", "url": "w"},
                 {"title": "Song", "artist": "Artist", "url": "best"}]
        self.assertEqual(matching.pick_best("Artist - Song", items), "best")

    def test_require_artist_rejects_wrong(self):
        items = [{"title": "Song", "artist": "Wrong", "url": "w"}]
        self.assertIsNone(matching.pick_best(
            "Artist - Song", items, require_artist=True))

    def test_min_score_rejects_weak(self):
        items = [{"title": "X", "artist": "Y", "url": "u"}]
        self.assertIsNone(matching.pick_best("Song", items, min_score=10.0))

    def test_min_margin_rejects_tie(self):
        items = [{"title": "Song", "artist": "Artist", "url": "a"},
                 {"title": "Song", "artist": "Artist", "url": "b"}]
        self.assertIsNone(matching.pick_best(
            "Artist - Song", items, min_margin=0.1))

    def test_automatic_rejects_variant(self):
        items = [{"title": "Song Remix", "artist": "Artist", "url": "r"}]
        self.assertIsNone(matching.pick_best(
            "Artist - Song", items, min_score=1.0))


if __name__ == "__main__":
    unittest.main()
