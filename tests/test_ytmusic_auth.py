import contextlib
import hashlib
import http.cookiejar
import io
import json
import os
import shutil
import stat
import sys
import tempfile
import unittest
from unittest import mock

from lucidadl import ytmusic


class YTMusicAuthTests(unittest.TestCase):
    def test_cookie_header_filters_non_google_domains(self):
        header = ytmusic.cookie_header([
            {"name": "SAPISID", "value": "s", "domain": ".youtube.com"},
            {"name": "SID", "value": "x", "domain": ".google.com"},
            {"name": "nope", "value": "1", "domain": "example.com"},
        ])
        self.assertIn("SAPISID=s", header)
        self.assertIn("SID=x", header)
        self.assertNotIn("nope=1", header)

    def test_headers_from_cookies_requires_login_cookie(self):
        with self.assertRaises(ytmusic.YTMusicError):
            ytmusic.headers_from_cookies(
                [{"name": "SOCS", "value": "x", "domain": ".youtube.com"}],
                "UA",
            )

    def test_headers_from_cookies_builds_paste_block(self):
        raw = ytmusic.headers_from_cookies([
            {"name": "__Secure-3PAPISID", "value": "abc", "domain": ".youtube.com"},
            {"name": "PREF", "value": "1", "domain": ".youtube.com"},
        ], "MyAgent/1.0")
        self.assertIn("cookie: __Secure-3PAPISID=abc; PREF=1", raw)
        self.assertIn("x-goog-authuser: 0", raw)
        self.assertIn("user-agent: MyAgent/1.0", raw)
        self.assertIn("origin: https://music.youtube.com", raw)

    def test_normalize_browser_auth_file_adds_authorization(self):
        fd, path = tempfile.mkstemp(suffix=".json")
        os.close(fd)
        try:
            with open(path, "w", encoding="utf-8") as fh:
                json.dump({
                    "cookie": "SAPISID=x; __Secure-3PAPISID=x",
                    "x-goog-authuser": "0",
                }, fh)
            ytmusic._normalize_browser_auth_file(path)
            with open(path, encoding="utf-8") as fh:
                data = json.load(fh)
            self.assertIn("authorization", data)
            self.assertRegex(data["authorization"], r"^SAPISIDHASH \d+_[0-9a-f]{40}$")
            self.assertEqual(data["origin"], "https://music.youtube.com")
            self.assertEqual(data["x-origin"], "https://music.youtube.com")
        finally:
            os.remove(path)

    def test_normalize_browser_auth_file_no_sapisid_no_authorization(self):
        fd, path = tempfile.mkstemp(suffix=".json")
        os.close(fd)
        try:
            with open(path, "w", encoding="utf-8") as fh:
                json.dump({"cookie": "SOCS=CAI; PREF=1", "x-goog-authuser": "0"}, fh)
            ytmusic._normalize_browser_auth_file(path)
            with open(path, encoding="utf-8") as fh:
                data = json.load(fh)
            self.assertNotIn("authorization", data)
        finally:
            os.remove(path)

    def test_pick_sapisid_preference(self):
        self.assertEqual(
            ytmusic._pick_sapisid(
                "SAPISID=s; __Secure-3PAPISID=three; __Secure-1PAPISID=one"
            ),
            "three",
        )
        self.assertEqual(
            ytmusic._pick_sapisid("SAPISID=s; __Secure-1PAPISID=one"), "s"
        )
        self.assertIsNone(ytmusic._pick_sapisid("SOCS=CAI"))

    def test_normalize_browser_auth_file_uses_real_hash_from_3papisid(self):
        fd, path = tempfile.mkstemp(suffix=".json")
        os.close(fd)
        try:
            cookie = "SAPISID=fallback; __Secure-3PAPISID=preferred; __Secure-1PAPISID=other"
            with open(path, "w", encoding="utf-8") as fh:
                json.dump({"cookie": cookie, "x-goog-authuser": "0"}, fh)
            with mock.patch.object(ytmusic, "time") as fake_time:
                fake_time.time.return_value = 1_700_000_000
                ytmusic._normalize_browser_auth_file(path)
            with open(path, encoding="utf-8") as fh:
                data = json.load(fh)
            digest = hashlib.sha1(
                b"1700000000 preferred https://music.youtube.com"
            ).hexdigest()
            self.assertEqual(
                data["authorization"], f"SAPISIDHASH 1700000000_{digest}"
            )
        finally:
            os.remove(path)

    def test_normalize_browser_auth_file_keeps_oauth_json(self):
        fd, path = tempfile.mkstemp(suffix=".json")
        os.close(fd)
        try:
            original = {
                "access_token": "a", "refresh_token": "r", "expires_at": 1,
                "expires_in": 1, "scope": "s", "token_type": "Bearer",
            }
            with open(path, "w", encoding="utf-8") as fh:
                json.dump(original, fh)
            ytmusic._normalize_browser_auth_file(path)
            with open(path, encoding="utf-8") as fh:
                data = json.load(fh)
            self.assertNotIn("authorization", data)
        finally:
            os.remove(path)


