import json
import os
import shutil
import tempfile
import unittest
from unittest import mock

from lucidadl import paths, ytmusic


_MIX_PREFIX = "RDTMAK5uy_"


def _item(video_id, query=None):
    return {"video_id": video_id, "query": query or f"A - Song {video_id}"}


class TextHelpersTests(unittest.TestCase):
    def test_text_normalizes_nbsp_and_whitespace(self):
        self.assertEqual(ytmusic._text("  a\xa0 b   c  "), "a b c")
        self.assertEqual(ytmusic._text(None), "")
        self.assertEqual(ytmusic._text(0), "")

    def test_join_artists_variants(self):
        self.assertEqual(ytmusic._join_artists("  A \xa0 B "), "A B")
        self.assertEqual(ytmusic._join_artists([{"name": "A"}, {"name": "B"}]), "A, B")
        self.assertEqual(ytmusic._join_artists(["A", "B", ""]), "A, B")
        self.assertEqual(ytmusic._join_artists([]), "")
        self.assertEqual(ytmusic._join_artists(None), "")

    def test_album_name_variants(self):
        self.assertEqual(ytmusic._album_name({"album": {"name": "N"}}), "N")
        self.assertEqual(ytmusic._album_name({"album": {"title": "T"}}), "T")
        self.assertEqual(ytmusic._album_name({"album": {"name": "N", "title": "T"}}), "N")
        self.assertEqual(ytmusic._album_name({"album": "S"}), "S")
        self.assertEqual(ytmusic._album_name({}), "")

    def test_year_precedence_and_extraction(self):
        self.assertEqual(ytmusic._year({"year": "1999"}), "1999")
        self.assertEqual(ytmusic._year({"year": "1999", "releaseYear": "2001"}), "1999")
        self.assertEqual(ytmusic._year({"releaseYear": "2001"}), "2001")
        self.assertEqual(ytmusic._year({"release_year": "Published 2020-01"}), "2020")
        self.assertEqual(ytmusic._year({"album": {"year": "2010"}}), "2010")
        self.assertEqual(ytmusic._year({"album": {"releaseYear": "2012"}}), "2012")
        self.assertEqual(ytmusic._year({}), "")


class TrackItemTests(unittest.TestCase):
    def test_rejects_non_dict_or_missing_title(self):
        self.assertIsNone(ytmusic.track_item("nope"))
        self.assertIsNone(ytmusic.track_item(None))
        self.assertIsNone(ytmusic.track_item({}))
        self.assertIsNone(ytmusic.track_item({"title": ""}))

    def test_index_fallback_and_snake_case_video_id(self):
        item = ytmusic.track_item({"title": "Song", "video_id": "zz"}, index=5)
        self.assertEqual(item["track_no"], "5")
        self.assertEqual(item["video_id"], "zz")
        self.assertEqual(item["query"], "Song")
        self.assertEqual(item["artist"], "")
        self.assertEqual(item["song_name"], "Song")
        self.assertEqual(item["featured_artist"], "")

    def test_artists_join_and_query_shape(self):
        item = ytmusic.track_item({"title": "Song", "artists": [{"name": "A"}, "B"]})
        self.assertEqual(item["artist"], "A, B")
        self.assertEqual(item["query"], "A, B - Song")

    def test_items_offset_start_and_skips_none(self):
        items = ytmusic._items([{"title": "A"}, None, {"title": "B"}], start=10)
        self.assertEqual([i["track_no"] for i in items], ["10", "12"])
        self.assertEqual(len(items), 2)


class PlaylistIdTests(unittest.TestCase):
    def test_url_id_whitespace_and_empty(self):
        self.assertEqual(
            ytmusic.playlist_id("https://music.youtube.com/playlist?list=PL123"), "PL123")
        self.assertEqual(ytmusic.playlist_id("  PL123  "), "PL123")
        self.assertEqual(ytmusic.playlist_id(""), "")
        self.assertEqual(ytmusic.playlist_id("   "), "")
        self.assertEqual(
            ytmusic.playlist_id("https://music.youtube.com/playlist?foo=bar"), "")


