// Employees: directory and the unified employee file (personal, job, administrative, history, documents, tasks).
import { api } from "../core/api.js";
import { go, setQuery } from "../core/router.js";
import { can, session } from "../core/session.js";
import * as lk from "../core/lookups.js";
import { dt, date, statusLabel } from "../core/fmt.js";
import {
  h, replace, icon, pageHead, card, table, pager, badge, levelBadge, btn, linkBtn, field, input, select, textarea, checkbox, formValues,
  dropzone, modal, confirmDialog, toast, tabs, section, empty, errorBox, dl, debounce, avatar,
} from "../core/ui.js";
import { EMP_STATUS, ASSIGN_TYPES, REL_TYPES, REL_PHRASE, empStatus, demoTag, lines, personAvatar, unitTreeOpts, personCardView, openPersonCard, authorityLine } from "./org.js";

const GENDER = { male: "ذكر", female: "أنثى" };
const DOC_KINDS = { cv: "سيرة ذاتية", qualification: "مؤهل علمي", contract: "عقد", employment: "مستند تعيين", decision: "قرار", delegation: "تفويض", other: "أخرى" };
const EVENTS = { hire: "تعيين", promotion: "ترقية", transfer: "نقل", position_change: "تغيير منصب", assignment: "تكليف", delegation: "تفويض",
  responsibility_change: "تعديل المسؤوليات", status_change: "تغيير الحالة", data_change: "تحديث بيانات" };
const FIELDS = { employee_no: "الرقم الوظيفي", full_name_ar: "الاسم", full_name_en: "الاسم بالإنجليزية", national_id: "الرقم القومي", birth_date: "تاريخ الميلاد",
  gender: "النوع", address: "العنوان", emergency_contact: "جهة الاتصال للطوارئ", phone: "الهاتف", email: "البريد", hire_date: "تاريخ التعيين",
  contract_type: "نوع التعاقد", work_location: "مكان العمل", job_grade: "الدرجة الوظيفية" };
const SENSITIVE = [["national_id", "الرقم القومي"], ["birth_date", "تاريخ الميلاد"], ["address", "العنوان"], ["emergency_contact", "جهة الاتصال للطوارئ"]];
const bust = {}; // employee id -> timestamp of the last photo upload (cache busting)
const today = () => new Date().toISOString().slice(0, 10);

function photo(p, cls = "") {
  const a = avatar(p.full_name_ar || p.name || "?", cls);
  if (p.has_photo) {
    const ini = a.textContent;
    const img = h("img", { src: `/api/v1/employees/${p.id}/photo${bust[p.id] ? "?v=" + bust[p.id] : ""}`, alt: "" });
    img.addEventListener("error", () => { a.textContent = ini; });
    replace(a, img);
  }
  return a;
}
const posLabel = x => `${x.title_ar}${x.occupants && x.occupants.length ? " (مشغول)" : ""}${x.status !== "approved" ? " — " + statusLabel(x.status) : ""}`;

// ------------------------------------------------------------------ list
export async function list(_, query) {
  const units = await lk.units().catch(() => []);
  const state = { q: query.q || "", unit_id: query.unit_id || "", status: query.status || "", page: +query.page || 1 };
  const body = h("div");
  const load = () => section(body, async () => {
    setQuery({ ...state, page: state.page > 1 ? state.page : "" });
    const r = await api.get("/employees", state);
    return h("div", null, table({ rows: r.items, onRow: e => go("/employees/" + e.id), emptyText: "لا يوجد موظفون ضمن نطاقك", columns: [
      { label: "الموظف", render: e => h("div", { class: "row" }, personAvatar({ id: e.id, name: e.full_name_ar, has_photo: e.has_photo }),
        h("div", null, h("a", { href: "#/employees/" + e.id, class: "bold" }, e.full_name_ar), e.full_name_en ? h("div", { class: "tiny muted ltr" }, e.full_name_en) : null)) },
      { label: "الرقم الوظيفي", render: e => h("span", { class: "mono" }, e.employee_no) },
      { label: "المنصب", render: e => e.position_title },
      { label: "الوحدة", render: e => (e.unit_id ? h("a", { href: "#/org/units/" + e.unit_id }, e.unit_name) : null) },
      { label: "الحالة", render: e => empStatus(e.employment_status) },
      { label: "حساب المستخدم", render: e => (e.user ? h("span", { class: "mono small" }, e.user.username) : h("span", { class: "faint small" }, "بدون حساب")) },
      { label: "", render: e => demoTag(e) },
    ] }), pager(r, p => { state.page = p; load(); }));
  });
  const q = input("q", { type: "search", value: state.q, class: "input wide",
    placeholder: can("employees.view_sensitive") ? "بحث بالاسم، الرقم الوظيفي، البريد، الهاتف أو الرقم القومي كاملًا" : "بحث بالاسم، الرقم الوظيفي، البريد أو الهاتف" });
  q.addEventListener("input", debounce(() => { state.q = q.value.trim(); state.page = 1; load(); }));
  const ch = (name, opts) => select(name, opts, state[name], { onchange: e => { state[name] = e.target.value; state.page = 1; load(); } });
  load();
  return h("div", null,
    pageHead({ title: "الموظفون", sub: "سجل الموظفين الموحد — يظهر لك الموظفون ضمن نطاق صلاحياتك", actions: [
      can("employees.create") ? btn("إضافة موظف", () => employeeDialog(null), { kind: "primary", ic: "plus" }) : null] }),
    card(null, h("div", { class: "filters" }, q, ch("unit_id", [["", "كل الوحدات"], ...unitTreeOpts(units)]),
      ch("status", [["", "كل الحالات"], ...Object.entries(EMP_STATUS).map(([k, [l]]) => [k, l])]))),
    h("div", { class: "card mt-12" }, body));
}

