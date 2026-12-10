import os
import shutil
import tempfile
import unittest
import zipfile
from unittest import mock

from lucidadl import organize


class OrganizeHelperTests(unittest.TestCase):
    def test_bare_track_number(self):
        cases = [("6/12", "6"), ("06/12", "06"), ("6", None), ("", None), ("a/b", None)]
        for raw, expected in cases:
            with self.subTest(raw=raw):
                self.assertEqual(organize._bare_track_number(raw), expected)

    def test_album_dir(self):
        self.assertEqual(
            organize.album_dir("/m", {"artist": "Tag", "album": "TagAlb"},
                               {"artist": "Meta", "album": "MetaAlb"}),
            os.path.join("/m", "Tag", "TagAlb"))
        self.assertEqual(
            organize.album_dir("/m", {"artist": "", "album": ""},
                               {"artist": "Meta", "album": "MetaAlb"}),
            os.path.join("/m", "Meta", "MetaAlb"))
        self.assertEqual(organize.album_dir("/m", {}, {}),
                         os.path.join("/m", "Unknown Artist", "Unknown Album"))
        self.assertEqual(organize.album_dir("/m", {"artist": "A/B:C", "album": "D?E"}),
                         os.path.join("/m", "A_B_C", "D_E"))

    def test_title_and_ext(self):
        self.assertEqual(organize._title_and_ext("Artist - Filename.flac",
                                                 {"title": "Meta Title"}),
                         ("Meta Title", ".flac"))
        self.assertEqual(organize._title_and_ext("Artist - Filename.flac",
                                                 {"artist": "Artist"}),
                         ("Filename", ".flac"))
        self.assertEqual(organize._title_and_ext(" - Bare.flac", {}), (" - Bare", ".flac"))
        self.assertEqual(
            organize._title_and_ext("Iron Man (2012 - Remaster).mp3", {"artist": "Queen"}),
            ("Iron Man (2012 - Remaster)", ".mp3"))
        self.assertEqual(
            organize._title_and_ext("Artist - Real.flac",
                                    {"title": "Meta Title", "artist": "Artist"},
                                    prefer_meta_title=False),
            ("Real", ".flac"))

    def test_template_values(self):
        v = organize._template_values({"date": "2020-05-17", "artist": "Solo"}, {},
                                      collection="My Mix", track_no="7")
        self.assertEqual(v["year"], "2020")
        self.assertEqual(v["album-artist"], "Solo")
        self.assertEqual(v["playlist"], "My Mix")
        self.assertEqual(v["track-number"], "7")
        self.assertEqual(
            organize._template_values({}, {"featured_artist": "F1"})["featured-artist"], "F1")
        self.assertEqual(
            organize._template_values({}, {"featured-artist": "F2"})["featured-artist"], "F2")

    def test_render_template_cleanup(self):
        v = {"artist": "A  Band", "album-artist": "A Band", "album": "The Album",
             "year": "2020", "track-number": "", "song-name": "Song", "title": "Song",
             "featured-artist": "", "playlist": "Mix", "disc-number": ""}

        def parts(tpl, values=v):
            return organize._render_template(tpl, values)

        self.assertEqual(parts("{artist}/{album}/{song-name}"),
                         ["A Band", "The Album", "Song"])
        self.assertEqual(parts("{track-number} - {song-name}"), ["Song"])
        self.assertEqual(parts("{year} - {album}", {**v, "year": ""}), ["The Album"])
        self.assertEqual(parts('{song-name} "Ft. {featured-artist}"'), ["Song"])
        self.assertEqual(parts("{song-name} feat. {featured-artist}"), ["Song"])
        self.assertEqual(parts('"{artist}"'), ["A Band"])
        self.assertEqual(parts("..{artist}.."), ["A Band"])
        self.assertEqual(parts(" - {artist} - "), ["A Band"])
        self.assertEqual(parts("{artist}   {album}"), ["A Band The Album"])
        self.assertEqual(parts("{artist}", {"artist": "A/B:C"}), ["A_B_C"])

    def test_render_folder(self):
        self.assertEqual(organize.render_folder("", {}), "")
        self.assertEqual(organize.render_folder("A/B/{artist}", {"artist": "C"}),
                         os.path.join("A", "B", "C"))

    def test_m3u_title(self):
        cases = [("01 - Castle.mp3", "Castle"), ("Song.flac", "Song"),
                 ("10 - Castle (feat. X).mp3", "Castle (feat. X)"), ("Track.wav", "Track")]
        for fn, expected in cases:
            with self.subTest(fn=fn):
                self.assertEqual(organize._m3u_title(fn), expected)

    def test_playlist_sort_key(self):
        names = ["10 - x.mp3", "alpha.flac", "2 - y.mp3"]
        self.assertEqual(sorted(names, key=organize._playlist_sort_key),
                         ["2 - y.mp3", "10 - x.mp3", "alpha.flac"])


