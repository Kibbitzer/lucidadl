from lucidadl.transcode import build_cmd


def test_build_cmd_aac_default_encoder():
    cmd = build_cmd("ffmpeg", "in.flac", "out.m4a", "m4a", "256k")
    assert cmd[0] == "ffmpeg"
    assert "-c:a" in cmd
    i = cmd.index("-c:a")
    assert cmd[i + 1] == "aac"
    assert cmd[cmd.index("-b:a") + 1] == "256k"
    assert cmd[-1] == "out.m4a"


def test_build_cmd_aac_libfdk_encoder():
    cmd = build_cmd("ffmpeg", "in.flac", "out.m4a", "m4a", "256k", aac_encoder="libfdk_aac")
    i = cmd.index("-c:a")
    assert cmd[i + 1] == "libfdk_aac"
    assert cmd[cmd.index("-b:a") + 1] == "256k"


def test_build_cmd_aac_format_alias():
    cmd = build_cmd("ffmpeg", "in.flac", "out.aac", "aac", None, aac_encoder="libfdk_aac")
    i = cmd.index("-c:a")
    assert cmd[i + 1] == "libfdk_aac"
    # default bitrate preserved
    assert cmd[cmd.index("-b:a") + 1] == "256k"


import os
import shutil
import tempfile
import unittest
from unittest import mock

from lucidadl import transcode


class TranscodeEnvTests(unittest.TestCase):
    def test_ffmpeg_exe_override(self):
        with mock.patch.dict(os.environ, {"LUCIDADL_FFMPEG": "  /opt/bin/ffmpeg  "}):
            self.assertEqual(transcode.ffmpeg_exe(), "/opt/bin/ffmpeg")

    def test_available(self):
        with mock.patch.object(transcode, "ffmpeg_exe", return_value="ffmpeg"), \
             mock.patch("lucidadl.transcode.subprocess.run") as run:
            run.return_value = mock.Mock(returncode=0)
            self.assertTrue(transcode.available())
            run.return_value = mock.Mock(returncode=1)
            self.assertFalse(transcode.available())
            run.side_effect = Exception("boom")
            self.assertFalse(transcode.available())

    def test_encoder_available(self):
        with mock.patch.object(transcode, "ffmpeg_exe", return_value="ffmpeg"), \
             mock.patch("lucidadl.transcode.subprocess.run") as run:
            run.return_value = mock.Mock(returncode=0,
                                         stdout=" V..... libfdk_aac  FDK AAC encoder\n", stderr="")
            self.assertTrue(transcode.encoder_available("libfdk_aac"))
            run.return_value = mock.Mock(returncode=0,
                                         stdout=" V..... aac  native encoder\n", stderr="")
            self.assertFalse(transcode.encoder_available("libfdk_aac"))
            run.return_value = mock.Mock(returncode=1,
                                         stdout=" V..... libfdk_aac  FDK AAC\n", stderr="")
            self.assertFalse(transcode.encoder_available("libfdk_aac"))
            run.side_effect = Exception("boom")
            self.assertFalse(transcode.encoder_available("libfdk_aac"))

    def test_norm_bitrate(self):
        cases = [("192", "192k"), ("192k", "192k"), (" 320K ", "320k"),
                 ("", None), (None, None), ("   ", ""), ("1.5M", "1.5m")]
        for raw, expected in cases:
            with self.subTest(raw=raw):
                self.assertEqual(transcode.norm_bitrate(raw), expected)


