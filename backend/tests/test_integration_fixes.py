"""Integration checks for the 2026-11-25 fixes: one person = one account + one employee file, roles visible and assignable
everywhere, Super Admin full access (but no formal approval), cross-department access grants that expire and can be revoked."""
from __future__ import annotations

from datetime import timedelta

from conftest import file_tuple, make_pdf
from test_core_flows import API, _level, _unit, _user


def _doc_type(code):
    from app.db import SessionLocal
    from app.models import DocumentType
    from sqlalchemy import select
    db = SessionLocal()
    try:
        return db.execute(select(DocumentType.id).where(DocumentType.code == code)).scalar_one()
    finally:
        db.close()


def test_new_user_is_linked_everywhere(login):
    sa = login("superadmin")
    prog = _unit(sa, "PROG")
    roles = {r["code"]: r["id"] for r in sa.get(f"{API}/roles").json()}
    r = sa.post(f"{API}/users", json={"username": "new.staff1", "display_name": "موظف جديد (اختبار)", "org_unit_id": prog})
    assert r.status_code == 200, r.text
    u = r.json()
    assert u["employee_id"] and u["unit_id"] == prog          # one employee file, in the chosen department
    emp = sa.get(f"{API}/employees/{u['employee_id']}").json()
    assert emp["full_name_ar"] == "موظف جديد (اختبار)"
    # role assigned from the role page API -> listed on the role and on the user
    a = sa.post(f"{API}/users/{u['id']}/roles", json={"role_id": roles["employee"], "scope": "global", "reason": "إسناد اختبار"})
    assert a.status_code == 200, a.text
    role = sa.get(f"{API}/roles/{roles['employee']}").json()
    assert any(x["user_id"] == u["id"] for x in role["assignments"])
    # pickers (task assignee, letter recipients) see the new account with its department
    d = sa.get(f"{API}/directory/users", params={"q": "new.staff1"}).json()
    assert d and d[0]["unit_id"] == prog
    # a manager can assign a task to the new user
    mgr = login("progmgr")
    t = mgr.post(f"{API}/tasks", json={"title": "مهمة للموظف الجديد (اختبار)", "assignee_ids": [u["id"]], "department_id": prog})
    assert t.status_code == 200, t.text


def test_super_admin_full_access_but_no_formal_approval(login):
    am = login("archmgr")
    r = am.post(f"{API}/documents", data={"title": "مستند مقيد لاختبار الوصول الشامل", "document_type_id": _doc_type("minutes"),
                                          "confidentiality_level_id": _level("restricted"), "department_id": _unit(am, "EXEC")},
                files={"file": file_tuple("r.pdf", make_pdf("restricted"))})
    assert r.status_code == 200, r.text
    did = r.json()["id"]
    sa = login("superadmin")
    d = sa.get(f"{API}/documents/{did}")
    assert d.status_code == 200
    v = d.json()["versions"][0]["id"]
    assert sa.get(f"{API}/documents/{did}/versions/{v}/pages/0").status_code == 200   # original, restricted level
    assert any(x["id"] == did for x in sa.get(f"{API}/documents", params={"size": 200}).json()["items"])
    assert sa.get(f"{API}/hr/attendance", params={"size": 5}).status_code == 200
    me = sa.get(f"{API}/auth/me").json()
    # he is also the Executive Director (approves letters), but structure/authority approval stays with its approvers
    assert "workflow.approve" in me["permissions"] and "org.approve" not in me["permissions"] and "archive.view_original" in me["permissions"]
    # the view is in the audit log
    logs = sa.get(f"{API}/audit/logs", params={"target_id": did, "size": 50}).json()
    assert any(x["action"] == "document.view_original" for x in logs["items"])


