"""Filming prep on the demo COPY only (never the real instance):
 * the copy carries a few keyboard-mash test records from manual testing; their texts are given readable
   sample wording, marked «(اختبار)», so the lists on screen read properly;
 * an employee (emp1) prepares an external letter, which becomes a pending request in the Executive
   Director's «الاعتماد» box — the approval scene.
"""
import json
import os
import sqlite3
from pathlib import Path

import httpx

INST = Path(os.environ["EIMS_DEMO_INSTANCE"])
BASE = "http://127.0.0.1:8030/api/v1"
assert INST.name != "instance" and (INST / "VIDEO_CREDENTIALS.json").exists(), "refusing: not the demo copy"

TEXT = {
    "hirefi": "طلب بيانات المستفيدين من برنامج الدعم (اختبار)",
    "njj": "دعوة لحضور ورشة عمل تنسيقية (اختبار)",
    "ggoi": "مراجعة مذكرة داخلية (اختبار)",
    "ليلبءس": "إخطار بموعد اجتماع لجنة التنسيق (اختبار)",
    "فلبييب": "إخطار الجمعية بموعد الاجتماع الدوري للجنة التنسيق",
    "نتةخه": "طلب تقرير متابعة ربع سنوي (اختبار)",
    "ىنىت": "طلب موافاة التحالف بتقرير المتابعة الربع سنوي",
    "fiuewi": "وزارة التضامن الاجتماعي (اختبار)",
    "ثهيبخي": "المجلس القومي للمرأة (اختبار)",
}
COLS = {"letters": ["subject", "summary", "external_entity"], "documents": ["title"], "requests": ["title"], "tasks": ["title"],
        "notifications": ["title", "body"], "cover_letters": ["snapshot"]}
con = sqlite3.connect(INST / "eims.db")
for tab, cols in COLS.items():
    for col in cols:
        for a, b in TEXT.items():
            v = json.dumps(b, ensure_ascii=False)[1:-1] if tab == "cover_letters" else b
            con.execute(f'update "{tab}" set "{col}" = replace("{col}", ?, ?) where "{col}" like ?', (a, v, f"%{a}%"))
con.commit()
ids = {r[0]: r[1] for r in con.execute("select code, id from correspondents")}
ents = {r[0]: r[1] for r in con.execute("select code, id from addressed_entities")}
pending = con.execute("select count(*) from letters where subject like '%بنك الطعام%'").fetchone()[0]
con.close()

creds = json.loads((INST / "VIDEO_CREDENTIALS.json").read_text(encoding="utf-8"))
if not pending:
    with httpx.Client(base_url=BASE, timeout=30) as c:
        r = c.post("/auth/login", json={"username": "emp1", "password": creds["emp1"]})
        r.raise_for_status()
        h = {"X-CSRF-Token": r.json()["csrf_token"]}
        body = {"template_key": "external_letter", "title": "طلب تنسيق لتوزيع سلال غذائية في القرى الأكثر احتياجًا",
                "correspondent_id": ids["د"], "addressed_entity_id": ents["م4"],
                "recipient_name": "الأستاذ/ مدير بنك الطعام المصري", "recipient_title": "",
                "request_body": "التنسيق المشترك لتوزيع السلال الغذائية على الأسر الأولى بالرعاية في القرى الأكثر احتياجًا",
                "sender_name": "الدكتورة آية إمام"}
        r = c.post("/letters/generate", json=body, headers=h)
        print("employee request:", r.status_code, r.json().get("kind"), r.json().get("request_number"))
print("copy prepared")
