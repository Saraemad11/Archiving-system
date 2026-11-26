"""Platform modules: audit, reports, search, dashboard, notifications, internal correspondence,
integration (API keys, task contract, idempotency, webhooks), backups."""
from __future__ import annotations

import hashlib
import hmac
import io
import json
import threading
from datetime import timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select, text

from conftest import DEMO_PASSWORD, make_pdf

API = "/api/v1"


# ------------------------------------------------------------------ helpers --
def q(fn):
    from app.db import SessionLocal
    db = SessionLocal()
    try:
        return fn(db)
    finally:
        db.close()


def uid(username: str) -> str:
    from app.models import User
    return q(lambda db: db.execute(select(User.id).where(User.username == username)).scalar_one())


def unit_id(code: str) -> str:
    from app.models import OrgUnit
    return q(lambda db: db.execute(select(OrgUnit.id).where(OrgUnit.code == code)).scalar_one())


def level_id(code: str) -> str:
    from app.models import ConfidentialityLevel
    return q(lambda db: db.execute(select(ConfidentialityLevel.id).where(ConfidentialityLevel.code == code)).scalar_one())


def doc_type_id(code: str) -> str:
    from app.models import DocumentType
    return q(lambda db: db.execute(select(DocumentType.id).where(DocumentType.code == code)).scalar_one())


def make_document(owner: str, title: str, level: str, dept: str, pdf_text: str | None = None) -> tuple[str, str]:
    """Create a document directly through the service with the owner's security context."""
    from app.core.context import Ctx, load_user_context
    from app.db import SessionLocal
    from app.models import User
    from app.services.documents import create_document
    db = SessionLocal()
    try:
        user = db.execute(select(User).where(User.username == owner)).scalar_one()
        ctx = load_user_context(Ctx(db=db, user=user))
        doc = create_document(db, ctx, title=title, document_type_id=doc_type_id("report"),
                              confidentiality_level_id=level_id(level), department_id=unit_id(dept),
                              file=("content.pdf", make_pdf(pdf_text)) if pdf_text else None)
        ctx.commit()
        return doc.id, doc.doc_code
    finally:
        db.close()


@pytest.fixture(scope="module")
def as_(app):
    """One logged-in client per user for the whole module."""
    from app.core.security import rate_limiter
    cache: dict[str, TestClient] = {}

    def get(username: str) -> TestClient:
        if username not in cache:
            rate_limiter.reset("login-ip:testclient")
            c = TestClient(app)
            r = c.post(f"{API}/auth/login", json={"username": username, "password": DEMO_PASSWORD})
            assert r.status_code == 200, r.text
            c.headers["X-CSRF-Token"] = r.json()["csrf_token"]
            cache[username] = c
        return cache[username]
    return get


@pytest.fixture(scope="module")
def api_key(as_):
    sa = as_("superadmin")
    r = sa.post(f"{API}/integration/clients", json={"name": "نظام المهام التجريبي", "scopes": ["tasks.*"],
                                                    "role_codes": ["archive_manager"]})
    assert r.status_code == 200, r.text
    body = r.json()
    key = body["api_key"]
    assert key.startswith("eims_") and len(key.split("_", 2)[1]) == 10
    assert body["client"]["service_user"]["username"].startswith("svc_")
    listing = sa.get(f"{API}/integration/clients")
    assert listing.status_code == 200 and key not in listing.text  # the raw key is shown only once
    assert "key_hash" not in listing.text
    return key


def bearer(app, key: str) -> TestClient:
    c = TestClient(app)
    c.headers["Authorization"] = f"Bearer {key}"
    return c


# -------------------------------------------------------------------- audit --
def test_audit_chain_verifies_and_rows_are_append_only(as_):
    from app.db import engine
    sa = as_("superadmin")
    r = sa.get(f"{API}/audit/verify")
    assert r.status_code == 200, r.text
    assert r.json()["valid"] is True and r.json()["checked"] > 0
    with pytest.raises(Exception):
        with engine.begin() as conn:
            conn.execute(text("UPDATE audit_logs SET action = 'tampered' WHERE seq = (SELECT MIN(seq) FROM audit_logs)"))
    with pytest.raises(Exception):
        with engine.begin() as conn:
            conn.execute(text("DELETE FROM audit_logs"))
    assert sa.get(f"{API}/audit/verify").json()["valid"] is True
    logs = sa.get(f"{API}/audit/logs", params={"action": "login", "size": 5}).json()
    assert logs["total"] >= 1 and all(i["action"] == "login" for i in logs["items"])
    seqs = [i["seq"] for i in logs["items"]]
    assert seqs == sorted(seqs, reverse=True)  # newest first
    pref = sa.get(f"{API}/audit/logs", params={"action": "audit.*"}).json()
    assert pref["total"] >= 1 and all(i["action"].startswith("audit.") for i in pref["items"])


