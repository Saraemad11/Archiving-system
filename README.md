# منظومة الإدارة المؤسسية والأرشفة الإلكترونية — التحالف الوطني للعمل الأهلي التنموي
**Integrated Enterprise Management, Secure Archiving, HR & Workflow System**

منصة موحدة: أرشيف إلكتروني مشفّر، وارد وصادر وداخلي، غلاف خارجي وQR للتحقق، طلبات ومهام، محرك مسارات عمل
(تسلسلي/متوازٍ/مشروط/إرجاع)، صندوق مراجعة واعتماد تنفيذي وفق مصفوفة السلطات، إرسال وتسليم بإثبات استلام، هيكل تنظيمي
وعلاقات وسلطات، موظفون وموارد بشرية، صلاحيات متقدمة بنطاق إداري، طلبات وصول ووصول مؤقت، إشعارات، تقارير، سجل تدقيق
غير قابل للتلاعب، تكامل API/Webhooks مع أنظمة Task Management، ونسخ احتياطي مشفر.

## التشغيل السريع (Windows)
```powershell
.\run.ps1
```
ثم افتح http://127.0.0.1:8000 — بيانات الدخول التجريبية تُكتب في `instance\DEMO_CREDENTIALS.txt` (محلية فقط، غير مرفوعة للمستودع).
الحسابات التجريبية: `superadmin` · `sysadmin` · `ed` (المدير التنفيذي) · `archmgr` · `archofc` · `hrmgr` · `progmgr` · `reviewer1` · `emp1` · `emp2`.

الاختبارات:
```powershell
.\run.ps1 -Test
```

## البنية
| المسار | المحتوى |
|---|---|
| `backend/app/models` | 72 جدولًا (SQLAlchemy) — انظر `docs/ERD.md` |
| `backend/app/core` | الأمان، الجلسات، التشفير، الملفات، التدقيق، الترقيم، الإشعارات/الأحداث، QR/Barcode |
| `backend/app/services` | محرك مسارات العمل، سياسة الوصول للمستندات، السلطات، الإغلاق، الموارد البشرية، النسخ الاحتياطي، المجدول |
| `backend/app/api` | واجهات REST تحت `/api/v1` (توثيق OpenAPI على `/api/v1/docs`) |
| `backend/migrations` | ترحيلات Alembic |
| `backend/tests` | اختبارات وظيفية وأمنية وتكاملية (pytest) |
| `web/` | الواجهة العربية (RTL أولًا) بدون أدوات بناء |
| `docs/` | المعمارية، الأمان، ERD، مصفوفة الصلاحيات، القرارات المطلوب اعتمادها، النسخ الاحتياطي، سيناريوهات الاختبار |

## الإنتاج (ملخص)
1. PostgreSQL + خادم خلف Reverse Proxy بـ HTTPS.
2. متغيرات البيئة من `.env.example` عبر مدير أسرار (المفتاح الرئيسي إلزامي، الكوكيز الآمنة إلزامية، MFA مُلزم).
3. `python -m app.cli init-db` ثم `python -m app.cli seed --no-demo` ثم `python -m app.cli create-superadmin`.
4. تشغيل `uvicorn app.main:app --workers N` مع تفعيل المجدول على نسخة واحدة فقط.
5. إدخال الهيكل والسلطات الرسمية واعتمادها (انظر `docs/DECISIONS.md`).

## ما لا تدّعيه المنظومة
البريد الإلكتروني، فحص ClamAV، OCR للصور الممسوحة، والتوقيع الإلكتروني: واجهاتها جاهزة وحالتها تظهر «غير مُعد» حتى تُضبط بيانات المزود. استخراج النص من ملفات PDF النصية يعمل محليًا.

## النشر على Render

1. على Render: **New → Blueprint** واختاري هذا المستودع؛ الملف `render.yaml` يجهز كل شيء (خدمة ويب + قرص دائم للبيانات).
2. سيطلب Render قيمة **EIMS_ADMIN_PASSWORD**: كلمة مرور المدير التنفيذي (12 حرفًا على الأقل، و3 أنواع من: حروف صغيرة/كبيرة/أرقام/رموز، ولا تحتوي على اسم المستخدم). اسم المستخدم `admin`.
3. أول دخول يطلب تفعيل التحقق بخطوتين (تطبيق Google Authenticator أو ما يماثله).
4. **EIMS_MASTER_KEY** يولّده Render تلقائيًا ويشفّر كل الملفات المرفوعة — احتفظي بنسخة منه في مكان آمن.

The service needs a paid instance (Starter) because the free plan has no persistent disk: the database,
uploaded files and daily backups live on the disk mounted at `/var/data`.
