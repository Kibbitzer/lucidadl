import os
import shutil
import tempfile
import types
import unittest
from unittest import mock

from lucidadl import tui


class ImportTests(unittest.TestCase):
    def test_import_succeeds(self):
        self.assertEqual(tui.__name__, "lucidadl.tui")


class SettingsTests(unittest.TestCase):
    def _settings(self, cfg):
        with mock.patch.object(tui.paths, "load_config", return_value=cfg), \
                mock.patch.object(tui.ytmusic, "discovery_mode", return_value="both"):
            return tui._settings()

    def test_defaults(self):
        self.assertEqual(self._settings({}), {
            "jobs": 3,
            "service": "qobuz",
            "to": None,
            "bitrate": None,
            "force": False,
            "keep_orig": False,
            "aac_encoder": "aac",
            "ytmusic_discovery": "both",
        })

    def test_jobs_clamped(self):
        # 0 is falsy -> falls back to the default 3; negatives clamp to the minimum.
        self.assertEqual(self._settings({"jobs": 0})["jobs"], 3)
        self.assertEqual(self._settings({"jobs": -5})["jobs"], 1)
        self.assertEqual(self._settings({"jobs": 1000})["jobs"], 100)
        self.assertEqual(self._settings({"jobs": "x"})["jobs"], 3)
        self.assertEqual(self._settings({"jobs": 5})["jobs"], 5)

    def test_invalid_enums_fall_back(self):
        self.assertEqual(self._settings({"service": "nope"})["service"], "qobuz")
        self.assertEqual(self._settings({"aac_encoder": "nope"})["aac_encoder"], "aac")

    def test_valid_values_and_bool_coercion(self):
        s = self._settings({"service": "amazon", "aac_encoder": "libfdk_aac",
                            "to": "mp3", "bitrate": "320k", "force": 1,
                            "keep_orig": "yes", "jobs": 7})
        self.assertEqual(s["service"], "amazon")
        self.assertEqual(s["aac_encoder"], "libfdk_aac")
        self.assertEqual(s["to"], "mp3")
        self.assertEqual(s["bitrate"], "320k")
        self.assertIs(s["force"], True)
        self.assertIs(s["keep_orig"], True)
        self.assertEqual(s["jobs"], 7)

    def test_save_settings_writes_known_keys_only(self):
        existing = {"unrelated": "keep", "jobs": 9}
        s = {"jobs": 5, "service": "amazon", "to": "mp3", "bitrate": "320k",
             "force": True, "keep_orig": True, "aac_encoder": "libfdk_aac",
             "ytmusic_discovery": "home", "bogus": "x"}
        with mock.patch.object(tui.paths, "load_config", return_value=dict(existing)), \
                mock.patch.object(tui.paths, "save_config") as save:
            tui._save_settings(s)
        save.assert_called_once()
        cfg = save.call_args[0][0]
        self.assertEqual(cfg["unrelated"], "keep")
        for key in ("jobs", "service", "to", "bitrate", "force", "keep_orig",
                    "aac_encoder", "ytmusic_discovery"):
            self.assertEqual(cfg[key], s[key])
        self.assertNotIn("bogus", cfg)


class LabelTests(unittest.TestCase):
    def test_to_label(self):
        self.assertEqual(tui._to_label({"to": "mp3", "bitrate": "320k"}),
                         "mp3 @ 320k")
        self.assertEqual(tui._to_label({"to": "mp3", "bitrate": None}), "mp3")
        self.assertEqual(tui._to_label({"to": None, "bitrate": "320k"}),
                         "original format (no transcoding)")
        self.assertEqual(tui._to_label({"to": "", "bitrate": None}),
                         "original format (no transcoding)")

    def test_opts_line(self):
        s = {"jobs": 3, "service": "qobuz", "to": "aac", "bitrate": None,
             "aac_encoder": "libfdk_aac", "force": True, "keep_orig": True}
        line = tui._opts_line(s)
        for piece in ("3 concurrent downloads", "qobuz", "AAC: libfdk_aac",
                      "force", "keep FLAC"):
            self.assertIn(piece, line)
        s["to"] = "m4a"
        self.assertIn("AAC: libfdk_aac", tui._opts_line(s))
        s["to"] = "flac"
        self.assertNotIn("AAC:", tui._opts_line(s))

    def test_onoff(self):
        self.assertEqual(tui._onoff(True), "yes")
        self.assertEqual(tui._onoff(False), "no")


class AskTests(unittest.TestCase):
    def _questionary(self, value):
        q = mock.Mock()
        q.text.return_value.ask.return_value = value
        return q

    def test_ask_text_strips_and_maps_none(self):
        q = self._questionary("  hello  ")
        self.assertEqual(tui._ask_text(q, "msg"), "hello")
        q.text.assert_called_once_with("msg", instruction="", default="")
        self.assertEqual(tui._ask_text(self._questionary(None), "m"), "")

    def test_ask_limit(self):
        for value, expected in (("0", 0), ("12", 12), ("", None),
                                (None, None), ("x", None)):
            with self.subTest(value=value):
                self.assertEqual(tui._ask_limit(self._questionary(value)), expected)


class IsattyTests(unittest.TestCase):
    def test_isatty_variants(self):
        self.assertTrue(tui._isatty(types.SimpleNamespace(isatty=lambda: True)))
        self.assertFalse(tui._isatty(types.SimpleNamespace(isatty=lambda: False)))
        self.assertFalse(tui._isatty(object()))
        self.assertFalse(tui._isatty(None))


