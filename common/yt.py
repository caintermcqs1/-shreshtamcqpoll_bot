"""Shared helpers for Sir's YouTube channel (used by the CA Inter, CMA Inter and FRATERNITY bots).

groups_for(title, description) decides which Inter groups a video belongs to:
  * the title decides when it names a level (CA Inter / CMA Inter / Final / Foundation / CS);
  * otherwise the video's own description intro is read (Sir's custom first lines, not the
    standard "Enrol for Various courses…" footer), so videos like "GST May 27 F2F batch"
    (description: "CA Inter GST Batch …") still reach the right groups (user, 12 Dec).
  * GST / IDT / Indirect Tax videos that are not Final/Foundation/CS go to BOTH Inter groups.

fetch_posts() reads the channel's community posts (Posts tab).
"""
import html, json, re, urllib.parse, urllib.request

FINAL = re.compile(r"\b(CA|CMA)\s*Final\b|\bFinal\s*(DT|IDT|Audit|FR|AFM|SCM|IBS)\b|\bCA\s*(and|&|/)\s*CMA\s*Final\b", re.I)
FOUND = re.compile(r"\bFoundation\b", re.I)
CS = re.compile(r"\bCS\b")
CA_I = re.compile(r"\bCA\s*Inter(mediate)?\b|\bCA\s*(and|&|/)\s*CMA\s*Inter", re.I)
CMA_I = re.compile(r"\bCMA\s*Inter(mediate)?\b|\bCA\s*(and|&|/)\s*CMA\s*Inter", re.I)
CMA_ANY = re.compile(r"\bCMA\b(?!\s*(Final|Foundation))", re.I)   # old CMA title rule
COMMON = re.compile(r"\bGST\b|\bIDT\b|Indirect\s*Tax", re.I)
DTAX = re.compile(r"\bDT\b|Direct\s*Tax|Income\s*Tax", re.I)   # DT syllabus is the same in CA and CMA (user, 30 Dec)
FOOTER = re.compile(r"Enrol for Various courses|Welcome to My Channel|Also Join our Telegram|Follow us on|#\w+\s*#\w+", re.I)


def intro(desc, limit=500):
    """Sir's own first lines of the description, without the standard footer."""
    desc = desc or ""
    m = FOOTER.search(desc)
    if m:
        desc = desc[:m.start()]
    return desc[:limit]


def _groups(text, title_rule):
    g = set()
    ca, cma = bool(CA_I.search(text)), bool(CMA_I.search(text) or (title_rule and CMA_ANY.search(text)))
    excluded = bool(FINAL.search(text) or FOUND.search(text) or CS.search(text))
    if ca:
        g.add("ca")
    if cma:
        g.add("cma")
    if COMMON.search(text) and not excluded:
        g |= {"ca", "cma"}
    if g and DTAX.search(text) and not excluded:
        g |= {"ca", "cma"}   # a CA Inter / CMA Inter Direct Tax video goes to both
    return g


def has_level(text):
    return bool(CA_I.search(text) or CMA_ANY.search(text) or FINAL.search(text) or FOUND.search(text) or CS.search(text))


def groups_for(title, desc=""):
    """Set of Inter groups ('ca', 'cma') this video belongs to."""
    if has_level(title):
        return _groups(title, True)
    g = _groups(intro(desc), False)   # title names no level: Sir's description decides first
    if g or has_level(intro(desc)):
        return g
    return _groups(title, True)


CMA_FOUND = re.compile(r"\bCMA\s*Foundation\b", re.I)


CA_FIN = re.compile(r"\bCA\s*Final\b|\bFinal\s*(DT|IDT|Audit|FR|AFM|IBS)\b|\bCA\s*(and|&|/)\s*CMA\s*Final\b", re.I)
CMA_FIN = re.compile(r"\bCMA\s*Final\b", re.I)


def _levels(text, title_rule):
    lv = set(_groups(text, title_rule))
    if FOUND.search(text) and not CMA_FOUND.search(text) and not CS.search(text):
        lv.add("found")
    if CA_FIN.search(text):
        lv.add("ca_final")
    if CMA_FIN.search(text):
        lv.add("cma_final")
    if lv & {"ca_final", "cma_final"} and (COMMON.search(text) or DTAX.search(text)):
        lv |= {"ca_final", "cma_final"}   # DT / GST / IDT are common to CA Final and CMA Final (user, 30 Dec)
    return lv


