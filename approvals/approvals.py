"""Approval requests via Telegram.

Any new content / change that needs the user's OK is added to approvals/approvals.json with
status "new". This script (workflow 18) then:
  1. send  – posts each "new" request to the MCQ'S poll group with ✅ Approve / ❌ Reject buttons
             (first sends any "attachment_text" messages / repo "files", e.g. full MCQs or preview PDFs);
  2. poll  – reads button taps (getUpdates), records approved / rejected + who + when,
             edits the message to show the result, and runs the optional "on_approve" /
             "on_reject" workflow dispatch;
             a text reply to the request message is saved as a comment;
  3. remind – a request still pending after 24 h gets one reminder per day.
  4. join log  – anyone who joins the CA Inter / CMA Inter ENROLLED groups is logged (no message
             per join; the log is encrypted because the repo is public);
  5. weekly join report – every Sunday from 8 PM IST: one PDF of everyone who joined since the
             last report (Sunday to Sunday), with anyone added by a student listed first.
Claude sessions read approvals.json to see the decision before making anything live.
"""
import base64
import datetime as dt
import hashlib
import hmac
import html
import json
import os
import subprocess
import sys
import time
import urllib.error
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
DATA = os.path.join(HERE, "approvals.json")
IST = dt.timezone(dt.timedelta(hours=5, minutes=30))
TOKEN = os.environ["BOT_TOKEN"]
GH_TOKEN = os.environ.get("GH_TOKEN", "")
REPO = os.environ.get("GITHUB_REPOSITORY", "caintermcqs1/-shreshtamcqpoll_bot")
CHAT = os.environ.get("APPROVAL_CHAT", "-1004340727881")  # MCQ'S poll group (admins only)
JOINS = os.path.join(HERE, "joins.enc")       # encrypted join log (key derived from BOT_TOKEN)
SEED = os.path.join(HERE, "joins_seed.json")  # one-off: entries to merge into the log, then deleted
# Enrolled-student groups: every new member is logged and reported weekly to CHAT.
WATCH = {"-1002303769901": "CA Inter ENROLLED Students Group",
         "-1002255328356": "CMA Inter ENROLLED Course Students"}
# Groups whose new members / join requests are screened for spam (user, 31 Dec): the two
# enrolled groups + the public FRATERNITY group (joins there are by request, approved by the bot).
SCREEN = dict(WATCH, **{"-1001311488542": "SHRESHTA's FRATERNITY!"})
now = dt.datetime.now(IST)


def load():
    with open(DATA, encoding="utf-8") as f:
        return json.load(f)


def save(d):
    with open(DATA, "w", encoding="utf-8") as f:
        json.dump(d, f, ensure_ascii=False, indent=1)
        f.write("\n")


def api(method, **params):
    req = urllib.request.Request(f"https://api.telegram.org/bot{TOKEN}/{method}",
                                 data=json.dumps(params).encode(),
                                 headers={"Content-Type": "application/json"})
    for attempt in range(4):
        try:
            with urllib.request.urlopen(req, timeout=60) as r:
                res = json.loads(r.read())
            break
        except urllib.error.URLError as e:
            # brief network drops (e.g. "Connection reset by peer" before the request is sent): wait and retry
            if attempt == 3 or isinstance(getattr(e, "reason", None), TimeoutError) or isinstance(e, urllib.error.HTTPError):
                raise
            print(f"{method}: network error ({e}), retrying...")
            time.sleep(5 * (attempt + 1))
    if not res.get("ok"):
        raise RuntimeError(f"{method}: {res}")
    return res["result"]


def safe(method, **params):
    """Telegram call that must never stop the run (e.g. a button tap older than ~15 min
    can no longer be answered, but the decision is still recorded)."""
    try:
        return api(method, **params)
    except Exception as e:
        print("ignored:", method, e)
        return None


def send_file(path, caption, reply_to=None):
    boundary = "----apv" + now.strftime("%H%M%S%f")
    with open(os.path.join(ROOT, path), "rb") as f:
        content = f.read()
    parts = []
    fields = {"chat_id": CHAT, "caption": caption[:1000]}
    if reply_to:
        fields["reply_to_message_id"] = str(reply_to)
    for k, v in fields.items():
        parts.append(f'--{boundary}\r\nContent-Disposition: form-data; name="{k}"\r\n\r\n{v}\r\n'.encode())
    name = os.path.basename(path)
    parts.append(f'--{boundary}\r\nContent-Disposition: form-data; name="document"; filename="{name}"\r\n'
                 f'Content-Type: application/octet-stream\r\n\r\n'.encode() + content + b"\r\n")
    parts.append(f"--{boundary}--\r\n".encode())
    req = urllib.request.Request(f"https://api.telegram.org/bot{TOKEN}/sendDocument", data=b"".join(parts),
                                 headers={"Content-Type": f"multipart/form-data; boundary={boundary}"})
    with urllib.request.urlopen(req, timeout=120) as r:
        return json.loads(r.read())["result"]["message_id"]


def dispatch(action):
    if not action or not GH_TOKEN:
        return "no action"
    body = {"ref": "main"}
    if action.get("inputs"):
        body["inputs"] = action["inputs"]
    req = urllib.request.Request(
        f"https://api.github.com/repos/{REPO}/actions/workflows/{action['workflow']}/dispatches",
        data=json.dumps(body).encode(), method="POST",
        headers={"Authorization": f"Bearer {GH_TOKEN}", "Accept": "application/vnd.github+json"})
    try:
        urllib.request.urlopen(req, timeout=30).read()
        return f"started {action['workflow']}"
    except Exception as e:
        return f"dispatch failed: {e}"


