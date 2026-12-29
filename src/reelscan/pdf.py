"""Turn a finished note into a designed PDF: one per reel, video or slideshow.

The PDF is built from the note (Claude's title, summary, key information and the
corrected transcript) plus data.json (metadata and slides). Each one gets the
source's colours, a QR code that opens the original post, and its own visuals:
the slides themselves for a slideshow, a grid of frames for a video.
"""

from __future__ import annotations

import io
import json
import os
import re
import unicodedata
from pathlib import Path

from PIL import Image as PILImage
from reportlab.graphics import renderPDF
from reportlab.graphics.barcode.qr import QrCodeWidget
from reportlab.graphics.shapes import Drawing
from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.units import mm
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.platypus import (BaseDocTemplate, CondPageBreak, Frame, Image, NextPageTemplate,
                                PageTemplate, Paragraph, Spacer, Table, TableStyle)

from .media import fmt_ts
from .note import read_front_matter

PAGE_W, PAGE_H = A4
MARGIN = 18 * mm
BOTTOM = 16 * mm
BAND_H = 60 * mm
CONTENT_W = PAGE_W - 2 * MARGIN
QR_SIZE = 30 * mm
INK = colors.HexColor("#1F2328")
MUTED = colors.HexColor("#6B7280")

THEMES = {  # header gradient, accent
    "instagram": (["#F58529", "#DD2A7B", "#8134AF"], "#B42B7C"),
    "youtube": (["#FF5A4E", "#C4161C"], "#C4161C"),
    "default": (["#475569", "#1E293B"], "#334155"),
}

LABELS = {
    "es": {
        "summary": "Resumen", "key": "Información clave", "chapters": "Capítulos",
        "caption": "Caption", "description": "Descripción", "transcript": "Transcripción",
        "frames": "Fotogramas", "slides": "Diapositivas", "slide": "Diapositiva",
        "video": "vídeo", "posted": "Publicado el", "likes": "me gusta",
        "comments": "comentarios", "views": "reproducciones", "page": "Página",
        "reel": "Reel", "video_kind": "Vídeo", "slideshow": "Slideshow", "image_post": "Imagen",
        "n_slides": "{n} diapositivas", "scan": "Escanea para abrir",
        "truncated": "(descripción recortada)", "by": "por",
    },
    "en": {
        "summary": "Summary", "key": "Key information", "chapters": "Chapters",
        "caption": "Caption", "description": "Description", "transcript": "Transcript",
        "frames": "Frames", "slides": "Slides", "slide": "Slide",
        "video": "video", "posted": "Posted", "likes": "likes",
        "comments": "comments", "views": "views", "page": "Page",
        "reel": "Reel", "video_kind": "Video", "slideshow": "Slideshow", "image_post": "Image",
        "n_slides": "{n} slides", "scan": "Scan to open",
        "truncated": "(description shortened)", "by": "by",
    },
}


# ---------------------------------------------------------------- fonts & text

def _fonts() -> tuple[str, str]:
    """Arial from macOS covers accents and symbols the built-in PDF fonts lack."""
    base = Path("/System/Library/Fonts/Supplemental")
    files = {"Arial": "Arial.ttf", "Arial-Bold": "Arial Bold.ttf",
             "Arial-Italic": "Arial Italic.ttf", "Arial-BoldItalic": "Arial Bold Italic.ttf"}
    if not all((base / f).exists() for f in files.values()):
        return "Helvetica", "Helvetica-Bold"
    for name, f in files.items():
        if name not in pdfmetrics.getRegisteredFontNames():
            pdfmetrics.registerFont(TTFont(name, str(base / f)))
    pdfmetrics.registerFontFamily("Arial", normal="Arial", bold="Arial-Bold",
                                  italic="Arial-Italic", boldItalic="Arial-BoldItalic")
    return "Arial", "Arial-Bold"


def _supported(font: str):
    """Drop characters the font can't draw (emoji, mostly) instead of printing boxes."""
    face = getattr(pdfmetrics.getFont(font), "face", None)
    cmap = getattr(face, "charToGlyph", None)
    if cmap:
        return lambda s: "".join(ch for ch in s if ord(ch) in cmap or ch in "\n\t")
    return lambda s: s.encode("cp1252", "ignore").decode("cp1252")


def _esc(s: str) -> str:
    return s.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


