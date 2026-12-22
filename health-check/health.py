"""Health check: every 30 min, verify that each scheduled post of the day really went out.

If a post is missing 15 min after its time, re-run its workflow automatically (up to 3 tries)
and tell the admins in the MCQ test group. Also reports failed workflow runs and a daily summary.
Bot guards in each script prevent double posts, so a re-run is always safe.
"""
import datetime as dt
import html
import json
import os
import re
import urllib.request

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
HERE = os.path.dirname(os.path.abspath(__file__))
STATE = os.path.join(HERE, "health_state.json")
IST = dt.timezone(dt.timedelta(hours=5, minutes=30))
TOKEN = os.environ["BOT_TOKEN"]
GH_TOKEN = os.environ.get("GH_TOKEN", "")
REPO = os.environ.get("GITHUB_REPOSITORY", "caintermcqs1/-shreshtamcqpoll_bot")
ALERT_CHAT = os.environ.get("ALERT_CHAT", "-1004340727881")  # MCQ'S poll test group (admins only)
GRACE = dt.timedelta(minutes=6)  # user (1 Dec): 5–10 min late is the most allowed
MAX_TRIES = 3
# "send" from an admin in the MCQ'S poll group (via approvals.py): re-send everything that is due and missing now
FORCE = os.environ.get("FORCE") == "1"
REPLY_TO = os.environ.get("REPLY_TO") or None
if FORCE:
    GRACE = dt.timedelta(0)
    MAX_TRIES = 99

now = dt.datetime.now(IST)
today = now.date().isoformat()
weekday = now.weekday()  # Mon=0 … Sun=6
# User (17 Nov 2026): MCQ answers move from 8:30 PM to 5:30 PM for CA Inter, CMA Inter and CA Final (from 18 Nov).
ANS_DUE = (20, 30) if today <= "2026-11-17" else (17, 30)


def load(rel, default):
    try:
        with open(os.path.join(ROOT, rel), encoding="utf-8") as f:
            return json.load(f)
    except (FileNotFoundError, ValueError):
        return default


def tg(text, reply_to=None):
    body = {"chat_id": ALERT_CHAT, "text": text, "parse_mode": "HTML", "disable_web_page_preview": True}
    if reply_to:
        body["reply_parameters"] = {"message_id": int(reply_to), "allow_sending_without_reply": True}
    data = json.dumps(body).encode()
    req = urllib.request.Request(f"https://api.telegram.org/bot{TOKEN}/sendMessage", data=data,
                                 headers={"Content-Type": "application/json"})
    try:
        urllib.request.urlopen(req, timeout=30).read()
    except Exception as e:
        print("Alert failed:", e)


def gh(method, path, body=None):
    req = urllib.request.Request(f"https://api.github.com/repos/{REPO}{path}", method=method,
                                 data=json.dumps(body).encode() if body is not None else None,
                                 headers={"Authorization": f"Bearer {GH_TOKEN}",
                                          "Accept": "application/vnd.github+json"})
    with urllib.request.urlopen(req, timeout=30) as r:
        txt = r.read()
        return json.loads(txt) if txt else {}


def dispatch(wf, inputs=None):
    body = {"ref": "main"}
    if inputs:
        body["inputs"] = inputs
    try:
        gh("POST", f"/actions/workflows/{wf}/dispatches", body)
        return True
    except Exception as e:
        print("Dispatch failed:", wf, e)
        return False


# ---------------- what should have been posted today ----------------
ca = load("ca-inter-mcq-bot/state.json", {})
ca_plan = load("ca-inter-mcq-bot/plan.json", [])
ex = load("ca-inter-mcq-bot/extras_state.json", {})
study = load("ca-inter-mcq-bot/study.json", {})
promos = load("ca-inter-mcq-bot/promos.json", [])
promo_days_v2 = any(i.get("id") == "promos-v2-20nov" and i.get("status") == "approved"
                    for i in load("approvals/approvals.json", {}).get("items", []))
