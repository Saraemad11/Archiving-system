// System settings (branding, confidentiality, document types, retention, numbering, cover template),
// integrations (API keys, webhooks, deliveries, logs, adapters), backups and system health.
import { api } from "../core/api.js";
import { setQuery } from "../core/router.js";
import { can, canAny } from "../core/session.js";
import * as lk from "../core/lookups.js";
import { dt, rel, num, bytes, L } from "../core/fmt.js";
import {
  h, replace, icon, pageHead, card, table, pager, badge, btn, linkBtn, field, input, select, textarea, checkbox, formValues,
  dropzone, modal, confirmDialog, toast, section, empty, dl, tabs,
} from "../core/ui.js";

const yes = v => h("span", { class: ["badge", v ? "ok" : ""] }, icon(v ? "check" : "x"), v ? "نعم" : "لا");
const tag = (map, k) => h("span", { class: ["badge", (map[k] || [])[1]] }, h("span", { class: "d" }), (map[k] || [k])[0]);
const chips = list => h("div", { class: "row wrap gap-4" }, (list || []).map(x => h("span", { class: "chip mono tiny" }, x)));
const invalidateAll = () => ["levels", "types"].forEach(lk.invalidate);
function tabbed(defs, query, head) {
  const avail = defs.filter(Boolean);
  if (!avail.length) return h("div", null, head, empty("لا تملك صلاحية عرض هذا القسم", "", "lock"));
  const active = avail.some(t => t.key === query.tab) ? query.tab : avail[0].key;
  const body = h("div");
  const show = k => { setQuery({ tab: k }); section(body, () => avail.find(t => t.key === k).fn(() => show(k))); };
  show(active);
  return h("div", null, head, h("div", { class: "card" }, h("div", { class: "card-b" }, tabs(avail, active, show), body)));
}
function onceBox(title, value, notice) {
  const inp = h("input", { class: "input mono", readOnly: true, value, dir: "ltr" });
  const copy = btn("نسخ", async () => {
    try { await navigator.clipboard.writeText(value); } catch { inp.select(); document.execCommand("copy"); }
    toast("تم النسخ", "ok");
  }, { ic: "link" });
  const m = modal({ title, body: h("div", { class: "col" }, h("div", { class: "note warn" }, h("div", { class: "row top" }, icon("alert"), h("div", null, notice))),
    h("div", { class: "row" }, inp, copy)), footer: [btn("نسختُه، إغلاق", () => m.close(), { kind: "primary" })] });
  setTimeout(() => inp.select(), 60);
}

// =============================================================== settings ==
export async function settings(_, query) {
  const head = pageHead({ title: "الإعدادات", sub: "إعدادات المؤسسة والأرشيف والترقيم — كل تعديل يُسجَّل في سجل التدقيق", actions: [
    can("system.health") ? linkBtn("حالة النظام", "/health", { ic: "chart" }) : null,
    can("integration.manage") ? linkBtn("التكاملات", "/integrations", { ic: "plug" }) : null,
    can("backup.manage") ? linkBtn("النسخ الاحتياطي", "/backups", { ic: "backup" }) : null] });
  return tabbed([
    can("settings.view") && { key: "general", label: "عام والهوية", fn: generalTab },
    canAny("settings.view", "documents.levels.manage") && { key: "levels", label: "درجات السرية", fn: levelsTab },
    canAny("settings.view", "documents.types.manage") && { key: "types", label: "أنواع المستندات والتصنيفات", fn: typesTab },
    canAny("settings.view", "settings.manage") && { key: "retention", label: "سياسات الاحتفاظ", fn: retentionTab },
    can("settings.view") && { key: "numbering", label: "الترقيم", fn: numberingTab },
    canAny("settings.view", "settings.manage") && { key: "cover", label: "قالب الغلاف", fn: coverTab },
  ], query, head);
}

// ---------------------------------------------------------------- general
const GENERAL = [
  ["الهوية المؤسسية", [["org_name", "اسم المؤسسة (عربي)"], ["org_name_en", "اسم المؤسسة (إنجليزي)", "ltr"], ["org_short_name", "الاسم المختصر", "ltr"],
    ["system_name", "اسم المنظومة (عربي)"], ["system_name_en", "اسم المنظومة (إنجليزي)", "ltr"]]],
  ["سلوك المنظومة", [
    ["demo_mode", "وضع البيئة التجريبية", "bool", "يعرض شريطًا يوضح أن البيانات تجريبية إلى حين اعتماد الهيكل الرسمي"],
    ["require_delivery_proof_for_closure", "اشتراط إثبات التسليم لإغلاق الطلب", "bool", "يُطبَّق على مسارات العمل التي تشترط إثبات التسليم"],
    ["watermark_all_views", "علامة مائية على كل عروض المستندات", "bool", "بالإضافة إلى المستويات التي تفرض العلامة المائية"],
    ["access_request_escalation_hours", "تصعيد طلبات الوصول بعد (ساعة)", "num"], ["deadline_reminder_hours", "التذكير قبل الموعد النهائي بـ (ساعة)", "num"],
    ["max_temporary_access_days", "أقصى مدة للوصول المؤقت (يوم)", "num"], ["default_receiving_branch", "المقر الافتراضي لاستلام الوارد"]]],
];
async function generalTab() {
  const [vals, brand] = await Promise.all([api.get("/settings"), api.get("/public/branding").catch(() => ({}))]);
  const manage = can("settings.manage");
  const ctrls = {};
  const mk = ([k, , kind]) => (ctrls[k] = kind === "bool" ? h("input", { type: "checkbox", name: k, checked: !!vals[k], disabled: !manage })
    : input(k, { type: kind === "num" ? "number" : "text", value: vals[k] ?? "", dir: kind === "ltr" ? "ltr" : undefined, disabled: !manage }));
  const groups = GENERAL.map(([title, items]) => h("div", null, h("div", { class: "section-title" }, title), h("div", { class: "form-grid" },
    items.map(it => (it[2] === "bool" ? h("div", { class: "field" }, h("label", { class: "check" }, mk(it), it[1]), it[3] ? h("div", { class: "hint" }, it[3]) : null)
      : field(it[1], mk(it), { hint: it[3] }))))));
  const save = btn("حفظ التغييرات", async () => {
    let n = 0;
    for (const [, items] of GENERAL) for (const [k, , kind] of items) {
      const c = ctrls[k];
      let v = kind === "bool" ? c.checked : c.value.trim();
      if (kind === "num") v = v === "" ? null : Number(v);
      if (kind !== "bool" && kind !== "num" && v === "" && (vals[k] === null || vals[k] === undefined)) continue;
      if (v === vals[k]) continue;
      await api.put("/settings/" + k, { value: v === "" ? null : v }); vals[k] = v; n++;
    }
    toast(n ? `تم حفظ ${n} إعداد — تظهر بعض التغييرات بعد إعادة تحميل الصفحة` : "لا توجد تغييرات", n ? "ok" : "");
  }, { kind: "primary", ic: "check" });
  return h("div", { class: "grid g-side" }, h("div", null, groups, manage ? h("div", { class: "row mt-16" }, save) : h("div", { class: "note mt-16" }, "عرض فقط — التعديل يتطلب صلاحية إدارة الإعدادات.")),
    logoCard(manage, !!brand.has_logo));
}
function logoCard(manage, hasLogo) {
  const prev = h("div", { class: "logo-prev" });
  const none = () => replace(prev, h("div", { class: "faint small" }, "لم يُرفع شعار بعد"));
  const draw = has => {
    if (!has) { none(); return; }
    const img = h("img", { src: "/api/v1/public/logo?t=" + Date.now(), alt: "شعار المؤسسة" });
    img.addEventListener("error", none, { once: true });
    replace(prev, img);
  };
  draw(hasLogo);
  const dz = manage ? dropzone({ accept: ".png,.jpg,.jpeg,.webp", label: "اختر صورة الشعار" }) : null;
  return card("الشعار", h("div", { class: "col" }, prev, dz, manage ? h("div", { class: "tiny muted" }, "PNG أو JPG أو WEBP. يظهر في القائمة الجانبية وشاشة الدخول والأغلفة.") : null,
    manage ? btn("رفع الشعار", async () => {
      if (!dz.files.length) { toast("اختر ملف الصورة", "bad"); return; }
      await api.upload("/settings/logo", {}, { file: dz.files[0] }); dz.reset(); draw(true); toast("تم تحديث الشعار", "ok");
    }, { kind: "primary", ic: "upload" }) : null));
}

