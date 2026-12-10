"""YouTube Music import and discovery helpers.

Authentication uses ytmusicapi's browser-header file or an OAuth token.  OAuth
needs a client id/secret from config (or environment); see oauth_credentials().
The module imports ytmusicapi lazily so the rest of lucidadl keeps working when
the optional integration is not installed.
"""

from __future__ import annotations

import asyncio
import datetime as dt
import hashlib
import json
import os
import random
import re
import shutil
import sys
import time
from typing import Any, Dict, Iterable, List, Optional, Tuple
from urllib.parse import parse_qs, urlparse

from . import paths

DEFAULT_DISCOVERY_MODE = "both"
DISCOVERY_MODES = ("home", "generated", "both")

# ytmusicapi 1.12+ derives browser auth from __Secure-3PAPISID and an origin.
_BROWSER_ORIGIN = "https://music.youtube.com"
_OAUTH_KEYS = {"scope", "token_type", "access_token", "refresh_token", "expires_at", "expires_in"}
_SAPISID_COOKIES = ("__Secure-3PAPISID", "SAPISID", "__Secure-1PAPISID")

# Browsers offered for local cookie import. Names yt-dlp knows, plus two
# best-effort aliases mapped to a yt-dlp name and candidate profile roots.
BROWSER_CHOICES = (
    "chrome", "chromium", "brave", "edge", "firefox", "vivaldi", "opera",
    "safari", "zen", "helium",
)
_BROWSER_ALIASES = {
    "zen": ("firefox", ("~/.zen", "~/.config/zen")),
    "helium": ("chromium", (
        "~/.config/net.imput.helium",
        "~/Library/Application Support/net.imput.helium",
    )),
}
# A current Chrome user-agent: browser-cookie auth has no navigator.userAgent
# to copy, so ytmusicapi.setup() needs one supplied with the headers.
_BROWSER_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)
# On Linux yt-dlp can guess the wrong desktop keyring for Chromium and return
# a partial, signed-out jar. Retry explicit keyrings in this order.
_LINUX_KEYRINGS = ("GNOMEKEYRING", "KWALLET6", "KWALLET5", "KWALLET", "BASICTEXT")
_CHROMIUM_YT_NAMES = frozenset(("chrome", "chromium", "brave", "edge", "vivaldi", "opera"))


class YTMusicError(RuntimeError):
    """User-actionable YouTube Music failure."""


_HISTORY_EMPTY_MESSAGE = (
    "YouTube Music listening history is empty or unavailable for this account. "
    "Enable listening history (and play a few songs) on music.youtube.com, "
    "or try --mode home."
)


class HistoryEmpty(YTMusicError):
    """Listening history is empty/unavailable; cannot seed a generated mix."""

    def __init__(self, message: str = _HISTORY_EMPTY_MESSAGE):
        super().__init__(message)


_SIGNED_OUT_MESSAGE = (
    "YouTube Music auth appears signed out or invalid. Run `lucida ytmusic auth` "
    "again and confirm you are logged in on music.youtube.com."
)

# Signed-out/expired cookies make ytmusicapi return "Sign in" pages that fail
# parsing ("Unable to find ...") instead of a clean authentication error.
_SIGNED_OUT_RE = re.compile(
    r"sign[ -]?in|log[ -]?in|logged[ -]?in|"
    r"unable to find|cannot find|"
    r"unauthori[sz]ed|forbidden|\b401\b|\b403\b|not authenticated|"
    r"invalid (?:header|cookie|auth|token|json|response)|"
    r"(?:header|cookie|authorization)[^.]*(?:missing|invalid|expired)|"
    r"(?:missing|expired)[^.]*(?:header|cookie|authorization)|"
    r"parse error|expecting value|no valid cookie",
    re.I,
)


def _signed_out(message: Any) -> bool:
    return bool(_SIGNED_OUT_RE.search(str(message)))


def _ytmusic_server_error(exc: Exception) -> bool:
    """True for ytmusicapi's YTMusicServerError (empty/disabled history).

    Match by class name so the check also works when ytmusicapi is absent
    (tests inject a stand-in) and avoids importing the optional dependency.
    """
    return any(cls.__name__ == "YTMusicServerError" for cls in type(exc).__mro__)


def _wrap_api_error(action: str, exc: Exception) -> YTMusicError:
    """Map an API failure to an actionable auth error, or a plain read error."""
    if _signed_out(exc):
        return YTMusicError(_SIGNED_OUT_MESSAGE)
    return YTMusicError(f"could not {action}: {exc}")


def available() -> bool:
    try:
        import ytmusicapi  # noqa: F401
    except Exception:
        return False
    return True


def auth_path() -> str:
    return paths.YTMUSIC_AUTH_PATH


def auth_configured() -> bool:
    return os.path.isfile(auth_path())


def _oauth_value(cfg: Dict[str, Any], config_key: str, env_key: str) -> Optional[str]:
    """First non-empty value from config, then the environment."""
    for candidate in (cfg.get(config_key), os.environ.get(env_key)):
        if candidate is None:
            continue
        text = str(candidate).strip()
        if text:
            return text
    return None


def oauth_credentials() -> Tuple[Optional[str], Optional[str]]:
    """Return (client_id, client_secret) from config, falling back to env."""
    try:
        cfg = paths.load_config()
    except Exception:
        cfg = {}
    return (
        _oauth_value(cfg, "ytmusic_oauth_client_id", "YTMUSIC_CLIENT_ID"),
        _oauth_value(cfg, "ytmusic_oauth_client_secret", "YTMUSIC_CLIENT_SECRET"),
    )


def oauth_configured() -> bool:
    """True when both OAuth client id and secret are available."""
    client_id, client_secret = oauth_credentials()
    return bool(client_id and client_secret)


def _config_text(cfg: Dict[str, Any], key: str) -> Optional[str]:
    text = str(cfg.get(key) or "").strip()
    return text or None


def browser_source() -> Tuple[Optional[str], Optional[str]]:
    """Return (browser, profile) remembered for fresh cookie extraction."""
    try:
        cfg = paths.load_config()
    except Exception:
        cfg = {}
    return (
        _config_text(cfg, "ytmusic_browser"),
        _config_text(cfg, "ytmusic_browser_profile"),
    )


def _remember_browser_source(browser: str, profile: Optional[str] = None) -> None:
    """Persist the browser source so later runs can re-extract cookies."""
    cfg = paths.load_config()
    cfg["ytmusic_browser"] = str(browser).strip()
    if profile:
        cfg["ytmusic_browser_profile"] = str(profile).strip()
    else:
        # A default profile must not inherit a stale one from another browser.
        cfg.pop("ytmusic_browser_profile", None)
    paths.save_config(cfg)