# Chrome DevTools "view source" request headers: alternating name/value lines.
VIEW_SOURCE_HEADERS = """\
:authority
music.youtube.com
:method
POST
:path
/youtubei/v1/browse
:scheme
https
accept
*/*
authorization
SAPISIDHASH 1700000000_abcdef
content-type
application/json
cookie
HSID=aaa; SSID=bbb; SAPISID=ccc; __Secure-3PAPISID=ddd
origin
https://music.youtube.com
user-agent
Mozilla/5.0 (X11; Linux x86_64)
x-goog-authuser
0
"""


class ViewSourceAuthTests(unittest.TestCase):
    def test_parse_view_source_converts_alternating_lines(self):
        block = ytmusic.parse_auth_input(VIEW_SOURCE_HEADERS)
        self.assertIn(
            "cookie: HSID=aaa; SSID=bbb; SAPISID=ccc; __Secure-3PAPISID=ddd",
            block,
        )
        self.assertIn("authorization: SAPISIDHASH 1700000000_abcdef", block)
        self.assertIn("user-agent: Mozilla/5.0 (X11; Linux x86_64)", block)

    def test_parse_view_source_ignores_pseudo_headers(self):
        block = ytmusic.parse_auth_input(VIEW_SOURCE_HEADERS)
        # Four pseudo-headers are dropped; only the seven real headers remain.
        self.assertEqual(len(block.splitlines()), 7)
        for pseudo in (":authority", ":method", ":path", ":scheme"):
            self.assertNotIn(pseudo, block)
        self.assertNotIn("POST", block)
        self.assertNotIn("/youtubei/v1/browse", block)
        for line in block.splitlines():
            self.assertFalse(line.startswith(":"))

    def test_parse_view_source_direct(self):
        self.assertIsNotNone(ytmusic._parse_view_source(VIEW_SOURCE_HEADERS))

    def test_parse_view_source_rejects_arbitrary_text(self):
        self.assertIsNone(ytmusic._parse_view_source("hello\nworld\nfoo\nbar"))

    def test_parse_view_source_rejects_odd_line_count(self):
        self.assertIsNone(ytmusic._parse_view_source("cookie\nabc\nleftover"))

    def test_parse_auth_input_leaves_raw_headers_untouched(self):
        raw = "cookie: HSID=aaa; SAPISID=ccc\nauthorization: SAPISIDHASH 1_abc"
        self.assertEqual(ytmusic.parse_auth_input(raw), raw)

    def test_save_auth_headers_passes_converted_block_to_setup(self):
        fd, path = tempfile.mkstemp(suffix=".json")
        os.close(fd)
        try:
            captured = {}

            def fake_setup(filepath=None, headers_raw=None):
                captured["raw"] = headers_raw

            with mock.patch.object(ytmusic, "auth_path", return_value=path), \
                    mock.patch.object(ytmusic, "available", return_value=True), \
                    mock.patch.object(ytmusic, "_normalize_browser_auth_file"), \
                    mock.patch("ytmusicapi.setup", side_effect=fake_setup):
                ytmusic.save_auth_headers(VIEW_SOURCE_HEADERS)
            self.assertIn("cookie: HSID=aaa", captured["raw"])
            self.assertIn("authorization: SAPISIDHASH", captured["raw"])
            self.assertNotIn(":authority", captured["raw"])
        finally:
            os.remove(path)