// ---------------------------------------------------------------- levels
const META_VIS = { all: "الجميع", department: "الإدارة", restricted: "مقيّد" };
const META_VIS_HINT = { all: "أي مستخدم لديه صلاحية عرض البيانات التعريفية يرى وجود المستند وبياناته.", department: "أعضاء الإدارة المالكة، ومن لديه الصلاحية ضمن نطاقه وتصريح كافٍ، والمالك، وأصحاب المنح، والمشاركون في المسار.", restricted: "من لديه الصلاحية ضمن نطاقه وتصريح كافٍ، والمالك ومسؤول الصلاحيات، وأصحاب المنح الصريحة، والمشاركون الحاليون فقط." };
const ORIG = { role: "حسب الدور", department: "الإدارة المالكة", grant: "بمنحة صريحة" };
const ORIG_HINT = { role: "كل من يملك صلاحية عرض المستند الأصلي ضمن نطاقه وتصريحًا أمنيًا كافيًا.", department: "أعضاء الإدارة المالكة ممن لديهم صلاحية عرض الأصل، إضافة إلى المنح الصريحة والمشاركين.", grant: "منحة صريحة أو المالك أو مسؤول الصلاحيات أو مشارك حالي في المسار فقط." };
const FLAGS = [
  ["watermark", "علامة مائية", "يُعرض المستند بعلامة مائية تحمل هوية المستخدم ووقت الاطلاع."],
  ["allow_download", "السماح بالتنزيل", "عند الإيقاف لا يُسمح بالتنزيل إلا بمنحة صريحة تتضمن التنزيل."],
  ["allow_print", "السماح بالطباعة", "عند الإيقاف لا يُسمح بالطباعة إلا بمنحة صريحة تتضمن الطباعة."],
  ["require_mfa", "اشتراط التحقق بخطوتين", "فتح الأصل أو تنزيله أو طباعته يتطلب جلسة موثقة بالتحقق بخطوتين (يُطبَّق عند تفعيل إلزام التحقق بخطوتين في النظام)."],
  ["cover_shows_subject", "إظهار الموضوع على الغلاف", "عند الإيقاف يُحجب الموضوع والملخص من الغلاف الخارجي."],
];
async function levelsTab(refresh) {
  const rows = await api.get("/confidentiality-levels");
  const manage = can("documents.levels.manage");
  const reload = () => { invalidateAll(); refresh(); };
  return h("div", null,
    h("div", { class: "row between mb-12" }, h("div", { class: "small muted" }, "تحدد كل درجة من يرى وجود المستند، ومن يفتح الأصل، وضوابط التنزيل والطباعة. الترتيب يُقارن بدرجة التصريح الأمني للمستخدم."),
      manage ? btn("درجة جديدة", () => levelDialog(null, reload), { kind: "primary", small: true, ic: "plus" }) : null),
    table({ rows, rowClass: r => (r.is_active ? "" : "faint"), columns: [
      { label: "الترتيب", render: r => h("b", null, r.rank) },
      { label: "الدرجة", render: r => h("div", { class: "row" }, h("span", { class: "swatch", style: { background: r.color } }), h("div", null, h("div", { class: "bold" }, r.name_ar), h("div", { class: "tiny muted ltr" }, `${r.name_en} · ${r.code}`))) },
      { label: "رؤية البيانات", render: r => META_VIS[r.metadata_visibility] || r.metadata_visibility },
      { label: "فتح الأصل", render: r => ORIG[r.original_access] || r.original_access },
      { label: "الضوابط", render: r => h("div", { class: "row wrap gap-4" }, FLAGS.map(([k, l]) => h("span", { class: ["badge", r[k] ? "brand" : ""], title: l }, icon(r[k] ? "check" : "x"), l))) },
      { label: "الحالة", render: r => h("div", { class: "row gap-4" }, badge(r.is_active ? "active" : "inactive"), r.is_system ? h("span", { class: "badge" }, "نظامية") : null) },
      { label: "", render: r => (manage ? btn("تعديل", () => levelDialog(r, reload), { small: true, ic: "edit" }) : null) },
    ] }));
}
function levelDialog(lv, reload) {
  const v = lv || { rank: 1, color: "#64748b", metadata_visibility: "all", original_access: "role", allow_download: true, allow_print: true, cover_shows_subject: true, is_active: true };
  const hint = h("div", { class: "hint" }), hint2 = h("div", { class: "hint" });
  const mv = select("metadata_visibility", Object.entries(META_VIS), v.metadata_visibility, { onchange: e => replace(hint, META_VIS_HINT[e.target.value]) });
  const oa = select("original_access", Object.entries(ORIG), v.original_access, { onchange: e => replace(hint2, ORIG_HINT[e.target.value]) });
  replace(hint, META_VIS_HINT[v.metadata_visibility]); replace(hint2, ORIG_HINT[v.original_access]);
  const form = h("form", { class: "form-grid" },
    field("الرمز", input("code", { value: v.code || "", dir: "ltr", disabled: !!(lv && lv.is_system), placeholder: "secret" }), { required: true, hint: lv && lv.is_system ? "رمز الدرجات النظامية ثابت" : "حروف إنجليزية صغيرة وأرقام و _" }),
    field("الترتيب", input("rank", { type: "number", min: 1, max: 20, value: v.rank }), { required: true, hint: "1 للأقل حساسية؛ لا يفتح المستخدم درجة أعلى من تصريحه" }),
    field("الاسم بالعربية", input("name_ar", { value: v.name_ar || "" }), { required: true }), field("الاسم بالإنجليزية", input("name_en", { value: v.name_en || "", dir: "ltr" }), { required: true }),
    field("اللون", input("color", { type: "color", value: v.color || "#64748b" })), h("div"),
    h("div", { class: "field" }, h("label", null, "من يرى وجود المستند وبياناته التعريفية"), mv, hint),
    h("div", { class: "field" }, h("label", null, "من يفتح المستند الأصلي"), oa, hint2),
    h("div", { class: "span-2 col" }, FLAGS.map(([k, l, hi]) => h("div", null, h("label", { class: "check" }, h("input", { type: "checkbox", name: k, checked: !!v[k] }), h("b", null, l)), h("div", { class: "hint ps-24" }, hi))),
      h("label", { class: "check" }, h("input", { type: "checkbox", name: "is_active", checked: v.is_active !== false }), "الدرجة مفعّلة")),
    field("الوصف", textarea("description", { rows: 2, value: v.description || "" }), { span2: true }));
  const m = modal({ title: lv ? `تعديل درجة السرية: ${lv.name_ar}` : "درجة سرية جديدة", size: "wide", body: form, footer: [btn("إلغاء", () => m.close()), btn("حفظ", async () => {
    const f = formValues(form);
    const body = { ...f, code: lv && lv.is_system ? lv.code : f.code, rank: +f.rank, description: f.description || null };
    if (lv) await api.put("/confidentiality-levels/" + lv.id, body); else await api.post("/confidentiality-levels", body);
    m.close(); toast("تم الحفظ", "ok"); reload();
  }, { kind: "primary" })] });
}

