"""Shoots every scene of the demo on the demo COPY (port 8030).  Run:  python shoot.py [first_shot]

Scenes (film order): login → dashboard → nav (+ جديد) → chooser → form → issued → letter (document viewer)
→ cover → search (scan result) → approvals → org → reports → english.
"""
import json
import os
import shutil
import sqlite3
from pathlib import Path

from film import Film

INST = Path(os.environ["EIMS_DEMO_INSTANCE"])
assert (INST / "VIDEO_CREDENTIALS.json").exists(), "demo copy not prepared"
CREDS = json.loads((INST / "VIDEO_CREDENTIALS.json").read_text(encoding="utf-8"))
BASE = "http://127.0.0.1:8030"
STATE = Path(__file__).parent / "work" / "state.json"

TITLE = "دعوة لحضور الاجتماع التنسيقي لمؤسسات التحالف"
RECIPIENT = "السيد رئيس مجلس الإدارة"
BODY = "التكرم بالمشاركة في الاجتماع التنسيقي لمؤسسات التحالف لمتابعة خطة العمل المشتركة"

shutil.rmtree(Path(__file__).parent / "work" / "chrome-film", ignore_errors=True)  # fresh browser: signed out, Arabic
f = Film(scale=float(os.environ.get("FILM_SCALE", 2)))
b = f.b
LOADED = "!document.querySelector('#content .skel-wrap')"


def arrive(hash_re, sel):
    """wait for the route and its content (real time), then keep the page clock frozen"""
    b.wait_js(f"/{hash_re}/.test(location.hash) && {LOADED} && !!document.querySelector({json.dumps(sel)})")
    b.rate(0)


def frozen():
    b.rate(0)
    f.step(0)



SCENES = ['login', 'dashboard', 'nav', 'chooser', 'form', 'issued', 'letter', 'cover', 'search', 'approvals', 'org', 'reports', 'english']
FROM = os.environ.get("FILM_FROM", "login")


def want(key):
    return SCENES.index(key) >= SCENES.index(FROM)


if FROM != "login":  # resume mid-way: sign in quietly, then film from the chosen scene
    f.goto(BASE + "/")
    b.wait_for(".binder.b6")
    b.js(f"""fetch('/api/v1/auth/login', {{method: 'POST', headers: {{'Content-Type': 'application/json'}},
      body: JSON.stringify({{username: 'superadmin', password: {json.dumps(CREDS['superadmin'])}}})}}).then(r => r.status)""")
    b.send("Page.reload")
    b.wait_for(".mainnav", timeout=20)
    b.rate(0)
    f.step(0)

# ------------------------------------------------------------------ login
if want('login'):
    f.goto(BASE + "/")
    b.wait_for(".binder.b6")
    frozen()
    f.start("login")
    f.play(1.5)
    f.mark("form", "form")
    f.mark("user", "input[name=username]")
    f.click("input[name=username]", dur=0.6)
    f.hold(0.15)
    f.type("superadmin", cps=14)
    f.click("input[name=password]", dur=0.45)
    f.type(CREDS["superadmin"], cps=40, chunk=4)
    f.hold(0.2)
    f.click("button[type=submit]", dur=0.5)
    f.hold(0.25)

# ------------------------------------------------------------------ dashboard
if want('dashboard'):
    f.start("dashboard")
    b.wait_for(".page-head h1, .home-hero, .greet", timeout=20)
    b.rate(0)
    f.play(1.3)
    f.mark("hero", ".home-hero, .page-head")
    f.mark("nav", ".mainnav")
    f.mark("approvals_nav", ".mainnav a", "الاعتماد")
    f.hold(1.6)
    maxy = f.js("document.documentElement.scrollHeight - innerHeight")
    f.scroll_to(maxy, sec=1.5)
    f.play(0.7)
    f.hold(1.0)
    f.scroll_to(0, film=False)
    f.wait(1.0)