class DiscoveryModeTests(unittest.TestCase):
    def test_default_and_valid_case_insensitive(self):
        with mock.patch.object(paths, "load_config", return_value={}):
            self.assertEqual(ytmusic.discovery_mode(), "both")
        for value, expected in (("home", "home"), ("GENERATED", "generated"),
                                ("Both", "both")):
            with self.subTest(value=value), \
                    mock.patch.object(paths, "load_config",
                                      return_value={"ytmusic_discovery": value}):
                self.assertEqual(ytmusic.discovery_mode(), expected)

    def test_invalid_falls_back_to_both(self):
        for value in ("nope", "radio", 5):
            with self.subTest(value=value), \
                    mock.patch.object(paths, "load_config",
                                      return_value={"ytmusic_discovery": value}):
                self.assertEqual(ytmusic.discovery_mode(), "both")


class DedupeTests(unittest.TestCase):
    def test_by_video_id_then_query_and_skips_empty_key(self):
        items = [
            {"video_id": "1", "query": "A - One"},
            {"video_id": "1", "query": "A - One Again"},
            {"video_id": "", "query": "B - Two"},
            {"video_id": "", "query": "b - two"},
            {"video_id": "", "query": ""},
        ]
        out = ytmusic._dedupe(items)
        self.assertEqual([i["query"] for i in out], ["A - One", "B - Two"])

    def test_keeps_first_item_and_its_source(self):
        items = [
            {"video_id": "1", "query": "A - One", "source": "Daily Mix"},
            {"video_id": "1", "query": "A - One Again", "source": "Discover Mix"},
        ]
        out = ytmusic._dedupe(items)
        self.assertEqual([i["source"] for i in out], ["Daily Mix"])


class PeriodMatchesTests(unittest.TestCase):
    def test_daily_and_weekly(self):
        self.assertTrue(ytmusic._period_matches("Daily Mix 1", "daily"))
        self.assertFalse(ytmusic._period_matches("Daily Mix 1", "weekly"))
        self.assertTrue(ytmusic._period_matches("Weekly Mix", "weekly"))
        self.assertFalse(ytmusic._period_matches("Weekly Mix", "daily"))

    def test_personalized_discover_titles(self):
        for title in ("Discover Mix", "Supermix", "Super Mix", "Discovery Mix"):
            with self.subTest(title=title):
                self.assertTrue(ytmusic._period_matches(title, "daily"))
                self.assertTrue(ytmusic._period_matches(title, "weekly"))
        self.assertTrue(ytmusic._period_matches("Daily Discover", "daily"))
        self.assertFalse(ytmusic._period_matches("Daily Discover", "weekly"))
        self.assertTrue(ytmusic._period_matches("Weekly Discover", "weekly"))
        self.assertFalse(ytmusic._period_matches("Weekly Discover", "daily"))

    def test_generic_shelves_rejected(self):
        for title in ("Discover", "Charts", "Moods", "New releases",
                      "New Release", "New Music", "Random", "Discover Radio"):
            with self.subTest(title=title):
                self.assertFalse(ytmusic._period_matches(title, "daily"))
                self.assertFalse(ytmusic._period_matches(title, "weekly"))

    def test_pt_br_personalized_titles(self):
        self.assertTrue(ytmusic._period_matches("Mix diário 1", "daily"))
        self.assertFalse(ytmusic._period_matches("Mix diário 1", "weekly"))
        self.assertTrue(ytmusic._period_matches("Descobertas da semana", "weekly"))
        self.assertFalse(ytmusic._period_matches("Descobertas da semana", "daily"))
        for title in ("Supermix", "Mix semanal 2", "Descobrir de hoje"):
            with self.subTest(title=title):
                self.assertTrue(ytmusic._period_matches(
                    title, "weekly" if "semanal" in title else "daily"))

    def test_pt_br_generic_shelves_rejected(self):
        for title in ("Paradas", "Humor", "Lançamentos", "Lancamentos",
                      "Novidades", "Descobrir", "Descobertas"):
            with self.subTest(title=title):
                self.assertFalse(ytmusic._period_matches(title, "daily"))
                self.assertFalse(ytmusic._period_matches(title, "weekly"))


