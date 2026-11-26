"""Reference data + clearly-labelled demo data.

* Reference data (permissions, roles, confidentiality levels, document types, workflows,
  request types, numbering templates) is needed for the system to run; every item that the
  institution must approve is stored with status pending_approval / draft.
* Organisation: only the five governance bodies published on nacdw.org/structure.html are
  created (status pending_approval). Departments, people, authorities and leave rules below
  are DEMO records (is_demo=True, names suffixed "(تجريبي)") so the flows can be exercised
  until the official structure is entered and approved.
* Demo passwords come from EIMS_DEMO_PASSWORD or are generated and written to
  instance/DEMO_CREDENTIALS.txt (git-ignored). They are never printed.
"""
from __future__ import annotations

import os
import secrets
import string
from datetime import date
from pathlib import Path

from sqlalchemy import func, select

from .config import settings
from .core.catalog import DEFAULT_ROLES, PERMISSIONS
from .core.security import hash_password
from .db import SessionLocal
from .models import (Authority, ConfidentialityLevel, CoverTemplate, DocumentCategory, DocumentType, Employee,
                     EmployeeHistory, EmployeePosition, LeaveBalance, LeaveType, NumberingSequence, OrgRelation, OrgUnit, Permission,
                     Position, RequestType, RetentionPolicy, Role, RolePermission, User, UserRole, Workflow,
                     WorkflowVersion, utcnow)
from .core.numbering import DEFAULT_SEQUENCES
from .services.documents import DEFAULT_COVER_CONFIG

LEVELS = [
    # code, ar, en, rank, color, metadata_visibility, original_access, watermark, dl, print, mfa, cover_subject
    ("public", "عام", "Public", 1, "#3B8A5A", "all", "role", False, True, True, False, True),
    ("internal", "داخلي", "Internal", 2, "#2F6FB0", "all", "role", False, True, True, False, True),
    ("confidential", "سري", "Confidential", 3, "#C47A12", "department", "department", True, True, True, False, True),
    ("restricted", "سري للغاية / مقيد", "Restricted", 4, "#B3261E", "restricted", "grant", True, False, False, True, False),
]
CATEGORIES = [
    ("correspondence", "المراسلات", "Correspondence"), ("governance", "الحوكمة والقرارات", "Governance"),
    ("legal", "الشؤون القانونية", "Legal"), ("hr", "الموارد البشرية", "HR"), ("finance", "الشؤون المالية", "Finance"),
    ("admin", "الشؤون الإدارية", "Administration"), ("reports", "التقارير", "Reports"),
]
DOC_TYPES = [
    # code, ar, en, category, default level, applies_to
    ("incoming_letter", "خطاب وارد", "Incoming letter", "correspondence", "internal", ["incoming"]),
    ("outgoing_letter", "خطاب صادر", "Outgoing letter", "correspondence", "internal", ["outgoing"]),
    ("internal_letter", "خطاب داخلي", "Internal letter", "correspondence", "internal", ["internal"]),
    ("external_letter", "خطاب خارجي", "External letter", "correspondence", "internal", ["incoming", "outgoing"]),
    ("report", "تقرير", "Report", "reports", "internal", ["general", "incoming", "outgoing"]),
    ("law", "قانون / لائحة", "Law / regulation", "legal", "public", ["general", "incoming"]),
    ("decision", "قرار", "Decision", "governance", "internal", ["general", "incoming", "outgoing"]),
    ("memo", "مذكرة", "Memo", "admin", "internal", ["general", "internal", "outgoing"]),
    ("minutes", "محضر اجتماع", "Meeting minutes", "governance", "confidential", ["general"]),
    ("agreement", "اتفاقية", "Agreement", "legal", "confidential", ["general", "incoming", "outgoing"]),
    ("contract", "عقد", "Contract", "legal", "confidential", ["general", "hr"]),
    ("delegation", "تفويض", "Delegation", "governance", "confidential", ["general", "hr"]),
    ("administrative", "مستند إداري", "Administrative document", "admin", "internal", ["general"]),
    ("hr_document", "مستند موارد بشرية", "HR document", "hr", "confidential", ["hr"]),
    ("legal_document", "مستند قانوني", "Legal document", "legal", "confidential", ["general"]),
    ("financial_document", "مستند مالي", "Financial document", "finance", "confidential", ["general"]),
    ("attachment", "مرفق", "Attachment", "correspondence", "internal", ["incoming", "outgoing", "internal", "general"]),
    ("delivery_receipt", "إيصال استلام", "Delivery receipt", "correspondence", "internal", ["outgoing"]),
]
RETENTION = [
    ("permanent", "حفظ دائم", None, "keep_permanently"),
    ("ten_years_review", "10 سنوات ثم مراجعة", 10, "review"),
    ("five_years_dispose", "5 سنوات ثم إتلاف بموافقة", 5, "dispose_with_approval"),
]