def test_employee_is_denied_audit_security_and_admin_endpoints(as_):
    e = as_("emp1")
    for path in ("/audit/logs", "/audit/verify", "/reports/security", "/reports/archive", "/security/events",
                 "/integration/clients", "/backups"):
        assert e.get(API + path).status_code == 403, path
    sa = as_("superadmin")
    denied = sa.get(f"{API}/audit/logs", params={"action": "access_denied", "actor": uid("emp1")}).json()
    assert denied["total"] >= 1


def test_security_events_acknowledge_and_resolve(as_):
    from app.core import audit
    audit.security_event("platform_test_event", "low", detail="x")
    sa = as_("superadmin")
    evs = sa.get(f"{API}/security/events", params={"event_type": "platform_test_event"}).json()
    eid = evs["items"][0]["id"]
    r = sa.post(f"{API}/security/events/{eid}/acknowledge", json={"note": "قيد المتابعة"})
    assert r.status_code == 200 and r.json()["status"] == "acknowledged"
    r = sa.post(f"{API}/security/events/{eid}/resolve", json={"note": "تمت المعالجة"})
    assert r.status_code == 200 and r.json()["status"] == "resolved" and r.json()["resolved_by"] == uid("superadmin")
    assert sa.post(f"{API}/security/events/{eid}/acknowledge").status_code == 409


# ------------------------------------------------------------------- search --
def test_search_is_permission_aware(as_):
    restricted_id, restricted_code = make_document("archmgr", "محضر مقيد للاختبار ZQXRESTRICT", "restricted", "ARCH")
    content_id, _ = make_document("archmgr", "تقرير داخلي للبحث النصي", "internal", "ARCH", pdf_text="CONTENTWORDQK")

    sa = as_("superadmin")
    groups = {g["type"]: g for g in sa.get(f"{API}/search", params={"q": "emp1"}).json()["groups"]}
    assert "employees" in groups
    assert all(i["link"].startswith("/employees/") for i in groups["employees"]["items"])
    units = sa.get(f"{API}/search", params={"q": "الأرشيف", "types": "units"}).json()["groups"]
    assert units and any(i["link"] == f"/org/units/{unit_id('ARCH')}" for i in units[0]["items"])

    def doc_ids(client, term):
        res = client.get(f"{API}/search", params={"q": term})
        assert res.status_code == 200, res.text
        return [i["id"] for g in res.json()["groups"] if g["type"] == "documents" for i in g["items"]], res.json()

    e = as_("emp1")
    ids, body = doc_ids(e, "ZQXRESTRICT")
    assert restricted_id not in ids and body["total"] == 0
    ids, _ = doc_ids(e, restricted_code)
    assert restricted_id not in ids
    ids, _ = doc_ids(e, "CONTENTWORDQK")  # metadata visible, but emp1 may not open the original
    assert content_id not in ids

    am = as_("archmgr")
    ids, _ = doc_ids(am, "ZQXRESTRICT")
    assert restricted_id in ids
    res = am.get(f"{API}/search", params={"q": "CONTENTWORDQK", "types": "documents"}).json()
    hit = [i for g in res["groups"] for i in g["items"] if i["id"] == content_id]
    assert hit and hit[0]["matched"] == "content" and "CONTENTWORDQK" in hit[0]["snippet"]

    assert e.get(f"{API}/search", params={"q": "a"}).status_code == 422
    assert e.get(f"{API}/search", params={"q": "abc", "types": "secrets"}).status_code == 422