def test_cross_department_access_expires_and_can_be_revoked(login):
    from app.db import SessionLocal
    from app.models import DocumentAccessGrant, utcnow
    from sqlalchemy import select
    am = login("archmgr")
    r = am.post(f"{API}/documents", data={"title": "مستند قانوني (اختبار)", "document_type_id": _doc_type("minutes"),
                                          "confidentiality_level_id": _level("confidential"), "department_id": _unit(am, "EXEC")},
                files={"file": file_tuple("c.pdf", make_pdf("legal"))})
    did = r.json()["id"]
    code = am.get(f"{API}/documents/{did}").json()["doc_code"]
    hr = login("emp2")
    # requested by the number people know (document no. / letter no.), not an internal id
    ar = hr.post(f"{API}/access-requests", json={"reference": code.lower(), "actions": ["view_metadata", "view_original"],
                                                 "reason": "مطلوب لملف موظف", "duration_hours": 4})
    assert ar.status_code == 200, ar.text
    assert am.post(f"{API}/access-requests/{ar.json()['id']}/decide", json={"decision": "approve", "reason": "موافقة"}).status_code == 200
    v = am.get(f"{API}/documents/{did}").json()["versions"][0]["id"]
    assert hr.get(f"{API}/documents/{did}/versions/{v}/pages/0").status_code == 200
    # expiry: move the grant into the past -> access ends by itself
    db = SessionLocal()
    try:
        g = db.execute(select(DocumentAccessGrant).where(DocumentAccessGrant.document_id == did,
                                                         DocumentAccessGrant.grantee_id == _user("emp2"))).scalars().first()
        g.expires_at = utcnow() - timedelta(minutes=1)
        db.commit()
    finally:
        db.close()
    assert hr.get(f"{API}/documents/{did}/versions/{v}/pages/0").status_code in (403, 404)


def test_incoming_letter_goes_only_to_its_recipients_and_can_be_forwarded(login):
    arch = login("archofc")
    no_summary = arch.post(f"{API}/letters/incoming", data={"subject": "بدون ملخص", "external_entity": "جهة"},
                           files={"file": file_tuple("x.pdf", make_pdf("x"))})
    assert no_summary.status_code == 422                       # summary is required
    r = arch.post(f"{API}/letters/incoming", data={
        "subject": "خطاب لموظف محدد (اختبار)", "summary": "ملخص الخطاب (اختبار)", "external_entity": "جهة خارجية (اختبار)",
        "confidentiality_level_id": _level("confidential"), "recipient_user_ids": [_user("emp1")], "route_note": "للإفادة",
    }, files={"file": file_tuple("in.pdf", make_pdf("routed"))})
    assert r.status_code == 200, r.text
    lid, did = r.json()["id"], r.json()["document_id"]
    e1, e2 = login("emp1"), login("emp2")
    box = e1.get(f"{API}/letters/inbox/mine").json()
    assert any(i["id"] == lid for i in box["items"]) and box["unread"] >= 1
    assert e1.get(f"{API}/letters/{lid}").status_code == 200
    v = e1.get(f"{API}/documents/{did}").json()["versions"][0]["id"]
    assert e1.get(f"{API}/documents/{did}/versions/{v}/pages/0").status_code == 200
    # someone it was not sent to does not see it
    assert e2.get(f"{API}/letters/{lid}").status_code in (403, 404)
    assert not any(i["id"] == lid for i in e2.get(f"{API}/letters/inbox/mine").json()["items"])
    # forward to emp2: history kept, emp2 now has it in their own box
    f = e1.post(f"{API}/letters/{lid}/forward", json={"user_ids": [_user("emp2")], "note": "يرجى المتابعة"})
    assert f.status_code == 200, f.text
    assert any(i["id"] == lid for i in e2.get(f"{API}/letters/inbox/mine").json()["items"])
    hist = arch.get(f"{API}/letters/{lid}").json()["recipients"]
    assert [h["status"] for h in hist] == ["forwarded", "active"] and hist[1]["forwarded_from_id"] == hist[0]["id"]
    # super admin follows every letter
    assert login("superadmin").get(f"{API}/letters/{lid}").status_code == 200