def _is_oauth_auth(path: str) -> bool:
    """True when path holds a ytmusicapi OAuth token JSON."""
    try:
        with open(path, encoding="utf-8") as fh:
            data = json.load(fh)
    except Exception:
        return False
    return isinstance(data, dict) and _OAUTH_KEYS.issubset(
        {str(key).lower() for key in data}
    )


def _cookie_value(cookie_header: str, name: str) -> Optional[str]:
    """Return one cookie's value from a Cookie request-header string."""
    for pair in (cookie_header or "").split(";"):
        key, sep, value = pair.strip().partition("=")
        if sep and key.strip() == name:
            return value.strip().strip('"')
    return None


def _pick_sapisid(cookie_header: str) -> Optional[str]:
    """Prefer __Secure-3PAPISID, then SAPISID, then __Secure-1PAPISID."""
    for name in _SAPISID_COOKIES:
        value = _cookie_value(cookie_header, name)
        if value:
            return value
    return None


def _sapisid_hash(sapisid: str, origin: str) -> str:
    """Compute SAPISIDHASH the same way ytmusicapi 1.12+ does."""
    timestamp = str(int(time.time()))
    digest = hashlib.sha1(f"{timestamp} {sapisid} {origin}".encode("utf-8")).hexdigest()
    return f"SAPISIDHASH {timestamp}_{digest}"


def _prepare_browser_auth(data: Dict[str, Any]) -> bool:
    """Fill browser-auth defaults in-place; return True when changed.

    ytmusicapi 1.12+ only treats a file as BROWSER auth when an authorization
    header containing "SAPISIDHASH" is present, and it recomputes that header
    per request from __Secure-3PAPISID + the origin header.
    """
    keys = {str(k).lower() for k in data}
    if _OAUTH_KEYS.issubset(keys) or "cookie" not in keys:
        return False

    def get(name: str) -> Any:
        for key, value in data.items():
            if str(key).lower() == name:
                return value
        return None

    origin = get("origin") or get("x-origin") or _BROWSER_ORIGIN
    changed = False
    if not get("origin"):
        data["origin"] = origin
        changed = True
    if not get("x-origin"):
        data["x-origin"] = origin
        changed = True
    if not get("authorization"):
        sapisid = _pick_sapisid(str(get("cookie") or ""))
        if sapisid:
            data["authorization"] = _sapisid_hash(sapisid, str(origin))
            changed = True
    return changed


def _load_ytmusic(path: str, oauth_creds: Optional[Tuple[str, str]] = None):
    if not available():
        raise YTMusicError(
            "ytmusicapi is not installed. Reinstall lucidadl or run "
            "`pip install ytmusicapi`."
        )
    if _is_oauth_auth(path):
        client_id, client_secret = (
            oauth_creds if oauth_creds is not None else oauth_credentials()
        )
        if not (client_id and client_secret):
            raise YTMusicError(
                "YouTube Music OAuth token found, but the OAuth client id/secret "
                "are missing. Run `lucida ytmusic auth --oauth` or set "
                "ytmusic_oauth_client_id / ytmusic_oauth_client_secret in config "
                "(or YTMUSIC_CLIENT_ID / YTMUSIC_CLIENT_SECRET)."
            )
        try:
            from ytmusicapi import OAuthCredentials, YTMusic
            return YTMusic(
                path, oauth_credentials=OAuthCredentials(client_id, client_secret)
            )
        except Exception as exc:
            raise _wrap_api_error("load YouTube Music OAuth auth", exc) from exc
    try:
        from ytmusicapi import YTMusic
        _normalize_browser_auth_file(path)
        return YTMusic(path)
    except Exception as exc:
        # Compatibility fallback for already-saved broken browser auth files.
        try:
            import json
            with open(path, encoding="utf-8") as fh:
                data = json.load(fh)
            if isinstance(data, dict) and _prepare_browser_auth(data):
                from ytmusicapi import YTMusic
                return YTMusic(data)
        except Exception:
            pass
        raise _wrap_api_error("load YouTube Music auth", exc) from exc


# Fresh browser-cookie API, keyed by (browser, profile). One extraction per
# process; Google rotates PSIDTS, so stale saved headers are never preferred.
_api_cache: Dict[Tuple[str, Optional[str]], Any] = {}


def _api():
    if not auth_configured():
        raise YTMusicError(
            "YouTube Music auth is missing. Run `lucida ytmusic auth` first "
            f"(browser headers are saved to {auth_path()})."
        )
    browser, profile = browser_source()
    if browser:
        key = (browser, profile)
        if key in _api_cache:
            return _api_cache[key]
        try:
            from ytmusicapi import YTMusic
            api = YTMusic(fresh_browser_headers(browser, profile))
        except Exception:
            pass  # Any failure: fall back to the saved auth file.
        else:
            _api_cache[key] = api
            return api
    return _load_ytmusic(auth_path())


def _normalize_browser_auth_file(path: str) -> None:
    """Ensure browser-cookie auth is detected as BROWSER by ytmusicapi 1.12+."""
    try:
        import json
        with open(path, encoding="utf-8") as fh:
            data = json.load(fh)
        if not isinstance(data, dict):
            return
        if _prepare_browser_auth(data):
            with open(path, "w", encoding="utf-8") as fh:
                json.dump(data, fh, ensure_ascii=True, indent=4, sort_keys=True)
    except Exception:
        # Leave file as-is; loader will report the real error.
        return


# --- Forgiving auth-input parsing -----------------------------------------
# ytmusicapi.setup(headers_raw=...) only understands plain "Name: value"
# lines. Browsers offer "Copy as fetch" / "Copy as cURL" instead, and users
# also paste JSON header objects or Chrome DevTools "view source" headers
# (alternating name line / value line). The helpers below turn any of those
# into the raw-header block ytmusicapi expects, without ever mangling a genuine
# raw header block (detection is by shape, not blind string replacement of the
# leading "fetch(" / "curl " noise).

