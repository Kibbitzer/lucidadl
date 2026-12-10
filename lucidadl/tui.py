"""Interactive terminal menu (`lucida ui`).

A small, dependency-light front-end over the existing async runners. Each menu action
gathers a couple of inputs with questionary, then dispatches to the very same code the
plain commands use (so behaviour is identical, just easier to drive). Download progress
is rendered by the rich reporter in :mod:`lucidadl.progress`.
"""

from __future__ import annotations

import asyncio
import datetime as dt
import os
import sys

from . import organize, paths, transcode, ytmusic
from .session import load_clearance

_TO_NONE = "(none — keep the source format)"
_SERVICES = ["qobuz", "amazon", "grilledcheese"]
_AAC_ENCODERS = ["aac", "libfdk_aac"]
# actions whose output is worth reading before the menu redraws (we pause after them)
_PAUSE_AFTER = {"download", "ytmusic", "playlist", "batch", "retry", "tools", "onboarding"}


def _isatty(stream) -> bool:
    # stdin/stdout can be None under pythonw / detached GUI contexts
    return bool(getattr(stream, "isatty", lambda: False)())


def _onoff(b: bool) -> str:
    return "yes" if b else "no"


def _is_first_run() -> bool:
    return not (os.path.exists(paths.CONFIG_PATH) or os.path.exists(paths.CLEARANCE_PATH))


def _access_ready() -> bool:
    cf, user_agent = load_clearance()
    return bool(user_agent)


# --- persisted settings -----------------------------------------------------

def _settings() -> dict:
    cfg = paths.load_config()
    try:
        jobs = max(1, min(100, int(cfg.get("jobs", 3) or 3)))
    except (TypeError, ValueError):
        jobs = 3
    aac_encoder = cfg.get("aac_encoder") or "aac"
    if aac_encoder not in _AAC_ENCODERS:
        aac_encoder = "aac"
    return {
        "jobs": jobs,
        "service": cfg.get("service") if cfg.get("service") in _SERVICES else "qobuz",
        "to": cfg.get("to") or None,
        "bitrate": cfg.get("bitrate") or None,
        "force": bool(cfg.get("force", False)),
        "keep_orig": bool(cfg.get("keep_orig", False)),
        "aac_encoder": aac_encoder,
        "ytmusic_discovery": ytmusic.discovery_mode(),
    }


def _save_settings(s: dict) -> None:
    cfg = paths.load_config()
    for k in ("jobs", "service", "to", "bitrate", "force", "keep_orig",
              "aac_encoder", "ytmusic_discovery"):
        cfg[k] = s[k]
    paths.save_config(cfg)


def _to_label(s: dict) -> str:
    if s["to"] and s["bitrate"]:
        return f"{s['to']} @ {s['bitrate']}"
    return s["to"] or "original format (no transcoding)"


def _opts_line(s: dict) -> str:
    bits = [f"{s['jobs']} concurrent downloads", s["service"], _to_label(s)]
    if s["to"] in ("aac", "m4a"):
        bits.append(f"AAC: {s['aac_encoder']}")
    if s["force"]:
        bits.append("force")
    if s["keep_orig"]:
        bits.append("keep FLAC")
    return "  ·  ".join(bits)


# --- small input helpers ----------------------------------------------------

def _ask_text(questionary, message: str, instruction: str = "", default: str = "") -> str:
    """Text prompt that collapses cancel/empty/whitespace into '' (caller returns)."""
    v = questionary.text(message, instruction=instruction, default=default).ask()
    return (v or "").strip()


def _ask_password(questionary, message: str) -> str:
    """Hidden prompt that collapses cancel/empty/whitespace into '' (caller falls back)."""
    v = questionary.password(message).ask()
    return (v or "").strip() if isinstance(v, str) else ""


def _ask_limit(questionary) -> int | None:
    """Ask for a max-tracks limit (0 = all); None when cancelled or invalid."""
    v = _ask_text(questionary, "Maximum tracks:",
                  "(0 = all; empty = back)", default="0")
    if not v or not v.isdigit():
        return None
    return int(v)


def _open_path(path: str, console) -> None:
    try:
        if os.name == "nt":
            os.startfile(path)  # noqa: F821 (Windows only)
        elif sys.platform == "darwin":
            import subprocess
            subprocess.Popen(["open", path])
        else:
            import subprocess
            subprocess.Popen(["xdg-open", path])
        console.print(f"[green]Opened: {path}[/]")
    except Exception as e:
        console.print(f"[yellow]Could not open {path}: {e}[/]")


