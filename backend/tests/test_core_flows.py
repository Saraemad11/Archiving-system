"""End-to-end flows: incoming, outgoing (review -> executive approval -> issue -> dispatch -> delivery -> archive -> close),
access requests, and the security rules around documents, QR verification and approvals."""
from __future__ import annotations

from conftest import file_tuple, make_pdf

API = "/api/v1"


def _ids(c):
    me = c.get(f"{API}/auth/me").json()
    return me


def _unit(c, code):
    from app.db import SessionLocal
    from app.models import OrgUnit
    from sqlalchemy import select
    db = SessionLocal()
    try:
        return db.execute(select(OrgUnit.id).where(OrgUnit.code == code)).scalar_one()
    finally:
        db.close()


def _user(username):
    from app.db import SessionLocal
    from app.models import User
    from sqlalchemy import select
    db = SessionLocal()
    try:
        return db.execute(select(User.id).where(User.username == username)).scalar_one()
    finally:
        db.close()


def _level(code):
    from app.db import SessionLocal
    from app.models import ConfidentialityLevel
    from sqlalchemy import select
    db = SessionLocal()
    try:
        return db.execute(select(ConfidentialityLevel.id).where(ConfidentialityLevel.code == code)).scalar_one()
    finally:
        db.close()


_REG = {}


def _registry(login):
    """Test issuer + addressed entity (test values only)."""
    if not _REG:
        am = login("archmgr")
        c = am.post(f"{API}/registry/correspondents", json={"code": "ت", "name": "مُصدِر اختبار", "title": "اختبار"})
        assert c.status_code == 200, c.text
        e = am.post(f"{API}/registry/entities", json={"code": "هـ50", "name": "جهة اختبار", "category": "authority",
                                                     "delegate_name": "مفوّض اختبار"})
        assert e.status_code == 200, e.text
        _REG.update(corr=c.json()["id"], ent=e.json()["id"])
    return _REG


def _act_my_stage(c, rid, decision, comment=None):
    r = c.get(f"{API}/requests/{rid}").json()
    assert r["my_active_stages"], f"no active stage for user: {r['process']['stages']}"
    sid = r["my_active_stages"][0]["id"]
    resp = c.post(f"{API}/workflow/stages/{sid}/act", json={"decision": decision, "comment": comment})
    assert resp.status_code == 200, resp.text
    return resp


def test_login_and_me(login):
    c = login("archofc")
    me = _ids(c)
    assert me["user"]["username"] == "archofc"
    assert "letters.incoming.create" in me["permissions"]


def test_bad_login_is_rejected(client):
    r = client.post(f"{API}/auth/login", json={"username": "archofc", "password": "wrong-password"})
    assert r.status_code == 401


def test_csrf_required(login):
    c = login("emp1")
    del c.headers["X-CSRF-Token"]
    r = c.post(f"{API}/requests", json={"request_type_id": "x", "title": "abc"})
    assert r.status_code == 403 and r.json()["error"]["code"] == "csrf_failed"


def test_incoming_letter_full_cycle(login):
    arch = login("archofc")
    prog = _unit(arch, "PROG")
    r = arch.post(f"{API}/letters/incoming", data={
        "subject": "طلب إفادة بالرأي (اختبار)", "summary": "ملخص الوارد (اختبار)", "external_entity": "جهة خارجية (اختبار)", "department_id": prog,
        "responsible_user_id": _user("emp1"), "receipt_method": "hand", "receiving_branch": "المقر", "priority": "high",
    }, files={"file": file_tuple("in.pdf", make_pdf("incoming"))})
    assert r.status_code == 200, r.text
    data = r.json()
    assert data["letter_number"].startswith("IN-")
    lid, rid, did = data["id"], data["request_id"], data["document_id"]

    # cover exists, QR has only the verification URL
    cov = arch.get(f"{API}/letters/{lid}/cover").json()
    assert cov["snapshot"]["letter_number"] == data["letter_number"]
    assert "/verify/" in cov["snapshot"]["verify_url"] and "token" not in cov["snapshot"]["verify_url"]

    # public verification reveals no content
    v = arch.get(f"{API}/public/verify/{cov['snapshot']['verify_ref']}").json()
    assert v["valid"] and "subject" not in v and "title" not in v

    # route by department manager, process by emp1, then archive by archive officer
    _act_my_stage(login("progmgr"), rid, "completed")
    emp1 = login("emp1")
    assert emp1.get(f"{API}/documents/{did}").status_code == 200  # current participant
    _act_my_stage(emp1, rid, "completed")
    # archiving stage: archive the document (completeness checks) -> stage auto-completes
    a = arch.post(f"{API}/documents/{did}/archive", json={"physical_location": "خزانة 1"})
    assert a.status_code == 200, a.text
    req = arch.get(f"{API}/requests/{rid}").json()
    assert req["status"] == "pending_closure", req["process"]
    assert all(i["ok"] for i in req["closure_checklist"])
    assert arch.post(f"{API}/requests/{rid}/close", json={"note": "تم"}).status_code == 200