// ----------------------------------------------------------------- types
const APPLIES = ["incoming", "outgoing", "internal", "hr", "general"];
const FTYPES = [["text", "نص"], ["number", "رقم"], ["date", "تاريخ"], ["select", "قائمة اختيار"], ["textarea", "نص طويل"], ["checkbox", "مربع اختيار"]];
async function typesTab(refresh) {
  const [types, cats, levels, rets] = await Promise.all([api.get("/document-types"), api.get("/document-categories"), api.get("/confidentiality-levels"), api.get("/retention-policies")]);
  const manage = can("documents.types.manage");
  const ctx = { cats, levels, rets };
  const reload = () => { invalidateAll(); refresh(); };
  const catName = id => (cats.find(c => c.id === id) || {}).name_ar;
  return h("div", null,
    h("div", { class: "row between mb-12" }, h("div", { class: "small muted" }, "النوع يحدد درجة السرية الافتراضية وسياسة الاحتفاظ والحقول الإضافية التي تُطلب عند التسجيل."),
      manage ? h("div", { class: "row" }, btn("تصنيف جديد", () => categoryDialog(cats, reload), { small: true, ic: "folder" }), btn("نوع جديد", () => typeDialog(null, ctx, reload), { small: true, kind: "primary", ic: "plus" })) : null),
    table({ rows: types, rowClass: r => (r.is_active ? "" : "faint"), columns: [
      { label: "النوع", render: r => h("div", null, h("div", { class: "bold" }, r.name_ar), h("div", { class: "tiny muted mono" }, r.code)) },
      { label: "التصنيف", render: r => catName(r.category_id) },
      { label: "ينطبق على", render: r => h("span", { class: "small" }, (r.applies_to || []).map(a => L.source[a] || a).join("، ")) },
      { label: "السرية الافتراضية", render: r => { const l = levels.find(x => x.id === r.default_confidentiality_id); return l ? h("span", { class: "row gap-4" }, h("span", { class: "swatch", style: { background: l.color } }), l.name_ar) : null; } },
      { label: "الاحتفاظ", render: r => { const p = rets.find(x => x.id === r.retention_policy_id); return p ? h("div", { class: "small" }, p.name_ar, p.status !== "approved" ? h("div", null, h("span", { class: "badge warn" }, "غير معتمدة")) : null) : null; } },
      { label: "حقول إضافية", render: r => num((r.fields_schema || []).length) },
      { label: "غلاف", render: r => yes(r.requires_cover) },
      { label: "", render: r => (manage ? btn("تعديل", () => typeDialog(r, ctx, reload), { small: true, ic: "edit" }) : null) },
    ] }),
    cats.length ? h("div", { class: "mt-16" }, h("div", { class: "section-title" }, "التصنيفات"), h("div", { class: "row wrap" }, cats.map(c => h("span", { class: "chip" }, c.name_ar, h("span", { class: "tiny mono muted" }, c.code), c.parent_id ? h("span", { class: "tiny muted" }, "← " + (catName(c.parent_id) || "")) : null)))) : null);
}
function categoryDialog(cats, reload) {
  const form = h("form", { class: "form-grid" }, field("الرمز", input("code", { dir: "ltr" }), { required: true }), field("الاسم بالعربية", input("name_ar"), { required: true }),
    field("الاسم بالإنجليزية", input("name_en", { dir: "ltr" })), field("التصنيف الأب", select("parent_id", [["", "—"], ...cats.map(c => [c.id, c.name_ar])], "")));
  const m = modal({ title: "تصنيف مستندات جديد", body: form, footer: [btn("إلغاء", () => m.close()), btn("حفظ", async () => {
    const f = formValues(form);
    await api.post("/document-categories", { code: f.code, name_ar: f.name_ar, name_en: f.name_en || null, parent_id: f.parent_id || null });
    m.close(); toast("تم إنشاء التصنيف", "ok"); reload();
  }, { kind: "primary" })] });
}
function fieldsBuilder(initial) {
  const rows = (initial || []).map(f => ({ ...f, label_en: f.label_en || "", type: f.type || "text", required: !!f.required, options: (f.options || []).join("، ") }));
  const wrap = h("div", { class: "fb" });
  const bind = (r, k, attrs = {}) => { const el = h("input", { class: "input", value: r[k] || "", ...attrs }); el.addEventListener("input", () => { r[k] = el.value; }); return el; };
  const move = (i, d) => { const j = i + d; if (j < 0 || j >= rows.length) return; [rows[i], rows[j]] = [rows[j], rows[i]]; draw(); };
  const draw = () => replace(wrap,
    rows.length ? h("div", { class: "fb-head tiny muted" }, h("span", null, "المفتاح"), h("span", null, "التسمية بالعربية"), h("span", null, "التسمية بالإنجليزية"), h("span", null, "النوع"), h("span", null, "إلزامي"), h("span", null, "الخيارات"), h("span")) : null,
    rows.map((r, i) => {
      const ty = h("select", { class: "input", onchange: e => { r.type = e.target.value; draw(); } }, FTYPES.map(([v, l]) => h("option", { value: v, selected: v === r.type }, l)));
      const req = h("input", { type: "checkbox", checked: r.required, onchange: e => { r.required = e.target.checked; } });
      return h("div", { class: "fb-row" }, bind(r, "key", { dir: "ltr", placeholder: "field_key" }), bind(r, "label_ar", { placeholder: "التسمية" }), bind(r, "label_en", { dir: "ltr", placeholder: "Label" }), ty,
        h("label", { class: "check" }, req), r.type === "select" ? bind(r, "options", { placeholder: "خيار 1، خيار 2" }) : h("span", { class: "faint tiny" }, "—"),
        h("div", { class: "row gap-4" }, h("button", { type: "button", class: "icon-btn sm", title: "أعلى", onclick: () => move(i, -1) }, "↑"), h("button", { type: "button", class: "icon-btn sm", title: "أسفل", onclick: () => move(i, 1) }, "↓"),
          h("button", { type: "button", class: "icon-btn sm", title: "حذف الحقل", onclick: () => { rows.splice(i, 1); draw(); } }, icon("trash"))));
    }),
    rows.length ? null : h("div", { class: "faint small" }, "لا توجد حقول إضافية لهذا النوع"),
    h("div", { class: "mt-8" }, btn("إضافة حقل", () => { rows.push({ key: "", label_ar: "", label_en: "", type: "text", required: false, options: "" }); draw(); }, { small: true, ic: "plus" })));
  draw();
  wrap.value = () => {
    const out = rows.map(r => {
      const { options, ...rest } = r;
      const o = { ...rest, key: r.key.trim(), label_ar: r.label_ar.trim(), label_en: r.label_en.trim() || null };
      if (r.type === "select") o.options = options.split(/[,،]/).map(s => s.trim()).filter(Boolean);
      return o;
    });
    const bad = out.find(f => !/^[a-z][a-z0-9_]*$/.test(f.key) || !f.label_ar);
    if (bad) throw new Error("كل حقل يحتاج مفتاحًا بالإنجليزية الصغيرة (a-z و 0-9 و _) وتسمية عربية");
    const keys = out.map(f => f.key);
    if (new Set(keys).size !== keys.length) throw new Error("مفاتيح الحقول يجب ألا تتكرر");
    if (out.some(f => f.type === "select" && !f.options.length)) throw new Error("حقول القائمة تحتاج خيارًا واحدًا على الأقل");
    return out;
  };
  return wrap;
}
function typeDialog(t, { cats, levels, rets }, reload) {
  const v = t || { applies_to: ["general"], requires_cover: true, is_active: true, fields_schema: [] };
  const form = h("form", { class: "form-grid" },
    field("الرمز", input("code", { value: v.code || "", dir: "ltr", disabled: !!(t && t.is_system) }), { required: true }),
    field("التصنيف", select("category_id", [["", "—"], ...cats.map(c => [c.id, c.name_ar])], v.category_id || "")),
    field("الاسم بالعربية", input("name_ar", { value: v.name_ar || "" }), { required: true }), field("الاسم بالإنجليزية", input("name_en", { value: v.name_en || "", dir: "ltr" })),
    field("درجة السرية الافتراضية", select("default_confidentiality_id", [["", "—"], ...levels.map(l => [l.id, l.name_ar])], v.default_confidentiality_id || "")),
    field("سياسة الاحتفاظ", select("retention_policy_id", [["", "—"], ...rets.map(r => [r.id, r.name_ar + (r.status === "approved" ? "" : " (غير معتمدة)")])], v.retention_policy_id || "")),
    h("div", { class: "field span-2" }, h("label", null, "ينطبق على"), h("div", { class: "row wrap" }, APPLIES.map(a => h("label", { class: "check" }, h("input", { type: "checkbox", name: "ap_" + a, checked: (v.applies_to || []).includes(a) }), L.source[a])))),
    h("div", { class: "span-2 row wrap" }, h("label", { class: "check" }, h("input", { type: "checkbox", name: "requires_cover", checked: v.requires_cover !== false }), "يتطلب غلافًا خارجيًا"),
      h("label", { class: "check" }, h("input", { type: "checkbox", name: "is_active", checked: v.is_active !== false }), "النوع مفعّل")));
  const fb = fieldsBuilder(v.fields_schema);
  const m = modal({ title: t ? `تعديل نوع المستند: ${t.name_ar}` : "نوع مستند جديد", size: "wide", body: h("div", { class: "col" }, form,
    h("div", { class: "section-title" }, "الحقول الإضافية (تظهر في نموذج التسجيل وتُحفظ مع البيانات التعريفية)"), fb),
  footer: [btn("إلغاء", () => m.close()), btn("حفظ", async () => {
    const f = formValues(form);
    const applies = APPLIES.filter(a => f["ap_" + a]);
    if (!applies.length) { toast("حدد مجالًا واحدًا على الأقل", "bad"); return; }
    const body = { code: t && t.is_system ? t.code : f.code, name_ar: f.name_ar, name_en: f.name_en || null, category_id: f.category_id || null,
      default_confidentiality_id: f.default_confidentiality_id || null, retention_policy_id: f.retention_policy_id || null,
      fields_schema: fb.value(), requires_cover: f.requires_cover, applies_to: applies, is_active: f.is_active };
    if (t) await api.put("/document-types/" + t.id, body); else await api.post("/document-types", body);
    m.close(); toast("تم الحفظ", "ok"); reload();
  }, { kind: "primary" })] });
}

// ------------------------------------------------------------- retention
const AFTER = { review: "مراجعة عند انتهاء المدة", keep_permanently: "حفظ دائم", dispose_with_approval: "إتلاف بعد موافقة" };
const RSTAT = { pending_approval: ["بانتظار اعتماد المؤسسة", "warn"], approved: ["معتمدة", "ok"], retired: ["ملغاة", ""] };
async function retentionTab(reload) {
  const rows = await api.get("/retention-policies");
  const manage = can("settings.manage");
  return h("div", null,
    h("div", { class: "note warn mb-12" }, h("div", { class: "row top" }, icon("alert"), h("div", null, h("b", null, "اعتماد المؤسسة مطلوب: "),
      "مدد الاحتفاظ وإجراءات ما بعد انتهائها قرار مؤسسي وفق اللوائح المعتمدة. تبقى السياسة «بانتظار اعتماد المؤسسة» حتى يُسجَّل اعتمادها رسميًا، ولا تُعد المدد المقترحة نافذة قبل ذلك."))),
    manage ? h("div", { class: "row end mb-8" }, btn("سياسة جديدة", () => retentionDialog(null, reload), { small: true, kind: "primary", ic: "plus" })) : null,
    table({ rows, emptyText: "لا توجد سياسات احتفاظ", columns: [
      { label: "السياسة", render: r => h("div", null, h("div", { class: "bold" }, r.name_ar), h("div", { class: "tiny mono muted" }, r.code)) },
      { label: "مدة الاحتفاظ", render: r => (r.retain_years === null || r.retain_years === undefined ? "دائم" : `${r.retain_years} سنة`) },
      { label: "بعد انتهاء المدة", render: r => AFTER[r.after_action] || r.after_action },
      { label: "الحالة", render: r => tag(RSTAT, r.status) },
      { label: "الوصف", render: r => h("span", { class: "small" }, r.description || "") },
      { label: "", render: r => (manage ? btn("تعديل", () => retentionDialog(r, reload), { small: true, ic: "edit" }) : null) },
    ] }));
}
function retentionDialog(r, reload) {
  const v = r || { after_action: "review", status: "pending_approval" };
  const form = h("form", { class: "form-grid" }, field("الرمز", input("code", { value: v.code || "", dir: "ltr" }), { required: true }), field("الاسم", input("name_ar", { value: v.name_ar || "" }), { required: true }),
    field("مدة الاحتفاظ (سنة)", input("retain_years", { type: "number", min: 0, max: 200, value: v.retain_years ?? "" }), { hint: "اتركه فارغًا للحفظ الدائم" }),
    field("بعد انتهاء المدة", select("after_action", Object.entries(AFTER), v.after_action)),
    field("الحالة", select("status", Object.entries(RSTAT).map(([k, x]) => [k, x[0]]), v.status), { hint: "اختر «معتمدة» فقط بعد صدور اعتماد المؤسسة الرسمي" }),
    field("الوصف / مرجع الاعتماد", textarea("description", { rows: 2, value: v.description || "" }), { span2: true }));
  const m = modal({ title: r ? "تعديل سياسة احتفاظ" : "سياسة احتفاظ جديدة", body: form, footer: [btn("إلغاء", () => m.close()), btn("حفظ", async () => {
    const f = formValues(form);
    const body = { ...f, retain_years: f.retain_years === "" ? null : +f.retain_years, description: f.description || null };
    if (r) await api.put("/retention-policies/" + r.id, body); else await api.post("/retention-policies", body);
    m.close(); toast("تم الحفظ", "ok"); lk.invalidate("types"); reload();
  }, { kind: "primary" })] });
}