def esc(s):
    return html.escape(str(s), quote=False)


def request_text(it):
    lines = [f"🔔 <b>APPROVAL NEEDED</b> – #{esc(it['id'])}", f"<b>{esc(it['title'])}</b>"]
    if it.get("group"):
        lines.append(f"Group: {esc(it['group'])}")
    if it.get("goes_live"):
        lines.append(f"Goes live: {esc(it['goes_live'])}")
    lines.append("")
    lines += [esc(x) for x in it.get("details", [])]
    if it.get("if_rejected"):
        lines += ["", f"<i>If rejected: {esc(it['if_rejected'])}</i>"]
    lines += ["", "Tap ✅ Approve or ❌ Reject (it is recorded within ~10 min and this message changes). To suggest a change, reply to this message."]
    return "\n".join(lines)[:4000]


def keyboard(it):
    return {"inline_keyboard": [[{"text": "✅ Approve", "callback_data": f"apv:{it['id']}:ok"},
                                 {"text": "❌ Reject", "callback_data": f"apv:{it['id']}:no"}]]}


def do_send(d):
    changed = False
    for it in d["items"]:
        if it.get("status") != "new":
            continue
        first = None
        texts = it.get("attachment_text", [])
        if texts:
            # User (5 Dec): full content goes as ONE PDF file, not a series of messages (fallback: messages).
            try:
                import sys
                sys.path.insert(0, os.path.join(ROOT, "admin-report"))
                from text_pdf import send_document, text_to_pdf
                pdf = text_to_pdf("\n=====\n".join(texts), os.path.join(HERE, f"{it['id']}.pdf"),
                                  f"Approval needed – {it.get('title', it['id'])}", f"#{it['id']}")
                send_document(TOKEN, CHAT, pdf, f"📄 #{it['id']} – full details for the approval below.", parse_mode=None)
                texts = []
            except Exception as e:
                print("PDF failed, sending as messages:", e)
        for t in texts:
            api("sendMessage", chat_id=CHAT, text=t[:4000], disable_web_page_preview=True)
        for p in it.get("files", []):
            try:
                mid = send_file(p, f"#{it['id']} – {os.path.basename(p)}")
                first = first or mid
            except Exception as e:
                print("File send failed", p, e)
        m = api("sendMessage", chat_id=CHAT, text=request_text(it), parse_mode="HTML",
                disable_web_page_preview=True, reply_markup=keyboard(it))
        it.update(status="pending", message_id=m["message_id"], sent_at=now.isoformat(timespec="minutes"),
                  last_reminder=now.date().isoformat())
        print("Sent request", it["id"])
        changed = True
    return changed


SEND_WORDS = {"send", "resend", "post", "సెండ్", "పంపు", "पोस्ट", "भेजो"}


def is_send(text):
    t = (text or "").strip().lower().lstrip("/").split("@")[0].strip(" .!")
    return t in SEND_WORDS


def is_admin(user_id):
    try:
        st = api("getChatMember", chat_id=CHAT, user_id=user_id)["status"]
        return st in ("creator", "administrator")
    except Exception as e:
        print("getChatMember failed", e)
        return False


def do_poll(d):
    changed = False
    offset = d.get("update_offset", 0)
    ups = api("getUpdates", offset=offset, timeout=0, allowed_updates=["callback_query", "message", "chat_member", "chat_join_request"])
    by_id = {it["id"]: it for it in d["items"]}
    by_msg = {it.get("message_id"): it for it in d["items"] if it.get("message_id")}
    print("updates:", [(u["update_id"], [k for k in u if k != "update_id"][0],
                        (u.get("callback_query") or {}).get("data")) for u in ups])
    joins = {}
    for u in ups:
        offset = max(offset, u["update_id"] + 1)
        collect_join(u, joins)
        if u.get("chat_join_request"):
            changed = join_request(d, u["chat_join_request"]) or changed
            continue
        cq = u.get("callback_query")
        if cq and str(cq.get("data", "")).startswith("jm:"):
            changed = join_decision(d, cq) or changed
            continue
        if cq and str(cq.get("data", "")).startswith("apv:"):
            _, iid, ans = cq["data"].split(":", 2)
            it = by_id.get(iid)
            who = cq["from"].get("first_name", "") + (" " + cq["from"].get("last_name", "")).rstrip()
            if not it:
                safe("answerCallbackQuery", callback_query_id=cq["id"], text="Unknown request")
                continue
            if str(cq["message"]["chat"]["id"]) != CHAT or not is_admin(cq["from"]["id"]):
                safe("answerCallbackQuery", callback_query_id=cq["id"], text="Only group admins can approve.")
                continue
            if it.get("status") in ("approved", "rejected"):
                safe("answerCallbackQuery", callback_query_id=cq["id"], text=f"Already {it['status']}")
                continue
            ok = ans == "ok"
            it.update(status="approved" if ok else "rejected", decided_by=who,
                      decided_at=dt.datetime.now(IST).isoformat(timespec="minutes"))
            result = dispatch(it.get("on_approve") if ok else it.get("on_reject"))
            it["action_result"] = result
            mark = "✅ APPROVED" if ok else "❌ REJECTED"
            it["shown"] = False
            safe("answerCallbackQuery", callback_query_id=cq["id"], text=f"{mark} – noted")
            print(iid, it["status"], who, result)
            changed = True
            continue
        msg = u.get("message")
        if msg and str(msg["chat"]["id"]) in SCREEN and msg.get("from"):
            changed = watch_message(d, msg) or changed
        if msg and str(msg["chat"]["id"]) == CHAT and is_send(msg.get("text")):
            # admin typed "send": re-send every post that is due and missing (health check in force mode)
            if not is_admin(msg["from"]["id"]):
                continue
            r = dispatch({"workflow": "13-health-check.yml",
                          "inputs": {"force": "1", "reply_to": str(msg["message_id"])}})
            safe("sendMessage", chat_id=CHAT, reply_to_message_id=msg["message_id"],
                 text="👍 Checking today's posts – anything missing will be sent now."
                 if r.startswith("started") else f"❌ Could not start: {r}")
            print("send command", msg["message_id"], r)
            changed = True
            continue
        if msg and str(msg["chat"]["id"]) == CHAT and msg.get("reply_to_message"):
            it = by_msg.get(msg["reply_to_message"]["message_id"])
            if it and msg.get("text"):
                who = msg["from"].get("first_name", "")
                it.setdefault("comments", []).append(
                    {"by": who, "at": dt.datetime.now(IST).isoformat(timespec="minutes"), "text": msg["text"]})
                safe("sendMessage", chat_id=CHAT, reply_to_message_id=msg["message_id"],
                    text=f"📝 Comment saved for #{it['id']}. Claude will act on it in the next session.")
                changed = True
    log_joins(joins)
    try:
        changed = screen_joins(d, joins) or changed
    except Exception as e:
        print("join screening failed:", e)
    if offset != d.get("update_offset", 0):
        d["update_offset"] = offset
        changed = True
    return changed


