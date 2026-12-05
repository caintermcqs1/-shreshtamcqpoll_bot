"""Turn a long Telegram-HTML text (reports, MCQ lists, approval details) into a PDF, so the MCQ'S poll group
gets ONE file instead of many messages (user, 5 Dec 2026: only previews as messages, the rest as a PDF).
Used by admin-report/send_report.py (workflow 20) and approvals/approvals.py (workflow 18).
A line '=====' starts a new section (a rule is drawn)."""
import html
import os
import re

FONT_DIR = "/usr/share/fonts/truetype/dejavu/"
KEEP = set("₹–—‘’“”•…→←≈×÷−√≤≥✓²³°½¼¾§©®™€£·━")


def _clean(s):
    s = str(s).replace("️", "").replace("✅", "✓").replace("✔", "✓").replace("❌", "✗")
    return "".join(ch for ch in s if ord(ch) < 0x2000 or ch in KEEP)


def _markup(block):
    """Telegram HTML -> reportlab mini-markup: keep b/i/u, links as text, quotes as plain lines."""
    s = _clean(block)
    s = re.sub(r"<a\s+href=\"([^\"]+)\"[^>]*>(.*?)</a>", r"\2 (\1)", s, flags=re.S)
    s = re.sub(r"</?(blockquote|tg-spoiler|span|code|pre)[^>]*>", "", s)
    s = re.sub(r"<(/?)(strong)>", r"<\1b>", s)
    s = re.sub(r"<(/?)(em)>", r"<\1i>", s)
    s = re.sub(r"<(?!/?(b|i|u)>)[^>]+>", "", s)
    # unescaped & / < that are not part of an entity or a kept tag
    s = re.sub(r"&(?!(amp|lt|gt|quot|#\d+);)", "&amp;", s)
    s = re.sub(r"<(?!/?(b|i|u)>)", "&lt;", s)
    return s.strip().replace("\n", "<br/>")


def text_to_pdf(text, out_path, title, subtitle=""):
    from reportlab.lib import colors
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.styles import ParagraphStyle
    from reportlab.lib.units import mm
    from reportlab.pdfbase import pdfmetrics
    from reportlab.pdfbase.ttfonts import TTFont
    from reportlab.platypus import HRFlowable, Paragraph, SimpleDocTemplate, Spacer

    for name, f in (("DV", "DejaVuSans.ttf"), ("DVB", "DejaVuSans-Bold.ttf"),
                    ("DVI", "DejaVuSans-Oblique.ttf"), ("DVBI", "DejaVuSans-BoldOblique.ttf")):
        if name not in pdfmetrics.getRegisteredFontNames():
            pdfmetrics.registerFont(TTFont(name, os.path.join(FONT_DIR, f)))
    pdfmetrics.registerFontFamily("DV", normal="DV", bold="DVB", italic="DVI", boldItalic="DVBI")
    body = ParagraphStyle("b", fontName="DV", fontSize=9.5, leading=13.5, spaceAfter=5)
    head = ParagraphStyle("h", parent=body, fontName="DVB", fontSize=14, leading=18, spaceAfter=2)
    sub = ParagraphStyle("s", parent=body, fontSize=8.5, textColor=colors.grey, spaceAfter=8)
    story = [Paragraph(html.escape(_clean(title)), head)]
    if subtitle:
        story.append(Paragraph(html.escape(_clean(subtitle)), sub))
    for section in re.split(r"\n=====\n", text.strip()):
        story.append(HRFlowable(width="100%", thickness=0.6, color=colors.lightgrey, spaceBefore=4, spaceAfter=6))
        for block in re.split(r"\n\s*\n", section.strip()):
            if block.strip():
                try:
                    story.append(Paragraph(_markup(block), body))
                except Exception:  # malformed markup – fall back to plain text
                    plain = html.escape(re.sub(r"<[^>]+>", "", _clean(block))).replace("\n", "<br/>")
                    story.append(Paragraph(plain, body))
    SimpleDocTemplate(out_path, pagesize=A4, leftMargin=16 * mm, rightMargin=16 * mm,
                      topMargin=14 * mm, bottomMargin=14 * mm, title=_clean(title)).build(story)
    return out_path


def send_document(token, chat, path, caption="", parse_mode="HTML"):
    import json
    import urllib.request
    import uuid
    boundary = "----pdf" + uuid.uuid4().hex
    fields = {"chat_id": str(chat), "caption": caption[:1024]}
    if caption and parse_mode:
        fields["parse_mode"] = parse_mode
    parts = [f'--{boundary}\r\nContent-Disposition: form-data; name="{k}"\r\n\r\n{v}\r\n'.encode() for k, v in fields.items()]
    with open(path, "rb") as f:
        parts.append(f'--{boundary}\r\nContent-Disposition: form-data; name="document"; filename="{os.path.basename(path)}"\r\n'
                     f"Content-Type: application/pdf\r\n\r\n".encode() + f.read() + b"\r\n")
    parts.append(f"--{boundary}--\r\n".encode())
    req = urllib.request.Request(f"https://api.telegram.org/bot{token}/sendDocument", data=b"".join(parts),
                                 headers={"Content-Type": f"multipart/form-data; boundary={boundary}"})
    with urllib.request.urlopen(req, timeout=120) as r:
        res = json.load(r)
    print("sendDocument", res.get("ok"), res.get("description", ""))
    if not res.get("ok"):
        raise RuntimeError(res)
    return res["result"]["message_id"]
