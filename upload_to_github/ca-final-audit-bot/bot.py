#!/usr/bin/env python3
"""CA Final Audit Daily MCQ bot (SHRESHTA's FRATERNITY! – topic "CA Final Audit MCQs").
Same code as dt-audit-channel-bot/bot.py plus "auto_format": plain-text plan items (Google Sheet or
plan.json) are turned into the spaced HTML layout at send time.

plan.json  : list of days. Each day = {"day", "date" (YYYY-MM-DD), "morning": [messages], "evening": "answers text"}
             morning message = {"type": "text", "text": ...}  or
                               {"type": "quiz", "question", "options"[4], "correct" (0-3), "explanation"}
state.json : progress per date, so a re-run continues where it stopped and never posts twice.

Modes:
  post     – post today's questions (10:30 AM IST)
  answers  – close today's polls and post the answers (5:30 PM IST)
  preview  – print today's (or DATE=YYYY-MM-DD) posts without sending
  test     – send a day's posts to TEST_CHAT only (DATE=YYYY-MM-DD optional); saves nothing
"""
import csv, html, io, json, os, re, sys, time, urllib.request, urllib.error
from datetime import datetime, timedelta, timezone

HERE = os.path.dirname(os.path.abspath(__file__))
PLAN, STATE, CONFIG = (os.path.join(HERE, f) for f in ("plan.json", "state.json", "config.json"))
IST = timezone(timedelta(hours=5, minutes=30))


