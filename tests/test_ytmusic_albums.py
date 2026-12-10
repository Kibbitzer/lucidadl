import unittest
from unittest import mock

from click.testing import CliRunner

from lucidadl import cli, tui, ytmusic


def _q(text=(), select=()):
    q = mock.Mock()
    t, s = iter(text), iter(select)
    q.text.return_value.ask.side_effect = lambda: next(t, "")
    q.select.return_value.ask.side_effect = lambda: next(s, None)
    return q


class AlbumIdTests(unittest.TestCase):
    def test_raw_ids(self):
        self.assertEqual(ytmusic.album_id("MPREb_abc"), "MPREb_abc")
        self.assertEqual(ytmusic.album_id("  OLAK5uy_xyz  "), "OLAK5uy_xyz")
        self.assertEqual(ytmusic.album_id(""), "")
        self.assertEqual(ytmusic.album_id("   "), "")

    def test_browse_url(self):
        self.assertEqual(
            ytmusic.album_id("https://music.youtube.com/browse/MPREb_abc"),
            "MPREb_abc")

    def test_playlist_url(self):
        self.assertEqual(
            ytmusic.album_id("https://music.youtube.com/playlist?list=OLAK5uy_xyz"),
            "OLAK5uy_xyz")

    def test_unrelated_url_returns_empty(self):
        self.assertEqual(ytmusic.album_id("https://example.com/x"), "")


class AlbumUrlTests(unittest.TestCase):
    def test_browse_id_url(self):
        self.assertEqual(ytmusic.album_url("MPREb_abc"),
                         "https://music.youtube.com/browse/MPREb_abc")

    def test_playlist_id_url(self):
        self.assertEqual(ytmusic.album_url("OLAK5uy_xyz"),
                         "https://music.youtube.com/playlist?list=OLAK5uy_xyz")

    def test_empty(self):
        self.assertEqual(ytmusic.album_url(""), "")
        self.assertEqual(ytmusic.album_url(None), "")


class AlbumRowTests(unittest.TestCase):
    def test_full_row(self):
        item = ytmusic._album_row({
            "title": "  Discovery  ",
            "artists": [{"name": "Daft Punk"}],
            "browseId": "MPREb_abc",
            "playlistId": "OLAK5uy_xyz",
            "year": "2001",
        })
        self.assertEqual(item["title"], "Discovery")
        self.assertEqual(item["artist"], "Daft Punk")
        self.assertEqual(item["browse_id"], "MPREb_abc")
        self.assertEqual(item["playlist_id"], "OLAK5uy_xyz")
        self.assertEqual(item["album_id"], "MPREb_abc")
        self.assertEqual(item["url"], "https://music.youtube.com/browse/MPREb_abc")
        self.assertEqual(item["query"], "Daft Punk - Discovery")

    def test_playlist_only_and_string_artist(self):
        item = ytmusic._album_row({"title": "X", "artist": "A, B",
                                   "audioPlaylistId": "OLAK5uy_1"})
        self.assertEqual(item["album_id"], "OLAK5uy_1")
        self.assertEqual(item["playlist_id"], "OLAK5uy_1")
        self.assertEqual(item["browse_id"], "")
        self.assertEqual(item["artist"], "A, B")
        self.assertEqual(item["query"], "A, B - X")
        self.assertEqual(item["url"],
                         "https://music.youtube.com/playlist?list=OLAK5uy_1")

    def test_rejects_missing_fields_and_non_dict(self):
        self.assertIsNone(ytmusic._album_row("nope"))
        self.assertIsNone(ytmusic._album_row({}))
        self.assertIsNone(ytmusic._album_row({"title": "X"}))
        self.assertIsNone(ytmusic._album_row({"browseId": "MPREb_1"}))

    def test_library_rows_dedupes_and_skips_junk(self):
        rows = [
            {"title": "A", "browseId": "MPREb_1"},
            {"title": "A dup", "browseId": "MPREb_1"},
            "junk",
            {"title": "B", "audioPlaylistId": "OLAK5uy_2"},
        ]
        out = ytmusic._library_album_rows(rows)
        self.assertEqual([r["album_id"] for r in out], ["MPREb_1", "OLAK5uy_2"])


