"""Exact-time scheduler. GitHub's own cron is often 30-60 min late or skips runs completely
(1 Dec 2026: the 5:30 PM answers and 6 PM facts went ~40 min late). This job stays running,
starts each posting workflow a few minutes before its time with workflow_dispatch (which is
not delayed), and the workflow waits until the exact minute. After ~5.5 h it starts a fresh
copy of itself so the chain never stops. The old cron schedules stay as a fallback and the
bots' own guards make sure nothing is posted twice.
"""
import datetime as dt, json, os, time, urllib.request

IST = dt.timezone(dt.timedelta(hours=5, minutes=30))
REPO = os.environ.get("GITHUB_REPOSITORY", "caintermcqs1/-shreshtamcqpoll_bot")
TOKEN = os.environ["GH_TOKEN"]
RUN_FOR = dt.timedelta(hours=5, minutes=30)
LEAD = dt.timedelta(minutes=4)      # dispatch this early; the workflow waits for the exact time
WINDOW = dt.timedelta(minutes=10)   # still dispatch if we are a little late
MON_SAT, ALL = range(0, 6), range(0, 7)

# (hh, mm, days, workflow, inputs, only_dates)
SLOTS = [
    (9, 0, MON_SAT, "19-ca-concept.yml", None, None),
    (9, 0, ALL, "19-ca-concept.yml", None, {"2027-01-10"}),           # Sun 10 Jan exam-day post
    (9, 0, MON_SAT, "11-cma-daily.yml", {"mode": "countdown"}, None),
    (9, 0, ALL, "11-cma-daily.yml", {"mode": "countdown"}, {"2026-12-13"}),
    (10, 0, ALL, "21-dt-audit-post-mcqs.yml", None, None),          # DT & Audit channel (from 5 Dec)
    (10, 30, MON_SAT, "1-post-mcqs.yml", None, None),
    (10, 30, MON_SAT, "4-cma-post-mcqs.yml", None, None),
    (10, 30, ALL, "14-ca-final-post-mcqs.yml", None, None),
    (16, 0, ALL, "22-dt-audit-post-answers.yml", None, None),
    (16, 0, MON_SAT, "3-post-extras.yml", {"mode": "study"}, None),
    (16, 0, MON_SAT, "11-cma-daily.yml", {"mode": "study"}, None),
    (17, 30, MON_SAT, "2-post-answers.yml", None, None),
    (17, 30, MON_SAT, "5-cma-post-answers.yml", None, None),
    (17, 30, ALL, "15-ca-final-post-answers.yml", None, None),
    (18, 0, MON_SAT, "3-post-extras.yml", {"mode": "fact"}, None),
    (18, 0, MON_SAT, "11-cma-daily.yml", {"mode": "fact"}, None),
    (20, 0, (1, 3, 5), "3-post-extras.yml", {"mode": "promo"}, None),
    (20, 0, (6,), "3-post-extras.yml", {"mode": "review"}, None),
    (21, 0, MON_SAT, "11-cma-daily.yml", {"mode": "night"}, None),
]


def dispatch(wf, inputs=None):
    body = {"ref": "main"}
    if inputs:
        body["inputs"] = inputs
    req = urllib.request.Request(f"https://api.github.com/repos/{REPO}/actions/workflows/{wf}/dispatches",
                                 data=json.dumps(body).encode(), method="POST",
                                 headers={"Authorization": f"Bearer {TOKEN}", "Accept": "application/vnd.github+json"})
    for attempt in range(5):
        try:
            urllib.request.urlopen(req, timeout=30).read()
            return True
        except Exception as e:
            print(f"  dispatch {wf} failed ({e}), retry {attempt + 1}")
            time.sleep(10)
    return False


def due_today(now):
    out = []
    for hh, mm, days, wf, inp, dates in SLOTS:
        d = now.date()
        if dates is not None:
            if d.isoformat() not in dates:
                continue
        elif d.weekday() not in days:
            continue
        at = now.replace(hour=hh, minute=mm, second=0, microsecond=0) - LEAD
        out.append((at, wf, inp))
    # "send" from an admin in the MCQ'S poll group is read by approvals.py – run it every 2 min
    # (7:30 AM – 11:30 PM) so the reply comes quickly.
    t = now.replace(hour=7, minute=30, second=0, microsecond=0)
    while t.hour < 23 or (t.hour == 23 and t.minute <= 30):
        out.append((t, "18-approvals.yml", None))
        t += dt.timedelta(minutes=2)
    # Watchdog: run the health check 7 and 13 min after each post time. If a post is still
    # missing it re-runs it at once, so nothing is ever more than ~10 min late (user, 1 Dec).
    for t in sorted({a + LEAD for a, _, _ in out}):
        for m in (7, 13):
            out.append((t + dt.timedelta(minutes=m), "13-health-check.yml", None))
    # Sir's new YouTube videos: GitHub's own cron for these ran only ~2 times a day (12 Dec, a GST
    # video waited hours), so check every 30 min, 7:20 AM - 11:20 PM, for all three groups.
    t = now.replace(hour=7, minute=20, second=0, microsecond=0)
    while t.hour < 23 or (t.hour == 23 and t.minute <= 20):
        out.append((t, "12-fraternity-feed.yml", {"mode": "youtube"}))
        out.append((t, "3-post-extras.yml", {"mode": "check"}))    # YouTube + ICAI notices
        out.append((t, "10-cma-updates.yml", {"mode": "check"}))   # YouTube + ICMAI notices
        t += dt.timedelta(minutes=30)
    return out


def main():
    start = dt.datetime.now(IST)
    done = set()
    print(f"Scheduler started {start:%d %b %H:%M:%S} IST, will hand over at {start + RUN_FOR:%H:%M}")
    while True:
        now = dt.datetime.now(IST)
        for at, wf, inp in sorted(set((a, w, json.dumps(i)) for a, w, i in due_today(now))):
            inp = json.loads(inp)
            key = (at.isoformat(), wf, json.dumps(inp))
            # skip slots that were due before this copy started (the previous copy handled them)
            if key in done or not (at <= now < at + WINDOW) or at < start - dt.timedelta(minutes=1):
                continue
            ok = dispatch(wf, inp)
            done.add(key)
            print(f"{now:%H:%M:%S} dispatched {wf} {inp or ''} -> {'OK' if ok else 'FAILED'}")
        if now - start >= RUN_FOR:
            print(f"{now:%H:%M:%S} handing over to a new scheduler run: {'OK' if dispatch('00-scheduler.yml') else 'FAILED'}")
            return
        time.sleep(20)


if __name__ == "__main__":
    main()
