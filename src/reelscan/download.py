"""Fetch a video (Instagram, YouTube, or anything yt-dlp supports) or take a local file.

Instagram posts can also be carousels (slideshows) of images and videos, or a
single image. Those are downloaded slide by slide into slides/ instead.
"""

from __future__ import annotations

import re
import shutil
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

from yt_dlp import YoutubeDL
from yt_dlp.networking import Request
from yt_dlp.utils import DownloadError


class FetchError(RuntimeError):
    pass


@dataclass
class Reel:
    id: str
    url: str
    video: Path | None       # None for image-only posts and carousels
    platform: str = "local"  # instagram, youtube, local, or another yt-dlp site
    author: str = ""         # handle without @
    author_name: str = ""    # display name / channel name
    title: str = ""          # the video's own title (YouTube); Instagram has none
    posted: str = ""         # YYYY-MM-DD
    duration: float = 0.0
    caption: str = ""        # Instagram caption / YouTube description
    likes: int | None = None
    comments: int | None = None
    views: int | None = None
    chapters: list[dict] = field(default_factory=list)  # [{start, title}]
    slides: list[dict] = field(default_factory=list)    # carousels: [{n, kind, file}]


_ID_PATTERNS = [
    re.compile(r"instagram\.com/(?:[^/]+/)?(?:reels?|p|tv)/([A-Za-z0-9_-]+)"),
    re.compile(r"(?:youtube\.com/(?:watch\?(?:[^#]*&)?v=|shorts/|live/|embed/|v/)|youtu\.be/)"
               r"([A-Za-z0-9_-]{11})"),
]
_IMAGE_EXT = {"image/jpeg": ".jpg", "image/png": ".png", "image/webp": ".webp", "image/heic": ".heic"}


def video_id(url: str) -> str | None:
    for pattern in _ID_PATTERNS:
        if m := pattern.search(url):
            return m.group(1)
    return None


def slug(text: str, limit: int = 40) -> str:
    text = re.sub(r"[^A-Za-z0-9._-]+", "-", text).strip("-._")
    return text[:limit] or "unknown"


def _options(dest: Path, cookies_browser: str | None, outtmpl: str = "video.%(ext)s") -> dict:
    opts = {
        "outtmpl": str(dest / outtmpl),
        # 720p is plenty to read on-screen text and keeps long videos small.
        "format": "bv*[height<=720]+ba/b[height<=720]/bv*+ba/b",
        "merge_output_format": "mp4",
        "noplaylist": True,       # watch?v=X&list=Y -> just X
        "playlist_items": "1",
        "quiet": True,
        "no_warnings": True,
        "noprogress": True,
    }
    if cookies_browser:
        opts["cookiesfrombrowser"] = (cookies_browser,)
    return opts


def _login_hint(error: Exception) -> str:
    msg = str(error).lower()
    if any(k in msg for k in ("login", "sign in", "rate-limit", "not a bot", "not available",
                              "private video", "private account", "is private", "cookies",
                              "age-restricted", "confirm your age", "empty media response",
                              "registered users")):
        return ("\n  The site wants a logged-in session for this one. Re-run with"
                " --cookies-from-browser chrome (or safari/firefox), or set"
                " REEL_COOKIES_BROWSER in .env.")
    return ""


def fetch_url(url: str, dest: Path, cookies_browser: str | None = None) -> Reel:
    """Download a video or an Instagram slideshow into `dest` and return its metadata."""
    dest.mkdir(parents=True, exist_ok=True)
    opts = _options(dest, cookies_browser)
    # Instagram image posts have no video formats: don't fail, they are handled below.
    opts["ignore_no_formats_error"] = "instagram.com" in url
    try:
        with YoutubeDL(opts) as ydl:
            if "instagram.com" not in url:
                info = ydl.sanitize_info(ydl.extract_info(url, download=True))
            else:
                # Look before downloading: a post may be a carousel or a single image.
                raw = ydl.extract_info(url, download=False, process=False)
                entries = list(raw.get("entries") or []) if raw.get("_type") == "playlist" else [raw]
                if len(entries) == 1 and entries[0].get("formats"):
                    info = ydl.sanitize_info(ydl.process_ie_result(raw, download=True))
                else:
                    return _fetch_slides(ydl, raw, entries, url, dest, opts)
    except DownloadError as e:
        raise FetchError(f"Could not download {url}: {e}{_login_hint(e)}") from e

    if info.get("_type") == "playlist" and info.get("entries"):
        info = info["entries"][0]

    done = [Path(d["filepath"]) for d in info.get("requested_downloads") or [] if d.get("filepath")]
    video = next((p for p in done if p.exists()), None) or next(dest.glob("video.*"), None)
    if video is None:
        raise FetchError(f"Download finished but no video file was written for {url}")
    return _reel_from_info(info, url, video)