cma = load("cma-inter-mcq-bot/state.json", {})
cma_plan = load("cma-inter-mcq-bot/plan.json", [])
cd_content = load("cma-inter-mcq-bot/cma_daily_content.json", {})
cd_done = load("cma-inter-mcq-bot/cma_daily_state.json", {}).get("done", {})
CAF_DIR = "upload_to_github/ca-final-audit-bot"
caf_cfg = load(f"{CAF_DIR}/config.json", {})
caf_day = load(f"{CAF_DIR}/state.json", {"days": {}}).get("days", {}).get(today)
DTA_DIR = "dt-audit-channel-bot"
dta_cfg = load(f"{DTA_DIR}/config.json", {})
dta_day = load(f"{DTA_DIR}/state.json", {"days": {}}).get("days", {}).get(today)
dta_planned = today >= dta_cfg.get("start_date", "9999") and any(d.get("date") == today for d in load(f"{DTA_DIR}/plan.json", []))
CMA_RECAP_STOP = "2026-12-10"  # same date as EXTRAS_STOP_FROM in cma_daily.py


concepts = load("ca-inter-mcq-bot/concepts.json", {})
concept_done = load("ca-inter-mcq-bot/concept_state.json", {}).get("posted", [])
# Content runway (user, 17 Nov: posts must never stop). Last date covered by the content loaded in the repo.
RUNWAY_TARGET = {"ca_mcq": "2027-01-01", "cma_mcq": "2099-12-31", "ca_concept": "2027-01-01"}


def plan_last_date(plan, st):
    days = []
    for d in plan[st.get("next_index", 0):]:
        if d.get("day") not in days:
            days.append(d.get("day"))
    x = now.date() if st.get("last_post_date") != today else now.date() + dt.timedelta(days=1)
    last = now.date() if st.get("last_post_date") == today else now.date() - dt.timedelta(days=1)
    for _ in days:
        while x.weekday() == 6:
            x += dt.timedelta(days=1)
        last = x
        x += dt.timedelta(days=1)
    return last


def runway_lines():
    lasts = {"ca_mcq": plan_last_date(ca_plan, ca), "cma_mcq": plan_last_date(cma_plan, cma),
             "ca_concept": dt.date.fromisoformat(max(concepts)) if concepts else now.date()}
    names = {"ca_mcq": "CA Inter MCQs", "cma_mcq": "CMA Inter MCQs", "ca_concept": "CA Inter Concept of the Day"}
    out, warn = [], False
    for k, last in lasts.items():
        target = dt.date.fromisoformat(RUNWAY_TARGET[k])
        if last >= target:
            out.append(f"✅ {names[k]}: ready till {target:%d %b} (complete)")
        elif (last - now.date()).days < 7:
            warn = True
            out.append(f"⚠️ {names[k]}: content only till {last:%a %d %b} – Claude's weekly task (Thu/Sat 3:53 PM) adds the next week")
        else:
            out.append(f"✅ {names[k]}: ready till {last:%a %d %b}")
    return out, warn



def caf_planned():
    """Is a CA Final Audit set planned for today? (plan = Google Sheet, read through the bot's own code)."""
    if today < caf_cfg.get("start_date", "9999"):
        return False
    if caf_day:
        return True
    try:
        import importlib.util
        import sys
        spec = importlib.util.spec_from_file_location("caf_bot", os.path.join(ROOT, CAF_DIR, "bot.py"))
        mod = importlib.util.module_from_spec(spec)
        sys.path.insert(0, os.path.join(ROOT, CAF_DIR))
        spec.loader.exec_module(mod)
        return mod.day_for(mod.get_plan(caf_cfg), today) is not None
    except Exception as e:
        print("CA Final plan check failed:", e)
        return False


_caf_cache = {}


def caf_applies():
    if "v" not in _caf_cache:
        _caf_cache["v"] = caf_planned()
    return _caf_cache["v"]


def cma_recap_applies():
    if weekday != 5 or today >= CMA_RECAP_STOP:
        return False
    monday = (now - dt.timedelta(days=weekday)).date().isoformat()
    return any(monday <= h.get("date", "") <= today for h in cma.get("history", []))


