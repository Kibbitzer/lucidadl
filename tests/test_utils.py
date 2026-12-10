import json
import os
import shutil
import tempfile
import unittest

from lucidadl import utils
from lucidadl.models import FailedItem


class SanitizeTests(unittest.TestCase):
    def test_invalid_chars_whitespace_trailing(self):
        self.assertEqual(utils.sanitize('a:b/c?d'), "a_b_c_d")
        self.assertEqual(utils.sanitize("  a   b  "), "a b")
        self.assertEqual(utils.sanitize("Song. "), "Song")
        self.assertEqual(utils.sanitize("Name... "), "Name")

    def test_reserved_names_prefixed(self):
        for name in ("CON", "PRN", "AUX", "NUL", "COM1", "LPT1", "con", "com9"):
            with self.subTest(name=name):
                self.assertEqual(utils.sanitize(name), "_" + name)

    def test_cap_and_empty_fallback(self):
        self.assertEqual(len(utils.sanitize("x" * 300)), 180)
        self.assertEqual(utils.sanitize(""), "untitled")
        self.assertEqual(utils.sanitize("..."), "untitled")
        self.assertEqual(utils.sanitize("", "fb"), "fb")


class SanitizeFilenameTests(unittest.TestCase):
    def test_keeps_flac_when_truncating(self):
        result = utils.sanitize_filename("a" * 300 + ".flac")
        self.assertTrue(result.endswith(".flac"))
        self.assertLessEqual(len(result), 180)

    def test_dotted_titles_intact(self):
        self.assertEqual(utils.sanitize_filename("Song. Extended Version Here"),
                         "Song. Extended Version Here")
        self.assertEqual(utils.sanitize_filename("Mr. Blue Sky"), "Mr. Blue Sky")

    def test_long_name_cap(self):
        self.assertLessEqual(len(utils.sanitize_filename("b" * 300)), 192)

    def test_empty_fallback(self):
        self.assertEqual(utils.sanitize_filename(""), "download")
        self.assertEqual(utils.sanitize_filename("", "fb"), "fb")


class MetaHelpersTests(unittest.TestCase):
    def test_artists_str(self):
        self.assertEqual(utils.artists_str([{"name": "A"}, {"name": "B"}]), "A, B")
        self.assertEqual(utils.artists_str([{"name": ""}, {"name": "C"}]), "C")
        self.assertEqual(utils.artists_str([]), "Unknown Artist")
        self.assertEqual(utils.artists_str(None), "Unknown Artist")

    def test_year_of(self):
        self.assertIsNone(utils.year_of(None))
        self.assertIsNone(utils.year_of(""))
        self.assertEqual(utils.year_of("2020-01-02T00:00:00Z"), "2020")
        self.assertIsNone(utils.year_of("not a year"))


class StateTests(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.dir, ignore_errors=True)
        self.state_path = os.path.join(self.dir, "state.json")

    def _file(self, name="track.flac"):
        path = os.path.join(self.dir, name)
        with open(path, "w", encoding="utf-8") as fh:
            fh.write("x")
        return path

    def test_add_has_present_file(self):
        real = self._file()
        state = utils.State(self.state_path)
        state.add("url", real)
        self.assertTrue(state.has("url"))

    def test_deleting_file_makes_has_false(self):
        real = self._file()
        state = utils.State(self.state_path)
        state.add("url", real)
        os.remove(real)
        self.assertFalse(state.has("url"))

    def test_add_writes_json_and_reload_preserves(self):
        real = self._file()
        utils.State(self.state_path).add("url", real)
        self.assertTrue(os.path.exists(self.state_path))
        self.assertTrue(utils.State(self.state_path).has("url"))

    def test_legacy_plain_list_is_url_only(self):
        with open(self.state_path, "w", encoding="utf-8") as fh:
            json.dump({"done": ["u1", "u2"]}, fh)
        state = utils.State(self.state_path)
        self.assertTrue(state.has("u1"))
        self.assertFalse(state.has("u1", under=self.dir))

    def test_corrupt_json_backs_up_and_empties(self):
        with open(self.state_path, "w", encoding="utf-8") as fh:
            fh.write("{not json")
        state = utils.State(self.state_path)
        self.assertEqual(state.done, {})
        self.assertTrue(os.path.exists(self.state_path + ".bad"))

    def test_has_scopes_to_dir(self):
        real = self._file()
        other = os.path.join(self.dir, "other")
        os.makedirs(other)
        state = utils.State(self.state_path)
        state.add("url", real)
        self.assertTrue(state.has("url", under=self.dir))
        self.assertFalse(state.has("url", under=other))

    def test_reserve_twice_then_release(self):
        state = utils.State(self.state_path)
        self.assertTrue(state.reserve("k"))
        self.assertFalse(state.reserve("k"))
        state.release("k")
        self.assertTrue(state.reserve("k"))

    def test_prune(self):
        real = self._file()
        missing = os.path.join(self.dir, "gone1.flac")
        missing2 = os.path.join(self.dir, "gone2.flac")
        with open(self.state_path, "w", encoding="utf-8") as fh:
            json.dump({"done": {"legacy": [], "live": [real, missing],
                                "gone": [missing2]}}, fh)
        state = utils.State(self.state_path)
        self.assertEqual(state.prune(), (2, 1))
        self.assertNotIn("gone", state.done)
        self.assertEqual(state.done["live"], [real])
        self.assertEqual(state.done["legacy"], [])
        self.assertEqual(utils.State(self.state_path).done["live"], [real])


class FailedItemTests(unittest.TestCase):
    def test_defaults(self):
        item = FailedItem("track", "url")
        self.assertEqual((item.collection, item.track_no), ("", ""))

    def test_tuple_unpacking(self):
        item = FailedItem("album", "x", "Coll", "7")
        kind, name, collection, track_no = item
        self.assertEqual((kind, name, collection, track_no),
                         ("album", "x", "Coll", "7"))
        self.assertIsInstance(item, tuple)


if __name__ == "__main__":
    unittest.main()
