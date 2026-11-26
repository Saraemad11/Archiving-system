"""Organisation, authority matrix, employees, HR (leave via workflow) and user / role administration."""
from __future__ import annotations

import os
import uuid
from datetime import date, timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from app.db import SessionLocal
from app.models import (AuditLog, EmployeePosition, LeaveBalance, LeaveRequest, LeaveType, OrgUnit, Request, Role, User,
                        WorkflowInstanceStage)
API = "/api/v1"
DEMO_PASSWORD = os.environ["EIMS_DEMO_PASSWORD"]  # set by conftest


# ------------------------------------------------------------------ helpers ---
def q(fn):
    db = SessionLocal()
    try:
        return fn(db)
    finally:
        db.close()


def user_id(username: str) -> str:
    return q(lambda db: db.execute(select(User.id).where(User.username == username)).scalar_one())


def emp_id(username: str) -> str:
    return q(lambda db: db.execute(select(User.employee_id).where(User.username == username)).scalar_one())


def unit_id(code: str) -> str:
    return q(lambda db: db.execute(select(OrgUnit.id).where(OrgUnit.code == code)).scalar_one())


def role_id(code: str) -> str:
    return q(lambda db: db.execute(select(Role.id).where(Role.code == code)).scalar_one())


@pytest.fixture(scope="module")
def as_(app):
    """One logged-in client per user for the whole module (keeps well under the login rate limit)."""
    cache: dict[str, TestClient] = {}

    def get(username: str, password: str = DEMO_PASSWORD) -> TestClient:
        if username not in cache:
            c = TestClient(app)
            r = c.post(f"{API}/auth/login", json={"username": username, "password": password})
            assert r.status_code == 200, r.text
            c.headers["X-CSRF-Token"] = r.json()["csrf_token"]
            cache[username] = c
        return cache[username]
    return get


_granted: set[str] = set()


def grant_approver(as_, username: str = "ed") -> None:
    """Nobody holds org.approve / authority.approve by default: superadmin builds a custom role and assigns it."""
    if username in _granted:
        return
    sa = as_("superadmin")
    r = sa.post(f"{API}/roles", json={"code": f"approver_{uuid.uuid4().hex[:8]}", "name_ar": "معتمد الهيكل والسلطات",
                                      "name_en": "Structure approver", "permissions": ["org.approve", "authority.approve", "org.view"]})
    assert r.status_code == 200, r.text
    r = sa.post(f"{API}/users/{user_id(username)}/roles", json={"role_id": r.json()["id"], "reason": "اختبار اعتماد الهيكل"})
    assert r.status_code == 200, r.text
    _granted.add(username)


def err(r) -> str:
    return r.json()["error"]["code"]


def next_weekday(weekday: int, min_days: int) -> date:
    d = date.today() + timedelta(days=min_days)
    while d.weekday() != weekday:
        d += timedelta(days=1)
    return d


