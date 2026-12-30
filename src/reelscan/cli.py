"""Command line entry point.

    reel <url-or-video-file> [...]   scan Instagram reels/slideshows, YouTube videos, local files
    reel index                       rebuild reels/INDEX.md
    reel pdf [url|id|folder ...]     make a PDF for each finished note (all if none given)
                                     and file a copy by topic in ~/Downloads/reeltube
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

    if reel.slides:
        path, stats = _scan_slides(reel, folder, args)
    else:
        reel.video = folder / reel.video.name
        print(f"  {reel.platform} · video")
        v = analyse_video(reel.video, folder / "frames", args)
        reel.duration = reel.duration or v["duration"]
        sheet = media.contact_sheet([(media.fmt_ts(t), p) for t, p in v.pop("frames")],
                                    folder / "frames.jpg")
        _write_data(folder, reel, transcript=v["transcript"], on_screen_text=v["on_screen_text"],
                    subtitle_lines_removed=v["subtitle_lines_removed"])
        path = note.write_note(folder, reel, v["transcript"], v["on_screen_text"], sheet,
                               v["subtitle_lines_removed"])
        stats = _stats(v)

    if not args.keep_frames:
        shutil.rmtree(folder / "frames", ignore_errors=True)
    if args.no_video:
        for video in [reel.video] + [folder / s["file"] for s in reel.slides if s["kind"] == "video"]:
            if video:
                video.unlink(missing_ok=True)

    print(f"✓ {path}\n  {time.time() - t0:.0f}s · {stats}")
    return path


def analyse_video(video: Path, frames_dir: Path, args: argparse.Namespace, indent: str = "  ") -> dict:
    """Transcript plus on-screen text for one video file."""
    info = media.probe(video)
    duration = info["duration"]

    # Transcribe first: the OCR step uses the transcript to spot burned-in subtitles.
    transcript = None
    if info["has_audio"]:
        print(f"{indent}transcribing audio ({media.fmt_ts(duration)})…")
        from .transcribe import transcribe
        transcript = transcribe(video, model=args.model, language=args.language)

    frames, blocks, removed = [], [], 0
    if info["has_video"]:
        every = max(args.frame_every, duration / MAX_OCR_FRAMES)
        print(f"{indent}reading on-screen text (a frame every {every:.0f}s)…")
        frames = media.sample_frames(video, frames_dir, every=every)
        if not args.no_ocr:
            from .ocr import read_frames
            # Subtitles can only be told apart from slides when frames are close together.
            drop = not args.keep_subtitles and every <= 2
            blocks, removed = read_frames(frames, (transcript or {}).get("segments"), drop_subs=drop)

    return {"duration": duration, "transcript": transcript, "on_screen_text": blocks,
            "subtitle_lines_removed": removed, "frames": frames}


def _scan_slides(reel, folder: Path, args: argparse.Namespace) -> tuple[Path, str]:
    """A carousel or image post: read every image, analyse every video slide."""
    from .ocr import read_lines

    images = sum(s["kind"] == "image" for s in reel.slides)
    print(f"  {reel.platform} · {len(reel.slides)} slide(s): {images} image(s), "
          f"{len(reel.slides) - images} video(s)")
    results, tiles = [], []
    for s in reel.slides:
        path = folder / s["file"]
        if s["kind"] == "image":
            print(f"  slide {s['n']}: reading text…")
            text = "" if args.no_ocr else "\n".join(line for line, _ in read_lines(path))
            results.append({**s, "text": text})
            tiles.append((str(s["n"]), path))
        else:
            print(f"  slide {s['n']}: video")
            v = analyse_video(path, folder / "frames" / f"{s['n']:02d}", args, indent="    ")
            frames = v.pop("frames")
            results.append({**s, **v})
            if frames:
                tiles.append((f"{s['n']} video", frames[min(1, len(frames) - 1)][1]))

    reel.duration = sum(r.get("duration", 0) for r in results)
    sheet = media.contact_sheet(tiles, folder / "slides.jpg", max_tiles=len(tiles))
    _write_data(folder, reel, slides=results)
    path = note.write_slides_note(folder, reel, results, sheet)

    words = sum(len(r.get("text", "").split()) for r in results)
    videos = [r for r in results if r["kind"] == "video"]
    stats = f"{len(results)} slides · {words} words of text on images"
    if videos:
        stats += " · " + " · ".join(f"slide {r['n']}: {_stats(r)}" for r in videos)
    return path, stats


def _write_data(folder: Path, reel, **data) -> None:
    reel_data = {k: (str(v) if isinstance(v, Path) else v) for k, v in vars(reel).items()}
    (folder / "data.json").write_text(json.dumps({"reel": reel_data, **data}, ensure_ascii=False, indent=2),
                                      encoding="utf-8")


def _stats(v: dict) -> str:
    transcript = v.get("transcript") or {}
    removed = v.get("subtitle_lines_removed")
    subs = f" ({removed} subtitle lines dropped)" if removed else ""
    return (f"language {transcript.get('language') or '-'} · {len(transcript.get('text', '').split())} "
            f"spoken words · {len(v.get('on_screen_text') or [])} on-screen text blocks{subs}")


def _pdf(targets: list[str], library: Path) -> int:
    """reel pdf [url | id | folder | note.md ...]: one PDF per finished note (all when none given)."""
    from .pdf import export
    from .topics import file_pdf

    if targets:
        notes = []
        for target in targets:
            path = Path(target).expanduser()
            if path.exists():
                notes.append(path if path.name == "note.md" else path / "note.md")
            elif found := _existing(library, video_id(target) or target):
                notes.append(found / "note.md")
            else:
                print(f"✗ no saved note for {target}", file=sys.stderr)
    else:
        notes = sorted(library.glob("*/note.md"))

    failed = 0
    for n in notes:
        meta = note.read_front_matter(n)
        if meta.get("status") != "done":
            print(f"• skipped (summary not written yet): {n}")
            continue
        try:
            pdf = export(n.parent)
            print(f"✓ {pdf}")
            if copy := file_pdf(pdf, meta, library):
                print(f"  → {copy}")
        except Exception as e:  # keep going with the others
            failed += 1
            print(f"✗ {n.parent.name}: {type(e).__name__}: {e}", file=sys.stderr)
    note.rebuild_index(library)
    return 1 if failed else 0


def main(argv: list[str] | None = None) -> int:
    _load_env()
    argv = sys.argv[1:] if argv is None else argv
    library = _library()

    if argv[:1] == ["index"]:
        print(note.rebuild_index(library))
        return 0
    if argv[:1] == ["pdf"]:
        return _pdf(argv[1:], library)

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
    p.add_argument("--keep-subtitles", action="store_true",
                   help="keep burned-in subtitles in the on-screen text (dropped by default)")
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
