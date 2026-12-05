import unittest
from unittest import mock

from lucidadl import ytmusic


class YTMusicItemTests(unittest.TestCase):
    def test_track_item_maps_artist_album_and_feature(self):
        item = ytmusic.track_item({
            "videoId": "abc",
            "title": "Song (feat. Guest)",
            "artists": [{"name": "Artist"}],
            "album": {"name": "Album", "year": "2024"},
            "trackNumber": 3,
        })
        self.assertEqual(item["query"], "Artist - Song (feat. Guest)")
        self.assertEqual(item["song_name"], "Song")
        self.assertEqual(item["featured_artist"], "Guest")
        self.assertEqual(item["album"], "Album")
        self.assertEqual(item["year"], "2024")
        self.assertEqual(item["track_no"], "3")
        self.assertEqual(item["video_id"], "abc")

    def test_split_featured_variants(self):
        self.assertEqual(ytmusic.split_featured("A feat. B"), ("A", "B"))
        self.assertEqual(ytmusic.split_featured("A (ft. B)"), ("A", "B"))
        self.assertEqual(ytmusic.split_featured("A"), ("A", ""))

    def test_playlist_id_accepts_url_and_id(self):
        self.assertEqual(
            ytmusic.playlist_id("https://music.youtube.com/playlist?list=PL123"),
            "PL123",
        )
        self.assertEqual(ytmusic.playlist_id("PL123"), "PL123")

    def test_discovery_both_dedupes(self):
        first = [{"query": "A - One", "video_id": "1"}]
        second = [{"query": "A - One", "video_id": "1"},
                  {"query": "B - Two", "video_id": "2"}]
        with mock.patch.object(ytmusic, "home_discovery", return_value=first), \
                mock.patch.object(ytmusic, "generated_discovery", return_value=second):
            items = ytmusic.discovery_items("daily", mode="both")
        self.assertEqual([i["video_id"] for i in items], ["1", "2"])


if __name__ == "__main__":
    unittest.main()