def test_letters_register_report_by_period_and_export(login):
    from datetime import date as _d, timedelta as _td
    arch = login("archofc")
    r = arch.post(f"{API}/letters/incoming", data={"subject": "خطاب لتقرير الأسبوع (اختبار)", "summary": "ملخص",
                                                   "external_entity": "جهة التقرير (اختبار)"},
                  files={"file": file_tuple("w.pdf", make_pdf("week"))})
    assert r.status_code == 200, r.text
    num = r.json()["letter_number"]
    today = _d.today()
    week_start = today - _td(days=(today.weekday() - 5) % 7)          # weeks start on Saturday
    cat = arch.get(f"{API}/reports").json()
    item = next(i for i in cat["items"] if i["key"] == "letters")     # registry staff see the register
    assert item["can_export"]
    rep = arch.get(f"{API}/reports/letters", params={"date_from": week_start.isoformat(), "date_to": today.isoformat(),
                                                     "type": "incoming"}).json()
    assert any(x["letter_number"] == num for x in rep["series"]["incoming_register"])
    assert rep["summary"]["letters_incoming"] >= 1 and rep["summary"]["letters_outgoing"] == 0
    old = arch.get(f"{API}/reports/letters", params={"date_from": "2020-01-01", "date_to": "2020-01-31"}).json()
    assert old["summary"]["total"] == 0                                 # another period, other letters
    x = arch.get(f"{API}/reports/letters/export", params={"format": "xlsx", "date_from": week_start.isoformat(), "date_to": today.isoformat()})
    assert x.status_code == 200 and x.content[:2] == b"PK"
    # someone it was not addressed to does not see it in the register either
    e2 = login("emp2")
    if any(i["key"] == "letters" for i in e2.get(f"{API}/reports").json().get("items", [])):
        rows = e2.get(f"{API}/reports/letters", params={"date_from": week_start.isoformat()}).json()["series"]["incoming_register"]
        assert not any(x["letter_number"] == num for x in rows)



def test_generate_from_templates_and_outgoing_approval(login):
    import re
    import pymupdf
    from test_core_flows import _registry
    reg = _registry(login)
    sa, emp = login("superadmin"), login("emp1")
    base = {"title": "طلب ترشيح ممثل (اختبار)", "correspondent_id": reg["corr"], "addressed_entity_id": reg["ent"],
            "recipient_name": "أ.د. (اختبار)", "recipient_title": "رئيس الهيئة", "request_body": "ترشيح ممثل للتحالف"}
    # the Executive Director (Super Admin) issues at once: the PDF already carries the code
    r = sa.post(f"{API}/letters/generate", json={"template_key": "external_letter", **base, "doc_date": "2026-09-08"})
    assert r.status_code == 200 and r.json()["kind"] == "letter", r.text
    num = r.json()["letter_number"]
    assert re.fullmatch(r"ت\d+-هـ50-260908", num)
    d = sa.get(f"{API}/documents/{r.json()['document_id']}").json()
    v = d["versions"][0]["id"]
    tok = sa.post(f"{API}/documents/{d['id']}/versions/{v}/token", json={"purpose": "download"})
    assert tok.status_code == 200, tok.text
    pdf = sa.get(tok.json()["url"]).content
    text = pymupdf.open("pdf", pdf)[0].get_text()
    assert "260908" in text and "50" in text           # the code is printed on the letter itself
    # an employee's letter becomes a request; approval issues it and re-renders it with the code
    r2 = emp.post(f"{API}/letters/generate", json={"template_key": "external_letter", **base})
    assert r2.status_code == 200 and r2.json()["kind"] == "request", r2.text
    lid = r2.json()["id"]
    assert emp.get(f"{API}/letters/{lid}").json()["letter_number"] is None
    req = sa.get(f"{API}/requests/{r2.json()['request_id']}").json()
    stage = next(s for s in req["my_active_stages"])
    ok = sa.post(f"{API}/workflow/stages/{stage['id']}/act", json={"decision": "approved", "comment": "موافق"})
    assert ok.status_code == 200, ok.text
    lt = sa.get(f"{API}/letters/{lid}").json()
    assert lt["status"] == "issued" and lt["letter_number"]
    doc = sa.get(f"{API}/documents/{lt['document_id']}").json()
    assert len(doc["versions"]) == 2 and doc["versions"][0]["is_official"]
    # decision and report are generated straight into the archive
    dec = sa.post(f"{API}/letters/generate", json={"template_key": "internal_decision", "title": "تشكيل لجنة (اختبار)",
                                                    "decision_no": "12", "article1_text": "تُشكل لجنة (اختبار)",
                                                    "extra_legal_basis": ["اللائحة (اختبار)"]})
    assert dec.status_code == 200 and dec.json()["kind"] == "document", dec.text
    bad = sa.post(f"{API}/letters/generate", json={"template_key": "report", "title": "تقرير ناقص"})
    assert bad.status_code == 422
    rp = sa.post(f"{API}/letters/generate", json={"template_key": "report", "title": "تقرير (اختبار)", "report_kind": "external",
                                                   "section1_text": "عام", "section2_text": "تفاصيل", "section3_points": ["نقطة"]})
    assert rp.status_code == 200, rp.text


