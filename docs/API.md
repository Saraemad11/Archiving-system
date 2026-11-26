# واجهات البرمجة والتكامل

- التوثيق التفاعلي الكامل (OpenAPI 3): `/api/v1/docs` — المخطط: `/api/v1/openapi.json`.
- كل المسارات تحت `/api/v1` (الإصدار في المسار؛ أي تغيير كاسر يكون تحت `/api/v2`).
- صيغة الأخطاء الموحدة: `{"error": {"code": "...", "message": "...", "details": ...}}` — أكواد شائعة: `unauthenticated`, `session_expired`, `csrf_failed`, `forbidden`, `authority_required`, `step_up_required`, `mfa_enrollment_required`, `validation_error`, `conflict`, `not_found`, `rate_limited`.

## المصادقة
| النوع | الاستخدام |
|---|---|
| جلسة (كوكي `eims_session` + رأس `X-CSRF-Token`) | الواجهة |
| `Authorization: Bearer eims_<prefix>_<secret>` | الأنظمة الخارجية (حساب خدمة + نطاقات scopes) — يُنشأ من «التكاملات» ويظهر مرة واحدة |

## عقد التكامل مع Task Management
| العملية | المسار | ملاحظات |
|---|---|---|
| فحص الاتصال | `GET /integration/v1/ping` | |
| إنشاء/تحديث مهمة خارجية | `PUT /integration/v1/tasks/{system}/{external_id}` | الربط عبر `external_task_links` (فريد لكل نظام+معرف) — تكرار الإرسال لا ينشئ مهمة مكررة؛ `Idempotency-Key` اختياري |
| التغييرات منذ وقت | `GET /integration/v1/tasks/changes?since=ISO-8601` | للمزامنة الدورية |
| تحديث حالة مهمة | `POST /integration/v1/tasks/{task_id}/status` | `Idempotency-Key` **إلزامي**؛ نفس المفتاح + نفس الجسم = نفس الاستجابة، جسم مختلف = 409 |

جسم المهمة: `title, description, status, priority, due_at, request_id?, assignees: [usernames]`.

## الأحداث (Webhooks)
تُسجَّل الاشتراكات من «التكاملات». كل حدث يُرسل `POST` بجسم:
```json
{"id": "<event ULID>", "type": "task.updated", "occurred_at": "2026-11-25T09:00:00Z", "api_version": "v1", "data": {...}}
```
رؤوس: `X-EIMS-Event`, `X-EIMS-Delivery`, `X-EIMS-Signature: sha256=<HMAC-SHA256(body, secret)>`.
إعادة المحاولة: 1د، 5د، 30د، 2س، 12س ثم `dead` (قابلة لإعادة الإرسال يدويًا). الأحداث المتاحة تشمل:
`request.created`, `request.submitted`, `request.stage_activated`, `request.workflow_completed|rejected|cancelled`, `request.closed`,
`task.created`, `task.updated`, `letter.registered`, `letter.draft_created`, `letter.issued`, `letter.dispatched`, `letter.delivered`,
`document.archived`, `access.requested`, `access.approved`.

## المحوّل (Adapter)
`backend/app/services/integration_adapter.py`: واجهة `TaskManagementAdapter` (`push_task`, `update_status`, `pull_changes`) مع تنفيذ `WebhookTaskAdapter`، وسجل محولات `@register_adapter` يُختار من إعدادات التكامل — لربط أي وحدة مهام دون إعادة بناء المنظومة.

## سجلات التكامل
كل استدعاء وارد وكل تسليم صادر يُسجَّل في `integration_logs` (الحالة، الكود، المدة، مفتاح Idempotency) ويظهر في شاشة التكاملات.