def mcq_applies(st, plan):
    return st.get("last_post_date") == today or st.get("next_index", 0) < len(plan)


def answers_ok(st):
    p = st.get("pending")
    return not (p and p.get("date") == today)


def cma_daily(mode):
    return all(f"{today}:{mode}:{g}" in cd_done for g in ("g1", "g2"))


def cma_has(mode):
    if mode == "night" and today >= "2026-12-07":
        return False  # merged into the 9 AM countdown post (NIGHT_MERGED_FROM in cma_daily.py)
    if mode == "countdown":
        if today >= "2026-12-18":  # 9 AM = Concept of the Day only (POST_EXAM_FROM in cma_daily.py)
            return bool(cd_content.get("night", {}).get(today))
        return today in cd_content.get("countdown", {})
    return bool(cd_content.get(mode, {}).get(today))


# name, label, due (h, m), applies, ok, workflow, inputs
CHECKS = [
    ("ca_concept", "CA Inter 9 AM Concept of the Day", (9, 0), lambda: today in concepts and today >= "2026-11-18",
     lambda: all(f"{today}:{g}" in concept_done for g in ("g1", "g2")), "19-ca-concept.yml", {"date": today}),
    ("cma_countdown", "CMA 9 AM countdown / concept", (9, 0), lambda: cma_has("countdown"), lambda: cma_daily("countdown"),
     "11-cma-daily.yml", {"mode": "countdown"}),
    ("ca_mcq", "CA Inter 10:30 AM MCQs", (10, 30), lambda: mcq_applies(ca, ca_plan),
     lambda: ca.get("last_post_date") == today, "1-post-mcqs.yml", None),
    ("cma_mcq", "CMA Inter 10:30 AM MCQs", (10, 30), lambda: mcq_applies(cma, cma_plan),
     lambda: cma.get("last_post_date") == today, "4-cma-post-mcqs.yml", None),
    ("ca_study", "CA Inter 4 PM study content", (16, 0), lambda: bool(study.get(today)),
     lambda: ex.get("study_last_date") == today, "3-post-extras.yml", {"mode": "study"}),
    ("cma_study", "CMA 4 PM study content", (16, 0), lambda: cma_has("study"), lambda: cma_daily("study"),
     "11-cma-daily.yml", {"mode": "study"}),
    ("ca_fact", "CA Inter 6 PM tip/fact", (18, 0), lambda: True,
     lambda: ex.get("last_fact_date") == today, "3-post-extras.yml", {"mode": "fact"}),
    ("cma_fact", "CMA 6 PM tip/fact", (18, 0), lambda: cma_has("fact"), lambda: cma_daily("fact"),
     "11-cma-daily.yml", {"mode": "fact"}),
    ("ca_promo", "8 PM promotion (Tue/Thu/Sat)", (20, 0), lambda: weekday in ((1, 3, 5) if promo_days_v2 else (1, 3)) and bool(promos),
     lambda: ex.get("last_promo_date") == today, "3-post-extras.yml", {"mode": "promo"}),
    ("ca_answers", "CA Inter 5:30 PM answers", ANS_DUE, lambda: ca.get("last_post_date") == today,
     lambda: answers_ok(ca), "2-post-answers.yml", None),
    ("cma_answers", "CMA Inter 5:30 PM answers", ANS_DUE, lambda: cma.get("last_post_date") == today,
     lambda: answers_ok(cma), "5-cma-post-answers.yml", None),
    ("cma_night", "CMA 9 PM concept + formula", (21, 0), lambda: cma_has("night"), lambda: cma_daily("night"),
     "11-cma-daily.yml", {"mode": "night"}),
    ("cma_recap", "CMA Saturday 9:30 PM weekly recap", (21, 30), cma_recap_applies, lambda: cma_daily("recap"),
     "11-cma-daily.yml", {"mode": "recap"}),
    ("caf_mcq", "CA Final Audit 10:30 AM MCQs", (10, 30), caf_applies, lambda: bool(caf_day),
     "14-ca-final-post-mcqs.yml", None),
    ("caf_answers", "CA Final Audit 5:30 PM answers", ANS_DUE, caf_applies,
     lambda: bool(caf_day and caf_day.get("answered")), "15-ca-final-post-answers.yml", None),
    ("dta_mcq", "DT & Audit channel 10 AM MCQs", (10, 0), lambda: dta_planned or bool(dta_day), lambda: bool(dta_day),
     "21-dt-audit-post-mcqs.yml", None),
    ("dta_answers", "DT & Audit channel 4 PM answers", (16, 0), lambda: bool(dta_day),
     lambda: bool(dta_day and dta_day.get("answered")), "22-dt-audit-post-answers.yml", None),
]

