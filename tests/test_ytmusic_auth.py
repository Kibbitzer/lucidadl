import json
import os
import tempfile
import unittest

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
            self.assertIn("SAPISIDHASH", data["authorization"])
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


if __name__ == "__main__":
    unittest.main()