ST = lambda key, ar, kind, assignee, sla=None, **kw: {"key": key, "name_ar": ar, "kind": kind, "assignee": assignee, "sla_hours": sla, **kw}  # noqa: E731

WORKFLOWS = {
    # Only the Super Admin (who is the Executive Director) sends outgoing letters directly; everyone else's letter
    # becomes a request that he approves (send) or returns/rejects. On approval the letter is issued and numbered.
    "wf_outgoing": ("مسار الخطاب الصادر", "Outgoing letter workflow", [
        ST("draft", "إعداد الخطاب", "task", {"mode": "request_owner"}, 24, name_en="Letter preparation"),
        ST("executive", "موافقة المدير التنفيذي على الإرسال", "executive_approval",
           {"mode": "role", "roles": ["super_admin", "executive_director"]}, 48, rework_to="draft", name_en="Executive approval to send"),
        ST("issue", "الإصدار والترقيم", "issuance", {"mode": "role", "role": "archive_officer"}, 8, rework_to="draft", name_en="Issue & numbering"),
        ST("dispatch", "الإرسال ومتابعة التسليم", "dispatch", {"mode": "role", "role": "archive_officer"}, 48, name_en="Dispatch & delivery"),
        ST("archive", "الأرشفة", "archive", {"mode": "role", "role": "archive_officer"}, 24, name_en="Archiving"),
    ]),
    # decisions / reports prepared by anyone but the Executive Director are issued only with his approval
    "wf_exec_doc": ("مسار اعتماد إصدار مستند", "Document issue approval", [
        ST("executive", "اعتماد المدير التنفيذي للإصدار", "executive_approval",
           {"mode": "role", "roles": ["super_admin", "executive_director"]}, 48, name_en="Executive approval to issue"),
    ]),
    "wf_incoming": ("مسار الخطاب الوارد", "Incoming letter workflow", [
        ST("route", "توجيه الخطاب للمختص", "task", {"mode": "department_manager"}, 8, name_en="Routing"),
        ST("process", "دراسة الخطاب واتخاذ الإجراء المطلوب", "task", {"mode": "request_owner"}, 72, name_en="Processing"),
        ST("review", "مراجعة الإجراء", "review", {"mode": "department_manager"}, 24, rework_to="process", name_en="Review",
           condition={"field": "custom.requires_review", "op": "truthy"}),
        ST("archive", "الأرشفة", "archive", {"mode": "role", "role": "archive_officer"}, 24, name_en="Archiving"),
    ]),
    "wf_general": ("مسار الطلب الإداري", "Administrative request workflow", [
        ST("prepare", "إعداد الطلب والمستندات", "task", {"mode": "request_owner"}, 48, name_en="Preparation"),
        ST("review", "مراجعة مدير الإدارة", "review", {"mode": "department_manager"}, 48, rework_to="prepare", name_en="Review"),
        ST("approve", "الاعتماد", "approval", {"mode": "authority", "action": "request.administrative.approve"}, 48,
           authority_action="request.administrative.approve", rework_to="prepare", name_en="Approval",
           condition={"field": "priority", "op": "in", "value": ["high", "urgent"]}),
    ]),
    "wf_doc_review": ("مسار مراجعة مستند", "Document review workflow", [
        ST("prepare", "تجهيز المستند", "task", {"mode": "request_owner"}, 24, name_en="Preparation"),
        ST("review", "المراجعة الفنية", "review", {"mode": "role", "role": "reviewer", "scope": "request_department"}, 48,
           rework_to="prepare", name_en="Technical review"),
        ST("approve", "اعتماد مدير الإدارة", "approval", {"mode": "department_manager"}, 48, rework_to="prepare", name_en="Manager approval"),
    ]),
    "wf_leave": ("مسار طلب الإجازة", "Leave request workflow", [
        {"key": "approvals", "join": "all", "parallel": [
            ST("manager", "موافقة الرئيس المباشر", "review", {"mode": "direct_manager"}, 24, name_en="Direct manager"),
            ST("hr", "مراجعة الموارد البشرية", "review", {"mode": "role", "role": "hr_manager"}, 24, name_en="HR review"),
        ]},
    ]),
}