// ------------------------------------------------------------------ create / edit
async function employeeDialog(p, reload) {
  const v = p || {};
  const units = await lk.units();
  const sens = p ? p.sensitive_visible : can("employees.view_sensitive");
  const unitSel = select("primary_org_unit_id", [["", "— اختر —"], ...unitTreeOpts(units)], "");
  const posSel = select("primary_position_id", [["", "— اختر الوحدة أولًا —"]], "");
  unitSel.addEventListener("change", async () => {
    replace(posSel, h("option", { value: "" }, "— بدون منصب —"));
    if (unitSel.value) (await api.get("/org/positions", { unit_id: unitSel.value })).forEach(x => posSel.append(h("option", { value: x.id }, posLabel(x))));
  });
  const form = h("form", { class: "form-grid" },
    field("الرقم الوظيفي", input("employee_no", { value: v.employee_no || "", dir: "ltr" }), { required: true }),
    field("الاسم بالعربية", input("full_name_ar", { value: v.full_name_ar || "" }), { required: true }),
    field("الاسم بالإنجليزية", input("full_name_en", { value: v.full_name_en || "", dir: "ltr" })),
    field("النوع", select("gender", [["", "—"], ...Object.entries(GENDER)], v.gender || "")),
    field("الهاتف", input("phone", { value: v.phone || "", dir: "ltr", inputmode: "tel" })),
    field("البريد الإلكتروني", input("email", { value: v.email || "", dir: "ltr", type: "email" })),
    field("تاريخ التعيين", input("hire_date", { type: "date", value: v.hire_date || "" })),
    field("نوع التعاقد", input("contract_type", { value: v.contract_type || "" })),
    field("الحالة الوظيفية", select("employment_status", Object.entries(EMP_STATUS).map(([k, [l]]) => [k, l]), v.employment_status || "active")),
    field("مكان العمل", input("work_location", { value: v.work_location || "" })),
    field("الدرجة الوظيفية", input("job_grade", { value: v.job_grade || "" })),
    p ? null : field("الوحدة التنظيمية", unitSel),
    p ? null : field("المنصب", posSel, { hint: "يُسجَّل كتعيين أساسي من تاريخ التعيين" }),
    field("المسؤوليات", textarea("responsibilities", { rows: 2, value: v.responsibilities || "" }), { span2: true }),
    sens ? h("div", { class: "span-2 note lock row top" }, icon("lock"), h("div", { class: "grow" }, "بيانات حساسة: تُشفَّر عند الحفظ ولا يطّلع عليها إلا المخولون، ويُسجَّل كل اطلاع عليها.")) : null,
    sens ? field("الرقم القومي", input("national_id", { value: v.national_id || "", dir: "ltr", inputmode: "numeric", maxlength: 14, pattern: "\\d{14}", class: "input mono" }), { hint: "14 رقمًا" }) : null,
    sens ? field("تاريخ الميلاد", input("birth_date", { type: "date", value: v.birth_date || "" })) : null,
    sens ? field("العنوان", textarea("address", { rows: 2, value: v.address || "" })) : null,
    sens ? field("جهة الاتصال للطوارئ", textarea("emergency_contact", { rows: 2, value: v.emergency_contact || "" })) : null,
    p ? field("سبب التعديل", textarea("reason", { rows: 2 }), { span2: true, hint: "يُسجَّل في السجل الوظيفي وسجل التدقيق" }) : null);
  const m = modal({ title: p ? "تعديل بيانات الموظف" : "إضافة موظف", size: "wide", body: form, footer: [btn("إلغاء", () => m.close()), btn("حفظ", async () => {
    const x = formValues(form);
    if (!x.employee_no || x.full_name_ar.length < 2) { toast("أدخل الرقم الوظيفي والاسم", "bad"); return; }
    if (sens && x.national_id && !/^\d{14}$/.test(x.national_id)) { toast("الرقم القومي يجب أن يتكون من 14 رقمًا", "bad"); return; }
    const data = { employee_no: x.employee_no, full_name_ar: x.full_name_ar, full_name_en: x.full_name_en || null, gender: x.gender || null, phone: x.phone || null,
      email: x.email || null, hire_date: x.hire_date || null, contract_type: x.contract_type || null, employment_status: x.employment_status,
      work_location: x.work_location || null, job_grade: x.job_grade || null, responsibilities: x.responsibilities || null };
    if (sens) SENSITIVE.forEach(([k]) => { data[k] = x[k] || null; });
    if (!p) {
      const r = await api.post("/employees", { ...data, primary_org_unit_id: x.primary_org_unit_id || null, primary_position_id: x.primary_position_id || null });
      m.close(); toast("تم تسجيل الموظف", "ok"); go("/employees/" + r.id); return;
    }
    const changed = Object.fromEntries(Object.entries(data).filter(([k, val]) => (v[k] ?? null) !== val));
    if (!Object.keys(changed).length) { toast("لا توجد تغييرات", "bad"); return; }
    await api.put("/employees/" + p.id, { ...changed, reason: x.reason || null });
    m.close(); toast("تم حفظ التعديلات", "ok"); reload();
  }, { kind: "primary" })] });
}

