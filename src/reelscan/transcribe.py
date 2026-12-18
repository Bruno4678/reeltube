"""Speech-to-text with Whisper running on the Apple Silicon GPU (mlx-whisper)."""

from __future__ import annotations

import re
from pathlib import Path

DEFAULT_MODEL = "mlx-community/whisper-large-v3-turbo"

# Whisper invents these on music-only or silent stretches.
_HALLUCINATIONS = re.compile(
    r"(amara\.org|subt[ií]tulos (realizados|por)|thanks? for watching|gracias por ver|"
    r"suscr[ií]bete|subscribe to|www\.|^\W*(m[uú]sica|music)\W*$|^\W*$)",
    re.IGNORECASE,
)


def transcribe(audio_source: Path, model: str = DEFAULT_MODEL, language: str | None = None) -> dict:
    import mlx_whisper  # heavy import; only load when needed

    result = mlx_whisper.transcribe(
        str(audio_source),
        path_or_hf_repo=model,
        language=language,
        condition_on_previous_text=False,  # stops one bad segment from snowballing
        verbose=None,
    )

    segments = []
    for seg in result.get("segments", []):
        text = seg.get("text", "").strip()
        if not text or _HALLUCINATIONS.search(text):
            continue
        if seg.get("no_speech_prob", 0) > 0.6 and seg.get("avg_logprob", 0) < -0.8:
            continue
        if seg.get("compression_ratio", 0) > 2.6:  # repetitive loop
            continue
        segments.append({"start": round(seg["start"], 2), "end": round(seg["end"], 2), "text": text})

    return {
        "language": result.get("language"),
        "text": " ".join(s["text"] for s in segments),
        "segments": segments,
        "model": model,
    }