# A headers object inside a fetch snippet / JS object literal / JSON dict.
_HEADERS_OBJ_RE = re.compile(r"['\"]?headers['\"]?\s*:\s*\{", re.I)
# One JS/JSON object entry: "key": "value", 'key': 'value', key: bare.
_KV_RE = re.compile(
    r"""
    ['\"]?(?P<key>[A-Za-z0-9_.\-]+)['\"]?\s*:\s*
    (?P<val>
        \"(?:[^\"\\]|\\.)*\"          # double-quoted string
      | '(?:[^'\\]|\\.)*'              # single-quoted string
      | [^,}\n]+                        # bare token up to comma/brace/newline
    )
    """,
    re.X,
)
# cURL header args: -H 'name: value', --header "name: value", -H=... .
_CURL_HEADER_RE = re.compile(
    r"(?<!\S)(?:-H|--header)\s*=?\s*(?:'([^']*)'|\"([^\"]*)\"|([^\s'\"\\]+))"
)
_CURL_START_RE = re.compile(r"^\s*curl\b", re.I)
# ytmusicapi.setup needs a cookie; use it to confirm a parse succeeded.
_COOKIE_LINE_RE = re.compile(r"(?im)^\s*cookie\s*:")
# Chrome DevTools "view source" request headers alternate a bare header-name
# line with its value line (no "name: value" colons). HTTP/2 pseudo-headers
# are ignored by ytmusicapi and dropped by _format_headers.
_PSEUDO_HEADERS = frozenset((":authority", ":method", ":path", ":scheme"))
_VIEW_SOURCE_NAME_RE = re.compile(r"^:?[A-Za-z0-9_.\-]+$")
_VIEW_SOURCE_KNOWN = _PSEUDO_HEADERS | frozenset(("cookie", "authorization"))


def _extract_braced(text: str, start: int) -> Optional[str]:
    """Return the balanced {...} substring beginning at text[start] == '{'."""
    depth = 0
    in_str = False
    quote = ""
    escape = False
    for i in range(start, len(text)):
        ch = text[i]
        if in_str:
            if escape:
                escape = False
            elif ch == "\\":
                escape = True
            elif ch == quote:
                in_str = False
            continue
        if ch in ("'", '"', "`"):
            in_str, quote = True, ch
        elif ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth == 0:
                return text[start:i + 1]
    return None


def _unquote(value: str) -> str:
    value = value.strip()
    if len(value) >= 2 and value[0] == value[-1] and value[0] in ("'", '"', "`"):
        return value[1:-1].replace('\\"', '"').replace("\\'", "'")
    return value


def _js_pairs(obj: str) -> List[Tuple[str, str]]:
    """(key, value) pairs from a {...} JS/JSON object string."""
    try:
        data = json.loads(obj)
    except (ValueError, TypeError):
        data = None
    if isinstance(data, dict):
        return [(str(k), "" if v is None else str(v)) for k, v in data.items()]
    return [(m.group("key"), _unquote(m.group("val")))
            for m in _KV_RE.finditer(obj)]


def _format_headers(pairs: Iterable[Tuple[str, str]]) -> str:
    lines = []
    for name, value in pairs:
        name = str(name).strip()
        if not name or name.startswith(":") or value is None:
            continue
        lines.append(f"{name}: {str(value).strip()}")
    return "\n".join(lines)


def _normalize_header_line(line: str) -> Optional[str]:
    line = line.strip()
    if not line or line.startswith(":"):
        return None
    name, sep, value = line.partition(":")
    if not sep:
        return None
    return f"{name.strip()}: {value.strip()}"


def _parse_fetch(text: str) -> Optional[str]:
    """Chrome "Copy as fetch" / JS object: pull the 'headers' object."""
    match = _HEADERS_OBJ_RE.search(text)
    if not match:
        return None
    obj = _extract_braced(text, match.end() - 1)
    if not obj:
        return None
    return _format_headers(_js_pairs(obj))


def _parse_curl(text: str) -> Optional[str]:
    """cURL command: collect -H / --header arguments as header lines."""
    if not _CURL_START_RE.match(text):
        return None
    lines = []
    for match in _CURL_HEADER_RE.finditer(text):
        value = next((g for g in match.groups() if g is not None), "")
        normalized = _normalize_header_line(value)
        if normalized:
            lines.append(normalized)
    return "\n".join(lines) or None


def _har_header_block(headers: Any) -> Optional[str]:
    """Raw "name: value" block from HAR request headers; needs a cookie."""
    if not isinstance(headers, list):
        return None
    pairs = []
    for item in headers:
        if not isinstance(item, dict):
            continue
        name = str(item.get("name") or "").strip()
        value = item.get("value")
        if not name or name.startswith(":") or value is None:
            continue
        value = str(value).strip()
        if not value:
            continue
        pairs.append((name, value))
    block = _format_headers(pairs)
    return block if _COOKIE_LINE_RE.search(block) else None


def _parse_har(text: str) -> Optional[str]:
    """Chrome HAR export: request headers of the best log entry."""
    if not text.lstrip().startswith("{"):
        return None
    try:
        data = json.loads(text)
    except (ValueError, TypeError):
        return None
    if not isinstance(data, dict):
        return None
    log = data.get("log")
    entries = log.get("entries") if isinstance(log, dict) else None
    if not isinstance(entries, list):
        return None
    fallback = None
    for entry in entries:
        request = entry.get("request") if isinstance(entry, dict) else None
        if not isinstance(request, dict):
            continue
        block = _har_header_block(request.get("headers"))
        if block is None:
            continue
        method = str(request.get("method") or "").upper()
        url = str(request.get("url") or "")
        if method == "POST" and "youtubei/v1/browse" in url:
            return block
        if fallback is None:
            fallback = block
    return fallback


def _parse_json(text: str) -> Optional[str]:
    """A JSON/JS object of headers pasted directly."""
    stripped = text.lstrip()
    if not stripped.startswith("{"):
        return None
    obj = _extract_braced(text, len(text) - len(stripped))
    if not obj:
        return None
    return _format_headers(_js_pairs(obj))


# Chrome's translated/decoded "view source" dumps can append junk blocks
# ("Decodificados:" → indented "  // ativo" comment lines). Real request
# headers and view-source lines are flush-left; indented lines, JS comments and
# bare section labels are not headers. Leaving them in would make a raw-header
# fallback produce a header name with leading whitespace (httpx rejects that).
_GARBAGE_LINE_RE = re.compile(r"^//|^[^\s:]+:$")


def _clean_header_lines(text: str) -> List[str]:
    """Drop junk lines from a pasted headers block; keep flush-left real lines."""
    out: List[str] = []
    for raw in text.splitlines():
        if raw[:1].isspace() or _GARBAGE_LINE_RE.match(raw.strip()):
            continue
        line = raw.strip()
        if line:
            out.append(line)
    return out


def _clean_header_block(text: str) -> str:
    return "\n".join(_clean_header_lines(text))