class FirstRunTests(unittest.TestCase):
    def test_is_first_run(self):
        d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, d, ignore_errors=True)
        cfg = os.path.join(d, "config.json")
        clr = os.path.join(d, "clearance.json")
        with mock.patch.object(tui.paths, "CONFIG_PATH", cfg), \
                mock.patch.object(tui.paths, "CLEARANCE_PATH", clr):
            self.assertTrue(tui._is_first_run())
            with open(cfg, "w", encoding="utf-8") as fh:
                fh.write("{}")
            self.assertFalse(tui._is_first_run())
            os.remove(cfg)
            with open(clr, "w", encoding="utf-8") as fh:
                fh.write("{}")
            self.assertFalse(tui._is_first_run())


class YtmusicPlaylistPickerTests(unittest.TestCase):
    ROWS = [
        {"title": "Chill Mix", "playlist_id": "PLchill123"},
        {"title": "Rock Classics", "playlist_id": "PLrock456"},
        {"title": "Focus Flow", "playlist_id": "PLfocus789"},
    ]
    S = {"service": "qobuz", "jobs": 3, "to": None, "bitrate": None,
         "force": False, "keep_orig": False, "aac_encoder": "aac",
         "ytmusic_discovery": "both"}

    @staticmethod
    def _q(text=(), select=()):
        q = mock.Mock()
        t, s = iter(text), iter(select)
        q.text.return_value.ask.side_effect = lambda: next(t, "")
        q.select.return_value.ask.side_effect = lambda: next(s, None)
        return q

    def _run_action(self, select, text):
        q = self._q(text=text, select=select)
        console, cli = mock.Mock(), mock.Mock()
        with mock.patch.object(tui.ytmusic, "library_playlists",
                               return_value=self.ROWS), \
             mock.patch.object(tui.ytmusic, "auth_configured", return_value=True), \
             mock.patch.object(tui.ytmusic, "auth_path", return_value="/tmp/auth.json"), \
             mock.patch.object(tui.ytmusic, "playlist_items",
                               return_value=("Picked", [{"query": "x"}])), \
             mock.patch.object(tui.paths, "default_music_dir",
                               return_value="/tmp/music"):
            ran = tui._ytmusic_action(dict(self.S), console, cli, q)
        return ran, console, cli, q

    def test_choices_hide_ids(self):
        from questionary import Choice
        choices = tui._yt_playlist_choices(Choice, self.ROWS)
        self.assertEqual([c.title for c in choices],
                         ["Chill Mix", "Rock Classics", "Focus Flow"])
        self.assertEqual([c.value for c in choices],
                         ["PLchill123", "PLrock456", "PLfocus789"])
        for c in choices:
            self.assertNotIn(c.value, c.title)

    def test_pick_returns_hidden_id(self):
        self.assertEqual(tui._yt_pick_playlist(self._q(select=["PLrock456"]),
                                               self.ROWS, "Pick:"), "PLrock456")

    def test_pick_back_or_cancel_returns_none(self):
        for value in ("back", None):
            with self.subTest(value=value):
                self.assertIsNone(tui._yt_pick_playlist(self._q(select=[value]),
                                                        self.ROWS, "Pick:"))

    def test_search_case_insensitive_and_search_again(self):
        console = mock.Mock()
        q = self._q(text=["rock", "focus"], select=["again", "PLfocus789"])
        self.assertEqual(tui._yt_search_my_playlists(q, self.ROWS, console),
                         "PLfocus789")

    def test_search_no_match_then_retry(self):
        console = mock.Mock()
        q = self._q(text=["zzz", "rock"], select=["PLrock456"])
        self.assertEqual(tui._yt_search_my_playlists(q, self.ROWS, console),
                         "PLrock456")
        console.print.assert_called()

    def test_search_empty_query_or_back_returns_none(self):
        console = mock.Mock()
        self.assertIsNone(tui._yt_search_my_playlists(
            self._q(text=[""]), self.ROWS, console))
        self.assertIsNone(tui._yt_search_my_playlists(
            self._q(text=["rock"], select=["back"]), self.ROWS, console))

    def test_download_by_id_uses_hidden_id(self):
        dl = mock.Mock()
        with mock.patch.object(tui.ytmusic, "playlist_items",
                               return_value=("Chill Mix", [{"query": "x"}])) as pi:
            self.assertTrue(tui._yt_download_playlist_id("PLchill123", dl,
                                                         self._q(text=["10"])))
        pi.assert_called_once_with("PLchill123", limit=10)
        self.assertEqual(dl.call_args[0][2], "ytmusic://playlist/PLchill123")

    def test_download_by_id_cancel_skips_download(self):
        dl = mock.Mock()
        with mock.patch.object(tui.ytmusic, "playlist_items") as pi:
            self.assertFalse(tui._yt_download_playlist_id("PLchill123", dl,
                                                          self._q(text=[""])))
        pi.assert_not_called()
        dl.assert_not_called()

    def test_action_playlists_hides_ids_and_downloads(self):
        ran, console, cli, q = self._run_action(
            select=["playlists", "PLrock456"], text=["0"])
        self.assertTrue(ran)
        self.assertGreaterEqual(q.select.call_count, 2)
        printed = " ".join(str(c.args[0]) for c in console.print.call_args_list
                           if c.args)
        for row in self.ROWS:
            self.assertNotIn(row["playlist_id"], printed)
        self.assertEqual(cli._ytmusic_download.call_args[0][2],
                         "ytmusic://playlist/PLrock456")

    def test_action_playlist_search_downloads(self):
        ran, console, cli, q = self._run_action(
            select=["playlist", "search", "PLfocus789"], text=["focus", "0"])
        self.assertTrue(ran)
        self.assertEqual(q.select.call_count, 3)
        self.assertEqual(cli._ytmusic_download.call_args[0][2],
                         "ytmusic://playlist/PLfocus789")


if __name__ == "__main__":
    unittest.main()
