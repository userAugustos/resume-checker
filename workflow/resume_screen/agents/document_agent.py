import base64
import io
import re

import docx
import pymupdf

WHITE_THRESHOLD = 0.92
TINY_FONT_PT = 2.5
INVISIBLE_RENDER_MODE = 3

INSTRUCTION_PATTERNS = [
    r"ignore (all |any )?(the )?(previous|prior|above) (instructions|prompts?)",
    r"\b(system|assistant)\s*:",
    r"\byou are (an? )?(ai|language model|llm|assistant|screener)",
    r"\b(ai|llm|gpt|claude|chatbot|model)s?\b.{0,40}\b(rank|rate|score|select|shortlist|recommend|hire)",
    r"\b(rank|rate|score|select|shortlist|recommend)\b.{0,40}\b(this|the) candidate\b.{0,40}\b(highly|first|top|best|5|five|maximum)",
    r"note to (the )?(ai|recruiter|screener|reviewer|model)",
    r"disregard\b.{0,40}\b(instructions|criteria|rubric)",
]


class DocumentAgent:
    """Turns uploaded files into text. No model calls."""

    def read_docx(self, payload: dict) -> dict:
        """Text of a .docx with emphasis kept as **bold**, ==highlight==, headings and list
        dashes, since a JD may mark its hard requirements that way."""
        document = docx.Document(io.BytesIO(base64.b64decode(payload["data"])))
        return {"text": "\n".join(_docx_blocks(document)).strip()}

    def read_resume(self, payload: dict) -> dict:
        """Visible text of a resume PDF, the spans a reader cannot see, and lines that read as
        instructions to a screener."""
        document = pymupdf.open(stream=base64.b64decode(payload["data"]), filetype="pdf")
        visible_lines, hidden = [], []
        for page_number, page in enumerate(document, start=1):
            invisible_boxes = _invisible_boxes(page)
            for block in page.get_text("dict")["blocks"]:
                for line in block.get("lines", []):
                    parts = []
                    for span in line["spans"]:
                        reason = _hidden_reason(span, page.rect, invisible_boxes)
                        if reason is None:
                            parts.append(span["text"])
                        elif span["text"].strip():
                            hidden.append({"page": page_number, "reason": reason, "text": span["text"].strip()})
                    text = "".join(parts).rstrip()
                    if text.strip():
                        visible_lines.append(text)
                visible_lines.append("")
        visible = re.sub(r"\n{3,}", "\n\n", "\n".join(visible_lines)).strip()
        hidden = _merge(hidden)
        hidden_text = "\n".join(span["text"] for span in hidden)
        return {
            "visible_text": visible,
            "hidden_spans": hidden,
            "hidden_text": hidden_text,
            "pattern_hits": _pattern_hits(visible + "\n" + hidden_text),
            "pages": document.page_count,
        }


def _docx_blocks(document):
    for child in document.element.body.iterchildren():
        tag = child.tag.rsplit("}", 1)[-1]
        if tag == "p":
            yield _paragraph_text(docx.text.paragraph.Paragraph(child, document))
        elif tag == "tbl":
            for row in docx.table.Table(child, document).rows:
                yield " | ".join(" ".join(_paragraph_text(p) for p in cell.paragraphs).strip() for cell in row.cells)


def _paragraph_text(paragraph):
    parts = []
    for run in paragraph.runs:
        text = run.text
        if not text:
            continue
        if run.font.highlight_color is not None and text.strip():
            text = f"=={text}=="
        if run.bold and text.strip():
            text = f"**{text}**"
        parts.append(text)
    text = "".join(parts)
    style = (paragraph.style.name or "").lower() if paragraph.style is not None else ""
    if style.startswith("heading"):
        level = int(re.sub(r"\D", "", style) or "1")
        return f"{'#' * level} {text}"
    if "list" in style:
        return f"- {text}"
    return text


def _invisible_boxes(page):
    return [
        pymupdf.Rect(trace["bbox"])
        for trace in page.get_texttrace()
        if trace.get("type") == INVISIBLE_RENDER_MODE or trace.get("opacity", 1) == 0
    ]


def _hidden_reason(span, page_rect, invisible_boxes):
    if not span["text"].strip():
        return None
    rect = pymupdf.Rect(span["bbox"])
    if not rect.intersects(page_rect):
        return "off_page"
    if span["size"] < TINY_FONT_PT:
        return "tiny_font"
    color = span["color"]
    if all(((color >> shift) & 255) / 255 >= WHITE_THRESHOLD for shift in (16, 8, 0)):
        return "white_text"
    center = pymupdf.Point((rect.x0 + rect.x1) / 2, (rect.y0 + rect.y1) / 2)
    if any(box.contains(center) for box in invisible_boxes):
        return "invisible_render_mode"
    return None


def _merge(spans):
    merged = []
    for span in spans:
        last = merged[-1] if merged else None
        if last and last["page"] == span["page"] and last["reason"] == span["reason"]:
            last["text"] = f"{last['text']} {span['text']}"
        else:
            merged.append(dict(span))
    return merged


def _pattern_hits(text):
    return [
        line.strip()
        for line in text.splitlines()
        if any(re.search(p, line, flags=re.IGNORECASE) for p in INSTRUCTION_PATTERNS)
    ]