class OrganizeConfigTests(unittest.TestCase):
    def test_folder_format(self):
        cases = [({}, organize.DEFAULT_FOLDER_FORMAT),
                 ({"folder_format": ""}, organize.DEFAULT_FOLDER_FORMAT),
                 ({"folder_format": "   "}, organize.DEFAULT_FOLDER_FORMAT),
                 ({"folder_format": "  Custom/{artist}  "}, "Custom/{artist}")]
        for cfg, expected in cases:
            with self.subTest(cfg=cfg), \
                 mock.patch.object(organize.paths, "load_config", return_value=cfg):
                self.assertEqual(organize.folder_format(), expected)

    def test_playlist_folder_format(self):
        cases = [({}, organize.DEFAULT_PLAYLIST_FOLDER_FORMAT),
                 ({"playlist_folder_format": ""}, organize.DEFAULT_PLAYLIST_FOLDER_FORMAT),
                 ({"playlist_folder_format": "   "},
                  organize.DEFAULT_PLAYLIST_FOLDER_FORMAT),
                 ({"playlist_folder_format": "  Lists/{playlist}  "}, "Lists/{playlist}")]
        for cfg, expected in cases:
            with self.subTest(cfg=cfg), \
                 mock.patch.object(organize.paths, "load_config", return_value=cfg):
                self.assertEqual(organize.playlist_folder_format(), expected)

    def test_playlist_dir(self):
        with mock.patch.object(organize.paths, "load_config", return_value={
                "playlist_folder_format": "Lists/{playlist}/{track-number} - {song-name}"}):
            self.assertEqual(organize.playlist_dir("/m", "My Mix"),
                             os.path.join("/m", "Lists", "My Mix"))
        with mock.patch.object(organize.paths, "load_config", return_value={}):
            self.assertEqual(organize.playlist_dir("/m", "My Mix"),
                             os.path.join("/m", "Playlists", "My Mix"))

    def test_mutagen_available(self):
        with mock.patch.object(organize, "_mutagen", None):
            self.assertFalse(organize.mutagen_available())
        with mock.patch.object(organize, "_mutagen", object()):
            self.assertTrue(organize.mutagen_available())


