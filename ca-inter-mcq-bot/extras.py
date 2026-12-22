"""Extras for the CA Inter MCQ group: daily fact, promotions,
official ICAI Intermediate announcements, and CA Inter YouTube videos.

Usage: python extras.py <fact|promo|check|all>
State is kept in extras_state.json (separate from the MCQ state.json).
"""
import datetime as dt
import html
import json
import os
import re
import sys
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "common"))
import yt  # noqa: E402  shared YouTube helpers (video → group rules, community posts)
STATE_FILE = os.path.join(HERE, "extras_state.json")
CFG_FILE = os.path.join(HERE, "extras_config.json")
IST = dt.timezone(dt.timedelta(hours=5, minutes=30))
UA = "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124 Safari/537.36"

TOKEN = os.environ["BOT_TOKEN"]
try:
    with open(os.path.join(HERE, "config.json"), encoding="utf-8") as _f:
        _chat = json.load(_f).get("chat_id")
except (FileNotFoundError, ValueError):
    _chat = None
CHAT_ID = str(_chat or os.environ["CHAT_ID"]).strip()
TOPIC_ID = os.environ.get("TOPIC_ID", "").strip()


def load(path, default):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except FileNotFoundError:
        return default


def save_state(state):
    with open(STATE_FILE, "w", encoding="utf-8") as f:
        json.dump(state, f, ensure_ascii=False, indent=2)


def today():
    return dt.datetime.now(IST).date().isoformat()


def fetch(url):
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept-Language": "en-US,en;q=0.9"})
    with urllib.request.urlopen(req, timeout=30) as r:
        return r.read().decode("utf-8", errors="replace")


def send_video(vid, caption, where="updates"):
    """Post a YouTube video as its thumbnail photo + caption (no generic link card). Falls back to text."""
    for q in ("maxresdefault", "hqdefault"):
        data = {"chat_id": CHAT_ID, "photo": f"https://i.ytimg.com/vi/{vid}/{q}.jpg",
                "caption": caption, "parse_mode": "HTML"}
        thread = (load(CFG_FILE, {}).get("topics", {}).get(CHAT_ID, {}) or {}).get(where)
        if thread:
            data["message_thread_id"] = thread
        elif TOPIC_ID:
            data["message_thread_id"] = TOPIC_ID
        try:
            req = urllib.request.Request(f"https://api.telegram.org/bot{TOKEN}/sendPhoto",
                                         data=urllib.parse.urlencode(data).encode())
            with urllib.request.urlopen(req, timeout=30) as r:
                if json.load(r).get("ok"):
                    return
        except Exception as e:
            print("YouTube photo", q, "failed:", e)
    send(caption, preview=False, where=where)


def send(text, preview=False, where="general"):
    data = {
        "chat_id": CHAT_ID,
        "text": text,
        "parse_mode": "HTML",
        "disable_web_page_preview": "false" if preview else "true",
    }
    thread = (load(CFG_FILE, {}).get("topics", {}).get(CHAT_ID, {}) or {}).get(where)
    if thread:
        data["message_thread_id"] = thread
    elif TOPIC_ID:
        data["message_thread_id"] = TOPIC_ID
    req = urllib.request.Request(
        f"https://api.telegram.org/bot{TOKEN}/sendMessage",
        data=urllib.parse.urlencode(data).encode(),
    )
    with urllib.request.urlopen(req, timeout=30) as r:
        res = json.load(r)
    if not res.get("ok"):
        raise RuntimeError(res)
    print("Sent:", text.splitlines()[0][:80])
    return res["result"]["message_id"]


def post_broadcast(state):
    """One-off message (broadcast.json, trusted HTML) to all promo targets: CA Inter, CMA Inter and FRATERNITY General.
    Each target is sent once per broadcast id, so a re-run only retries the groups that failed."""
    b = load(os.path.join(HERE, "broadcast.json"), {})
    bid, text = b.get("id"), (b.get("text") or "").strip()
    if not bid or not text:
        print("broadcast.json is empty")
        return
    targets = load(os.path.join(HERE, "promos_v2.json"), {}).get("targets", [])
    done = state.setdefault("broadcast_done", [])
    for t in targets:
        key = f"{bid}:{t['id']}"
        if key in done:
            continue
        try:
            if t["chat_id"] == "main":
                mid = send(text, preview=False)
            else:
                mid = tg_send(t["chat_id"], text, preview=False)
            done.append(key)
            state.setdefault("broadcast_ids", {})[key] = mid   # kept so the message can be edited later
            print("Broadcast sent to", t["name"], "message", mid)
        except Exception as ex:
            print(f"Broadcast to {t['id']} failed:", ex)


