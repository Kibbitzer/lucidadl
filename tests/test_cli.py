import os
import shutil
import tempfile
import time
import unittest
from contextlib import ExitStack
from unittest import mock

from click.testing import CliRunner

from lucidadl import cli
from lucidadl.models import FailedItem


class HelpSmokeTests(unittest.TestCase):
    def setUp(self):
        self.runner = CliRunner()

    def test_help(self):
        result = self.runner.invoke(cli.cli, ["--help"])
        self.assertEqual(result.exit_code, 0)
        self.assertIn("track", result.output)
        self.assertIn("ytmusic", result.output)

    def test_version(self):
        result = self.runner.invoke(cli.cli, ["--version"])
        self.assertEqual(result.exit_code, 0)
        self.assertIn("lucidadl 1.4.3", result.output)

    def test_subcommand_help(self):
        for args in (["ytmusic", "--help"], ["ytmusic", "daily", "--help"],
                     ["playlist", "--help"], ["config", "--help"], ["track", "--help"]):
            with self.subTest(args=args):
                result = self.runner.invoke(cli.cli, args)
                self.assertEqual(result.exit_code, 0, result.output)


class UsageErrorSmokeTests(unittest.TestCase):
    def setUp(self):
        self.runner = CliRunner()

    def test_playlist_dry_run_and_check(self):
        result = self.runner.invoke(
            cli.cli, ["playlist", "--dry-run", "--check",
                      "https://open.spotify.com/playlist/x"])
        self.assertEqual(result.exit_code, 2)
        self.assertIn("Choose either --dry-run or --check, not both.", result.output)

    def test_ytmusic_auth_choose_one(self):
        result = self.runner.invoke(cli.cli, ["ytmusic", "auth", "--live", "--paste"])
        self.assertEqual(result.exit_code, 2)
        self.assertIn("Choose one of --headers-file, --auth-file, --from-browser, "
                      "--live, or --paste.", result.output)

    def test_ytmusic_auth_from_browser(self):
        with mock.patch.object(cli.ytmusic, "import_browser_auth",
                               return_value="/tmp/auth.json") as importer:
            result = self.runner.invoke(cli.cli, ["ytmusic", "auth", "--from-browser",
                                                 "chrome"])
        self.assertEqual(result.exit_code, 0, result.output)
        importer.assert_called_once_with("chrome", None, remember=True)
        self.assertIn("auth saved", result.output)
        self.assertIn("/tmp/auth.json", result.output)

    def test_ytmusic_auth_from_browser_is_case_insensitive(self):
        with mock.patch.object(cli.ytmusic, "import_browser_auth",
                               return_value="/tmp/auth.json") as importer:
            result = self.runner.invoke(cli.cli, ["ytmusic", "auth", "--from-browser",
                                                 "Chrome"])
        self.assertEqual(result.exit_code, 0, result.output)
        importer.assert_called_once_with("chrome", None, remember=True)

    def test_ytmusic_auth_from_browser_no_remember(self):
        with mock.patch.object(cli.ytmusic, "import_browser_auth",
                               return_value="/tmp/auth.json") as importer:
            result = self.runner.invoke(cli.cli, ["ytmusic", "auth", "--from-browser",
                                                 "chrome", "--no-remember"])
        self.assertEqual(result.exit_code, 0, result.output)
        importer.assert_called_once_with("chrome", None, remember=False)
        self.assertNotIn("re-read from the browser", result.output)

    def test_ytmusic_auth_browser_profile_needs_from_browser(self):
        result = self.runner.invoke(cli.cli, ["ytmusic", "auth", "--browser-profile",
                                             "/tmp/p"])
        self.assertNotEqual(result.exit_code, 0)
        self.assertIn("--browser-profile requires --from-browser.", result.output)

    def test_ytmusic_auth_from_browser_excludes_paste(self):
        with mock.patch.object(cli.ytmusic, "import_browser_auth") as importer:
            result = self.runner.invoke(cli.cli, ["ytmusic", "auth", "--from-browser",
                                                 "chrome", "--paste"])
        self.assertNotEqual(result.exit_code, 0)
        self.assertIn("Choose one of --headers-file, --auth-file, --from-browser, "
                      "--live, or --paste.", result.output)
        importer.assert_not_called()