class GeneratedDiscoveryTests(unittest.TestCase):
    def setUp(self):
        self.pool = [_item(f"v{i}") for i in range(120)]
        p1 = mock.patch.object(ytmusic, "history_items", return_value=self.pool[:60])
        p2 = mock.patch.object(ytmusic, "liked_items", return_value=self.pool[60:])
        p1.start()
        p2.start()
        self.addCleanup(p1.stop)
        self.addCleanup(p2.stop)

    def test_deterministic_same_result_twice(self):
        self.assertEqual(ytmusic.generated_discovery("daily"),
                         ytmusic.generated_discovery("daily"))

    def test_default_targets(self):
        self.assertEqual(len(ytmusic.generated_discovery("daily")), 50)
        self.assertEqual(len(ytmusic.generated_discovery("weekly")), 100)

    def test_limit_honored(self):
        self.assertEqual(len(ytmusic.generated_discovery("daily", limit=7)), 7)

    def test_dedupes_pool(self):
        a, b = _item("v1", "A - One"), _item("v2", "B - Two")
        with mock.patch.object(ytmusic, "history_items", return_value=[a, b]), \
                mock.patch.object(ytmusic, "liked_items", return_value=[a]):
            out = ytmusic.generated_discovery("daily")
        self.assertEqual(sorted(i["video_id"] for i in out), ["v1", "v2"])

    def test_empty_pool_raises_history_empty(self):
        with mock.patch.object(ytmusic, "history_items", return_value=[]), \
                mock.patch.object(ytmusic, "liked_items", return_value=[]), \
                self.assertRaises(ytmusic.HistoryEmpty):
            ytmusic.generated_discovery("daily")

    def test_empty_history_uses_liked(self):
        a, b = _item("v1"), _item("v2")
        with mock.patch.object(ytmusic, "history_items", return_value=[]), \
                mock.patch.object(ytmusic, "liked_items", return_value=[a, b]):
            out = ytmusic.generated_discovery("daily")
        self.assertEqual(sorted(i["video_id"] for i in out), ["v1", "v2"])

    def test_falls_back_to_liked_when_history_unavailable(self):
        a, b = _item("v1"), _item("v2")
        with mock.patch.object(ytmusic, "history_items",
                               side_effect=ytmusic.HistoryEmpty()), \
                mock.patch.object(ytmusic, "liked_items", return_value=[a, b]):
            out = ytmusic.generated_discovery("daily")
        self.assertEqual(sorted(i["video_id"] for i in out), ["v1", "v2"])

    def test_items_tagged_generated_mix(self):
        out = ytmusic.generated_discovery("daily", limit=7)
        self.assertEqual(len(out), 7)
        self.assertEqual({i["source"] for i in out}, {"Generated mix"})


class DiscoveryItemsTests(unittest.TestCase):
    def _patched(self, home, gen):
        return (mock.patch.object(ytmusic, "home_discovery", home),
                mock.patch.object(ytmusic, "generated_discovery", gen))

    def test_invalid_period_raises(self):
        with self.assertRaises(ytmusic.YTMusicError):
            ytmusic.discovery_items("monthly")

    def test_invalid_mode_falls_back_to_both(self):
        ph, pg = self._patched(mock.Mock(return_value=[_item("1")]),
                               mock.Mock(return_value=[_item("2")]))
        with ph as h, pg as g:
            items = ytmusic.discovery_items("daily", mode="NOPE")
        self.assertTrue(h.called and g.called)
        self.assertEqual([i["video_id"] for i in items], ["1", "2"])

    def test_mode_home_only(self):
        ph, pg = self._patched(mock.Mock(return_value=[_item("1")]),
                               mock.Mock(return_value=[_item("2")]))
        with ph as h, pg as g:
            items = ytmusic.discovery_items("daily", mode="home")
        self.assertTrue(h.called)
        self.assertFalse(g.called)
        self.assertEqual(len(items), 1)

    def test_mode_generated_only(self):
        ph, pg = self._patched(mock.Mock(return_value=[_item("1")]),
                               mock.Mock(return_value=[_item("2")]))
        with ph as h, pg as g:
            items = ytmusic.discovery_items("daily", mode="generated")
        self.assertFalse(h.called)
        self.assertTrue(g.called)
        self.assertEqual(len(items), 1)

    def test_limit_truncates(self):
        home = [_item(str(i)) for i in range(5)]
        gen = [_item("g" + str(i)) for i in range(5)]
        ph, pg = self._patched(mock.Mock(return_value=home),
                               mock.Mock(return_value=gen))
        with ph, pg:
            items = ytmusic.discovery_items("daily", mode="both", limit=3)
        self.assertEqual(len(items), 3)

    def test_both_errors_no_items_prefers_signed_out(self):
        ph, pg = self._patched(
            mock.Mock(side_effect=ytmusic.YTMusicError("network down")),
            mock.Mock(side_effect=ytmusic.YTMusicError(ytmusic._SIGNED_OUT_MESSAGE)))
        with ph, pg, self.assertRaises(ytmusic.YTMusicError) as ctx:
            ytmusic.discovery_items("daily", mode="both")
        self.assertEqual(str(ctx.exception), ytmusic._SIGNED_OUT_MESSAGE)

    def test_non_signed_out_error_swallowed_when_items_exist(self):
        ph, pg = self._patched(
            mock.Mock(side_effect=ytmusic.YTMusicError("network down")),
            mock.Mock(return_value=[_item("1")]))
        with ph, pg:
            items = ytmusic.discovery_items("daily", mode="both")
        self.assertEqual([i["video_id"] for i in items], ["1"])

    def test_empty_items_no_errors_raises(self):
        ph, pg = self._patched(mock.Mock(return_value=[]),
                               mock.Mock(return_value=[]))
        with ph, pg, self.assertRaises(ytmusic.YTMusicError) as ctx:
            ytmusic.discovery_items("daily", mode="both")
        self.assertEqual(str(ctx.exception), "no discovery tracks found")

    def test_home_no_mixes_error_surfaces(self):
        ph, pg = self._patched(
            mock.Mock(side_effect=ytmusic.YTMusicError("no personalized YouTube Music home")),
            mock.Mock(return_value=[]))
        with ph, pg, self.assertRaises(ytmusic.YTMusicError) as ctx:
            ytmusic.discovery_items("daily", mode="home")
        self.assertIn("no personalized YouTube Music home", str(ctx.exception))


