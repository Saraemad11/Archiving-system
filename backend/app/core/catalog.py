"""Permission catalogue and the suggested (editable) system roles.

Roles are *technical* and fully editable from the UI. They never confer formal
authority: approving a letter / decision additionally needs an active Authority
row (see services/authority.py). Super Admin deliberately has no content-access
or approval permissions.
"""
from __future__ import annotations

# (code, category, name_ar, name_en, sensitive)
PERMISSIONS: list[tuple[str, str, str, str, bool]] = [
    # users
    ("users.view", "users", "عرض المستخدمين", "View users", False),
    ("users.create", "users", "إضافة مستخدمين", "Add users", True),
    ("users.edit", "users", "تعديل المستخدمين", "Edit users", True),
    ("users.deactivate", "users", "تعطيل / إيقاف المستخدمين", "Deactivate users", True),
    ("users.reset_password", "users", "إعادة تعيين كلمة المرور", "Reset passwords", True),
    ("users.manage_sessions", "users", "إدارة الجلسات", "Manage sessions", True),
    ("users.assign_roles", "users", "إسناد الأدوار", "Assign roles", True),
    # roles
    ("roles.view", "roles", "عرض الأدوار والصلاحيات", "View roles", False),
    ("roles.manage", "roles", "إدارة الأدوار والصلاحيات", "Manage roles", True),
    ("roles.assign_protected", "roles", "إسناد الأدوار المحمية (مدير النظام الأعلى)", "Assign protected roles", True),
    # employees
    ("employees.view", "employees", "عرض الموظفين", "View employees", False),
    ("employees.create", "employees", "إضافة موظفين", "Add employees", False),
    ("employees.edit", "employees", "تعديل بيانات الموظفين", "Edit employees", False),
    ("employees.view_sensitive", "employees", "عرض البيانات الحساسة للموظفين", "View sensitive employee data", True),
    ("employees.manage_documents", "employees", "إدارة مستندات الموظفين", "Manage employee documents", True),
    # organisation & authority
    ("org.view", "organization", "عرض الهيكل التنظيمي", "View organisation", False),
    ("org.manage", "organization", "إدخال/تعديل مكونات الهيكل (مسودة)", "Edit structure (draft)", False),
    ("org.approve", "organization", "اعتماد مكونات الهيكل التنظيمي", "Approve structure", True),
    ("relations.manage", "organization", "إدارة العلاقات الإدارية", "Manage reporting lines", False),
    ("authority.view", "authority", "عرض مصفوفة السلطات", "View authority matrix", False),
    ("authority.manage", "authority", "إدخال السلطات والتفويضات (مسودة)", "Edit authorities (draft)", True),
    ("authority.approve", "authority", "اعتماد السلطات والتفويضات", "Approve authorities", True),
    # HR
    ("hr.attendance.view", "hr", "عرض الحضور والانصراف", "View attendance", False),
    ("hr.attendance.manage", "hr", "تسجيل/تعديل الحضور", "Manage attendance", False),
    ("hr.leave.request", "hr", "تقديم طلب إجازة", "Request leave", False),
    ("hr.leave.manage", "hr", "إدارة الإجازات والأرصدة", "Manage leave", False),
    ("hr.performance.view", "hr", "عرض تقييمات الأداء", "View performance", True),
    ("hr.performance.manage", "hr", "إجراء تقييمات الأداء", "Manage performance", True),
    # archive
    ("archive.view_metadata", "archive", "عرض البيانات التعريفية للمستندات", "View metadata", False),
    ("archive.view_original", "archive", "عرض المستند الأصلي", "View original", True),
    ("archive.upload", "archive", "رفع المستندات", "Upload", False),
    ("archive.download", "archive", "تنزيل المستندات", "Download", True),
    ("archive.print", "archive", "طباعة المستندات", "Print", True),
    ("archive.edit_metadata", "archive", "تعديل البيانات التعريفية", "Edit metadata", False),
    ("archive.archive", "archive", "أرشفة المستندات", "Archive", False),
    ("archive.manage_versions", "archive", "إدارة الإصدارات", "Manage versions", False),
    ("archive.delete", "archive", "إتلاف المستندات وفق سياسة الاحتفاظ", "Dispose (retention)", True),
    ("archive.share", "archive", "مشاركة / تحويل المستندات", "Share / forward", True),
    ("documents.types.manage", "archive", "إدارة أنواع المستندات والتصنيفات", "Manage document types", False),
    ("documents.levels.manage", "archive", "إدارة مستويات السرية", "Manage confidentiality levels", True),
    # letters
    ("letters.incoming.create", "letters", "تسجيل الوارد", "Register incoming", False),
    ("letters.incoming.view", "letters", "عرض الوارد", "View incoming", False),
    ("letters.outgoing.create", "letters", "إنشاء الصادر", "Create outgoing", False),
    ("letters.outgoing.view", "letters", "عرض الصادر", "View outgoing", False),
    ("letters.prepare_draft", "letters", "إعداد المسودات", "Prepare drafts", False),
    ("letters.review", "letters", "مراجعة الخطابات", "Review letters", False),
    ("letters.issue", "letters", "الإصدار الرسمي وترقيم الصادر", "Issue letters", True),
    ("letters.dispatch", "letters", "إرسال الخطابات ومتابعة التسليم", "Dispatch letters", False),
    ("letters.cover.generate", "letters", "إنشاء الغلاف الخارجي", "Generate cover letters", False),
    ("registry.manage", "letters", "إدارة رموز الصادر والجهات المخاطبة والمجلدات", "Manage issuer codes, addressed entities and folders", False),
    # access management
    ("access.request", "access", "طلب الوصول إلى مستند", "Request access", False),
    ("access.approve", "access", "البت في طلبات الوصول", "Approve access", True),
    ("access.revoke", "access", "سحب صلاحيات الوصول", "Revoke access", True),
    ("access.manage_temporary", "access", "إدارة الصلاحيات المؤقتة", "Manage temporary access", True),
    # requests & tasks
    ("requests.create", "requests", "إنشاء الطلبات", "Create requests", False),
    ("requests.view", "requests", "عرض طلبات النطاق", "View scoped requests", False),
    ("requests.edit", "requests", "تعديل الطلبات", "Edit requests", False),
    ("requests.assign", "requests", "إسناد الطلبات", "Assign requests", False),
    ("requests.cancel", "requests", "إلغاء الطلبات", "Cancel requests", False),
    ("requests.close", "requests", "إغلاق الطلبات", "Close requests", False),
    ("requests.reopen", "requests", "إعادة فتح الطلبات", "Reopen requests", True),
    ("requests.export", "requests", "تصدير الطلبات", "Export requests", False),
    ("tasks.create", "tasks", "إنشاء المهام", "Create tasks", False),
    ("tasks.assign", "tasks", "إسناد المهام", "Assign tasks", False),
    ("tasks.reassign", "tasks", "إعادة إسناد المهام", "Reassign tasks", False),
    ("tasks.view_department", "tasks", "متابعة مهام الإدارة", "View department tasks", False),
    # workflow
    ("workflow.view", "workflow", "عرض مسارات العمل", "View workflows", False),
    ("workflow.create", "workflow", "إنشاء مسارات العمل", "Create workflows", False),
    ("workflow.edit", "workflow", "تعديل مسارات العمل", "Edit workflows", False),
    ("workflow.publish", "workflow", "تفعيل إصدارات مسارات العمل", "Publish workflows", True),
    ("workflow.review", "workflow", "المراجعة ضمن مسار العمل", "Review in workflow", False),
    ("workflow.approve", "workflow", "الاعتماد ضمن مسار العمل", "Approve in workflow", True),
    ("workflow.reject", "workflow", "الرفض ضمن مسار العمل", "Reject in workflow", True),
    ("workflow.escalate", "workflow", "تصعيد الإجراءات المتأخرة", "Escalate", False),
    # communications
    ("comms.send", "communications", "المراسلات الداخلية", "Internal correspondence", False),
    ("comms.view_department", "communications", "متابعة مراسلات الإدارة", "View department correspondence", False),
    # reports
    ("reports.view", "reports", "عرض التقارير", "View reports", False),
    ("reports.export", "reports", "تصدير التقارير", "Export reports", False),
    ("reports.generate", "reports", "جدولة التقارير", "Schedule reports", False),
    ("reports.security", "reports", "التقارير الأمنية", "Security reports", True),
    # audit & system
    ("audit.view", "audit", "عرض سجل التدقيق", "View audit log", True),
    ("audit.verify", "audit", "التحقق من سلامة سجل التدقيق", "Verify audit chain", True),
    ("security.events", "audit", "متابعة الأحداث الأمنية", "Security events", True),
    ("settings.view", "settings", "عرض الإعدادات", "View settings", False),
    ("settings.manage", "settings", "إدارة إعدادات النظام", "Manage settings", True),
    ("numbering.manage", "settings", "إدارة الترقيم", "Manage numbering", True),
    ("integration.manage", "settings", "إدارة التكاملات ومفاتيح API", "Manage integrations", True),
    ("backup.manage", "settings", "النسخ الاحتياطي والاستعادة", "Backups", True),
    ("system.health", "settings", "مراقبة حالة النظام", "System health", False),
    ("system.full_access", "settings", "وصول شامل لكل بيانات النظام ووظائفه (بدون صلاحية الاعتماد الرسمي)",
     "Full access to all system data and functions (not formal approval)", True),
]