def post_notice():
    """Post notice.txt (trusted HTML written by us) and pin it with a notification to all members."""
    with open(os.path.join(HERE, "notice.txt"), encoding="utf-8") as f:
        text = f.read().strip()
    mid = send(text)
    req = urllib.request.Request(
        f"https://api.telegram.org/bot{TOKEN}/pinChatMessage",
        data=urllib.parse.urlencode({"chat_id": CHAT_ID, "message_id": mid,
                                     "disable_notification": "false"}).encode(),
    )
    with urllib.request.urlopen(req, timeout=30) as r:
        print("Pinned:", json.load(r).get("ok"))


def post_announce():
    """Post announce.txt (trusted HTML written by us) in Group 1, Group 2 and General; pin the General copy."""
    with open(os.path.join(HERE, "announce.txt"), encoding="utf-8") as f:
        text = f.read().strip()
    for g in ("g1", "g2"):
        try:
            send(text, where=g)
        except Exception as e:
            print(f"{g}: could not send announcement: {e}")
    mid = send(text)
    req = urllib.request.Request(
        f"https://api.telegram.org/bot{TOKEN}/pinChatMessage",
        data=urllib.parse.urlencode({"chat_id": CHAT_ID, "message_id": mid,
                                     "disable_notification": "true"}).encode(),
    )
    with urllib.request.urlopen(req, timeout=30) as r:
        print("Pinned:", json.load(r).get("ok"))


# ---------------- daily fact ----------------
def todays_group():
    """Group of today's MCQ day (from the MCQ bot's state), or None."""
    st = load(os.path.join(HERE, "state.json"), {}) or {}
    t = today()
    for h in reversed(st.get("history", [])):
        if h.get("date") == t:
            return h.get("group")
    p = st.get("pending")
    if p and p.get("date") == t:
        plan = load(os.path.join(HERE, "plan.json"), []) or []
        if p.get("index", 0) < len(plan):
            return plan[p["index"]].get("group")
    return None


MOTIVATION = [
    "Jan 2027 is not far – every hour you study today is a mark you collect in the exam hall.",
    "ICAI doesn't check how hard the paper was – it checks how well you prepared. Prepare well.",
    "The pass list has room for everyone who refuses to give up.",
    "40 in each, 50 in aggregate – one chapter at a time, one paper at a time.",
    "Reading is learning; writing answers is passing. Practise one question today.",
    "RTPs, MTPs and PYQs are your best teachers – don't leave them for the last week.",
    "Three revisions turn \"I've read it\" into \"I can write it\".",
    "Standards, sections and formats – learn them once properly, revise them many times.",
    "Every CA was once a CA Inter student who doubted themselves – and kept going anyway.",
    "A tough chapter is not a wall, it's a step. Climb it today.",
    "Compare yourself with who you were yesterday, not with the topper.",
    "Failure in a mock is free; failure in the exam is costly. Make your mistakes now.",
    "Phone down, book open – the next 2 hours decide more than you think.",
    "Consistency beats talent when talent doesn't stay consistent.",
    "\"CA\" next to your name is built by small daily habits – start today's habit now.",
    "Small steps every day add up to a big result. Keep going! 💪",
    "You don't have to be perfect – just better than yesterday.",
    "Every page you revise today is one less worry in the exam hall.",
    "Discipline beats motivation. Show up, open the book, start.",
    "The CA tag is earned one chapter at a time – today's chapter counts.",
    "Tough syllabus, tougher you. Keep pushing! 🔥",
    "Consistency is your superpower. One more hour today.",
    "Don't count the days, make the days count.",
    "Mistakes in practice mean fewer mistakes in the exam. Keep practising.",
    "Your future self will thank you for the effort you put in today.",
    "Revision is where marks are made. Don't skip it.",
    "Believe in your preparation – it is stronger than you think.",
    "Focus on progress, not perfection. 🚀",
    "Every topper was once a beginner who refused to quit.",
    "Study now, celebrate later. 🎯",
    "One concept clear today = one question right in the exam.",
    "Stay calm, stay consistent, stay confident.",
    "The pain of discipline is lighter than the pain of regret.",
    "Write answers, not just read them – the exam rewards practice.",
    "You are closer to your goal than you were yesterday. Keep going! ✨",
]