UPGRADE_FROM = {"wf_outgoing": ["draft", "review", "executive", "issue", "dispatch", "archive"]}

REQUEST_TYPES = [
    # code, ar, en, category, workflow, numbering, closure rules, fields
    ("outgoing_letter", "طلب إصدار خطاب صادر", "Outgoing letter request", "letter", "wf_outgoing", "REQ",
     {"require_letter_issued": True, "require_dispatch": True, "require_delivery_proof": True, "require_archive": True},
     [{"key": "requires_executive", "label_ar": "يتطلب اعتماد المدير التنفيذي", "type": "checkbox"}]),
    ("incoming_letter", "معالجة خطاب وارد", "Incoming letter processing", "correspondence", "wf_incoming", "REQ",
     {"require_archive": True}, [{"key": "requires_review", "label_ar": "يتطلب مراجعة قبل الإغلاق", "type": "checkbox"}]),
    ("administrative", "طلب إداري", "Administrative request", "administrative", "wf_general", "REQ", {}, []),
    ("document_issue", "اعتماد إصدار مستند", "Document issue approval", "governance", "wf_exec_doc", "REQ", {}, []),
    ("procurement", "طلب شراء", "Purchase request", "procurement", "wf_general", "REQ", {},
     [{"key": "estimated_amount", "label_ar": "القيمة التقديرية", "type": "number"}]),
    ("document_review", "طلب مراجعة مستند", "Document review request", "review", "wf_doc_review", "REQ", {}, []),
    ("internal_action", "طلب إجراء داخلي", "Internal action", "internal", "wf_general", "REQ", {}, []),
    ("hr_leave", "طلب إجازة", "Leave request", "hr", "wf_leave", "HR", {}, []),
    ("hr_request", "طلب موارد بشرية", "HR request", "hr", "wf_general", "HR", {}, []),
]


def _demo_password() -> str:
    pw = os.environ.get("EIMS_DEMO_PASSWORD")
    if pw:
        return pw
    alphabet = string.ascii_letters + string.digits
    return "".join(secrets.choice(alphabet) for _ in range(10)) + "#" + secrets.choice("ABCDEFGHJK") + str(secrets.randbelow(10))