def levels_for(title, desc=""):
    """Like groups_for, plus 'found' for CA Foundation videos (FRATERNITY level topics)."""
    if has_level(title):
        return _levels(title, True)
    lv = _levels(intro(desc), False)   # title names no level: Sir's description decides first
    if lv or has_level(intro(desc)):
        return lv
    return _levels(title, True)


# ---------- community posts ----------

def fetch_posts(fetch, channel_url):
    """[(post_id, text, image_url_or_None)] newest first, from the channel's Posts tab."""
    page = fetch(channel_url.rstrip("/") + "/posts")
    m = re.search(r"var ytInitialData = (\{.*?\});</script>", page)
    if not m:
        return []
    out = []

    def walk(o):
        if isinstance(o, dict):
            if "backstagePostRenderer" in o:
                p = o["backstagePostRenderer"]
                text = "".join(r.get("text", "") for r in (p.get("contentText") or {}).get("runs", []))
                img = None
                att = p.get("backstageAttachment") or {}
                thumbs = ((att.get("backstageImageRenderer") or {}).get("image") or {}).get("thumbnails") or []
                if not thumbs:
                    multi = (att.get("postMultiImageRenderer") or {}).get("images") or []
                    if multi:
                        thumbs = ((multi[0].get("backstageImageRenderer") or {}).get("image") or {}).get("thumbnails") or []
                if thumbs:
                    img = thumbs[-1].get("url")
                    if img and img.startswith("//"):
                        img = "https:" + img
                if p.get("postId"):
                    out.append((p["postId"], text, img))
                return
            for v in o.values():
                walk(v)
        elif isinstance(o, list):
            for v in o:
                walk(v)

    walk(json.loads(m.group(1)))
    return out


def post_caption(head, text, pid, limit=850):
    body = text.strip()
    if len(body) > limit:
        body = body[:limit].rsplit(" ", 1)[0] + " …"
    return (f"{head}\n\n{html.escape(body)}\n\n" if body else f"{head}\n\n") + \
        f"🔗 https://www.youtube.com/post/{pid}"


def tg_post(token, chat_id, thread, caption, photo=None):
    """sendPhoto (image post) or sendMessage; raises on failure."""
    method = "sendPhoto" if photo else "sendMessage"
    data = {"chat_id": chat_id, "parse_mode": "HTML"}
    if photo:
        data.update(photo=photo, caption=caption[:1024])
    else:
        data.update(text=caption, disable_web_page_preview="true")
    if thread:
        data["message_thread_id"] = thread
    req = urllib.request.Request(f"https://api.telegram.org/bot{token}/{method}",
                                 data=urllib.parse.urlencode(data).encode())
    with urllib.request.urlopen(req, timeout=30) as r:
        res = json.load(r)
    if not res.get("ok"):
        raise RuntimeError(res)
    return res["result"]["message_id"]


def check_posts(state, fetch, channel_url, want, send, head):
    """Share new community posts. want(text) -> bool; send(caption, photo) posts it.
    First run only records the existing posts (no backlog)."""
    try:
        posts = fetch_posts(fetch, channel_url)
    except Exception as e:
        print("YouTube posts check failed:", e)
        return
    if not posts:
        return
    seen = state.setdefault("yt_posts_seen", [])
    if not state.get("yt_posts_seeded"):
        seen += [p for p, _, _ in posts if p not in seen]
        state["yt_posts_seeded"] = True
        print("YouTube posts seeded:", len(posts))
        return
    for pid, text, img in reversed(posts):
        if pid in seen:
            continue
        if not want(text):
            print("YouTube post skip:", text[:80].replace("\n", " "))
            seen.append(pid)
            continue
        try:
            send(post_caption(head, text, pid), img)
        except Exception as e:
            print("YouTube post send failed (retry next run):", pid, e)
            continue
        seen.append(pid)
        print("Shared YouTube post:", pid)
    state["yt_posts_seen"] = seen[-200:]