def post_fact(state):
    """6 PM: post in BOTH group topics every day; all topics get a Study Tip one day and a Fun Fact the next."""
    if state.get("last_fact_date") == today():
        print("Fact/tip already posted today")
        return
    facts = load(os.path.join(HERE, "facts.json"), []) or []
    tips = load(os.path.join(HERE, "tips.json"), []) or []
    step = state.get("fact_cycle", 0)
    want = "tip" if step % 2 == 0 else "fact"
    for group, g in (("Group 1", "g1"), ("Group 2", "g2")):
        kind_key = f"next_kind_{g}"
        kind = want
        pool = [f for f in (facts if kind == "fact" else tips) if f.get("group") == group]
        if not pool:
            kind = "fact"
            pool = [f for f in facts if f.get("group") == group]
            if not pool:
                continue
        key = f"{kind}_index_{g}"
        i = state.get(key, 0) % len(pool)
        f = pool[i]
        head = "💡 <b>Fun Fact" if kind == "fact" else "📚 <b>Study Tip"
        text = (f"{head} – {html.escape(f.get('subject', 'CA Inter'))}</b>\n\n"
                f"<b>{html.escape(f['title'])}</b>\n{html.escape(f['text'])}")
        if f.get("link"):
            text += f"\n\n📌 <b>Link to your syllabus:</b> {html.escape(f['link'])}"
        if f.get("source"):
            text += f"\n\n<i>Source: {html.escape(f['source'])}</i>"
        if kind == "tip":
            mi = state.get("motivation_index", 0) % len(MOTIVATION)
            text += f"\n\n🔥 <b>Today's motivation:</b> <i>{html.escape(MOTIVATION[mi])}</i>"
            state["motivation_index"] = mi + 1
        try:
            send(text, where=g)
        except Exception as e:
            print(f"{group}: could not send: {e}")
            continue
        state[key] = i + 1
        state[kind_key] = "tip" if kind == "fact" else "fact"
        state["fact_cycle"] = step + 1
    state["last_fact_date"] = today()


# ---------------- promotion ----------------
PROMO_V2_APPROVAL = "promos-v2-20nov"


def tg_send(chat_id, text, preview=True):
    """Send to another group's General (no topic)."""
    data = {"chat_id": chat_id, "text": text, "parse_mode": "HTML",
            "disable_web_page_preview": "false" if preview else "true"}
    req = urllib.request.Request(f"https://api.telegram.org/bot{TOKEN}/sendMessage",
                                 data=urllib.parse.urlencode(data).encode())
    with urllib.request.urlopen(req, timeout=30) as r:
        res = json.load(r)
    if not res.get("ok"):
        raise RuntimeError(res)
    print("Sent to", chat_id, ":", text.splitlines()[0][:60])
    return res["result"]["message_id"]


def promo_v2_approved():
    appr = load(os.path.join(HERE, "..", "approvals", "approvals.json"), {})
    item = next((i for i in appr.get("items", []) if i.get("id") == PROMO_V2_APPROVAL), None)
    return bool(item) and item.get("status") == "approved"