def person(u):
    name = (u.get("first_name", "") + " " + u.get("last_name", "")).strip() or "(no name)"
    return name, ("@" + u["username"]) if u.get("username") else ""


def collect_join(u, joins):
    """New members of the watched groups, from chat_member updates (reliable) and from
    "X joined / X added Y" service messages (backup). One alert per person per group."""
    cm = u.get("chat_member")
    if cm and str(cm["chat"]["id"]) in SCREEN:
        old, new = cm["old_chat_member"], cm["new_chat_member"]
        was_in = old["status"] in ("member", "administrator", "creator") or (
            old["status"] == "restricted" and old.get("is_member"))
        is_in = new["status"] in ("member", "administrator", "creator") or (
            new["status"] == "restricted" and new.get("is_member"))
        if is_in and not was_in:
            user, by = new["user"], cm.get("from", {})
            how = "Joined by themselves"
            if cm.get("invite_link"):
                lk = cm["invite_link"]
                how = "Joined with invite link " + (lk.get("name") or lk.get("invite_link", ""))
                if lk.get("creator"):
                    how += " (link made by " + " ".join(x for x in person(lk["creator"]) if x) + ")"
                if cm.get("via_join_request"):
                    how += " (join request approved)"
            elif by.get("id") and by["id"] != user["id"]:
                how = "Added by " + " ".join(x for x in person(by) if x)
            elif cm.get("via_chat_folder_invite_link"):
                how = "Joined with a chat-folder link"
            joins[(str(cm["chat"]["id"]), user["id"])] = {
                "chat": str(cm["chat"]["id"]), "user": user, "how": how, "date": cm.get("date"),
                "by": by if by.get("id") and by["id"] != user["id"] else None}
        return
    msg = u.get("message")
    if msg and str(msg["chat"]["id"]) in SCREEN and msg.get("new_chat_members"):
        by = msg.get("from", {})
        for user in msg["new_chat_members"]:
            key = (str(msg["chat"]["id"]), user["id"])
            if key in joins:
                continue
            how = ("Added by " + " ".join(x for x in person(by) if x)) if by.get("id") != user["id"] \
                else "Joined by themselves (link)"
            joins[key] = {"chat": key[0], "user": user, "how": how, "date": msg.get("date"),
                          "by": by if by.get("id") and by.get("id") != user["id"] else None}


def _keys():
    k = hashlib.sha256(b"shreshta-joins-log:" + TOKEN.encode()).digest()
    return hashlib.sha256(b"enc" + k).digest(), hashlib.sha256(b"mac" + k).digest()


def _stream(key, nonce, n):
    out, i = b"", 0
    while len(out) < n:
        out += hmac.new(key, nonce + i.to_bytes(8, "big"), hashlib.sha256).digest()
        i += 1
    return out[:n]


def load_joins():
    """Returns the join log: a list of {chat, user_id, date, how, by_id, by_admin}."""
    log = []
    if os.path.exists(JOINS):
        ek, mk = _keys()
        raw = base64.b64decode(open(JOINS, "rb").read())
        nonce, tag, ct = raw[:16], raw[16:48], raw[48:]
        if not hmac.compare_digest(tag, hmac.new(mk, nonce + ct, hashlib.sha256).digest()):
            raise RuntimeError("joins.enc: bad key or damaged file")
        log = json.loads(bytes(a ^ b for a, b in zip(ct, _stream(ek, nonce, len(ct)))))
    if os.path.exists(SEED):
        have = {(e["chat"], e["user_id"], e["date"]) for e in log}
        for e in json.load(open(SEED, encoding="utf-8")):
            if (e["chat"], e["user_id"], e["date"]) not in have:
                log.append(e)
    return log