# Chrome DevTools "view source" headers: name line, value line, ...
def _parse_view_source(text: str) -> Optional[str]:
    lines = _clean_header_lines(text)
    names, values = lines[0::2], lines[1::2]
    # Strict alternation: every even line is a bare header name paired with a
    # value line. A genuine "name: value" raw block fails here (colon/space)
    # and is left untouched by parse_auth_input's fallback.
    if not names or len(names) != len(values):
        return None
    if not all(_VIEW_SOURCE_NAME_RE.match(n) for n in names):
        return None
    # Require a recognizable header to avoid mangling arbitrary text.
    if not any(n.lower() in _VIEW_SOURCE_KNOWN for n in names):
        return None
    return _format_headers(zip(names, values)) or None


def parse_auth_input(raw: str) -> str:
    """Normalize pasted auth input into raw "Name: value" header lines.

    Accepts raw HTTP headers (existing behavior), a "Copy as fetch" JS
    snippet or JS object literal, a cURL command, a Chrome HAR export, a
    JSON object of headers, or Chrome DevTools "view source" request headers
    (alternating name/value lines). Leading "fetch(" / "curl " noise is
    recognized by shape and routed to the right parser, never blindly
    stripped from raw headers. Returns a block suitable for
    ytmusicapi.setup(headers_raw=...).
    """
    text = (raw or "").strip()
    if not text:
        return ""
    try:
        # HAR (text starting with "{" and a JSON "log" key) before generic JSON.
        for parser in (_parse_fetch, _parse_curl, _parse_har, _parse_json,
                       _parse_view_source):
            block = parser(text)
            if block and _COOKIE_LINE_RE.search(block):
                return block
    except Exception:
        pass
    # Already raw headers: keep existing behavior, minus any junk lines so they
    # never reach ytmusicapi as malformed header names.
    return _clean_header_block(text)


def save_auth_headers(raw: str) -> str:
    """Save pasted browser request headers through ytmusicapi.setup()."""
    if not available():
        raise YTMusicError(
            "ytmusicapi is not installed. Reinstall lucidadl or run "
            "`pip install ytmusicapi`."
        )
    raw = parse_auth_input(raw)
    if not raw:
        raise YTMusicError("empty browser headers")
    os.makedirs(os.path.dirname(auth_path()), exist_ok=True)
    try:
        import ytmusicapi
        ytmusicapi.setup(filepath=auth_path(), headers_raw=raw)
        _normalize_browser_auth_file(auth_path())
    except Exception as exc:
        raise YTMusicError(f"could not save YouTube Music auth: {exc}") from exc
    return auth_path()


def save_auth_file(source: str) -> str:
    """Copy an existing ytmusicapi browser.json / headers JSON into app data."""
    if not os.path.isfile(source):
        raise YTMusicError(f"auth file not found: {source}")
    os.makedirs(os.path.dirname(auth_path()), exist_ok=True)
    try:
        shutil.copyfile(source, auth_path())
        _normalize_browser_auth_file(auth_path())
    except Exception as exc:
        raise YTMusicError(f"could not copy YouTube Music auth: {exc}") from exc
    return auth_path()


def _read_paste() -> str:
    """Read a multi-line auth paste until EOF or an empty line."""
    print("Paste YouTube Music request headers (raw or Chrome 'view source'), "
          "a 'Copy as fetch' snippet, a cURL command, or a JSON headers object.")
    print("Finish with an empty line (Enter) or Ctrl-D.")
    lines = []
    while True:
        try:
            line = input()
        except EOFError:
            break
        if not line.strip():
            if lines:
                break
            continue
        lines.append(line)
    return "\n".join(lines)


def interactive_auth() -> str:
    """Read pasted auth input and save it (raw/view-source/fetch/cURL/JSON)."""
    return save_auth_headers(_read_paste())


def cookie_header(cookies: Iterable[Dict[str, Any]]) -> str:
    """Build a Cookie request header from Playwright cookie objects."""
    pairs = []
    seen = set()
    for cookie in cookies or []:
        domain = str(cookie.get("domain") or "").lower().lstrip(".")
        if not (domain == "youtube.com" or domain.endswith(".youtube.com")
                or domain == "google.com" or domain.endswith(".google.com")):
            continue
        name = str(cookie.get("name") or "").strip()
        value = cookie.get("value")
        if not name or value is None:
            continue
        key = (name, str(value))
        if key in seen:
            continue
        seen.add(key)
        pairs.append(f"{name}={value}")
    return "; ".join(pairs)


def headers_from_cookies(cookies: Iterable[Dict[str, Any]], user_agent: str) -> str:
    """Make the request-header block expected by ytmusicapi.setup()."""
    header = cookie_header(cookies)
    if not header:
        raise YTMusicError("no YouTube/Google cookies found in the browser session")
    names = {pair.split("=", 1)[0] for pair in header.split("; ") if "=" in pair}
    if not any(name in names for name in ("SAPISID", "__Secure-3PAPISID", "__Secure-1PAPISID")):
        raise YTMusicError(
            "the browser session is not logged in to YouTube Music "
            "(SAPISID cookie missing); log in and try again"
        )
    return "\n".join([
        f"cookie: {header}",
        "x-goog-authuser: 0",
        f"user-agent: {user_agent or 'Mozilla/5.0'}",
        "x-youtube-client-name: 1",
        "x-youtube-client-version: 2.20260201.00.00",
        "origin: https://music.youtube.com",
    ])


def verify_auth(path: Optional[str] = None,
                oauth_creds: Optional[Tuple[str, str]] = None) -> None:
    """Fail early when a saved header block cannot read the account.

    A signed-out session can still parse get_library_playlists() as an empty
    list, so a bare "no exception" is not proof of a working auth: only a
    non-empty library confirms the account is really reachable.  oauth_creds
    is used when verifying a freshly created OAuth token that is not yet in
    config.
    """
    if path is None:
        api = _api()
    elif oauth_creds is not None:
        api = _load_ytmusic(path, oauth_creds=oauth_creds)
    else:
        api = _load_ytmusic(path)
    errors = []
    try:
        api.get_account_info()
        return
    except Exception as exc:
        errors.append(f"get_account_info: {exc}")
    try:
        playlists = api.get_library_playlists(limit=1)
    except Exception as exc:
        errors.append(f"get_library_playlists: {exc}")
    else:
        if playlists:
            return
        errors.append("get_library_playlists: empty library")
    details = " | ".join(errors)
    raise YTMusicError(
        _SIGNED_OUT_MESSAGE + (" Details: " + details if details else "")
    )