def _fetch_slides(ydl: YoutubeDL, raw: dict, entries: list[dict], url: str, dest: Path,
                  opts: dict) -> Reel:
    """Download every slide of a carousel (or a single-image post) into dest/slides/."""
    slides_dir = dest / "slides"
    slides_dir.mkdir(parents=True, exist_ok=True)
    common = {k: raw.get(k) for k in ("extractor", "extractor_key", "webpage_url")}
    slides = []
    for n, entry in enumerate(entries, 1):
        stem = f"{n:02d}"
        if entry.get("formats"):  # a video slide
            with YoutubeDL({**opts, "outtmpl": str(slides_dir / f"{stem}.%(ext)s")}) as one:
                one.process_ie_result({**common, **entry}, download=True)
            file = next(slides_dir.glob(f"{stem}.*"), None)
            kind = "video"
        elif thumbs := entry.get("thumbnails"):  # an image slide: take the largest version
            # yt-dlp lists versions worst to best; Instagram often omits the sizes, and the
            # first entries are small square crops. Largest known size wins, else the last one.
            best = thumbs[max(range(len(thumbs)), key=lambda i: (
                (thumbs[i].get("width") or 0) * (thumbs[i].get("height") or 0), i))]
            with ydl.urlopen(Request(best["url"], headers={"Referer": "https://www.instagram.com/"})) as r:
                ext = _IMAGE_EXT.get(r.headers.get("Content-Type", "").split(";")[0], ".jpg")
                file = slides_dir / f"{stem}{ext}"
                file.write_bytes(r.read())
            kind = "image"
        else:
            continue
        if file:
            slides.append({"n": n, "kind": kind, "file": f"slides/{file.name}"})

    if not slides:
        raise FetchError(f"Found no images or videos in {url}")
    info = {**raw, **{k: v for k, v in entries[0].items() if k not in raw}}
    reel = _reel_from_info(ydl.sanitize_info(info), url, video=None)
    reel.slides = slides
    return reel


def _reel_from_info(info: dict, url: str, video: Path | None) -> Reel:
    posted = ""
    if info.get("timestamp"):
        posted = datetime.fromtimestamp(info["timestamp"]).strftime("%Y-%m-%d")
    elif info.get("upload_date"):
        d = info["upload_date"]
        posted = f"{d[:4]}-{d[4:6]}-{d[6:]}"

    platform = (info.get("extractor_key") or info.get("extractor") or "web").lower()
    if platform == "youtube":
        handle = info.get("uploader_id") or ""
        author = handle.lstrip("@") if handle.startswith("@") else (info.get("channel") or handle)
        author_name = info.get("channel") or info.get("uploader") or ""
        title = info.get("title") or ""
    else:  # Instagram: channel is the username, uploader the display name
        author = info.get("channel") or info.get("uploader_id") or info.get("uploader") or ""
        author_name = info.get("uploader") or ""
        title = ""

    chapters = [{"start": c.get("start_time", 0), "title": c.get("title", "")}
                for c in info.get("chapters") or []]

    return Reel(
        id=video_id(url) or info.get("id") or slug(url),
        url=info.get("webpage_url") or url,
        video=video,
        platform=platform,
        author=author,
        author_name=author_name,
        title=title,
        posted=posted,
        duration=float(info.get("duration") or 0),
        caption=(info.get("description") or "").strip(),
        likes=info.get("like_count"),
        comments=info.get("comment_count"),
        views=info.get("view_count"),
        chapters=chapters,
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