# 22 Dec 2026: CMA Inter got no posts on 21 Dec and CA Inter had no 4 PM study from 14 Dec, because the content had run
# out and an empty day was treated as "nothing scheduled". Mon-Sat content is now always expected.
CMAX = load("cma-inter-mcq-bot/cma_extras_state.json", {})


def content_gaps(day):
    """Labels of posts that have no content loaded for this date (Mon-Sat)."""
    if day.weekday() == 6:
        return []
    k = day.isoformat()
    two = lambda src: all((src.get(k) or {}).get(g) for g in ("g1", "g2"))
    out = []
    if not two(concepts):
        out.append("CA Inter 9 AM concept")
    if not (k == today and ca.get("last_post_date") == today) and plan_last_date(ca_plan, ca) < day:
        out.append("CA Inter 10:30 AM MCQs")
    if not two(study):
        out.append("CA Inter 4 PM study")
    if not two(cd_content.get("night", {})):
        out.append("CMA Inter 9 AM concept")
    if not (k == today and cma.get("last_post_date") == today) and plan_last_date(cma_plan, cma) < day:
        out.append("CMA Inter 10:30 AM MCQs")
    if not two(cd_content.get("study", {})):
        out.append("CMA Inter 4 PM study")
    if not two(cd_content.get("fact", {})):
        out.append("CMA Inter 6 PM tip/fact")
    return out


def gap_lines(days=3):
    """Missing content for the next working days (after today)."""
    out, d = [], now.date()
    while days:
        d += dt.timedelta(days=1)
        if d.weekday() == 6:
            continue
        days -= 1
        gaps = content_gaps(d)
        if gaps:
            out.append(f"• {d:%a %d %b}: " + ", ".join(gaps))
    return out


def notice_lines():
    """Today's new ICAI / ICMAI notices: sent to the group or not."""
    out = []
    for name, st in (("ICAI", ex), ("ICMAI", CMAX)):
        for x in st.get("notice_log", []):
            if x.get("date") != today:
                continue
            icon = {"sent": "✅ Sent", "failed": "❌ Failed"}.get(x["status"], "➖ Not sent (not for Inter)")
            t = html.escape(x["title"][:150])
            out.append(f'{icon} – {name}: <a href="{html.escape(x["url"])}">{t}</a>')
    return out


SECTIONS = [("CA Inter", "ca_"), ("CMA Inter", "cma_"), ("CA Final Audit (FRATERNITY)", "caf_"), ("DT & Audit channel", "dta_")]