# ------------------------------------------------------------- org units ------
def test_unit_create_is_draft_and_only_org_approve_can_approve(as_):
    hr, e1 = as_("hrmgr"), as_("emp1")
    prog = unit_id("PROG")
    r = hr.post(f"{API}/org/units", json={"name_ar": "وحدة المتابعة والتقييم", "parent_id": prog, "unit_type": "unit",
                                          "status": "approved"})
    assert r.status_code == 200, r.text
    u = r.json()
    assert u["status"] == "draft"

    assert e1.post(f"{API}/org/units", json={"name_ar": "وحدة غير مصرح بها", "parent_id": prog}).status_code == 403
    assert e1.post(f"{API}/org/units/{u['id']}/approve", json={"approval_ref": "قرار 1"}).status_code == 403
    # org.manage alone cannot set the status to approved
    r = hr.put(f"{API}/org/units/{u['id']}", json={"status": "approved", "approval_ref": "قرار 1"})
    assert r.status_code == 403, r.text

    grant_approver(as_)
    ed = as_("ed")
    assert ed.post(f"{API}/org/units/{u['id']}/approve", json={"approval_ref": ""}).status_code == 422
    r = ed.post(f"{API}/org/units/{u['id']}/approve", json={"approval_ref": "قرار مجلس الأمناء 12/2026"})
    assert r.status_code == 200, r.text
    assert r.json()["status"] == "approved" and r.json()["approval_ref"]

    # any change makes it a draft again
    r = hr.put(f"{API}/org/units/{u['id']}", json={"description": "متابعة مؤشرات البرامج"})
    assert r.status_code == 200 and r.json()["status"] == "draft"

    page = hr.get(f"{API}/org/units/{u['id']}").json()
    assert page["counts"]["employees"] == 0 and page["breadcrumb"][-1]["id"] == prog
    tree = hr.get(f"{API}/org/tree").json()

    def find(nodes):
        for n in nodes:
            if n["id"] == u["id"] or find(n["children"]):
                return True
        return False
    assert find(tree)

    # moving a unit under its own child is rejected; archive keeps the row
    child = hr.post(f"{API}/org/units", json={"name_ar": "قسم فرعي", "parent_id": u["id"]}).json()
    assert err(hr.put(f"{API}/org/units/{u['id']}", json={"parent_id": child["id"]})) == "unit_cycle"
    assert hr.post(f"{API}/org/units/{u['id']}/archive", json={"reason": "دمج"}).status_code == 409  # active child
    assert hr.post(f"{API}/org/units/{child['id']}/archive", json={"reason": "دمج الوحدات"}).json()["status"] == "archived"
    assert hr.get(f"{API}/org/history", params={"at": date.today().isoformat()}).status_code == 200


def test_relations_reject_cycles_and_feed_chart_and_card(as_):
    hr = as_("hrmgr")
    ed, e1, e2, rv, pm = emp_id("ed"), emp_id("emp1"), emp_id("emp2"), emp_id("reviewer1"), emp_id("progmgr")
    # seed: emp1 -> progmgr -> ed (administrative_reporting); ed -> emp1 would close the loop
    r = hr.post(f"{API}/org/relations", json={"relation_type": "administrative_reporting", "party_a_id": ed, "party_b_id": e1})
    assert r.status_code == 409 and err(r) == "relation_cycle"
    r = hr.post(f"{API}/org/relations", json={"relation_type": "supervision", "party_a_id": e1, "party_b_id": e1})
    assert r.status_code == 422 and err(r) == "self_relation"
    # cycles are checked per relation type
    assert hr.post(f"{API}/org/relations", json={"relation_type": "functional_reporting", "party_a_id": e2, "party_b_id": rv}).status_code == 200
    r = hr.post(f"{API}/org/relations", json={"relation_type": "functional_reporting", "party_a_id": rv, "party_b_id": e2})
    assert err(r) == "relation_cycle"
    assert hr.post(f"{API}/org/relations", json={"relation_type": "coordination", "party_a_id": rv, "party_b_id": e2}).status_code == 200
    # a second direct manager needs explicit replacement
    r = hr.post(f"{API}/org/relations", json={"relation_type": "administrative_reporting", "party_a_id": e2, "party_b_id": rv})
    assert err(r) == "manager_exists"
    assert as_("emp1").post(f"{API}/org/relations", json={"relation_type": "coordination", "party_a_id": e1,
                                                         "party_b_id": e2}).status_code == 403

    chart = hr.get(f"{API}/org/chart", params={"relation_type": "administrative_reporting", "unit_id": unit_id("PROG")}).json()
    node = next(n for n in chart["nodes"] if n["id"] == e1)
    assert node["manager_id"] == pm and node["position_title"]

    card = as_("emp1").get(f"{API}/org/people/{e1}/card").json()
    assert card["direct_manager"]["id"] == pm and card["higher_manager"]["id"] == ed
    assert card["authorities"] is not None  # own card shows limits of authority
    pm_card = hr.get(f"{API}/org/people/{pm}/card").json()
    assert {s["id"] for s in pm_card["subordinates"]} >= {e1, e2}
    assert pm_card["authorities"]["approval"], "progmgr holds a demo approval authority"


