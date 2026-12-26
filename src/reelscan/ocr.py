"""Read burned-in text (titles, captions, lists, prices...) from sampled frames.

Uses Apple's Vision framework through ocrmac, so it runs locally and handles
Spanish and English well. Consecutive frames usually show the same text, so the
results are collapsed into unique blocks with the time each first appeared.

Many reels also burn the spoken words in as subtitles, often one or two words
at a time. Those repeat the transcript, so they are detected and dropped:
they sit in one horizontal band of the frame, change every second or so, and
match what is being said at that moment. Graphics, lists and slides that echo
the speech are kept, because they sit elsewhere or stay on screen longer.
"""

from __future__ import annotations

import re
from collections import defaultdict
from difflib import SequenceMatcher, get_close_matches
from pathlib import Path

LANGS = ["es-ES", "en-US"]
MIN_CONFIDENCE = 0.5

SPOKEN_WINDOW = 4.0      # seconds either side of a frame to look for the same words
SPOKEN_SHARE = 0.6       # share of a line's words that must have been said then
SUBTITLE_MAX_WORDS = 10
BAND = 0.08              # half-height of the subtitle band, as a fraction of the frame
MIN_BAND_FRAMES = 0.3    # the band must show text in at least this share of frames
MIN_CHANGE_RATE = 0.35   # distinct band texts per frame; slides change far less often

Line = tuple[str, float]  # (text, vertical centre: 0 = top of frame, 1 = bottom)


def _norm(text: str) -> str:
    return re.sub(r"[^\w]+", " ", text.lower()).strip()


def _words(text: str) -> list[str]:
    return re.findall(r"\w+", text.lower())


def read_lines(path: Path) -> list[Line]:
    from ocrmac import ocrmac

    found = ocrmac.OCR(str(path), recognition_level="accurate", language_preference=LANGS).recognize()
    # Vision boxes are (x, y, w, h) normalised with the origin at the bottom-left.
    lines = [(text.strip(), 1 - (box[1] + box[3] / 2), box[0])
             for text, conf, box in found if conf >= MIN_CONFIDENCE and text.strip()]
    lines.sort(key=lambda item: (round(item[1], 2), item[2]))  # top-to-bottom, left-to-right
    return [(text, y) for text, y, _ in lines]


def _spoken(text: str, t: float, segments: list[dict]) -> bool:
    words = _words(text)
    if not words or len(words) > SUBTITLE_MAX_WORDS:
        return False
    near = {w for s in segments
            if s["start"] - SPOKEN_WINDOW <= t <= s["end"] + SPOKEN_WINDOW
            for w in _words(s["text"])}
    if not near:
        return False

    def said(w: str) -> bool:
        # OCR reads "AI" as "Al"; small OCR slips still count via fuzzy match.
        return w in near or (w == "al" and "ai" in near) or bool(get_close_matches(w, near, 1, 0.8))

    return sum(map(said, words)) / len(words) >= SPOKEN_SHARE


def drop_subtitles(per_frame: list[tuple[float, list[Line]]],
                   segments: list[dict]) -> tuple[list[tuple[float, list[Line]]], int]:
    """Remove burned-in subtitles. Returns the cleaned frames and how many lines were removed."""
    spoken = [(t, y) for t, lines in per_frame for text, y in lines if _spoken(text, t, segments)]
    if len(spoken) < 5:
        return per_frame, 0

    # The densest horizontal band of spoken lines is the subtitle candidate.
    ys = sorted(y for _, y in spoken)
    centre = max(ys, key=lambda c: sum(abs(y - c) <= BAND for y in ys))
    in_band = lambda y: abs(y - centre) <= BAND  # noqa: E731

    band_text: dict[float, str] = defaultdict(str)
    band_lines = 0
    for t, lines in per_frame:
        for text, y in lines:
            if in_band(y):
                band_text[t] += _norm(text) + " "
                band_lines += 1
    spoken_in_band = sum(in_band(y) for _, y in spoken)

    frames_with_text = sum(1 for _, lines in per_frame if lines) or 1
    is_subtitle_band = (
        len(band_text) >= MIN_BAND_FRAMES * frames_with_text
        and spoken_in_band >= 0.6 * band_lines
        and len(set(band_text.values())) >= MIN_CHANGE_RATE * len(band_text)
    )
    if not is_subtitle_band:
        return per_frame, 0

    cleaned = [(t, [(text, y) for text, y in lines
                    if not (in_band(y) and len(_words(text)) <= SUBTITLE_MAX_WORDS)])
               for t, lines in per_frame]
    removed = sum(map(len, (lines for _, lines in per_frame))) - sum(map(len, (l for _, l in cleaned)))
    return cleaned, removed


def read_frames(frames: list[tuple[float, Path]], segments: list[dict] | None = None,
                drop_subs: bool = True) -> tuple[list[dict], int]:
    """OCR every frame, drop burned-in subtitles, and collapse repeats into text blocks.

    Returns (blocks, number of subtitle lines removed).
    """
    per_frame = [(t, read_lines(path)) for t, path in frames]
    removed = 0
    if segments and drop_subs:
        per_frame, removed = drop_subtitles(per_frame, segments)

    blocks: list[dict] = []
    for t, lines in per_frame:
        text = "\n".join(text for text, _ in lines)
        n = _norm(text)
        if len(n) < 3:
            continue
        if blocks:
            last = blocks[-1]
            ln = _norm(last["text"])
            if n == ln or n in ln:
                continue  # same text, or a subset of what is already on screen
            if ln in n:  # text is being revealed word by word: keep the fuller version
                last["text"] = text
                continue
        if any(SequenceMatcher(None, n, _norm(b["text"])).ratio() > 0.85 for b in blocks[-5:]):
            continue
        blocks.append({"t": t, "text": text})
    return blocks, removed