def main():
    hs = load("health-check/health_state.json", {})
    if hs.get("date") != today:
        hs = {"date": today, "tries": {}, "alerted": [], "fixed": [], "runs_reported": hs.get("runs_reported", [])[-200:]}
    tries, alerted, fixed = hs["tries"], hs["alerted"], hs["fixed"]
    lines_ok, lines_bad = [], []

    status = {}  # name -> True (posted) / False (missing)
    if True:
        for name, label, (h, m), applies, ok, wf, inputs in CHECKS:
            if weekday == 6 and not name.startswith(("caf_", "dta_")):
                continue  # Sunday: CA Inter / CMA Inter holiday (CA Final follows its own plan)
            due = now.replace(hour=h, minute=m, second=0, microsecond=0)
            if now < due + GRACE or not applies():
                continue
            if ok():
                status[name] = True
                lines_ok.append(label)
                if name in tries and name not in fixed:
                    fixed.append(name)
                    tg(f"✅ <b>Fixed:</b> {label} is now posted.")
                continue
            n = tries.get(name, 0)
            if n < MAX_TRIES:
                started = dispatch(wf, inputs)
                tries[name] = n + 1
                if name not in alerted and not FORCE:
                    alerted.append(name)
                    tg(f"⚠️ <b>Health check {now:%H:%M}:</b> {label} was NOT posted on time.\n"
                       f"{'🔁 Re-run started automatically – it will post now.' if started else '❌ Could not start the re-run.'}")
                status[name] = False
                lines_bad.append(f"{label} (re-run {n + 1})")
            else:
                status[name] = False
                lines_bad.append(f"{label} – still missing after {MAX_TRIES} re-runs")
                if f"{name}:gaveup" not in alerted:
                    alerted.append(f"{name}:gaveup")
                    tg(f"🚨 <b>{label} is still missing</b> after {MAX_TRIES} automatic re-runs. Please tell Claude.")

        # mirror (FRATERNITY) copies of today's MCQs
        for st, label in ((ca, "CA Inter"), (cma, "CMA Inter")):
            p = st.get("pending") or {}
            if p.get("date") == today:
                status[("ca_" if label == "CA Inter" else "cma_") + "mirror"] = all(s.get("mirrors") for s in p.get("sets", []))
            if p.get("date") == today and any(not s.get("mirrors") for s in p.get("sets", [])):
                fixable = label == "CA Inter" and now.hour * 60 + now.minute < ANS_DUE[0] * 60 + ANS_DUE[1] and tries.get("mirror_ca", 0) < 2
                if fixable:
                    tries["mirror_ca"] = tries.get("mirror_ca", 0) + 1
                    started = dispatch("6-mirror-now.yml")
                if f"mirror:{label}" not in alerted:
                    alerted.append(f"mirror:{label}")
                    tg(f"⚠️ <b>{label} MCQs</b> were posted in the group but one set is missing in the FRATERNITY topic today."
                       + ("\n🔁 Copying it there now automatically." if fixable and started else "\nPlease tell Claude."))

    # content missing: tell the admins early (today's gaps in the morning, the next 3 working days from 5 PM, after the weekly run)
    if now.hour >= 7 and "gap_today" not in alerted:
        gaps = content_gaps(now.date())
        if gaps:
            alerted.append("gap_today")
            tg("🚨 <b>No content loaded for today:</b>\n" + "\n".join("• " + g for g in gaps) + "\nPlease tell Claude now.")
    if now.hour >= 17 and "gap_next" not in alerted:
        gl = gap_lines()
        if gl:
            alerted.append("gap_next")
            tg("⚠️ <b>Content not loaded yet for the coming days:</b>\n" + "\n".join(gl) + "\nPlease tell Claude.")
    if CMAX.get("icmai_fail_count", 0) >= 4 and "icmai_fail" not in alerted:
        alerted.append("icmai_fail")
        tg("⚠️ The ICMAI update check has failed 4 times in a row (icmai.in not reachable). Please tell Claude.")

    # ICAI site unreachable for a long time
    if ex.get("icai_fail_count", 0) >= 4 and "icai_fail" not in alerted:
        alerted.append("icai_fail")
        tg("⚠️ The ICAI update check has failed 4 times in a row (icai.org not reachable from GitHub). Please tell Claude.")

    # failed workflow runs (any workflow) in the last 3 hours
    if GH_TOKEN:
        try:
            since = (dt.datetime.now(dt.timezone.utc) - dt.timedelta(hours=3)).strftime("%Y-%m-%dT%H:%M:%SZ")
            runs = gh("GET", f"/actions/runs?status=failure&created=%3E{since}&per_page=30").get("workflow_runs", [])
            for r in runs:
                if r["id"] in hs["runs_reported"] or r.get("name", "").startswith("13."):
                    continue
                hs["runs_reported"].append(r["id"])
                tg(f"⚠️ <b>Workflow failed:</b> {r.get('name')} ({r.get('event')}) at "
                   f"{dt.datetime.fromisoformat(r['created_at'].replace('Z', '+00:00')).astimezone(IST):%d %b %H:%M}.\n"
                   f"{r.get('html_url')}")
        except Exception as e:
            print("Run list failed:", e)

    # one end-of-day report in the MCQ'S poll group – every day (user, 16 Nov)
    if now.hour * 60 + now.minute >= 21 * 60 + 35 and not hs.get("summary_sent"):
        hs["summary_sent"] = True
        labels = {c[0]: c[1] for c in CHECKS}
        labels["ca_mirror"] = "CA Inter MCQs copied to FRATERNITY"
        labels["cma_mirror"] = "CMA Inter MCQs copied to FRATERNITY"
        order = [c[0] for c in CHECKS]
        order = order[:order.index("ca_study")] + ["ca_mirror", "cma_mirror"] + order[order.index("ca_study"):]
        txt = f"📋 <b>Daily posting report – {now:%a %d %b %Y}</b>"
        missing = 0
        for title, pre in SECTIONS:
            rows = [n for n in order if n.startswith(pre) and n in status]
            txt += f"\n\n<b>{title}</b>"
            if not rows:
                if pre == "caf_" and today < caf_cfg.get("start_date", "9999"):
                    txt += f"\n➖ Starts {dt.date.fromisoformat(caf_cfg['start_date']):%a %d %b}"
                elif weekday == 6 and pre not in ("caf_", "dta_"):
                    txt += "\n➖ Sunday holiday – no posts"
                else:
                    txt += "\n➖ No posts scheduled today"
                continue
            for n in rows:
                ok = status[n]
                missing += not ok
                short = re.sub(r"^(CA Final Audit|CMA Inter|CA Inter|CMA) ", "", labels[n])
                txt += f"\n{'✅' if ok else '❌'} {short}"
        gaps = content_gaps(now.date())
        if gaps:
            missing += len(gaps)
            txt += "\n\n❌ <b>No content was loaded today for:</b> " + ", ".join(gaps)
        nl = notice_lines()
        txt += "\n\n<b>New ICAI / ICMAI notices today</b>\n" + ("\n".join(nl[:8]) if nl else "➖ None")
        if fixed:
            txt += "\n\n🔁 Auto-fixed today: " + ", ".join(labels.get(x, x) for x in fixed)
        txt += ("\n\n😴 No posts were scheduled today." if not status and not missing
                else "\n\n🎉 <b>All posts went out today.</b>" if not missing
                else f"\n\n⚠️ <b>{missing} post(s) missing</b> – auto re-run was tried. Please tell Claude.")
        rl, _ = runway_lines()
        txt += "\n\n<b>Content loaded ahead</b>\n" + "\n".join(rl)
        gl = gap_lines()
        if gl:
            txt += "\n🚨 <b>Still missing:</b>\n" + "\n".join(gl)
        tg(txt)

    if FORCE:  # answer the admin's "send"
        if lines_bad:
            txt = "🔁 <b>Sending now:</b>\n" + "\n".join("• " + re.sub(r" \(re-run \d+\)$", "", x) for x in lines_bad)
            txt += "\n\nIt will be in the group in about 1 minute."
        else:
            txt = (f"✅ <b>All {len(lines_ok)} posts due so far today are already posted.</b> Nothing to send."
                   if lines_ok else "✅ Nothing is due yet today – nothing to send.")
        tg(txt, REPLY_TO)

    print("OK:", lines_ok)
    print("Missing:", lines_bad)
    with open(STATE, "w", encoding="utf-8") as f:
        json.dump(hs, f, ensure_ascii=False, indent=2)


if __name__ == "__main__":
    main()