// ------------------------------------------------------------------ profile
export async function profile({ id }, query) {
  const wrap = h("div");
  let tab = query.tab || "personal";
  const reload = t => { if (t) tab = t; return section(wrap, async () => profilePage(await api.get("/employees/" + id), reload, tab, k => { tab = k; })); };
  await reload();
  return wrap;
}

function profilePage(p, reload, initial, onTab) {
  const P = p.permissions;
  const own = session.me.employee && session.me.employee.id === p.id;
  const actions = [
    can("org.view") ? btn("بطاقة الشخص", () => openPersonCard(p.id), { ic: "idcard" }) : null,
    P.edit ? btn("تعديل البيانات", () => employeeDialog(p, reload), { ic: "edit" }) : null,
    P.edit ? btn("إسناد منصب", () => assignDialog(p, reload), { ic: "flow" }) : null,
    P.edit ? btn("الصورة", () => photoDialog(p, reload), { ic: "upload" }) : null,
  ];
  const T = {
    personal: () => personalTab(p),
    job: () => jobTab(p),
    admin: () => adminTab(p),
    history: () => historyTab(p, reload),
    docs: () => docsTab(p, reload),
    tasks: () => tasksTab(p, own),
    account: () => accountTab(p),
    attendance: () => attendanceTabFor(p),
  };
  const key = T[initial] ? initial : "personal";
  const tabBody = h("div");
  const show = k => { onTab(k); setQuery({ tab: k === "personal" ? "" : k }); return section(tabBody, async () => T[k]()); };
  const bar = tabs([{ key: "personal", label: "البيانات الشخصية" }, { key: "job", label: "البيانات الوظيفية" }, { key: "admin", label: "المسؤوليات والسلطات" },
    { key: "tasks", label: "المهام" }, { key: "attendance", label: "الحضور والانصراف" }, { key: "account", label: "الحساب والصلاحيات" },
    { key: "history", label: "التعيينات والسجل الوظيفي", count: p.positions.length }, { key: "docs", label: "المستندات" }], key, show);
  show(key);
  return h("div", null,
    pageHead({ title: p.full_name_ar, sub: "الملف الوظيفي الموحد", crumbs: [{ label: "الموظفون", href: "/employees" }, { label: p.employee_no }], actions }),
    h("div", { class: "card" }, h("div", { class: "card-b row wrap gap-16" }, photo(p, "lg"),
      h("div", { class: "grow" },
        h("div", { class: "row wrap gap-4" }, empStatus(p.employment_status), demoTag(p), p.full_name_en ? h("span", { class: "small muted ltr" }, p.full_name_en) : null),
        h("div", { class: "row wrap mt-8" },
          h("span", { class: "chip" }, icon("hash"), h("span", { class: "mono" }, p.employee_no)),
          p.position_title ? h("span", { class: "chip" }, icon("idcard"), p.position_title) : h("span", { class: "chip faint" }, "بدون منصب"),
          p.unit_name ? h("a", { class: "chip", href: "#/org/units/" + p.primary_org_unit_id }, icon("org"), p.unit_name) : null,
          p.direct_manager ? h("span", { class: "chip" }, icon("user"), "الرئيس المباشر: ", p.direct_manager.name) : null,
          p.user ? (can("users.view") ? h("a", { class: "chip", href: "#/users/" + p.user.id }, icon("key"), p.user.username) : h("span", { class: "chip" }, icon("key"), p.user.username)) : null)))),
    h("div", { class: "card mt-12" }, h("div", { class: "card-b" }, bar, tabBody)));
}