def _cookie_dicts(jar: Any) -> List[Dict[str, Any]]:
    """Convert a http.cookiejar.CookieJar into Playwright-style cookie dicts."""
    out: List[Dict[str, Any]] = []
    for cookie in jar:
        item = {
            key: getattr(cookie, key, None)
            for key in ("name", "value", "domain", "path", "secure")
        }
        if any(value is None for value in item.values()):
            continue
        out.append(item)
    return out


def _chromium_keyring_retry(yt_name: str) -> bool:
    """Linux Chromium cookies may need an explicit keyring for yt-dlp."""
    return sys.platform.startswith("linux") and yt_name in _CHROMIUM_YT_NAMES


def _has_login_cookie(jar: Any) -> bool:
    """True when the jar has a non-empty, unexpired __Secure-3PAPISID cookie."""
    now = time.time()
    for cookie in jar or []:
        if getattr(cookie, "name", None) != "__Secure-3PAPISID":
            continue
        if not getattr(cookie, "value", None):
            continue
        expires = getattr(cookie, "expires", None)
        if isinstance(expires, (int, float)) and expires <= now:
            continue
        return True
    return False


def _jar_size(jar: Any) -> int:
    return sum(1 for _ in (jar or []))


def _pick_alias_profile(roots: Iterable[str]) -> Optional[str]:
    """Pick the profile dir whose cookies.sqlite was modified most recently.

    A root may itself be a profile dir (cookies.sqlite directly inside it) or a
    container of profile dirs (each with its own cookies.sqlite). Selecting by
    mtime avoids a stale root such as ~/.zen winning over the live profile.
    """
    best: Optional[str] = None
    best_mtime = float("-inf")
    for root in roots:
        path = os.path.expanduser(root)
        if not os.path.isdir(path):
            continue
        candidates = [os.path.join(path, "cookies.sqlite")]
        try:
            candidates += [os.path.join(path, name, "cookies.sqlite")
                           for name in os.listdir(path)]
        except OSError:
            pass
        for db in candidates:
            try:
                mtime = os.path.getmtime(db)
            except OSError:
                continue
            if mtime > best_mtime:
                best, best_mtime = os.path.dirname(db), mtime
    return best


def _extract_browser_cookies(browser: str, profile: Optional[str] = None) -> List[Dict[str, Any]]:
    """Read cookies from an installed browser profile via yt-dlp."""
    if profile:
        profile = os.path.expanduser(profile)
    name = (browser or "").strip().lower()
    if name not in BROWSER_CHOICES:
        raise YTMusicError(
            f"unknown browser {browser!r}; choose one of: {', '.join(BROWSER_CHOICES)}"
        )
    yt_name = name
    if name in _BROWSER_ALIASES:
        yt_name, roots = _BROWSER_ALIASES[name]
        if not profile:
            profile = _pick_alias_profile(roots)
            if not profile:
                raise YTMusicError(
                    f"could not find the {name} profile directory; pass the profile "
                    "folder with --browser-profile"
                )
    try:
        from yt_dlp.cookies import extract_cookies_from_browser
    except ImportError as exc:
        raise YTMusicError(
            "browser cookie import needs yt-dlp; install it with "
            "`pip install 'yt-dlp'`."
        ) from exc
    try:
        jar = extract_cookies_from_browser(yt_name, profile=profile)
    except FileNotFoundError as exc:
        raise YTMusicError(
            f"could not find cookies database for {name}; make sure it is installed "
            "and has been used, or pass the profile folder"
        ) from exc
    except Exception as exc:
        raise YTMusicError(f"could not read {name} cookies: {exc}") from exc
    if not _chromium_keyring_retry(yt_name) or _has_login_cookie(jar):
        return _cookie_dicts(jar)
    # Wrong keyring guess: retry explicit keyrings, keep the first signed-in
    # jar, or the largest jar when none has the login cookie.
    best, best_size = jar, _jar_size(jar)
    for keyring in _LINUX_KEYRINGS:
        try:
            candidate = extract_cookies_from_browser(
                yt_name, profile=profile, keyring=keyring
            )
        except TypeError:
            # Older yt-dlp has no keyring= argument.
            return _cookie_dicts(jar)
        except Exception:
            continue
        if _has_login_cookie(candidate):
            return _cookie_dicts(candidate)
        size = _jar_size(candidate)
        if size > best_size:
            best, best_size = candidate, size
    return _cookie_dicts(best)


def fresh_browser_headers(browser: str, profile: Optional[str] = None) -> Dict[str, Any]:
    """Build ytmusicapi BROWSER-auth headers from a fresh browser cookie read."""
    raw = headers_from_cookies(_extract_browser_cookies(browser, profile), _BROWSER_UA)
    data: Dict[str, Any] = {}
    for line in raw.splitlines():
        normalized = _normalize_header_line(line)
        if normalized:
            name, _, value = normalized.partition(":")
            data[name.strip()] = value.strip()
    # Same normalization a saved browser-auth file gets: origin, x-origin and a
    # SAPISIDHASH authorization header make ytmusicapi detect BROWSER auth.
    _prepare_browser_auth(data)
    return data


def _save_verified_headers(raw: str) -> str:
    """Set up, verify, then atomically install an auth file built from raw headers."""
    os.makedirs(os.path.dirname(auth_path()), exist_ok=True)
    tmp = auth_path() + ".tmp"
    try:
        import ytmusicapi
        ytmusicapi.setup(filepath=tmp, headers_raw=raw)
        if os.name == "posix":
            os.chmod(tmp, 0o600)
        _normalize_browser_auth_file(tmp)
        verify_auth(tmp)
        os.replace(tmp, auth_path())
    except YTMusicError:
        raise
    except Exception as exc:
        raise YTMusicError(f"could not save YouTube Music auth: {exc}") from exc
    finally:
        try:
            if os.path.exists(tmp):
                os.remove(tmp)
        except OSError:
            pass
    return auth_path()


def save_oauth_auth(client_id: str, client_secret: str) -> str:
    """Run the OAuth device flow, verify the token, then install it atomically."""
    if not available():
        raise YTMusicError(
            "ytmusicapi is not installed. Reinstall lucidadl or run "
            "`pip install ytmusicapi`."
        )
    os.makedirs(os.path.dirname(auth_path()), exist_ok=True)
    tmp = auth_path() + ".tmp"
    try:
        import ytmusicapi
        ytmusicapi.setup_oauth(
            client_id, client_secret, filepath=tmp, open_browser=True
        )
        if os.name == "posix":
            os.chmod(tmp, 0o600)
        verify_auth(tmp, oauth_creds=(client_id, client_secret))
        os.replace(tmp, auth_path())
    except YTMusicError:
        raise
    except Exception as exc:
        raise YTMusicError(f"could not save YouTube Music OAuth auth: {exc}") from exc
    finally:
        try:
            if os.path.exists(tmp):
                os.remove(tmp)
        except OSError:
            pass
    return auth_path()