# ------------------------------------------------------------------ nav and the «جديد» menu
if want('nav'):
    f.start("nav")
    f.hold(0.4)
    f.mark("navrow", ".navrow")
    for label in ("المراسلات", "الأرشيف", "المؤسسة"):
        f.move(".mainnav a", label, dur=0.45, motion=True)
    f.mark("quick", ".top-actions .btn.primary")
    f.mark("nav_items", ".mainnav a", "المراسلات")
    f.click(".top-actions .btn.primary", dur=0.6)
    f.play(0.35)
    f.mark("quickmenu", ".pop")
    f.hold(0.4)
    f.click(".pop a", "إنشاء خطاب صادر", dur=0.5)

# ------------------------------------------------------------------ template chooser
if want('chooser'):
    f.start("chooser")
    arrive(r"^#\/letters\/new\/outgoing$", ".gen-card")
    f.play(1.0)
    f.mark("cards", ".gen-cards")
    f.mark("ext_card", ".gen-card", "خطاب خارجي")
    f.hold(0.8)
    f.move(".gen-card", "خطاب خارجي", dur=0.6, motion=True)
    f.play(0.3)
    f.hold(0.5)
    f.click(".gen-card", "خطاب خارجي", dur=0.2)

# ------------------------------------------------------------------ the form
if want('form'):
    f.start("form")
    arrive(r"t=external_letter", "select[name=correspondent_id]")
    f.play(0.8)
    f.mark("title", "input[name=title]")
    f.click("input[name=title]", dur=0.6)
    f.type(TITLE, cps=26, chunk=2)
    f.hold(0.4)
    y = f.js("document.querySelector('select[name=correspondent_id]').getBoundingClientRect().top + scrollY - 250")
    f.scroll_to(y, sec=0.8)
    f.mark("registry", "select[name=correspondent_id]")
    f.pick("select[name=correspondent_id]", "نبيلة مكرم")
    f.hold(0.5)
    f.mark("sender", "input[name=sender_name]")
    f.pick("select[name=addressed_entity_id]", "الاتحاد العام")
    f.wait(0.3)
    f.mark("code", ".note.info b.mono")
    f.mark("code_note", ".note.info")
    f.hold(2.4)
    f.mark("recipient", "input[name=recipient_name]")
    f.click("input[name=recipient_name]", dur=0.6)
    f.type(RECIPIENT, cps=30, chunk=3)
    y = f.js("document.querySelector('textarea[name=request_body]').getBoundingClientRect().top + scrollY - 330")
    f.scroll_to(y, sec=0.7)
    f.mark("body", "textarea[name=request_body]")
    f.click("textarea[name=request_body]", dur=0.5)
    f.type(BODY, cps=36, chunk=3)
    f.hold(0.5)
    y = f.js("document.documentElement.scrollHeight - innerHeight")
    f.scroll_to(y, sec=0.7)
    f.mark("save", ".gen-page > .row .btn.primary")
    f.click(".gen-page > .row .btn.primary", dur=0.6)
    f.hold(0.2)

# ------------------------------------------------------------------ issued: letter page with its number
if want('issued'):
    f.start("issued")
    arrive(r"^#\/letters\/[0-9A-Z]{26}$", ".page-head h1")
    f.js("window.scrollTo(0, 0)")
    f.play(1.2)
    f.mark("toast", ".toast")
    f.mark("number", ".page-head")
    f.mark("data", ".card")
    f.hold(2.2)
    letter_url = b.js("location.hash")
    STATE.write_text(json.dumps({"letter_hash": letter_url}), encoding="utf-8")

# ------------------------------------------------------------------ document viewer (the letter itself)
if want('letter'):
    f.click(".page-head .btn", "المستند", dur=0.6)
    f.start("letter")
    arrive(r"^#\/documents\/", ".viewer img")
    f.wait(1.0)
    f.play(0.8)
    f.mark("viewer", ".viewer img")
    f.hold(2.5)