// ------------------------------------------------------------- numbering
const TOKENS = ["prefix", "year", "dept", "seq"];
function nextPreview(p, counters) {
  const year = new Date().getFullYear();
  const period = p.reset_yearly ? String(year) : "all";
  const cur = Math.max(0, ...(counters || []).filter(c => c.period === period).map(c => c.current));
  const bad = [...String(p.pattern).matchAll(/\{([^}]*)\}/g)].map(m => m[1]).filter(k => !TOKENS.includes(k));
  if (bad.length || !String(p.pattern).includes("{seq}")) return { ok: false, text: bad.length ? "رموز غير مدعومة: " + bad.map(b => `{${b}}`).join(" ") : "النمط يجب أن يحتوي على {seq}" };
  return { ok: true, text: String(p.pattern).replace(/\{(\w+)\}/g, (m, k) => ({ prefix: p.prefix, year, dept: "DEPT", seq: String(cur + 1).padStart(+p.padding || 1, "0") })[k]) };
}
async function numberingTab() {
  const rows = await api.get("/numbering");
  const manage = can("numbering.manage");
  const wrap = h("div");
  const reload = () => section(wrap, async () => numberingTable(await api.get("/numbering"), manage, reload));
  replace(wrap, numberingTable(rows, manage, reload));
  return h("div", null, h("div", { class: "note info mb-12" }, "الرموز المتاحة في النمط: ", h("span", { class: "mono" }, "{prefix} {year} {dept} {seq}"),
    ". يُحجز كل رقم من الخادم بشكل ذري ويُضمن تفرده؛ تغيير البادئة أو النمط لا يعيد استخدام أي رقم صادر، والعدادات تستمر."), wrap);
}
function numberingTable(rows, manage, reload) {
  return table({ rows, columns: [
    { label: "التسلسل", render: r => h("div", null, h("div", { class: "bold" }, r.name_ar), h("div", { class: "tiny mono muted" }, r.key)) },
    { label: "البادئة", render: r => h("span", { class: "mono" }, r.prefix) },
    { label: "النمط", render: r => h("span", { class: "mono" }, r.pattern) },
    { label: "الخانات", render: r => r.padding },
    { label: "تصفير سنوي", render: r => yes(r.reset_yearly) },
    { label: "الحالة", render: r => tag(RSTAT, r.status) },
    { label: "العدادات الحالية", render: r => (r.counters.length ? h("div", { class: "tiny" }, r.counters.map(c => h("div", { class: "ltr" }, `${c.period}: ${num(c.current)}`))) : h("span", { class: "faint tiny" }, "لم يُصدر رقم بعد")) },
    { label: "الرقم التالي (تقديري)", render: r => h("span", { class: "mono bold" }, nextPreview(r, r.counters).text) },
    { label: "", render: r => (manage ? btn("تعديل", () => numberingDialog(r, reload), { small: true, ic: "edit" }) : null) },
  ] });
}
function numberingDialog(r, reload) {
  const form = h("form", { class: "form-grid" }, field("الاسم", input("name_ar", { value: r.name_ar }), { required: true, span2: true }),
    field("البادئة", input("prefix", { value: r.prefix, dir: "ltr" }), { required: true, hint: "حروف إنجليزية وأرقام و - و /" }),
    field("عدد خانات الرقم", input("padding", { type: "number", min: 1, max: 10, value: r.padding }), { required: true }),
    field("النمط", input("pattern", { value: r.pattern, dir: "ltr" }), { required: true, span2: true, hint: "مثال: {prefix}-{year}-{seq} أو {prefix}/{dept}/{year}/{seq}" }),
    h("label", { class: "check" }, h("input", { type: "checkbox", name: "reset_yearly", checked: r.reset_yearly }), "تصفير العداد مع بداية كل سنة"),
    field("الحالة", select("status", [["pending_approval", "بانتظار الاعتماد"], ["approved", "معتمد"]], r.status)));
  const prev = h("div", { class: "num-prev" });
  const upd = () => { const f = formValues(form); const p = nextPreview(f, r.counters); replace(prev, h("div", { class: "tiny muted" }, "معاينة الرقم التالي"), h("div", { class: ["mono", p.ok ? "big" : "pri-urgent"] }, p.text), f.pattern.includes("{dept}") ? h("div", { class: "tiny muted" }, "DEPT = رمز الإدارة؛ يصبح للإدارة عدادها المستقل") : null); };
  form.addEventListener("input", upd); form.addEventListener("change", upd); upd();
  const m = modal({ title: "تعديل تسلسل الترقيم: " + r.name_ar, body: h("div", { class: "col" }, form, prev, h("div", { class: "note" }, "المعاينة محسوبة في المتصفح للتوضيح فقط؛ الرقم الفعلي يُحجز من الخادم لحظة الإصدار ويُضمن تفرده.")),
    footer: [btn("إلغاء", () => m.close()), btn("حفظ", async () => {
      const f = formValues(form);
      if (!nextPreview(f, []).ok) { toast(nextPreview(f, []).text, "bad"); return; }
      await api.put("/numbering/" + r.key, { ...f, padding: +f.padding });
      m.close(); toast("تم الحفظ", "ok"); reload();
    }, { kind: "primary" })] });
}