def save_joins(log):
    cutoff = (now - dt.timedelta(days=70)).timestamp()
    log = sorted([e for e in log if e["date"] >= cutoff], key=lambda e: e["date"])
    ek, mk = _keys()
    nonce = os.urandom(16)
    pt = json.dumps(log, ensure_ascii=False).encode()
    ct = bytes(a ^ b for a, b in zip(pt, _stream(ek, nonce, len(pt))))
    tag = hmac.new(mk, nonce + ct, hashlib.sha256).digest()
    with open(JOINS, "wb") as f:
        f.write(base64.b64encode(nonce + tag + ct))
    if os.path.exists(SEED):
        os.remove(SEED)


def log_joins(joins):
    if not joins and not os.path.exists(SEED):
        return
    log = load_joins()
    have = {(e["chat"], e["user_id"], e["date"]) for e in log}
    for j in joins.values():
        by = j.get("by") or {}
        by_admin = None
        if by.get("id"):
            try:
                by_admin = api("getChatMember", chat_id=j["chat"], user_id=by["id"])["status"] in (
                    "creator", "administrator")
            except Exception:
                by_admin = None
        e = {"chat": j["chat"], "user_id": j["user"]["id"], "date": j.get("date") or int(now.timestamp()),
             "how": j["how"], "by_id": by.get("id"), "by_admin": by_admin, "is_bot": bool(j["user"].get("is_bot"))}
        if (e["chat"], e["user_id"], e["date"]) not in have:
            log.append(e)
    save_joins(log)
    print("join log: +%d (total %d)" % (len(joins), len(log)))


def who(chat, uid):
    """Current name / username / status of a member, looked up when the report is made."""
    try:
        m = api("getChatMember", chat_id=chat, user_id=uid)
        u = m["user"]
        name, uname = person(u)
        st = {"member": "In group", "administrator": "Admin", "creator": "Owner", "restricted": "In group",
              "left": "Left", "kicked": "Removed"}.get(m["status"], m["status"])
        return name, uname, st
    except Exception:
        return "?", "", "?"


def build_pdf(path, title, period, rows_by_group, flagged):
    try:
        import reportlab  # noqa: F401
    except ImportError:
        subprocess.run([sys.executable, "-m", "pip", "install", "-q", "reportlab"], check=True)
    from reportlab.lib import colors
    from reportlab.lib.pagesizes import A4, landscape
    from reportlab.lib.styles import getSampleStyleSheet
    from reportlab.lib.units import mm
    from reportlab.pdfbase import pdfmetrics
    from reportlab.pdfbase.ttfonts import TTFont
    from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle
    font, bold = "Helvetica", "Helvetica-Bold"
    for f in ("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",):
        if os.path.exists(f):
            pdfmetrics.registerFont(TTFont("DV", f))
            pdfmetrics.registerFont(TTFont("DVB", f.replace("DejaVuSans.ttf", "DejaVuSans-Bold.ttf")))
            font, bold = "DV", "DVB"
    ss = getSampleStyleSheet()
    for st in ss.byName.values():
        st.fontName = font
    ss["Title"].fontName = ss["Heading2"].fontName = bold
    cell = ss["BodyText"].clone("cell", fontSize=8, leading=10)

    def table(rows):
        head = ["#", "Name", "Username", "Telegram ID", "Joined (IST)", "How joined", "Now"]
        data = [head] + [[str(i + 1)] + [Paragraph(html.escape(str(x)), cell) for x in r] for i, r in enumerate(rows)]
        t = Table(data, colWidths=[8 * mm, 55 * mm, 38 * mm, 28 * mm, 34 * mm, 85 * mm, 22 * mm], repeatRows=1)
        t.setStyle(TableStyle([("FONTNAME", (0, 0), (-1, 0), bold), ("FONTSIZE", (0, 0), (-1, -1), 8),
                               ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#e8eef7")),
                               ("GRID", (0, 0), (-1, -1), 0.3, colors.grey), ("VALIGN", (0, 0), (-1, -1), "TOP")]))
        return t

    story = [Paragraph(title, ss["Title"]), Paragraph(period, ss["Normal"]), Spacer(1, 4 * mm)]
    summ = [["Group", "New members"]] + [[g, str(len(r))] for g, r in rows_by_group.items()] + \
           [["Added by a student (not admin)", str(len(flagged))]]
    st = Table(summ, colWidths=[90 * mm, 35 * mm])
    st.setStyle(TableStyle([("FONTNAME", (0, 0), (-1, -1), font), ("FONTNAME", (0, 0), (-1, 0), bold),
                            ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#e8eef7")),
                            ("GRID", (0, 0), (-1, -1), 0.3, colors.grey)]))
    story += [st, Spacer(1, 6 * mm), Paragraph("1. Added by a student (check these first)", ss["Heading2"])]
    story += [table(flagged) if flagged else Paragraph("None in this period.", ss["Normal"]), Spacer(1, 6 * mm)]
    n = 2
    for g, rows in rows_by_group.items():
        story += [Paragraph(f"{n}. {html.escape(g)} – all new members", ss["Heading2"])]
        story += [table(rows) if rows else Paragraph("No new members in this period.", ss["Normal"]), Spacer(1, 6 * mm)]
        n += 1
    story += [Paragraph("Check each name against the course buyers on the dashboard. Anyone who has not "
                        "enrolled can be removed from the group.", ss["Normal"])]
    SimpleDocTemplate(path, pagesize=landscape(A4), leftMargin=10 * mm, rightMargin=10 * mm,
                      topMargin=10 * mm, bottomMargin=10 * mm, title=title).build(story)