class OrganizeFileTests(unittest.TestCase):
    def setUp(self):
        rt = mock.patch.object(organize, "read_tags", return_value={})
        rt.start()
        self.addCleanup(rt.stop)
        ft = mock.patch.object(organize, "fix_track_number")
        ft.start()
        self.addCleanup(ft.stop)

    def _tmp(self):
        d = tempfile.mkdtemp(prefix="lucidadl-organize-")
        self.addCleanup(shutil.rmtree, d, ignore_errors=True)
        return d

    @staticmethod
    def _src(base, name="song.flac"):
        p = os.path.join(base, name)
        with open(p, "wb") as f:
            f.write(b"x")
        return p

    def _cfg(self, mapping):
        p = mock.patch.object(organize.paths, "load_config", return_value=mapping)
        p.start()
        self.addCleanup(p.stop)

    def test_write_m3u8(self):
        d = self._tmp()
        for fn in ("02 - b.mp3", "01 - a.flac", "cover.jpg"):
            with open(os.path.join(d, fn), "wb") as f:
                f.write(b"x")
        result = organize.write_m3u8(d)
        self.assertTrue(result.endswith(".m3u8"))
        self.assertTrue(os.path.isfile(result))
        with open(result, encoding="utf-8") as f:
            lines = f.read().splitlines()
        self.assertEqual(lines[0], "#EXTM3U")
        self.assertIn("#EXTINF:-1,a", lines)
        self.assertIn("#EXTINF:-1,b", lines)
        audio = [l for l in lines if l and not l.startswith("#")]
        self.assertEqual(audio, ["01 - a.flac", "02 - b.mp3"])
        self.assertIsNone(organize.write_m3u8(self._tmp()))
        self.assertIsNone(organize.write_m3u8(os.path.join(d, "01 - a.flac")))

    def test_write_playlist_m3u(self):
        d = self._tmp()
        with open(os.path.join(d, "01 - a.mp3"), "wb") as f:
            f.write(b"x")
        with mock.patch.object(organize, "playlist_dir", return_value=d):
            result = organize.write_playlist_m3u("/music", "My Mix")
        self.assertTrue(result.endswith(".m3u8"))
        self.assertTrue(os.path.isfile(result))

    def test_place_file_playlist_mode(self):
        base = self._tmp()
        root = os.path.join(base, "music")
        src = self._src(base, "s.flac")
        self._cfg({"playlist_folder_format":
                   "Playlists/{playlist}/{track-number} - {song-name}"})
        final = organize.place_file(src, root, collection="My Mix",
                                    meta={"title": "Song", "artist": "A", "album": "B"},
                                    track_no="5")
        self.assertEqual(final, os.path.join(root, "Playlists", "My Mix", "5 - Song.flac"))
        self.assertTrue(os.path.isfile(final))

    def test_place_file_collision(self):
        base = self._tmp()
        root = os.path.join(base, "music")
        self._cfg({"folder_format": "{album-artist}/{album}/{song-name}"})
        meta = {"title": "Song", "artist": "A", "album": "B"}
        f1 = organize.place_file(self._src(base, "s1.flac"), root, meta=meta)
        f2 = organize.place_file(self._src(base, "s2.flac"), root, meta=meta)
        self.assertEqual(os.path.basename(f1), "Song.flac")
        self.assertEqual(os.path.basename(f2), "Song (1).flac")
        self.assertTrue(os.path.isfile(f1) and os.path.isfile(f2))

    def test_place_file_malformed_template_fallback(self):
        base = self._tmp()
        root = os.path.join(base, "music")
        self._cfg({"folder_format": "{song-name}"})
        final = organize.place_file(self._src(base, "s.flac"), root,
                                    meta={"title": "Song", "artist": "A", "album": "B"})
        self.assertEqual(final, os.path.join(root, "A", "B", "Song.flac"))

    def test_place_file_meta_title_as_filename(self):
        base = self._tmp()
        root = os.path.join(base, "music")
        self._cfg({"folder_format": "{album-artist}/{album}/{song-name}"})
        final = organize.place_file(self._src(base, "weird_name.flac"), root,
                                    meta={"title": "Real Song", "artist": "A", "album": "B"})
        self.assertEqual(os.path.basename(final), "Real Song.flac")
        self.assertNotIn("weird_name", final)

    def test_process_download(self):
        base = self._tmp()
        root = os.path.join(base, "music")
        zp = os.path.join(base, "album.zip")
        with zipfile.ZipFile(zp, "w") as z:
            z.writestr("song.wav", b"fake wav")
            z.writestr("cover.png", b"fake png")
        self._cfg({"folder_format": "{album-artist}/{album}/{song-name}"})
        out = organize.process_download(
            zp, root, meta={"albumartist": "Art", "album": "Alb", "title": "Song"})
        self.assertEqual(len(out), 1)
        self.assertTrue(out[0].endswith(".wav"))
        self.assertTrue(os.path.isfile(out[0]))
        self.assertTrue(os.path.isfile(os.path.join(os.path.dirname(out[0]), "cover.png")))
        self.assertFalse(os.path.exists(zp))


if __name__ == "__main__":
    unittest.main()