// ----------------------------------------------------------------- cover
const COVER_FIELDS = {
  letter_number: "رقم الوارد / الصادر", doc_code: "معرّف المستند", registered_at: "تاريخ ووقت التسجيل", letter_date: "تاريخ الخطاب", source: "جهة الوارد / المصدر",
  recipient: "الجهة المستقبلة", department: "الإدارة المختصة", document_type: "نوع المستند", subject: "الموضوع", summary: "ملخص الموضوع", confidentiality: "درجة السرية",
  priority: "درجة الأهمية", attachments_count: "عدد المرفقات", pages_count: "عدد الصفحات", receipt_method: "طريقة الاستلام / الإرسال", receiving_branch: "المقر",
  external_ref: "رقم الجهة المرجعي", registered_by: "سجّله", required_action: "الإجراء المطلوب", admin_notes: "ملاحظات إدارية",
};
const COVER_DEFAULT = { show_logo: true, show_qr: true, show_barcode: true, accent: "#106B62", header_lines: [], footer_note: "", fields: Object.keys(COVER_FIELDS) };
async function coverTab() {
  const [tpl, branding] = await Promise.all([api.get("/cover-template"), api.get("/public/branding").catch(() => ({}))]);
  const manage = can("settings.manage");
  const cfg = { ...COVER_DEFAULT, ...((tpl && tpl.config) || {}) };
  let order = [...cfg.fields.filter(k => COVER_FIELDS[k]), ...Object.keys(COVER_FIELDS).filter(k => !cfg.fields.includes(k))];
  const on = new Set(cfg.fields);
  const lines = textarea("header_lines", { rows: 3, value: (cfg.header_lines || []).join("\n"), placeholder: "سطر في كل سطر" });
  const foot = textarea("footer_note", { rows: 3, value: cfg.footer_note || "" });
  const accent = input("accent", { type: "color", value: cfg.accent || "#106B62" });
  const toggles = ["show_logo", "show_qr", "show_barcode"].map(k => h("input", { type: "checkbox", name: k, checked: cfg[k] !== false }));
  const list = h("div", { class: "cv-fields" });
  const mock = h("div");
  const drawList = () => replace(list, order.map((k, i) => h("div", { class: ["cv-f", !on.has(k) && "off"] },
    h("label", { class: "check grow" }, h("input", { type: "checkbox", checked: on.has(k), onchange: e => { e.target.checked ? on.add(k) : on.delete(k); drawList(); drawMock(); } }), COVER_FIELDS[k]),
    h("button", { type: "button", class: "icon-btn sm", title: "أعلى", disabled: i === 0, onclick: () => { [order[i - 1], order[i]] = [order[i], order[i - 1]]; drawList(); drawMock(); } }, "↑"),
    h("button", { type: "button", class: "icon-btn sm", title: "أسفل", disabled: i === order.length - 1, onclick: () => { [order[i + 1], order[i]] = [order[i], order[i + 1]]; drawList(); drawMock(); } }, "↓"))));
  const current = () => ({ show_logo: toggles[0].checked, show_qr: toggles[1].checked, show_barcode: toggles[2].checked, accent: accent.value,
    header_lines: lines.value.split("\n").map(s => s.trim()).filter(Boolean), footer_note: foot.value.trim(), fields: order.filter(k => on.has(k)) });
  const drawMock = () => {
    const c = current();
    replace(mock, h("div", { class: "cv-mock", style: { "--cv-accent": c.accent } },
      h("div", { class: "hdr" }, h("div", null, h("div", { class: "org" }, branding.org_name || "اسم المؤسسة"), branding.org_name_en ? h("div", { class: "org-en" }, branding.org_name_en) : null, c.header_lines.map(x => h("div", { class: "tiny" }, x))),
        c.show_logo ? (branding.has_logo ? h("img", { class: "logo", src: "/api/v1/public/logo", alt: "" }) : h("div", { class: "ph" }, "الشعار")) : null),
      h("div", { class: "ttl" }, "غلاف مستند"),
      h("table", null, h("tbody", null, c.fields.map(k => h("tr", null, h("td", { class: "k" }, COVER_FIELDS[k]), h("td", null, "…"))))),
      h("div", { class: "codes" }, c.show_barcode ? h("div", { class: "ph bc" }, "باركود") : h("span"), c.show_qr ? h("div", { class: "ph qr" }, "QR") : null),
      h("div", { class: "ft" }, c.footer_note)));
  };
  [lines, foot, accent, ...toggles].forEach(el => el.addEventListener("input", drawMock));
  toggles.forEach(el => el.addEventListener("change", drawMock));
  if (!manage) [lines, foot, accent, ...toggles].forEach(el => { el.disabled = true; });
  drawList(); drawMock();
  return h("div", { class: "grid g-2" },
    h("div", { class: "col gap-12" },
      field("أسطر الترويسة (أسفل اسم المؤسسة)", lines), field("ملاحظة التذييل", foot), h("div", { class: "row wrap gap-16" }, field("لون التمييز", accent),
        h("div", { class: "col" }, ["إظهار الشعار", "إظهار رمز QR للتحقق", "إظهار الباركود"].map((l, i) => h("label", { class: "check" }, toggles[i], l)))),
      h("div", null, h("div", { class: "section-title" }, "الحقول وترتيب ظهورها"), list),
      manage ? h("div", { class: "row" }, btn("حفظ القالب", async () => { await api.put("/cover-template", { name: (tpl && tpl.name) || "القالب الافتراضي", config: current() }); toast("تم حفظ قالب الغلاف — يُطبَّق على الأغلفة الجديدة", "ok"); }, { kind: "primary", ic: "check" }),
        btn("استعادة الترتيب الافتراضي", () => { order = Object.keys(COVER_FIELDS); drawList(); drawMock(); }, { kind: "ghost" })) : h("div", { class: "note" }, "عرض فقط — التعديل يتطلب صلاحية إدارة الإعدادات.")),
    h("div", null, h("div", { class: "section-title" }, "معاينة تقريبية"), mock, h("div", { class: "tiny muted mt-8" }, "الغلاف ورقة تعريفية فقط: لا يتضمن محتوى المستند ولا يمنح حامله صلاحية الاطلاع عليه.")));
}

// =========================================================== integrations ==
const DSTAT = { pending: ["بانتظار الإرسال", "info"], delivered: ["تم التسليم", "ok"], failed: ["فشل — ستُعاد المحاولة", "warn"], dead: ["متوقف نهائيًا", "bad"] };
const LSTAT = { ok: ["ناجح", "ok"], error: ["خطأ", "bad"], duplicate: ["مكرر (Idempotency)", "info"] };
const ASTAT = { configured: ["مُعد", "ok"], active: ["نشط", "ok"], available: ["متاح — غير مربوط", "info"], not_configured: ["غير مُعد", ""] };
const EVENTS = ["*", "task.*", "task.created", "task.updated", "request.*", "request.created", "request.submitted", "request.stage_activated", "request.closed",
  "letter.*", "letter.registered", "letter.draft_created", "letter.issued", "letter.dispatched", "letter.delivered", "document.archived",
  "access.requested", "access.approved", "employee.created", "employee.updated", "employee.position_changed", "user.created"];

export async function integrations(_, query) {
  const head = pageHead({ title: "التكاملات", sub: "مفاتيح API لأنظمة خارجية، واشتراكات Webhook، وسجل التبادل وحالة المحولات", crumbs: [{ label: "الإعدادات", href: "/settings" }, { label: "التكاملات" }],
    actions: [h("a", { class: "btn", href: "/api/v1/docs", target: "_blank", rel: "noopener" }, icon("link"), "توثيق OpenAPI")] });
  if (!can("integration.manage")) return h("div", null, head, empty("لا تملك صلاحية إدارة التكاملات", "", "lock"));
  return tabbed([
    { key: "clients", label: "مفاتيح API", fn: clientsTab }, { key: "webhooks", label: "Webhooks", fn: webhooksTab },
    { key: "deliveries", label: "سجل التسليم", fn: deliveriesTab }, { key: "logs", label: "سجل التكامل", fn: logsTab },
    { key: "adapters", label: "حالة المحولات", fn: adaptersTab }, { key: "contract", label: "عقد تكامل المهام", fn: contractTab },
  ], query, head);
}