def seed_reference(db) -> None:
    existing = {p.code for p in db.execute(select(Permission)).scalars()}
    new_codes = set()
    for code, cat, ar, en, sens in PERMISSIONS:
        if code not in existing:
            db.add(Permission(code=code, category=cat, name_ar=ar, name_en=en, is_sensitive=sens))
            new_codes.add(code)
    db.flush()
    for code, (ar, en, mfa, prot, perms) in DEFAULT_ROLES.items():
        r = db.execute(select(Role).where(Role.code == code)).scalar_one_or_none()
        if r is not None and existing:
            # a permission introduced by an upgrade goes to the default roles that list it (once, when it first appears)
            for p in sorted(new_codes & set(perms)):
                db.add(RolePermission(role_id=r.id, permission_code=p))
            continue
        if r is None:
            r = Role(code=code, name_ar=ar, name_en=en, is_system=True, is_protected=prot, requires_mfa=mfa,
                     description="دور مقترح قابل للتعديل")
            db.add(r)
            db.flush()
            for p in sorted(set(perms)):
                db.add(RolePermission(role_id=r.id, permission_code=p))
    levels = {}
    for code, ar, en, rank, color, mv, oa, wm, dl, pr, mfa, cs in LEVELS:
        lv = db.execute(select(ConfidentialityLevel).where(ConfidentialityLevel.code == code)).scalar_one_or_none()
        if lv is None:
            lv = ConfidentialityLevel(code=code, name_ar=ar, name_en=en, rank=rank, color=color, metadata_visibility=mv,
                                      original_access=oa, watermark=wm, allow_download=dl, allow_print=pr, require_mfa=mfa,
                                      cover_shows_subject=cs, is_system=True)
            db.add(lv)
            db.flush()
        levels[code] = lv
    cats = {}
    for code, ar, en in CATEGORIES:
        c = db.execute(select(DocumentCategory).where(DocumentCategory.code == code)).scalar_one_or_none()
        if c is None:
            c = DocumentCategory(code=code, name_ar=ar, name_en=en)
            db.add(c)
            db.flush()
        cats[code] = c
    rets = {}
    for code, ar, years, after in RETENTION:
        r = db.execute(select(RetentionPolicy).where(RetentionPolicy.code == code)).scalar_one_or_none()
        if r is None:
            r = RetentionPolicy(code=code, name_ar=ar, retain_years=years, after_action=after, status="pending_approval",
                                description="سياسة مقترحة — تتطلب اعتماد المؤسسة")
            db.add(r)
            db.flush()
        rets[code] = r
    for code, ar, en, cat, lvl, applies in DOC_TYPES:
        if not db.execute(select(DocumentType).where(DocumentType.code == code)).first():
            db.add(DocumentType(code=code, name_ar=ar, name_en=en, category_id=cats[cat].id,
                                default_confidentiality_id=levels[lvl].id, retention_policy_id=rets["ten_years_review"].id,
                                requires_cover=code not in ("attachment", "delivery_receipt"), applies_to=applies, is_system=True))
    for key, (name, prefix, pattern, pad, reset) in DEFAULT_SEQUENCES.items():
        if not db.execute(select(NumberingSequence).where(NumberingSequence.key == key, NumberingSequence.is_template.is_(True))).first():
            db.add(NumberingSequence(key=key, name_ar=name, prefix=prefix, pattern=pattern, padding=pad, reset_yearly=reset,
                                     is_template=True, period="template", status="pending_approval"))
    if not db.execute(select(CoverTemplate)).first():
        db.add(CoverTemplate(name="القالب الافتراضي", is_default=True, config=DEFAULT_COVER_CONFIG))
    wfs = {}
    for code, (ar, en, steps) in WORKFLOWS.items():
        w = db.execute(select(Workflow).where(Workflow.code == code)).scalar_one_or_none()
        if w is None:
            w = Workflow(code=code, name_ar=ar, name_en=en, description="مسار مقترح — يمكن تعديله من منشئ مسارات العمل")
            db.add(w)
            db.flush()
            v = WorkflowVersion(workflow_id=w.id, version_no=1, definition={"steps": steps}, status="active",
                                change_note="الإصدار الأول (مقترح)", published_at=utcnow())
            db.add(v)
            db.flush()
            w.active_version_id = v.id
        else:
            cur = db.get(WorkflowVersion, w.active_version_id) if w.active_version_id else None
            keys = [st.get("key") for step in ((cur.definition or {}).get("steps") or []) for st in (step.get("parallel") or [step])] if cur else []
            new_keys = [st.get("key") for step in steps for st in (step.get("parallel") or [step])]
            if code in UPGRADE_FROM and keys == UPGRADE_FROM[code] and keys != new_keys:
                n = (db.execute(select(func.max(WorkflowVersion.version_no)).where(WorkflowVersion.workflow_id == w.id)).scalar() or 0) + 1
                if cur:
                    cur.status = "retired"
                v = WorkflowVersion(workflow_id=w.id, version_no=n, definition={"steps": steps}, status="active",
                                    change_note="الصادر: موافقة المدير التنفيذي (مدير النظام الأعلى) على إرسال كل خطاب، ثم الإصدار والترقيم تلقائيًا",
                                    published_at=utcnow())
                db.add(v)
                db.flush()
                w.active_version_id = v.id
        wfs[code] = w
    for code, ar, en, cat, wf_code, numkey, rules, fields in REQUEST_TYPES:
        if not db.execute(select(RequestType).where(RequestType.code == code)).first():
            db.add(RequestType(code=code, name_ar=ar, name_en=en, category=cat, workflow_id=wfs[wf_code].id,
                               numbering_key=numkey, closure_rules=rules, fields_schema=fields, is_system=True))
    db.flush()


