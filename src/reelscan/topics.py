"""Copy each finished PDF into a folder per topic, e.g. ~/Downloads/reeltube/<topic>/.

The topic is the `topic` field of the note. A small record in the library remembers which
copy belongs to which note, so a new title or topic moves the copy instead of leaving two.
Only files in that record are ever replaced or removed.
"""

from __future__ import annotations

import json
import os
import re
import shutil
from pathlib import Path

DEFAULT_DIR = "~/Downloads/reeltube"
NO_TOPIC = "Sin clasificar"
RECORD = ".topics.json"


def topics_dir() -> Path | None:
    """Where the topic folders live. REEL_TOPICS_DIR= (empty) turns the copies off."""
    value = os.environ.get("REEL_TOPICS_DIR", DEFAULT_DIR).strip()
    return Path(value).expanduser() if value else None


def folder_name(topic: str) -> str:
    """A single safe folder name: no path separators, no leading dots."""
    name = re.sub(r'[/\\:*?"<>|\x00-\x1f]+', "-", str(topic or ""))
    return re.sub(r"\s+", " ", name).strip(" .-")[:60].strip() or NO_TOPIC


def file_pdf(pdf: Path, meta: dict, library: Path) -> Path | None:
    """Put a copy of the PDF in its topic folder. Returns the copy's path."""
    root = topics_dir()
    if root is None:
        return None
    record_path = library / RECORD
    record = json.loads(record_path.read_text(encoding="utf-8")) if record_path.exists() else {}

    note_id = str(meta.get("id") or pdf.parent.name)
    old = Path(record[note_id]) if note_id in record else None
    dest = root / folder_name(meta.get("topic")) / pdf.name
    if dest != old and dest.exists():  # someone else's file: keep both
        dest = dest.with_name(f"{pdf.stem}_{note_id}.pdf")

    dest.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(pdf, dest)
    if old and old != dest and old.is_file():
        old.unlink()
        if not any(old.parent.iterdir()):
            old.parent.rmdir()

    record[note_id] = str(dest)
    record_path.write_text(json.dumps(record, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return dest