def do_weekly(d, force=False):
    """Sunday from 8 PM IST: one PDF of everyone who joined since the last report (Sunday to Sunday)."""
    today = now.date().isoformat()
    if not force and (now.weekday() != 6 or now.hour < 20 or d.get("join_report_sent") == today):
        return False
    first = dt.datetime(2026, 11, 30, tzinfo=IST)  # the join log starts on Mon 30 Nov 2026
    start = dt.datetime.fromtimestamp(d["join_report_upto"], IST) if d.get("join_report_upto") else first
    end = now
    week = [e for e in load_joins() if start.timestamp() <= e["date"] < end.timestamp()]
    period = f"{start:%a %d %b, %I:%M %p} – {end:%a %d %b %Y, %I:%M %p}" + (" (so far)" if force else "")
    rows_by_group, flagged = {}, []
    for cid, gname in WATCH.items():
        rows = []
        for e in [e for e in week if e["chat"] == cid]:
            name, uname, status = who(cid, e["user_id"])
            r = [name + (" (BOT)" if e.get("is_bot") else ""), uname, e["user_id"],
                 dt.datetime.fromtimestamp(e["date"], IST).strftime("%a %d %b, %I:%M %p"), e["how"], status]
            rows.append(r)
            if e.get("by_id") and e.get("by_admin") is False:
                flagged.append([f"{r[0]} – {gname.split(' ENROLLED')[0]}"] + r[1:])
        rows_by_group[gname] = rows
    counts = " | ".join(f"{g.split(' ENROLLED')[0]}: {len(r)}" for g, r in rows_by_group.items())
    head = f"📊 <b>Weekly join report</b> – {esc(period)}\n{esc(counts)}\n" + (
        f"⚠️ Added by a student: {len(flagged)} – listed first in the PDF" if flagged else "✅ No one was added by a student.")
    if not week:
        sent = api("sendMessage", chat_id=CHAT, parse_mode="HTML", text=head + "\n\nNo new members joined in this period.")
    else:
        path = f"/tmp/Weekly_join_report_{start:%d%b}-{end:%d%b%Y}.pdf"
        build_pdf(path, "Weekly join report – CA Inter & CMA Inter ENROLLED groups", period, rows_by_group, flagged)
        boundary = "----wjr" + now.strftime("%H%M%S%f")
        fields = {"chat_id": CHAT, "caption": head, "parse_mode": "HTML"}
        parts = [f'--{boundary}\r\nContent-Disposition: form-data; name="{k}"\r\n\r\n{v}\r\n'.encode()
                 for k, v in fields.items()]
        parts.append(f'--{boundary}\r\nContent-Disposition: form-data; name="document"; '
                     f'filename="{os.path.basename(path)}"\r\nContent-Type: application/pdf\r\n\r\n'.encode()
                     + open(path, "rb").read() + b"\r\n")
        parts.append(f"--{boundary}--\r\n".encode())
        req = urllib.request.Request(f"https://api.telegram.org/bot{TOKEN}/sendDocument", data=b"".join(parts),
                                     headers={"Content-Type": f"multipart/form-data; boundary={boundary}"})
        sent = json.loads(urllib.request.urlopen(req, timeout=120).read()).get("result", {})
    # pin it (with a notification) so everyone in the group sees it; unpin last week's report
    if not force and sent.get("message_id"):
        try:
            if d.get("join_report_pin", 393):  # 393 = 20 Dec report, pinned by hand on 21 Dec
                try:
                    api("unpinChatMessage", chat_id=CHAT, message_id=d.get("join_report_pin", 393))
                except Exception as e:
                    print("unpin old join report failed:", e)
            api("pinChatMessage", chat_id=CHAT, message_id=sent["message_id"], disable_notification=False)
            d["join_report_pin"] = sent["message_id"]
        except Exception as e:
            print("pin join report failed (is the bot admin with 'Pin messages'?):", e)
    if not force:
        d["join_report_sent"] = today
        d["join_report_upto"] = int(end.timestamp())
    print("weekly join report sent:", period, len(week), "joins")
    return True


def do_sync(d):
    """Edit the request message to show the decision (taps and decisions recorded by Claude)."""
    changed = False
    for it in d["items"]:
        if it.get("status") not in ("approved", "rejected") or it.get("shown", True) or not it.get("message_id"):
            continue
        mark = "✅ APPROVED" if it["status"] == "approved" else "❌ REJECTED"
        when = it.get("decided_at", "")
        try:
            stamp = dt.datetime.fromisoformat(when).strftime("%d %b %I:%M %p")
        except ValueError:
            stamp = when
        body = request_text(it).rsplit("\n\nTap", 1)[0] + f"\n\n<b>{mark}</b> by {esc(it.get('decided_by', ''))} – {stamp}"
        try:
            api("editMessageText", chat_id=CHAT, message_id=it["message_id"], parse_mode="HTML",
                disable_web_page_preview=True, text=body)
        except Exception as e:
            print("edit failed", e)
            if "not modified" not in str(e):
                safe("sendMessage", chat_id=CHAT, reply_to_message_id=it["message_id"], parse_mode="HTML",
                     text=f"<b>{mark}</b> – #{esc(it['id'])} by {esc(it.get('decided_by', ''))} – {stamp}")
        it["shown"] = True
        changed = True
    return changed