function personalTab(p) {
  const base = dl([["الاسم بالعربية", p.full_name_ar], ["الاسم بالإنجليزية", p.full_name_en ? h("span", { class: "ltr" }, p.full_name_en) : null],
    ["النوع", GENDER[p.gender]], ["الهاتف", p.phone ? h("span", { class: "ltr" }, p.phone) : null], ["البريد الإلكتروني", p.email ? h("span", { class: "ltr" }, p.email) : null]]);
  let sensBox;
  if (!p.sensitive_visible) {
    sensBox = h("div", null, h("div", { class: "note lock mb-8" }, icon("lock"), " البيانات الحساسة مقنّعة — عرضها يتطلب صلاحية «عرض البيانات الحساسة للموظفين» ضمن نطاق الموظف."),
      dl(SENSITIVE.map(([k, l]) => [l, p[k] ? h("span", { class: "mono faint" }, p[k]) : null])));
  } else {
    let shown = false;
    const box = h("div");
    const fmt = (k, val) => (k === "birth_date" ? date(val) : val);
    const draw = () => replace(box, dl(SENSITIVE.map(([k, l]) => [l, p[k] ? (shown ? h("span", { class: k === "national_id" ? "mono" : "pre" }, fmt(k, p[k])) : h("span", { class: "mono faint" }, "••••••••")) : null])));
    draw();
    const tg = btn("إظهار", () => { shown = !shown; tg.lastChild.textContent = shown ? "إخفاء" : "إظهار"; draw(); }, { small: true, ic: "eye" });
    sensBox = h("div", null, h("div", { class: "note warn row top mb-8" }, icon("eye"), h("div", { class: "grow" }, "لديك صلاحية الاطلاع على البيانات الحساسة لهذا الموظف، ويُسجَّل كل اطلاع عليها في سجل التدقيق. تبقى مخفية على الشاشة حتى تطلب إظهارها.")),
      box, h("div", { class: "mt-8" }, tg));
  }
  return h("div", { class: "grid g-2" }, h("div", null, h("div", { class: "section-title" }, "البيانات الأساسية"), base),
    h("div", null, h("div", { class: "section-title" }, "البيانات الحساسة"), sensBox));
}

async function jobTab(p) {
  const c = can("org.view") ? await api.get(`/org/people/${p.id}/card`).catch(() => null) : null;
  const mgr = x => (x ? h("span", { class: "row wrap gap-4" }, h("a", { href: "#/employees/" + x.id }, x.name), x.position_title ? h("span", { class: "tiny muted" }, x.position_title) : null) : null);
  const current = p.positions.filter(a => a.current);
  return h("div", { class: "grid g-2" },
    dl([["المنصب", p.position_title], ["الوحدة", p.unit_name ? h("a", { href: "#/org/units/" + p.primary_org_unit_id }, p.unit_name) : null],
      ["المستوى الإداري", p.admin_level], ["تاريخ التعيين", p.hire_date ? date(p.hire_date) : null], ["نوع التعاقد", p.contract_type],
      ["الحالة الوظيفية", empStatus(p.employment_status)], ["الدرجة الوظيفية", p.job_grade], ["مكان العمل", p.work_location]]),
    h("div", null, dl([["الرئيس المباشر", mgr(p.direct_manager) || h("span", { class: "faint" }, "غير مسجل")], ["الرئيس الأعلى", mgr(c && c.higher_manager)],
      ["حساب المستخدم", p.user ? h("span", { class: "row gap-4" }, h("span", { class: "mono" }, p.user.username), badge(p.user.status)) : "بدون حساب"],
      ["تاريخ التسجيل", dt(p.created_at)], ["آخر تحديث", dt(p.updated_at)]]),
    current.length > 1 ? h("div", { class: "mt-12" }, h("div", { class: "section-title" }, "المناصب الحالية"),
      current.map(a => h("div", { class: "small" }, `${a.position_title || "—"} — ${a.unit_name || ""}`, a.is_primary ? h("span", { class: "badge brand" }, "أساسي") : ` (${ASSIGN_TYPES[a.assignment_type] || a.assignment_type})`))) : null));
}