def post_promo_v2(state):
    """Tue/Thu/Sat 7 PM: the same promo (one per day, rotating) to CA Inter, CMA Inter and FRATERNITY General."""
    cfg = load(os.path.join(HERE, "promos_v2.json"), {})
    promos, targets = cfg.get("promos", []), cfg.get("targets", [])
    if not promos or not targets:
        return
    if state.get("promo2_last_date") == today():
        print("Promo (v2) already posted today")
        return
    i = state.get("promo2_index", 0) % len(promos)
    day_map = cfg.get("day_map", {})   # fixed promo per weekday (Mon=0): Tue 1st, Thu 2nd, Sat 3rd
    wd = str(dt.datetime.now(IST).weekday())
    if wd in day_map:
        i = day_map[wd] % len(promos)
    done = [k for k in state.get("promo2_done", []) if k.startswith(today())]
    for t in targets:
        key = f"{today()}:{t['id']}"
        text = promos[i].get(t["id"])
        if key in done or not text:
            continue
        try:
            if t["chat_id"] == "main":
                send(text, preview=False)   # no link-preview card (the card did not open the site); the link line works
            else:
                tg_send(t["chat_id"], text, preview=False)
            done.append(key)
        except Exception as e:
            print(f"Promo to {t['id']} failed (will retry in the backup run):", e)
    state["promo2_done"] = done
    if all(f"{today()}:{t['id']}" in done for t in targets if promos[i].get(t["id"])):
        state["promo2_index"] = i + 1
        state["promo2_last_date"] = today()
        state["last_promo_date"] = today()   # health check looks at this


def post_review(state):
    """Sunday 8 PM: honest-review request (Play Store + Google) to every promo target."""
    rv = load(os.path.join(HERE, "review.json"), {})
    if not rv.get("active") or not rv.get("text"):
        print("Review post is switched off")
        return
    if state.get("review_last_date") == today():
        print("Review post already sent today")
        return
    targets = load(os.path.join(HERE, "promos_v2.json"), {}).get("targets", [])
    targets = [t for t in targets if t["id"] not in rv.get("exclude_targets", [])]   # e.g. FRATERNITY is excluded (user, 14 Dec)
    done = [k for k in state.get("review_done", []) if k.startswith(today())]
    for t in targets:
        key = f"{today()}:{t['id']}"
        if key in done:
            continue
        try:
            if t["chat_id"] == "main":
                send(rv["text"], preview=False)
            else:
                tg_send(t["chat_id"], rv["text"], preview=False)
            done.append(key)
        except Exception as e:
            print(f"Review post to {t['id']} failed (will retry in the backup run):", e)
    state["review_done"] = done
    if targets and all(f"{today()}:{t['id']}" in done for t in targets):
        state["review_last_date"] = today()


def post_promo(state):
    if promo_v2_approved():
        post_promo_v2(state)
        return
    if dt.datetime.now(IST).weekday() == 5:
        print("Saturday promo starts only with the new promo set (not approved yet)")
        return
    if state.get("last_promo_date") == today():
        print("Promo already posted today")
        return
    promos = load(os.path.join(HERE, "promos.json"), [])
    if not promos:
        return
    i = 0   # old promo 2 has outdated timings (2 PM answers, "share with friends"), so until v2 is approved only promo 1 goes out
    send(promos[i]["text"], preview=True)  # promo text is trusted HTML written by us
    state["promo_index"] = i + 1
    state["last_promo_date"] = today()


# ---------------- ICAI official announcements ----------------
ICAI_URL = "https://www.icai.org/category/announcements"
ICAI_SOURCES = [
    ICAI_URL,
    "https://www.icai.org/category/bos-important-announcements",  # MTP / RTP / LVRC notices from BoS
]
ITEM_RE = re.compile(r'<li[^>]*class=["\'][^"\']*list-group-item[^"\']*["\'][^>]*>\s*<a[^>]*?href\s*=\s*["\']([^"\']+)["\'][^>]*>(.*?)</a>', re.S | re.I)


def clean(s):
    s = re.sub(r"<[^>]+>", "", s)
    return re.sub(r"\s+", " ", html.unescape(s)).strip()


def icai_message(title, url):
    return (
        "📢 <b>ICAI Official Update – CA Intermediate</b>\n\n"
        f"{html.escape(title)}\n\n"
        f'🔗 Official link: <a href="{html.escape(url)}">{html.escape(url)}</a>\n'
        "<i>Source: icai.org</i>"
    )