def test_authority_draft_approve_and_self_approval_blocked(as_):
    sa, e1 = as_("superadmin"), as_("emp1")
    grant_approver(as_)
    ed = as_("ed")
    body = {"employee_id": emp_id("emp2"), "authority_type": "approval", "action_code": "request.procurement.approve",
            "action_label_ar": "اعتماد طلبات الشراء", "scope_org_unit_id": unit_id("PROG"), "limits": {"max_amount": 5000},
            "source_type": "delegation"}
    r = sa.post(f"{API}/authorities", json=body)
    assert r.status_code == 200, r.text
    a = r.json()
    assert a["status"] == "draft" and a["effective"] is False

    assert e1.post(f"{API}/authorities/{a['id']}/approve", json={"reason": "اعتماد", "source_ref": "قرار 5"}).status_code == 403
    assert ed.post(f"{API}/authorities/{a['id']}/approve", json={"reason": "اعتماد"}).status_code == 422  # source_ref required
    r = ed.post(f"{API}/authorities/{a['id']}/approve", json={"reason": "اعتماد التفويض", "source_ref": "قرار المدير التنفيذي 5/2026"})
    assert r.status_code == 200, r.text
    assert r.json()["status"] == "active" and r.json()["approved_by"] == user_id("ed")

    listing = as_("hrmgr").get(f"{API}/authorities", params={"employee_id": emp_id("emp2"), "status": "active"}).json()
    assert any(x["id"] == a["id"] for x in listing["items"])

    # an authority granted to the approver himself cannot be approved by him
    own = sa.post(f"{API}/authorities", json={**body, "employee_id": emp_id("ed"), "scope_org_unit_id": None}).json()
    r = ed.post(f"{API}/authorities/{own['id']}/approve", json={"reason": "اعتماد", "source_ref": "قرار 6"})
    assert r.status_code == 403 and err(r) == "self_approval"

    # editing an active authority sends it back to draft; revoke ends it
    r = sa.put(f"{API}/authorities/{a['id']}", json={"limits": {"max_amount": 10000}})
    assert r.json()["status"] == "draft"
    r = ed.post(f"{API}/authorities/{a['id']}/revoke", json={"reason": "انتهاء الحاجة"})
    assert r.json()["status"] == "revoked"


# -------------------------------------------------------------- employees -----
def test_sensitive_fields_masked_without_permission(as_):
    hr, e1 = as_("hrmgr"), as_("emp1")
    r = hr.post(f"{API}/employees", json={
        "employee_no": "T-1001", "full_name_ar": "موظف اختبار البيانات الحساسة", "national_id": "29001011234567",
        "birth_date": "1990-01-01", "address": "القاهرة", "emergency_contact": "01000000000",
        "primary_org_unit_id": unit_id("PROG"), "contract_type": "دائم"})
    assert r.status_code == 200, r.text
    eid = r.json()["id"]
    assert "national_id_enc" not in r.json() and "national_id_hash" not in r.json()

    masked = e1.get(f"{API}/employees/{eid}").json()
    assert masked["national_id"] == "••••4567" and masked["address"] == "••••" and masked["sensitive_visible"] is False

    full = hr.get(f"{API}/employees/{eid}").json()
    assert full["national_id"] == "29001011234567" and full["address"] == "القاهرة" and full["birth_date"] == "1990-01-01"
    logged = q(lambda db: db.execute(select(AuditLog).where(AuditLog.action == "employee.view_sensitive",
                                                            AuditLog.target_id == eid)).scalars().all())
    assert logged and all("29001011234567" not in str(x.new_values) for x in logged)

    dup = hr.post(f"{API}/employees", json={"employee_no": "T-1002", "full_name_ar": "مكرر", "national_id": "29001011234567"})
    assert dup.status_code == 409 and err(dup) == "duplicate_national_id"
    assert e1.put(f"{API}/employees/{eid}", json={"phone": "0123"}).status_code == 403
    found = hr.get(f"{API}/employees", params={"q": "29001011234567"}).json()
    assert [x["id"] for x in found["items"]] == [eid]
    assert e1.get(f"{API}/employees", params={"q": "29001011234567"}).json()["total"] == 0