# -------------------------------------------------------------- integration --
def test_api_key_task_upsert_updates_instead_of_duplicating(app, as_, api_key):
    from app.models import ExternalTaskLink, IntegrationLog, Task
    c = bearer(app, api_key)
    assert c.get(f"{API}/integration/v1/ping").json()["ok"] is True
    url = f"{API}/integration/v1/tasks/jira/EXT-1"
    body = {"title": "مهمة من نظام خارجي", "status": "assigned", "priority": "high", "assignees": ["emp1"],
            "due_at": "2030-01-01T10:00:00Z"}
    r1 = c.put(url, json=body)
    assert r1.status_code == 201, r1.text
    t1 = r1.json()["task"]
    assert r1.json()["created"] is True and t1["source"] == "integration" and t1["assignee_usernames"] == ["emp1"]
    assert t1["external"][0] == {**t1["external"][0], "system": "jira", "external_id": "EXT-1"}

    body.update(title="مهمة محدثة من النظام الخارجي", status="in_progress")
    r2 = c.put(url, json=body)
    assert r2.status_code == 200, r2.text
    assert r2.json()["created"] is False and r2.json()["task"]["id"] == t1["id"]
    assert r2.json()["task"]["title"] == "مهمة محدثة من النظام الخارجي" and r2.json()["task"]["status"] == "in_progress"
    links = q(lambda db: db.execute(select(func.count()).select_from(ExternalTaskLink).where(
        ExternalTaskLink.system == "jira", ExternalTaskLink.external_id == "EXT-1")).scalar())
    tasks = q(lambda db: db.execute(select(func.count()).select_from(Task).where(Task.title.like("مهمة%من%خارجي%"))).scalar())
    assert links == 1 and tasks == 1

    feed = c.get(f"{API}/integration/v1/tasks/changes", params={"since": "2000-01-01T00:00:00Z", "system": "jira"})
    assert feed.status_code == 200, feed.text
    item = next(i for i in feed.json()["items"] if i["id"] == t1["id"])
    assert item["external"][0]["external_id"] == "EXT-1"
    assert c.get(f"{API}/integration/v1/tasks/changes", params={"since": "not-a-date"}).status_code == 422

    assert c.put(url, json={"title": "x", "status": "bogus"}).status_code == 422
    assert c.put(f"{API}/integration/v1/tasks/jira/EXT-2", json={"title": "x", "assignees": ["nobody"]}).status_code == 422
    assert bearer(app, "eims_aaaaaaaaaa_wrong").put(url, json=body).status_code == 401
    assert as_("emp1").put(url, json=body).status_code == 403  # cookie sessions cannot use the contract

    logs = q(lambda db: db.execute(select(IntegrationLog.status, func.count()).where(
        IntegrationLog.operation == "task.upsert").group_by(IntegrationLog.status)).all())
    logs = dict(logs)
    assert logs.get("ok", 0) >= 2 and logs.get("error", 0) >= 2
    notes = as_("emp1").get(f"{API}/notifications", params={"event_type": "task.assigned"}).json()
    assert any(n["entity_id"] == t1["id"] for n in notes["items"])


def test_idempotency_replay_and_mismatch(app, api_key):
    from app.models import Task
    c = bearer(app, api_key)
    tid = c.put(f"{API}/integration/v1/tasks/asana/IDEM-1", json={"title": "مهمة لاختبار منع التكرار"}).json()["task"]["id"]
    url = f"{API}/integration/v1/tasks/{tid}/status"
    missing = c.post(url, json={"status": "in_progress"})
    assert missing.status_code == 400 and missing.json()["error"]["code"] == "idempotency_key_required"
    r1 = c.post(url, json={"status": "in_progress", "note": "بدأ التنفيذ"}, headers={"Idempotency-Key": "k-1"})
    assert r1.status_code == 200, r1.text
    r2 = c.post(url, json={"status": "in_progress", "note": "بدأ التنفيذ"}, headers={"Idempotency-Key": "k-1"})
    assert r2.status_code == 200 and r2.json() == r1.json() and r2.headers.get("Idempotent-Replayed") == "true"
    r3 = c.post(url, json={"status": "completed"}, headers={"Idempotency-Key": "k-1"})
    assert r3.status_code == 409 and r3.json()["error"]["code"] == "idempotency_mismatch"
    assert q(lambda db: db.get(Task, tid).status) == "in_progress"
    # same body + same key on the upsert also replays
    up = {"title": "مهمة لاختبار منع التكرار 2"}
    a = c.put(f"{API}/integration/v1/tasks/asana/IDEM-2", json=up, headers={"Idempotency-Key": "u-1"})
    b = c.put(f"{API}/integration/v1/tasks/asana/IDEM-2", json=up, headers={"Idempotency-Key": "u-1"})
    assert a.status_code == b.status_code == 201 and a.json() == b.json()