def load(path, default=None):
    if not os.path.exists(path):
        return default
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def save(path, data):
    with open(path, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
        f.write("\n")


def api(method, **params):
    token = os.environ.get("BOT_TOKEN", "").strip()
    if not token:
        sys.exit("BOT_TOKEN is not set.")
    body = json.dumps({k: v for k, v in params.items() if v is not None}).encode()
    req = urllib.request.Request(f"https://api.telegram.org/bot{token}/{method}", data=body,
                                 headers={"Content-Type": "application/json"})
    res = {}
    for attempt in range(6):
        try:
            with urllib.request.urlopen(req, timeout=30) as r:
                res = json.load(r)
        except urllib.error.HTTPError as err:
            res = json.load(err)
        except (urllib.error.URLError, TimeoutError) as err:
            res = {"ok": False, "description": str(err), "parameters": {"retry_after": 5}}
        wait = (res.get("parameters") or {}).get("retry_after")
        if res.get("ok") or not wait or attempt == 5:
            break
        print(f"Telegram {method}: retry in {wait}s")
        time.sleep(min(int(wait) + 1, 60))
    if not res.get("ok"):
        raise RuntimeError(f"Telegram {method} failed: {res.get('description')}")
    return res["result"]


def today():
    return os.environ.get("DATE", "").strip() or datetime.now(IST).strftime("%Y-%m-%d")


def target(cfg):
    test = os.environ.get("TEST_CHAT", "").strip()
    if test:
        return {"chat_id": int(test), "message_thread_id": None}
    return {"chat_id": int(cfg["chat_id"]), "message_thread_id": cfg.get("thread_id")}


def fix_text(t):
    """Repair emojis garbled by Google's CSV import (4-byte UTF-8 read as Latin-1, e.g. 'ð\x9f\x9f¦' -> '🟦')."""
    def rep(m):
        try:
            return m.group(0).encode("latin-1").decode("utf-8")
        except (UnicodeEncodeError, UnicodeDecodeError):
            return m.group(0)
    return re.sub(r"[\xf0-\xf4][\x80-\xbf]{3}", rep, t or "")


def sheet_plan(url):
    """Read the plan from a Google Sheet published as CSV (one row per message).
    Columns: date, day, part (morning/evening), seq, type (text/quiz), text, A, B, C, D, correct (A-D), explanation"""
    with urllib.request.urlopen(url, timeout=60) as r:
        rows = list(csv.DictReader(io.StringIO(r.read().decode("utf-8-sig"))))
    rows = [{k: fix_text(v) for k, v in row.items()} for row in rows]
    days = {}
    for row in rows:
        date = (row.get("date") or "").strip()
        if not date:
            continue
        if not (len(date) == 10 and date[4] == "-" and date[7] == "-"):
            # the sheet may show dates in another format: rebuild from the day number (Day 1 = 13 Nov 2026)
            date = (datetime(2026, 11, 13) + timedelta(days=int(float(row["day"])) - 1)).strftime("%Y-%m-%d")
        d = days.setdefault(date, {"day": int(float(row.get("day") or 0)), "date": date, "morning": [], "evening": "", "_m": []})
        if (row.get("part") or "").strip().lower() == "evening":
            d["evening"] = row["text"]
            continue
        seq = float(row.get("seq") or 0)
        if (row.get("type") or "").strip().lower() == "quiz":
            m = {"type": "quiz", "question": row["text"], "options": [row[k] for k in "ABCD"],
                 "correct": "ABCD".index(row["correct"].strip().upper()), "explanation": row.get("explanation", "")}
        else:
            m = {"type": "text", "text": row["text"]}
        d["_m"].append((seq, m))
    out = []
    for d in days.values():
        d["morning"] = [m for _, m in sorted(d.pop("_m"), key=lambda x: x[0])]
        out.append(d)
    return sorted(out, key=lambda d: d["date"])


def folder_sheet_urls(folder_id):
    """All Google Sheets inside the public Drive folder (new weekly batches are added there)."""
    req = urllib.request.Request(f"https://drive.google.com/embeddedfolderview?id={folder_id}",
                                 headers={"User-Agent": "Mozilla/5.0"})
    with urllib.request.urlopen(req, timeout=60) as r:
        page = r.read().decode("utf-8", "ignore")
    ids = list(dict.fromkeys(re.findall(r"docs\.google\.com/spreadsheets/d/([A-Za-z0-9_-]{20,})", page)))
    return [f"https://docs.google.com/spreadsheets/d/{i}/export?format=csv" for i in ids]


def get_plan(cfg):
    """Google Sheets (Drive folder and/or one sheet) are the master copy; plan.json in the repo is the fallback."""
    cfg = cfg or {}
    local = load(PLAN, []) or []
    urls = []
    if cfg.get("plan_folder_id"):
        try:
            urls += folder_sheet_urls(cfg["plan_folder_id"])
        except Exception as err:
            print(f"Could not list the Drive folder ({err}).")
    if cfg.get("plan_sheet_csv") and cfg["plan_sheet_csv"] not in urls:
        urls.append(cfg["plan_sheet_csv"])
    sheets = {}
    for url in urls:
        try:
            for d in sheet_plan(url):
                sheets[d["date"]] = d
        except Exception as err:
            print(f"Could not read sheet {url} ({err}).")
    if not sheets:
        print("Plan: repo plan.json (no Google Sheet could be read).")
        return local
    print(f"Plan: {len(sheets)} days from {len(urls)} Google Sheet(s) (+ repo plan.json as fallback).")
    os.environ["PLAN_SOURCE"] = f"Google Sheet ({len(sheets)} days, {len(urls)} sheet(s))"
    return sorted(list(sheets.values()) + [d for d in local if d["date"] not in sheets], key=lambda d: d["date"])


def day_for(plan, date):
    return next((d for d in plan if d["date"] == date), None)


_MONTHS = "January|February|March|April|May|June|July|August|September|October|November|December"
_KEY = re.compile(r"(₹\s?[\d,]+(?:\.\d+)?(?:\s?(?:lakh|crore|cr))?"
                  r"|\b\d{1,2}(?:st|nd|rd|th)? (?:" + _MONTHS + r")(?: \d{4})?"
                  r"|\b(?:" + _MONTHS + r") \d{4}"
                  r"|\bFY \d{4}-\d{2}"
                  r"|\b\d+(?:\.\d+)?\s?%"
                  r"|\b\d+ (?:days|months|years)\b"
                  r"|\b(?:NOT|unlisted|listed)\b)")


def style_v2(cfg):
    """New style: always with STYLE_V2=1 (previews) or config "style_v2": true; or from config "style_v2_from" (YYYY-MM-DD)."""
    if os.environ.get("STYLE_V2", "").strip() == "1" or cfg.get("style_v2"):
        return True
    frm = str(cfg.get("style_v2_from") or "")
    return bool(frm) and today() >= frm


def _bold_keys(x):
    """Bold amounts, dates, %, periods and key words in text that is outside existing tags."""
    parts = re.split(r"(<[^>]+>)", x)
    depth = 0
    for k, p in enumerate(parts):
        if p.startswith("<"):
            depth += -1 if p.startswith("</") else 1
        elif depth == 0:
            parts[k] = _KEY.sub(r"<b>\1</b>", p)
    return "".join(parts)


def style_case(text):
    """Case message -> quote box, all text bold, key facts underlined."""
    head = "📝 <b>Case Scenario</b>"
    if not text.startswith(head) or "<blockquote" in text:
        return text
    body = text[len(head):].strip()
    tail = ""
    k = body.rfind("\n\n👇")
    if k != -1:
        body, tail = body[:k], body[k:]
    body = body.replace("<b>", "").replace("</b>", "")
    body = _KEY.sub(r"<u>\1</u>", body)
    return head + "\n<blockquote><b>" + body + "</b></blockquote>" + tail


def style_answers(text):
    """Answers -> explanation in a tap-to-expand quote box."""
    if "<blockquote" in text:
        return text
    out = []
    for blk in text.split("━━━━━━━━━━━━━━"):
        m = re.match(r"^(\s*)<b>(Q\d+)  ➜  Answer \(([A-D])\)</b>\n✔️ <b>(.*?)</b>\n\n(.*?)(\n\n📖 <i>.*?</i>)?(\s*)$", blk, re.S)
        if not m:
            out.append(blk)
            continue
        lead, q, letter, opt, expl, ref, trail = m.groups()
        out.append(f"{lead}<b>{q}  ➜  Answer ({letter})</b>\n"
                   f"✔️ <b>{opt}</b>\n\n"
                   f"<blockquote expandable>{re.sub(r'\n\s*\n', '\n', expl)}</blockquote>"
                   + (("\n" + ref.strip()) if ref else "") + trail)
    return "━━━━━━━━━━━━━━".join(out)


SEP_LINE = "━━━━━━━━━━━━━━"
_TIME = re.compile(r"(\d{1,2}:\d{2} [AP]M)")


def _e(x):
    return html.escape(x, quote=False)


def fmt_text(t):
    """Plain text item -> spaced HTML: bold title/chapter lines, bold (a)/(i) labels, a blank line between lines."""
    if "<b>" in t or "<i>" in t:
        return t
    lines = [l.strip() for l in t.split("\n") if l.strip()]
    out = []
    for k, l in enumerate(lines):
        if k == 0 and l[:1] in ("🟦", "🟩", "✅"):
            x = l[:1] + " <b>" + _e(l[1:].strip()) + "</b>"
        elif l.startswith("📚"):
            x = "📚 <b>" + _e(l[1:].strip()) + "</b>"
        elif l.startswith("📝"):
            x = "📝 <b>" + _e(l[1:].strip()) + "</b>"
        else:
            m = re.match(r"^\(([a-z]|i{1,3}|iv|v|vi{0,3}|ix|x)\)\s*(.*)", l)
            x = f"<b>({m.group(1)})</b>  {_e(m.group(2))}" if m else _e(l)
        out.append(_TIME.sub(r"<b>\1</b>", x))
    return "\n\n".join(out)


def fmt_evening(t):
    """Plain answers text -> spaced HTML with a separator and 'Q1 ➜ Answer (B)' block per question."""
    if "<b>" in t or "<i>" in t:
        return t
    blocks = [b for b in t.split("\n\n") if b.strip()]
    if not blocks:
        return t
    parts = [fmt_text(blocks[0])]
    for b in blocks[1:]:
        ls = [l.strip() for l in b.split("\n") if l.strip()]
        m = re.match(r"^Q(\d+)\s*[–-]\s*\(([A-D])\)\s*(.*)$", ls[0])
        if not m:
            parts.append(fmt_text(b))
            continue
        s = f"<b>Q{m.group(1)}  ➜  Answer ({m.group(2)})</b>"
        if m.group(3):
            s += f"\n✔️ <b>{_e(m.group(3))}</b>"
        for l in ls[1:]:
            if l.startswith("📖"):
                ref = l[1:].strip()
                s += "\n\n📖 <i>" + "</i>\n🔎 <i>".join(_e(x.strip()) for x in ref.split(" | ")) + "</i>"
            else:
                s += "\n\n" + _e(l)
        parts.append(SEP_LINE + "\n\n" + s)
    return "\n\n".join(parts)


def box_item(text):
    """Numbered case text ('2️⃣ ...') -> number + bold quote box with key facts underlined."""
    if "<blockquote" in text or text[:1] in ("🟦", "🟩", "✅"):
        return text
    num, rest = "", text
    m = re.match(r"^(\d\ufe0f?\u20e3)\s*", text)
    if m:
        num, rest = m.group(1) + " ", text[m.end():]
    rest = rest.replace("<b>", "").replace("</b>", "")
    return num + "<blockquote><b>" + _KEY.sub(r"<u>\1</u>", rest) + "</b></blockquote>"


def send_item(t, m, cfg):
    if m["type"] == "text":
        text = m["text"].replace("answers at 8:30 PM", "answers at " + cfg.get("answer_time_label", "5:30 PM"))
        if cfg.get("auto_format"):
            text = fmt_text(text)
        if cfg.get("html") and style_v2(cfg):
            text = style_case(text)
            if cfg.get("auto_format"):
                text = box_item(text)
        return api("sendMessage", **t, text=text, disable_web_page_preview=True,
                   parse_mode="HTML" if cfg.get("html") else None)["message_id"]
    return api("sendPoll", **t, question=m["question"], options=[{"text": o} for o in m["options"]],
               is_anonymous=cfg.get("anonymous_polls", True), type="quiz",
               correct_option_id=m["correct"], explanation=(m.get("explanation") or "")[:200] or None)["message_id"]


def _vis(x):
    return len(re.sub(r"<[^>]+>", "", x))


def split(text, limit=4000):
    if _vis(text) <= limit:
        return [text]
    parts, cur = [], ""
    for block in text.split("\n\n"):
        if cur and _vis(cur) + _vis(block) + 2 > limit:
            parts.append(cur)
            cur = block
        else:
            cur = f"{cur}\n\n{block}" if cur else block
    parts.append(cur)
    return parts


def do_post():
    cfg = load(CONFIG); plan = get_plan(cfg)
    state = load(STATE, {"days": {}})
    date = today()
    if date < cfg.get("start_date", "0000"):
        print(f"{date}: before start_date {cfg['start_date']} (Telegram schedule covers it). Nothing posted.")
        return
    day = day_for(plan, date)
    if not day:
        print(f"{date}: no CA Final day in plan.json. Nothing posted.")
        return
    st = state["days"].setdefault(date, {"day": day["day"], "sent": 0, "polls": []})
    t = target(cfg)
    if st["sent"] >= len(day["morning"]):
        print(f"{date}: Day {day['day']} already posted.")
        return
    for i in range(st["sent"], len(day["morning"])):
        m = day["morning"][i]
        mid = send_item(t, m, cfg)
        if i == 0:
            st["head"] = mid
        if m["type"] == "quiz":
            st["polls"].append({"id": mid, "correct": m["correct"]})
        st["sent"] = i + 1
        save(STATE, state)  # progress after every message: a re-run resumes here, no duplicates
        time.sleep(1)
    print(f"{date}: posted Day {day['day']} ({len(day['morning'])} messages).")


def exam_trap(day, results):
    """results: list of (n, pct or None, total votes, poll dict, correct index). Pick the most-missed question.
    Returns HTML."""
    esc = lambda x: html.escape(x, quote=False)
    traps = day.get("traps") or []
    voted = [r for r in results if r[1] is not None]
    if voted:
        n, pct, tot, poll, correct = min(voted, key=lambda r: (r[1], r[0]))
        if n - 1 >= len(traps):
            return ""
        opts = poll.get("options", [])
        wrong = [(o.get("voter_count", 0), k) for k, o in enumerate(opts) if k != correct]
        line = f"⚠️ <b>Exam Trap – Q{n}</b> (only {round(pct)}% got it right)"
        if wrong and max(wrong)[0] > 0:
            k = max(wrong)[1]
            line += (f"\nMost picked <b>({'ABCD'[k]})</b> \u201c{esc(opts[k].get('text', ''))}\u201d"
                     f" – but the answer is <b>({'ABCD'[correct]})</b>.")
        return line + "\n\n" + esc(traps[n - 1])
    if traps:
        k = int(day.get("trap_default", 0))
        return f"⚠️ <b>Exam Trap – Q{k + 1}</b>\n\n" + esc(traps[k])
    return ""


def build_answers(cfg, day, stats, results):
    is_html = bool(cfg.get("html"))
    esc = (lambda x: html.escape(x, quote=False)) if is_html else (lambda x: x)
    line = "\n\n━━━━━━━━━━━━━━\n\n" if is_html else "\n\n"
    text = fmt_evening(day["evening"]) if cfg.get("auto_format") else day["evening"]
    if is_html and style_v2(cfg):
        text = style_answers(text)
    if stats:
        if is_html:
            text += line + "📊 <b>" + esc(cfg.get("results_label", "How the group did")) + "</b>\n" + "\n".join(stats)
        else:
            text += "\n\n📊 " + cfg.get("results_label", "How the group did") + ": " + " · ".join(stats)
    trap = exam_trap(day, results)
    if trap and not is_html:
        trap = re.sub(r"</?b>", "", html.unescape(trap))
    if trap:
        text += line + trap
    if day.get("remember"):
        rem = esc(day["remember"])
        text += (line + "🧠 <b>Remember this</b>\n• " + rem.replace(" | ", "\n• ")) if is_html else "\n\n🧠 Remember this: " + rem
    text += line + "🔥 Next set tomorrow at " + esc(cfg.get("next_post_label", "10:30 AM")) + ". Keep practising!"
    return text, is_html


def do_answers():
    cfg = load(CONFIG); plan = get_plan(cfg)
    state = load(STATE, {"days": {}})
    date = today()
    day = day_for(plan, date)
    st = state["days"].get(date)
    if not day or not st:
        print(f"{date}: nothing was posted by the bot today. No answers to post.")
        return
    if st.get("answered"):
        print(f"{date}: answers already posted.")
        return
    t = target(cfg)
    stats, results = [], []
    for n, p in enumerate(st["polls"], 1):
        try:
            poll = api("stopPoll", chat_id=t["chat_id"], message_id=p["id"])
            tot = poll.get("total_voter_count", 0)
            ok = poll["options"][p["correct"]]["voter_count"]
            stats.append(f"Q{n}: {round(100 * ok / tot)}% correct ({tot} votes)" if tot else f"Q{n}: no votes")
            results.append((n, (100 * ok / tot) if tot else None, tot, poll, p["correct"]))
        except RuntimeError as err:
            print(f"Could not close poll {p['id']}: {err}")
    text, is_html = build_answers(cfg, day, stats, results)
    for part in split(text):
        api("sendMessage", **t, text=part, disable_web_page_preview=True, parse_mode="HTML" if is_html else None,
            reply_parameters={"message_id": st.get("head"), "allow_sending_without_reply": True} if st.get("head") else None)
    st["answered"] = True
    save(STATE, state)
    print(f"{date}: posted answers for Day {day['day']}.")
    fq = cfg.get("feedback_question")
    if fq and not st.get("feedback"):
        try:
            mid = api("sendPoll", **t, question=fq.format(subject=day.get("subject", "")),
                      options=[{"text": o} for o in cfg.get("feedback_options", ["😊 Easy", "🤔 Medium", "😰 Tough"])],
                      is_anonymous=True, type="regular")["message_id"]
            st["feedback"] = mid
            save(STATE, state)
        except RuntimeError as err:
            print(f"Could not send the feedback poll: {err}")


def do_preview():
    plan = get_plan(load(CONFIG))
    day = day_for(plan, today())
    if not day:
        print("No day for", today())
        return
    for m in day["morning"]:
        if m["type"] == "text":
            print(m["text"], "\n")
        else:
            print("[POLL]", m["question"])
            for k, o in enumerate(m["options"]):
                print(f"   {'ABCD'[k]}. {o}{'  <-- correct' if k == m['correct'] else ''}")
            print("   💡", m.get("explanation", ""), "\n")
    print("--- 4:00 PM ---\n" + day["evening"])
    if day.get("remember"):
        print("🧠 Remember this: " + day["remember"])
    for k, tr in enumerate(day.get("traps") or [], 1):
        print(f"[trap Q{k}] {tr}")


def do_test():
    if not os.environ.get("TEST_CHAT", "").strip():
        sys.exit("TEST_CHAT is not set.")
    cfg = load(CONFIG); plan = get_plan(cfg)
    date = today()
    day = day_for(plan, date) or next((d for d in plan if d["date"] >= date), None)
    if not day:
        sys.exit("No day found.")
    t = target(cfg)
    for m in day["morning"]:
        send_item(t, m, cfg)
        time.sleep(1)
    text, is_html = build_answers(cfg, day, [], [])
    for part in split(text):
        api("sendMessage", **t, text=part, disable_web_page_preview=True, parse_mode="HTML" if is_html else None)
        time.sleep(1)
    fq = cfg.get("feedback_question")
    if fq:
        api("sendPoll", **t, question=fq.format(subject=day.get("subject", "")),
            options=[{"text": o} for o in cfg.get("feedback_options", ["😊 Easy", "🤔 Medium", "😰 Tough"])],
            is_anonymous=True, type="regular")
    api("sendMessage", **t, text=f"🧪 Test OK – Day {day['day']} ({day['date']}). Plan source: {os.environ.get('PLAN_SOURCE', 'repo plan.json')}")
    print(f"Test: sent Day {day['day']} ({day['date']}) to the test group.")


def do_announce():
    """Post the messages in announce.json (in order) from the bot and pin each one. Runs once (state 'announced')."""
    cfg = load(CONFIG)
    state = load(STATE, {"days": {}})
    items = load(os.path.join(HERE, "announce.json"), [])
    done = state.setdefault("announced", [])
    t = target(cfg)
    for i, text in enumerate(items):
        if i < len(done):
            continue
        mid = api("sendMessage", **t, text=text, disable_web_page_preview=True)["message_id"]
        time.sleep(1)
        try:
            api("pinChatMessage", chat_id=t["chat_id"], message_id=mid, disable_notification=False)
        except RuntimeError as err:
            print(f"Could not pin message {mid}: {err}")
        done.append(mid)
        save(STATE, state)
        time.sleep(1)
    print(f"Announcements posted: {len(done)} of {len(items)}.")


if __name__ == "__main__":
    mode = sys.argv[1] if len(sys.argv) > 1 else "preview"
    {"post": do_post, "answers": do_answers, "preview": do_preview, "test": do_test, "announce": do_announce}[mode]()