class ReadHelpersTests(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.dir, ignore_errors=True)

    def test_read_lines(self):
        path = os.path.join(self.dir, "lines.txt")
        with open(path, "w", encoding="utf-8") as fh:
            fh.write("# comment\n\nA - B\n   \nC\n")
        self.assertEqual(cli._read_lines(path), ["A - B", "C"])
        self.assertEqual(cli._read_lines(os.path.join(self.dir, "missing.txt")), [])

    def test_read_failed(self):
        path = os.path.join(self.dir, "failed.txt")
        with open(path, "w", encoding="utf-8") as fh:
            fh.write("# header\n")
            fh.write("track\tA - B\tMy Playlist\t7\n")
            fh.write("album\tSome Album\t\t\n")
            fh.write("Just a plain line\n")
        with mock.patch.object(cli, "FAILED_PATH", path):
            items = cli._read_failed()
        self.assertEqual(items, [
            FailedItem("track", "A - B", "My Playlist", "7"),
            FailedItem("album", "Some Album", "", ""),
            FailedItem("track", "Just a plain line", "", ""),
        ])

    def test_as_failed_item(self):
        f = FailedItem("track", "u", "c", "1")
        self.assertIs(cli._as_failed_item(f), f)
        self.assertEqual(cli._as_failed_item(("album", "X")),
                         FailedItem("album", "X", "", ""))
        self.assertEqual(cli._as_failed_item(["album", "X", "Coll", "5"]),
                         FailedItem("album", "X", "Coll", "5"))
        self.assertEqual(cli._as_failed_item("just a query"),
                         FailedItem("track", "just a query", "", ""))


class PlaylistRunTests(unittest.TestCase):
    def setUp(self):
        patcher = mock.patch.object(cli.paths, "default_music_dir",
                                    return_value="/tmp/music")
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_defaults(self):
        opts = cli._playlist_run_options({})
        self.assertEqual(opts["service"], "qobuz")
        self.assertEqual(opts["downscale"], "original")
        self.assertEqual(opts["jobs"], 3)
        self.assertEqual(opts["out"], "/tmp/music")
        self.assertIs(opts["organize_on"], True)
        self.assertIs(opts["hidden"], False)
        self.assertIs(opts["force"], False)
        self.assertIs(opts["keep_orig"], False)
        self.assertEqual(opts["aac_encoder"], "aac")
        self.assertIsNone(opts["to_fmt"])
        self.assertIsNone(opts["bitrate"])
        self.assertIsNone(opts["country"])

    def test_jobs_clamp(self):
        for value, expected in ((0, 1), (1000, 100), ("x", 3), (-5, 1), (7, 7)):
            with self.subTest(value=value):
                self.assertEqual(
                    cli._playlist_run_options({"options": {"jobs": value}})["jobs"],
                    expected)

    def test_values_pass(self):
        opts = cli._playlist_run_options({"options": {
            "service": "amazon", "country": "US", "downscale": "mp3", "out": "/x",
            "hidden": True, "organize_on": False, "to_fmt": "aac", "bitrate": "256k",
            "keep_orig": True, "force": True, "aac_encoder": "libfdk_aac"}})
        self.assertEqual(opts["service"], "amazon")
        self.assertEqual(opts["out"], "/x")
        self.assertIs(opts["hidden"], True)
        self.assertIs(opts["organize_on"], False)
        self.assertEqual(opts["aac_encoder"], "libfdk_aac")

    def test_pending_playlist_run(self):
        for value, expected in (
            ({"status": "running", "tracks": ["a"]},
             {"status": "running", "tracks": ["a"]}),
            ({"status": "done", "tracks": ["a"]}, {}),
            ({"status": "running", "tracks": []}, {}),
            ({}, {}),
        ):
            with self.subTest(value=value), \
                    mock.patch.object(cli, "_load_playlist_run", return_value=value):
                self.assertEqual(cli._pending_playlist_run(), expected)