class _Hook(BaseHTTPRequestHandler):
    received: list = []

    def do_POST(self):  # noqa: N802
        n = int(self.headers.get("Content-Length") or 0)
        _Hook.received.append({"body": self.rfile.read(n), "sig": self.headers.get("X-EIMS-Signature"),
                               "event": self.headers.get("X-EIMS-Event"), "delivery": self.headers.get("X-EIMS-Delivery")})
        self.send_response(204)
        self.end_headers()

    def log_message(self, *args):
        pass


def _emit(event_type: str) -> str:
    from app.core import signals

    def go(db):
        eid = signals.emit(db, event_type, {"probe": True})
        db.commit()
        return eid
    return q(go)


def _delivery(event_id: str):
    from app.models import WebhookDelivery
    return q(lambda db: db.execute(select(WebhookDelivery).where(WebhookDelivery.event_id == event_id)).scalar_one())


def test_webhook_delivery_unreachable_schedules_retry(as_):
    from app.models import IntegrationLog, utcnow
    from app.services import delivery_jobs
    sa = as_("superadmin")
    r = sa.post(f"{API}/integration/webhooks", json={"name": "unreachable-hook", "url": "http://127.0.0.1:9/hook",
                                                     "events": ["platform.unreachable"]})
    assert r.status_code == 200, r.text
    wid, secret = r.json()["webhook"]["id"], r.json()["secret"]
    assert secret not in sa.get(f"{API}/integration/webhooks").text
    eid = _emit("platform.unreachable")
    delivery_jobs.webhook_delivery()
    d = _delivery(eid)
    assert d.status == "failed" and d.attempts == 1 and d.last_error
    assert d.next_attempt_at > utcnow() + timedelta(seconds=30)  # first backoff step is 1 minute
    delivery_jobs.webhook_delivery()  # not due yet -> untouched
    assert _delivery(eid).attempts == 1
    assert q(lambda db: db.execute(select(func.count()).select_from(IntegrationLog).where(
        IntegrationLog.system == "webhook:unreachable-hook", IntegrationLog.status == "retry")).scalar()) == 1
    rr = sa.post(f"{API}/integration/deliveries/{d.id}/retry")
    assert rr.status_code == 200 and rr.json()["status"] == "pending"
    assert sa.delete(f"{API}/integration/webhooks/{wid}").json()["result"] == "deactivated"
    delivery_jobs.webhook_delivery()
    assert _delivery(eid).status == "dead"  # subscription no longer active


def test_webhook_delivery_is_signed(as_):
    from app.services import delivery_jobs
    srv = ThreadingHTTPServer(("127.0.0.1", 0), _Hook)
    th = threading.Thread(target=srv.serve_forever, daemon=True)
    th.start()
    sa = as_("superadmin")
    try:
        r = sa.post(f"{API}/integration/webhooks", json={"name": "local-hook", "events": ["platform.signed"],
                                                         "url": f"http://127.0.0.1:{srv.server_address[1]}/hook"})
        wid, secret = r.json()["webhook"]["id"], r.json()["secret"]
        eid = _emit("platform.signed")
        delivery_jobs.webhook_delivery()
        d = _delivery(eid)
        assert d.status == "delivered", d.last_error
        got = _Hook.received[-1]
        assert got["event"] == "platform.signed" and got["delivery"] == d.id
        assert got["sig"] == "sha256=" + hmac.new(secret.encode(), got["body"], hashlib.sha256).hexdigest()
        assert json.loads(got["body"])["data"] == {"probe": True}
    finally:
        srv.shutdown()
        sa.delete(f"{API}/integration/webhooks/{wid}")


def test_adapters_status_is_truthful(as_):
    items = {a["service"]: a for a in as_("superadmin").get(f"{API}/integration/adapters").json()["items"]}
    assert items["ocr"]["status"] == "not_configured"
    assert items["email"]["status"] == "not_configured"  # no SMTP in tests
    assert items["task_management"]["adapter"]["name"] == "webhook"


