"""Generate docs/ERD.md (Mermaid, from SQLAlchemy metadata) and docs/PERMISSIONS.md (from the catalogue).

Run:  python scripts/gen_docs.py   (from backend/)
"""
from __future__ import annotations

import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
os.environ.setdefault("EIMS_INSTANCE_DIR", str(Path(__file__).resolve().parents[2] / ".scratch" / "docs-inst"))

from app.core.catalog import DEFAULT_ROLES, PERMISSIONS  # noqa: E402
from app.models import Base  # noqa: E402

DOCS = Path(__file__).resolve().parents[2] / "docs"

GROUPS = {
    "الهوية والصلاحيات": ["users", "roles", "permissions", "role_permissions", "user_roles", "user_sessions", "api_clients"],
    "الهيكل التنظيمي والسلطات": ["org_units", "positions", "employees", "employee_positions", "employee_history", "org_relations",
                                 "authorities", "department_relations", "responsibilities"],
    "الموارد البشرية": ["attendance", "leave_types", "leave_balances", "leave_requests", "performance_reviews", "employee_documents"],
    "الأرشيف والمستندات": ["confidentiality_levels", "document_categories", "retention_policies", "document_types", "stored_files", "documents",
                           "document_versions", "document_texts", "document_relationships", "document_access_grants", "access_requests",
                           "archive_records", "cover_templates", "cover_letters", "file_access_tokens"],
    "المراسلات والإرسال": ["letters", "dispatch_records", "delivery_records", "communications"],
    "الطلبات والمهام ومسارات العمل": ["request_types", "requests", "request_assignees", "request_documents", "request_closures", "comments",
                                       "tasks", "task_assignees", "task_dependencies", "task_attachments", "external_task_links", "workflows",
                                       "workflow_versions", "workflow_instances", "workflow_instance_stages", "approvals"],
    "النظام والتكامل والتدقيق": ["notifications", "notification_preferences", "email_outbox", "activity_events", "audit_logs", "security_events",
                                 "system_settings", "numbering_sequences", "webhook_subscriptions", "webhook_deliveries", "integration_logs",
                                 "idempotency_keys", "integration_configs", "backup_records", "report_schedules"],
}


def erd() -> str:
    md = ["# مخطط قاعدة البيانات (ERD)", "", "مُولَّد تلقائيًا من نماذج SQLAlchemy (`backend/scripts/gen_docs.py`). "
          f"عدد الجداول: **{len(Base.metadata.tables)}**. كل المفاتيح الأساسية ULID (26 حرفًا) ما لم يُذكر غير ذلك.", ""]
    for title, names in GROUPS.items():
        md += [f"## {title}", "", "```mermaid", "erDiagram"]
        for n in names:
            t = Base.metadata.tables[n]
            md.append(f"  {n} {{")
            for c in t.columns:
                key = "PK" if c.primary_key else ("FK" if c.foreign_keys else ("UK" if c.unique else ""))
                typ = type(c.type).__name__.lower()
                md.append(f"    {typ} {c.name}{(' ' + key) if key else ''}")
            md.append("  }")
        for n in names:
            t = Base.metadata.tables[n]
            for c in t.columns:
                for f in c.foreign_keys:
                    tgt = f.column.table.name
                    if tgt in names and tgt != n:
                        md.append(f"  {tgt} ||--o{{ {n} : \"{c.name}\"")
        md += ["```", ""]
    covered = {n for v in GROUPS.values() for n in v}
    missing = sorted(set(Base.metadata.tables) - covered)
    if missing:
        md += ["## جداول أخرى", ", ".join(missing), ""]
    md += ["## العلاقات العابرة للوحدات (مختصر)", "",
           "| من | إلى | المعنى |", "|---|---|---|",
           "| letters.document_id | documents | كل خطاب له مستند رئيسي واحد (معرّف فريد + QR) |",
           "| letters.request_id | requests | الخطاب يُعالج عبر طلب ومسار عمل |",
           "| request_documents | requests ↔ documents | ربط المستندات بالطلب بدور (رئيسي/مرفق/إثبات) |",
           "| tasks.request_id / stage_instance_id | requests / workflow_instance_stages | المهام تنشأ من مراحل المسار |",
           "| workflow_instances.workflow_version_id | workflow_versions | الطلب مثبت على إصدار المسار الذي بدأ عليه |",
           "| approvals | requests, workflow_instance_stages, authorities | كل قرار مرتبط بصاحبه وبالسلطة الرسمية المستخدمة |",
           "| dispatch_records → delivery_records | letters | محاولات الإرسال وإثبات الاستلام |",
           "| archive_records.document_id | documents | الأرشفة الرسمية (منفصلة عن مجرد الرفع) |",
           "| document_access_grants / access_requests | documents, users | الصلاحيات الصريحة والمؤقتة على مستوى المستند |",
           "| users.employee_id | employees | فصل حساب الدخول عن سجل الموظف |",
           "| authorities | employees / positions / org_units | السلطة الرسمية منفصلة عن الأدوار التقنية |", ""]
    return "\n".join(md)


def permissions() -> str:
    roles = list(DEFAULT_ROLES.items())
    md = ["# مصفوفة الصلاحيات (الأدوار المقترحة × الصلاحيات)", "",
          "مُولَّدة تلقائيًا من `backend/app/core/catalog.py`. الأدوار **تقنية وقابلة للتعديل بالكامل** من شاشة الأدوار والصلاحيات، "
          "ويمكن إسناد أي دور على مستوى المؤسسة أو مقصورًا على إدارة (وفروعها). **الدور لا يمنح سلطة رسمية**: مراحل الاعتماد "
          "التي تحمل رمز سلطة (مثل `letter.outgoing.approve`) تتطلب سلطة سارية في مصفوفة السلطات، ولذلك لا يستطيع مدير النظام الأعلى الاعتماد افتراضيًا.", "",
          "الرمز ✓ = ممنوح، 🔒 = يتطلب الدور التحقق بخطوتين.", ""]
    head = "| الصلاحية | " + " | ".join(f"{v[0]}{' 🔒' if v[2] else ''}" for _, v in roles) + " |"
    md += [head, "|" + "---|" * (len(roles) + 1)]
    cat = None
    for code, category, ar, _en, sens in PERMISSIONS:
        if category != cat:
            cat = category
            md.append(f"| **{category}** |" + " |" * len(roles))
        cells = ["✓" if code in set(v[4]) else "" for _, v in roles]
        md.append(f"| {ar} `{code}`{' ⚠️' if sens else ''} | " + " | ".join(cells) + " |")
    md += ["", "⚠️ صلاحية حساسة: تغييرها يُسجَّل في سجل التدقيق، وإسناد الأدوار المحمية يتطلب إعادة تحقق بخطوتين.", ""]
    return "\n".join(md)


if __name__ == "__main__":
    DOCS.mkdir(exist_ok=True)
    (DOCS / "ERD.md").write_text(erd(), encoding="utf-8")
    (DOCS / "PERMISSIONS.md").write_text(permissions(), encoding="utf-8")
    print("docs generated")