async function adminTab(p) {
  if (!can("org.view")) return empty("عرض المسؤوليات والسلطات يتطلب صلاحية عرض الهيكل التنظيمي", "", "lock");
  const [c, levels] = await Promise.all([api.get(`/org/people/${p.id}/card`), lk.levels().catch(() => [])]);
  const dRel = c.relations.delegation || { up: [], down: [] };
  const dAuth = c.authorities ? Object.values(c.authorities).flat().filter(a => a.source_type === "delegation" || a.delegated_from_id) : [];
  const delegations = card("التفويضات", h("div", { class: "col" },
    [...dRel.up.map(x => [REL_PHRASE.delegation[0], x]), ...dRel.down.map(x => [REL_PHRASE.delegation[1], x])].map(([ph, x]) => h("div", { class: "row wrap small" },
      h("span", { class: "badge info" }, REL_TYPES.delegation), ph, x.employee ? h("a", { href: "#/employees/" + x.employee.id, class: "bold" }, x.employee.name) : "—",
      h("span", { class: "tiny muted" }, [x.scope_note, x.source_ref, x.start_date ? "من " + date(x.start_date) : null, x.end_date ? "حتى " + date(x.end_date) : null].filter(Boolean).join(" · ")))),
    dAuth.map(a => authorityLine(a, levels)),
    !dRel.up.length && !dRel.down.length && !dAuth.length ? h("div", { class: "small muted" }, "لا توجد تفويضات سارية") : null));
  return h("div", { class: "col gap-12" }, delegations, personCardView(c, { levels, header: false }));
}

// ------------------------------------------------------------------ assignments & history
async function historyTab(p, reload) {
  const [assigns, hist] = await Promise.all([api.get(`/employees/${p.id}/positions`), api.get(`/employees/${p.id}/history`)]);
  return h("div", null,
    h("div", { class: "row between" }, h("div", { class: "section-title" }, "التعيينات على المناصب"),
      p.permissions.edit ? btn("إسناد منصب", () => assignDialog(p, reload), { small: true, kind: "primary", ic: "plus" }) : null),
    table({ rows: assigns, emptyText: "لا توجد تعيينات مسجلة", rowClass: a => (a.current ? "" : "muted"), columns: [
      { label: "المنصب", render: a => h("b", null, a.position_title) }, { label: "الوحدة", render: a => h("a", { href: "#/org/units/" + a.org_unit_id }, a.unit_name) },
      { label: "النوع", render: a => ASSIGN_TYPES[a.assignment_type] || a.assignment_type }, { label: "", render: a => (a.is_primary ? h("span", { class: "badge brand" }, "أساسي") : null) },
      { label: "من", render: a => date(a.start_date) }, { label: "إلى", render: a => (a.end_date ? date(a.end_date) : "مستمر") },
      { label: "الحالة", render: a => (a.current ? h("span", { class: "badge ok" }, "حالي") : h("span", { class: "badge" }, "منتهٍ")) },
      { label: "المرجع", render: a => a.source_ref },
      { label: "", render: a => (p.permissions.edit && a.current && !a.is_primary ? btn("إنهاء التكليف", () => endAssignDialog(p, a, reload), { small: true, kind: "ghost" }) : null) },
    ] }),
    h("div", { class: "section-title mt-16" }, "السجل الوظيفي"),
    h("div", { class: "tiny muted mb-8" }, "سجل دائم لا يُحذف: التعيين والنقل والترقية والتكليف وتغيير الحالة وتحديث البيانات."),
    histTimeline(hist));
}

function histTimeline(items) {
  if (!items.length) return empty("لا توجد أحداث بعد", "", "clock");
  const side = x => (x && typeof x === "object" ? [x.position_title, x.unit_name].filter(Boolean).join(" — ") || "—" : "");
  return h("div", { class: "tl" }, items.map(e => {
    const d = e.details || {};
    const extra = [];
    if (d.from && typeof d.from === "object") extra.push(`من: ${side(d.from)} ← إلى: ${side(d.to)}`);
    if (e.event_type === "status_change") extra.push(`من «${(EMP_STATUS[d.from] || [d.from])[0]}» إلى «${(EMP_STATUS[d.to] || [d.to])[0]}»`);
    if (Array.isArray(d.fields)) extra.push("الحقول: " + d.fields.map(f => FIELDS[f] || f).join("، "));
    if (d.assignment_type && d.assignment_type !== "permanent") extra.push(ASSIGN_TYPES[d.assignment_type] || d.assignment_type);
    if (d.source_ref) extra.push("المرجع: " + d.source_ref);
    return h("div", { class: ["tl-i", e.event_type === "status_change" && "warn"] },
      h("div", { class: "when" }, date(e.effective_date || e.created_at), " — ", h("b", null, e.recorded_by_name || "النظام")),
      h("div", { class: "what" }, h("span", { class: "badge" }, EVENTS[e.event_type] || e.event_type), " ", e.title),
      extra.length ? h("div", { class: "tiny muted" }, extra.join(" · ")) : null,
      d.reason ? h("div", { class: "why" }, d.reason) : null);
  }));
}

