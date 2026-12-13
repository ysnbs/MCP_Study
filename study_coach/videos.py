"""Find real YouTube videos for a lesson, with no API key (uses yt-dlp's search).

The MCP server talks over stdout, so this module must never print anything.
All yt-dlp messages go to a silent logger, and any error just gives an empty list.
"""

import yt_dlp

FLAVOUR = {1: "explained simply", 2: "tutorial with examples", 3: "full lecture advanced"}


class _SilentLogger:
    """Swallows every yt-dlp message so nothing reaches stdout."""

    def debug(self, msg):
        pass

    def info(self, msg):
        pass

    def warning(self, msg):
        pass

    def error(self, msg):
        pass


YDL_OPTIONS = {
    "extract_flat": True,  # only read the search results page, don't open each video
    "skip_download": True,
    "quiet": True,
    "no_warnings": True,
    "noprogress": True,
    "logger": _SilentLogger(),
    "socket_timeout": 10,  # seconds, so a lesson never hangs for long
    "retries": 1,
}


def format_duration(seconds) -> str:
    """Turn 754 into '12:34' and 3725 into '1:02:05'. Unknown -> ''."""
    if not seconds:
        return ""
    minutes, secs = divmod(int(seconds), 60)
    hours, minutes = divmod(minutes, 60)
    if hours:
        return f"{hours}:{minutes:02d}:{secs:02d}"
    return f"{minutes}:{secs:02d}"


def _is_usable(entry: dict) -> bool:
    """Keep normal videos only: no Shorts, no live streams, no entries without an id."""
    if not entry or not entry.get("id"):
        return False
    if "/shorts/" in (entry.get("url") or ""):
        return False
    if entry.get("live_status") in ("is_live", "is_upcoming") or entry.get("is_live"):
        return False
    return True


def _to_video(entry: dict) -> dict:
    """Keep just the fields a lesson needs."""
    return {
        "title": entry.get("title") or "",
        "channel": entry.get("channel") or entry.get("uploader") or "",
        "duration": format_duration(entry.get("duration")),
        "url": f"https://www.youtube.com/watch?v={entry['id']}",
    }


def search_videos(topic: str, lesson: int, max_results: int = 5) -> list[dict]:
    """Search YouTube for videos that fit the lesson. Returns [] on any problem."""
    query = f"{topic} {FLAVOUR.get(lesson, '')}".strip()
    # Ask for a few extra results, because some get filtered out (Shorts, live).
    search = f"ytsearch{max_results + 5}:{query}"
    try:
        with yt_dlp.YoutubeDL(YDL_OPTIONS) as ydl:
            info = ydl.extract_info(search, download=False)
    except Exception:
        return []
    entries = (info or {}).get("entries") or []
    videos = [_to_video(e) for e in entries if _is_usable(e)]
    return videos[:max_results]
