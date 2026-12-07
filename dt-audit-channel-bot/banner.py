"""Day banner image for the DT & Audit channel (made at post time; needs Pillow, fonts from ./fonts)."""
import html, os, re
from datetime import date

HERE = os.path.dirname(os.path.abspath(__file__))
W, H = 1280, 640
GOLD = (247, 193, 59)
LIGHT = (170, 210, 235)
WHITE = (255, 255, 255)


def _font(bold, size):
    from PIL import ImageFont
    names = (["Poppins-Bold.ttf"] if bold else ["Poppins-Medium.ttf"])
    dirs = [os.path.join(HERE, "fonts"), "/usr/share/fonts/truetype/google-fonts"]
    for dr in dirs:
        for n in names:
            p = os.path.join(dr, n)
            if os.path.exists(p):
                return ImageFont.truetype(p, size)
    dv = "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf" if bold else "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"
    return ImageFont.truetype(dv, size) if os.path.exists(dv) else ImageFont.load_default()


def _wrap(d, text, f, maxw):
    lines, cur = [], ""
    for w in text.split():
        t = (cur + " " + w).strip()
        if d.textlength(t, font=f) <= maxw:
            cur = t
        else:
            lines.append(cur)
            cur = w
    if cur:
        lines.append(cur)
    return lines


def parse_day(day):
    """(chapter, topic) from the header text of the day."""
    hdr = html.unescape(re.sub(r"<[^>]+>", "", day["morning"][0]["text"]))
    ln = next((l for l in hdr.split("\n") if l.startswith("📚")), "")[1:].strip()
    ch, _, tp = ln.partition(" – ")
    return ch.strip(), (tp.strip() or ch.strip())


def make(day, out, answer_label="4 PM Answers", question_label="10 AM Questions"):
    from PIL import Image, ImageDraw
    chapter, topic = parse_day(day)
    n_q = sum(1 for m in day["morning"] if m.get("type") == "quiz")
    im = Image.new("RGB", (W, H))
    px = im.load()
    for y in range(H):
        for x in range(0, W, 2):
            t = (x / W) * 0.55 + (y / H) * 0.45
            c = (int(10 + 8 * t), int(25 + 60 * t), int(60 + 60 * t))
            px[x, y] = c
            px[x + 1, y] = c
    d = ImageDraw.Draw(im)
    d.ellipse((900, -220, 1480, 360), fill=(18, 70, 110))
    d.ellipse((1010, 380, 1400, 770), fill=(16, 58, 96))
    d.rectangle((0, 0, 14, H), fill=GOLD)
    subj = str(day.get("subject", "Audit")).upper()
    d.text((70, 58), f"CA FINAL  ·  {subj}  ·  DAILY MCQ", font=_font(False, 30), fill=GOLD)
    d.text((66, 100), f"DAY {day['day']}", font=_font(True, 150), fill=WHITE)
    y = 300
    d.text((72, y), chapter, font=_font(False, 34), fill=LIGHT)
    y += 56
    tf = _font(True, 46)
    for ln in _wrap(d, topic, tf, 1080)[:2]:
        d.text((72, y), ln, font=tf, fill=WHITE)
        y += 62
    cf = _font(False, 26)
    x, cy = 72, 540
    for chip in ["1 Case", f"{n_q} MCQs", question_label, answer_label]:
        w = d.textlength(chip, font=cf) + 44
        d.rounded_rectangle((x, cy, x + w, cy + 50), radius=25, outline=GOLD, width=2)
        d.text((x + 22, cy + 8), chip, font=cf, fill=WHITE)
        x += w + 16
    logo = os.path.join(HERE, "logo.jpg")
    if os.path.exists(logo):
        lg = Image.open(logo).convert("RGB")
        lw = 300
        lg = lg.resize((lw, int(lw * lg.height / lg.width)), Image.LANCZOS)
        pad = 18
        cw, ch = lg.width + 2 * pad, lg.height + 2 * pad
        card = Image.new("RGB", (cw, ch), (255, 255, 255))
        card.paste(lg, (pad, pad))
        mask = Image.new("L", (cw, ch), 0)
        ImageDraw.Draw(mask).rounded_rectangle((0, 0, cw - 1, ch - 1), radius=28, fill=255)
        cx, cy0 = W - cw - 60, 52
        d.rounded_rectangle((cx - 4, cy0 - 4, cx + cw + 3, cy0 + ch + 3), radius=32, fill=GOLD)
        im.paste(card, (cx, cy0), mask)
    else:
        d.text((W - 70, 590), "SHRESHTA", font=_font(True, 34), fill=GOLD, anchor="rs")
    d.text((W - 70, 612), date.fromisoformat(day["date"]).strftime("%a, %d %b %Y"), font=_font(False, 22),
           fill=LIGHT, anchor="rs")
    im.save(out, optimize=True)
    return out