def _show_run_summary(result, out: str, console) -> None:
    """Give menu users one stable, readable outcome after the live progress output."""
    if not result:
        return
    from rich.panel import Panel
    totals, remaining = result
    failed = max(totals.get("fail", 0), len(remaining))
    color = "red" if failed else "green"
    next_step = ("\n[bold]Next:[/] choose Retry failures from the main menu."
                 if failed else "")
    console.print(Panel(
        f"[green]{totals.get('ok', 0)} downloaded[/]  ·  "
        f"{totals.get('skip', 0)} already present  ·  "
        f"[{color}]{failed} failed[/]\n"
        f"[dim]Files:[/] {out}{next_step}",
        title="Download complete" if not failed else "Download incomplete",
        border_style=color,
        expand=False,
    ))


# --- main loop --------------------------------------------------------------

def run() -> None:
    if not (_isatty(sys.stdin) and _isatty(sys.stdout)):
        print("`lucida ui` needs an interactive terminal. "
              "Use the direct commands instead (e.g. lucida track \"…\").")
        return
    try:
        import questionary
        from questionary import Choice
        from rich.console import Console
        from rich.panel import Panel
    except Exception as e:  # pragma: no cover
        print(f"UI unavailable ({e}). Install: pip install rich questionary")
        return

    console = Console()
    from . import cli  # deferred: cli imports tui for the command

    while True:
        s = _settings()
        access_saved = _access_ready()
        access = "[green]prepared[/]" if access_saved else "[yellow]setup needed[/]"
        console.print(Panel(
            f"[bold]{_opts_line(s)}[/]\n"
            f"[dim]Music:[/] {paths.default_music_dir()}\n"
            f"[dim]Access:[/] {access}",
            title="[bold cyan]lucidadl[/]", border_style="cyan", expand=False,
        ))

        if _is_first_run():
            console.print(Panel(
                "Welcome! Start with [bold]Set up lucidadl[/]. It checks the browser, "
                "lets you confirm the music folder, and prepares access to lucida.to.",
                title="First time here?", border_style="yellow", expand=False,
            ))

        menu = []
        if not access_saved:
            menu.append(Choice("✨  Set up lucidadl (recommended)", "onboarding"))
        menu += [
            Choice("⬇   Download music", "download"),
            Choice("🎶  Playlists — streaming link or an edited list", "playlist"),
            Choice("📻  YouTube Music (liked / playlists / albums / discovery)", "ytmusic"),
            Choice("📄  Download from a .txt file", "batch"),
        ]
        failed = cli._read_failed()
        pending_playlist = cli._pending_playlist_run()
        if pending_playlist:
            menu.append(Choice(
                f"🔁  Resume {pending_playlist.get('collection', 'playlist')}", "retry"))
        elif failed:
            menu.append(Choice(f"🔁  Retry failures ({len(failed)})", "retry"))
        menu += [
            Choice("⚙   Settings", "settings"),
            Choice("🧰  Help, access and diagnostics", "tools"),
            Choice("🚪  Quit", "quit"),
        ]
        action = questionary.select("What do you want to do?", choices=menu,
                                    qmark="►", instruction="(↑/↓, Enter)").ask()

        if action in (None, "quit"):
            console.print("See you soon.")
            return
        ran = False
        try:
            ran = _dispatch(action, s, console, cli, questionary)
        except KeyboardInterrupt:
            console.print("[yellow]Interrupted.[/]")
            ran = True
        except Exception as e:
            console.print(f"[red]Error: {e}[/]")
            ran = True
        if ran and action in _PAUSE_AFTER:
            try:
                questionary.text("Enter to return to the menu…").ask()
            except Exception:
                pass