def import_browser_auth(browser: str, profile: Optional[str] = None,
                        remember: bool = False) -> str:
    """Import YouTube Music cookies from an installed browser profile.

    With remember=True, persist the browser source so _api() re-extracts
    cookies on later runs instead of trusting the saved (rotating) headers.
    """
    if not available():
        raise YTMusicError(
            "ytmusicapi is not installed. Reinstall lucidadl or run "
            "`pip install ytmusicapi`."
        )
    cookies = _extract_browser_cookies(browser, profile)
    if not cookies:
        raise YTMusicError(
            f"no cookies found in {browser}; log in to music.youtube.com in "
            f"{browser} and try again"
        )
    # ytmusicapi 1.12+ needs __Secure-3PAPISID; refuse to save a file that
    # cannot load, and ask for a full Google login (not just YouTube Music).
    # Check before headers_from_cookies so this specific message wins over the
    # generic "SAPISID cookie missing" one.
    if _cookie_value(cookie_header(cookies), "__Secure-3PAPISID") is None:
        raise YTMusicError(
            "the browser session is missing the __Secure-3PAPISID cookie required "
            "by ytmusicapi 1.12+. Make sure you are fully logged in to your Google "
            f"account in {browser} (open https://www.youtube.com/ too) and try again."
        )
    raw = headers_from_cookies(cookies, _BROWSER_UA)
    path = _save_verified_headers(raw)
    if remember:
        _remember_browser_source(browser, profile)
    return path


async def capture_browser_auth(prompt: str = "Press Enter after you are logged in and can see YouTube Music Home…") -> str:
    """Open Chromium, let the user log in, then copy cookies into ytmusicapi auth."""
    try:
        from .session import BrowserClosed, get_page, lucida_context
    except Exception as exc:  # pragma: no cover - import guard
        raise YTMusicError(f"browser support is unavailable: {exc}") from exc
    print("Opening YouTube Music in Chromium. Log in to the account you want to use.")
    print("After login, open the YouTube Music home/library page, then return here.")
    async with lucida_context(headless=False) as ctx:
        try:
            page = await get_page(ctx)
            await page.goto("https://music.youtube.com/", wait_until="domcontentloaded",
                            timeout=60_000)
            print(prompt)
            await asyncio.to_thread(input)
            # Warm up Google/YouTube domains so their auth cookies get set.
            for url in (
                "https://accounts.google.com/",
                "https://www.youtube.com/",
                "https://music.youtube.com/",
            ):
                try:
                    await page.goto(url, wait_until="domcontentloaded", timeout=30_000)
                except Exception:
                    pass
            await page.wait_for_timeout(1500)
            user_agent = await page.evaluate("navigator.userAgent")
            cookies = await ctx.cookies([
                "https://music.youtube.com/",
                "https://www.youtube.com/",
                "https://youtube.com/",
                "https://accounts.google.com/",
                "https://www.google.com/",
                "https://google.com/",
            ])
            # ytmusicapi 1.12+ needs __Secure-3PAPISID; fall back to all cookies.
            if _cookie_value(cookie_header(cookies), "__Secure-3PAPISID") is None:
                cookies = await ctx.cookies()
        except BrowserClosed as exc:
            raise YTMusicError(f"the browser closed before authentication: {exc}") from exc
        except Exception as exc:
            raise YTMusicError(f"could not read YouTube Music cookies: {exc}") from exc
    raw = headers_from_cookies(cookies, user_agent)
    # ytmusicapi 1.12+ reads __Secure-3PAPISID (sapisid_from_cookie) and fails
    # to load without it, so refuse to save an auth file that cannot work.
    if _cookie_value(cookie_header(cookies), "__Secure-3PAPISID") is None:
        raise YTMusicError(
            "the browser session is missing the __Secure-3PAPISID cookie required "
            "by ytmusicapi 1.12+. Make sure you are fully logged in to your Google "
            "account and open https://www.youtube.com/ (in addition to YouTube Music) "
            "before pressing Enter, then run `lucida ytmusic auth` again."
        )
    return _save_verified_headers(raw)


def discovery_mode() -> str:
    value = str(paths.load_config().get("ytmusic_discovery") or DEFAULT_DISCOVERY_MODE).lower()
    return value if value in DISCOVERY_MODES else DEFAULT_DISCOVERY_MODE


def _text(value: Any) -> str:
    return " ".join(str(value or "").replace("\xa0", " ").split())


def _join_artists(artists: Any) -> str:
    if isinstance(artists, str):
        return _text(artists)
    names = []
    for artist in artists or []:
        if isinstance(artist, dict):
            name = _text(artist.get("name"))
        else:
            name = _text(artist)
        if name:
            names.append(name)
    return ", ".join(names)


_FEAT_RE = re.compile(r"\s*(?:\(|\[)?\s*(?:feat\.?|ft\.?|featuring)\s+([^)\]]+)(?:\)|\])?", re.I)


def split_featured(title: str) -> Tuple[str, str]:
    """Return (title without the feature, featured artist) when present."""
    title = _text(title)
    match = _FEAT_RE.search(title)
    if not match:
        return title, ""
    featured = _text(match.group(1))
    clean = _text(_FEAT_RE.sub("", title))
    return clean or title, featured


def _album_name(track: Dict[str, Any]) -> str:
    album = track.get("album")
    if isinstance(album, dict):
        return _text(album.get("name") or album.get("title"))
    return _text(album)


def _year(track: Dict[str, Any]) -> str:
    album = track.get("album") if isinstance(track.get("album"), dict) else {}
    for value in (
        track.get("year"), track.get("releaseYear"), track.get("release_year"),
        album.get("year"), album.get("releaseYear"), album.get("release_year"),
    ):
        text = _text(value)
        if text:
            match = re.search(r"\d{4}", text)
            return match.group(0) if match else text
    return ""


def track_item(track: Dict[str, Any], index: int = 0) -> Optional[Dict[str, Any]]:
    """Convert one ytmusicapi track object to lucidadl's query/item shape."""
    if not isinstance(track, dict) or not track.get("title"):
        return None
    artists = _join_artists(track.get("artists"))
    title = _text(track.get("title"))
    song_name, featured = split_featured(title)
    query = f"{artists} - {title}" if artists else title
    track_no = _text(track.get("trackNumber") or track.get("track_number") or index or "")
    return {
        "query": query,
        "title": title,
        "song_name": song_name,
        "artist": artists,
        "album": _album_name(track),
        "year": _year(track),
        "track_no": track_no,
        "featured_artist": featured,
        "video_id": _text(track.get("videoId") or track.get("video_id")),
    }