class LibraryAlbumsTests(unittest.TestCase):
    def test_returns_normalized_albums(self):
        api = mock.Mock()
        api.get_library_albums.return_value = [
            {"title": "A", "artists": [{"name": "X"}], "browseId": "MPREb_1"},
            {"title": "B", "playlistId": "OLAK5uy_2"},
        ]
        with mock.patch.object(ytmusic, "_api", return_value=api):
            rows = ytmusic.library_albums()
        api.get_library_albums.assert_called_once_with(limit=1000)
        self.assertEqual([r["title"] for r in rows], ["A", "B"])
        self.assertEqual([r["album_id"] for r in rows], ["MPREb_1", "OLAK5uy_2"])
        api.get_library_upload_albums.assert_not_called()

    def test_falls_back_to_uploads_when_empty(self):
        api = mock.Mock()
        api.get_library_albums.return_value = []
        api.get_library_upload_albums.return_value = [
            {"title": "Up", "browseId": "FEmusic_upload"}]
        with mock.patch.object(ytmusic, "_api", return_value=api):
            rows = ytmusic.library_albums(limit=50)
        api.get_library_albums.assert_called_once_with(limit=50)
        api.get_library_upload_albums.assert_called_once_with(limit=50)
        self.assertEqual([r["album_id"] for r in rows], ["FEmusic_upload"])

    def test_limit_slices(self):
        api = mock.Mock()
        api.get_library_albums.return_value = [
            {"title": str(i), "browseId": f"B{i}"} for i in range(5)]
        with mock.patch.object(ytmusic, "_api", return_value=api):
            rows = ytmusic.library_albums(limit=2)
        self.assertEqual(len(rows), 2)

    def test_signed_out_wraps(self):
        api = mock.Mock()
        api.get_library_albums.side_effect = Exception("Unable to find 'contents'")
        with mock.patch.object(ytmusic, "_api", return_value=api), \
                self.assertRaises(ytmusic.YTMusicError) as ctx:
            ytmusic.library_albums()
        self.assertEqual(str(ctx.exception), ytmusic._SIGNED_OUT_MESSAGE)

    def test_empty_real_library_checks_account(self):
        api = mock.Mock()
        api.get_library_albums.return_value = []
        api.get_library_upload_albums.return_value = []
        api.get_account_info.return_value = {"accountName": "me"}
        with mock.patch.object(ytmusic, "_api", return_value=api):
            self.assertEqual(ytmusic.library_albums(), [])

    def test_empty_signed_out(self):
        api = mock.Mock()
        api.get_library_albums.return_value = []
        api.get_library_upload_albums.return_value = []
        api.get_account_info.side_effect = Exception("Unable to find 'contents'")
        with mock.patch.object(ytmusic, "_api", return_value=api), \
                self.assertRaises(ytmusic.YTMusicError) as ctx:
            ytmusic.library_albums()
        self.assertEqual(str(ctx.exception), ytmusic._SIGNED_OUT_MESSAGE)