def _dispatch(action, s, console, cli, questionary) -> bool:
    """Returns True if an action actually ran (worth pausing on), False if cancelled."""
    out = paths.default_music_dir()

    def _warn_browser():
        if not _access_ready():
            console.print("[dim]A browser may open briefly to get past "
                          "Cloudflare — that's normal.[/]")

    def go(items, kind, dedup, collection=None):
        _warn_browser()
        result = asyncio.run(cli._run(
            items, kind, s["service"], None, "original", out, hidden=False,
            jobs=s["jobs"], dedup=dedup, organize_on=True, to_fmt=s["to"],
            bitrate=s["bitrate"], keep_orig=s["keep_orig"], collection=collection,
            force=s["force"], aac_encoder=s.get("aac_encoder", "aac"),
        ))
        _show_run_summary(result, out, console)
        return result

    if action == "onboarding":
        return _onboarding_action(console, cli, questionary)

    if action == "download":
        return _download_action(s, console, cli, questionary, go)

    if action == "ytmusic":
        return _ytmusic_action(s, console, cli, questionary)

    if action == "track":
        q = _ask_text(questionary, "Track or URL:",
                      "(e.g. Daft Punk - Around the World ; empty = back)")
        if not q:
            return False
        go([q], "track", dedup=False)
        return True

    if action == "album":
        q = _ask_text(questionary, "Album or URL:",
                      "(e.g. Daft Punk - Discovery ; empty = back)")
        if not q:
            return False
        go([q], "album", dedup=False)
        return True

    if action == "playlist":
        from questionary import Choice
        source = questionary.select("Playlist source:", choices=[
            Choice("🔗  Public streaming link", "remote"),
            Choice("📄  Edited .txt list", "file"),
            Choice("← Back", "back"),
        ]).ask()
        if source in (None, "back"):
            return False
        if source == "remote":
            url = _ask_text(
                questionary, "Playlist URL:",
                "(public streaming playlist link; empty = back)",
            )
            if not url:
                return False
        else:
            raw_path = _ask_text(
                questionary, "Playlist text file:", "(one artist - title per line; empty = back)",
                default=cli.PLAYLIST_TEXT_PATH,
            )
            if not raw_path:
                return False
            file_path = os.path.abspath(os.path.expandvars(os.path.expanduser(
                raw_path.strip('"'))))
            if not os.path.isfile(file_path):
                console.print(f"[red]File not found: {file_path}[/]")
                return True
            items = cli._read_lines(file_path)
            if not items:
                console.print("[yellow]The playlist file is empty.[/]")
                return True
            name = _ask_text(questionary, "Playlist name:", "(empty = back)")
            if not name:
                return False
        mode = questionary.select("What should lucidadl do?", choices=[
            Choice("⬇   Download or resume this playlist", "download"),
            Choice("✓   Check every automatic match first", "check"),
            *([Choice("📄  Only extract and save the track list", "list")]
              if source == "remote" else []),
            Choice("← Back", "back"),
        ]).ask()
        if mode in (None, "back"):
            return False
        if not (source == "remote" and mode == "list"):
            _warn_browser()
        if source == "remote":
            asyncio.run(cli._playlist(
                url, mode == "list", s["service"], None, "original", out,
                hidden=False, jobs=s["jobs"], organize_on=True, to_fmt=s["to"],
                bitrate=s["bitrate"], keep_orig=s["keep_orig"], force=s["force"],
                check_matches=mode == "check",
                aac_encoder=s.get("aac_encoder", "aac")))
        elif mode == "check":
            asyncio.run(cli._check_playlist_matches(
                name, items, s["service"], None, hidden=False, jobs=s["jobs"],
                edit_path=file_path))
        else:
            asyncio.run(cli._download_playlist_items(
                name, items, file_path, s["service"], None, "original", out,
                hidden=False, jobs=s["jobs"], organize_on=True, to_fmt=s["to"],
                bitrate=s["bitrate"], keep_orig=s["keep_orig"], force=s["force"],
                aac_encoder=s.get("aac_encoder", "aac")))
        return True

    if action == "batch":
        return _batch_action(console, cli, questionary, go)

    if action == "retry":
        pending = cli._pending_playlist_run()
        if pending:
            _warn_browser()
            result = asyncio.run(cli._resume_playlist_run(pending))
            _show_run_summary(result, cli._playlist_run_options(pending)["out"], console)
            return True
        items = cli._read_failed()
        if not items:
            console.print("[yellow]No failures to retry.[/]")
            return False
        _warn_browser()
        result = asyncio.run(cli._retry(
            items, s["service"], None, "original", out, hidden=False, jobs=s["jobs"],
            organize_on=True, to_fmt=s["to"], bitrate=s["bitrate"],
            keep_orig=s["keep_orig"], force=s["force"],
            aac_encoder=s.get("aac_encoder", "aac"),
        ))
        _show_run_summary(result, out, console)
        return True

    if action == "settings":
        _settings_menu(s, console, questionary)
        return False

    if action == "tools":
        return _tools_action(console, cli, questionary)

    return False


