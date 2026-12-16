"""PDF rendering with reportlab (BSD licence)."""

from __future__ import annotations

from io import BytesIO
from xml.sax.saxutils import escape

from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import getSampleStyleSheet
from reportlab.lib.units import mm
from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle


def render(title: str, subtitle: str, sections: list[dict],
           tables: list[tuple[str, list[list[str]]]] = (), footer: str = "") -> bytes:
    """``sections``: ``[{heading, text}]``; ``tables``: ``[(caption, rows)]`` with a header
    row first. Returns the PDF bytes."""
    styles = getSampleStyleSheet()
    buf = BytesIO()
    doc = SimpleDocTemplate(buf, pagesize=A4, title=title, leftMargin=18 * mm,
                            rightMargin=18 * mm, topMargin=18 * mm, bottomMargin=18 * mm)
    story = [Paragraph(escape(title), styles["Title"]),
             Paragraph(escape(subtitle), styles["Normal"]), Spacer(1, 6 * mm)]
    for s in sections:
        story += [Paragraph(escape(s["heading"]), styles["Heading2"]),
                  Paragraph(escape(s["text"]), styles["BodyText"])]
    for caption, rows in tables:
        if len(rows) < 2:
            continue
        story += [Spacer(1, 4 * mm), Paragraph(escape(caption), styles["Heading3"])]
        cell = styles["BodyText"].clone("cell", fontSize=8, leading=10)
        data = [[Paragraph(escape(str(c)), cell) for c in r] for r in rows]
        t = Table(data, repeatRows=1)
        t.setStyle(TableStyle([
            ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#e8eaed")),
            ("GRID", (0, 0), (-1, -1), 0.25, colors.HexColor("#9aa0a6")),
            ("VALIGN", (0, 0), (-1, -1), "TOP")]))
        story.append(t)
    if footer:
        story += [Spacer(1, 6 * mm), Paragraph(escape(footer), styles["Italic"])]
    doc.build(story)
    return buf.getvalue()
