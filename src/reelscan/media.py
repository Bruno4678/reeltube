"""ffmpeg and image helpers: probe, frame sampling, contact sheets."""

from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont, ImageOps


def require_ffmpeg() -> None:
    missing = [t for t in ("ffmpeg", "ffprobe") if shutil.which(t) is None]
    if missing:
        raise SystemExit(f"Missing {', '.join(missing)}. Install it with:  brew install ffmpeg")


def probe(video: Path) -> dict:
    out = subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries", "format=duration:stream=codec_type",
         "-of", "json", str(video)],
        capture_output=True, text=True, check=True,
    ).stdout
    data = json.loads(out)
    kinds = {s.get("codec_type") for s in data.get("streams", [])}
    return {
        "duration": float(data.get("format", {}).get("duration") or 0),
        "has_audio": "audio" in kinds,
        "has_video": "video" in kinds,
    }


def sample_frames(video: Path, out_dir: Path, every: float = 1.0) -> list[tuple[float, Path]]:
    """One frame every `every` seconds, scaled to 960px tall. Returns (timestamp, path)."""
    out_dir.mkdir(parents=True, exist_ok=True)
    subprocess.run(
        ["ffmpeg", "-v", "error", "-y", "-i", str(video),
         "-vf", f"fps=1/{every},scale=-2:'min(960,ih)'", "-q:v", "3",
         str(out_dir / "%05d.jpg")],
        check=True,
    )
    frames = sorted(out_dir.glob("*.jpg"))
    return [(i * every, p) for i, p in enumerate(frames)]


def contact_sheet(items: list[tuple[str, Path]], out: Path, cols: int = 4, max_tiles: int = 12,
                  tile_w: int = 270) -> Path | None:
    """A labelled grid of images (video frames or slides), so the visuals can be read at a glance.

    `items` are (label, image path). With more than `max_tiles`, evenly spaced ones are picked.
    """
    if not items:
        return None
    n = min(len(items), max_tiles)
    step = len(items) / n
    picks = [items[int(i * step)] for i in range(n)]

    with Image.open(picks[0][1]) as first:
        tile_h = round(tile_w * first.height / first.width)
    rows = -(-n // cols)
    sheet = Image.new("RGB", (cols * tile_w, rows * tile_h), "black")
    draw = ImageDraw.Draw(sheet)
    font = ImageFont.load_default(size=22)

    for i, (label, path) in enumerate(picks):
        with Image.open(path) as im:
            im = ImageOps.contain(im.convert("RGB"), (tile_w, tile_h))  # keep aspect, letterbox
        x, y = (i % cols) * tile_w, (i // cols) * tile_h
        sheet.paste(im, (x + (tile_w - im.width) // 2, y + (tile_h - im.height) // 2))
        draw.rectangle((x, y, x + draw.textlength(label, font=font) + 12, y + 30), fill="black")
        draw.text((x + 6, y + 3), label, fill="white", font=font)

    sheet.save(out, quality=85)
    return out


def fmt_ts(seconds: float) -> str:
    s = int(seconds)
    h, m, s = s // 3600, s % 3600 // 60, s % 60
    return f"{h}:{m:02d}:{s:02d}" if h else f"{m:02d}:{s:02d}"