def _onboarding_action(console, cli, questionary) -> bool:
    """Small first-run flow: confirm the destination, then prepare browser access."""
    folder = paths.default_music_dir()
    console.print(f"\nMusic will be saved in:\n[bold]{folder}[/]")
    keep = questionary.confirm("Use this folder?", default=True).ask()
    if keep is None:
        return False
    if not keep:
        chosen = _ask_text(questionary, "Music folder:", "(empty = cancel)")
        if not chosen:
            return False
        folder = paths.set_music_dir(chosen)
        try:
            os.makedirs(folder, exist_ok=True)
        except Exception as e:
            console.print(f"[red]Could not create the music folder: {e}[/]")
            return True
        console.print(f"[green]✓ Music folder saved: {folder}[/]")
    console.print("\nNext, lucidadl will prepare its browser access once.")
    return bool(asyncio.run(cli._setup()))


def _download_action(s, console, cli, questionary, go) -> bool:
    """Group the three everyday download paths behind one clear menu."""
    from questionary import Choice
    action = questionary.select("Download music:", choices=[
        Choice("🎵  Track — enter an artist, title or URL", "track"),
        Choice("💿  Album — enter an artist, album or URL", "album"),
        Choice("🔎  Search — browse results before downloading", "search"),
        Choice("← Back", "back"),
    ]).ask()
    if action in (None, "back"):
        return False
    if action == "search":
        return _search_action(s, console, cli, questionary, go)
    prompt = "Track or URL:" if action == "track" else "Album or URL:"
    example = ("(e.g. Daft Punk - Around the World ; empty = back)"
               if action == "track" else
               "(e.g. Daft Punk - Discovery ; empty = back)")
    value = _ask_text(questionary, prompt, example)
    if not value:
        return False
    go([value], action, dedup=False)
    return True


def _tools_action(console, cli, questionary) -> bool:
    from questionary import Choice
    action = questionary.select("Help and diagnostics:", choices=[
        Choice("🛡   Prepare or refresh access", "setup"),
        Choice("🩺  Check the installation", "doctor"),
        Choice("🌐  Test browser + lucida.to", "doctor-live"),
        Choice("🧹  Clean stale state and temporary files", "cleanup"),
        Choice("📂  Open the music folder", "openfolder"),
        Choice("📄  Open the last run log", "log"),
        Choice("← Back", "back"),
    ]).ask()
    if action in (None, "back"):
        return False
    if action == "setup":
        return bool(asyncio.run(cli._setup()))
    if action in ("doctor", "doctor-live"):
        asyncio.run(cli._doctor(live=action == "doctor-live"))
        return True
    if action == "cleanup":
        confirmed = questionary.confirm(
            "Remove missing state entries and .part files older than 24 hours?",
            default=True,
        ).ask()
        if not confirmed:
            return False
        cli._cleanup()
        return True
    if action == "openfolder":
        _open_path(paths.default_music_dir(), console)
        return False
    if os.path.exists(paths.LOG_PATH):
        _open_path(paths.LOG_PATH, console)
    else:
        console.print("[yellow]No download log yet.[/]")
    return False


def _search_action(s, console, cli, questionary, go) -> bool:
    from questionary import Choice
    q = _ask_text(questionary, "Search:", "(empty = back)")
    if not q:
        return False
    if not os.path.exists(paths.CLEARANCE_PATH):
        console.print("[dim]A browser may open briefly to get past "
                      "Cloudflare — that's normal.[/]")
    try:
        entries = asyncio.run(cli._search_entries(q, s["service"]))
    except Exception as e:
        console.print(f"[red]Search failed: {e} (try \"Prepare access\").[/]")
        return True
    if not entries:
        console.print("[yellow]No results.[/]")
        return True
    choices = []
    for kind, it in entries:
        tag = "💿" if kind == "album" else "🎵"
        alb = f"  [{it.get('album')}]" if it.get("album") else ""
        choices.append(Choice(f"{tag} {it.get('title', '?')} — {it.get('artist', '?')}{alb}",
                              (kind, it)))
    choices.append(Choice("← Cancel", "cancel"))
    pick = questionary.select("Result to download:", choices=choices).ask()
    if pick in (None, "cancel"):
        return False
    kind, item = pick
    go([item["url"]], kind, dedup=False)
    return True