class YtmusicItemsTests(unittest.TestCase):
    def test_filters_blank_and_fallback(self):
        items = [
            {"query": "  ", "artist": "A", "title": "T"},
            {"query": "A - Song", "artist": "A", "title": "T"},
            {"query": "A - Two", "artist": "", "song_name": "SN"},
            {"query": "Just Query", "artist": "B"},
        ]
        queries, tracks = cli._ytmusic_items(items)
        self.assertEqual(queries, ["A - Song", "A - Two", "Just Query"])
        self.assertEqual(tracks, [
            {"artist": "A", "title": "T"},
            {"artist": "", "title": "SN"},
            {"artist": "B", "title": "Just Query"},
        ])


class StalePartialsTests(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.dir, ignore_errors=True)

    def test_only_old_staged_part_files(self):
        inc = os.path.join(self.dir, ".incoming")
        mus = os.path.join(self.dir, "Music")
        other = os.path.join(self.dir, "elsewhere")
        for folder in (inc, mus, other):
            os.makedirs(folder)
        old = time.time() - 48 * 3600

        def part(folder, name, mtime=None):
            path = os.path.join(folder, name)
            with open(path, "w", encoding="utf-8") as fh:
                fh.write("x")
            if mtime is not None:
                os.utime(path, (mtime, mtime))
            return path

        old_inc = part(inc, "a.part", old)
        old_mus = part(mus, "b.part", old)
        part(inc, "fresh.part")            # not old enough
        part(other, "outside.part", old)   # outside staging folders
        part(inc, "keep.txt", old)         # not a .part file
        with mock.patch.object(cli.paths, "default_music_dir", return_value=self.dir):
            result = cli._stale_partials(self.dir)
        self.assertEqual(set(result), {old_inc, old_mus})


class MusicHealthTests(unittest.TestCase):
    def test_ready(self):
        d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, d, ignore_errors=True)
        self.assertEqual(cli._music_health(d), (True, "ready"))

    def test_failure(self):
        d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, d, ignore_errors=True)
        path = os.path.join(d, "afile")
        with open(path, "w", encoding="utf-8") as fh:
            fh.write("x")
        ok, detail = cli._music_health(path)  # a file cannot be a directory
        self.assertFalse(ok)
        self.assertTrue(detail)


class ConfigSmokeTests(unittest.TestCase):
    def test_config_folder_format(self):
        d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, d, ignore_errors=True)
        cfg = {"existing": "keep"}
        runner = CliRunner()
        with ExitStack() as stack:
            stack.enter_context(mock.patch.object(cli.paths, "load_config",
                                                  return_value=cfg))
            save = stack.enter_context(mock.patch.object(cli.paths, "save_config"))
            stack.enter_context(mock.patch.object(
                cli.paths, "default_music_dir", return_value=os.path.join(d, "music")))
            stack.enter_context(mock.patch.object(cli.organize, "folder_format",
                                                  return_value="FF"))
            stack.enter_context(mock.patch.object(cli.organize,
                                                  "playlist_folder_format",
                                                  return_value="PFF"))
            stack.enter_context(mock.patch.object(cli.ytmusic, "discovery_mode",
                                                  return_value="both"))
            stack.enter_context(mock.patch.multiple(
                cli.paths,
                DATA_DIR=d,
                STATE_PATH=os.path.join(d, "state.json"),
                LOG_PATH=os.path.join(d, "run.log"),
                FAILED_PATH=os.path.join(d, "failed.txt"),
                PLAYLIST_RUN_PATH=os.path.join(d, "playlist-run.json"),
                CONFIG_PATH=os.path.join(d, "config.json"),
                YTMUSIC_AUTH_PATH=os.path.join(d, "ytmusic_auth.json")))
            result = runner.invoke(cli.cli, ["config", "--folder-format", "X"])
        self.assertEqual(result.exit_code, 0, result.output)
        save.assert_called_once()
        saved = save.call_args[0][0]
        self.assertEqual(saved["folder_format"], "X")
        self.assertEqual(saved["existing"], "keep")


if __name__ == "__main__":
    unittest.main()