# Formal approval is never part of full access: it comes only from an approved authority (and these permissions).
FULL_ACCESS_EXCLUDED = {"org.approve", "authority.approve"}

PERMISSION_CODES = {p[0] for p in PERMISSIONS}

# Everyone always sees requests they own / are assigned to / work on.
# "requests.view" widens that to every request in the role's scope (managers).
_BASE_EMPLOYEE = [
    "requests.create", "tasks.create", "access.request", "comms.send",
    "hr.leave.request", "archive.view_metadata", "letters.prepare_draft", "org.view",
    "employees.view", "workflow.view",
]

# role code -> (name_ar, name_en, requires_mfa, protected, permissions)
DEFAULT_ROLES: dict[str, tuple[str, str, bool, bool, list[str]]] = {
    "super_admin": ("مدير النظام الأعلى", "Super Admin", True, True, [
        "users.view", "users.create", "users.edit", "users.deactivate", "users.reset_password",
        "users.manage_sessions", "users.assign_roles", "roles.view", "roles.manage", "roles.assign_protected",
        "employees.view", "employees.create", "employees.edit", "org.view", "org.manage", "relations.manage",
        "authority.view", "authority.manage", "documents.types.manage", "documents.levels.manage",
        "workflow.view", "workflow.create", "workflow.edit", "workflow.publish",
        "reports.view", "reports.security", "reports.export", "reports.generate", "audit.view", "audit.verify", "security.events",
        "settings.view", "settings.manage", "numbering.manage", "integration.manage", "backup.manage",
        "system.health", "archive.view_metadata", "requests.create", "comms.send", "registry.manage", "system.full_access",
    ]),
    "system_admin": ("مسؤول النظام", "System Admin", True, False, [
        "users.view", "users.create", "users.edit", "users.deactivate", "users.reset_password",
        "users.manage_sessions", "users.assign_roles", "roles.view", "settings.view", "system.health",
        "audit.view", "org.view", "employees.view", "workflow.view",
    ]),
    "archive_manager": ("مدير الأرشيف", "Archive Manager", True, False, _BASE_EMPLOYEE + [
        "archive.view_original", "archive.upload", "archive.download", "archive.print", "archive.edit_metadata",
        "archive.archive", "archive.manage_versions", "archive.share", "archive.delete", "documents.types.manage",
        "letters.incoming.create", "letters.incoming.view", "letters.outgoing.create", "letters.outgoing.view",
        "letters.issue", "letters.dispatch", "letters.cover.generate", "access.approve", "access.revoke",
        "access.manage_temporary", "reports.view", "reports.export", "reports.generate", "tasks.assign",
        "tasks.view_department", "requests.close", "requests.assign", "requests.view", "registry.manage",
    ]),
    "archive_officer": ("موظف الأرشيف والمراسلات", "Archive Officer", False, False, _BASE_EMPLOYEE + [
        "archive.upload", "archive.edit_metadata", "archive.archive", "archive.manage_versions",
        "letters.incoming.create", "letters.incoming.view", "letters.outgoing.view", "letters.dispatch",
        "letters.cover.generate", "letters.issue", "requests.close",
    ]),
    "hr_manager": ("مدير الموارد البشرية", "HR Manager", True, False, _BASE_EMPLOYEE + [
        "employees.create", "employees.edit", "employees.view_sensitive", "employees.manage_documents",
        "hr.attendance.view", "hr.attendance.manage", "hr.leave.manage", "hr.performance.view",
        "hr.performance.manage", "reports.view", "reports.export", "org.manage", "relations.manage",
        "authority.view", "archive.upload", "archive.view_original", "workflow.review",
    ]),
    "department_manager": ("مدير إدارة", "Department Manager", False, False, _BASE_EMPLOYEE + [
        "tasks.assign", "tasks.reassign", "tasks.view_department", "requests.assign", "requests.close",
        "requests.cancel", "requests.edit", "requests.view", "requests.export", "workflow.review", "workflow.approve", "workflow.reject",
        "workflow.escalate", "letters.review", "letters.outgoing.create", "letters.outgoing.view",
        "letters.incoming.view", "comms.view_department", "reports.view", "hr.attendance.view",
        "hr.performance.view", "hr.performance.manage", "archive.view_original", "archive.upload",
        "access.approve", "authority.view",
    ]),
    "executive_director": ("المدير التنفيذي", "Executive Director", True, False, _BASE_EMPLOYEE + [
        "workflow.review", "workflow.approve", "workflow.reject", "workflow.escalate", "letters.review",
        "letters.incoming.view", "letters.outgoing.view", "letters.outgoing.create", "tasks.assign",
        "tasks.reassign", "tasks.view_department", "requests.assign", "requests.close", "requests.reopen",
        "requests.view", "requests.export", "requests.cancel", "reports.view", "reports.export", "archive.view_original", "archive.download", "archive.print",
        "access.approve", "access.revoke", "authority.view", "hr.attendance.view", "hr.performance.view",
        "comms.view_department",
    ]),
    # Approving the official structure and the authority matrix is a governance decision: this suggested role
    # is created unassigned; the institution assigns it to the officially mandated person(s).
    "governance_approver": ("معتمد الهيكل والسلطات", "Structure & Authority Approver", True, False, [
        "org.view", "org.approve", "authority.view", "authority.approve", "employees.view", "relations.manage",
    ]),
    "reviewer": ("مراجع", "Reviewer", False, False, _BASE_EMPLOYEE + ["workflow.review", "letters.review", "archive.view_original"]),
    "approver": ("معتمد", "Approver", False, False, _BASE_EMPLOYEE + ["workflow.review", "workflow.approve", "workflow.reject", "letters.review", "archive.view_original"]),
    "employee": ("موظف", "Employee", False, False, list(_BASE_EMPLOYEE)),
    "viewer": ("مطّلع", "Viewer", False, False, ["org.view", "archive.view_metadata", "employees.view"]),
}