def _batch_action(console, cli, questionary, go) -> bool:
    """Download a one-off batch from a user-owned text file; never edit that file."""
    from questionary import Choice
    which = questionary.select("What does the file contain?", choices=[
        Choice("🎵  Tracks — one search or URL per line", "tracks"),
        Choice("💿  Albums — one search or URL per line", "albums"),
        Choice("← Back", "back"),
    ]).ask()
    if which in (None, "back"):
        return False
    kind = "track" if which == "tracks" else "album"
    default = os.path.abspath(os.path.join(cli.INPUTS, f"{which}.txt"))
    raw_path = _ask_text(
        questionary, "Text file:",
        "(comments starting with # and blank lines are ignored; empty = back)",
        default=default,
    )
    if not raw_path:
        return False
    file_path = os.path.abspath(os.path.expandvars(os.path.expanduser(
        raw_path.strip('"'))))
    if not os.path.isfile(file_path):
        console.print(f"[red]File not found: {file_path}[/]")
        return True
    lines = cli._read_lines(file_path)
    if not lines:
        console.print("[yellow]The file contains no items to download.[/]")
        return True
    label = "tracks" if kind == "track" else "albums"
    confirmed = questionary.confirm(
        f"Download {len(lines)} {label} from {os.path.basename(file_path)}?",
        default=True,
    ).ask()
    if not confirmed:
        return False
    console.print(f"[dim]The source file will not be modified: {file_path}[/]")
    go(lines, kind, dedup=True)
    return True


# --- YouTube Music: pick a library entry without exposing its ID -----------

def _yt_playlist_choices(Choice, rows, id_key="playlist_id"):
    """Choices showing titles only; the ID stays in the hidden value."""
    return [Choice(row["title"], row[id_key]) for row in rows]


def _yt_pick_playlist(questionary, rows, message, id_key="playlist_id"):
    """Select a library entry from a list of names; return its hidden ID."""
    from questionary import Choice
    choices = _yt_playlist_choices(Choice, rows, id_key) + [Choice("← Back", "back")]
    pick = questionary.select(message, choices=choices).ask()
    return None if pick in (None, "back") else pick


def _yt_search_my_playlists(questionary, rows, console, id_key="playlist_id",
                            label="playlists"):
    """Filter library entries by a typed query; return the hidden ID or None."""
    from questionary import Choice
    while True:
        query = _ask_text(questionary, f"Search your {label}:",
                          "(part of the name; empty = back)")
        if not query:
            return None
        matches = [r for r in rows if query.casefold() in r["title"].casefold()]
        if not matches:
            console.print(f"[yellow]No {label} match that search — try again.[/]")
            continue
        choices = _yt_playlist_choices(Choice, matches, id_key) + [
            Choice("🔎  Search again", "again"),
            Choice("← Back", "back"),
        ]
        pick = questionary.select(f"Matching {label}:", choices=choices).ask()
        if pick == "again":
            continue
        return None if pick in (None, "back") else pick


def _yt_download_playlist_id(pid, _dl, questionary):
    """Ask for a limit, then download a chosen playlist by its hidden ID."""
    limit = _ask_limit(questionary)
    if limit is None:
        return False
    name, items = ytmusic.playlist_items(pid, limit=limit)
    _dl(name, items, f"ytmusic://playlist/{pid}")
    return True


def _yt_download_album_id(aid, _dl, questionary):
    """Ask for a limit, then download a chosen album by its hidden ID."""
    limit = _ask_limit(questionary)
    if limit is None:
        return False
    name, items = ytmusic.album_items(aid, limit=limit)
    _dl(name, items, f"ytmusic://album/{aid}")
    return True


