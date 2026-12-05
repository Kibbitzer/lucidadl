"""YouTube Music import and discovery helpers.

Authentication uses ytmusicapi's browser-header file.  The module imports
ytmusicapi lazily so the rest of lucidadl keeps working when the optional
integration is not installed.
"""

from __future__ import annotations

import asyncio
import datetime as dt
import hashlib
import os
import random
import re
import shutil
from typing import Any, Dict, Iterable, List, Optional, Tuple
from urllib.parse import parse_qs, urlparse

from . import paths

DEFAULT_DISCOVERY_MODE = "both"
DISCOVERY_MODES = ("home", "generated", "both")


class YTMusicError(RuntimeError):
    """User-actionable YouTube Music failure."""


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


def _load_ytmusic(path: str):
    if not available():
        raise YTMusicError(
            "ytmusicapi is not installed. Reinstall lucidadl or run "
            "`pip install ytmusicapi`."
        )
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
            if isinstance(data, dict):
                keys = {str(k).lower() for k in data}
                oauth_keys = {"scope", "token_type", "access_token", "refresh_token", "expires_at", "expires_in"}
                if "cookie" in keys and "authorization" not in keys and not oauth_keys.issubset(keys):
                    data["authorization"] = "SAPISIDHASH 0_0"
                    from ytmusicapi import YTMusic
                    return YTMusic(data)
        except Exception:
            pass
        raise YTMusicError(f"could not load YouTube Music auth: {exc}") from exc


def _api():
    if not auth_configured():
        raise YTMusicError(
            "YouTube Music auth is missing. Run `lucida ytmusic auth` first "
            f"(browser headers are saved to {auth_path()})."
        )
    return _load_ytmusic(auth_path())


def _normalize_browser_auth_file(path: str) -> None:
    """Ensure browser-cookie auth is detected as BROWSER by ytmusicapi 1.12+."""
    try:
        import json
        with open(path, encoding="utf-8") as fh:
            data = json.load(fh)
        if not isinstance(data, dict):
            return
        keys = {str(k).lower() for k in data}
        oauth_keys = {"scope", "token_type", "access_token", "refresh_token", "expires_at", "expires_in"}
        if oauth_keys.issubset(keys):
            return
        if "cookie" in keys and "authorization" not in keys:
            data["authorization"] = "SAPISIDHASH 0_0"
            with open(path, "w", encoding="utf-8") as fh:
                json.dump(data, fh, ensure_ascii=True, indent=4, sort_keys=True)
    except Exception:
        # Leave file as-is; loader will report the real error.
        return


def save_auth_headers(raw: str) -> str:
    """Save pasted browser request headers through ytmusicapi.setup()."""
    if not available():
        raise YTMusicError(
            "ytmusicapi is not installed. Reinstall lucidadl or run "
            "`pip install ytmusicapi`."
        )
    raw = (raw or "").strip()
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


def interactive_auth() -> str:
    """Run ytmusicapi's interactive browser-header setup."""
    if not available():
        raise YTMusicError(
            "ytmusicapi is not installed. Reinstall lucidadl or run "
            "`pip install ytmusicapi`."
        )
    os.makedirs(os.path.dirname(auth_path()), exist_ok=True)
    try:
        import ytmusicapi
        ytmusicapi.setup(filepath=auth_path())
        _normalize_browser_auth_file(auth_path())
    except Exception as exc:
        raise YTMusicError(f"could not save YouTube Music auth: {exc}") from exc
    return auth_path()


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


def verify_auth(path: Optional[str] = None) -> None:
    """Fail early when a saved header block cannot read the account."""
    if path is None:
        api = _api()
    else:
        api = _load_ytmusic(path)
    errors = []
    for method_name, args in (("get_account_info", ()), ("get_library_playlists", (1,))):
        method = getattr(api, method_name, None)
        if method is None:
            continue
        try:
            method(*args)
            return
        except Exception as exc:
            errors.append(f"{method_name}: {exc}")
    raise YTMusicError(
        "YouTube Music auth could not access the account. "
        "Make sure you are logged in on music.youtube.com and try again. "
        + (" Details: " + " | ".join(errors) if errors else "")
    )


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
            # Give the page a chance to settle after login/redirect.
            try:
                await page.goto("https://music.youtube.com/", wait_until="domcontentloaded",
                                timeout=30_000)
            except Exception:
                pass
            await page.wait_for_timeout(1500)
            user_agent = await page.evaluate("navigator.userAgent")
            cookies = await ctx.cookies([
                "https://music.youtube.com/",
                "https://www.youtube.com/",
                "https://accounts.google.com/",
                "https://google.com/",
            ])
            if not cookies:
                cookies = await ctx.cookies()
        except BrowserClosed as exc:
            raise YTMusicError(f"the browser closed before authentication: {exc}") from exc
        except Exception as exc:
            raise YTMusicError(f"could not read YouTube Music cookies: {exc}") from exc
    raw = headers_from_cookies(cookies, user_agent)
    # Save to temp, verify, then atomically move into place.
    os.makedirs(os.path.dirname(auth_path()), exist_ok=True)
    tmp = auth_path() + ".tmp"
    try:
        import ytmusicapi
        ytmusicapi.setup(filepath=tmp, headers_raw=raw)
        _normalize_browser_auth_file(tmp)
        verify_auth(tmp)
        os.replace(tmp, auth_path())
    finally:
        try:
            if os.path.exists(tmp):
                os.remove(tmp)
        except OSError:
            pass
    return auth_path()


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
        raise YTMusicError(f"could not read liked songs: {exc}") from exc
    tracks = data.get("tracks") if isinstance(data, dict) else data
    return _items(tracks or [])


