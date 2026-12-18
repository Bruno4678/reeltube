# Reel Repo

Send Claude an Instagram reel link and get back a note with everything useful in it: what
was said, what was written on screen, the caption, and a short write-up of the key details
(places, products, prices, steps, links...).

Everything except the write-up runs locally on your Mac. Speech-to-text uses Whisper on the
Apple Silicon GPU and on-screen text uses Apple's built-in Vision OCR. No API keys are
needed.

## How to use it

Open this folder in Claude Code and paste one or more links:

> https://www.instagram.com/reel/XXXXXXXXXXX/

Claude runs the scanner, reads the result (and a grid of frames from the video), fills in
the summary, and replies with the key information. The instructions it follows are in
[CLAUDE.md](CLAUDE.md).

You can also run the scanner yourself:

```bash
uv run reel https://www.instagram.com/reel/XXXXXXXXXXX/
uv run reel ~/Downloads/screen-recording.mov     # a local video works too
uv run reel index                                 # rebuild reels/INDEX.md
```

## What you get

```
reels/
  INDEX.md                                  table of every reel saved
  2026-12-01_someuser_XXXXXXXXXXX/
    note.md        summary, key information, caption, timestamped transcript, on-screen text
    frames.jpg     4×3 grid of frames with timestamps
    data.json      the same data, machine readable
    video.mp4      the reel itself (not committed to git)
```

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
| `REEL_COOKIES_BROWSER=chrome` | `--cookies-from-browser chrome` | Use your browser's Instagram login for reels that won't download without one |
| `REEL_LANGUAGE=es` | `--language es` | Force the spoken language instead of auto-detecting it |
| `REEL_WHISPER_MODEL=…` | `--model …` | Choose another Whisper model (e.g. `mlx-community/whisper-small-mlx`) |
| | `--no-video` | Delete the video after scanning |
| | `--force` | Scan a reel again even if it's already saved |

## Limits

- **Logins:** Instagram blocks many logged-out downloads. If a reel fails, set
  `REEL_COOKIES_BROWSER` to the browser where you're logged in to Instagram. Private
  accounts only work if your account can see them.
- **Breakage:** when downloads start failing for every reel, update the downloader with
  `uv lock --upgrade-package yt-dlp && uv sync`.
- **Platform:** macOS on Apple Silicon only (it uses MLX and Apple Vision).
- **Personal use:** downloading from Instagram may go against its terms. This is meant for
  keeping notes on reels you were sent, not for reposting anyone's content.