# ---------- join screening (user, 30 Dec) ----------
# The group links are printed in the books/courses, so they can't be changed or put on approval.
# Instead every new member of the ENROLLED groups is checked here (every run, ~10 min):
#   spam  -> banned at once (messages deleted) and reported to CHAT;
#   doubt -> muted, and CHAT gets ✅ Allow / ❌ Remove buttons;
#   normal student -> nothing.
import re as _re
RTL = _re.compile(r"[\u0590-\u08FF\uFB1D-\uFDFF\uFE70-\uFEFF]")           # Arabic / Hebrew / Persian script
DECOR = _re.compile("[◈•ღ𓇼𓂃ೀ﹙﹚『』✿❁✧✦✩✰✿❀❥❦♡꒰꒱ꕤ୨୧𐙚𓆩𓆪𓍯₊˚ᰔ⋆༺༻꧁꧂ʚɞ⊹☁︎♥❣]")
FOREIGN = _re.compile(r"[\u0400-\u04FF\u0E00-\u0E7F\u1000-\u109F\u3040-\u30FF\u4E00-\u9FFF\uAC00-\uD7AF]")  # Cyrillic, Thai, Burmese, CJK, Korean
LETTER = _re.compile(r"[A-Za-z\u0900-\u0DFF]")                                  # Latin or Indian scripts
SPAM_BIO = _re.compile(r"onlyfans|\bescort|\bsex|\bnude|18\+|\bdating\b|\bmy dm\b|\bdm me\b|\bdm is open|"
                       r"\bearn\b|\bearning|\bincome\b|\binvestment|\bcrypto|\bforex\b|\bbitcoin|\busdt\b|\bcasino|\bbetting\b|\bloan\b|\bwhatsapp", _re.I)
LINK_BIO = _re.compile(r"t\.me/|https?://|www\.", _re.I)
SPAM_USER = _re.compile(r"vip\d|_x\d|bot$|^[a-z]+_\d{3}$")   # raid accounts: maya_vip30, sara_x80, averyabraham_269


def screen(user, bio):
    """('spam' | 'doubt' | 'ok', reasons)"""
    import unicodedata
    # NFKC turns fancy-font letters (𝘽𝙞𝙜 𝘽𝙚𝙣) into normal ones, so they aren't mistaken for spam
    name = unicodedata.normalize("NFKC", (user.get("first_name", "") + " " + user.get("last_name", "")).strip())
    uname = user.get("username") or ""
    why = []
    if user.get("is_bot"):
        return "ok", ["bot"]   # bots are added by admins; Rose locks other bots
    if RTL.search(name) or RTL.search(bio or ""):
        why.append("Arabic-script name/bio")
    if len(DECOR.findall(name)) >= 2:
        why.append("decorated name")
    if bio and SPAM_BIO.search(bio):
        why.append("spam words/links in bio")
    if why:
        return "spam", why
    if DECOR.search(name):
        why.append("decorated name")
    if FOREIGN.search(name):
        why.append("foreign-script name")
    if not LETTER.search(name):
        why.append("no normal letters in name")
    elif name and not (name[0].isalnum() or LETTER.match(name)):
        why.append("name starts with an emoji/symbol")
    if SPAM_USER.search(uname):
        why.append("spam-like username")
    if bio and LINK_BIO.search(bio):
        why.append("link in bio")
    return ("doubt", why) if why else ("ok", [])


def _desc(user):
    name, uname = person(user)
    return f"{esc(name)} {esc(uname)} (id {user['id']})".strip()


def _block(d, cid, user, verdict, why, source=""):
    """Ban silently and log it for the daily PDF report (user, 31 Dec: nothing in any group,
    one PDF a day with who was blocked, why, and through which link / whose link they came)."""
    gname = SCREEN.get(cid, cid).split(" ENROLLED")[0]
    # user, 31 Dec 12:17: a banned genuine student never comes back, so only CLEAR spam is banned.
    if verdict == "spam":
        api("banChatMember", chat_id=cid, user_id=user["id"], revoke_messages=True)
        action = "Banned"
    else:
        # user, 31 Dec 12:20: let doubtful accounts in, but watch them – the first 18+ / junk message
        # gets them banned for good (watch_message)
        if source.startswith("Join request"):
            safe("approveChatJoinRequest", chat_id=cid, user_id=user["id"])
        watch(d, cid, user["id"], days=14)
        action = "Allowed – watching"
    name, uname = person(user)
    d.setdefault("blocked_log", []).append({
        "at": dt.datetime.now(IST).strftime("%d %b %I:%M %p"), "group": gname, "name": name,
        "username": uname, "id": user["id"], "verdict": ("Spam" if verdict == "spam" else "Doubtful") + " / " + action,
        "why": ", ".join(why), "source": source or "–"})


# Message check (user, 31 Dec 12:20): new members are watched; if one posts 18+ / junk, the bot
# deletes the message and bans them for good. Clear spam text only – normal doubts are never touched.
SPAM_TEXT = _re.compile(r"\bporn|\bnude|\bnudes\b|\bsex\b|\bsexy\b|\bxxx\b|18\+|🔞|🫦|👙|💋|onlyfans|\bescort|"
                        r"\bdm is open|\bdm me baby|\byour girl\b|\bkiss me\b|\bhot girls?\b|\bcam show|"
                        r"\bsweet girl\b|\bprivate vibes|\bget closer\b|\bmy handsome\b|"
                        r"\bearn (?:money|daily)|\bdaily income|\bwork from home|\bpart time job|\binvestment plan|"
                        r"\bdouble your money|\bguaranteed (?:profit|returns)|\bcasino|\bbetting\b|[?&]ref=", _re.I)


def watch(d, cid, uid, days=7):
    w = d.setdefault("watch", {})
    w[f"{cid}:{uid}"] = int(time.time()) + days * 86400


