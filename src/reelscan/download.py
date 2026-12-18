"""Fetch a reel (or take a local video file) and normalise its metadata."""

from __future__ import annotations

import re
import shutil
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

from yt_dlp import YoutubeDL
from yt_dlp.utils import DownloadError


class FetchError(RuntimeError):
    pass


@dataclass
class Reel:
    id: str
    url: str
    video: Path
    author: str = ""
    author_name: str = ""
    posted: str = ""  # YYYY-MM-DD
    duration: float = 0.0
    caption: str = ""
    likes: int | None = None
    comments: int | None = None
    views: int | None = None
    extra: dict = field(default_factory=dict)


_SHORTCODE = re.compile(r"instagram\.com/(?:[^/]+/)?(?:reels?|p|tv)/([A-Za-z0-9_-]+)")


def shortcode(url: str) -> str | None:
    m = _SHORTCODE.search(url)
    return m.group(1) if m else None


def slug(text: str, limit: int = 40) -> str:
    text = re.sub(r"[^A-Za-z0-9._-]+", "-", text).strip("-._")
    return text[:limit] or "unknown"


def fetch_url(url: str, dest: Path, cookies_browser: str | None = None) -> Reel:
    """Download a reel into `dest` (a scratch folder) and return its metadata."""
    dest.mkdir(parents=True, exist_ok=True)
    opts = {
        "outtmpl": str(dest / "video.%(ext)s"),
        "format": "bv*+ba/b",
        "merge_output_format": "mp4",
        "playlist_items": "1",  # carousels: first video only
        "quiet": True,
        "no_warnings": True,
        "noprogress": True,
    }
    if cookies_browser:
        opts["cookiesfrombrowser"] = (cookies_browser,)

    try:
        with YoutubeDL(opts) as ydl:
            info = ydl.sanitize_info(ydl.extract_info(url, download=True))
    except DownloadError as e:
        hint = ""
        msg = str(e).lower()
        if any(k in msg for k in ("login", "rate-limit", "not available", "private", "cookies")):
            hint = (
                "\n  Instagram wants a logged-in session for this one. Re-run with"
                " --cookies-from-browser chrome (or safari/firefox), or set"
                " REEL_COOKIES_BROWSER in .env."
            )
        raise FetchError(f"Could not download {url}: {e}{hint}") from e

    if info.get("_type") == "playlist" and info.get("entries"):
        info = info["entries"][0]

    done = [Path(d["filepath"]) for d in info.get("requested_downloads") or [] if d.get("filepath")]
    video = next((p for p in done if p.exists()), None) or next(dest.glob("video.*"), None)
    if video is None:
        raise FetchError(f"Download finished but no video file was written for {url}")

    posted = ""
    if info.get("timestamp"):
        posted = datetime.fromtimestamp(info["timestamp"]).strftime("%Y-%m-%d")
    elif info.get("upload_date"):
        d = info["upload_date"]
        posted = f"{d[:4]}-{d[4:6]}-{d[6:]}"

    return Reel(
        id=info.get("id") or shortcode(url) or slug(url),
        url=info.get("webpage_url") or url,
        video=video,
        author=info.get("channel") or info.get("uploader_id") or "",
        author_name=info.get("uploader") or "",
        posted=posted,
        duration=float(info.get("duration") or 0),
        caption=(info.get("description") or "").strip(),
        likes=info.get("like_count"),
        comments=info.get("comment_count"),
        views=info.get("view_count"),
    )


def from_file(path: Path, dest: Path) -> Reel:
    """Use a video that is already on disk (screen recording, AirDrop, etc.)."""
    if not path.is_file():
        raise FetchError(f"No such file: {path}")
    dest.mkdir(parents=True, exist_ok=True)
    video = dest / f"video{path.suffix.lower() or '.mp4'}"
    shutil.copy2(path, video)
    return Reel(
        id=slug(path.stem),
        url=str(path.resolve()),
        video=video,
        author="local",
        posted=datetime.fromtimestamp(path.stat().st_mtime).strftime("%Y-%m-%d"),
    )