def test_outgoing_letter_with_executive_approval(login):
    reg = _registry(login)
    emp = login("emp1")
    missing = emp.post(f"{API}/letters/outgoing", data={"subject": "بدون رمز", "sending_method": "hand"})
    assert missing.status_code == 422  # issuer + addressed entity are required, as in the previous system
    r = emp.post(f"{API}/letters/outgoing", data={
        "subject": "خطاب صادر سري (اختبار)", "summary": "ملخص (اختبار)", "confidentiality_level_id": _level("confidential"),
        "sending_method": "hand", "correspondent_id": reg["corr"], "addressed_entity_id": reg["ent"], "letter_date": "2026-09-08",
    }, files={"file": file_tuple("draft.pdf", make_pdf("draft"))})
    assert r.status_code == 200, r.text
    lid, rid = r.json()["id"], r.json()["request_id"]
    # the letter was attached, so it goes straight to the Executive Director (= Super Admin) for approval to send
    req = emp.get(f"{API}/requests/{rid}").json()
    exec_stage = [s for s in req["process"]["stages"] if s["key"] == "executive"][0]
    assert exec_stage["status"] == "active"
    # an employee cannot send it directly
    assert emp.post(f"{API}/letters/outgoing", data={"subject": "مباشر", "summary": "م", "register_now": "true",
                    "correspondent_id": reg["corr"], "addressed_entity_id": reg["ent"]},
                    files={"file": file_tuple("x.pdf", make_pdf("x"))}).status_code == 403
    sa = login("superadmin")
    _act_my_stage(sa, rid, "returned", "يرجى تعديل الفقرة الثانية")   # returned for changes
    _act_my_stage(emp, rid, "completed")                              # fixed (new iteration)
    _act_my_stage(sa, rid, "approved")                                # approved -> issued and numbered at once
    arch = login("archofc")
    lt0 = arch.get(f"{API}/letters/{lid}").json()
    import re
    assert lt0["status"] == "issued" and re.fullmatch(r"ت\d+-هـ50-260908", lt0["letter_number"]), lt0
    iss = type("R", (), {"json": lambda self: {"letter_number": lt0["letter_number"]}})()
    cov = arch.get(f"{API}/letters/{lid}/cover").json()["snapshot"]
    import json as _json
    assert cov["sealed"] and iss.json()["letter_number"] not in _json.dumps(cov, ensure_ascii=False)  # no code on the cover
    assert cov["subject"] == "خطاب صادر سري (اختبار)"  # always printed, whatever the confidentiality
    # locked after issuance
    lt = arch.get(f"{API}/letters/{lid}").json()
    up = arch.post(f"{API}/documents/{lt['document_id']}/versions", data={"change_description": "x"}, files={"file": file_tuple()})
    assert up.status_code in (403, 409)
    d = arch.post(f"{API}/letters/{lid}/dispatches", json={"method": "hand", "status": "sent"})
    assert d.status_code == 200, d.text
    fail = arch.patch(f"{API}/dispatches/{d.json()['id']}", json={"status": "failed", "failure_reason": "الجهة مغلقة"})
    assert fail.status_code == 200
    retry = arch.post(f"{API}/dispatches/{d.json()['id']}/retry", json={"method": "hand", "status": "sent"})
    assert retry.status_code == 200 and retry.json()["attempt_no"] == 2
    dl = arch.post(f"{API}/dispatches/{retry.json()['id']}/delivery",
                   data={"received_by_name": "مسؤول الوارد", "recipient_reference_no": "56443", "recipient_branch": "القرية الذكية"},
                   files={"evidence": file_tuple("receipt.pdf", make_pdf("receipt"))})
    assert dl.status_code == 200, dl.text
    a = arch.post(f"{API}/documents/{lt['document_id']}/archive", json={})
    assert a.status_code == 200, a.text
    final = emp.get(f"{API}/requests/{rid}").json()
    assert final["status"] == "pending_closure", final["process"]["stages"]
    assert all(i["ok"] for i in final["closure_checklist"]), final["closure_checklist"]
    keys = [s["key"] for s in final["process"]["stages"]]
    assert keys == ["draft", "executive", "issue", "dispatch", "archive"]
    assert final["process"]["progress"] == 100
    assert emp.post(f"{API}/requests/{rid}/close", json={}).status_code == 200