async function assignDialog(p, reload) {
  const units = await lk.units();
  const unitSel = select("unit", [["", "— اختر الوحدة —"], ...unitTreeOpts(units)], p.primary_org_unit_id || "");
  const posSel = select("position_id", [["", "— اختر المنصب —"]], "");
  const loadPos = async () => {
    replace(posSel, h("option", { value: "" }, "— اختر المنصب —"));
    if (unitSel.value) (await api.get("/org/positions", { unit_id: unitSel.value })).forEach(x => posSel.append(h("option", { value: x.id, disabled: x.id === p.primary_position_id }, posLabel(x))));
  };
  unitSel.addEventListener("change", loadPos);
  loadPos();
  const form = h("form", { class: "form-grid" }, field("الوحدة", unitSel), field("المنصب", posSel, { required: true }),
    field("تاريخ البدء", input("start_date", { type: "date", value: today() }), { required: true }),
    field("نوع الإسناد", select("assignment_type", Object.entries(ASSIGN_TYPES), "permanent")),
    h("div", { class: "field span-2" }, checkbox("is_primary", "منصب أساسي — يُنهى التعيين الأساسي الحالي في اليوم السابق لتاريخ البدء", true)),
    field("نوع الحدث", select("event_type", [["", "تلقائي حسب الحالة"], ["transfer", "نقل"], ["promotion", "ترقية"], ["position_change", "تغيير منصب"], ["assignment", "تكليف"]], "")),
    field("المرجع (رقم القرار)", input("source_ref")),
    field("السبب / ملاحظات", textarea("reason", { rows: 2 }), { span2: true }));
  const m = modal({ title: "إسناد منصب — " + p.full_name_ar, body: h("div", { class: "col" }, h("div", { class: "note info" }, "لا يُحذف أي تعيين سابق؛ يبقى في السجل الوظيفي بتاريخ بدايته ونهايته."), form),
    footer: [btn("إلغاء", () => m.close()), btn("تسجيل", async () => {
      const x = formValues(form);
      if (!x.position_id || !x.start_date) { toast("اختر المنصب وتاريخ البدء", "bad"); return; }
      const r = await api.post(`/employees/${p.id}/assign-position`, { position_id: x.position_id, start_date: x.start_date, assignment_type: x.assignment_type,
        is_primary: x.is_primary, event_type: x.event_type || null, source_ref: x.source_ref || null, reason: x.reason || null });
      m.close(); toast(`تم تسجيل: ${EVENTS[r.event_type] || r.event_type}`, "ok"); reload("history");
    }, { kind: "primary" })] });
}

function endAssignDialog(p, a, reload) {
  const end = input("end_date", { type: "date", value: today(), min: a.start_date });
  const reason = textarea("reason", { rows: 2 });
  const m = modal({ title: "إنهاء التكليف", size: "narrow", body: h("div", { class: "col" }, h("div", { class: "small" }, `${a.position_title} — ${a.unit_name}`),
    field("تاريخ الانتهاء", end, { required: true }), field("السبب", reason, { required: true })),
  footer: [btn("إلغاء", () => m.close()), btn("إنهاء", async () => {
    if (reason.value.trim().length < 3) { reason.classList.add("invalid"); return; }
    await api.post(`/employees/${p.id}/positions/${a.id}/end`, { end_date: end.value, reason: reason.value.trim() });
    m.close(); toast("أُنهي التكليف", "ok"); reload("history");
  }, { kind: "danger solid" })] });
}

