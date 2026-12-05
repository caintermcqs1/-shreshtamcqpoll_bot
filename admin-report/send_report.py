"""Send admin-report/report.txt (trusted HTML written by us) to the MCQ'S poll admin group (workflow 20).
A report that fits in one message is sent as text. A longer one is sent as ONE PDF file (text_pdf.py) with a short
caption (user, 5 Dec 2026 – no long series of messages in the group). A line '=====' starts a new section."""
import json, os, time, urllib.parse, urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
TOKEN = os.environ["BOT_TOKEN"]
CHAT = os.environ.get("ADMIN_CHAT", "-1004340727881")  # MCQ'S poll group (admins only)
LIMIT = 3900


def chunks(text):
    out, cur = [], ""
    for block in text.replace("\n=====\n", "\n\n\u0000\n\n").split("\n\n"):
        if block.strip() == "\u0000":
            if cur.strip():
                out.append(cur.strip())
            cur = ""
            continue
        while len(block) > LIMIT:
            cut = block.rfind("\n", 0, LIMIT)
            if cut <= 0:
                cut = LIMIT
            out.append(block[:cut]); block = block[cut:]
        if len(cur) + len(block) + 2 > LIMIT and cur.strip():
            out.append(cur.strip()); cur = ""
        cur += block + "\n\n"
    if cur.strip():
        out.append(cur.strip())
    return out


def send(text):
    data = {"chat_id": CHAT, "text": text, "parse_mode": "HTML", "disable_web_page_preview": "true"}
    req = urllib.request.Request(f"https://api.telegram.org/bot{TOKEN}/sendMessage", data=urllib.parse.urlencode(data).encode())
    with urllib.request.urlopen(req, timeout=30) as r:
        res = json.load(r)
    print("sendMessage", res.get("ok"), res.get("description", ""))
    if not res.get("ok"):
        raise SystemExit(1)


def caption_for(text):
    """Short message that goes with the PDF: the report's first section if it is short, else its first line."""
    first = text.split("\n=====\n", 1)[0].strip()
    if len(first) > 900:
        first = first.splitlines()[0]
    return first + "\n\n📎 <i>Full details are in the PDF above – open it only if you need it.</i>"


with open(os.path.join(HERE, "report.txt"), encoding="utf-8") as f:
    report = f.read().strip()
parts = chunks(report)
if len(parts) == 1:
    send(parts[0])
    print("1 message sent")
else:
    # User (5 Dec): no long series of messages in the MCQ'S poll group – a long report goes as ONE PDF file.
    import re
    import sys
    sys.path.insert(0, HERE)
    from text_pdf import send_document, text_to_pdf
    title = re.sub(r"<[^>]+>", "", report.splitlines()[0]).strip(" 📦📋🔔")
    name = re.sub(r"[^A-Za-z0-9]+", "_", title).strip("_")[:80] or "Report"
    out = text_to_pdf(report, os.path.join(HERE, name + ".pdf"), title, "SHRESHTA – admin report (MCQ'S poll group)")
    try:
        send_document(TOKEN, CHAT, out, caption_for(report))
    except Exception as e:  # caption HTML problem → retry with a plain caption
        print("caption retry:", e)
        send_document(TOKEN, CHAT, out, re.sub(r"<[^>]+>", "", caption_for(report)), parse_mode=None)
    print("PDF sent instead of", len(parts), "messages")