# Chrome's translated/decoded "view source" dumps append a junk block
# ("Decodificados:" → indented "  // ativo" comment lines) to pasted headers.
DECODED_JUNK = "Decodificados:\n  // ativo\n  // traduzido\n"


class DecodedJunkAuthTests(unittest.TestCase):
    def test_parse_auth_input_ignores_decoded_junk(self):
        block = ytmusic.parse_auth_input(VIEW_SOURCE_HEADERS + DECODED_JUNK)
        self.assertIn(
            "cookie: HSID=aaa; SSID=bbb; SAPISID=ccc; __Secure-3PAPISID=ddd",
            block,
        )
        self.assertIn("authorization: SAPISIDHASH 1700000000_abcdef", block)
        for junk in ("Decodificados", "// ativo", "ativo", "traduzido"):
            self.assertNotIn(junk, block)
        # No junk line survives as a (malformed) header name.
        for line in block.splitlines():
            self.assertFalse(line[:1].isspace(), line)
            self.assertFalse(line.startswith("//"), line)
            self.assertIn(":", line)

    def test_parse_view_source_strips_interleaved_junk(self):
        text = ("cookie\nHSID=aaa; SAPISID=ccc\n" + DECODED_JUNK
                + "authorization\nSAPISIDHASH 1_abc\n")
        self.assertEqual(
            ytmusic._parse_view_source(text),
            "cookie: HSID=aaa; SAPISID=ccc\nauthorization: SAPISIDHASH 1_abc",
        )

    def test_raw_headers_with_junk_keep_only_headers(self):
        raw = ("cookie: HSID=aaa; SAPISID=ccc\n"
               "authorization: SAPISIDHASH 1_abc\n" + DECODED_JUNK)
        block = ytmusic.parse_auth_input(raw)
        self.assertIn("cookie: HSID=aaa; SAPISID=ccc", block)
        self.assertIn("authorization: SAPISIDHASH 1_abc", block)
        self.assertNotIn("// ativo", block)
        self.assertNotIn("Decodificados", block)

    def test_clean_header_lines_keeps_accept_wildcard_value(self):
        # "*/*" is a valid Accept value, not a comment to drop.
        self.assertEqual(ytmusic._clean_header_lines("accept\n*/*\n"),
                         ["accept", "*/*"])

    def test_save_auth_headers_ignores_decoded_junk(self):
        fd, path = tempfile.mkstemp(suffix=".json")
        os.close(fd)
        try:
            captured = {}

            def fake_setup(filepath=None, headers_raw=None):
                captured["raw"] = headers_raw

            with mock.patch.object(ytmusic, "auth_path", return_value=path), \
                    mock.patch.object(ytmusic, "available", return_value=True), \
                    mock.patch.object(ytmusic, "_normalize_browser_auth_file"), \
                    mock.patch("ytmusicapi.setup", side_effect=fake_setup):
                ytmusic.save_auth_headers(VIEW_SOURCE_HEADERS + DECODED_JUNK)
            self.assertIn("cookie: HSID=aaa", captured["raw"])
            self.assertNotIn("// ativo", captured["raw"])
            self.assertNotIn("Decodificados", captured["raw"])
        finally:
            os.remove(path)