# ------------------------------------------------------------------- backup --
def test_backup_create_and_verify(as_):
    from app.config import settings
    from app.services import backup
    sa = as_("superadmin")
    r = sa.post(f"{API}/backups")
    assert r.status_code == 200, r.text
    rec = r.json()
    assert rec["status"] == "completed" and rec["file_name"].endswith(".bak") and rec["size"] > 0
    raw = (settings.backup_dir / rec["file_name"]).read_bytes()
    assert raw.startswith(b"EIMSBAK1") and b"SQLite format 3" not in raw  # encrypted at rest
    v = sa.post(f"{API}/backups/{rec['id']}/verify")
    assert v.status_code == 200, v.text
    assert v.json()["ok"] is True and v.json()["integrity"] == "ok" and v.json()["tables"] > 20
    listed = {b["id"]: b for b in sa.get(f"{API}/backups").json()["items"]}
    assert listed[rec["id"]]["status"] == "verified"
    assert '"ok": true' in backup.cli_verify_backup([rec["id"]])
    assert "--yes" in backup.cli_restore([rec["id"]])  # restore refuses without explicit confirmation


# ------------------------------------------------------------------ reports --
def test_reports_scope_and_exports(app, as_):
    import openpyxl
    TestClient(app).post(f"{API}/auth/login", json={"username": "emp2", "password": "wrong-password-x"})
    am = as_("archmgr")
    for key in ("archive", "workflow", "tasks"):
        r = am.get(f"{API}/reports/{key}")
        assert r.status_code == 200, r.text
        assert {"summary", "series", "title"} <= set(r.json())
    arch = am.get(f"{API}/reports/archive").json()
    assert arch["summary"]["documents_total"] >= 2
    assert am.get(f"{API}/reports/security").status_code == 403  # needs reports.security

    x = am.get(f"{API}/reports/archive/export", params={"format": "xlsx"})
    assert x.status_code == 200, x.text
    assert x.headers["content-type"].startswith("application/vnd.openxmlformats")
    wb = openpyxl.load_workbook(io.BytesIO(x.content))
    ws = wb.worksheets[0]
    assert ws.sheet_view.rightToLeft is True and ws["A1"].value == arch["title"]
    assert ws.cell(row=5, column=1).font.bold and len(wb.worksheets) > 3
    cs = am.get(f"{API}/reports/tasks/export", params={"format": "csv"})
    assert cs.status_code == 200 and cs.content.startswith(b"\xef\xbb\xbf")
    assert am.get(f"{API}/reports/tasks/export", params={"format": "pdf"}).status_code == 422

    sa = as_("superadmin")
    sec = sa.get(f"{API}/reports/security")
    assert sec.status_code == 200, sec.text
    assert sec.json()["summary"]["failed_logins"] >= 1
    assert sa.get(f"{API}/reports/security/export", params={"format": "csv"}).status_code == 200
    assert as_("emp1").get(f"{API}/reports/archive/export").status_code == 403  # no reports.export for employees
    exports = sa.get(f"{API}/audit/logs", params={"action": "report.export"}).json()
    assert exports["total"] >= 2

    pm = as_("progmgr")  # reports.view limited to PROG
    assert pm.get(f"{API}/reports/tasks", params={"department_id": unit_id("ARCH")}).status_code == 403
    assert pm.get(f"{API}/reports/tasks", params={"department_id": unit_id("PROG")}).status_code == 200


def test_scheduled_report_creates_in_app_notification(as_):
    from app.models import ReportSchedule, utcnow
    from app.services import report_jobs
    am = as_("archmgr")
    r = am.post(f"{API}/reports/schedules", json={"report_key": "archive", "frequency": "weekly"})
    assert r.status_code == 200, r.text
    sid = r.json()["id"]
    assert am.post(f"{API}/reports/schedules", json={"report_key": "security", "frequency": "daily"}).status_code == 403

    def make_due(db):
        s = db.get(ReportSchedule, sid)
        s.next_run_at = utcnow() - timedelta(minutes=1)
        db.commit()
    q(make_due)
    assert report_jobs.scheduled_reports()["processed"] >= 1
    notes = am.get(f"{API}/notifications", params={"event_type": "report.scheduled"}).json()
    assert notes["total"] >= 1 and notes["items"][0]["link"].startswith("/reports/archive")
    s = next(x for x in am.get(f"{API}/reports/schedules").json()["items"] if x["id"] == sid)
    assert s["last_run_at"] and s["next_run_at"] > s["last_run_at"]
    assert am.delete(f"{API}/reports/schedules/{sid}").status_code == 200


