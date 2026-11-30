#!/usr/bin/env python3
"""CA Inter – Concept of the Day (9:00 AM IST, Mon–Sat, Group 1 + Group 2 topics).

concepts.json      : {"YYYY-MM-DD": {"g1": "<html>", "g2": "<html>"}}
concept_state.json : {"posted": ["YYYY-MM-DD:g1", ...]}  – guard so a re-run never posts twice

Usage: python concept.py [post|preview]   (env WAIT=1 waits until 9:00 AM IST; DATE=YYYY-MM-DD overrides today)
"""
import json, os, sys, time, urllib.request, urllib.error
from datetime import datetime, timedelta, timezone

HERE = os.path.dirname(os.path.abspath(__file__))
IST = timezone(timedelta(hours=5, minutes=30))
CONTENT, STATE, CONFIG = (os.path.join(HERE, f) for f in ("concepts.json", "concept_state.json", "config.json"))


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
    base = os.environ.get("TG_API", "https://api.telegram.org")
    req = urllib.request.Request(f"{base}/bot{token}/{method}", data=body,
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


# ---------------------------------------------------------------- exam reminder + motivation (added on top of each concept)
# ICAI announcement 13-CA (EXAM)/JANUARY/2027 dated 23 Sep 2026: Inter G1 2/4/6 Jan, G2 8/10/12 Jan 2027, 2–5 PM IST.
PAPERS = {
    "g1": [("2027-01-02", "Paper 1 – Advanced Accounting"), ("2027-01-04", "Paper 2 – Corporate and Other Laws"),
           ("2027-01-06", "Paper 3 – Taxation")],
    "g2": [("2027-01-08", "Paper 4 – Cost and Management Accounting"), ("2027-01-10", "Paper 5 – Auditing and Ethics"),
           ("2027-01-12", "Paper 6 – Financial Management and Strategic Management")],
}
MOTIVATION = [
    "One concept a day, every day – that is how ranks are built.",
    "You don't have to be perfect. You have to be consistent.",
    "Every concept you revise today is a mark you keep in January.",
    "Tired? Revise one concept anyway. Small wins add up.",
    "The exam rewards the student who revised, not the one who planned to.",
    "Your future CA title is earned in these quiet revision hours.",
    "Don't count the days left – make the days left count.",
    "Read it, write it, recall it. Three times and it stays.",
    "Pressure is a privilege – it means you are close.",
    "Close the phone, open the book. 30 focused minutes beat 3 distracted hours.",
    "Compare yourself only with who you were yesterday.",
    "Strong basics = calm exam hall.",
]


def exam_line(g, date):
    d = datetime.strptime(date, "%Y-%m-%d").date()
    for pd, name in PAPERS[g]:
        exam = datetime.strptime(pd, "%Y-%m-%d").date()
        n = (exam - d).days
        if n < 0:
            continue
        first = pd == PAPERS[g][0][0]
        when = exam.strftime("%a %d %b").replace(" 0", " ")
        if n == 0:
            return f"🔥 <b>EXAM TODAY – {name}</b> (2:00 PM). All the best! 🙌"
        head = f"⏳ <b>CA INTER JAN 2027 – {n} {'DAY' if n == 1 else 'DAYS'} TO GO!</b>"
        what = "Your first Group {} paper".format(1 if g == "g1" else 2) if first else "Next paper"
        return f"{head}\n📅 {what}: {name} – {when}, 2:00 PM"
    return None


def with_reminder(text, g, date):
    import re
    d = datetime.strptime(date, "%Y-%m-%d").date()
    mot = MOTIVATION[d.toordinal() % len(MOTIVATION)]
    body = re.sub(r"\n+🎯 <i>[^\n]*</i>\s*$", "", text.rstrip())
    top = exam_line(g, date)
    return (f"{top}\n\n" if top else "") + body + f"\n\n💪 <i>{mot}</i>"


def exam_today(g, date):
    return any(pd == date for pd, _ in PAPERS[g])


def build(day, g, date):
    """Text to post for group g, or None. Sunday: only on that group's exam day (e.g. Sun 10 Jan, G2 P5)."""
    sunday = datetime.strptime(date, "%Y-%m-%d").weekday() == 6
    if sunday and not exam_today(g, date):
        return None
    if day.get(g):
        return with_reminder(day[g], g, date)
    if exam_today(g, date):  # no concept written for this date – post the exam-day wish alone
        d = datetime.strptime(date, "%Y-%m-%d").date()
        return exam_line(g, date) + f"\n\n💪 <i>{MOTIVATION[d.toordinal() % len(MOTIVATION)]}</i>"
    return None


def main():
    mode = sys.argv[1] if len(sys.argv) > 1 else "post"
    now = datetime.now(IST)
    date = os.environ.get("DATE") or now.strftime("%Y-%m-%d")
    day = load(CONTENT, {}).get(date) or {}
    texts = {g: build(day, g, date) for g in ("g1", "g2")}
    if not any(texts.values()):
        print(f"{date}: nothing to post (no content, or Sunday without an exam).")
        return
    if mode == "preview":
        for g, t in texts.items():
            print(f"--- {g} ---\n{t}\n")
        return
    if os.environ.get("WAIT") == "1":
        target = now.replace(hour=9, minute=0, second=0, microsecond=0)
        wait = (target - datetime.now(IST)).total_seconds()
        if wait > 0:
            print(f"Waiting {int(wait)} s until 9:00 AM IST")
            time.sleep(wait)
    cfg = load(CONFIG)
    chat = cfg["chat_id"]
    topics = cfg["group_topics"][str(chat)]
    state = load(STATE, {"posted": []})
    for g, grp in (("g1", "Group 1"), ("g2", "Group 2")):
        key = f"{date}:{g}"
        if not texts[g]:
            print(f"{key}: nothing to post.")
            continue
        if key in state["posted"]:
            print(f"{key} already posted.")
            continue
        api("sendMessage", chat_id=chat, message_thread_id=topics[grp], text=texts[g],
            parse_mode="HTML", disable_web_page_preview=True)
        state["posted"].append(key)
        state["posted"] = state["posted"][-400:]
        save(STATE, state)
        print(f"Posted {key} to {grp}.")


if __name__ == "__main__":
    main()