def test_restricted_document_and_access_request(login):
    am = login("archmgr")
    r = am.post(f"{API}/documents", data={"title": "محضر مقيد (اختبار)", "document_type_id": _doc_type("minutes"),
                                          "confidentiality_level_id": _level("restricted"), "department_id": _unit(am, "EXEC")},
                files={"file": file_tuple("m.pdf", make_pdf("restricted"))})
    assert r.status_code == 200, r.text
    did = r.json()["id"]
    emp = login("emp2")
    # invisible: 404, and not listed
    assert emp.get(f"{API}/documents/{did}").status_code == 404
    assert all(d["id"] != did for d in emp.get(f"{API}/documents?size=200").json()["items"])
    # request access by the cover's QR reference
    doc = am.get(f"{API}/documents/{did}").json()
    ar = emp.post(f"{API}/access-requests", json={"verify_ref": doc["verify_ref"], "actions": ["view_metadata"],
                                                  "reason": "مطلوب للمراجعة الفنية", "duration_hours": 2})
    assert ar.status_code == 200, ar.text
    # requester cannot approve own request
    assert emp.post(f"{API}/access-requests/{ar.json()['id']}/decide", json={"decision": "approve", "reason": "x x"}).status_code == 403
    ok = am.post(f"{API}/access-requests/{ar.json()['id']}/decide", json={"decision": "approve", "reason": "موافقة مؤقتة"})
    assert ok.status_code == 200, ok.text
    assert emp.get(f"{API}/documents/{did}").status_code == 200
    # metadata only: original still blocked
    v = doc["versions"][0]["id"]
    assert emp.get(f"{API}/documents/{did}/versions/{v}/pages/0").status_code == 403


def test_download_token_single_use_and_bound_to_user(login):
    am = login("archmgr")
    r = am.post(f"{API}/documents", data={"title": "تقرير داخلي (اختبار)", "document_type_id": _doc_type("report"),
                                          "department_id": _unit(am, "ARCH")}, files={"file": file_tuple()})
    did = r.json()["id"]
    v = am.get(f"{API}/documents/{did}").json()["versions"][0]["id"]
    tok = am.post(f"{API}/documents/{did}/versions/{v}/token", json={"purpose": "download"}).json()
    other = login("emp1")
    assert other.get(tok["url"]).status_code == 403          # bound to the requesting user
    tok = am.post(f"{API}/documents/{did}/versions/{v}/token", json={"purpose": "download"}).json()
    assert am.get(tok["url"]).status_code == 200
    assert am.get(tok["url"]).status_code == 403             # single use


def test_malicious_upload_rejected(login):
    am = login("archmgr")
    eicar = b"X5O!P%@AP[4\\PZX54(P^)7CC)7}$EICAR-STANDARD-ANTIVIRUS-TEST-FILE!$H+H*"
    r = am.post(f"{API}/documents", data={"title": "x", "document_type_id": _doc_type("report")},
                files={"file": ("a.pdf", b"%PDF-1.4\n" + eicar, "application/pdf")})
    assert r.status_code == 422
    r = am.post(f"{API}/documents", data={"title": "x", "document_type_id": _doc_type("report")},
                files={"file": ("a.pdf", b"MZ\x90\x00this is not a pdf", "application/pdf")})
    assert r.status_code == 422
    r = am.post(f"{API}/documents", data={"title": "x", "document_type_id": _doc_type("report")},
                files={"file": ("a.exe", b"MZ\x90\x00", "application/octet-stream")})
    assert r.status_code == 422