def post_icai_manual(state):
    """One-off ICAI items we decided to share by hand (icai_manual.json), each posted once."""
    items = load(os.path.join(HERE, "icai_manual.json"), [])
    done = state.setdefault("icai_manual_done", [])
    for it in items:
        if it["title"] in done:
            continue
        try:
            send(icai_message(it["title"], it["url"]), where="icai")
            done.append(it["title"])
            log_notice(state, it["title"], it["url"], "sent")
            print("ICAI manual item posted:", it["title"])
        except Exception as e:
            print("ICAI manual item failed:", e)


# Notices for all levels often do not say "Inter" (21 Dec 2026: "Schedule of Examinations, May 2027" was
# skipped for that reason). Post student/exam notices too, unless they are only for another level or course.
ICAI_STUDENT_RE = re.compile(r"\b(exam(ination)?s?|students?|results?|admit\s*cards?|time\s*table|registration|articleship|"
                             r"practical\s*training|study\s*material|syllabus|mock\s*test|RTPs?|MTPs?|ICITSS)\b", re.I)
ICAI_OTHER_RE = re.compile(r"\b(foundation|final|post\s*qualification|DMBF|ISA|AICITSS|advanced|observers?|tenders?|members?|"
                           r"empanel\w*|recruitment|examiners?|question\s*bank|valuation|insolvency)\b", re.I)


def icai_wanted(title, kw):
    return bool(kw.search(title) or (ICAI_STUDENT_RE.search(title) and not ICAI_OTHER_RE.search(title)))


def log_notice(state, title, url, status):
    """Every new notice is logged (sent / skipped / failed); the daily report in the admin group lists them."""
    log = [x for x in state.get("notice_log", []) if x["title"] != title]
    log.append({"date": today(), "title": title, "url": url, "status": status})
    state["notice_log"] = log[-60:]


def check_icai(state, cfg):
    seen = state.setdefault("icai_seen", [])
    seeded = state.setdefault("icai_seeded", [ICAI_URL] if seen else [])
    kw = re.compile(cfg.get("icai_keywords", r"\binter(mediate)?\b"), re.I)
    new, ok = [], False
    for src in ICAI_SOURCES:
        try:
            page = fetch(src)
        except Exception as e:
            print("ICAI fetch failed:", src, e)
            continue
        items = ITEM_RE.findall(page)
        if not items:
            print("ICAI page format changed: no items found at", src, "length", len(page))
            i = page.find("list-group-item")
            print("ICAI around list-group-item:", re.sub(r"\s+", " ", page[max(0, i - 100):i + 400]) if i >= 0 else "not present")
            continue
        ok = True
        first_run = src not in seeded
        for href, title in items:
            title = clean(title)
            url = urllib.parse.urljoin(src, href)
            key = title  # some items share a URL (e.g. results portal), so key on title
            if key in seen:
                continue
            seen.append(key)
            if first_run:
                continue
            if icai_wanted(title, kw):
                new.append((title, url))
            else:
                log_notice(state, title, url, "skipped")
        if first_run:
            seeded.append(src)
            print(f"ICAI: first run for {src}, marked {len(items)} existing items as seen")
    state["icai_fail_count"] = 0 if ok else state.get("icai_fail_count", 0) + 1
    state["icai_seen"] = seen[-400:]
    for title, url in reversed(new):  # oldest first
        try:
            send(icai_message(title, url), where="icai")
            log_notice(state, title, url, "sent")
        except Exception as e:  # not marked as seen, so the next check tries again
            print("ICAI send failed:", title, e)
            seen.remove(title)
            state["icai_seen"] = seen[-400:]
            log_notice(state, title, url, "failed")
    post_icai_manual(state)


# ---------------- YouTube (CA Inter only) ----------------
def channel_id(cfg, state):
    if state.get("yt_channel_id"):
        return state["yt_channel_id"]
    page = fetch(cfg["youtube_channel_url"])
    m = re.search(r'<link rel="canonical" href="https://www\.youtube\.com/channel/(UC[\w-]{22})"', page) or \
        re.search(r'"channelId":"(UC[\w-]{22})"', page) or \
        re.search(r'"externalId":"(UC[\w-]{22})"', page)
    if not m:
        raise RuntimeError("Could not find YouTube channel id")
    state["yt_channel_id"] = m.group(1)
    return m.group(1)