# ------------------------------------------------------------------ cover (sealed)
if want('cover'):
    f.goto(BASE + "/" + letter_url.rstrip("/") + "/cover")
    b.wait_for(".cover-sheet .codes svg", timeout=20)
    b.rate(0)
    f.start("cover")
    f.play(0.8)
    f.mark("note", ".note.lock")
    f.mark("sheet", ".cover-sheet")
    f.hold(1.6)
    y = f.js("document.querySelector('.cover-sheet .codes').getBoundingClientRect().top + scrollY - 520")
    f.scroll_to(y, sec=1.2)
    f.mark("codes", ".cover-sheet .codes")
    f.mark("barcode", ".cover-sheet .codes svg")
    f.mark("qr", ".cover-sheet .codes > div:last-child svg")
    f.hold(3.0)

# ------------------------------------------------------------------ searching by the scanned code
if want('search'):
    with sqlite3.connect(INST / "eims.db") as con:
        number = con.execute("select letter_number from letters where subject = ? order by created_at desc", (TITLE,)).fetchone()[0]
    if "letter_url" in globals():
        STATE.write_text(json.dumps({"letter_hash": letter_url, "number": number}, ensure_ascii=False), encoding="utf-8")
    f.js("window.scrollTo(0, 0)")
    f.wait(0.5)
    f.start("search")
    f.hold(0.3)
    f.mark("search", ".search")
    f.click(".search input", dur=0.6)
    f.type(number, cps=12)
    f.wait(0.35)
    f.play(0.3)
    f.mark("results", ".search-pop")
    f.hold(1.6)
    f.click(".search-pop a", dur=0.6)
    f.play(0.9)
    f.hold(1.0)

# ------------------------------------------------------------------ the Executive Director's approval box
if want('approvals'):
    f.start("approvals")
    f.click(".mainnav a", "الاعتماد", dur=0.6)
    arrive(r"^#\/approvals", ".appr")
    f.play(1.1)
    f.mark("item", ".appr")
    f.mark("expected", ".appr .mono.bold")
    f.hold(1.8)
    f.click(".appr .btn.primary", dur=0.7)
    f.play(0.4)
    f.mark("dialog", ".modal")
    f.mark("confirm", ".modal .btn.primary")
    f.hold(1.4)
    f.click(".modal .btn.primary", dur=0.6)
    f.wait(0.2)
    f.play(0.8)
    f.hold(0.6)
    f.click(".segmented button", "تم البت فيها", dur=0.6)
    f.play(0.8)
    f.mark("decided", ".appr")
    f.hold(1.8)

# ------------------------------------------------------------------ organisation chart
if want('org'):
    f.start("org")
    f.click(".mainnav a", "المؤسسة", dur=0.6)
    arrive(r"^#\/org", ".oc-unit")
    f.play(1.4)
    y = f.js("document.querySelector('.oc-wrap').getBoundingClientRect().top + scrollY - 150")
    f.scroll_to(y, sec=1.0)
    f.mark("chart", ".oc-viewport")
    f.hold(2.6)

# ------------------------------------------------------------------ letters register report
if want('reports'):
    f.start("reports")
    f.js("window.scrollTo(0, 0)")
    f.click(".mainnav a", "التقارير", dur=0.6)
    arrive(r"^#\/reports", ".tabs")
    f.play(0.9)
    f.mark("tabs", ".tabs")
    f.hold(0.8)
    try:
        f.click("button", "هذا الشهر", dur=0.6)
        f.play(0.8)
    except RuntimeError:
        pass
    f.mark("export", ".page-head .row")
    f.hold(1.6)
    y = f.js("Math.min(document.documentElement.scrollHeight - innerHeight, 420)")
    f.scroll_to(y, sec=1.2)
    f.play(0.5)
    f.hold(1.4)

# ------------------------------------------------------------------ English interface
if want('english'):
    f.js("window.scrollTo(0, 0)")
    f.wait(0.3)
    f.start("english")
    f.click(".mainnav a", "الرئيسية", dur=0.6)
    arrive(r"^#\/$", ".page-head, .home-hero")
    f.play(0.6)
    f.hold(0.6)
    f.mark("lang", ".top-actions")
    f.click(".lang-btn", dur=0.6)
    b.wait_for("html[lang=en], html[dir=ltr]", timeout=20)
    b.rate(0)
    f.play(1.0)
    f.hold(2.4)

f.close()