def test_batch_upload_reports_per_file(login):
    am = login("archmgr")
    pdf = make_pdf("batch-dup")
    files = [("files", ("a.pdf", pdf, "application/pdf")), ("files", ("b.pdf", pdf, "application/pdf")),
             ("files", ("bad.pdf", b"MZ\x90\x00 not a pdf", "application/pdf"))]
    r = am.post(f"{API}/documents/batch", data={"document_type_id": _doc_type("report")}, files=files)
    assert r.status_code == 200, r.text
    res = r.json()["results"]
    assert [x["ok"] for x in res] == [True, True, False]
    assert res[1]["duplicate_of"] == res[0]["id"]


def test_task_dependency_cycle_rejected(login):
    emp = login("emp1")
    me = emp.get(f"{API}/auth/me").json()["user"]["id"]
    a = emp.post(f"{API}/tasks", json={"title": "مهمة أ (اختبار)", "assignee_ids": [me]}).json()["id"]
    b = emp.post(f"{API}/tasks", json={"title": "مهمة ب (اختبار)", "assignee_ids": [me], "depends_on": [a]}).json()["id"]
    assert emp.post(f"{API}/tasks/{a}/dependencies", json={"depends_on_id": b}).status_code == 422
    assert emp.post(f"{API}/tasks/{b}/status", json={"status": "completed"}).status_code == 409   # a not done yet
    assert emp.post(f"{API}/tasks/{a}/status", json={"status": "completed"}).status_code == 200
    assert emp.post(f"{API}/tasks/{b}/status", json={"status": "completed"}).status_code == 200


def test_timezone_aware_datetimes_are_normalised(login):
    emp = login("emp1")
    types = {t["code"]: t["id"] for t in emp.get(f"{API}/request-types").json()}
    r = emp.post(f"{API}/requests", json={"request_type_id": types["administrative"], "title": "طلب بموعد UTC (اختبار)",
                                          "deadline": "2026-12-01T12:00:00+02:00"})
    assert r.status_code == 200, r.text
    rid = r.json()["id"]
    assert emp.get(f"{API}/requests", params={"overdue": True}).status_code == 200
    detail = emp.get(f"{API}/requests/{rid}").json()
    assert detail["deadline"] == "2026-12-01T10:00:00Z"  # stored as UTC


def test_request_cannot_close_before_checklist(login):
    emp = login("emp1")
    types = {t["code"]: t["id"] for t in emp.get(f"{API}/request-types").json()}
    r = emp.post(f"{API}/requests", json={"request_type_id": types["administrative"], "title": "طلب إداري (اختبار)", "submit": True})
    assert r.status_code == 200, r.text
    rid = r.json()["id"]
    assert emp.post(f"{API}/requests/{rid}/close", json={}).status_code in (409, 422)
    _act_my_stage(emp, rid, "completed")
    _act_my_stage(login("progmgr"), rid, "reviewed")
    req = emp.get(f"{API}/requests/{rid}").json()
    assert req["status"] == "pending_closure"  # approval stage skipped: priority normal
    skipped = [s for s in req["process"]["stages"] if s["status"] == "skipped"]
    assert skipped and skipped[0]["key"] == "approve"
    assert emp.post(f"{API}/requests/{rid}/close", json={}).status_code == 200
    assert emp.post(f"{API}/requests/{rid}/reopen", json={"reason": "سبب إعادة الفتح", "actions": "استكمال"}).status_code == 403
    ed = login("ed")
    assert ed.post(f"{API}/requests/{rid}/reopen", json={"reason": "سبب إعادة الفتح", "actions": "استكمال"}).status_code == 200


def test_audit_chain_valid(login):
    from app.core.audit import verify_chain
    res = verify_chain()
    assert res["valid"], res