def channel_page_videos(cfg):
    """Newest video ids from the channel's Videos and Shorts pages (the RSS feed can lag by hours)."""
    base = cfg["youtube_channel_url"].rstrip("/")
    ids = []
    for path, pat in (("videos", r"i\.ytimg\.com/vi/([\w-]{11})/"), ("shorts", r"shorts-shelf-item-([\w-]{11})")):
        try:
            page = fetch(f"{base}/{path}")
        except Exception as e:
            print("YouTube page fetch failed:", path, e)
            continue
        found = []
        for vid in re.findall(pat, page):
            if vid not in found:
                found.append(vid)
        ids += found[:6]
    return ids


def video_title(vid):
    data = json.loads(fetch(f"https://www.youtube.com/oembed?url=https://www.youtube.com/watch?v={vid}&format=json"))
    return data.get("title", "")


def check_youtube(state, cfg):
    if not cfg.get("youtube_channel_url"):
        return
    try:
        cid = channel_id(cfg, state)
        feed = fetch(f"https://www.youtube.com/feeds/videos.xml?channel_id={cid}")
    except Exception as e:
        print("YouTube fetch failed:", e)
        return
    ns = {"a": "http://www.w3.org/2005/Atom", "yt": "http://www.youtube.com/xml/schemas/2015",
          "media": "http://search.yahoo.com/mrss/"}
    root = ET.fromstring(feed)
    kw = re.compile(cfg.get("youtube_keywords", r"\binter(mediate)?\b"), re.I)
    # title, or Sir's own description lines when the title names no level (see common/yt.py) – user, 12 Dec
    match = lambda t, d="": "ca" in yt.groups_for(t, d)
    motiv = re.compile(cfg["youtube_motivation_keywords"], re.I) if cfg.get("youtube_motivation_keywords") else None
    excl = re.compile(cfg["youtube_exclude_keywords"], re.I) if cfg.get("youtube_exclude_keywords") else None
    seen = state.setdefault("yt_seen", [])
    first_run = not seen
    if "yt_shared" not in state:
        state["yt_shared"] = list(seen)   # start of the shared log: everything seen so far counts as handled
    shared = state["yt_shared"]
    now = dt.datetime.now(dt.timezone.utc)
    new = []
    for e in root.findall("a:entry", ns):
        vid = e.findtext("yt:videoId", "", ns)
        title = e.findtext("a:title", "", ns)
        desc = e.findtext("media:group/media:description", "", ns)
        published = dt.datetime.fromisoformat(e.findtext("a:published", "", ns))
        recent = (now - published).total_seconds() <= 24 * 3600
        if vid in shared:
            continue
        # safety net: a matching video from the last 24 h that was never sent (e.g. a failed send) is retried
        if vid in seen and not recent:
            continue
        if vid not in seen:
            seen.append(vid)
        # title first; the description intro only when the title names no level
        if match(title, desc):
            is_motiv = False
        elif motiv and motiv.search(title) and not (excl and excl.search(title)):
            is_motiv = True
        else:
            print("YouTube skip:", title)
            continue
        # first run: only share a video from the last 7 days, never the old backlog
        if first_run and (now - published).days > 7:
            continue
        new.append((published, vid, title, is_motiv))
    # also look at the channel pages, so new videos and Shorts are found before the feed shows them
    try:
        page_ids = channel_page_videos(cfg)
    except Exception as e:
        print("YouTube page check failed:", e)
        page_ids = []
    if page_ids and not state.get("yt_page_seeded"):
        for vid in page_ids:
            if vid not in seen:
                seen.append(vid)
        state["yt_page_seeded"] = True
        print("YouTube pages seeded:", len(page_ids))
        page_ids = []
    for vid in page_ids:
        if vid in seen:
            continue
        try:
            title = video_title(vid)
        except Exception as e:
            print("YouTube title failed:", vid, e)
            continue
        seen.append(vid)
        if match(title):
            is_motiv = False
        elif motiv and motiv.search(title) and not (excl and excl.search(title)):
            is_motiv = True
        else:
            print("YouTube skip:", title)
            continue
        new.append((now, vid, title, is_motiv))
    state["yt_seen"] = seen[-300:]
    new.sort()
    if first_run:
        new = new[-1:]
    for _, vid, title, is_motiv in new:
        url = f"https://www.youtube.com/watch?v={vid}"
        head = ("🔥 <b>New video from CA Ram Harsha YouTube Channel!</b>" if is_motiv
                else "🎥 <b>New CA Inter video from CA Ram Harsha YouTube Channel!</b>")
        text = (
            f"{head}\n\n"
            f"{html.escape(title)}\n\n"
            f"▶️ Watch now: {url}\n"
            "👍 Like, share with your friends & subscribe for more!"
        )
        if vid in shared:
            continue
        try:
            send_video(vid, text, where="updates")
        except Exception as e:
            print("YouTube send failed (will retry next run):", vid, e)
            continue
        shared.append(vid)
    state["yt_shared"] = shared[-300:]
    # Sir's community posts (Posts tab) about CA Inter / GST
    def _send_post(caption, photo):
        thread = (cfg.get("topics", {}).get(CHAT_ID, {}) or {}).get("updates") or TOPIC_ID or None
        yt.tg_post(TOKEN, CHAT_ID, thread, caption, photo)
    yt.check_posts(state, fetch, cfg["youtube_channel_url"], lambda t: "ca" in yt.groups_for(t),
                   _send_post, "📢 <b>New post from CA Ram Harsha YouTube Channel!</b>")


