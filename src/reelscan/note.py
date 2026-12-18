"""Write a reel's note.md and rebuild the library index.

Front matter values are JSON (which is also valid YAML), so it can be read back
without a YAML dependency and stays readable in Obsidian/GitHub.
"""

from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path

from .download import Reel
from .media import fmt_ts

PENDING = "_Pending: Claude fills this in._"
FIELDS = ["id", "url", "author", "author_name", "posted", "processed", "duration", "language",
          "status", "title", "summary", "tags"]


def read_front_matter(note: Path) -> dict:
    lines = note.read_text(encoding="utf-8").splitlines()
    if not lines or lines[0] != "---":
        return {}
    meta = {}
    for line in lines[1:]:
        if line == "---":
            break
        key, _, raw = line.partition(":")
        try:
            meta[key.strip()] = json.loads(raw.strip())
        except json.JSONDecodeError:
            meta[key.strip()] = raw.strip()
    return meta


def _quote(text: str) -> str:
    return "\n".join(f"> {line}" if line else ">" for line in text.splitlines())


def write_note(folder: Path, reel: Reel, transcript: dict | None, ocr_blocks: list[dict],
               sheet: Path | None) -> Path:
    meta = {
        "id": reel.id,
        "url": reel.url,
        "author": reel.author,
        "author_name": reel.author_name,
        "posted": reel.posted,
        "processed": datetime.now().strftime("%Y-%m-%dT%H:%M"),
        "duration": round(reel.duration),
        "language": (transcript or {}).get("language") or "",
        "status": "pending",
        "title": "",
        "summary": "",
        "tags": [],
    }
    out = ["---", *(f"{k}: {json.dumps(meta[k], ensure_ascii=False)}" for k in FIELDS), "---", ""]

    who = f"@{reel.author}" if reel.author and reel.author != "local" else "local video"
    out += [f"# Reel by {who}", ""]
    stats = [f"{label} {value:,}" for label, value in
             (("♥", reel.likes), ("💬", reel.comments), ("▶", reel.views)) if value]
    out += [f"<{reel.url}>" if reel.url.startswith("http") else f"`{reel.url}`", ""]
    details = [f"Posted {reel.posted}" if reel.posted else "", f"{fmt_ts(reel.duration)} long",
               " · ".join(stats)]
    out += [" · ".join(d for d in details if d), ""]

    out += ["## Summary", "", PENDING, ""]
    out += ["## Key information", "", PENDING, ""]

    out += ["## Caption", ""]
    out += [_quote(reel.caption) if reel.caption else "_No caption._", ""]

    out += ["## Transcript", ""]
    if transcript is None:
        out += ["_No audio track._", ""]
    elif not transcript["segments"]:
        out += ["_No speech detected (music only or silence)._", ""]
    else:
        out += [f"**[{fmt_ts(s['start'])}]** {s['text']}  " for s in transcript["segments"]] + [""]

    out += ["## On-screen text", ""]
    if not ocr_blocks:
        out += ["_No on-screen text found._", ""]
    for b in ocr_blocks:
        body = b["text"].replace("\n", " / ")
        out += [f"- **[{fmt_ts(b['t'])}]** {body}"]
    out += [""]

    if sheet:
        out += ["## Frames", "", f"![Frames from the reel]({sheet.name})", ""]

    note = folder / "note.md"
    note.write_text("\n".join(out), encoding="utf-8")
    return note


def _cell(text: str) -> str:
    return str(text).replace("|", "\\|").replace("\n", " ").strip()


def rebuild_index(library: Path) -> Path:
    rows = []
    for note in library.glob("*/note.md"):
        m = read_front_matter(note)
        rows.append((m.get("processed", ""), m, note.parent.name))
    rows.sort(key=lambda r: r[0], reverse=True)

    out = ["# Reel library", "", f"{len(rows)} reel{'' if len(rows) == 1 else 's'}. Newest first.", "",
           "| Saved | Author | Title | Summary | Tags |", "|---|---|---|---|---|"]
    for processed, m, folder in rows:
        title = m.get("title") or ("⏳ pending" if m.get("status") != "done" else m.get("id", ""))
        tags = " ".join(f"#{t}" for t in m.get("tags") or [])
        author = f"@{m['author']}" if m.get("author") and m["author"] != "local" else "local"
        out.append(f"| {processed[:10]} | {_cell(author)} | [{_cell(title)}]({folder}/note.md) "
                   f"| {_cell(m.get('summary', ''))} | {_cell(tags)} |")
    index = library / "INDEX.md"
    index.write_text("\n".join(out) + "\n", encoding="utf-8")
    return index
