import os
import tempfile
import unittest
from unittest import mock

from lucidadl import organize


class OrganizeTemplateTests(unittest.TestCase):
    def test_default_album_template(self):
        values = organize._template_values(
            {"albumartist": "Daft Punk", "album": "Discovery", "date": "2001",
             "tracknumber": "01", "title": "Aerodynamic"},
            {},
        )
        parts = organize._render_template(organize.DEFAULT_FOLDER_FORMAT, values)
        self.assertEqual(parts, ["Daft Punk", "2001 - Discovery", "01 - Aerodynamic"])

    def test_empty_year_and_featured_are_cleaned(self):
        values = organize._template_values(
            {"albumartist": "A", "album": "B", "title": "Song"}, {}
        )
        parts = organize._render_template(organize.DEFAULT_FOLDER_FORMAT, values)
        self.assertEqual(parts, ["A", "B", "Song"])

    def test_featured_artist_is_kept_without_quotes(self):
        values = organize._template_values(
            {"albumartist": "A", "album": "B", "date": "2020",
             "tracknumber": "2", "title": "Song"},
            {"featured_artist": "X"},
        )
        parts = organize._render_template(organize.DEFAULT_FOLDER_FORMAT, values)
        self.assertEqual(parts, ["A", "2020 - B", "2 - Song Ft. X"])

    def test_place_file_uses_configured_template(self):
        fmt = "{album-artist}/{year} - {album}/{track-number} - {song-name}"
        root = tempfile.mkdtemp(prefix="lucidadl-template-")
        src = os.path.join(root, "A - Song.flac")
        with open(src, "wb") as handle:
            handle.write(b"x")
        with mock.patch.object(organize.paths, "load_config",
                               return_value={"folder_format": fmt}):
            final = organize.place_file(
                src, root,
                meta={"albumartist": "A", "album": "B", "year": "2020",
                      "tracknumber": "3", "title": "Song"},
            )
        expected = os.path.join(root, "A", "2020 - B", "3 - Song.flac")
        self.assertEqual(final, expected)

    def test_playlist_dir_omits_filename_component(self):
        root = "/music"
        with mock.patch.object(organize.paths, "load_config", return_value={
            "playlist_folder_format": "Lists/{playlist}/{track-number} - {song-name}"
        }):
            self.assertEqual(organize.playlist_dir(root, "My Mix"),
                             os.path.join(root, "Lists", "My Mix"))


if __name__ == "__main__":
    unittest.main()