def test_position_assignment_writes_history(as_):
    hr = as_("hrmgr")
    hrd = unit_id("HRD")
    emp = hr.post(f"{API}/employees", json={"employee_no": "T-2001", "full_name_ar": "موظف النقل", "primary_org_unit_id": unit_id("PROG"),
                                            "hire_date": (date.today() - timedelta(days=60)).isoformat()}).json()
    p1 = hr.post(f"{API}/org/positions", json={"org_unit_id": hrd, "title_ar": "أخصائي موارد بشرية", "admin_level": 4}).json()
    p2 = hr.post(f"{API}/org/positions", json={"org_unit_id": hrd, "title_ar": "رئيس قسم شؤون العاملين", "admin_level": 3}).json()
    assert p1["status"] == "draft"
    start = date.today() - timedelta(days=30)
    r = hr.post(f"{API}/employees/{emp['id']}/assign-position", json={"position_id": p1["id"], "start_date": start.isoformat()})
    assert r.status_code == 200, r.text
    assert r.json()["event_type"] == "transfer"
    r = hr.post(f"{API}/employees/{emp['id']}/assign-position", json={"position_id": p2["id"], "start_date": date.today().isoformat(),
                                                                      "source_ref": "قرار ترقية 3"})
    assert r.json()["event_type"] == "promotion"
    hist = hr.get(f"{API}/employees/{emp['id']}/history").json()
    assert [h["event_type"] for h in hist][:3] == ["promotion", "transfer", "hire"]
    eps = q(lambda db: db.execute(select(EmployeePosition).where(EmployeePosition.employee_id == emp["id"])
                                  .order_by(EmployeePosition.start_date)).scalars().all())
    assert len(eps) == 2 and eps[0].end_date == date.today() - timedelta(days=1) and eps[1].end_date is None
    assert hr.post(f"{API}/org/positions/{p2['id']}/archive", json={"reason": "إلغاء"}).status_code == 409  # occupied


# -------------------------------------------------------------------- leave ---
def _act_on_active_stages(request_id: str, actors: dict[str, str]) -> None:
    from app.core.context import Ctx, load_user_context
    from app.services import workflow as wf
    db = SessionLocal()
    try:
        stages = db.execute(select(WorkflowInstanceStage).where(WorkflowInstanceStage.request_id == request_id,
                                                                WorkflowInstanceStage.status == "active")).scalars().all()
        assert {s.stage_key for s in stages} == set(actors)
        for s in stages:
            actor = db.execute(select(User).where(User.username == actors[s.stage_key])).scalar_one()
            assert actor.id in wf.stage_assignees(db, s)
            ctx = load_user_context(Ctx(db=db, user=actor))
            wf.act(db, ctx, s.id, "reviewed", "موافق")
            ctx.commit()
    finally:
        db.close()


def _annual_used(employee_id: str, year: int) -> float:
    def f(db):
        lt = db.execute(select(LeaveType).where(LeaveType.code == "annual")).scalar_one()
        b = db.execute(select(LeaveBalance).where(LeaveBalance.employee_id == employee_id, LeaveBalance.leave_type_id == lt.id,
                                                  LeaveBalance.year == year)).scalar_one_or_none()
        return b.used_days if b else 0.0
    return q(f)