class SignedOutErrorTests(unittest.TestCase):
    def test_wrap_api_error_detects_parse_failure(self):
        for message in ("Unable to find 'contents' in response",
                        "Sign in to confirm", "Server returned HTTP 401",
                        "Invalid header detected"):
            with self.subTest(message=message):
                err = ytmusic._wrap_api_error("read liked songs", Exception(message))
                self.assertEqual(str(err), ytmusic._SIGNED_OUT_MESSAGE)

    def test_wrap_api_error_keeps_real_errors(self):
        err = ytmusic._wrap_api_error("read liked songs", Exception("connection reset"))
        self.assertIn("could not read liked songs: connection reset", str(err))

    def test_library_playlists_empty_signed_out(self):
        api = mock.Mock()
        api.get_library_playlists.return_value = []
        api.get_account_info.side_effect = Exception("Unable to find 'contents'")
        with mock.patch.object(ytmusic, "_api", return_value=api), \
                self.assertRaises(ytmusic.YTMusicError) as ctx:
            ytmusic.library_playlists()
        self.assertEqual(str(ctx.exception), ytmusic._SIGNED_OUT_MESSAGE)

    def test_library_playlists_real_empty(self):
        api = mock.Mock()
        api.get_library_playlists.return_value = []
        api.get_account_info.return_value = {"accountName": "me"}
        with mock.patch.object(ytmusic, "_api", return_value=api):
            self.assertEqual(ytmusic.library_playlists(), [])

    def test_verify_auth_reports_signed_out_actionably(self):
        api = mock.Mock()
        api.get_account_info.side_effect = Exception("Unable to find 'accountName'")
        api.get_library_playlists.side_effect = Exception("Unable to find 'contents'")
        with mock.patch.object(ytmusic, "_api", return_value=api), \
                self.assertRaises(ytmusic.YTMusicError) as ctx:
            ytmusic.verify_auth()
        self.assertIn("lucida ytmusic auth", str(ctx.exception))

    def test_verify_auth_empty_playlists_is_signed_out(self):
        api = mock.Mock()
        api.get_account_info.side_effect = Exception("Unable to find 'accountName'")
        api.get_library_playlists.return_value = []
        with mock.patch.object(ytmusic, "_api", return_value=api), \
                self.assertRaises(ytmusic.YTMusicError) as ctx:
            ytmusic.verify_auth()
        self.assertIn("lucida ytmusic auth", str(ctx.exception))
        api.get_library_playlists.assert_called_once_with(limit=1)

    def test_verify_auth_nonempty_playlists_ok(self):
        api = mock.Mock()
        api.get_account_info.side_effect = Exception("Unable to find 'accountName'")
        api.get_library_playlists.return_value = [
            {"playlistId": "PL1", "title": "My Mix"},
        ]
        with mock.patch.object(ytmusic, "_api", return_value=api):
            ytmusic.verify_auth()
        api.get_library_playlists.assert_called_once_with(limit=1)

    def test_verify_auth_account_info_ok_short_circuits(self):
        api = mock.Mock()
        api.get_account_info.return_value = {"accountName": "me"}
        with mock.patch.object(ytmusic, "_api", return_value=api):
            ytmusic.verify_auth()
        api.get_library_playlists.assert_not_called()