# ---------------------------------------------------- comms + notifications --
def test_internal_correspondence_and_notifications(as_):
    e1, e2 = as_("emp1"), as_("emp2")
    r = e1.post(f"{API}/comms", json={"recipient_user_id": uid("emp2"), "subject": "استفسار عن خطة البرنامج",
                                      "body": "برجاء الإفادة"})
    assert r.status_code == 200, r.text
    c = r.json()
    assert c["comm_number"].startswith("COM-") and c["via_hierarchy"] is False  # same unit
    far = e1.post(f"{API}/comms", json={"recipient_user_id": uid("archofc"), "subject": "طلب نسخة", "body": "..."}).json()
    assert far["via_hierarchy"] is True
    mgr = e1.post(f"{API}/comms", json={"recipient_user_id": uid("progmgr"), "subject": "إلى المدير", "body": "..."}).json()
    assert mgr["via_hierarchy"] is False  # direct manager

    assert any(i["id"] == c["id"] for i in e2.get(f"{API}/comms/inbox").json()["items"])
    assert any(i["id"] == c["id"] for i in e1.get(f"{API}/comms/sent").json()["items"])
    assert e2.get(f"{API}/notifications/unread-count").json()["unread"] >= 1
    notes = e2.get(f"{API}/notifications", params={"unread": True}).json()
    n = next(x for x in notes["items"] if x["event_type"] == "comms.received" and x["entity_id"] == c["id"])
    assert e2.post(f"{API}/notifications/{n['id']}/read").status_code == 200
    assert e1.post(f"{API}/notifications/{n['id']}/read").status_code == 404  # not someone else's

    assert as_("reviewer1").get(f"{API}/comms/{c['id']}").status_code == 404  # same unit, not a participant
    assert as_("progmgr").get(f"{API}/comms/{c['id']}").status_code == 200  # comms.view_department over PROG
    assert e1.post(f"{API}/comms/{c['id']}/read").status_code == 403  # sender is not a recipient
    assert e2.post(f"{API}/comms/{c['id']}/read").json()["status"] == "read"
    f = e2.post(f"{API}/comms/{c['id']}/forward", json={"recipient_user_id": uid("reviewer1"), "note": "للاطلاع"})
    assert f.status_code == 200, f.text
    assert f.json()["kind"] == "forward" and f.json()["parent_id"] == c["id"]
    th = as_("reviewer1").get(f"{API}/comms/{f.json()['id']}").json()
    assert [x["id"] for x in th["thread"]] == [c["id"]]
    assert e1.post(f"{API}/comms/{c['id']}/close", json={"note": "تمت الإفادة"}).status_code == 200
    assert e1.post(f"{API}/comms/{c['id']}/close").status_code == 409

    assert e2.post(f"{API}/notifications/read-all").json()["unread"] == 0
    prefs = e2.get(f"{API}/notifications/preferences").json()
    assert prefs["email_configured"] is False and "SMTP" in prefs["email_note"]
    put = e2.put(f"{API}/notifications/preferences",
                 json={"items": [{"event_type": "comms.received", "in_app": False, "email": True}]})
    assert put.status_code == 200
    item = next(p for p in put.json()["items"] if p["event_type"] == "comms.received")
    assert item["in_app"] is False and item["email"] is True
    assert e2.put(f"{API}/notifications/preferences",
                  json={"items": [{"event_type": "nope", "in_app": True}]}).status_code == 422


# ---------------------------------------------------------------- dashboard --
def test_dashboard_widgets_follow_permissions(as_):
    base = {"my_tasks", "my_requests", "pending_actions", "recent_activity"}
    emp = as_("emp1").get(f"{API}/dashboard")
    assert emp.status_code == 200, emp.text
    w = emp.json()["widgets"]
    assert base <= set(w) and not ({"admin", "archive", "executive", "department"} & set(w))
    assert set(w["my_tasks"]["counts"]) == {"new", "in_progress", "overdue", "awaiting_my_review", "completed_this_week",
                                            "returned_to_me", "delegated_by_me"}
    am = as_("archmgr").get(f"{API}/dashboard").json()["widgets"]
    assert "archive" in am and "department" in am and "admin" not in am
    assert am["archive"]["confidential_documents"] >= 1
    sa = as_("superadmin").get(f"{API}/dashboard").json()["widgets"]
    assert "admin" in sa and "archive" in sa  # Super Admin: full access to all data (policy of 2026-11-25)
    assert {"users", "security_alerts", "recent_audit", "integrations", "system_health"} <= set(sa["admin"])
    ed = as_("ed").get(f"{API}/dashboard").json()["widgets"]
    assert "executive" in ed and "pending_executive_approvals" in ed["executive"]