def test_leave_request_runs_through_parallel_reviews(as_):
    e1 = as_("emp1")
    annual = next(t for t in e1.get(f"{API}/hr/leave-types").json() if t["code"] == "annual")
    start = next_weekday(6, 7)  # a Sunday at least a week ahead
    end = start + timedelta(days=1)
    if end.year != start.year:
        start, end = start + timedelta(days=7), end + timedelta(days=7)
    before = _annual_used(emp_id("emp1"), start.year)

    weekend = next_weekday(4, 7)  # Friday + Saturday only
    r = e1.post(f"{API}/hr/leaves", json={"leave_type_id": annual["id"], "start_date": weekend.isoformat(),
                                          "end_date": (weekend + timedelta(days=1)).isoformat()})
    assert r.status_code == 422
    casual = next(t for t in e1.get(f"{API}/hr/leave-types").json() if t["code"] == "casual")  # 6 days a year
    r = e1.post(f"{API}/hr/leaves", json={"leave_type_id": casual["id"], "start_date": start.isoformat(),
                                          "end_date": (start + timedelta(days=11)).isoformat()})  # 10 working days
    assert r.status_code == 422

    r = e1.post(f"{API}/hr/leaves", json={"leave_type_id": annual["id"], "start_date": start.isoformat(),
                                          "end_date": end.isoformat(), "reason": "ظرف عائلي"})
    assert r.status_code == 200, r.text
    leave = r.json()
    assert leave["days"] == 2 and leave["status"] == "pending" and leave["request"]["request_number"].startswith("HR-")
    req = q(lambda db: db.get(Request, leave["request_id"]))
    assert req.source_entity_type == "leave" and req.source_entity_id == leave["id"] and req.status == "in_progress"

    overlap = e1.post(f"{API}/hr/leaves", json={"leave_type_id": annual["id"], "start_date": end.isoformat(), "end_date": end.isoformat()})
    assert overlap.status_code == 409 and err(overlap) == "leave_overlap"

    _act_on_active_stages(leave["request_id"], {"manager": "progmgr", "hr": "hrmgr"})

    done = e1.get(f"{API}/hr/leaves/{leave['id']}").json()
    assert done["status"] == "approved" and done["decided_by"]
    assert _annual_used(emp_id("emp1"), start.year) == before + 2
    assert q(lambda db: db.get(Request, leave["request_id"]).status) == "pending_closure"
    bal = e1.get(f"{API}/hr/leave-balances", params={"year": start.year}).json()
    assert next(b for b in bal["balances"] if b["code"] == "annual")["used_days"] == before + 2
    assert as_("emp2").get(f"{API}/hr/leave-balances", params={"employee_id": emp_id("emp1")}).status_code == 403

    # cancelling a pending leave cancels its request too
    later = start + timedelta(days=14)
    r = e1.post(f"{API}/hr/leaves", json={"leave_type_id": annual["id"], "start_date": later.isoformat(), "end_date": later.isoformat()})
    lv2 = r.json()
    r = e1.post(f"{API}/hr/leaves/{lv2['id']}/cancel", json={"reason": "تغيير الخطة"})
    assert r.status_code == 200 and r.json()["status"] == "cancelled"
    assert q(lambda db: db.get(Request, lv2["request_id"]).status) == "cancelled"
    assert q(lambda db: db.get(LeaveRequest, lv2["id"]).status) == "cancelled"


def test_attendance_performance_and_hr_report(as_):
    e1, pm, hr = as_("emp1"), as_("progmgr"), as_("hrmgr")
    assert e1.post(f"{API}/hr/attendance/check-in").status_code == 200
    assert e1.post(f"{API}/hr/attendance/check-in").status_code == 409
    assert e1.post(f"{API}/hr/attendance/check-out").status_code == 200
    summary = hr.get(f"{API}/hr/attendance/summary").json()
    me = next(x for x in summary["employees"] if x["employee_id"] == emp_id("emp1"))
    assert me["by_status"]["present"] == 1
    assert e1.get(f"{API}/hr/attendance/summary").status_code == 403
    assert e1.get(f"{API}/hr/attendance").json()["total"] >= 1  # own records only

    criteria = [{"key": "quality", "label": "جودة العمل", "weight": 60, "score": 80},
                {"key": "teamwork", "label": "العمل الجماعي", "weight": 40, "score": 90}]
    r = pm.post(f"{API}/hr/performance", json={"employee_id": emp_id("emp1"), "period_label": "2026", "criteria": criteria})
    assert r.status_code == 200, r.text
    rv = r.json()
    assert rv["overall_score"] == 84.0 and rv["status"] == "draft"
    assert e1.get(f"{API}/hr/performance/{rv['id']}").status_code == 404  # drafts are not visible to the employee
    assert pm.post(f"{API}/hr/performance", json={"employee_id": emp_id("archofc"), "period_label": "2026",
                                                  "criteria": criteria}).status_code == 403  # outside the manager's scope
    assert pm.post(f"{API}/hr/performance/{rv['id']}/submit").json()["status"] == "submitted"
    assert pm.post(f"{API}/hr/performance/{rv['id']}/acknowledge").status_code == 403
    assert e1.post(f"{API}/hr/performance/{rv['id']}/acknowledge").json()["status"] == "acknowledged"

    rep = hr.get(f"{API}/hr/reports/summary").json()
    assert rep["employees"]["total"] > 0 and rep["employees"]["by_unit"] and "by_status" in rep["leave"]
    assert e1.get(f"{API}/hr/reports/summary").status_code == 403