_LINK = re.compile(r"\[((?:\[[^\]]*\]|[^\]])*)\]\(([^)\s]+)\)")
_AUTOLINK = re.compile(r"<(https?://[^>\s]+)>")


def _inline(md: str, accent: str) -> str:
    """Markdown inline syntax (bold, italic, code, links) to reportlab paragraph markup."""
    links: list[str] = []

    def keep(markup: str) -> str:
        links.append(markup)
        return f"\x00{len(links) - 1}\x00"

    def link(m: re.Match) -> str:
        text, url = _style(_esc(m.group(1))), m.group(2)
        if url.startswith("http"):
            return keep(f'<a href="{_esc(url)}" color="{accent}">{text}</a>')
        return keep(text)  # local files (slides/02.mp4) mean nothing on paper

    s = _LINK.sub(link, md)
    s = _AUTOLINK.sub(lambda m: keep(f'<a href="{_esc(m.group(1))}" color="{accent}">'
                                     f'{_esc(m.group(1))}</a>'), s)
    s = _style(_esc(s))
    return re.sub(r"\x00(\d+)\x00", lambda m: links[int(m.group(1))], s)


def _style(s: str) -> str:
    s = re.sub(r"\*\*(.+?)\*\*", r"<b>\1</b>", s)
    s = re.sub(r"(?<![\w*])\*(?!\s)(.+?)(?<!\s)\*(?![\w*])", r"<i>\1</i>", s)
    s = re.sub(r"(?<!\w)_(?!\s)(.+?)(?<!\s)_(?!\w)", r"<i>\1</i>", s)
    return re.sub(r"`(.+?)`", r'<font face="Courier">\1</font>', s)


# ---------------------------------------------------------------- note parsing

def _sections(note_text: str) -> dict[str, str]:
    body = note_text.split("\n---\n", 1)[1] if note_text.startswith("---") else note_text
    parts = re.split(r"^## (.+)$", body, flags=re.M)
    return {parts[i].strip(): parts[i + 1].strip() for i in range(1, len(parts) - 1, 2)}