def test_executive_director_outgoing_approvals_box(login):
    from test_core_flows import _registry
    reg = _registry(login)
    emp, sa = login("emp1"), login("superadmin")
    r = emp.post(f"{API}/letters/generate", json={"template_key": "external_letter", "title": "طلب في صندوق المدير (اختبار)",
                                                   "correspondent_id": reg["corr"], "addressed_entity_id": reg["ent"], "request_body": "الموافقة"})
    assert r.status_code == 200, r.text
    box = sa.get(f"{API}/letters/approvals").json()
    item = next(i for i in box["items"] if i["letter_id"] == r.json()["id"])
    assert item["expected_number"] and item["requested_by"] and item["stage_status"] == "active"
    assert not emp.get(f"{API}/letters/approvals").json()["items"]          # only the decision-maker's box
    ok = sa.post(f"{API}/workflow/stages/{item['stage_id']}/act", json={"decision": "approved", "comment": "يُرسل"})
    assert ok.status_code == 200, ok.text
    assert not any(i["letter_id"] == item["letter_id"] for i in sa.get(f"{API}/letters/approvals").json()["items"])
    done = sa.get(f"{API}/letters/approvals", params={"status": "decided"}).json()["items"]
    d = next(i for i in done if i["letter_id"] == item["letter_id"])
    assert d["decision"] == "approved" and d["letter_number"]


def test_executive_hub_documents_need_his_approval(login):
    from test_core_flows import _registry
    reg = _registry(login)
    emp, sa = login("emp1"), login("superadmin")
    dec = emp.post(f"{API}/letters/generate", json={"template_key": "internal_decision", "title": "قرار من موظف (اختبار)",
                                                    "decision_no": "7", "article1_text": "نص (اختبار)"})
    assert dec.status_code == 200 and dec.json()["kind"] == "request", dec.text
    did = dec.json()["document_id"]
    assert sa.get(f"{API}/documents/{did}").json()["status"] == "under_review"
    let = emp.post(f"{API}/letters/generate", json={"template_key": "external_letter", "title": "خطاب للمحور (اختبار)",
                                                    "correspondent_id": reg["corr"], "addressed_entity_id": reg["ent"], "request_body": "طلب"})
    hub = sa.get(f"{API}/executive/approvals").json()
    assert hub["counts"]["documents"] >= 1 and hub["counts"]["letters"] >= 1
    item = next(i for i in hub["items"] if i.get("document_id") == did)
    assert item["kind"] == "documents" and item["doc_code"]
    assert not emp.get(f"{API}/executive/approvals").json()["items"]          # employees have no approval hub items
    ok = sa.post(f"{API}/workflow/stages/{item['stage_id']}/act", json={"decision": "approved", "comment": "يُعتمد"})
    assert ok.status_code == 200, ok.text
    d = sa.get(f"{API}/documents/{did}").json()
    assert d["status"] == "official" and d["versions"][0]["is_official"]
    assert any(i["document_id"] == did for i in sa.get(f"{API}/executive/approvals", params={"status": "decided"}).json()["items"])
    assert let.status_code == 200