def history_items(limit: int = 0) -> List[Dict[str, Any]]:
    api = _api()
    try:
        data = api.get_history()
    except Exception as exc:
        raise YTMusicError(f"could not read listening history: {exc}") from exc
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
        raise YTMusicError(f"could not read YouTube Music playlist: {exc}") from exc
    tracks = data.get("tracks") if isinstance(data, dict) else data
    name = _text((data.get("title") if isinstance(data, dict) else "") or "YouTube Music Playlist")
    return name, _items(tracks or [])


def library_playlists() -> List[Dict[str, str]]:
    api = _api()
    try:
        rows = api.get_library_playlists(limit=1000)
    except Exception as exc:
        raise YTMusicError(f"could not read library playlists: {exc}") from exc
    out = []
    for row in rows or []:
        if not isinstance(row, dict):
            continue
        pid = _text(row.get("playlistId"))
        title = _text(row.get("title"))
        if pid and title:
            out.append({"title": title, "playlist_id": pid})
    return out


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
        raise YTMusicError(f"could not read YouTube Music home: {exc}") from exc
    seen = set()
    out: List[Dict[str, str]] = []
    for row in _walk_dicts(rows):
        pid = _text(row.get("playlistId"))
        title = _text(row.get("title"))
        if pid and title and pid not in seen:
            seen.add(pid)
            out.append({"title": title, "playlist_id": pid})
    return out


def _period_matches(title: str, period: str) -> bool:
    low = title.casefold()
    if "daily" in low:
        return period == "daily"
    if "weekly" in low:
        return period == "weekly"
    if any(word in low for word in ("discover", "supermix", "super mix")):
        return True
    if period == "weekly" and any(word in low for word in ("new release", "new music")):
        return True
    return False


def home_discovery(period: str, limit: int = 0) -> List[Dict[str, Any]]:
    """Read personalized home mixes matching daily/weekly discovery."""
    selected: List[Dict[str, Any]] = []
    seen = set()
    for card in _home_cards():
        if not _period_matches(card["title"], period):
            continue
        try:
            tracks = _api().get_playlist(card["playlist_id"], limit=limit or 1000).get("tracks") or []
        except Exception:
            continue
        for item in _items(tracks):
            key = item.get("video_id") or item["query"].casefold()
            if key not in seen:
                seen.add(key)
                selected.append(item)
        if limit and len(selected) >= limit:
            break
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
    pool = _dedupe(history_items() + liked_items())
    if not pool:
        return []
    today = dt.date.today()
    week = today.isocalendar().week
    seed_text = f"{period}:{today.isoformat() if period == 'daily' else today.year}-{week}"
    seed = int(hashlib.sha1(seed_text.encode("utf-8")).hexdigest()[:16], 16)
    rng = random.Random(seed)
    rng.shuffle(pool)
    target = limit or (50 if period == "daily" else 100)
    return pool[:target]


def discovery_items(period: str, mode: Optional[str] = None,
                    limit: int = 0) -> List[Dict[str, Any]]:
    period = (period or "daily").lower()
    if period not in ("daily", "weekly"):
        raise YTMusicError("discovery period must be 'daily' or 'weekly'")
    mode = (mode or discovery_mode()).lower()
    if mode not in DISCOVERY_MODES:
        mode = DEFAULT_DISCOVERY_MODE
    items: List[Dict[str, Any]] = []
    errors: List[str] = []
    if mode in ("home", "both"):
        try:
            items.extend(home_discovery(period, limit=limit))
        except YTMusicError as exc:
            errors.append(str(exc))
    if mode in ("generated", "both") and (not limit or len(items) < limit):
        try:
            items.extend(generated_discovery(period, limit=limit))
        except YTMusicError as exc:
            errors.append(str(exc))
    items = _dedupe(items)
    if limit:
        items = items[:limit]
    if not items and errors:
        raise YTMusicError(errors[0])
    return items
