"""Command line entry point.

    reel <url-or-video-file> [...]   scan Instagram reels, YouTube videos, local files
    reel index                       rebuild reels/INDEX.md
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import sys
import time
from pathlib import Path

from . import media, note
from .download import FetchError, fetch_url, from_file, slug, video_id
from .transcribe import DEFAULT_MODEL

ROOT = Path(__file__).resolve().parents[2]
MAX_OCR_FRAMES = 300  # long videos get a wider frame interval


def _load_env() -> None:
    env = ROOT / ".env"
    if not env.is_file():
        return
    for line in env.read_text().splitlines():
        key, sep, value = line.strip().partition("=")
        if sep and not key.startswith("#"):
            os.environ.setdefault(key.strip(), value.strip().strip("'\""))


def _library() -> Path:
    lib = Path(os.environ.get("REEL_LIBRARY") or ROOT / "reels")
    lib.mkdir(parents=True, exist_ok=True)
    return lib


def _existing(library: Path, reel_id: str) -> Path | None:
    return next((p for p in library.glob(f"*_{reel_id}") if (p / "note.md").exists()), None)


def scan(target: str, args: argparse.Namespace, library: Path) -> Path:
    is_file = Path(target).expanduser().exists()
    known_id = slug(Path(target).stem) if is_file else video_id(target)
    if known_id and not args.force and (done := _existing(library, known_id)):
        print(f"• already saved: {done / 'note.md'}  (use --force to redo)")
        return done / "note.md"

    incoming = library / ".incoming" / f"{int(time.time() * 1000)}"
    t0 = time.time()
    print(f"→ {target}")
    try:
        if is_file:
            reel = from_file(Path(target).expanduser(), incoming)
        else:
            print("  downloading…")
            reel = fetch_url(target, incoming, args.cookies_from_browser)
    except Exception:
        shutil.rmtree(incoming, ignore_errors=True)
        raise

    folder = library / f"{reel.posted or time.strftime('%Y-%m-%d')}_{slug(reel.author or 'unknown', 30)}_{reel.id}"
    if folder.exists():
        shutil.rmtree(folder)
    incoming.rename(folder)
    reel.video = folder / reel.video.name

    info = media.probe(reel.video)
    reel.duration = reel.duration or info["duration"]
    print(f"  {reel.platform} · {media.fmt_ts(reel.duration)} long")

    frames, ocr_blocks, sheet = [], [], None
    if info["has_video"]:
        every = max(args.frame_every, reel.duration / MAX_OCR_FRAMES)
        print(f"  reading on-screen text (a frame every {every:.0f}s)…")
        frames = media.sample_frames(reel.video, folder / "frames", every=every)
        sheet = media.contact_sheet(frames, folder / "frames.jpg")
        if not args.no_ocr:
            from .ocr import read_frames
            ocr_blocks = read_frames(frames)

    transcript = None
    if info["has_audio"]:
        print("  transcribing audio…")
        from .transcribe import transcribe
        transcript = transcribe(reel.video, model=args.model, language=args.language)

    data = {
        "reel": {k: (str(v) if isinstance(v, Path) else v) for k, v in vars(reel).items()},
        "transcript": transcript,
        "on_screen_text": ocr_blocks,
    }
    (folder / "data.json").write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    path = note.write_note(folder, reel, transcript, ocr_blocks, sheet)

    if not args.keep_frames:
        shutil.rmtree(folder / "frames", ignore_errors=True)
    if args.no_video:
        reel.video.unlink(missing_ok=True)

    words = len((transcript or {}).get("text", "").split())
    lang = (transcript or {}).get("language") or "-"
    print(f"✓ {path}\n  {time.time() - t0:.0f}s · language {lang} · {words} spoken words · "
          f"{len(ocr_blocks)} on-screen text blocks")
    return path


def main(argv: list[str] | None = None) -> int:
    _load_env()
    argv = sys.argv[1:] if argv is None else argv
    library = _library()

    if argv[:1] == ["index"]:
        print(note.rebuild_index(library))
        return 0

    p = argparse.ArgumentParser(prog="reel", description="Scan Instagram reels and YouTube videos into Markdown notes.")
    p.add_argument("targets", nargs="+", help="Instagram/YouTube URLs and/or local video files")
    p.add_argument("--cookies-from-browser", default=os.environ.get("REEL_COOKIES_BROWSER") or None,
                   metavar="BROWSER", help="use your Instagram/YouTube login from chrome/safari/firefox/brave")
    p.add_argument("--model", default=os.environ.get("REEL_WHISPER_MODEL") or DEFAULT_MODEL,
                   help=f"Whisper model (default {DEFAULT_MODEL})")
    p.add_argument("--language", default=os.environ.get("REEL_LANGUAGE") or None,
                   help="force the spoken language, e.g. es or en (default: auto-detect)")
    p.add_argument("--frame-every", type=float, default=1.0,
                   help="min seconds between OCR frames (long videos use fewer frames)")
    p.add_argument("--no-ocr", action="store_true", help="skip on-screen text")
    p.add_argument("--keep-frames", action="store_true", help="keep every sampled frame")
    p.add_argument("--no-video", action="store_true", help="delete the video after scanning")
    p.add_argument("--force", action="store_true", help="re-scan reels that are already saved")
    args = p.parse_args(argv)

    media.require_ffmpeg()
    failed = 0
    for target in args.targets:
        try:
            scan(target, args, library)
        except FetchError as e:
            failed += 1
            print(f"✗ {e}", file=sys.stderr)
        except Exception as e:  # keep going with the other reels
            failed += 1
            print(f"✗ {target}: {type(e).__name__}: {e}", file=sys.stderr)
    note.rebuild_index(library)
    shutil.rmtree(library / ".incoming", ignore_errors=True)
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