class AlbumItemsTests(unittest.TestCase):
    def test_maps_tracks_and_name(self):
        api = mock.Mock()
        api.get_album.return_value = {
            "title": "Discovery",
            "tracks": [
                {"title": "One More Time", "videoId": "v1",
                 "artists": [{"name": "Daft Punk"}], "trackNumber": 1},
                {"title": "Aerodynamic", "videoId": "v2"},
            ],
        }
        with mock.patch.object(ytmusic, "_api", return_value=api):
            name, items = ytmusic.album_items("MPREb_abc")
        api.get_album.assert_called_once_with("MPREb_abc")
        self.assertEqual(name, "Discovery")
        self.assertEqual([i["query"] for i in items],
                         ["Daft Punk - One More Time", "Aerodynamic"])
        api.get_playlist.assert_not_called()

    def test_url_value_and_limit(self):
        api = mock.Mock()
        api.get_album.return_value = {
            "tracks": [{"title": "T", "videoId": f"v{i}"} for i in range(5)]}
        with mock.patch.object(ytmusic, "_api", return_value=api):
            name, items = ytmusic.album_items(
                "https://music.youtube.com/browse/MPREb_abc", limit=2)
        self.assertEqual(name, "YouTube Music Album")
        self.assertEqual(len(items), 2)
        api.get_album.assert_called_once_with("MPREb_abc")

    def test_falls_back_to_playlist_when_album_empty(self):
        api = mock.Mock()
        api.get_album.return_value = {"title": "X", "tracks": []}
        api.get_playlist.return_value = {"title": "X", "tracks": [
            {"title": "T", "videoId": "v1"}]}
        with mock.patch.object(ytmusic, "_api", return_value=api):
            name, items = ytmusic.album_items("OLAK5uy_1")
        self.assertEqual(len(items), 1)
        api.get_playlist.assert_called_once_with("OLAK5uy_1", limit=10000)

    def test_empty_id_raises(self):
        for value in ("", "   ", "https://example.com/x"):
            with self.subTest(value=value), self.assertRaises(ytmusic.YTMusicError):
                ytmusic.album_items(value)

    def test_signed_out_wraps(self):
        api = mock.Mock()
        api.get_album.side_effect = Exception("Unable to find 'contents'")
        api.get_playlist.side_effect = Exception("Unable to find 'contents'")
        with mock.patch.object(ytmusic, "_api", return_value=api), \
                self.assertRaises(ytmusic.YTMusicError) as ctx:
            ytmusic.album_items("MPREb_1")
        self.assertEqual(str(ctx.exception), ytmusic._SIGNED_OUT_MESSAGE)


class CliAlbumTests(unittest.TestCase):
    def setUp(self):
        self.runner = CliRunner()

    def test_albums_lists(self):
        rows = [
            {"album_id": "MPREb_1", "title": "Discovery", "artist": "Daft Punk"},
            {"album_id": "OLAK5uy_2", "title": "Homework", "artist": ""},
        ]
        with mock.patch.object(cli.ytmusic, "library_albums", return_value=rows):
            result = self.runner.invoke(cli.cli, ["ytmusic", "albums"])
        self.assertEqual(result.exit_code, 0, result.output)
        self.assertIn("MPREb_1  Discovery  — Daft Punk", result.output)
        self.assertIn("OLAK5uy_2  Homework", result.output)

    def test_albums_empty(self):
        with mock.patch.object(cli.ytmusic, "library_albums", return_value=[]):
            result = self.runner.invoke(cli.cli, ["ytmusic", "albums"])
        self.assertEqual(result.exit_code, 0, result.output)
        self.assertIn("No saved YouTube Music albums found.", result.output)

    def test_albums_error(self):
        with mock.patch.object(cli.ytmusic, "library_albums",
                               side_effect=cli.ytmusic.YTMusicError("boom")):
            result = self.runner.invoke(cli.cli, ["ytmusic", "albums"])
        self.assertEqual(result.exit_code, 1)
        self.assertIn("boom", result.output)

    def test_album_download(self):
        items = [{"query": "Daft Punk - One More Time"}]
        with mock.patch.object(cli.ytmusic, "album_items",
                               return_value=("Discovery", items)) as ai, \
                mock.patch.object(cli, "_ytmusic_download", return_value=True) as dl:
            result = self.runner.invoke(cli.cli, ["ytmusic", "album", "MPREb_1",
                                                  "--limit", "5"])
        self.assertEqual(result.exit_code, 0, result.output)
        ai.assert_called_once_with("MPREb_1", limit=5)
        self.assertEqual(dl.call_args[0][0], "Discovery")
        self.assertEqual(dl.call_args[0][2], "ytmusic://album/MPREb_1")

    def test_album_download_url(self):
        with mock.patch.object(cli.ytmusic, "album_items",
                               return_value=("X", [{"query": "q"}])), \
                mock.patch.object(cli, "_ytmusic_download", return_value=True) as dl:
            result = self.runner.invoke(
                cli.cli, ["ytmusic", "album",
                          "https://music.youtube.com/browse/MPREb_9"])
        self.assertEqual(result.exit_code, 0, result.output)
        self.assertEqual(dl.call_args[0][2], "ytmusic://album/MPREb_9")

    def test_album_download_error(self):
        with mock.patch.object(cli.ytmusic, "album_items",
                               side_effect=cli.ytmusic.YTMusicError("nope")):
            result = self.runner.invoke(cli.cli, ["ytmusic", "album", "MPREb_1"])
        self.assertEqual(result.exit_code, 1)
        self.assertIn("nope", result.output)


