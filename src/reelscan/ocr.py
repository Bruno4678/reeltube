"""Read burned-in text (titles, captions, lists, prices...) from sampled frames.

Uses Apple's Vision framework through ocrmac, so it runs locally and handles
Spanish and English well. Consecutive frames usually show the same text, so the
results are collapsed into unique blocks with the time each first appeared.
"""

from __future__ import annotations

import re
from difflib import SequenceMatcher
from pathlib import Path

LANGS = ["es-ES", "en-US"]
MIN_CONFIDENCE = 0.5


def _norm(text: str) -> str:
    return re.sub(r"[^\w]+", " ", text.lower()).strip()


def read_frame(path: Path) -> str:
    from ocrmac import ocrmac

    found = ocrmac.OCR(str(path), recognition_level="accurate", language_preference=LANGS).recognize()
    # Vision boxes are (x, y, w, h) normalised with the origin at the bottom-left:
    # sort top-to-bottom, then left-to-right.
    lines = [(box, text) for text, conf, box in found if conf >= MIN_CONFIDENCE and text.strip()]
    lines.sort(key=lambda item: (-round(item[0][1] + item[0][3], 2), item[0][0]))
    return "\n".join(text.strip() for _, text in lines)


def read_frames(frames: list[tuple[float, Path]]) -> list[dict]:
    blocks: list[dict] = []
    for t, path in frames:
        text = read_frame(path)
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
    return blocks