async function clientsTab() {
  const wrap = h("div");
  const [scopes, roles] = await Promise.all([api.get("/integration/scopes"), can("roles.view") ? api.get("/roles").catch(() => []) : []]);
  const load = () => section(wrap, async () => {
    const r = await api.get("/integration/clients");
    return table({ rows: r.items, emptyText: "لا توجد مفاتيح API", rowClass: c => (c.is_active ? "" : "faint"), columns: [
      { label: "العميل", render: c => h("div", null, h("div", { class: "bold" }, c.name), h("div", { class: "tiny mono muted" }, `eims_${c.key_prefix}_…`)) },
      { label: "النطاقات", render: c => chips(c.scopes.length > 4 ? [...c.scopes.slice(0, 4), `+${c.scopes.length - 4}`] : c.scopes) },
      { label: "أدوار حساب الخدمة", render: c => h("span", { class: "small" }, c.roles.map(x => x.name_ar).join("، ") || "—") },
      { label: "الحالة", render: c => badge(!c.is_active ? "revoked" : c.expires_at && new Date(c.expires_at) < new Date() ? "expired" : "active", !c.is_active ? "ملغى" : undefined) },
      { label: "ينتهي", render: c => h("span", { class: "small" }, c.expires_at ? dt(c.expires_at, false) : "بدون") },
      { label: "آخر استخدام", render: c => h("span", { class: "small" }, c.last_used_at ? rel(c.last_used_at) : "لم يُستخدم") },
      { label: "", render: c => h("div", { class: "row" },
        btn("تعديل", () => clientDialog(c), { small: true, kind: "ghost", ic: "edit" }),
        c.is_active ? btn("تدوير المفتاح", async () => {
          if (!(await confirmDialog(`إصدار مفتاح جديد لـ «${c.name}». سيتوقف المفتاح الحالي فورًا.`, { title: "تدوير مفتاح API", ok: "تدوير", danger: true }))) return;
          const res = await api.post(`/integration/clients/${c.id}/rotate`); load(); onceBox("المفتاح الجديد", res.api_key, res.notice);
        }, { small: true, ic: "refresh" }) : btn("تفعيل", async () => { await api.patch(`/integration/clients/${c.id}`, { is_active: true }); toast("تم التفعيل", "ok"); load(); }, { small: true }),
        c.is_active ? btn("إلغاء", async () => {
          const reason = await confirmDialog(`إلغاء مفتاح «${c.name}» وإيقاف حساب الخدمة المرتبط به.`, { title: "إلغاء مفتاح API", ok: "إلغاء المفتاح", danger: true, reason: true, reasonRequired: false, reasonLabel: "السبب (اختياري)" });
          if (reason === false) return;
          await api.post(`/integration/clients/${c.id}/revoke`, { reason: reason || null }); toast("تم الإلغاء", "ok"); load();
        }, { small: true, kind: "danger" }) : null) },
    ] });
  });
  function scopePicker(selected) {
    const sel = new Set(selected || []);
    const filter = input("scope_q", { placeholder: "تصفية النطاقات…" });
    const box = h("div", { class: "scope-box" });
    const cnt = h("span", { class: "tiny muted" });
    const item = (code, label, sens) => h("label", { class: "check small", dataset: { s: (code + " " + label).toLowerCase() } },
      h("input", { type: "checkbox", checked: sel.has(code), onchange: e => { e.target.checked ? sel.add(code) : sel.delete(code); cnt.textContent = `${sel.size} محدد`; } }),
      h("span", { class: "mono" }, code), h("span", { class: "muted" }, label), sens ? h("span", { class: "badge warn" }, "حساس") : null);
    const cats = [...new Set(scopes.permissions.map(p => p.category))];
    replace(box, h("div", { class: "section-title" }, "فئات كاملة"), scopes.wildcards.map(w => item(w.scope, `${w.codes.length} صلاحية`)),
      cats.map(cat => [h("div", { class: "section-title" }, cat), scopes.permissions.filter(p => p.category === cat).map(p => item(p.code, p.name_ar, p.sensitive))]));
    filter.addEventListener("input", () => { const q = filter.value.trim().toLowerCase(); box.querySelectorAll("label.check").forEach(l => l.classList.toggle("hidden", !!q && !l.dataset.s.includes(q))); });
    cnt.textContent = `${sel.size} محدد`;
    const el = h("div", { class: "col" }, h("div", { class: "row" }, filter, cnt), box, h("div", { class: "tiny muted" }, scopes.note));
    el.value = () => [...sel];
    return el;
  }
  function clientDialog(c) {
    const name = input("name", { value: c ? c.name : "" });
    const exp = input("expires_at", { type: "date", value: c && c.expires_at ? c.expires_at.slice(0, 10) : "" });
    const sp = scopePicker(c ? c.scopes : []);
    const roleOpts = (roles || []).filter(r => !r.is_protected);
    const roleSel = roleOpts.length ? h("select", { class: "input", multiple: true, size: 6 }, roleOpts.map(r => h("option", { value: r.code, selected: !!(c && c.roles.some(x => x.code === r.code)) }, r.name_ar))) : null;
    const m = modal({ title: c ? `تعديل عميل API: ${c.name}` : "عميل API جديد", size: "wide", body: h("div", { class: "col" },
      h("div", { class: "form-grid" }, field("اسم النظام / العميل", name, { required: true }), field("تاريخ انتهاء المفتاح", exp, { hint: "اختياري" })),
      field("النطاقات (Scopes)", sp, { required: true }),
      roleSel ? field("أدوار حساب الخدمة", roleSel, { hint: "النطاق يحدّ من صلاحيات الأدوار ولا يضيف عليها. الأدوار المحمية غير متاحة. يتطلب صلاحية إسناد الأدوار." }) : h("div", { class: "note" }, "لا يمكن عرض الأدوار بصلاحياتك الحالية؛ سيُنشأ حساب الخدمة بدون أدوار."),
      c ? null : h("div", { class: "note info" }, "يُنشأ حساب خدمة مستقل لهذا العميل، ويُعرض المفتاح مرة واحدة فقط بعد الحفظ.")),
    footer: [btn("إلغاء", () => m.close()), btn(c ? "حفظ" : "إنشاء المفتاح", async () => {
      const scopesV = sp.value();
      if (!name.value.trim() || !scopesV.length) { toast("أدخل الاسم وحدد نطاقًا واحدًا على الأقل", "bad"); return; }
      const roleCodes = roleSel ? [...roleSel.selectedOptions].map(o => o.value) : [];
      const body = { name: name.value.trim(), scopes: scopesV, expires_at: exp.value ? exp.value + "T23:59:59Z" : null };
      if (c) {
        const prev = c.roles.map(r => r.code).sort().join(",");
        if (roleSel && roleCodes.sort().join(",") !== prev) body.role_codes = roleCodes;
        await api.patch(`/integration/clients/${c.id}`, body); m.close(); toast("تم الحفظ", "ok"); load();
      } else {
        const res = await api.post("/integration/clients", { ...body, role_codes: roleCodes });
        m.close(); load(); onceBox("مفتاح API الجديد", res.api_key, res.notice);
      }
    }, { kind: "primary" })] });
  }
  load();
  return h("div", null, h("div", { class: "row between mb-12" }, h("div", { class: "small muted" }, "كل مفتاح مرتبط بحساب خدمة، وكل طلب به مسجّل في سجل التكامل وسجل التدقيق."),
    btn("عميل API جديد", () => clientDialog(null), { kind: "primary", small: true, ic: "plus" })), wrap);
}

async function webhooksTab() {
  const wrap = h("div");
  const load = () => section(wrap, async () => {
    const r = await api.get("/integration/webhooks");
    return table({ rows: r.items, emptyText: "لا توجد اشتراكات Webhook", rowClass: s => (s.is_active ? "" : "faint"), columns: [
      { label: "الاشتراك", render: s => h("div", null, h("div", { class: "bold" }, s.name), h("div", { class: "tiny ltr muted" }, s.url)) },
      { label: "الأحداث", render: s => chips(s.events) },
      { label: "التسليم", render: s => h("div", { class: "tiny" }, `تم: ${num(s.deliveries.delivered)} · معلّق: ${num(s.deliveries.pending)} · فشل: ${num(s.deliveries.failed)} · متوقف: ${num(s.deliveries.dead)}`) },
      { label: "الحالة", render: s => badge(s.is_active ? "active" : "inactive") },
      { label: "", render: s => h("div", { class: "row" },
        s.is_active ? btn("اختبار", async () => { await api.post(`/integration/webhooks/${s.id}/test`); toast("أُضيف حدث اختبار موقّع إلى قائمة التسليم", "ok"); load(); }, { small: true, ic: "play" }) : null,
        btn("تعديل", () => webhookDialog(s), { small: true, kind: "ghost", ic: "edit" }),
        btn("تدوير السر", async () => {
          if (!(await confirmDialog("إصدار سر توقيع جديد. سيتوقف التحقق بالسر الحالي فورًا لدى المستقبِل.", { title: "تدوير سر Webhook", ok: "تدوير", danger: true }))) return;
          const res = await api.post(`/integration/webhooks/${s.id}/rotate-secret`); load(); onceBox("سر التوقيع الجديد", res.secret, res.notice);
        }, { small: true, ic: "refresh" }),
        s.is_active ? btn("إيقاف", async () => {
          if (!(await confirmDialog(`إيقاف الاشتراك «${s.name}». يُحتفظ بسجل التسليم، ويُحذف الاشتراك نهائيًا فقط إن لم يكن له سجل.`, { title: "إيقاف اشتراك", ok: "إيقاف", danger: true }))) return;
          const res = await api.del(`/integration/webhooks/${s.id}`); toast(res.result === "deleted" ? "تم حذف الاشتراك" : "تم إيقاف الاشتراك", "ok"); load();
        }, { small: true, kind: "danger" }) : btn("تفعيل", async () => { await api.patch(`/integration/webhooks/${s.id}`, { is_active: true }); toast("تم التفعيل", "ok"); load(); }, { small: true })) },
    ] });
  });
  function webhookDialog(s) {
    const name = input("name", { value: s ? s.name : "" });
    const url = input("url", { value: s ? s.url : "", dir: "ltr", placeholder: "https://example.org/eims/webhook" });
    const chosen = new Set(s ? s.events : ["task.*"]);
    const evBox = h("div", { class: "row wrap" }, EVENTS.map(e => h("label", { class: "check small" }, h("input", { type: "checkbox", checked: chosen.has(e), onchange: ev => { ev.target.checked ? chosen.add(e) : chosen.delete(e); } }), h("span", { class: "mono" }, e))));
    const extra = input("extra", { dir: "ltr", placeholder: "أحداث أخرى مفصولة بفاصلة", value: s ? s.events.filter(e => !EVENTS.includes(e)).join(", ") : "" });
    const m = modal({ title: s ? "تعديل اشتراك Webhook" : "اشتراك Webhook جديد", size: "wide", body: h("div", { class: "col" },
      h("div", { class: "form-grid" }, field("الاسم", name, { required: true }), field("عنوان الاستقبال (URL)", url, { required: true, hint: "يجب أن يكون https في بيئة الإنتاج" })),
      field("الأحداث", evBox, { hint: "* لكل الأحداث، و task.* لكل أحداث المهام" }), field("أحداث إضافية", extra),
      s ? null : h("div", { class: "note info" }, "يُعرض سر التوقيع مرة واحدة بعد الإنشاء. كل طلب يحمل الترويسة X-EIMS-Signature: sha256=<HMAC>.")),
    footer: [btn("إلغاء", () => m.close()), btn(s ? "حفظ" : "إنشاء", async () => {
      const events = [...chosen, ...extra.value.split(",").map(x => x.trim()).filter(Boolean)];
      const body = { name: name.value.trim(), url: url.value.trim(), events: [...new Set(events)] };
      if (s) { await api.patch(`/integration/webhooks/${s.id}`, body); m.close(); toast("تم الحفظ", "ok"); load(); return; }
      const res = await api.post("/integration/webhooks", body); m.close(); load(); onceBox("سر توقيع Webhook", res.secret, res.notice);
    }, { kind: "primary" })] });
  }
  load();
  return h("div", null, h("div", { class: "row between mb-12" }, h("div", { class: "small muted" }, "تُرسل الأحداث من صندوق صادر مع إعادة المحاولة تلقائيًا عند الفشل."),
    btn("اشتراك جديد", () => webhookDialog(null), { kind: "primary", small: true, ic: "plus" })), wrap);
}