def _items(tracks: Iterable[Any], start: int = 1) -> List[Dict[str, Any]]:
    out: List[Dict[str, Any]] = []
    for offset, track in enumerate(tracks or [], start):
        item = track_item(track, offset)
        if item:
            out.append(item)
    return out


def liked_items(limit: int = 0) -> List[Dict[str, Any]]:
    api = _api()
    try:
        data = api.get_liked_songs(limit=limit or 10000)
    except Exception as exc:
        raise _wrap_api_error("read liked songs", exc) from exc
    tracks = data.get("tracks") if isinstance(data, dict) else data
    return _items(tracks or [])


def history_items(limit: int = 0) -> List[Dict[str, Any]]:
    api = _api()
    try:
        data = api.get_history()
    except Exception as exc:
        if not _signed_out(exc) and _ytmusic_server_error(exc):
            raise HistoryEmpty() from exc
        raise _wrap_api_error("read listening history", exc) from exc
    items = _items(data or [])
    return items[:limit] if limit else items


def playlist_id(value: str) -> str:
    value = _text(value)
    if not value:
        return ""
    parsed = urlparse(value)
    if parsed.scheme or parsed.netloc:
        return _text((parse_qs(parsed.query).get("list") or [""])[0])
    return value


def playlist_items(value: str, limit: int = 0) -> Tuple[str, List[Dict[str, Any]]]:
    pid = playlist_id(value)
    if not pid:
        raise YTMusicError("not a YouTube Music playlist URL/ID (missing ?list=…)")
    api = _api()
    try:
        data = api.get_playlist(pid, limit=limit or 10000)
    except Exception as exc:
        raise _wrap_api_error("read YouTube Music playlist", exc) from exc
    tracks = data.get("tracks") if isinstance(data, dict) else data
    name = _text((data.get("title") if isinstance(data, dict) else "") or "YouTube Music Playlist")
    return name, _items(tracks or [])


def library_playlists() -> List[Dict[str, str]]:
    api = _api()
    try:
        rows = api.get_library_playlists(limit=1000)
    except Exception as exc:
        raise _wrap_api_error("read library playlists", exc) from exc
    out = []
    for row in rows or []:
        if not isinstance(row, dict):
            continue
        pid = _text(row.get("playlistId"))
        title = _text(row.get("title"))
        if pid and title:
            out.append({"title": title, "playlist_id": pid})
    if not out:
        # A signed-out session can silently return an empty library.
        try:
            api.get_account_info()
        except Exception as exc:
            raise YTMusicError(_SIGNED_OUT_MESSAGE) from exc
    return out


# --- saved/library albums ---------------------------------------------------

_YTM_BASE = "https://music.youtube.com"


def album_id(value: str) -> str:
    """Accept a raw album browseId/playlistId or a music.youtube.com URL."""
    value = _text(value)
    if not value:
        return ""
    parsed = urlparse(value)
    if parsed.scheme or parsed.netloc:
        pid = _text((parse_qs(parsed.query).get("list") or [""])[0])
        if pid:
            return pid
        parts = [p for p in parsed.path.split("/") if p]
        if "browse" in parts and parts.index("browse") + 1 < len(parts):
            return parts[parts.index("browse") + 1]
        return ""
    return value


def album_url(value: str) -> str:
    """Best-effort YouTube Music URL for an album identifier."""
    aid = _text(value)
    if not aid:
        return ""
    if aid.startswith(("OLAK", "VL", "PL", "RD")):
        return f"{_YTM_BASE}/playlist?list={aid}"
    return f"{_YTM_BASE}/browse/{aid}"


def _album_row(row: Any) -> Optional[Dict[str, str]]:
    """Normalize one ytmusicapi library-album row to lucidadl's album shape."""
    if not isinstance(row, dict):
        return None
    title = _text(row.get("title"))
    browse_id = _text(row.get("browseId") or row.get("browse_id"))
    playlist_id = _text(row.get("playlistId") or row.get("playlist_id")
                        or row.get("audioPlaylistId") or row.get("audio_playlist_id"))
    identifier = browse_id or playlist_id
    if not (title and identifier):
        return None
    artist = _join_artists(row.get("artists") or row.get("artist"))
    return {
        "title": title,
        "artist": artist,
        "browse_id": browse_id,
        "playlist_id": playlist_id,
        "album_id": identifier,
        "url": album_url(identifier),
        "query": f"{artist} - {title}" if artist else title,
    }


def _library_album_rows(rows: Any) -> List[Dict[str, str]]:
    out: List[Dict[str, str]] = []
    seen = set()
    for row in rows or []:
        item = _album_row(row)
        if not item or item["album_id"] in seen:
            continue
        seen.add(item["album_id"])
        out.append(item)
    return out


def library_albums(limit: int = 1000) -> List[Dict[str, str]]:
    """Saved albums; falls back to uploaded albums when the library is empty."""
    api = _api()
    try:
        rows = api.get_library_albums(limit=limit)
    except Exception as exc:
        raise _wrap_api_error("read library albums", exc) from exc
    if not rows:
        # Uploaded albums live behind a separate endpoint.
        try:
            rows = api.get_library_upload_albums(limit=limit)
        except Exception as exc:
            raise _wrap_api_error("read uploaded library albums", exc) from exc
    out = _library_album_rows(rows)
    if not out:
        # A signed-out session can silently return an empty library.
        try:
            api.get_account_info()
        except Exception as exc:
            raise YTMusicError(_SIGNED_OUT_MESSAGE) from exc
    return out[:limit] if limit else out


def _album_result(data: Any, limit: int) -> Tuple[str, List[Dict[str, Any]]]:
    name = _text((data.get("title") if isinstance(data, dict) else "")
                 or "YouTube Music Album")
    tracks = data.get("tracks") if isinstance(data, dict) else data
    items = _items(tracks or [])
    return name, (items[:limit] if limit else items)