class TranscodeBuildCmdTests(unittest.TestCase):
    def _build(self, fmt, bitrate=None, aac_encoder="aac"):
        return transcode.build_cmd("ff", "in.flac", "out.m4a", fmt, bitrate,
                                   aac_encoder=aac_encoder)

    @staticmethod
    def _codec(cmd):
        return cmd[cmd.index("-c:a") + 1]

    @staticmethod
    def _bitrate(cmd):
        return cmd[cmd.index("-b:a") + 1] if "-b:a" in cmd else None

    def test_base_prefix_and_dst_last(self):
        cmd = self._build("mp3")
        prefix = ["ff", "-hide_banner", "-loglevel", "error", "-y", "-i", "in.flac",
                  "-map_metadata", "0"]
        self.assertEqual(cmd[:len(prefix)], prefix)
        self.assertEqual(cmd[-1], "out.m4a")

    def test_format_defaults(self):
        self.assertEqual(self._codec(self._build("mp3")), "libmp3lame")
        self.assertEqual(self._bitrate(self._build("mp3")), "320k")
        for fmt in ("aac", "m4a"):
            cmd = self._build(fmt)
            self.assertEqual(self._codec(cmd), "aac")
            self.assertEqual(self._bitrate(cmd), "256k")
        self.assertEqual(self._codec(self._build("aac", aac_encoder="libfdk_aac")),
                         "libfdk_aac")
        self.assertEqual(self._codec(self._build("opus")), "libopus")
        self.assertEqual(self._bitrate(self._build("opus")), "192k")
        ogg = self._build("ogg")
        self.assertEqual(self._codec(ogg), "libvorbis")
        self.assertEqual(ogg[ogg.index("-q:a") + 1], "6")
        self.assertNotIn("-b:a", ogg)
        ogg_b = self._build("ogg", "128k")
        self.assertEqual(ogg_b[ogg_b.index("-b:a") + 1], "128k")
        self.assertNotIn("-q:a", ogg_b)
        vorbis = self._build("vorbis")
        self.assertEqual(self._codec(vorbis), "libvorbis")
        self.assertIn("-q:a", vorbis)
        self.assertEqual(self._codec(self._build("flac")), "flac")
        self.assertEqual(self._codec(self._build("wav")), "pcm_s16le")

    def test_unknown_format_raises(self):
        with self.assertRaises(ValueError):
            self._build("xyz")


class TranscodeRunTests(unittest.TestCase):
    def _src(self, suffix=".flac"):
        d = tempfile.mkdtemp(prefix="lucidadl-transcode-")
        self.addCleanup(shutil.rmtree, d, ignore_errors=True)
        p = os.path.join(d, "song" + suffix)
        with open(p, "wb") as f:
            f.write(b"x")
        return p

    def test_already_target_returns_src(self):
        with mock.patch("lucidadl.transcode.subprocess.run") as run:
            src = "/tmp/song.mp3"
            self.assertEqual(transcode.transcode(src, "mp3"), src)
            run.assert_not_called()

    def test_unknown_format_raises(self):
        with self.assertRaises(ValueError):
            transcode.transcode("song.flac", "xyz")

    def test_success_returns_dst_and_removes_src(self):
        src = self._src(".flac")
        dst = os.path.splitext(src)[0] + ".mp3"
        with mock.patch.object(transcode, "ffmpeg_exe", return_value="ffmpeg"), \
             mock.patch("lucidadl.transcode.subprocess.run") as run:
            run.return_value = mock.Mock(returncode=0, stderr="")
            result = transcode.transcode(src, "mp3")
        self.assertEqual(result, dst)
        self.assertFalse(os.path.exists(src))

    def test_keep_original(self):
        src = self._src(".flac")
        with mock.patch.object(transcode, "ffmpeg_exe", return_value="ffmpeg"), \
             mock.patch("lucidadl.transcode.subprocess.run") as run:
            run.return_value = mock.Mock(returncode=0, stderr="")
            result = transcode.transcode(src, "mp3", keep_original=True)
        self.assertEqual(result, os.path.splitext(src)[0] + ".mp3")
        self.assertTrue(os.path.exists(src))

    def test_nonzero_removes_partial_dst_and_raises(self):
        src = self._src(".flac")
        dst = os.path.splitext(src)[0] + ".mp3"
        with open(dst, "wb") as f:
            f.write(b"partial")
        with mock.patch.object(transcode, "ffmpeg_exe", return_value="ffmpeg"), \
             mock.patch("lucidadl.transcode.subprocess.run") as run:
            run.return_value = mock.Mock(returncode=1, stderr="ffmpeg kaput")
            with self.assertRaises(RuntimeError):
                transcode.transcode(src, "mp3")
        self.assertFalse(os.path.exists(dst))
        self.assertTrue(os.path.exists(src))


if __name__ == "__main__":
    unittest.main()