class BrowserCookieImportTests(unittest.TestCase):
    """Offline tests for browser cookie import: no browser, no network."""

    @staticmethod
    def _cookie(name, value, domain, path="/", secure=False, expires=None):
        return http.cookiejar.Cookie(
            version=0, name=name, value=value, port=None, port_specified=False,
            domain=domain, domain_specified=True,
            domain_initial_dot=domain.startswith("."),
            path=path, path_specified=True, secure=secure, expires=expires,
            discard=True, comment=None, comment_url=None, rest={}, rfc2109=False,
        )

    def test_cookie_dicts_maps_jar_entries(self):
        jar = [
            self._cookie("SAPISID", "s", ".youtube.com"),
            self._cookie("SID", "x", ".google.com", secure=True),
        ]
        self.assertEqual(ytmusic._cookie_dicts(jar), [
            {"name": "SAPISID", "value": "s", "domain": ".youtube.com",
             "path": "/", "secure": False},
            {"name": "SID", "value": "x", "domain": ".google.com",
             "path": "/", "secure": True},
        ])

    def test_cookie_dicts_skips_incomplete_cookies(self):
        broken = self._cookie("SID", "x", ".google.com")
        broken.value = None
        jar = [broken, self._cookie("SAPISID", "s", ".youtube.com")]
        items = ytmusic._cookie_dicts(jar)
        self.assertEqual([item["name"] for item in items], ["SAPISID"])

    def test_extract_browser_cookies_reads_youtube_and_google(self):
        jar = [
            self._cookie("SAPISID", "s", ".youtube.com"),
            self._cookie("__Secure-3PAPISID", "s3", ".youtube.com"),
            self._cookie("SID", "x", ".google.com"),
        ]
        with mock.patch("yt_dlp.cookies.extract_cookies_from_browser",
                        return_value=jar) as extract:
            items = ytmusic._extract_browser_cookies("chrome")
        extract.assert_called_once_with("chrome", profile=None)
        self.assertEqual({item["domain"] for item in items},
                         {".youtube.com", ".google.com"})

    def test_extract_browser_cookies_unknown_browser(self):
        with self.assertRaises(ytmusic.YTMusicError) as ctx:
            ytmusic._extract_browser_cookies("netscape")
        message = str(ctx.exception)
        for choice in ytmusic.BROWSER_CHOICES:
            self.assertIn(choice, message)

    def test_extract_browser_cookies_requires_yt_dlp(self):
        with mock.patch.dict(sys.modules, {"yt_dlp": None, "yt_dlp.cookies": None}), \
                self.assertRaises(ytmusic.YTMusicError) as ctx:
            ytmusic._extract_browser_cookies("chrome")
        message = str(ctx.exception)
        self.assertIn("yt-dlp", message)
        self.assertIn("pip install", message)

    def test_extract_browser_cookies_alias_uses_yt_dlp_name(self):
        with mock.patch("yt_dlp.cookies.extract_cookies_from_browser",
                        return_value=[]) as extract:
            ytmusic._extract_browser_cookies("zen", "/tmp/profile")
        extract.assert_called_once_with("firefox", profile="/tmp/profile")

    def test_extract_browser_cookies_alias_without_profile_fails(self):
        with mock.patch.object(os.path, "isdir", return_value=False), \
                self.assertRaises(ytmusic.YTMusicError) as ctx:
            ytmusic._extract_browser_cookies("zen")
        self.assertIn("--browser-profile", str(ctx.exception))

    def test_extract_browser_cookies_alias_picks_newest_cookies_profile(self):
        directory = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, directory, ignore_errors=True)
        # Stale root is itself a profile dir (cookies.sqlite directly inside).
        stale_root = os.path.join(directory, "dot-zen")
        # Live root is a container of profile subdirs.
        live_root = os.path.join(directory, "config-zen")
        live_profile = os.path.join(live_root, "abc.default")
        os.makedirs(stale_root)
        os.makedirs(live_profile)
        stale_db = os.path.join(stale_root, "cookies.sqlite")
        live_db = os.path.join(live_profile, "cookies.sqlite")
        for path in (stale_db, live_db):
            with open(path, "w", encoding="utf-8") as fh:
                fh.write("db")
        os.utime(stale_db, (1_000_000, 1_000_000))
        os.utime(live_db, (2_000_000, 2_000_000))
        with mock.patch.dict(ytmusic._BROWSER_ALIASES,
                             {"zen": ("firefox", (stale_root, live_root))}), \
                mock.patch("yt_dlp.cookies.extract_cookies_from_browser",
                           return_value=[]) as extract:
            ytmusic._extract_browser_cookies("zen")
        # Pass the live profile dir (parent of the newest cookies.sqlite), not
        # the stale root nor the container root.
        extract.assert_called_once_with("firefox", profile=live_profile)

    def test_import_browser_auth_builds_headers(self):
        cookies = [
            {"name": "SID", "value": "sid", "domain": ".google.com"},
            {"name": "__Secure-3PAPISID", "value": "secret", "domain": ".google.com"},
        ]
        stdout = io.StringIO()
        with mock.patch.object(ytmusic, "available", return_value=True), \
                mock.patch.object(ytmusic, "_extract_browser_cookies",
                                  return_value=cookies), \
                mock.patch.object(ytmusic, "_save_verified_headers",
                                  return_value="/tmp/auth.json") as save, \
                contextlib.redirect_stdout(stdout):
            path = ytmusic.import_browser_auth("chrome")
        self.assertEqual(path, "/tmp/auth.json")
        raw = save.call_args[0][0]
        self.assertIn("cookie: SID=sid; __Secure-3PAPISID=secret", raw)
        self.assertIn("origin: https://music.youtube.com", raw)
        # Cookie values stay out of the terminal.
        self.assertEqual(stdout.getvalue(), "")

    def test_import_browser_auth_requires_secure_3papisid(self):
        cookies = [{"name": "SAPISID", "value": "topsecret", "domain": ".google.com"}]
        with mock.patch.object(ytmusic, "available", return_value=True), \
                mock.patch.object(ytmusic, "_extract_browser_cookies",
                                  return_value=cookies), \
                mock.patch.object(ytmusic, "_save_verified_headers") as save, \
                self.assertRaises(ytmusic.YTMusicError) as ctx:
            ytmusic.import_browser_auth("chrome")
        message = str(ctx.exception)
        self.assertIn("__Secure-3PAPISID", message)
        self.assertNotIn("topsecret", message)
        save.assert_not_called()

    def test_import_browser_auth_without_cookies(self):
        with mock.patch.object(ytmusic, "available", return_value=True), \
                mock.patch.object(ytmusic, "_extract_browser_cookies", return_value=[]), \
                self.assertRaises(ytmusic.YTMusicError) as ctx:
            ytmusic.import_browser_auth("chrome")
        message = str(ctx.exception)
        self.assertIn("no cookies found", message)
        self.assertNotIn("=", message)

    def test_import_browser_auth_requires_ytmusicapi(self):
        with mock.patch.object(ytmusic, "available", return_value=False), \
                self.assertRaises(ytmusic.YTMusicError) as ctx:
            ytmusic.import_browser_auth("chrome")
        self.assertIn("ytmusicapi", str(ctx.exception))

    def test_save_verified_headers_cleans_up_after_failure(self):
        directory = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, directory, ignore_errors=True)
        auth = os.path.join(directory, "ytmusic_auth.json")
        tmp = auth + ".tmp"
        with open(auth, "w", encoding="utf-8") as fh:
            fh.write("original")

        def fake_setup(filepath=None, headers_raw=None):
            with open(filepath, "w", encoding="utf-8") as fh:
                json.dump({"cookie": headers_raw}, fh)

        with mock.patch.object(ytmusic, "auth_path", return_value=auth), \
                mock.patch("ytmusicapi.setup", side_effect=fake_setup), \
                mock.patch.object(ytmusic, "verify_auth",
                                  side_effect=ytmusic.YTMusicError("nope")), \
                self.assertRaises(ytmusic.YTMusicError):
            ytmusic._save_verified_headers("cookie: x")
        self.assertFalse(os.path.exists(tmp))
        with open(auth, encoding="utf-8") as fh:
            self.assertEqual(fh.read(), "original")

    def test_save_verified_headers_wraps_setup_errors(self):
        directory = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, directory, ignore_errors=True)
        auth = os.path.join(directory, "ytmusic_auth.json")
        with mock.patch.object(ytmusic, "auth_path", return_value=auth), \
                mock.patch("ytmusicapi.setup", side_effect=RuntimeError("boom")), \
                self.assertRaises(ytmusic.YTMusicError) as ctx:
            ytmusic._save_verified_headers("cookie: x")
        message = str(ctx.exception)
        self.assertIn("could not save YouTube Music auth", message)
        self.assertIn("boom", message)
        self.assertFalse(os.path.exists(auth + ".tmp"))
        self.assertFalse(os.path.exists(auth))

    def test_save_verified_headers_replaces_atomically(self):
        directory = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, directory, ignore_errors=True)
        auth = os.path.join(directory, "ytmusic_auth.json")

        def fake_setup(filepath=None, headers_raw=None):
            with open(filepath, "w", encoding="utf-8") as fh:
                json.dump({"cookie": headers_raw}, fh)

        with mock.patch.object(ytmusic, "auth_path", return_value=auth), \
                mock.patch("ytmusicapi.setup", side_effect=fake_setup), \
                mock.patch.object(ytmusic, "verify_auth"):
            path = ytmusic._save_verified_headers("cookie: a=1")
        self.assertEqual(path, auth)
        self.assertTrue(os.path.isfile(auth))
        with open(auth, encoding="utf-8") as fh:
            data = json.load(fh)
        self.assertEqual(data["cookie"], "cookie: a=1")
        self.assertFalse(os.path.exists(auth + ".tmp"))
        if os.name == "posix":
            self.assertEqual(stat.S_IMODE(os.stat(auth).st_mode), 0o600)

    def test_extract_browser_cookies_expands_profile(self):
        jar = [self._cookie("__Secure-3PAPISID", "s3", ".youtube.com")]
        with mock.patch.object(ytmusic.os.path, "expanduser",
                               return_value="/home/u/p"), \
                mock.patch("yt_dlp.cookies.extract_cookies_from_browser",
                           return_value=jar) as extract:
            ytmusic._extract_browser_cookies("chrome", "~/p")
        extract.assert_called_once_with("chrome", profile="/home/u/p")

    def test_import_browser_auth_checks_3papisid_before_headers(self):
        cookies = [{"name": "SID", "value": "sid", "domain": ".google.com"}]
        with mock.patch.object(ytmusic, "available", return_value=True), \
                mock.patch.object(ytmusic, "_extract_browser_cookies",
                                  return_value=cookies), \
                mock.patch.object(ytmusic, "headers_from_cookies") as builder, \
                self.assertRaises(ytmusic.YTMusicError) as ctx:
            ytmusic.import_browser_auth("chrome")
        self.assertIn("__Secure-3PAPISID", str(ctx.exception))
        builder.assert_not_called()