// ------------------------------------------------------------------ documents / tasks / photo
async function docsTab(p, reload) {
  const items = await api.get(`/employees/${p.id}/documents`);
  const M = p.permissions.manage_documents;
  return h("div", null,
    h("div", { class: "note mb-12" }, "تظهر فقط المستندات المسموح لك بالاطلاع على بياناتها وفق سياسة الوصول في الأرشيف؛ الملفات نفسها محفوظة مشفّرة في الأرشيف."),
    M ? h("div", { class: "row end mb-8" }, can("archive.upload") ? linkBtn("رفع مستند إلى الأرشيف", "/documents/new", { small: true, ic: "upload" }) : null,
      btn("ربط مستند من الأرشيف", () => linkDocDialog(p, reload), { small: true, kind: "primary", ic: "link" })) : null,
    table({ rows: items, emptyText: "لا توجد مستندات مرتبطة ظاهرة لك", columns: [
      { label: "التصنيف", render: x => h("span", { class: "badge info" }, DOC_KINDS[x.kind] || x.kind) },
      { label: "المستند", render: x => h("div", null, h("a", { href: "#/documents/" + x.document.id, class: "bold" }, x.document.title), h("div", { class: "mono tiny muted" }, x.document.doc_code)) },
      { label: "السرية", render: x => levelBadge(x.document.confidentiality) }, { label: "الحالة", render: x => badge(x.document.status) },
      { label: "تاريخ المستند", render: x => (x.document.doc_date ? date(x.document.doc_date) : null) },
      { label: "الربط", render: x => h("div", { class: "small" }, date(x.linked_at), x.linked_by ? h("div", { class: "tiny muted" }, x.linked_by) : null) },
      { label: "ملاحظات", render: x => x.notes },
      { label: "", render: x => (M ? btn("فك الربط", async () => {
        if (!(await confirmDialog("يُفك ربط المستند بملف الموظف فقط؛ يبقى المستند في الأرشيف.", { title: "فك الربط", ok: "فك الربط", danger: true }))) return;
        await api.del(`/employees/${p.id}/documents/${x.id}`); toast("تم فك الربط", "ok"); reload("docs");
      }, { small: true, kind: "ghost" }) : null) },
    ] }));
}

function linkDocDialog(p, reload) {
  let chosen = null;
  const q = h("input", { class: "input", type: "search", placeholder: "ابحث بالمعرّف أو العنوان أو رقم الوارد / الصادر", "aria-label": "بحث في الأرشيف" });
  const res = h("div", { class: "pick-list" }, h("div", { class: "small muted" }, "اكتب حرفين على الأقل للبحث"));
  const search = debounce(async () => {
    const term = q.value.trim();
    chosen = null;
    if (term.length < 2) { replace(res, h("div", { class: "small muted" }, "اكتب حرفين على الأقل للبحث")); return; }
    try {
      const r = await api.get("/documents", { q: term, size: 10 });
      replace(res, r.items.length ? r.items.map(d => {
        const rb = h("input", { type: "radio", name: "doc_pick" });
        rb.addEventListener("change", () => { chosen = d.id; });
        return h("label", { class: "pick-row" }, rb, h("span", { class: "mono tiny" }, d.doc_code), h("span", { class: "grow small" }, d.title), levelBadge(d.confidentiality));
      }) : h("div", { class: "small muted" }, "لا توجد نتائج ضمن صلاحياتك"));
    } catch (e) { replace(res, errorBox(e)); }
  }, 300);
  q.addEventListener("input", search);
  const kind = select("kind", Object.entries(DOC_KINDS), "other");
  const notes = textarea("notes", { rows: 2 });
  const m = modal({ title: "ربط مستند بملف الموظف", body: h("div", { class: "col" }, field("المستند", h("div", { class: "col" }, q, res), { required: true }),
    h("div", { class: "form-grid" }, field("تصنيف المستند", kind), field("ملاحظات", notes))),
  footer: [btn("إلغاء", () => m.close()), btn("ربط", async () => {
    if (!chosen) { toast("اختر مستندًا من نتائج البحث", "bad"); return; }
    await api.post(`/employees/${p.id}/documents`, { document_id: chosen, kind: kind.value, notes: notes.value.trim() || null });
    m.close(); toast("تم ربط المستند", "ok"); reload("docs");
  }, { kind: "primary" })] });
}

function tasksTab(p, own) {
  const dept = can("tasks.view_department") && p.primary_org_unit_id;
  return h("div", { class: "col" },
    h("div", { class: "note" }, "تُتابَع المهام من صفحة المهام: مهامك الشخصية، أو مهام الإدارة لمن يملك صلاحية متابعتها."),
    h("div", { class: "row wrap" }, own ? linkBtn("مهامي", "/tasks", { ic: "tasks", kind: "primary" }) : null,
      dept ? linkBtn(`مهام ${p.unit_name || "الوحدة"}`, `/tasks?view=department&unit_id=${p.primary_org_unit_id}`, { ic: "tasks" }) : null),
    !own && !dept ? h("div", { class: "small muted" }, "لا تتوفر لك متابعة مهام هذا الموظف.") : null);
}

