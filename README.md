# reeltube

Send Claude an Instagram reel, an Instagram slideshow (carousel or image post) or a YouTube
video (including Shorts) and get back a note with everything useful in it: what was said,
what was written on screen or on each slide, the caption or description, and a short
write-up of the key details (places, products, prices, steps, links...). Long YouTube videos
get timestamped sections that link to the exact moment.

Everything except the write-up runs locally on your Mac. Speech-to-text uses Whisper on the
Apple Silicon GPU and on-screen text uses Apple's built-in Vision OCR. No API keys are
needed.

## How to use it

Open this folder in Claude Code and paste one or more links:

> https://www.instagram.com/reel/XXXXXXXXXXX/
> https://www.instagram.com/p/XXXXXXXXXXX/        (slideshow or image post)
> https://www.youtube.com/watch?v=XXXXXXXXXXX

Claude runs the scanner, reads the result (and a grid of frames from the video), fills in
the summary, and replies with the key information. The instructions it follows are in
[CLAUDE.md](CLAUDE.md).

You can also run the scanner yourself:

```bash
uv run reel https://www.instagram.com/reel/XXXXXXXXXXX/
uv run reel https://youtu.be/XXXXXXXXXXX
uv run reel ~/Downloads/screen-recording.mov     # a local video works too
uv run reel pdf https://www.instagram.com/reel/XXXXXXXXXXX/   # PDF of a finished note
uv run reel index                                 # rebuild reels/INDEX.md
```

## What you get

```
reels/
  INDEX.md                                  table of every video saved
  2026-12-01_someuser_XXXXXXXXXXX/
    note.md        summary, key information, caption/description, chapters,
                   timestamped transcript, on-screen text
    frames.jpg     4×3 grid of frames with timestamps
    data.json      the same data, machine readable
    2026-12-01_some-title.pdf   the designed PDF
    video.mp4      the video itself, max 720p
  2026-12-05_someone_YYYYYYYYYYY/           a slideshow
    note.md        each slide's image and text (video slides: transcript too)
    slides/        every slide: 01.jpg, 02.jpg, 03.mp4...
    slides.jpg     all slides in one grid
```

The whole `reels/` folder stays on your Mac. It's in `.gitignore` because the notes contain
other people's content, so pushing this repo only publishes the tool, never your library.
The folder is created on the first scan.

## PDFs

Once Claude has written a note, `uv run reel pdf <link>` turns it into a PDF made for that
video: a header in the source's colours (Instagram or YouTube) with the title, author and a
QR code that opens the original post, then the summary, the key information, the slides (for
slideshows) or a grid of frames (for videos), the caption and the full transcript. Claude does
this for you after each write-up and sends you the PDF.

A copy of each PDF is also filed by topic in your Downloads folder. Claude picks the topic from
the content and reuses the existing folders for similar videos:

```
~/Downloads/reeltube/
  Apps/
  Inteligencia artificial/
  Negocios y emprendimiento/
```

If you change a note's `topic` or `title` and run `uv run reel pdf` again, its copy moves too.

## Setup (already done on this Mac)

```bash
brew install ffmpeg
uv sync
```

The first scan downloads the Whisper model once (about 1.6 GB).

## Options

Put settings in a `.env` file (see [.env.example](.env.example)) or pass them as flags:

| Setting | Flag | What it does |
|---|---|---|
| `REEL_COOKIES_BROWSER=chrome` | `--cookies-from-browser chrome` | Use your browser's Instagram/YouTube login for videos that won't download without one |
| `REEL_LANGUAGE=es` | `--language es` | Force the spoken language instead of auto-detecting it |
| `REEL_WHISPER_MODEL=…` | `--model …` | Choose another Whisper model (e.g. `mlx-community/whisper-small-mlx`) |
| | `--no-video` | Delete the video after scanning |
| | `--force` | Scan a reel again even if it's already saved |
| | `--keep-subtitles` | Keep burned-in subtitles in the on-screen text (they're dropped by default because they repeat the transcript) |
| `REEL_PDF_LANG=en` | | PDF labels in English instead of Spanish |
| `REEL_TOPICS_DIR=…` | | Folder for the copies filed by topic (default `~/Downloads/reeltube`; leave it empty to turn them off) |

## Limits

- **Logins:** Instagram blocks many logged-out downloads, and YouTube sometimes asks to
  "confirm you're not a bot". If a video fails, set `REEL_COOKIES_BROWSER` to the browser
  where you're logged in. Private accounts only work if your account can see them.
- **Long videos:** about 1–3 minutes of processing per hour of video, plus the download.
  On-screen text is sampled less often on long videos (300 frames at most).
- **Breakage:** when downloads start failing for every video, update the downloader with
  `uv lock --upgrade-package yt-dlp && uv sync`.
- **Platform:** macOS on Apple Silicon only (it uses MLX and Apple Vision).
- **Personal use:** downloading from Instagram or YouTube may go against their terms. This
  is meant for keeping notes on videos you were sent, not for reposting anyone's content.