def _ytmusic_action(s, console, cli, questionary) -> bool:
    """YouTube Music: auth, playlists, saved albums, liked songs, discovery."""
    from questionary import Choice
    out = paths.default_music_dir()
    if ytmusic.auth_configured():
        console.print(f"[green]✓ YouTube Music auth file present: {ytmusic.auth_path()}[/]")
    else:
        console.print("[yellow]YouTube Music auth is not set up yet — "
                      "pick an Auth option first.[/]")

    action = questionary.select("YouTube Music:", choices=[
        Choice("🔐  Auth: live browser (log in)", "auth_live"),
        Choice("🌐  Auth: import from browser cookies", "auth_browser"),
        Choice("📋  Auth: paste/setup headers (interactive)", "auth_paste"),
        Choice("📂  Auth: import auth file", "auth_file"),
        Choice("🔐  Auth: OAuth (durable, needs Google Cloud client id/secret)", "oauth"),
        Choice("✅  Test auth", "test_auth"),
        Choice("📃  Browse library playlists (pick one to download)", "playlists"),
        Choice("🎶  Download a playlist (search / URL / ID)", "playlist"),
        Choice("💿  Browse saved albums (pick one to download)", "albums"),
        Choice("💿  Download an album (search / URL / ID)", "album"),
        Choice("❤️   Download liked songs", "liked"),
        Choice("🌅  Daily discovery", "daily"),
        Choice("🗓️   Weekly discovery", "weekly"),
        Choice("← Back", "back"),
    ]).ask()
    if action in (None, "back"):
        return False

    def _dl(name, items, source):
        return cli._ytmusic_download(
            name, items, source, s["service"], None, "original", out,
            False, s["jobs"], True, s["to"], s["bitrate"], s["keep_orig"],
            s["force"], s.get("aac_encoder", "aac"),
        )

    try:
        if action == "auth_live":
            saved = asyncio.run(ytmusic.capture_browser_auth())
            console.print(f"[green]✓ YouTube Music auth saved: {saved}[/]")
        elif action == "auth_browser":
            browser = questionary.select("Browser:", choices=[
                Choice(n, n) for n in ytmusic.BROWSER_CHOICES
            ] + [Choice("← Back", "back")]).ask()
            if browser in (None, "back"):
                return True
            raw_profile = _ask_text(
                questionary, "Browser profile folder:",
                "(optional; Enter = default profile)")
            profile = (os.path.expanduser(raw_profile.strip('"'))
                       if raw_profile else None)
            saved = ytmusic.import_browser_auth(browser, profile, remember=True)
            console.print(f"[green]✓ YouTube Music auth saved: {saved}[/]")
            console.print("[dim]Cookies will be re-read from the browser on each run.[/]")
        elif action == "auth_paste":
            saved = ytmusic.interactive_auth()
            console.print(f"[green]✓ YouTube Music auth saved: {saved}[/]")
        elif action == "auth_file":
            raw_path = _ask_text(questionary, "Auth file:",
                                 "(browser.json / headers JSON; empty = back)")
            if not raw_path:
                return True
            path = os.path.abspath(os.path.expanduser(raw_path.strip('"')))
            saved = ytmusic.save_auth_file(path)
            console.print(f"[green]✓ YouTube Music auth saved: {saved}[/]")
        elif action == "oauth":
            saved_id, saved_secret = ytmusic.oauth_credentials()
            client_id = _ask_text(
                questionary, "OAuth client id:",
                "(Google Cloud OAuth client id; empty = keep existing)",
                default=saved_id or "")
            client_secret = _ask_password(
                questionary, "OAuth client secret (hidden; empty = keep existing):")
            client_id = client_id or saved_id or ""
            client_secret = client_secret or saved_secret or ""
            if not client_id or not client_secret:
                console.print(
                    "[red]✗ Missing OAuth credentials. Set "
                    "ytmusic_oauth_client_id / ytmusic_oauth_client_secret in "
                    "config, or env YTMUSIC_CLIENT_ID / YTMUSIC_CLIENT_SECRET.[/]")
                return True
            cfg = paths.load_config()
            cfg["ytmusic_oauth_client_id"] = client_id
            cfg["ytmusic_oauth_client_secret"] = client_secret
            paths.save_config(cfg)
            console.print("[yellow]A browser window will open for Google consent. "
                          "Log in and return to the terminal.[/]")
            saved = ytmusic.save_oauth_auth(client_id, client_secret)
            console.print(f"[green]✓ YouTube Music OAuth auth saved: {saved}[/]")
        elif action == "test_auth":
            ytmusic.verify_auth()
            console.print("[green]✓ YouTube Music auth is valid.[/]")
        elif action == "playlists":
            rows = ytmusic.library_playlists()
            if not rows:
                console.print("[yellow]No YouTube Music library playlists found.[/]")
            else:
                pid = _yt_pick_playlist(questionary, rows,
                                        "Your YouTube Music playlists:")
                if pid:
                    _yt_download_playlist_id(pid, _dl, questionary)
        elif action == "liked":
            limit = _ask_limit(questionary)
            if limit is None:
                return True
            items = ytmusic.liked_items(limit=limit)
            _dl("YouTube Music Liked Songs", items, "ytmusic://liked")
        elif action == "playlist":
            source = questionary.select("Which playlist?", choices=[
                Choice("🔎  Search my playlists", "search"),
                Choice("🔗  Paste URL or ID", "paste"),
                Choice("← Back", "back"),
            ]).ask()
            if source in (None, "back"):
                return True
            if source == "search":
                rows = ytmusic.library_playlists()
                if not rows:
                    console.print("[yellow]No YouTube Music library playlists found.[/]")
                    return True
                pid = _yt_search_my_playlists(questionary, rows, console)
                if pid:
                    _yt_download_playlist_id(pid, _dl, questionary)
            else:  # paste URL/ID — original behaviour
                url = _ask_text(questionary, "Playlist URL or ID:",
                                "(?list=… link or playlist ID; empty = back)")
                if not url:
                    return True
                limit = _ask_limit(questionary)
                if limit is None:
                    return True
                name, items = ytmusic.playlist_items(url, limit=limit)
                _dl(name, items, f"ytmusic://playlist/{ytmusic.playlist_id(url)}")
        elif action == "albums":
            rows = ytmusic.library_albums()
            if not rows:
                console.print("[yellow]No saved YouTube Music albums found.[/]")
            else:
                aid = _yt_pick_playlist(questionary, rows,
                                        "Your saved YouTube Music albums:",
                                        id_key="album_id")
                if aid:
                    _yt_download_album_id(aid, _dl, questionary)
        elif action == "album":
            source = questionary.select("Which album?", choices=[
                Choice("🔎  Search my albums", "search"),
                Choice("🔗  Paste URL or ID", "paste"),
                Choice("← Back", "back"),
            ]).ask()
            if source in (None, "back"):
                return True
            if source == "search":
                rows = ytmusic.library_albums()
                if not rows:
                    console.print("[yellow]No saved YouTube Music albums found.[/]")
                    return True
                aid = _yt_search_my_playlists(questionary, rows, console,
                                              id_key="album_id", label="albums")
                if aid:
                    _yt_download_album_id(aid, _dl, questionary)
            else:  # paste URL/ID
                value = _ask_text(questionary, "Album URL or ID:",
                                  "(browse link or album ID; empty = back)")
                if not value:
                    return True
                limit = _ask_limit(questionary)
                if limit is None:
                    return True
                name, items = ytmusic.album_items(value, limit=limit)
                _dl(name, items, f"ytmusic://album/{ytmusic.album_id(value)}")
        elif action in ("daily", "weekly"):
            period = action
            mode = questionary.select(
                "Discovery source:",
                default=s.get("ytmusic_discovery") or ytmusic.discovery_mode(),
                choices=list(ytmusic.DISCOVERY_MODES)).ask()
            if mode is None:
                return True
            limit = _ask_limit(questionary)
            if limit is None:
                return True
            today = dt.date.today()
            if period == "weekly":
                year, week, _ = today.isocalendar()
                label = f"Weekly {year}-W{week:02d}"
                source = f"ytmusic://weekly/{year}-W{week:02d}"
            else:
                label = f"Daily {today.isoformat()}"
                source = f"ytmusic://daily/{today.isoformat()}"
            items = ytmusic.discovery_items(period, mode=mode, limit=limit)
            if not items:
                console.print("[yellow]No discovery tracks found.[/]")
                return True
            counts = ytmusic.source_counts(items)
            console.print(f"{len(items)} track(s) from {len(counts)} source(s):")
            for name, count in counts:
                console.print(f"  {count:>3}  {name}")
            confirmed = questionary.confirm("Download these tracks?",
                                            default=True).ask()
            if not confirmed:
                return True
            _dl(f"YouTube Music {label}", items, source)
    except ytmusic.YTMusicError as e:
        console.print(f"[red]✗ {e}[/]")
    except Exception as e:
        console.print(f"[red]Error: {e}[/]")
    return True