# --------------------------------------------------------- users and roles ----
def test_super_admin_role_requires_step_up(as_):
    sa, sysadm = as_("superadmin"), as_("sysadmin")
    target = user_id("sysadmin")
    sup = role_id("super_admin")
    r = sa.post(f"{API}/users/{target}/roles", json={"role_id": sup, "reason": "إضافة مدير أعلى"})
    assert r.status_code == 403 and err(r) in ("mfa_enrollment_required", "step_up_required")
    r = sysadm.post(f"{API}/users/{user_id('archmgr')}/roles", json={"role_id": sup, "reason": "تصعيد"})
    assert r.status_code == 403 and err(r) == "forbidden"
    # the super admin role itself cannot be edited without step-up
    r = sa.put(f"{API}/roles/{sup}/permissions", json={"permissions": ["users.view"]})
    assert r.status_code == 403 and err(r) in ("mfa_enrollment_required", "step_up_required")
    # nor can a protected account be reset / deactivated by an ordinary admin
    r = sysadm.post(f"{API}/users/{user_id('superadmin')}/status", json={"status": "inactive", "reason": "اختبار"})
    assert r.status_code == 403
    assert q(lambda db: db.get(User, user_id("superadmin")).status) == "active"


def test_user_cannot_change_own_roles(as_):
    sa, sysadm = as_("superadmin"), as_("sysadmin")
    r = sysadm.post(f"{API}/users/{user_id('sysadmin')}/roles", json={"role_id": role_id("archive_manager"), "reason": "ترقية ذاتية"})
    assert r.status_code == 403 and err(r) == "self_role_change"
    own = next(a for a in sa.get(f"{API}/users/{user_id('superadmin')}/roles").json() if a["role_code"] == "super_admin")
    r = sa.post(f"{API}/users/{user_id('superadmin')}/roles/{own['id']}/revoke", json={"reason": "اختبار"})
    assert r.status_code == 403 and err(r) == "self_role_change"
    # department-scoped assignment by an admin works and shows up for the user
    r = sysadm.post(f"{API}/users/{user_id('emp2')}/roles", json={"role_id": role_id("reviewer"), "scope": "department",
                                                                  "scope_org_unit_id": unit_id("PROG"), "reason": "مراجع فني"})
    assert r.status_code == 200, r.text
    assert r.json()["scope_unit_name"] and r.json()["active"]