class HomeCardsTests(unittest.TestCase):
    def test_walk_dedupes_and_requires_both_fields(self):
        api = mock.Mock()
        api.get_home.return_value = {
            "contents": [
                {"playlistId": "P1", "title": "Daily Mix"},
                {"playlistId": "P1", "title": "Daily Mix dup"},
                {"playlistId": "P2"},
                {"title": "no id"},
                {"playlistId": "P3", "title": "Discover Mix"},
            ],
            "nested": {"x": [{"playlistId": "P4", "title": "Weekly Mix"}]},
        }
        with mock.patch.object(ytmusic, "_api", return_value=api):
            cards = ytmusic._home_cards()
        self.assertEqual(cards, [
            {"title": "Daily Mix", "playlist_id": "P1"},
            {"title": "Discover Mix", "playlist_id": "P3"},
            {"title": "Weekly Mix", "playlist_id": "P4"},
        ])
        api.get_home.assert_called_once_with(limit=20)


class HomeDiscoveryTests(unittest.TestCase):
    def _run(self, cards, api, period="daily", limit=0):
        with mock.patch.object(ytmusic, "_home_cards", return_value=cards), \
                mock.patch.object(ytmusic, "_api", return_value=api):
            return ytmusic.home_discovery(period, limit=limit)

    def test_filters_by_period(self):
        api = mock.Mock()
        api.get_playlist.side_effect = lambda pid, limit=None: {
            "tracks": [{"title": "Song", "videoId": "v1"}]}
        cards = [{"playlist_id": _MIX_PREFIX + "P1", "title": "Daily Mix"},
                 {"playlist_id": _MIX_PREFIX + "P2", "title": "Weekly Mix"}]
        items = self._run(cards, api)
        self.assertEqual(api.get_playlist.call_count, 1)
        self.assertEqual(len(items), 1)

    def test_dedupes_across_playlists(self):
        shared = {"title": "Shared", "videoId": "v1"}
        api = mock.Mock()
        api.get_playlist.side_effect = lambda pid, limit=None: {
            "tracks": [shared, {"title": "Only", "videoId": pid}]}
        cards = [{"playlist_id": _MIX_PREFIX + "P1", "title": "Daily Mix"},
                 {"playlist_id": _MIX_PREFIX + "P2", "title": "Discover Mix"}]
        items = self._run(cards, api)
        self.assertEqual([i["video_id"] for i in items],
                         ["v1", _MIX_PREFIX + "P1", _MIX_PREFIX + "P2"])

    def test_items_carry_card_title_as_source(self):
        shared = {"title": "Shared", "videoId": "v1"}
        api = mock.Mock()
        api.get_playlist.side_effect = lambda pid, limit=None: {
            "tracks": [shared, {"title": "Only", "videoId": "v" + pid}]}
        cards = [{"playlist_id": _MIX_PREFIX + "P1", "title": "Daily Mix"},
                 {"playlist_id": _MIX_PREFIX + "P2", "title": "Discover Mix"}]
        items = self._run(cards, api)
        self.assertEqual([i["source"] for i in items],
                         ["Daily Mix", "Daily Mix", "Discover Mix"])

    def test_honors_limit(self):
        api = mock.Mock()
        api.get_playlist.side_effect = lambda pid, limit=None: {
            "tracks": [{"title": "T", "videoId": pid + str(i)} for i in range(3)]}
        cards = [{"playlist_id": _MIX_PREFIX + "P1", "title": "Daily Mix"},
                 {"playlist_id": _MIX_PREFIX + "P2", "title": "Discover Mix"}]
        self.assertEqual(len(self._run(cards, api, limit=2)), 2)

    def test_skips_playlist_errors(self):
        api = mock.Mock()
        api.get_playlist.side_effect = [
            Exception("boom"), {"tracks": [{"title": "T", "videoId": "v2"}]}]
        cards = [{"playlist_id": _MIX_PREFIX + "P1", "title": "Daily Mix"},
                 {"playlist_id": _MIX_PREFIX + "P2", "title": "Discover Mix"}]
        items = self._run(cards, api)
        self.assertEqual([i["video_id"] for i in items], ["v2"])

    def test_skips_non_personalized_mix_cards(self):
        api = mock.Mock()
        api.get_playlist.side_effect = lambda pid, limit=None: {
            "tracks": [{"title": "Song", "videoId": "v" + pid}]}
        cards = [
            {"playlist_id": "RDAMVMJLE_Dub",
             "title": "Indigo Children (JLE Dub Mix)"},
            {"playlist_id": "PLcreative13",
             "title": "Creative Republic mix 13"},
            {"playlist_id": _MIX_PREFIX + "supermix", "title": "My Supermix"},
        ]
        items = self._run(cards, api)
        self.assertEqual(api.get_playlist.call_count, 1)
        self.assertEqual(api.get_playlist.call_args,
                         mock.call(_MIX_PREFIX + "supermix", limit=1000))
        self.assertEqual([i["video_id"] for i in items],
                         ["v" + _MIX_PREFIX + "supermix"])

    def test_parse_error_does_not_abort_when_another_succeeds(self):
        api = mock.Mock()
        api.get_playlist.side_effect = [
            Exception("Unable to find 'contents' in response"),
            {"tracks": [{"title": "T", "videoId": "v2"}]}]
        cards = [{"playlist_id": _MIX_PREFIX + "P1", "title": "Daily Mix"},
                 {"playlist_id": _MIX_PREFIX + "P2", "title": "Discover Mix"}]
        items = self._run(cards, api)
        self.assertEqual(api.get_playlist.call_count, 2)
        self.assertEqual([i["video_id"] for i in items], ["v2"])

    def test_raises_signed_out_at_end_when_no_tracks(self):
        api = mock.Mock()
        api.get_playlist.side_effect = Exception("Unable to find 'contents' in response")
        cards = [{"playlist_id": _MIX_PREFIX + "P1", "title": "Daily Mix"}]
        with self.assertRaises(ytmusic.YTMusicError) as ctx:
            self._run(cards, api)
        self.assertEqual(str(ctx.exception), ytmusic._SIGNED_OUT_MESSAGE)

    def test_raises_first_error_when_no_tracks(self):
        api = mock.Mock()
        api.get_playlist.side_effect = [Exception("first boom"), Exception("second boom")]
        cards = [{"playlist_id": _MIX_PREFIX + "P1", "title": "Daily Mix"},
                 {"playlist_id": _MIX_PREFIX + "P2", "title": "Discover Mix"}]
        with self.assertRaises(ytmusic.YTMusicError) as ctx:
            self._run(cards, api)
        self.assertIn("first boom", str(ctx.exception))

    def test_generic_home_shelves_rejected_and_raises(self):
        api = mock.Mock()
        api.get_home.return_value = {
            "contents": [
                {"playlistId": _MIX_PREFIX + "P1", "title": "Discover"},
                {"playlistId": _MIX_PREFIX + "P2", "title": "Charts"},
                {"playlistId": _MIX_PREFIX + "P3", "title": "Moods"},
                {"playlistId": _MIX_PREFIX + "P4", "title": "New releases"},
            ],
        }
        with mock.patch.object(ytmusic, "_api", return_value=api), \
                self.assertRaises(ytmusic.YTMusicError) as ctx:
            ytmusic.home_discovery("daily")
        self.assertIn("no personalized YouTube Music home mixes", str(ctx.exception))
        api.get_playlist.assert_not_called()

    def test_pt_br_generic_shelves_raise(self):
        api = mock.Mock()
        api.get_home.return_value = {"contents": [
            {"playlistId": _MIX_PREFIX + "P1", "title": "Paradas"},
            {"playlistId": _MIX_PREFIX + "P2", "title": "Humor"},
            {"playlistId": _MIX_PREFIX + "P3", "title": "Novidades"},
        ]}
        with mock.patch.object(ytmusic, "_api", return_value=api), \
                self.assertRaises(ytmusic.YTMusicError):
            ytmusic.home_discovery("daily")
        api.get_playlist.assert_not_called()

    def test_pt_br_home_cards_accepted(self):
        api = mock.Mock()
        api.get_home.return_value = {"contents": [
            {"playlistId": _MIX_PREFIX + "P1", "title": "Mix diário 1"},
            {"playlistId": _MIX_PREFIX + "P2", "title": "Descobertas da semana"},
            {"playlistId": _MIX_PREFIX + "P3", "title": "Supermix"},
            {"playlistId": _MIX_PREFIX + "P4", "title": "Paradas"},
        ]}
        api.get_playlist.side_effect = lambda pid, limit=None: {
            "tracks": [{"title": "Song", "videoId": "v" + pid}]}
        with mock.patch.object(ytmusic, "_api", return_value=api):
            daily = ytmusic.home_discovery("daily")
            weekly = ytmusic.home_discovery("weekly")
        self.assertEqual([i["video_id"] for i in daily],
                         ["v" + _MIX_PREFIX + "P1", "v" + _MIX_PREFIX + "P3"])
        self.assertEqual([i["video_id"] for i in weekly],
                         ["v" + _MIX_PREFIX + "P2", "v" + _MIX_PREFIX + "P3"])

    def test_no_matching_cards_raises(self):
        api = mock.Mock()
        cards = [{"playlist_id": _MIX_PREFIX + "P1", "title": "Paradas"}]
        with self.assertRaises(ytmusic.YTMusicError) as ctx:
            self._run(cards, api)
        self.assertIn("try --mode generated or both", str(ctx.exception))
        api.get_playlist.assert_not_called()