async function deliveriesTab() {
  const state = { status: "", page: 1 };
  const wrap = h("div");
  const load = () => section(wrap, async () => {
    const r = await api.get("/integration/deliveries", { ...state, size: 25 });
    return h("div", null, table({ rows: r.items, emptyText: "لا توجد عمليات تسليم", columns: [
      { label: "الوقت", render: d => h("span", { class: "small nowrap" }, dt(d.created_at)) },
      { label: "الاشتراك", render: d => d.subscription },
      { label: "الحدث", render: d => h("span", { class: "mono small" }, d.event_type) },
      { label: "الحالة", render: d => tag(DSTAT, d.status) },
      { label: "المحاولات", render: d => num(d.attempts) },
      { label: "المحاولة التالية", render: d => h("span", { class: "small" }, d.next_attempt_at ? dt(d.next_attempt_at) : "—") },
      { label: "آخر رد", render: d => (d.last_status_code ? h("span", { class: "mono" }, d.last_status_code) : null) },
      { label: "آخر خطأ", render: d => (d.last_error ? h("span", { class: "tiny pri-urgent", title: d.last_error }, d.last_error.slice(0, 80)) : null) },
      { label: "", render: d => (d.status === "failed" || d.status === "dead" ? btn("إعادة المحاولة", async () => { await api.post(`/integration/deliveries/${d.id}/retry`); toast("أُعيد للجدولة", "ok"); load(); }, { small: true, ic: "refresh" }) : h("span", { class: "tiny muted" }, dt(d.delivered_at))) },
    ] }), pager(r, p => { state.page = p; load(); }));
  });
  load();
  return h("div", null, h("div", { class: "filters mb-12" }, select("status", [["", "كل الحالات"], ...Object.entries(DSTAT).map(([k, v]) => [k, v[0]])], "", { onchange: e => { state.status = e.target.value; state.page = 1; load(); } })), wrap);
}

async function logsTab() {
  const state = { direction: "", status: "", page: 1 };
  const wrap = h("div");
  const load = () => section(wrap, async () => {
    const r = await api.get("/integration/logs", { ...state, size: 25 });
    return h("div", null, table({ rows: r.items, emptyText: "لا توجد عمليات تكامل مسجلة", columns: [
      { label: "الوقت", render: x => h("span", { class: "small nowrap" }, dt(x.created_at)) },
      { label: "الاتجاه", render: x => (x.direction === "inbound" ? "وارد" : x.direction === "outbound" ? "صادر" : x.direction) },
      { label: "النظام", render: x => h("span", { class: "mono" }, x.system) },
      { label: "العملية", render: x => h("span", { class: "mono small" }, x.operation) },
      { label: "النتيجة", render: x => h("div", { class: "row gap-4" }, tag(LSTAT, x.status), x.http_status ? h("span", { class: "mono tiny" }, x.http_status) : null) },
      { label: "مفتاح التكرار", render: x => (x.idempotency_key ? h("span", { class: "mono tiny" }, x.idempotency_key) : null) },
      { label: "المدة", render: x => (x.duration_ms !== null ? h("span", { class: "tiny ltr" }, `${x.duration_ms} ms`) : null) },
      { label: "التفاصيل", render: x => (x.detail ? h("span", { class: "tiny", title: x.detail }, x.detail.slice(0, 90)) : null) },
    ] }), pager(r, p => { state.page = p; load(); }));
  });
  load();
  const sel = (n, o) => select(n, o, "", { onchange: e => { state[n] = e.target.value; state.page = 1; load(); } });
  return h("div", null, h("div", { class: "filters mb-12" }, sel("direction", [["", "كل الاتجاهات"], ["inbound", "وارد"], ["outbound", "صادر"]]), sel("status", [["", "كل النتائج"], ...Object.entries(LSTAT).map(([k, v]) => [k, v[0]])])), wrap);
}

async function adaptersTab() {
  const r = await api.get("/integration/adapters");
  const kv = obj => dl(Object.entries(obj).map(([k, v]) => [k, h("span", { class: "small ltr" }, Array.isArray(v) ? v.join(" · ") : typeof v === "object" && v ? JSON.stringify(v) : String(v ?? "—"))]));
  return h("div", { class: "grid g-2" }, r.items.map(a => card(h("div", { class: "row grow" }, h("h3", { class: "grow" }, a.label), tag(ASTAT, a.status)), h("div", { class: "col" },
    h("div", { class: "small" }, a.detail),
    a.provider ? h("div", { class: "tiny muted" }, "المزود: ", h("span", { class: "mono" }, a.provider)) : null,
    a.outbox && Object.keys(a.outbox).length ? h("div", { class: "tiny" }, "صندوق البريد الصادر: ", Object.entries(a.outbox).map(([k, v]) => `${k}: ${num(v)}`).join(" · ")) : null,
    a.service === "task_management" ? dl([["عملاء API للمهام", num(a.api_clients)], ["اشتراكات Webhook للمهام", num(a.webhook_subscriptions)], ["مهام مرتبطة بنظام خارجي", num(a.linked_tasks)],
      ["آخر طلب وارد", a.last_inbound_at ? dt(a.last_inbound_at) : "لا يوجد"], ["المحول", a.adapter ? h("span", { class: "mono small" }, a.adapter.name) : null]]) : null,
    a.last_check_at ? h("div", { class: "tiny muted" }, `آخر فحص: ${dt(a.last_check_at)} — ${a.last_check_detail || ""}`) : null,
    a.settings && Object.keys(a.settings).length ? kv(a.settings) : null))));
}

function contractTab() {
  const code = (...lines) => h("pre", { class: "code-box" }, lines.join("\n"));
  return h("div", { class: "col gap-12" },
    h("div", { class: "note info" }, "عقد REST بإصدار v1 يتيح لنظام إدارة مهام خارجي إنشاء المهام وتحديثها ومزامنة التغييرات، بمفتاح API له نطاق tasks. التوثيق التفاعلي الكامل في ",
      h("a", { href: "/api/v1/docs", target: "_blank", rel: "noopener" }, "/api/v1/docs"), " (OpenAPI)."),
    card("الترويسات المطلوبة", code("Authorization: Bearer eims_<prefix>_<secret>", "Idempotency-Key: <معرّف فريد لكل عملية كتابة>", "Content-Type: application/json"),
      { actions: [h("span", { class: "tiny muted" }, "إعادة الطلب بنفس Idempotency-Key تُرجع النتيجة الأصلية دون تكرار")] }),
    card("إنشاء أو تحديث مهمة من النظام الخارجي", h("div", null, code("PUT /api/v1/integration/v1/tasks/{system}/{external_id}", "",
      '{ "title": "…", "description": "…", "status": "assigned", "priority": "normal",', '  "start_at": "2026-01-01T08:00:00Z", "due_at": "2026-01-05T15:00:00Z",', '  "progress": 0, "request_id": null, "assignees": ["username"] }'),
      h("div", { class: "tiny muted mt-8" }, "system: اسم النظام الخارجي (حروف وأرقام و . _ -)، external_id: معرّف المهمة لديه. assignees أسماء مستخدمين؛ حذفها يعني عدم تغيير المكلّفين."))),
    card("سحب التغييرات", h("div", null, code("GET /api/v1/integration/v1/tasks/changes?since=2026-01-01T00:00:00Z"),
      h("div", { class: "tiny muted mt-8" }, "يعيد items و has_more و next_since؛ استخدم next_since في الطلب التالي."))),
    card("تحديث حالة مهمة", h("div", null, code("POST /api/v1/integration/v1/tasks/{task_id}/status", "", '{ "status": "in_progress", "note": "…", "progress": 40 }'),
      h("div", { class: "tiny muted mt-8" }, "الحالات: pending, assigned, in_progress, under_review, blocked, returned, completed, cancelled"))),
    card("الإشعارات الصادرة (Webhooks)", h("div", null, code("X-EIMS-Signature: sha256=<HMAC-SHA256(جسم الطلب، سر الاشتراك)>", "X-EIMS-Event: task.updated", "X-EIMS-Delivery: <معرّف التسليم>"),
      h("div", { class: "tiny muted mt-8" }, "تحقق من التوقيع بمقارنة HMAC لجسم الطلب الخام بالسر المعروض عند إنشاء الاشتراك. أحداث المهام: task.created و task.updated."))),
    card("اختبار الاتصال", code("GET /api/v1/integration/v1/ping")));
}