# --- settings : scroll a list, edit ONE row, ← Back to leave ----------------

def _settings_menu(s, console, questionary) -> None:
    from questionary import Choice
    while True:
        choice = questionary.select(
            "Settings — choose an item to change:",
            choices=[
                Choice(f"Parallel downloads: {s['jobs']}", "jobs"),
                Choice(f"Service: {s['service']}", "service"),
                Choice(f"Transcoding: {_to_label(s)}", "to"),
                Choice(f"Keep the original FLAC: {_onoff(s['keep_orig'])}", "keep"),
                Choice(f"Force re-download: {_onoff(s['force'])}", "force"),
                Choice(f"AAC encoder (AAC/M4A): {s['aac_encoder']}", "aac_encoder"),
                Choice(f"YT Music discovery: {s['ytmusic_discovery']}", "ytmusic_discovery"),
                Choice(f"Folder format: {organize.folder_format()}", "folder_format"),
                Choice(f"Playlist folder format: {organize.playlist_folder_format()}",
                       "playlist_folder_format"),
                Choice(f"Music folder: {paths.default_music_dir()}", "music"),
                Choice("← Back", "back"),
            ],
            qmark="⚙", instruction="(↑/↓, Enter ; Esc = back)",
        ).ask()
        if choice in (None, "back"):
            return
        _edit_setting(choice, s, console, questionary)