class SourceCountsTests(unittest.TestCase):
    def test_groups_in_first_seen_order(self):
        items = [{"source": "Daily Mix"}, {"source": "Generated mix"},
                 {"source": "Daily Mix"}, {"source": "Discover Mix"}]
        self.assertEqual(ytmusic.source_counts(items),
                         [("Daily Mix", 2), ("Generated mix", 1),
                          ("Discover Mix", 1)])

    def test_missing_or_empty_source_is_unknown(self):
        items = [{}, {"source": ""}, {"source": None},
                 {"source": "Daily Mix"}, {"source": ""}]
        self.assertEqual(ytmusic.source_counts(items),
                         [("Unknown", 4), ("Daily Mix", 1)])

    def test_empty(self):
        self.assertEqual(ytmusic.source_counts([]), [])
        self.assertEqual(ytmusic.source_counts(None), [])


class ApiReadTests(unittest.TestCase):
    def test_liked_items_maps_and_limit(self):
        api = mock.Mock()
        api.get_liked_songs.return_value = {
            "tracks": [{"title": "A", "videoId": "v1"}, {"title": "B"}]}
        with mock.patch.object(ytmusic, "_api", return_value=api):
            items = ytmusic.liked_items(limit=7)
        api.get_liked_songs.assert_called_once_with(limit=7)
        self.assertEqual(len(items), 2)
        self.assertEqual(items[0]["video_id"], "v1")
        with mock.patch.object(ytmusic, "_api", return_value=api):
            ytmusic.liked_items()
        self.assertEqual(api.get_liked_songs.call_args, mock.call(limit=10000))

    def test_history_items_slices(self):
        api = mock.Mock()
        api.get_history.return_value = [{"title": str(i)} for i in range(3)]
        with mock.patch.object(ytmusic, "_api", return_value=api):
            self.assertEqual(len(ytmusic.history_items(limit=2)), 2)
            self.assertEqual(len(ytmusic.history_items()), 3)

    def test_api_errors_wrap_signed_out(self):
        for fn in (ytmusic.liked_items, ytmusic.history_items):
            with self.subTest(fn=fn.__name__):
                api = mock.Mock()
                api.get_liked_songs.side_effect = Exception("Unable to find 'contents'")
                api.get_history.side_effect = Exception("Unable to find 'contents'")
                with mock.patch.object(ytmusic, "_api", return_value=api), \
                        self.assertRaises(ytmusic.YTMusicError) as ctx:
                    fn()
                self.assertEqual(str(ctx.exception), ytmusic._SIGNED_OUT_MESSAGE)

    @staticmethod
    def _server_error(message):
        try:
            from ytmusicapi.exceptions import YTMusicServerError
        except Exception:
            YTMusicServerError = type("YTMusicServerError", (Exception,), {})
        return YTMusicServerError(message)

    def test_history_server_error_maps_to_history_empty(self):
        api = mock.Mock()
        api.get_history.side_effect = self._server_error("history unavailable")
        with mock.patch.object(ytmusic, "_api", return_value=api), \
                self.assertRaises(ytmusic.HistoryEmpty):
            ytmusic.history_items()

    def test_history_generic_error_wraps(self):
        api = mock.Mock()
        api.get_history.side_effect = Exception("network down")
        with mock.patch.object(ytmusic, "_api", return_value=api), \
                self.assertRaises(ytmusic.YTMusicError) as ctx:
            ytmusic.history_items()
        self.assertIn("network down", str(ctx.exception))
        self.assertNotIsInstance(ctx.exception, ytmusic.HistoryEmpty)

    def test_history_empty_list_returns_empty(self):
        api = mock.Mock()
        api.get_history.return_value = []
        with mock.patch.object(ytmusic, "_api", return_value=api):
            self.assertEqual(ytmusic.history_items(), [])

    def test_playlist_items_name_fallback_and_mapping(self):
        api = mock.Mock()
        api.get_playlist.return_value = {"tracks": [{"title": "T", "videoId": "v1"}]}
        with mock.patch.object(ytmusic, "_api", return_value=api):
            name, items = ytmusic.playlist_items("PL1")
        self.assertEqual(name, "YouTube Music Playlist")
        self.assertEqual(items[0]["video_id"], "v1")
        api.get_playlist.return_value = {"title": "My List", "tracks": []}
        with mock.patch.object(ytmusic, "_api", return_value=api):
            name, _ = ytmusic.playlist_items("PL1")
        self.assertEqual(name, "My List")

    def test_playlist_items_missing_list_raises(self):
        for value in ("", "https://music.youtube.com/playlist", "   "):
            with self.subTest(value=value), self.assertRaises(ytmusic.YTMusicError):
                ytmusic.playlist_items(value)


