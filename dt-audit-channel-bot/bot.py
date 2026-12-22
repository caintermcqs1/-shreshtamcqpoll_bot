#!/usr/bin/env python3
"""CA Final DT & Audit Daily MCQ bot – channel "DT and Audit_by Ram Harsha_Final" (t.me/DTandAudit).
Copy of the CA Final Audit (FRATERNITY) bot; plan comes only from plan.json in this folder.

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
    if os.environ.get("STYLE_V2", "").strip() in ("1", "2") or cfg.get("style_v2"):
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


def style_v3(cfg):
    """Banner image + bold poll questions with a tag line: STYLE_V2=2 (previews), config "style_v3": true,
    or from config "style_v3_from" (YYYY-MM-DD)."""
    if os.environ.get("STYLE_V2", "").strip() == "2" or cfg.get("style_v3"):
        return True
    frm = str(cfg.get("style_v3_from") or "")
    return bool(frm) and today() >= frm


_UB = {**{chr(65 + i): chr(0x1D5D4 + i) for i in range(26)},
       **{chr(97 + i): chr(0x1D5EE + i) for i in range(26)},
       **{chr(48 + i): chr(0x1D7EC + i) for i in range(10)}}


def ubold(x):
    """Bold-looking text for places Telegram can't format (poll questions)."""
    return "".join(_UB.get(c, c) for c in x)


def _u16(x):
    return len(x.encode("utf-16-le")) // 2


def style_poll_q(q, total):
    """'Q1. Item (b): ...' -> '🎯 Q1 of 5 · Case (b)' tag line + bold question stem (kept within 300)."""
    m = re.match(r"^Q(\d+)\.\s*(?:Item \(([a-z])\):\s*)?(.*)$", q, re.S)
    if not m:
        return q
    n, item, body = m.groups()
    tag = ubold(f"Q{n} of {total}" + (f" · Case ({item})" if item else ""))
    tag = "🎯 " + tag
    stem, sep, rest = body.partition("\n\n")
    for cand in (tag + "\n\n" + ubold(stem) + sep + rest, tag + "\n\n" + body):
        if _u16(cand) <= 300:
            return cand
    return q


def send_photo_file(t, path, caption=None):
    """sendPhoto with a local file (multipart upload)."""
    token = os.environ.get("BOT_TOKEN", "").strip()
    if not token:
        sys.exit("BOT_TOKEN is not set.")
    bnd = "----mcqbot" + str(int(time.time() * 1000))
    parts = []
    for k, v in {**t, "caption": caption, "parse_mode": "HTML" if caption else None}.items():
        if v is None:
            continue
        parts.append(f'--{bnd}\r\nContent-Disposition: form-data; name="{k}"\r\n\r\n{v}\r\n'.encode())
    with open(path, "rb") as f:
        data = f.read()
    parts.append(f'--{bnd}\r\nContent-Disposition: form-data; name="photo"; filename="banner.png"\r\n'
                 f'Content-Type: image/png\r\n\r\n'.encode() + data + b"\r\n")
    parts.append(f"--{bnd}--\r\n".encode())
    req = urllib.request.Request(f"https://api.telegram.org/bot{token}/sendPhoto", data=b"".join(parts),
                                 headers={"Content-Type": f"multipart/form-data; boundary={bnd}"})
    for attempt in range(3):
        try:
            with urllib.request.urlopen(req, timeout=60) as r:
                res = json.load(r)
        except urllib.error.HTTPError as err:
            res = json.load(err)
        except (urllib.error.URLError, TimeoutError) as err:
            res = {"ok": False, "description": str(err)}
        if res.get("ok"):
            return res["result"]["message_id"]
        time.sleep(5)
    raise RuntimeError(f"Telegram sendPhoto failed: {res.get('description')}")