def _md_blocks(md: str) -> list[tuple[str, int, str, str | None]]:
    """Split simple Markdown into (kind, level, text, marker) blocks: paragraphs and list items."""
    out: list[list] = []
    cur: list | None = None
    for raw in md.splitlines():
        if not raw.strip():
            cur = None
            continue
        if raw.lstrip().startswith("!["):  # images are placed separately
            continue
        m = re.match(r"^(\s*)([-*•]|\d+\.)\s+(.*)$", raw)
        if m:
            cur = ["li", len(m.group(1).expandtabs(4)) // 2, m.group(3).strip(), m.group(2)]
            out.append(cur)
        elif raw.startswith(">"):
            cur = None
            out.append(["quote", 0, raw.lstrip("> ").strip(), None])
        elif cur is not None:  # wrapped continuation line
            cur[2] += " " + raw.strip()
        else:
            cur = ["p", 0, raw.strip(), None]
            out.append(cur)
    return [tuple(b) for b in out]


# ---------------------------------------------------------------- building blocks

class _Kit:
    """Styles and helpers for one PDF, in its theme colours."""

    def __init__(self, platform: str):
        self.font, self.bold = _fonts()
        self.clean = _supported(self.font)
        grad, accent = THEMES.get(platform, THEMES["default"])
        self.grad = [colors.HexColor(c) for c in grad]
        self.accent_hex = accent
        self.accent = colors.HexColor(accent)
        a = self.accent
        self.tint = colors.Color(a.red * 0.08 + 0.92, a.green * 0.08 + 0.92, a.blue * 0.08 + 0.92)

        base = dict(fontName=self.font, textColor=INK)
        self.body = ParagraphStyle("body", fontSize=10.5, leading=15, spaceAfter=4, **base)
        self.label = ParagraphStyle("label", parent=self.body, fontName=self.bold, keepWithNext=1,
                                    textColor=self.accent, spaceBefore=8, spaceAfter=3)
        self.heading = ParagraphStyle("h2", fontName=self.bold, fontSize=14, leading=18, keepWithNext=1,
                                      textColor=INK, spaceBefore=14, spaceAfter=6)
        self.small = ParagraphStyle("small", fontSize=8.8, leading=12.5, spaceAfter=3, **base)
        self.muted = ParagraphStyle("muted", parent=self.small, textColor=MUTED)
        self.meta = ParagraphStyle("meta", parent=self.body, textColor=MUTED, fontSize=9.5)
        self.caption = ParagraphStyle("cap", parent=self.small, textColor=MUTED, alignment=1)

    def p(self, md: str, style: ParagraphStyle | None = None, **bullet) -> Paragraph:
        return Paragraph(_inline(self.clean(md), self.accent_hex), style or self.body, **bullet)

    def h2(self, text: str) -> list:
        return [CondPageBreak(30 * mm), Paragraph(_esc(text), self.heading)]

    def markdown(self, md: str, style: ParagraphStyle | None = None) -> list:
        style = style or self.body
        flow = []
        for kind, level, text, marker in _md_blocks(md):
            if kind == "li":
                numbered = marker[0].isdigit()
                s = ParagraphStyle(f"li{level}", parent=style,
                                   leftIndent=(21 if numbered else 16) + 14 * level,
                                   bulletIndent=3 + 14 * level, spaceAfter=2.5,
                                   bulletFontName=self.bold if numbered else self.font,
                                   bulletColor=self.accent)
                flow.append(self.p(text, s, bulletText=marker if numbered else "•"))
            elif kind == "quote":
                flow.append(self.p(text, self.muted))
            elif text.startswith("**") and len(text) < 140:  # a bold group label
                flow.append(self.p(text, self.label))
            else:
                flow.append(self.p(text, style))
        return flow

    def box(self, flowables: list) -> Table:
        t = Table([[flowables]], colWidths=[CONTENT_W])
        t.setStyle(TableStyle([
            ("BACKGROUND", (0, 0), (-1, -1), self.tint),
            ("LINEBEFORE", (0, 0), (0, -1), 3, self.accent),
            ("LEFTPADDING", (0, 0), (-1, -1), 12), ("RIGHTPADDING", (0, 0), (-1, -1), 12),
            ("TOPPADDING", (0, 0), (-1, -1), 9), ("BOTTOMPADDING", (0, 0), (-1, -1), 7),
        ]))
        return t

    def image(self, path: Path, max_w: float, max_h: float) -> Image:
        with PILImage.open(path) as im:
            w, h = im.size
            source = str(path)
            if im.format not in ("JPEG", "PNG"):  # e.g. WebP would be stored uncompressed
                source = io.BytesIO()
                im.convert("RGB").save(source, "JPEG", quality=88)
                source.seek(0)
        scale = min(max_w / w, max_h / h)
        img = Image(source, width=w * scale, height=h * scale)
        img.hAlign = "CENTER"
        return img


# ---------------------------------------------------------------- the document

def _kind_label(meta: dict, data: dict, L: dict) -> str:
    platform = (meta.get("platform") or "").lower()
    source = {"instagram": "Instagram", "youtube": "YouTube", "local": ""}.get(platform, platform.title())
    slides = data.get("slides") or []
    if meta.get("kind") == "slides":
        kind = L["image_post"] if len(slides) == 1 and slides[0]["kind"] == "image" else L["slideshow"]
        extra = L["n_slides"].format(n=len(slides)) if len(slides) > 1 else ""
    else:
        kind = L["reel"] if platform == "instagram" else L["video_kind"]
        extra = fmt_ts(meta.get("duration") or 0)
    return "  ·  ".join(x for x in (source, kind, extra) if x)


def _number(n: int, lang: str) -> str:
    s = f"{n:,}"
    return s.replace(",", ".") if lang == "es" else s


def _date(iso: str, lang: str) -> str:
    if len(iso) == 10 and lang == "es":
        return f"{iso[8:10]}/{iso[5:7]}/{iso[:4]}"
    return iso


def file_slug(text: str) -> str:
    text = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode()
    return re.sub(r"[^A-Za-z0-9]+", "-", text).strip("-").lower()[:60] or "reel"


def export(folder: Path, lang: str | None = None) -> Path:
    """Build <folder>/<date>_<title>.pdf from note.md + data.json. Returns its path."""
    lang = lang or os.environ.get("REEL_PDF_LANG") or "es"
    L = LABELS.get(lang, LABELS["es"])
    note_path = folder / "note.md"
    text = note_path.read_text(encoding="utf-8")
    meta = read_front_matter(note_path)
    data = json.loads((folder / "data.json").read_text(encoding="utf-8"))
    reel = data.get("reel", {})
    sec = _sections(text)

    kit = _Kit((meta.get("platform") or "").lower())
    title = meta.get("title") or meta.get("source_title") or meta.get("id", "")
    url = meta.get("url") or ""
    handle = f"@{meta['author']}" if meta.get("author") and meta["author"] != "local" else ""
    who = " · ".join(x for x in (meta.get("author_name"), handle) if x)
    kicker = _kind_label(meta, data, L)

    # ---- page decoration
    def header(c, doc):
        c.saveState()
        path = c.beginPath()
        path.rect(0, PAGE_H - BAND_H, PAGE_W, BAND_H)
        c.clipPath(path, stroke=0, fill=0)
        c.linearGradient(0, PAGE_H, PAGE_W, PAGE_H - BAND_H, kit.grad, extend=True)
        c.restoreState()

        text_w = CONTENT_W - (QR_SIZE + 10 * mm if url.startswith("http") else 0)
        c.setFillColor(colors.white)
        c.setFont(kit.bold, 9)
        c.drawString(MARGIN, PAGE_H - 15 * mm, kit.clean(kicker.upper()))
        for size in (24, 20, 17):
            style = ParagraphStyle("t", fontName=kit.bold, fontSize=size, leading=size * 1.15,
                                   textColor=colors.white)
            para = Paragraph(_esc(kit.clean(title)), style)
            _, h = para.wrap(text_w, BAND_H)
            if h <= 32 * mm:
                break
        para.drawOn(c, MARGIN, PAGE_H - 20 * mm - h)
        if who:
            c.setFont(kit.font, 11)
            c.drawString(MARGIN, PAGE_H - 27 * mm - h, kit.clean(who))

        if url.startswith("http"):
            x, y = PAGE_W - MARGIN - QR_SIZE, PAGE_H - BAND_H + 12 * mm
            c.setFillColor(colors.white)
            c.roundRect(x - 2 * mm, y - 2 * mm, QR_SIZE + 4 * mm, QR_SIZE + 4 * mm, 3 * mm, fill=1, stroke=0)
            qr = QrCodeWidget(url, barBorder=0)
            b = qr.getBounds()
            d = Drawing(QR_SIZE, QR_SIZE, transform=[QR_SIZE / (b[2] - b[0]), 0, 0,
                                                     QR_SIZE / (b[3] - b[1]), 0, 0])
            d.add(qr)
            renderPDF.draw(d, c, x, y)
            c.linkURL(url, (x, y, x + QR_SIZE, y + QR_SIZE), relative=0)
            c.setFillColor(colors.white)
            c.setFont(kit.font, 7.5)
            c.drawCentredString(x + QR_SIZE / 2, y - 6.5 * mm, L["scan"])
        footer(c, doc)

    def footer(c, doc):
        c.saveState()
        c.setStrokeColor(colors.HexColor("#E5E7EB"))
        c.line(MARGIN, BOTTOM - 5 * mm, PAGE_W - MARGIN, BOTTOM - 5 * mm)
        c.setFillColor(MUTED)
        c.setFont(kit.font, 7.5)
        c.drawString(MARGIN, BOTTOM - 9 * mm, kit.clean(f"reeltube  ·  {kicker}  ·  {handle}".strip(" ·")))
        c.drawRightString(PAGE_W - MARGIN, BOTTOM - 9 * mm, f"{L['page']} {doc.page}")
        c.restoreState()

    out = folder / f"{meta.get('posted') or 'reel'}_{file_slug(title)}.pdf"
    doc = BaseDocTemplate(str(out), pagesize=A4, title=kit.clean(title),
                          author=kit.clean(who), subject=url, creator="reeltube",
                          leftMargin=MARGIN, rightMargin=MARGIN, topMargin=MARGIN, bottomMargin=BOTTOM)
    first = Frame(MARGIN, BOTTOM, CONTENT_W, PAGE_H - BAND_H - 7 * mm - BOTTOM, id="first",
                  leftPadding=0, rightPadding=0)
    later = Frame(MARGIN, BOTTOM, CONTENT_W, PAGE_H - MARGIN - BOTTOM, id="later",
                  leftPadding=0, rightPadding=0)
    doc.addPageTemplates([PageTemplate("first", [first], onPage=header),
                          PageTemplate("later", [later], onPage=footer)])

    # ---- content
    story: list = [NextPageTemplate("later")]
    facts = [f"{L['posted']} {_date(meta.get('posted', ''), lang)}" if meta.get("posted") else ""]
    for key, label in (("likes", "likes"), ("comments", "comments"), ("views", "views")):
        if reel.get(key):
            facts.append(f"{_number(reel[key], lang)} {L[label]}")
    story.append(kit.p("  ·  ".join(f for f in facts if f), kit.meta))
    if meta.get("tags"):
        chips = "  ".join(f'<font backColor="{kit.tint.hexval().replace("0x", "#")}" '
                          f'color="{kit.accent_hex}">&nbsp;#{_esc(t)}&nbsp;</font>'
                          for t in meta["tags"])
        story.append(Paragraph(chips, ParagraphStyle("chips", parent=kit.small, leading=15)))
    story.append(Spacer(1, 4 * mm))

    summary = sec.get("Summary", "")
    if summary and not summary.startswith("_Pending"):
        story += kit.h2(L["summary"])
        story.append(kit.box(kit.markdown(summary)))

    key = sec.get("Key information", "")
    if key and not key.startswith("_Pending"):
        story += kit.h2(L["key"])
        story += kit.markdown(key)

    if sec.get("Chapters"):
        story += kit.h2(L["chapters"])
        story += kit.markdown(sec["Chapters"], kit.small)

    if meta.get("kind") == "slides":
        story += _slides(kit, folder, data, L)
    elif (folder / "frames.jpg").exists():
        story += kit.h2(L["frames"])
        story.append(kit.image(folder / "frames.jpg", CONTENT_W, 150 * mm))

    caption = reel.get("caption") or ""
    if caption:
        is_yt = meta.get("platform") == "youtube"
        story += kit.h2(L["description"] if is_yt else L["caption"])
        if is_yt and len(caption) > 1500:
            caption = caption[:1500].rsplit(" ", 1)[0] + f" … {L['truncated']}"
        story.append(Paragraph(_inline(kit.clean(caption), kit.accent_hex).replace("\n", "<br/>"),
                               kit.muted))

    transcript = sec.get("Transcript", "")
    if transcript and meta.get("kind") != "slides":
        story += kit.h2(L["transcript"])
        for line in transcript.splitlines():
            if line.strip():
                story.append(kit.p(line.strip(), kit.small))

    doc.build(story)
    for old in folder.glob("*.pdf"):  # a renamed title leaves an old PDF behind
        if old != out:
            old.unlink()
    return out


def _slides(kit: _Kit, folder: Path, data: dict, L: dict) -> list:
    """The slides themselves, two per row, then the transcript of any video slide."""
    slides = data.get("slides") or []
    flow = kit.h2(L["slides"])
    col_w = (CONTENT_W - 6 * mm) / 2
    cells = []
    for s in slides:
        caption = f"{L['slide']} {s['n']}"
        if s["kind"] == "image" and (folder / s["file"]).exists():
            cells.append([kit.image(folder / s["file"], col_w, 100 * mm), Paragraph(_esc(caption), kit.caption)])
        else:
            dur = fmt_ts(s.get("duration") or 0)
            cells.append([kit.box([kit.p(f"**{caption}** · {L['video']} ({dur})", kit.small)])])
    rows = [cells[i:i + 2] + ([""] if len(cells[i:i + 2]) == 1 else []) for i in range(0, len(cells), 2)]
    if rows:
        if len(slides) == 1:  # a single image post: show it bigger
            flow.append(kit.image(folder / slides[0]["file"], CONTENT_W, 170 * mm))
        else:
            for row in rows:  # one table per row, so the heading only sticks to the first
                t = Table([row], colWidths=[col_w + 3 * mm, col_w + 3 * mm])
                t.setStyle(TableStyle([("VALIGN", (0, 0), (-1, -1), "TOP"),
                                       ("ALIGN", (0, 0), (-1, -1), "CENTER"),
                                       ("BOTTOMPADDING", (0, 0), (-1, -1), 8)]))
                flow.append(t)

    for s in slides:
        segments = ((s.get("transcript") or {}).get("segments")) or []
        if s["kind"] == "video" and segments:
            flow += kit.h2(f"{L['slide']} {s['n']} · {L['transcript']}")
            flow += [kit.p(f"**[{fmt_ts(seg['start'])}]** {seg['text']}", kit.small) for seg in segments]
    return flow