class CookieHeaderTests(unittest.TestCase):
    def test_dedup_domains_and_missing_fields(self):
        cookies = [
            {"name": "A", "value": "1", "domain": "youtube.com"},
            {"name": "B", "value": "2", "domain": ".google.com"},
            {"name": "C", "value": "3", "domain": "google.com"},
            {"name": "D", "value": "4", "domain": ".youtube.com"},
            {"name": "A", "value": "1", "domain": ".youtube.com"},  # exact duplicate
            {"name": "", "value": "5", "domain": ".youtube.com"},  # no name
            {"name": "E", "domain": ".youtube.com"},  # no value
            {"name": "F", "value": "6", "domain": "example.com"},  # wrong domain
            {"name": "G", "value": "7", "domain": "notyoutube.com"},  # wrong domain
        ]
        self.assertEqual(ytmusic.cookie_header(cookies), "A=1; B=2; C=3; D=4")
        self.assertEqual(ytmusic.cookie_header([]), "")
        self.assertEqual(ytmusic.cookie_header(None), "")


class HeadersFromCookiesTests(unittest.TestCase):
    def _cookie(self, name):
        return {"name": name, "value": "x", "domain": ".youtube.com"}

    def test_default_ua_when_empty(self):
        raw = ytmusic.headers_from_cookies([self._cookie("SAPISID")], "")
        self.assertIn("user-agent: Mozilla/5.0", raw)

    def test_accepts_each_sapisid_variant(self):
        for name in ("SAPISID", "__Secure-3PAPISID", "__Secure-1PAPISID"):
            with self.subTest(name=name):
                raw = ytmusic.headers_from_cookies([self._cookie(name)], "UA")
                self.assertIn(f"cookie: {name}=x", raw)

    def test_raises_for_no_cookies_or_no_sapisid(self):
        with self.assertRaises(ytmusic.YTMusicError):
            ytmusic.headers_from_cookies([], "UA")
        with self.assertRaises(ytmusic.YTMusicError):
            ytmusic.headers_from_cookies([self._cookie("SOCS")], "UA")