def _edit_setting(key, s, console, questionary) -> None:
    if key == "jobs":
        v = questionary.text("Parallel downloads (1–100):", default=str(s["jobs"]),
                             validate=lambda x: x.isdigit() and 1 <= int(x) <= 100).ask()
        if not v:
            return
        s["jobs"] = int(v)
        _save_settings(s)
    elif key == "service":
        v = questionary.select("Service:",
                               default=s["service"] if s["service"] in _SERVICES else "qobuz",
                               choices=_SERVICES).ask()
        if not v:
            return
        s["service"] = v
        _save_settings(s)
    elif key == "to":
        cur = s["to"] if s["to"] in transcode.CHOICES else _TO_NONE
        to = questionary.select("Local transcoding (ffmpeg):", default=cur,
                                choices=[_TO_NONE] + list(transcode.CHOICES)).ask()
        if to is None:
            return
        s["to"] = None if to == _TO_NONE else to
        if s["to"]:
            br = questionary.text("Bitrate (e.g. 320k, 256k, 192k ; empty = default):",
                                  default=s["bitrate"] or "").ask()
            s["bitrate"] = (br or "").strip() or None
        else:
            s["bitrate"] = None
        _save_settings(s)
    elif key == "keep":
        v = questionary.confirm("Keep the original FLAC next to the transcoded file?",
                                default=s["keep_orig"]).ask()
        if v is None:
            return
        s["keep_orig"] = bool(v)
        _save_settings(s)
    elif key == "force":
        v = questionary.confirm("Force re-download (ignore dedup)?",
                                default=s["force"]).ask()
        if v is None:
            return
        s["force"] = bool(v)
        _save_settings(s)
    elif key == "aac_encoder":
        v = questionary.select("AAC encoder (for --to aac/m4a):",
                               default=s["aac_encoder"] if s["aac_encoder"] in _AAC_ENCODERS
                               else "aac",
                               choices=_AAC_ENCODERS).ask()
        if not v:
            return
        s["aac_encoder"] = v
        _save_settings(s)
    elif key == "ytmusic_discovery":
        cur = s["ytmusic_discovery"] if s["ytmusic_discovery"] in ytmusic.DISCOVERY_MODES \
            else ytmusic.discovery_mode()
        v = questionary.select("YouTube Music discovery source:", default=cur,
                               choices=list(ytmusic.DISCOVERY_MODES)).ask()
        if not v:
            return
        s["ytmusic_discovery"] = v
        _save_settings(s)
    elif key in ("folder_format", "playlist_folder_format"):
        cur = (organize.folder_format() if key == "folder_format"
               else organize.playlist_folder_format())
        v = _ask_text(questionary, "Folder path template:", "(empty = cancel)", default=cur)
        if not v:
            return
        cfg = paths.load_config()
        cfg[key] = v
        paths.save_config(cfg)
    elif key == "music":
        m = questionary.text("Music folder:", default=paths.default_music_dir()).ask()
        if not m or not m.strip():
            return
        paths.set_music_dir(m.strip())
        try:
            os.makedirs(paths.default_music_dir(), exist_ok=True)
        except Exception:
            pass
    console.print("[green]✓ Saved.[/]")