PUBLIC_BODIES = [
    # code, name, type, parent code
    ("GA", "الجمعية العامة", "general_assembly", None),
    ("BOT", "مجلس الأمناء", "board", "GA"),
    ("BOTC", "لجان مجلس الأمناء", "board_committee", "BOT"),
    ("EXO", "المكتب التنفيذي", "executive_office", None),
    ("SEC", "الأمانة الفنية", "secretariat", None),
]
DEMO_UNITS = [
    ("EXEC", "مكتب المدير التنفيذي (تجريبي)", "department", "EXO"),
    ("ARCH", "إدارة الأرشيف والمراسلات (تجريبي)", "department", "SEC"),
    ("HRD", "إدارة الموارد البشرية (تجريبي)", "department", "SEC"),
    ("PROG", "إدارة البرامج (تجريبي)", "department", "SEC"),
    ("ITD", "إدارة تقنية المعلومات (تجريبي)", "department", "SEC"),
]
# username, display, unit, position title, is_manager, roles[(code, scope_unit or None)], clearance, manager username
DEMO_USERS = [
    ("superadmin", "المدير التنفيذي", "ITD", "مسؤول المنظومة", False, [("super_admin", None)], "internal", None),
    ("sysadmin", "مسؤول النظام (تجريبي)", "ITD", "مدير تقنية المعلومات", True, [("system_admin", None), ("employee", "ITD")], "internal", "ed"),
    ("ed", "المدير التنفيذي (تجريبي)", "EXEC", "المدير التنفيذي", True, [("executive_director", None)], "restricted", None),
    ("archmgr", "مدير الأرشيف (تجريبي)", "ARCH", "مدير الأرشيف والمراسلات", True, [("archive_manager", None)], "restricted", "ed"),
    ("archofc", "موظف الأرشيف (تجريبي)", "ARCH", "مسؤول تسجيل المراسلات", False, [("archive_officer", None)], "confidential", "archmgr"),
    ("hrmgr", "مدير الموارد البشرية (تجريبي)", "HRD", "مدير الموارد البشرية", True, [("hr_manager", None)], "confidential", "ed"),
    ("progmgr", "مدير إدارة البرامج (تجريبي)", "PROG", "مدير إدارة البرامج", True, [("department_manager", "PROG")], "confidential", "ed"),
    ("reviewer1", "مراجع فني (تجريبي)", "PROG", "مراجع فني", False, [("reviewer", "PROG"), ("employee", "PROG")], "internal", "progmgr"),
    ("emp1", "موظف برامج 1 (تجريبي)", "PROG", "أخصائي برامج", False, [("employee", "PROG")], "internal", "progmgr"),
    ("emp2", "موظف برامج 2 (تجريبي)", "PROG", "أخصائي برامج", False, [("employee", "PROG")], "internal", "progmgr"),
]
DEMO_AUTHORITIES = [
    # username, type, action, scope unit, limits, label
    ("ed", "approval", "letter.outgoing.approve", None, {}, "اعتماد الخطابات الصادرة"),
    ("ed", "approval", "request.*", None, {}, "اعتماد الطلبات على مستوى المؤسسة"),
    ("ed", "approval", "access.document.approve", None, {}, "الموافقة على الوصول للمستندات"),
    ("progmgr", "approval", "request.administrative.approve", "PROG", {"max_confidentiality_rank": 3}, "اعتماد الطلبات الإدارية للإدارة"),
    ("archmgr", "execution", "letter.outgoing.issue", None, {}, "الإصدار الرسمي وترقيم الصادر"),
]