def test_users_bulk_reset_and_roles_crud(as_, app):
    sa = as_("superadmin")
    pw = "Str0ng-Pass!word9"
    made = []
    for i in range(2):
        r = sa.post(f"{API}/users", json={"username": f"bulk{i}_{uuid.uuid4().hex[:5]}", "display_name": f"مستخدم {i}", "password": pw})
        assert r.status_code == 200, r.text
        assert r.json()["must_change_password"] is True and "password_hash" not in r.json()
        made.append(r.json())
    assert sa.post(f"{API}/users", json={"username": "weakpw", "display_name": "ضعيف", "password": "abc"}).status_code == 422

    missing = "0" * 26
    r = sa.post(f"{API}/users/bulk", json={"user_ids": [made[0]["id"], made[1]["id"], user_id("superadmin"), missing],
                                           "action": "deactivate", "reason": "انتهاء التعاقد"})
    assert r.status_code == 200, r.text
    res = {x["id"]: x for x in r.json()["results"]}
    assert res[made[0]["id"]]["ok"] and res[made[1]["id"]]["ok"]
    assert res[user_id("superadmin")]["error"]["code"] == "self_action"
    assert res[missing]["error"]["code"] == "not_found"
    assert r.json()["succeeded"] == 2 and r.json()["failed"] == 2
    assert q(lambda db: db.get(User, made[0]["id"]).status) == "inactive"

    # reactivate one, reset its password: the temporary password is returned once and forces a change
    assert sa.post(f"{API}/users/{made[0]['id']}/status", json={"status": "active", "reason": "إعادة تفعيل"}).json()["status"] == "active"
    r = sa.post(f"{API}/users/{made[0]['id']}/reset-password", json={"reason": "نسيان كلمة المرور"})
    assert r.status_code == 200
    tmp = r.json()["temporary_password"]
    c = TestClient(app)
    lr = c.post(f"{API}/auth/login", json={"username": made[0]["username"], "password": tmp})
    assert lr.status_code == 200 and lr.json()["must_change_password"] is True

    # roles: unknown codes rejected, permission builder grouped, delete only when unassigned
    assert sa.post(f"{API}/roles", json={"code": "bad_role", "name_ar": "دور", "name_en": "Role",
                                         "permissions": ["nope.perm"]}).status_code == 422
    role = sa.post(f"{API}/roles", json={"code": f"custom_{uuid.uuid4().hex[:6]}", "name_ar": "دور مخصص", "name_en": "Custom",
                                         "permissions": ["org.view"]}).json()
    r = sa.put(f"{API}/roles/{role['id']}/permissions", json={"permissions": ["org.view", "employees.view", "reports.view"]})
    assert r.status_code == 200 and r.json()["added"] == ["employees.view", "reports.view"]
    groups = sa.get(f"{API}/permissions").json()
    assert {"users", "roles", "hr"} <= {g["category"] for g in groups}
    listed = next(x for x in sa.get(f"{API}/roles").json() if x["id"] == role["id"])
    assert listed["permission_count"] == 3 and listed["user_count"] == 0
    a = sa.post(f"{API}/users/{made[1]['id']}/roles", json={"role_id": role["id"], "reason": "اختبار"}).json()
    assert err(sa.delete(f"{API}/roles/{role['id']}")) == "role_in_use"
    assert sa.post(f"{API}/users/{made[1]['id']}/roles/{a['id']}/revoke", json={"reason": "سحب"}).status_code == 200
    assert sa.delete(f"{API}/roles/{role['id']}").status_code == 200
    assert err(sa.delete(f"{API}/roles/{role_id('viewer')}")) == "system_role"
    users = sa.get(f"{API}/users", params={"q": "bulk", "status": "inactive"}).json()
    assert users["total"] >= 1 and all("password_hash" not in u and "mfa_secret_enc" not in u for u in users["items"])