// ================================================================ backups ==
const BSTAT = { completed: ["مكتملة", "info"], verified: ["تم التحقق", "ok"], verify_failed: ["فشل التحقق", "bad"], failed: ["فشلت", "bad"], deleted: ["محذوفة", ""] };
export async function backups() {
  const head = pageHead({ title: "النسخ الاحتياطي", sub: "نسخ مشفّرة لقاعدة البيانات ومجلد التخزين مع التحقق من سلامتها", crumbs: [{ label: "الإعدادات", href: "/settings" }, { label: "النسخ الاحتياطي" }] });
  if (!can("backup.manage")) return h("div", null, head, empty("لا تملك صلاحية إدارة النسخ الاحتياطي", "", "lock"));
  const wrap = h("div");
  const info = h("div");
  const result = h("div");
  let page = 1;
  const load = () => section(wrap, async () => {
    const r = await api.get("/backups", { page, size: 20 });
    const c = r.config;
    replace(info, card("الإعدادات", h("div", { class: "col dl-compact" }, dl([["قاعدة البيانات", c.engine === "sqlite" ? "SQLite" : "PostgreSQL"], ["النسخ المدمج", c.supported ? "مدعوم" : "غير مدعوم لهذا المحرك"],
      ["نسخة يومية تلقائية", c.daily ? "مفعّلة" : "غير مفعّلة"], ["عدد النسخ المحتفظ بها", c.keep], ["التشفير", c.encryption], ["المجلد", h("span", { class: "mono tiny" }, c.directory)]]),
      c.note ? h("div", { class: "note warn" }, c.note) : null),
      { actions: [c.supported ? btn("إنشاء نسخة الآن", async () => { const b = await api.post("/backups"); toast(`تم إنشاء النسخة ${b.file_name}`, "ok"); load(); }, { kind: "primary", small: true, ic: "backup" }) : null] }));
    return h("div", null, table({ rows: r.items, emptyText: "لا توجد نسخ احتياطية بعد", columns: [
      { label: "الملف", render: b => h("div", null, h("div", { class: "mono small" }, b.file_name), h("div", { class: "tiny muted" }, h("span", { class: "ltr" }, bytes(b.size)), " · ", b.started_by ? "يدوي" : "مجدول")) },
      { label: "التاريخ", render: b => h("span", { class: "small nowrap" }, dt(b.created_at)) },
      { label: "SHA-256", render: b => (b.sha256 ? h("span", { class: "mono tiny", title: b.sha256 }, b.sha256.slice(0, 12) + "…") : null) },
      { label: "الحالة", render: b => tag(BSTAT, b.status) },
      { label: "آخر تحقق", render: b => h("span", { class: "small nowrap" }, b.verified_at ? dt(b.verified_at) : "لم يُتحقق") },
      { label: "", render: b => (["completed", "verified", "verify_failed"].includes(b.status) && c.supported ? btn("تحقق", async () => {
        const v = await api.post(`/backups/${b.id}/verify`);
        replace(result, h("div", { class: ["note mb-12", v.ok ? "info" : "warn"] }, h("b", null, v.ok ? `النسخة ${v.file} سليمة` : `فشل التحقق من ${v.file || b.file_name}`),
          h("div", { class: "small" }, v.ok ? `سلامة قاعدة البيانات: ${v.integrity} — الجداول: ${num(v.tables)} — ملفات التخزين: ${num(v.storage_files)}` : v.error || "")));
        toast(v.ok ? "تم التحقق: النسخة سليمة" : "فشل التحقق من النسخة", v.ok ? "ok" : "bad"); load();
      }, { small: true, ic: "shield" }) : null) },
    ] }), pager(r, p => { page = p; load(); }));
  });
  load();
  return h("div", null, head,
    h("div", { class: "grid g-side" },
      h("div", null, result, h("div", { class: "card" }, wrap)),
      h("div", { class: "col gap-12" }, info,
        card("الاستعادة", h("div", { class: "col small" },
          h("p", null, "الاستعادة غير متاحة من الواجهة عمدًا. تتم من سطر الأوامر على الخادم بعد إيقاف التطبيق:"),
          h("pre", { class: "code-box" }, "python -m app.cli restore <file> --yes"),
          h("p", { class: "muted" }, "مع PostgreSQL تُستخدم الأدوات الأصلية pg_dump للنسخ و pg_restore للاستعادة، مع نسخ مجلد التخزين المشفّر بجانب كل نسخة."),
          h("div", { class: "note warn" }, "تحقق من النسخة قبل الاعتماد عليها، واحتفظ بنسخة خارج الخادم."))))));
}

// ================================================================= health ==
export async function health() {
  const head = pageHead({ title: "حالة النظام", sub: "مؤشرات تشغيلية مباشرة من الخادم", crumbs: [{ label: "الإعدادات", href: "/settings" }, { label: "حالة النظام" }],
    actions: [can("system.health") ? btn("تحديث", () => load(), { ic: "refresh" }) : null] });
  if (!can("system.health")) return h("div", null, head, empty("لا تملك صلاحية مراقبة حالة النظام", "", "lock"));
  const wrap = h("div");
  const st = (v, okText = "سليم", badText = "خلل") => (v === null ? h("span", { class: "badge" }, "غير مُعد") : h("span", { class: ["badge", v ? "ok" : "bad"] }, icon(v ? "check" : "alert"), v ? okText : badText));
  const box = (title, ic, status, rows, extra) => card(h("div", { class: "row grow" }, icon(ic), h("h3", { class: "grow" }, title), status), h("div", null, dl(rows), extra || null));
  const load = () => section(wrap, async () => {
    const s = await api.get("/system/health");
    const sch = s.scheduler || {}, errs = Object.entries(sch.errors || {});
    const used = s.storage.total_gb ? Math.round(100 * (1 - s.storage.free_gb / s.storage.total_gb)) : 0;
    return h("div", null, h("div", { class: "tiny muted mb-8" }, `وقت الخادم: ${dt(s.time)}`), h("div", { class: "grid g-3" },
      box("قاعدة البيانات", "layers", st(s.database.ok), [["المحرك", s.database.engine === "sqlite" ? "SQLite" : "PostgreSQL"]]),
      box("التخزين", "archive", st(s.storage.ok), [["المساحة الحرة", h("span", { class: "ltr" }, `${s.storage.free_gb} GB / ${s.storage.total_gb} GB`)], ["الملفات المخزنة", num(s.storage.files)], ["المستندات", num(s.storage.documents)]],
        h("div", { class: "progress mt-8", title: `مستخدم ${used}%` }, h("i", { class: used > 90 ? "bad" : "", style: { width: used + "%" } }))),
      box("المجدول", "clock", errs.length ? h("span", { class: "badge warn" }, icon("alert"), `${errs.length} خطأ`) : st(!!sch.running, "يعمل", "متوقف"),
        [["آخر تشغيل", sch.last_run ? rel(sch.last_run) : "لم يعمل بعد"], ["الفاصل", sch.interval_s ? `${sch.interval_s} ثانية` : null], ["عدد الدورات", num(sch.runs)], ["المهام", h("span", { class: "tiny mono" }, (sch.jobs || []).join(" · "))]],
        errs.length ? h("div", { class: "note warn mt-8 tiny" }, errs.map(([k, v]) => h("div", null, h("b", { class: "mono" }, k), ": ", v))) : null),
      box("البريد الإلكتروني", "mail", st(s.email.configured ? true : null, "مُعد"), [["في الانتظار", num(s.email.queued)], ["لم تُرسل لعدم ضبط الخادم", num(s.email.not_configured)]],
        s.email.configured ? null : h("div", { class: "tiny muted mt-8" }, "لا تُرسل أي رسائل بريد حتى يُضبط خادم SMTP؛ تصل الإشعارات داخل النظام فقط.")),
      box("فحص البرمجيات الخبيثة", "shield", st(s.malware_scanner.clamav_configured ? true : null, "ClamAV مُعد"), [["ClamAV", s.malware_scanner.clamav_configured ? "مُعد" : "غير مُعد"], ["الفحص المدمج (نوع الملف ومحتواه)", s.malware_scanner.builtin_checks ? "يعمل" : "متوقف"]]),
      box("التعرف الضوئي (OCR)", "eye", st(s.ocr.configured ? true : null, "مُعد"), [["محرك OCR", s.ocr.configured ? "مُعد" : "غير مُعد"], ["استخراج نص PDF", s.ocr.pdf_text_extraction ? "متاح" : "غير متاح"]]),
      box("Webhooks", "plug", s.webhooks.failed ? h("span", { class: "badge warn" }, `${num(s.webhooks.failed)} فشل`) : st(true), [["في الانتظار", num(s.webhooks.pending)], ["فاشلة / متوقفة", num(s.webhooks.failed)]],
        can("integration.manage") ? h("div", { class: "mt-8" }, linkBtn("سجل التسليم", "/integrations?tab=deliveries", { small: true })) : null),
      box("سجل التدقيق", "log", h("span", { class: "badge brand" }, num(s.audit.entries)), [["عدد القيود", num(s.audit.entries)]],
        can("audit.view") ? h("div", { class: "mt-8" }, linkBtn("فتح السجل والتحقق من سلامته", "/audit", { small: true })) : null),
      box("آخر نسخة احتياطية", "backup", s.backup ? tag(BSTAT, s.backup.status) : h("span", { class: "badge warn" }, "لا توجد"),
        s.backup ? [["الملف", h("span", { class: "mono tiny" }, s.backup.file_name)], ["التاريخ", `${dt(s.backup.created_at)} (${rel(s.backup.created_at)})`], ["الحجم", h("span", { class: "ltr" }, bytes(s.backup.size))], ["آخر تحقق", s.backup.verified_at ? dt(s.backup.verified_at) : "لم يُتحقق"]] : [["الحالة", "لم تُنشأ أي نسخة احتياطية بعد"]],
        can("backup.manage") ? h("div", { class: "mt-8" }, linkBtn("إدارة النسخ", "/backups", { small: true })) : null),
      box("إعدادات الأمان", "lock", h("span", { class: ["badge", s.security.environment === "production" ? "brand" : "warn"] }, s.security.environment),
        [["إلزام التحقق بخطوتين", st(s.security.mfa_enforced, "مفعّل", "غير مفعّل")], ["ملفات تعريف آمنة (Secure cookies)", st(s.security.secure_cookies, "مفعّلة", "غير مفعّلة")], ["البيئة", h("span", { class: "mono" }, s.security.environment)]])));
  });
  load();
  return h("div", null, head, wrap);
}