def album_items(value: str, limit: int = 0) -> Tuple[str, List[Dict[str, Any]]]:
    """Resolve an album (browseId/playlistId/URL) to (name, track items).

    Mirrors playlist_items so the existing ytmusic download path works unchanged.
    """
    aid = album_id(value)
    if not aid:
        raise YTMusicError("not a YouTube Music album URL/ID")
    api = _api()
    album_error = None
    try:
        data = api.get_album(aid)
        tracks = data.get("tracks") if isinstance(data, dict) else data
        if tracks:
            return _album_result(data, limit)
    except Exception as exc:
        album_error = exc
    # Album ids are also playable as playlists (uploaded albums especially).
    try:
        data = api.get_playlist(aid, limit=limit or 10000)
    except Exception as exc:
        raise _wrap_api_error("read YouTube Music album",
                              album_error or exc) from exc
    return _album_result(data, limit)


def _walk_dicts(value: Any) -> Iterable[Dict[str, Any]]:
    if isinstance(value, dict):
        yield value
        for child in value.values():
            yield from _walk_dicts(child)
    elif isinstance(value, list):
        for child in value:
            yield from _walk_dicts(child)


def _home_cards() -> List[Dict[str, str]]:
    api = _api()
    try:
        rows = api.get_home(limit=20)
    except Exception as exc:
        raise _wrap_api_error("read YouTube Music home", exc) from exc
    seen = set()
    out: List[Dict[str, str]] = []
    for row in _walk_dicts(rows):
        pid = _text(row.get("playlistId"))
        title = _text(row.get("title"))
        if pid and title and pid not in seen:
            seen.add(pid)
            out.append({"title": title, "playlist_id": pid})
    return out


# Generic home shelves that are not personalized discovery mixes. Include
# pt-BR shelf names (accents are matched as written, plus unaccented variants).
_GENERIC_SHELF_WORDS = (
    "chart", "mood", "radio", "new release", "new music",
    "paradas", "humor", "lançamentos", "lancamentos", "novidades",
)
_MIX_WORDS = (
    "supermix", "super mix", "discover", "discovery", "mix",
    "descobert", "descobrir", "diário", "diario", "daily",
    "semanal", "weekly", "rádio", "radio",
)
_DAILY_WORDS = ("daily", "diário", "diario", "do dia", "de hoje")
_WEEKLY_WORDS = ("weekly", "semanal", "da semana")

# Id prefix of personalized home mixes/radio (My Supermix, Discover Mix,
# Replay Mix, Archive Mix). Other home cards can also contain "mix" in a title.
_HOME_MIX_PREFIX = "RDTMAK5uy_"


def _period_matches(title: str, period: str) -> bool:
    low = title.casefold()
    if any(word in low for word in _GENERIC_SHELF_WORDS):
        return False
    if not any(word in low for word in _MIX_WORDS):
        return False
    daily = any(word in low for word in _DAILY_WORDS)
    weekly = any(word in low for word in _WEEKLY_WORDS)
    # A bare "Discover"/"Descobrir" shelf has no period/mix marker; only real
    # mixes qualify.
    if not (daily or weekly or "mix" in low):
        return False
    if daily and not weekly:
        return period == "daily"
    if weekly and not daily:
        return period == "weekly"
    return True


def home_discovery(period: str, limit: int = 0) -> List[Dict[str, Any]]:
    """Read personalized home mixes matching daily/weekly discovery."""
    selected: List[Dict[str, Any]] = []
    seen = set()
    first_error: Optional[Exception] = None
    for card in _home_cards():
        if not card["playlist_id"].startswith(_HOME_MIX_PREFIX):
            continue
        if not _period_matches(card["title"], period):
            continue
        try:
            tracks = _api().get_playlist(card["playlist_id"], limit=limit or 1000).get("tracks") or []
        except Exception as exc:
            if first_error is None:
                first_error = exc
            continue
        for item in _items(tracks):
            item["source"] = card["title"]
            key = item.get("video_id") or item["query"].casefold()
            if key not in seen:
                seen.add(key)
                selected.append(item)
        if limit and len(selected) >= limit:
            break
    if not selected and first_error is not None:
        raise _wrap_api_error("read YouTube Music home playlist", first_error) from first_error
    if not selected:
        raise YTMusicError(
            "no personalized YouTube Music home mixes found for this period; "
            "try --mode generated or both"
        )
    return selected[:limit] if limit else selected


def _dedupe(items: Iterable[Dict[str, Any]]) -> List[Dict[str, Any]]:
    out, seen = [], set()
    for item in items:
        key = item.get("video_id") or item["query"].casefold()
        if key and key not in seen:
            seen.add(key)
            out.append(item)
    return out


def generated_discovery(period: str, limit: int = 0) -> List[Dict[str, Any]]:
    """Build a deterministic daily/weekly mix from history + liked songs."""
    try:
        history = history_items()
    except HistoryEmpty:
        history = []
    pool = _dedupe(history + liked_items())
    if not pool:
        raise HistoryEmpty()
    today = dt.date.today()
    week = today.isocalendar().week
    seed_text = f"{period}:{today.isoformat() if period == 'daily' else today.year}-{week}"
    seed = int(hashlib.sha1(seed_text.encode("utf-8")).hexdigest()[:16], 16)
    rng = random.Random(seed)
    rng.shuffle(pool)
    target = limit or (50 if period == "daily" else 100)
    items = pool[:target]
    for item in items:
        item["source"] = "Generated mix"
    return items


def discovery_items(period: str, mode: Optional[str] = None,
                    limit: int = 0) -> List[Dict[str, Any]]:
    period = (period or "daily").lower()
    if period not in ("daily", "weekly"):
        raise YTMusicError("discovery period must be 'daily' or 'weekly'")
    mode = (mode or discovery_mode()).lower()
    if mode not in DISCOVERY_MODES:
        mode = DEFAULT_DISCOVERY_MODE
    items: List[Dict[str, Any]] = []
    errors: List[YTMusicError] = []
    if mode in ("home", "both"):
        try:
            items.extend(home_discovery(period, limit=limit))
        except YTMusicError as exc:
            errors.append(exc)
    if mode in ("generated", "both") and (not limit or len(items) < limit):
        try:
            items.extend(generated_discovery(period, limit=limit))
        except YTMusicError as exc:
            errors.append(exc)
    items = _dedupe(items)
    if limit:
        items = items[:limit]
    if not items:
        if errors:
            raise next((e for e in errors if _signed_out(e)), errors[0])
        raise YTMusicError("no discovery tracks found")
    return items


def source_counts(items: Iterable[Dict[str, Any]]) -> List[Tuple[str, int]]:
    """Count discovery items per source, in first-seen order."""
    counts: Dict[str, int] = {}
    for item in items or []:
        name = item.get("source") or "Unknown"
        counts[name] = counts.get(name, 0) + 1
    return list(counts.items())