def test_remaining_endpoints_smoke(as_):
    import io

    import pymupdf
    from PIL import Image

    hr, sa, e1 = as_("hrmgr"), as_("superadmin"), as_("emp1")
    prog, arch = unit_id("PROG"), unit_id("ARCH")
    for path in ("/org/units", "/org/positions", "/org/relations", "/org/department-relations", "/org/responsibilities",
                 f"/org/units/{prog}", "/hr/leave-types", "/hr/leaves", "/hr/attendance", "/hr/performance", "/employees",
                 f"/employees/{emp_id('emp1')}/positions", f"/employees/{emp_id('emp1')}/history"):
        assert hr.get(f"{API}{path}").status_code == 200, path
    for path in ("/users", f"/users/{user_id('emp1')}", f"/users/{user_id('emp1')}/sessions", "/roles",
                 f"/roles/{role_id('employee')}", f"/users/{user_id('emp1')}/roles"):
        assert sa.get(f"{API}{path}").status_code == 200, path
    assert e1.get(f"{API}/users").status_code == 403 and e1.get(f"{API}/roles").status_code == 403

    # department relations + responsibilities
    dr = hr.post(f"{API}/org/department-relations", json={"unit_a_id": prog, "unit_b_id": arch, "relation_type": "service_provider",
                                                          "description": "الأرشفة لبرامج الإدارة", "communication_mode": "direct"})
    assert dr.status_code == 200, dr.text
    assert hr.post(f"{API}/org/department-relations", json={"unit_a_id": arch, "unit_b_id": prog,
                                                            "relation_type": "service_provider"}).status_code == 409
    assert hr.put(f"{API}/org/department-relations/{dr.json()['id']}", json={"communication_mode": "via_hierarchy"}).status_code == 200
    rs = hr.post(f"{API}/org/responsibilities", json={"owner_type": "org_unit", "owner_id": prog, "title": "إعداد خطط البرامج",
                                                      "shared_with_unit_id": arch})
    assert rs.status_code == 200, rs.text
    page = hr.get(f"{API}/org/units/{prog}").json()
    assert page["department_relations"] and page["shared_responsibilities"]
    card = hr.get(f"{API}/org/people/{emp_id('emp1')}/card").json()
    assert any(d["other_unit"]["id"] == arch for d in card["departments"])
    assert hr.delete(f"{API}/org/responsibilities/{rs.json()['id']}").status_code == 200
    assert hr.delete(f"{API}/org/department-relations/{dr.json()['id']}").status_code == 200

    # photo (images only) + streaming requires a session
    emp = hr.post(f"{API}/employees", json={"employee_no": "T-3001", "full_name_ar": "موظف الصورة", "primary_org_unit_id": prog}).json()
    buf = io.BytesIO()
    Image.new("RGB", (32, 32), (200, 120, 40)).save(buf, "PNG")
    r = hr.post(f"{API}/employees/{emp['id']}/photo", files={"file": ("me.png", buf.getvalue(), "image/png")})
    assert r.status_code == 200, r.text
    assert hr.post(f"{API}/employees/{emp['id']}/photo", files={"file": ("cv.txt", b"hello", "text/plain")}).status_code == 422
    ph = e1.get(f"{API}/employees/{emp['id']}/photo")
    assert ph.status_code == 200 and ph.headers["content-type"] == "image/png"
    from app.main import app as _app
    assert TestClient(_app).get(f"{API}/employees/{emp['id']}/photo").status_code == 401

    # employee documents: link an archive document, list only visible ones
    d = pymupdf.open()
    d.new_page().insert_text((72, 72), "Employment contract", fontsize=14)
    pdf = d.tobytes()
    d.close()
    types = hr.get(f"{API}/document-types").json()
    hr_type = next(t for t in types if t["code"] == "hr_document")
    up = hr.post(f"{API}/documents", files={"file": ("contract.pdf", pdf, "application/pdf")},
                 data={"title": "عقد عمل", "document_type_id": hr_type["id"], "department_id": unit_id("HRD")})
    assert up.status_code == 200, up.text
    link = hr.post(f"{API}/employees/{emp['id']}/documents", json={"document_id": up.json()["id"], "kind": "contract"})
    assert link.status_code == 200, link.text
    assert [x["document"]["id"] for x in hr.get(f"{API}/employees/{emp['id']}/documents").json()] == [up.json()["id"]]
    assert e1.get(f"{API}/employees/{emp['id']}/documents").json() == []  # confidential HR document is outside emp1's scope
    assert e1.post(f"{API}/employees/{emp['id']}/documents", json={"document_id": up.json()["id"]}).status_code == 403

    # manual attendance, balance adjustment, user update / employee link / sessions
    r = hr.post(f"{API}/hr/attendance", json={"employee_id": emp["id"], "work_date": date.today().isoformat(), "status": "remote"})
    assert r.status_code == 200, r.text
    lt = next(t for t in hr.get(f"{API}/hr/leave-types").json() if t["code"] == "annual")
    r = hr.put(f"{API}/hr/leave-balances", json={"employee_id": emp["id"], "leave_type_id": lt["id"], "year": date.today().year,
                                                 "entitled_days": 15, "adjusted_days": 2, "reason": "تعيين جديد"})
    assert r.status_code == 200 and r.json()["available_days"] == 17
    u = sa.post(f"{API}/users", json={"username": f"photo_{uuid.uuid4().hex[:5]}", "display_name": "حساب موظف الصورة"}).json()
    assert u["temporary_password"]
    assert sa.post(f"{API}/users/{u['id']}/employee", json={"employee_id": emp["id"]}).json()["employee_id"] == emp["id"]
    assert sa.post(f"{API}/users/{user_id('emp2')}/employee", json={"employee_id": emp["id"]}).status_code == 409
    assert sa.put(f"{API}/users/{u['id']}", json={"display_name": "اسم معدل"}).json()["display_name"] == "اسم معدل"
    assert sa.put(f"{API}/users/{user_id('superadmin')}", json={"clearance_level_id": None}).status_code in (403, 422)
    assert sa.post(f"{API}/users/{user_id('emp2')}/sessions/revoke-all", json={"reason": "اختبار"}).status_code == 200
    assert sa.put(f"{API}/roles/{role_id('viewer')}", json={"description": "مطلع على الهيكل"}).status_code == 200