def watch_message(d, msg):
    """A watched member's message: delete + ban for good if it is clearly spam / 18+ / Arabic junk."""
    cid, frm = str(msg["chat"]["id"]), msg.get("from") or {}
    w = d.get("watch") or {}
    key = f"{cid}:{frm.get('id')}"
    if key not in w:
        return False
    if w[key] < time.time():
        w.pop(key, None)
        return True
    text = (msg.get("text") or "") + " " + (msg.get("caption") or "")
    if not (SPAM_TEXT.search(text) or RTL.search(text)):
        return False
    safe("deleteMessage", chat_id=cid, message_id=msg["message_id"])
    w.pop(key, None)
    try:
        _block(d, cid, frm, "spam", ["posted: " + text.strip()[:120]], "Message in the group")
    except Exception as e:
        print("ban after spam message failed", cid, frm.get("id"), e)
    return True


def join_request(d, jr):
    """Join request (FRATERNITY, or any link with approval): the bot approves students and
    declines + bans spam / doubtful accounts, so they never get into the group."""
    cid = str(jr["chat"]["id"])
    if cid not in SCREEN:
        return False
    user = jr["from"]
    verdict, why = screen(user, jr.get("bio", "") or "")
    print("join request:", cid, user["id"], verdict, why)
    if verdict == "ok":
        safe("approveChatJoinRequest", chat_id=cid, user_id=user["id"])
        watch(d, cid, user["id"], days=7)
        return True
    if verdict == "spam":
        safe("declineChatJoinRequest", chat_id=cid, user_id=user["id"])
    lk = jr.get("invite_link") or {}
    source = "Join request" + (" via link " + (lk.get("name") or lk.get("invite_link", "")) if lk
                               else " (public link t.me/shreshtaforca)")
    if lk.get("creator"):
        source += " (link made by " + " ".join(x for x in person(lk["creator"]) if x) + ")"
    try:
        _block(d, cid, user, verdict, why, source)
    except Exception as e:
        print("ban after decline failed", cid, user["id"], e)
    return True


def screen_joins(d, joins):
    """New members: clear spam -> banned at once; doubtful / normal -> allowed and watched."""
    changed = False
    for (cid, uid), j in joins.items():
        user = j["user"]
        if j.get("by"):
            continue   # added by an admin / member by hand
        bio = ""
        try:
            bio = api("getChat", chat_id=uid).get("bio", "") or ""
        except Exception as e:
            print("getChat user failed", uid, e)
        verdict, why = screen(user, bio)
        print("join screen:", cid, uid, verdict, why)
        if verdict == "ok":
            watch(d, cid, uid, days=7)   # every new member is watched for a week
            changed = True
        if verdict in ("spam", "doubt"):
            try:
                _block(d, cid, user, verdict, why, j.get("how", ""))
            except Exception as e:
                print("ban failed", cid, uid, e)
            changed = True
    return changed


def build_block_pdf(path, rows, period):
    try:
        import reportlab  # noqa: F401
    except ImportError:
        subprocess.run([sys.executable, "-m", "pip", "install", "-q", "reportlab"], check=True)
    from reportlab.lib import colors
    from reportlab.lib.pagesizes import A4, landscape
    from reportlab.lib.styles import getSampleStyleSheet
    from reportlab.lib.units import mm
    from reportlab.pdfbase import pdfmetrics
    from reportlab.pdfbase.ttfonts import TTFont
    from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle
    font, bold = "Helvetica", "Helvetica-Bold"
    f = "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"
    if os.path.exists(f):
        pdfmetrics.registerFont(TTFont("DV", f))
        pdfmetrics.registerFont(TTFont("DVB", f.replace("DejaVuSans.ttf", "DejaVuSans-Bold.ttf")))
        font, bold = "DV", "DVB"
    ss = getSampleStyleSheet()
    for st in ss.byName.values():
        st.fontName = font
    ss["Title"].fontName = ss["Heading2"].fontName = bold
    cell = ss["BodyText"].clone("cell", fontSize=7.5, leading=9)
    grid = [("FONTNAME", (0, 0), (-1, 0), bold), ("FONTSIZE", (0, 0), (-1, -1), 8),
            ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#e8eef7")),
            ("GRID", (0, 0), (-1, -1), 0.3, colors.grey), ("VALIGN", (0, 0), (-1, -1), "TOP")]
    P = lambda x: Paragraph(html.escape(str(x)), cell)
    story = [Paragraph("Spam / doubtful accounts – bot report", ss["Title"]), Paragraph(period, ss["Normal"]),
             Spacer(1, 4 * mm)]
    # 1. where they came from – so the link can be restricted
    by_src, by_grp = {}, {}
    for x in rows:
        by_src[(x["group"], x["source"])] = by_src.get((x["group"], x["source"]), 0) + 1
        by_grp[x["group"]] = by_grp.get(x["group"], 0) + 1
    t = Table([["Group", "Blocked"]] + [[g, str(c)] for g, c in by_grp.items()] + [["Total", str(len(rows))]],
              colWidths=[90 * mm, 30 * mm])
    t.setStyle(TableStyle(grid))
    story += [t, Spacer(1, 5 * mm), Paragraph("1. Where they came from (link / source)", ss["Heading2"])]
    t = Table([["Group", "Joined through", "Count"]] +
              [[P(g), P(s), str(c)] for (g, s), c in sorted(by_src.items(), key=lambda kv: -kv[1])],
              colWidths=[50 * mm, 190 * mm, 20 * mm], repeatRows=1)
    t.setStyle(TableStyle(grid))
    story += [t, Spacer(1, 5 * mm), Paragraph("2. Every blocked account", ss["Heading2"])]
    data = [["#", "Time (IST)", "Group", "Name", "Username", "Telegram ID", "Type / action", "Why", "Joined through"]]
    for i, x in enumerate(rows):
        data.append([str(i + 1), P(x["at"]), P(x["group"]), P(x["name"]), P(x["username"]), P(x["id"]),
                     P(x["verdict"]), P(x["why"]), P(x["source"])])
    t = Table(data, colWidths=[8 * mm, 20 * mm, 24 * mm, 36 * mm, 28 * mm, 22 * mm, 30 * mm, 38 * mm, 71 * mm],
              repeatRows=1)
    t.setStyle(TableStyle(grid))
    story += [t, Spacer(1, 4 * mm),
              Paragraph("'Spam / Banned' = clear spam (name, bio or an 18+ / junk message), removed for good. "
                        "'Doubtful / Allowed – watching' = NOT banned; let in, and banned only if they post spam.",
                        ss["Normal"])]
    SimpleDocTemplate(path, pagesize=landscape(A4), leftMargin=8 * mm, rightMargin=8 * mm,
                      topMargin=8 * mm, bottomMargin=8 * mm, title="Spam accounts blocked").build(story)