class AuthFileTests(unittest.TestCase):
    def _tmpdir(self):
        d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, d, ignore_errors=True)
        return d

    def _auth_file(self, text):
        fd, path = tempfile.mkstemp(suffix=".json")
        os.close(fd)
        with open(path, "w", encoding="utf-8") as fh:
            fh.write(text)
        self.addCleanup(os.remove, path)
        return path

    def test_save_auth_file_missing_source_raises(self):
        d = self._tmpdir()
        target = os.path.join(d, "auth.json")
        with mock.patch.object(ytmusic, "auth_path", return_value=target), \
                self.assertRaises(ytmusic.YTMusicError):
            ytmusic.save_auth_file(os.path.join(d, "nope.json"))

    def test_save_auth_file_copies_and_normalizes(self):
        d = self._tmpdir()
        src = os.path.join(d, "browser.json")
        with open(src, "w", encoding="utf-8") as fh:
            json.dump({"cookie": "SAPISID=x", "x-goog-authuser": "0"}, fh)
        target = os.path.join(d, "sub", "auth.json")
        with mock.patch.object(ytmusic, "auth_path", return_value=target):
            ret = ytmusic.save_auth_file(src)
        self.assertEqual(ret, target)
        with open(target, encoding="utf-8") as fh:
            data = json.load(fh)
        self.assertEqual(data["cookie"], "SAPISID=x")
        self.assertIn("SAPISIDHASH", data["authorization"])

    def test_auth_configured(self):
        d = self._tmpdir()
        existing = os.path.join(d, "a.json")
        with open(existing, "w", encoding="utf-8") as fh:
            fh.write("")
        with mock.patch.object(ytmusic, "auth_path", return_value=existing):
            self.assertTrue(ytmusic.auth_configured())
        with mock.patch.object(ytmusic, "auth_path",
                               return_value=os.path.join(d, "missing.json")):
            self.assertFalse(ytmusic.auth_configured())

    def test_normalize_non_dict_noop(self):
        path = self._auth_file("[1, 2, 3]")
        ytmusic._normalize_browser_auth_file(path)
        with open(path, encoding="utf-8") as fh:
            self.assertEqual(json.load(fh), [1, 2, 3])

    def test_normalize_keeps_existing_authorization(self):
        path = self._auth_file(json.dumps({"cookie": "x", "authorization": "CUSTOM"}))
        ytmusic._normalize_browser_auth_file(path)
        with open(path, encoding="utf-8") as fh:
            data = json.load(fh)
        self.assertEqual(data["authorization"], "CUSTOM")

    def test_normalize_uppercase_keys(self):
        path = self._auth_file(json.dumps({"COOKIE": "SAPISID=x", "X-GOOG-AUTHUSER": "0"}))
        ytmusic._normalize_browser_auth_file(path)
        with open(path, encoding="utf-8") as fh:
            data = json.load(fh)
        self.assertIn("SAPISIDHASH", data["authorization"])

    def test_normalize_invalid_json_no_raise(self):
        path = self._auth_file("{not json")
        ytmusic._normalize_browser_auth_file(path)  # must not raise


if __name__ == "__main__":
    unittest.main()