class TuiAlbumTests(unittest.TestCase):
    ROWS = [
        {"title": "Discovery", "album_id": "MPREb_1", "artist": "Daft Punk"},
        {"title": "Homework", "album_id": "MPREb_2", "artist": "Daft Punk"},
    ]
    S = {"service": "qobuz", "jobs": 3, "to": None, "bitrate": None,
         "force": False, "keep_orig": False, "aac_encoder": "aac",
         "ytmusic_discovery": "both"}

    def test_album_choices_hide_ids(self):
        from questionary import Choice
        choices = tui._yt_playlist_choices(Choice, self.ROWS, id_key="album_id")
        self.assertEqual([c.title for c in choices], ["Discovery", "Homework"])
        self.assertEqual([c.value for c in choices], ["MPREb_1", "MPREb_2"])
        for c in choices:
            self.assertNotIn(c.value, c.title)

    def test_download_album_id(self):
        dl = mock.Mock()
        with mock.patch.object(tui.ytmusic, "album_items",
                               return_value=("Discovery", [{"query": "x"}])) as ai:
            self.assertTrue(tui._yt_download_album_id("MPREb_1", dl, _q(text=["0"])))
        ai.assert_called_once_with("MPREb_1", limit=0)
        self.assertEqual(dl.call_args[0][2], "ytmusic://album/MPREb_1")

    def test_download_album_id_cancel_skips_download(self):
        dl = mock.Mock()
        with mock.patch.object(tui.ytmusic, "album_items") as ai:
            self.assertFalse(tui._yt_download_album_id("MPREb_1", dl, _q(text=[""])))
        ai.assert_not_called()
        dl.assert_not_called()

    def test_action_albums_hides_ids_and_downloads(self):
        q = _q(select=["albums", "MPREb_1"], text=["0"])
        console, cli_mod = mock.Mock(), mock.Mock()
        with mock.patch.object(tui.ytmusic, "library_albums",
                               return_value=self.ROWS), \
                mock.patch.object(tui.ytmusic, "auth_configured",
                                  return_value=True), \
                mock.patch.object(tui.ytmusic, "auth_path",
                                  return_value="/tmp/auth.json"), \
                mock.patch.object(tui.ytmusic, "album_items",
                                  return_value=("Discovery", [{"query": "x"}])), \
                mock.patch.object(tui.paths, "default_music_dir",
                                  return_value="/tmp/music"):
            ran = tui._ytmusic_action(dict(self.S), console, cli_mod, q)
        self.assertTrue(ran)
        printed = " ".join(str(c.args[0]) for c in console.print.call_args_list
                           if c.args)
        for row in self.ROWS:
            self.assertNotIn(row["album_id"], printed)
        self.assertEqual(cli_mod._ytmusic_download.call_args[0][2],
                         "ytmusic://album/MPREb_1")


if __name__ == "__main__":
    unittest.main()