def do_spam_summary(d):
    """From 9 PM IST, once a day: ONE PDF (no notification) of every account the bot blocked since
    the last report, with the link / link owner they came through. Nothing is posted otherwise."""
    today = now.date().isoformat()
    if now.hour < 21 or d.get("spam_summary_sent") == today:
        return False
    rows = d.get("blocked_log") or []
    if rows:
        path = f"/tmp/Spam_blocked_{now:%d%b%Y}.pdf"
        build_block_pdf(path, rows, f"Up to {now:%a %d %b %Y, %I:%M %p} IST – {len(rows)} account(s)")
        boundary = "----spm" + now.strftime("%H%M%S%f")
        # user, 31 Dec 12:22: never post this in any group (not even the reports group) – only to the
        # user's private chat with the bot (Vangala Ranganath, 774708349)
        fields = {"chat_id": os.environ.get("SPAM_REPORT_TO", "774708349"), "disable_notification": "true",
                  "caption": f"🛡️ Spam report – {len(rows)} account(s) blocked automatically (details inside)."}
        parts = [f'--{boundary}\r\nContent-Disposition: form-data; name="{k}"\r\n\r\n{v}\r\n'.encode()
                 for k, v in fields.items()]
        parts.append(f'--{boundary}\r\nContent-Disposition: form-data; name="document"; '
                     f'filename="{os.path.basename(path)}"\r\nContent-Type: application/pdf\r\n\r\n'.encode()
                     + open(path, "rb").read() + b"\r\n")
        parts.append(f"--{boundary}--\r\n".encode())
        req = urllib.request.Request(f"https://api.telegram.org/bot{TOKEN}/sendDocument", data=b"".join(parts),
                                     headers={"Content-Type": f"multipart/form-data; boundary={boundary}"})
        urllib.request.urlopen(req, timeout=120).read()
    d["blocked_log"] = []
    d["watch"] = {k: v for k, v in (d.get("watch") or {}).items() if v > time.time()}
    d.pop("spam_summary", None)
    d.pop("doubt_blocked", None)
    d["spam_summary_sent"] = today
    return True


def join_decision(d, cq):
    _, ans, cid, uid = cq["data"].split(":", 3)
    holds = d.setdefault("join_holds", {})
    key = f"{cid}:{uid}"
    if str(cq["message"]["chat"]["id"]) != CHAT or not is_admin(cq["from"]["id"]):
        safe("answerCallbackQuery", callback_query_id=cq["id"], text="Only group admins can decide.")
        return False
    who = cq["from"].get("first_name", "")
    try:
        if ans == "ok":
            perms = api("getChat", chat_id=cid).get("permissions") or {"can_send_messages": True}
            api("restrictChatMember", chat_id=cid, user_id=int(uid), permissions=perms,
                use_independent_chat_permissions=True)
            mark = f"✅ Allowed by {who}"
        else:
            api("banChatMember", chat_id=cid, user_id=int(uid), revoke_messages=True)
            mark = f"❌ Removed by {who}"
    except Exception as e:
        safe("answerCallbackQuery", callback_query_id=cq["id"], text=f"Failed: {str(e)[:150]}")
        return False
    safe("answerCallbackQuery", callback_query_id=cq["id"], text=mark)
    safe("editMessageText", chat_id=CHAT, message_id=cq["message"]["message_id"], parse_mode="HTML",
         text=esc(cq["message"].get("text", "")) + f"\n\n<b>{esc(mark)}</b>")
    holds.pop(key, None)
    return True


def do_remind(d):
    changed = False
    if not (9 <= now.hour < 21):
        return False
    for it in d["items"]:
        if it.get("status") != "pending" or it.get("last_reminder") == now.date().isoformat():
            continue
        api("sendMessage", chat_id=CHAT, reply_to_message_id=it["message_id"],
            text=f"⏰ Reminder: #{it['id']} is still waiting for approval – please tap ✅ or ❌ above.")
        it["last_reminder"] = now.date().isoformat()
        changed = True
    return changed


if __name__ == "__main__":
    d = load()
    c = False
    try:
        c = do_send(d)
        c = do_poll(d) or c
        c = do_sync(d) or c
        c = do_remind(d) or c
        c = do_spam_summary(d) or c
        c = do_weekly(d, force=os.environ.get("JOIN_REPORT") == "now") or c
    finally:
        save(d)  # always keep decisions already recorded
    print("pending:", [i["id"] for i in d["items"] if i.get("status") == "pending"])