function photoDialog(p, reload) {
  const dz = dropzone({ accept: ".png,.jpg,.jpeg,.webp", label: "اختر صورة شخصية (PNG أو JPG أو WEBP)" });
  const m = modal({ title: "الصورة الشخصية", size: "narrow", body: h("div", { class: "col" }, h("div", { class: "row" }, photo(p, "lg"), h("div", { class: "small muted" }, "تظهر الصورة في الملف الوظيفي وخريطة الأشخاص وبطاقة الشخص.")), dz),
    footer: [btn("إلغاء", () => m.close()), btn("رفع", async () => {
      if (!dz.files.length) { toast("اختر صورة", "bad"); return; }
      await api.upload(`/employees/${p.id}/photo`, {}, { file: dz.files[0] });
      bust[p.id] = Date.now(); m.close(); toast("تم تحديث الصورة", "ok"); reload();
    }, { kind: "primary", ic: "upload" })] });
}



// ------------------------------------------------------------------ account & permissions (same person, one record)
async function accountTab(p) {
  if (!p.user) return h("div", { class: "note" }, "لا يوجد حساب دخول مرتبط بهذا الموظف.",
    can("users.create") ? h("span", null, " ", h("a", { href: "#/users" }, "إنشاء حساب له من صفحة المستخدمين")) : null);
  if (!can("users.view")) return h("div", null, dl([["اسم المستخدم", h("span", { class: "mono" }, p.user.username)], ["حالة الحساب", badge(p.user.status)]]));
  let u, roles;
  try { [u, roles] = await Promise.all([api.get("/users/" + p.user.id), api.get(`/users/${p.user.id}/roles`)]); }
  catch (e) { return h("div", { class: "note" }, e.message); }
  return h("div", { class: "col gap-12" },
    dl([["اسم المستخدم", h("span", { class: "mono" }, u.username)], ["حالة الحساب", badge(u.status)], ["آخر دخول", u.last_login_at ? dt(u.last_login_at) : "—"],
      ["التحقق بخطوتين", u.mfa_enabled ? "مفعّل" : "غير مفعّل"], ["درجة التصريح", u.clearance_name || "—"]]),
    h("div", { class: "section-title" }, "الأدوار"),
    table({ rows: roles, emptyText: "لا توجد أدوار مسندة", columns: [
      { label: "الدور", render: a => h("b", null, a.role_name || a.role_code) },
      { label: "النطاق", render: a => (a.scope === "global" ? "كامل المؤسسة" : `${a.scope_unit_name || ""}${a.include_subunits ? " وما يتبعها" : ""}`) },
      { label: "حتى", render: a => (a.valid_until ? dt(a.valid_until) : "مفتوح") }] }),
    h("div", null, h("a", { href: "#/users/" + u.id, class: "btn small" }, "إدارة الحساب والأدوار")));
}

// ------------------------------------------------------------------ attendance of this employee
async function attendanceTabFor(p) {
  const from = new Date(); from.setDate(from.getDate() - 60);
  let r; try { r = await api.get("/hr/attendance", { employee_id: p.id, date_from: from.toISOString().slice(0, 10), size: 120 }); }
  catch (e) { return h("div", { class: "note" }, e.status === 403 ? "لا تملك صلاحية عرض حضور هذا الموظف." : e.message); }
  const ATT = { present: ["حاضر", "ok"], late: ["متأخر", "warn"], absent: ["غائب", "bad"], leave: ["إجازة", "info"], remote: ["عن بُعد", "info"], mission: ["مأمورية", "info"], holiday: ["عطلة", ""] };
  const cnt = k => r.items.filter(a => a.status === k).length;
  const tmv = v => (v ? new Date(v.endsWith("Z") ? v : v + "Z").toLocaleTimeString("ar-EG", { hour: "2-digit", minute: "2-digit", timeZone: "Africa/Cairo" }) : "—");
  return h("div", { class: "col gap-12" },
    h("div", { class: "row wrap gap-6" }, ...["present", "late", "absent", "leave"].map(k => h("span", { class: ["badge", ATT[k][1]] }, `${ATT[k][0]}: ${cnt(k)}`)),
      h("span", { class: "small muted" }, "— آخر 60 يومًا")),
    table({ rows: r.items, emptyText: "لا توجد سجلات حضور", columns: [
      { label: "التاريخ", render: a => date(a.work_date) }, { label: "الحضور", render: a => tmv(a.check_in) }, { label: "الانصراف", render: a => tmv(a.check_out) },
      { label: "الساعات", render: a => (a.hours != null ? a.hours : "—") },
      { label: "الحالة", render: a => h("span", { class: ["badge", (ATT[a.status] || [, ""])[1]] }, (ATT[a.status] || [a.status])[0]) },
      { label: "ملاحظات", render: a => a.notes }] }));
}