STUDY_EMOJI = {"1-Minute Revision": "⏱️", "Formula Card": "🧮", "Memory Trick": "🧠",
               "Difference Between": "⚖️", "Common Mistake": "⚠️"}


def post_study(state):
    """4 PM: study content linked to the day's MCQs, in BOTH group topics (study.json, keyed by date)."""
    if state.get("study_last_date") == today():
        print("Study content already posted today")
        return
    posts = (load(os.path.join(HERE, "study.json"), {}) or {}).get(today())
    if not posts:
        print("No study content for today")
        return
    for g in ("g1", "g2"):
        p = posts.get(g)
        if not p:
            continue
        emo = STUDY_EMOJI.get(p.get("format"), "📘")
        text = (f"{emo} <b>{html.escape(p['format'])} – {html.escape(p['subject'])}</b>\n\n"
                f"<b>{html.escape(p['title'])}</b>\n{html.escape(p['body'])}")
        if p.get("link"):
            text += f"\n\n🔗 <i>{html.escape(p['link'])}</i>"
        try:
            send(text, where=g)
        except Exception as e:
            print(f"{g}: could not send study post: {e}")
    state["study_last_date"] = today()


def main():
    mode = (sys.argv[1] if len(sys.argv) > 1 else "check").lower()
    state = load(STATE_FILE, {})
    cfg = load(CFG_FILE, {})
    if mode == "youtube":
        try:
            check_youtube(state, cfg)
        finally:
            save_state(state)
        return
    if mode == "broadcast":
        try:
            post_broadcast(state)
        finally:
            save_state(state)
        return
    if mode == "broadcastpreview":
        tg_send("-1004340727881", load(os.path.join(HERE, "broadcast.json"), {}).get("text", ""), preview=False)
        return
    if mode == "promopreview":
        # show the approved promos exactly as students get them, in the MCQ'S poll group (admin preview)
        for p in load(os.path.join(HERE, "promos_v2.json"), {}).get("promos", []):
            tg_send("-1004340727881", p["ca"], preview=False)
        return
    if mode == "reviewpreview":
        tg_send("-1004340727881", load(os.path.join(HERE, "review.json"), {}).get("text", ""), preview=False)
        return
    if mode == "review":
        try:
            post_review(state)
        finally:
            save_state(state)
        return
    if mode == "notice":
        post_notice()
        return
    if mode == "announce":
        post_announce()
        return
    try:
        if mode in ("fact", "all"):
            post_fact(state)
        if mode in ("promo", "all"):
            post_promo(state)
        if mode in ("study", "all"):
            post_study(state)
        if mode in ("check", "fact", "study", "all"):
            check_icai(state, cfg)
            check_youtube(state, cfg)
    finally:
        save_state(state)


if __name__ == "__main__":
    main()