class HarAuthTests(unittest.TestCase):
    """Chrome HAR export: log.entries[].request.headers = [{name, value}]."""

    @staticmethod
    def _har():
        return {"log": {"entries": [
            {"request": {
                "method": "GET",
                "url": "https://music.youtube.com/",
                "headers": [
                    {"name": ":authority", "value": "music.youtube.com"},
                    {"name": "cookie", "value": "SAPISID=first"},
                    {"name": "", "value": "empty-name"},
                    {"name": "empty-value", "value": ""},
                ],
            }},
            {"request": {
                "method": "POST",
                "url": "https://music.youtube.com/youtubei/v1/browse?alt=json",
                "headers": [
                    {"name": ":method", "value": "POST"},
                    {"name": ":path", "value": "/youtubei/v1/browse"},
                    {"name": "authorization", "value": "SAPISIDHASH 1_abc"},
                    {"name": "cookie", "value": "SAPISID=abc"},
                    {"name": "", "value": "empty-name"},
                    {"name": "empty-value", "value": ""},
                ],
            }},
        ]}}

    def test_parse_har_picks_browse_entry(self):
        block = ytmusic._parse_har(json.dumps(self._har()))
        self.assertEqual(block,
                         "authorization: SAPISIDHASH 1_abc\ncookie: SAPISID=abc")
        self.assertNotIn("SAPISID=first", block)

    def test_parse_har_drops_pseudo_and_empty_headers(self):
        block = ytmusic._parse_har(json.dumps(self._har()))
        for dropped in (":method", ":path", "POST", "/youtubei/v1/browse",
                        "empty-name", "empty-value"):
            self.assertNotIn(dropped, block)
        for line in block.splitlines():
            self.assertFalse(line.startswith(":"))

    def test_parse_har_falls_back_to_first_cookie_entry(self):
        har = self._har()
        har["log"]["entries"] = har["log"]["entries"][:1]
        block = ytmusic._parse_har(json.dumps(har))
        self.assertEqual(block, "cookie: SAPISID=first")

    def test_parse_har_returns_none_without_cookie(self):
        har = self._har()
        for entry in har["log"]["entries"]:
            entry["request"]["headers"] = [
                header for header in entry["request"]["headers"]
                if header["name"].lower() != "cookie"
            ]
        self.assertIsNone(ytmusic._parse_har(json.dumps(har)))
        self.assertIsNone(ytmusic._parse_har('{"log": {"entries": []}}'))
        self.assertIsNone(ytmusic._parse_har('{"cookie": "SAPISID=abc"}'))
        self.assertIsNone(ytmusic._parse_har("not json"))

    def test_parse_auth_input_accepts_har(self):
        block = ytmusic.parse_auth_input(json.dumps(self._har()))
        self.assertIn("cookie: SAPISID=abc", block)
        self.assertIn("authorization: SAPISIDHASH 1_abc", block)
        self.assertNotIn(":method", block)
        self.assertNotIn("SAPISID=first", block)
        self.assertNotIn('"log"', block)


if __name__ == "__main__":
    unittest.main()