def _doc_type(code):
    from app.db import SessionLocal
    from app.models import DocumentType
    from sqlalchemy import select
    db = SessionLocal()
    try:
        return db.execute(select(DocumentType.id).where(DocumentType.code == code)).scalar_one()
    finally:
        db.close()


def test_outgoing_register_now_code_cover_and_search(login):
    import re
    reg = _registry(login)
    arch = login("superadmin")
    prev = arch.get(f"{API}/registry/preview-code", params={"correspondent_id": reg["corr"], "entity_id": reg["ent"],
                                                            "on": "2026-09-08"}).json()
    r = arch.post(f"{API}/letters/outgoing", data={
        "subject": "خطاب موقّع (اختبار)", "summary": "ملخص الموضوع (اختبار)", "confidentiality_level_id": _level("restricted"),
        "correspondent_id": reg["corr"], "addressed_entity_id": reg["ent"], "letter_date": "2026-09-08", "register_now": "true",
    }, files={"file": file_tuple("signed.pdf", make_pdf("signed"))})
    assert r.status_code == 200, r.text
    num = r.json()["letter_number"]
    assert num == prev["code"] and re.fullmatch(r"ت\d+-هـ50-260908", num)
    lt = arch.get(f"{API}/letters/{r.json()['id']}").json()
    assert lt["status"] == "issued"
    cov = arch.get(f"{API}/letters/{r.json()['id']}/cover").json()
    snap = cov["snapshot"]
    import json as _json
    # the outer cover shows no code, no issuer symbol, no entity: only the QR code and barcode carry the code
    assert snap["sealed"] and num not in _json.dumps(snap, ensure_ascii=False) and "هـ50" not in _json.dumps(snap, ensure_ascii=False)
    assert "-H50-260908" in cov["barcode_svg"] and "<text" not in cov["barcode_svg"]
    # ... the code is inside the letter itself (stamped on the uploaded PDF)
    import pymupdf
    d = arch.get(f"{API}/documents/{r.json()['document_id']}").json()
    assert d["versions"][0]["change_description"] == "الخطاب مختومًا برقم الصادر"
    tok = arch.post(f"{API}/documents/{d['id']}/versions/{d['versions'][0]['id']}/token", json={"purpose": "download"}).json()
    assert "260908" in pymupdf.open("pdf", arch.get(tok["url"]).content)[0].get_text()
    assert snap["summary"] == "ملخص الموضوع (اختبار)" and snap["subject"] == "خطاب موقّع (اختبار)"
    assert "أصل" in snap["document_type"] and "بدون مرفقات" in snap["document_type"]
    # the next number moves on; searching with ه instead of هـ and Arabic-Indic digits still finds it
    nxt = arch.get(f"{API}/registry/preview-code", params={"correspondent_id": reg["corr"], "entity_id": reg["ent"], "on": "2026-09-08"}).json()
    assert nxt["code"] != num
    seq = re.match(r"ت(\d+)", num).group(1)
    arabic = "ت" + seq.translate(str.maketrans("0123456789", "٠١٢٣٤٥٦٧٨٩")) + "-ه٥٠"
    found = arch.get(f"{API}/letters", params={"q": arabic}).json()
    assert any(i["letter_number"] == num for i in found["items"]), found
    # a manual number that already exists is refused
    dup = arch.post(f"{API}/letters/outgoing", data={
        "subject": "مكرر", "summary": "ملخص", "correspondent_id": reg["corr"], "addressed_entity_id": reg["ent"], "register_now": "true",
        "letter_number": num}, files={"file": file_tuple("s2.pdf", make_pdf("s2"))})
    assert dup.status_code == 409


def test_search_pattern_tolerates_arabic_spelling():
    import re
    from app.api.common import like
    from app.services.outgoing_code import latin, normalize
    pat = like("مدرسة الأمل")
    rx = re.compile("^" + pat.replace("%", ".*").replace("_", ".") + "$")
    for text in ("مدرسه الامل", "مدرسة الإمل", "مدرسة الآمل"):  # (harakat inside stored text are not ignored)
        assert rx.match(text), text
    assert latin("ب٩٩ – هـ٥٠ – ٢٦٠٩٠٨") == latin("ب99-ه50-260908") == "B99-H50-260908"
    assert normalize("هـ ٥٠") == "ه50"