def send_banner(t, cfg, day, caption=None):
    """Day banner made with banner.py (Pillow). Skipped quietly if Pillow is missing or anything fails."""
    try:
        import banner
        path = banner.make(day, os.path.join(HERE, f"banner-day-{int(day['day']):02d}.png"),
                           answer_label=cfg.get("answer_time_label", "4:00 PM").replace(":00", "") + " Answers",
                           question_label=cfg.get("next_post_label", "10:00 AM").replace(":00", "") + " Questions")
        return send_photo_file(t, path, caption)
    except Exception as ex:
        print("banner skipped:", ex)
        return None


def send_item(t, m, cfg, total=5):
    if m["type"] == "text":
        text = m["text"].replace("answers at 8:30 PM", "answers at " + cfg.get("answer_time_label", "5:30 PM"))
        if cfg.get("html") and style_v2(cfg):
            text = style_case(text)
        return api("sendMessage", **t, text=text, disable_web_page_preview=True,
                   parse_mode="HTML" if cfg.get("html") else None)["message_id"]
    q = style_poll_q(m["question"], total) if style_v3(cfg) else m["question"]
    return api("sendPoll", **t, question=q, options=[{"text": o} for o in m["options"]],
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
        print(f"{date}: no DT/Audit day in plan.json. Nothing posted.")
        return
    st = state["days"].setdefault(date, {"day": day["day"], "sent": 0, "polls": []})
    t = target(cfg)
    if st["sent"] >= len(day["morning"]):
        print(f"{date}: Day {day['day']} already posted.")
        try:
            feedback_report(cfg, plan, state)
        except Exception as err:
            print("Feedback report failed:", err)
        return
    total = sum(1 for x in day["morning"] if x["type"] == "quiz")
    if st["sent"] == 0 and "banner" not in st and style_v3(cfg):
        # the header text goes as the banner's caption (one post instead of image + repeated text)
        m0 = day["morning"][0]
        cap = m0["text"] if m0["type"] == "text" and len(re.sub(r"<[^>]+>", "", m0["text"])) <= 1000 else None
        st["banner"] = send_banner(t, cfg, day, caption=cap)
        if st["banner"] and cap:
            st["head"] = st["banner"]
            st["sent"] = 1
        save(STATE, state)
        time.sleep(1)
    for i in range(st["sent"], len(day["morning"])):
        m = day["morning"][i]
        mid = send_item(t, m, cfg, total)
        if i == 0:
            st["head"] = mid
        if m["type"] == "quiz":
            st["polls"].append({"id": mid, "correct": m["correct"]})
        st["sent"] = i + 1
        save(STATE, state)  # progress after every message: a re-run resumes here, no duplicates
        time.sleep(1)
    print(f"{date}: posted Day {day['day']} ({len(day['morning'])} messages).")
    try:
        feedback_report(cfg, plan, state)
    except Exception as err:  # the report must never break posting
        print("Feedback report failed:", err)


REPORT_CHAT = "-1004340727881"  # MCQ'S AND TELEGRAM POSTING REPORTS (admins)


def feedback_report(cfg, plan=None, state=None):
    """Close each past day's Easy/Medium/Tough poll and send the result (plus that day's MCQ accuracy)
    to the reports group. Runs after the 10 AM post, so students get ~18 h to vote (user, 22 Dec)."""
    cfg = cfg or load(CONFIG)
    plan = plan if plan is not None else get_plan(cfg)
    state = state if state is not None else load(STATE, {"days": {}})
    t = target(cfg)
    labels = cfg.get("feedback_options", ["😊 Easy", "🤔 Medium", "😰 Tough"])
    blocks, short, allc = [], [], []
    for date in sorted(state.get("days", {})):
        st = state["days"][date]
        if date >= today() or not st.get("feedback") or st.get("fb_reported"):
            continue
        try:
            poll = api("stopPoll", chat_id=t["chat_id"], message_id=st["feedback"])
            counts = [o.get("voter_count", 0) for o in poll.get("options", [])]
        except RuntimeError as err:
            print(f"{date}: could not close the feedback poll: {err}")
            continue
        st["fb"] = counts
        tot = sum(counts)
        day = day_for(plan, date) or {}
        m = re.search(r"📚 <b>(.*?)</b>", (day.get("morning") or [{}])[0].get("text", ""))
        topic = html.unescape(re.sub(r"<[^>]+>", "", m.group(1))) if m else ""
        d = datetime.fromisoformat(date)
        lvl = " · 🔥 TOUGH" if "Level: TOUGH" in (day.get("morning") or [{}])[0].get("text", "") else (
            " · 💀 SUPER TOUGH" if "SUPER TOUGH" in (day.get("morning") or [{}])[0].get("text", "") else "")
        top, avg = 0, None
        lines = [f"<b>Day {st.get('day')} · {d.strftime('%a %d %b')}{lvl}</b>"]
        if topic:
            lines.append(html.escape(topic, quote=False))
        if tot:
            parts = [f"{labels[k] if k < len(labels) else k} {c} ({round(100 * c / tot)}%)" for k, c in enumerate(counts)]
            top = max(range(len(counts)), key=lambda k: counts[k])
            lines.append("Students said: " + " · ".join(parts) + f" – {tot} votes")
            lines.append("➡️ Mostly <b>" + html.escape(labels[top].split(" ", 1)[-1] if top < len(labels) else str(top)) + "</b>")
        else:
            lines.append("Students said: no votes")
        acc = [a for a in st.get("acc", []) if a[1] is not None]
        if acc:
            avg = round(sum(a[1] for a in acc) / len(acc))
            lines.append("MCQ accuracy: " + " · ".join(f"Q{a[0]} {a[1]}%" for a in acc) + f" (avg {avg}%)")
        blocks.append("\n".join(lines))
        allc.append(counts)
        sc = " ".join(f"{(labels[k] if k < len(labels) else '').split(' ')[0]}{c}" for k, c in enumerate(counts))
        short.append(f"Day {st.get('day')} · {d.strftime('%d %b')}{lvl}: {sc} ({tot})"
                     + (f" → <b>{html.escape(labels[top].split(' ', 1)[-1])}</b>" if tot else "")
                     + (f" · MCQ avg {avg}%" if acc else ""))
        st["fb_reported"] = True
    if not blocks:
        print("Feedback report: nothing new to report.")
        return
    if len(blocks) <= 3:
        text = "📊 <b>DT &amp; Audit channel – student feedback</b>\n\n" + "\n\n".join(blocks)
    else:  # catch-up of many days: one compact line each + overall total
        n = max(len(c) for c in allc)
        tot_c = [sum(c[k] for c in allc if k < len(c)) for k in range(n)]
        T = sum(tot_c) or 1
        text = ("📊 <b>DT &amp; Audit channel – student feedback</b> (😊 Easy · 🤔 Medium · 😰 Tough)\n\n"
                + "\n".join(short) + "\n\n<b>Overall:</b> "
                + " · ".join(f"{labels[k] if k < len(labels) else k} {c} ({round(100 * c / T)}%)" for k, c in enumerate(tot_c)))
    for part in split(text, 3900):
        api("sendMessage", chat_id=REPORT_CHAT, text=part, parse_mode="HTML", disable_web_page_preview=True)
    save(STATE, state)
    print(f"Feedback report sent for {len(blocks)} day(s).")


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
    text = day["evening"]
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
            st.setdefault("acc", []).append([n, round(100 * ok / tot) if tot else None, tot])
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
    total = sum(1 for x in day["morning"] if x["type"] == "quiz")
    items = day["morning"]
    if style_v3(cfg):
        m0 = items[0]
        cap = m0["text"] if m0["type"] == "text" and len(re.sub(r"<[^>]+>", "", m0["text"])) <= 1000 else None
        if send_banner(t, cfg, day, caption=cap) and cap:
            items = items[1:]
    for m in items:
        send_item(t, m, cfg, total)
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
    {"post": do_post, "answers": do_answers, "preview": do_preview, "test": do_test, "announce": do_announce,
     "fbreport": lambda: feedback_report(None)}[mode]()