def seed_demo(db) -> str | None:
    if db.execute(select(User).where(User.username == "superadmin")).first():
        return None
    levels = {lv.code: lv for lv in db.execute(select(ConfidentialityLevel)).scalars()}
    roles = {r.code: r for r in db.execute(select(Role)).scalars()}
    units: dict[str, OrgUnit] = {}
    for i, (code, name, utype, parent) in enumerate(PUBLIC_BODIES):
        u = OrgUnit(code=code, name_ar=name, unit_type=utype, parent_id=units[parent].id if parent else None,
                    status="pending_approval", sort_order=i,
                    source_note="مصدر الاسم: الموقع الرسمي nacdw.org/structure.html — التبعية والتفاصيل الداخلية تتطلب اعتماد المؤسسة")
        db.add(u)
        db.flush()
        units[code] = u
    for i, (code, name, utype, parent) in enumerate(DEMO_UNITS):
        u = OrgUnit(code=code, name_ar=name, unit_type=utype, parent_id=units[parent].id, status="draft", is_demo=True,
                    sort_order=10 + i, source_note="وحدة تجريبية للاختبار — تُستبدل بالهيكل المعتمد")
        db.add(u)
        db.flush()
        units[code] = u
    password = _demo_password()
    pw_hash = hash_password(password)
    users: dict[str, User] = {}
    emps: dict[str, Employee] = {}
    today = date.today()
    for n, (uname, display, ucode, title, is_mgr, uroles, clearance, _mgr) in enumerate(DEMO_USERS, start=1):
        unit = units[ucode]
        pos = Position(org_unit_id=unit.id, title_ar=title, admin_level=2 if is_mgr else 4, is_manager=is_mgr, status="draft", is_demo=True)
        db.add(pos)
        db.flush()
        emp = Employee(employee_no=f"DEMO-{n:03d}", full_name_ar=display, employment_status="active", hire_date=date(today.year, 1, 1),
                       contract_type="تجريبي", primary_org_unit_id=unit.id, primary_position_id=pos.id, is_demo=True,
                       work_location="—")
        db.add(emp)
        db.flush()
        db.add(EmployeePosition(employee_id=emp.id, position_id=pos.id, org_unit_id=unit.id, start_date=date(today.year, 1, 1),
                                source_ref="بيانات تجريبية"))
        db.add(EmployeeHistory(employee_id=emp.id, event_type="hire", title=f"التعيين — {title} (تجريبي)",
                               details={"unit": unit.name_ar, "position": title}, effective_date=date(today.year, 1, 1)))
        if is_mgr:
            unit.manager_employee_id = emp.id
        u = User(username=uname, display_name=display, email=None, password_hash=pw_hash, status="active",
                 must_change_password=False, clearance_level_id=levels[clearance].id, employee_id=emp.id, is_demo=True,
                 password_changed_at=utcnow())
        db.add(u)
        db.flush()
        for rcode, scope_unit in uroles:
            db.add(UserRole(user_id=u.id, role_id=roles[rcode].id, scope="department" if scope_unit else "global",
                            scope_org_unit_id=units[scope_unit].id if scope_unit else None, reason="بيانات تجريبية"))
        users[uname], emps[uname] = u, emp
    for uname, *_rest, mgr in DEMO_USERS:
        if mgr:
            db.add(OrgRelation(relation_type="administrative_reporting", party_a_id=emps[uname].id, party_b_id=emps[mgr].id,
                               source_type="structure", source_ref="بيانات تجريبية", status="active", start_date=date(today.year, 1, 1)))
    for uname, atype, action, scope, limits, label in DEMO_AUTHORITIES:
        db.add(Authority(employee_id=emps[uname].id, authority_type=atype, action_code=action, action_label_ar=label,
                         scope_org_unit_id=units[scope].id if scope else None, limits=limits, source_type="decision",
                         source_ref="تجريبي — يتطلب قرارًا معتمدًا", status="active", start_date=date(today.year, 1, 1),
                         notes="سلطة تجريبية لاختبار مسارات الاعتماد"))
    lt_annual = LeaveType(code="annual", name_ar="إجازة اعتيادية (تجريبي)", annual_days=21, is_demo=True)
    lt_sick = LeaveType(code="sick", name_ar="إجازة مرضية (تجريبي)", annual_days=0, requires_balance=False, is_demo=True)
    lt_casual = LeaveType(code="casual", name_ar="إجازة عارضة (تجريبي)", annual_days=6, is_demo=True)
    db.add_all([lt_annual, lt_sick, lt_casual])
    db.flush()
    for e in emps.values():
        db.add(LeaveBalance(employee_id=e.id, leave_type_id=lt_annual.id, year=today.year, entitled_days=21))
        db.add(LeaveBalance(employee_id=e.id, leave_type_id=lt_casual.id, year=today.year, entitled_days=6))
    db.flush()
    cred = settings.instance_dir / "DEMO_CREDENTIALS.txt"
    lines = ["بيانات الدخول التجريبية (للاختبار المحلي فقط — لا تستخدم في الإنتاج)", f"كلمة المرور لكل الحسابات: {password}", ""]
    lines += [f"{u[0]:<12} {u[1]}" for u in DEMO_USERS]
    cred.write_text("\n".join(lines), encoding="utf-8")
    return str(cred)


BRANDING_LOGO = Path(__file__).resolve().parents[2] / "branding" / "nacdw-logo.png"


def seed_branding(db) -> bool:
    """Install the official logo (branding/nacdw-logo.png, from nacdw.org) unless a logo was already set."""
    from .core import files as fstore
    from .models import SystemSetting
    if not BRANDING_LOGO.exists() or db.get(SystemSetting, "logo_file_id"):
        return False
    sf = fstore.intake(db, BRANDING_LOGO.name, BRANDING_LOGO.read_bytes(), None)
    db.add(SystemSetting(key="logo_file_id", value=sf.id))
    db.flush()
    return True


def run(demo: bool = True) -> str | None:
    db = SessionLocal()
    try:
        seed_reference(db)
        seed_branding(db)
        path = seed_demo(db) if demo else None
        db.commit()
        return path
    finally:
        db.close()
