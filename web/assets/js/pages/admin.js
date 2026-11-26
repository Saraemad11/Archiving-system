// Administration: user accounts (bulk actions, roles, sessions) and technical roles with the permission builder.
import { api } from "../core/api.js";
import { go, setQuery } from "../core/router.js";
import { can, canAny, uid } from "../core/session.js";
import * as lk from "../core/lookups.js";
import { dt, date, rel, num } from "../core/fmt.js";
import {
  h, replace, icon, pageHead, card, table, pager, btn, field, input, select, textarea, checkbox, formValues, modal, confirmDialog,
  toast, toastErr, section, dl, avatar, debounce,
} from "../core/ui.js";
import { empPicker, unitTreeOpts, withStepUp, demoTag } from "./org.js";

const USER_ST = { active: ["نشط", "ok"], inactive: ["غير نشط", ""], suspended: ["موقوف", "bad"], pending: ["بانتظار التفعيل", "warn"] };
const SESSION_END = { admin_revoked: "أنهاها مسؤول", password_reset: "إعادة تعيين كلمة المرور", account_inactive: "تعطيل الحساب", account_suspended: "إيقاف الحساب", logout: "تسجيل خروج" };
const tag = (map, s) => { const [l, t] = map[s] || [s, ""]; return h("span", { class: ["badge", t] }, h("span", { class: "d" }), l); };
const naive = v => (v ? new Date(v).toISOString().slice(0, 19) : null); // server compares with naive UTC
const PROTECTED_NOTE = "الأدوار المحمية (مثل مدير النظام الأعلى) تُسند على مستوى المؤسسة فقط، وتتطلب صلاحية إسناد الأدوار المحمية وتحققًا حديثًا بخطوتين من حساب مفعَّل عليه التحقق، وتُسجَّل كحدث أمني حرج.";
const TECH_NOTE = "الأدوار تقنية: تحدد ما يستطيع المستخدم فعله داخل المنظومة، وهي منفصلة عن المناصب التنظيمية وعن السلطات الرسمية. صلاحية «الاعتماد ضمن مسار العمل» لا تغني عن سلطة سارية في مصفوفة السلطات.";

function roleChip(a) {
  return h("span", { class: "chip", title: a.reason || "" }, a.is_protected ? icon("lock") : null, a.role_name,
    a.scope === "department" ? h("span", { class: "tiny muted" }, " · " + (a.scope_unit_name || "")) : null);
}
function passwordModal(pw, title, after) {
  const box = h("input", { class: "input mono copy-box", value: pw, readonly: true, dir: "ltr", "aria-label": "كلمة المرور المؤقتة" });
  const copy = btn("نسخ", async () => {
    try { await navigator.clipboard.writeText(pw); } catch { box.select(); document.execCommand("copy"); }
    toast("نُسخت كلمة المرور", "ok");
  }, { ic: "file" });
  const m = modal({ title, size: "narrow", body: h("div", { class: "col" },
    h("div", { class: "note warn row top" }, icon("alert"), h("div", { class: "grow" }, h("b", null, "تظهر كلمة المرور المؤقتة مرة واحدة فقط ولن تُعرض مرة أخرى. "),
      "سلّمها للمستخدم بطريقة آمنة؛ سيُطلب منه تغييرها عند أول دخول.")),
    h("div", { class: "row" }, box, copy)), footer: [btn("تم", () => m.close(), { kind: "primary" })], onClose: after });
  setTimeout(() => box.select(), 50);
}

// ------------------------------------------------------------------ users
export async function users(_, query) {
  const roles = can("roles.view") ? await api.get("/roles").catch(() => []) : [];
  const state = { q: query.q || "", status: query.status || "", role: query.role || "", sort: query.sort || "username", page: +query.page || 1 };
  const bulkOk = canAny("users.deactivate", "users.assign_roles");
  let selected = [], byId = new Map();
  const bar = h("div", { class: "bulk-bar hidden" });
  const drawBar = () => {
    bar.classList.toggle("hidden", !selected.length);
    replace(bar, h("b", null, `${num(selected.length)} حساب محدد`), h("div", { class: "grow" }),
      can("users.deactivate") ? [btn("تفعيل", () => bulk("activate"), { small: true }), btn("تعطيل", () => bulk("deactivate"), { small: true }),
        btn("إيقاف", () => bulk("suspend"), { small: true, kind: "danger" })] : null,
      can("users.assign_roles") ? btn("إسناد دور", () => bulk("assign_role"), { small: true, kind: "primary" }) : null);
  };
  const body = h("div");
  const load = () => section(body, async () => {
    setQuery({ ...state, sort: state.sort === "username" ? "" : state.sort, page: state.page > 1 ? state.page : "" });
    const r = await api.get("/users", state);
    byId = new Map(r.items.map(u => [u.id, u]));
    selected = []; drawBar();
    return h("div", null, table({ rows: r.items, selectable: bulkOk, onSelect: ids => { selected = ids; drawBar(); }, onRow: u => go("/users/" + u.id),
      emptyText: "لا يوجد مستخدمون مطابقون", columns: [
        { label: "المستخدم", render: u => h("div", { class: "row" }, avatar(u.display_name), h("div", null, h("a", { href: "#/users/" + u.id, class: "bold" }, u.display_name),
          h("div", { class: "tiny muted mono" }, u.username))) },
        { label: "البريد", render: u => (u.email ? h("span", { class: "small ltr" }, u.email) : null) },
        { label: "الموظف", render: u => (u.employee_id ? (can("employees.view") ? h("a", { href: "#/employees/" + u.employee_id, class: "small" }, u.employee_name) : u.employee_name) : null) },
        { label: "الأدوار", render: u => { const a = u.roles.filter(x => x.active); return a.length ? h("div", { class: "row wrap gap-4" }, a.map(roleChip)) : h("span", { class: "faint small" }, "بدون أدوار"); } },
        { label: "الحالة", render: u => h("div", { class: "row wrap gap-4" }, tag(USER_ST, u.status), u.locked ? h("span", { class: "badge bad" }, icon("lock"), "مقفل مؤقتًا") : null) },
        { label: "تحقق بخطوتين", render: u => (u.mfa_enabled ? h("span", { class: "badge ok" }, "مفعّل") : h("span", { class: "faint small" }, "غير مفعّل")) },
        { label: "آخر نشاط", render: u => h("span", { class: "small muted" }, u.last_activity_at ? rel(u.last_activity_at) : "لم يدخل بعد") },
        { label: "", render: u => h("div", { class: "row gap-4" }, demoTag(u), u.is_service_account ? h("span", { class: "badge violet" }, "حساب خدمة") : null) },
      ] }), pager(r, p => { state.page = p; load(); }));
  });
  async function bulk(action) {
    const ids = [...selected];
    const reason = textarea("reason", { rows: 2 });
    const extra = [];
    let roleSel, scope, unitSel, inc, until;
    if (action === "assign_role") {
      const units = await lk.units();
      roleSel = select("role_id", [["", "— اختر الدور —"], ...roles.map(r => [r.id, r.name_ar + (r.is_protected ? " (محمي)" : "")])], "");
      scope = select("scope", [["global", "كامل المؤسسة"], ["department", "إدارة محددة"]], "global");
      unitSel = select("scope_org_unit_id", [["", "— اختر الإدارة —"], ...unitTreeOpts(units)], "");
      inc = checkbox("include_subunits", "تشمل الوحدات التابعة", true);
      until = input("valid_until", { type: "datetime-local" });
      const unitBox = h("div", { class: "form-grid hidden" }, field("الإدارة", unitSel, { required: true }), h("div", { class: "field" }, h("label", null, " "), inc));
      scope.addEventListener("change", () => unitBox.classList.toggle("hidden", scope.value !== "department"));
      extra.push(h("div", { class: "form-grid" }, field("الدور", roleSel, { required: true }), field("النطاق", scope)), unitBox, field("ينتهي في (اختياري)", until),
        h("div", { class: "tiny muted" }, PROTECTED_NOTE));
    }
    const titles = { activate: "تفعيل الحسابات", deactivate: "تعطيل الحسابات", suspend: "إيقاف الحسابات", assign_role: "إسناد دور" };
    const m = modal({ title: `${titles[action]} (${num(ids.length)})`, body: h("div", { class: "col" },
      h("div", { class: "note" }, "يُعالَج كل حساب على حدة ويُعرض ناتج كل حساب. لا يمكنك تنفيذ الإجراء على حسابك، والتعطيل والإيقاف يُنهيان الجلسات المفتوحة."),
      ...extra, field("السبب", reason, { required: true })),
    footer: [btn("إلغاء", () => m.close()), btn("تنفيذ", async () => {
      if (reason.value.trim().length < 3) { reason.classList.add("invalid"); reason.focus(); return; }
      const payload = { user_ids: ids, action, reason: reason.value.trim() };
      if (action === "assign_role") {
        if (!roleSel.value) { toast("اختر الدور", "bad"); return; }
        if (scope.value === "department" && !unitSel.value) { toast("اختر الإدارة", "bad"); return; }
        Object.assign(payload, { role_id: roleSel.value, scope: scope.value, scope_org_unit_id: scope.value === "department" ? unitSel.value : null,
          include_subunits: inc.querySelector("input").checked, valid_until: naive(until.value) });
      }
      const r = await api.post("/users/bulk", payload);
      m.close();
      const rm = modal({ title: "نتيجة الإجراء الجماعي", body: h("div", { class: "col" },
        h("div", { class: "row wrap" }, h("span", { class: "badge ok" }, `نجح: ${num(r.succeeded)}`), r.failed ? h("span", { class: "badge bad" }, `تعذّر: ${num(r.failed)}`) : null),
        table({ rows: r.results, columns: [
          { label: "الحساب", render: x => { const u = byId.get(x.id); return u ? h("div", null, h("b", { class: "small" }, u.display_name), h("div", { class: "tiny muted mono" }, u.username)) : h("span", { class: "mono tiny" }, x.id); } },
          { label: "النتيجة", render: x => (x.ok ? h("span", { class: "badge ok" }, "تم") : h("span", { class: "badge bad" }, "تعذّر")) },
          { label: "التفاصيل", render: x => (x.error ? h("span", { class: "small" }, x.error.message) : null) },
        ] }),
        r.results.some(x => x.error && x.error.code === "step_up_required") ? h("div", { class: "note warn" }, "بعض الحسابات تتطلب تحققًا حديثًا بخطوتين؛ نفّذ الإجراء لها من صفحة المستخدم.") : null),
      footer: [btn("إغلاق", () => rm.close(), { kind: "primary" })], onClose: load });
    }, { kind: "primary" })] });
  }
  const q = input("q", { type: "search", value: state.q, placeholder: "بحث باسم المستخدم أو الاسم أو البريد", class: "input wide" });
  q.addEventListener("input", debounce(() => { state.q = q.value.trim(); state.page = 1; load(); }));
  const ch = (name, opts) => select(name, opts, state[name], { onchange: e => { state[name] = e.target.value; state.page = 1; load(); } });
  load();
  return h("div", null,
    pageHead({ title: "المستخدمون", sub: "حسابات الدخول إلى المنظومة وأدوارها التقنية وجلساتها", actions: [
      can("users.create") ? btn("مستخدم جديد", () => createUserDialog(roles), { kind: "primary", ic: "plus" }) : null] }),
    card(null, h("div", { class: "filters" }, q, ch("status", [["", "كل الحالات"], ...Object.entries(USER_ST).map(([k, [l]]) => [k, l])]),
      roles.length ? ch("role", [["", "كل الأدوار"], ...roles.map(r => [r.code, r.name_ar])]) : null,
      ch("sort", [["username", "ترتيب: اسم المستخدم"], ["display_name", "ترتيب: الاسم"], ["-last_activity", "ترتيب: آخر نشاط"], ["-last_login", "ترتيب: آخر دخول"], ["-created_at", "ترتيب: الأحدث إنشاءً"]]))),
    h("div", { class: "card mt-12" }, bar, body));
}

async function createUserDialog(roles) {
  const levels = await lk.levels().catch(() => []);
  const emp = can("employees.view") ? empPicker("employee_id", { emptyLabel: "— موظف جديد (يُنشأ ملفه الآن) —" }) : null;
  const assign = can("users.assign_roles") && roles.length;
  const units = await lk.units().catch(() => []);
  const unitSel = select("org_unit_id", [["", "— اختر الإدارة —"], ...unitTreeOpts(units)], "");
  const posSel = select("position_id", [["", "— بدون منصب —"]], "");
  unitSel.addEventListener("change", async () => {
    const list = unitSel.value ? await api.get("/org/positions", { unit_id: unitSel.value }).catch(() => []) : [];
    replace(posSel, h("option", { value: "" }, "— بدون منصب —"), ...(list.items || list).map(x => h("option", { value: x.id }, x.title_ar)));
  });
  const newEmp = h("div", { class: "form-grid span-2" },
    field("الإدارة", unitSel, { required: true, hint: "كل حساب يتبع إدارة في الهيكل التنظيمي" }), field("المنصب", posSel),
    field("الهاتف", input("phone", { dir: "ltr" })));
  if (emp) emp.addEventListener("change", () => newEmp.classList.toggle("hidden", !!emp.querySelector("select").value));
  const defRole = (roles.find(r => r.code === "employee") || {}).id || "";
  const form = h("form", { class: "form-grid" },
    field("اسم المستخدم", input("username", { dir: "ltr", autocomplete: "off", maxlength: 64 }), { required: true, hint: "حروف لاتينية وأرقام و . _ - (3 أحرف على الأقل)" }),
    field("الاسم المعروض", input("display_name", { maxlength: 190 }), { required: true }),
    field("البريد الإلكتروني", input("email", { type: "email", dir: "ltr" })),
    field("درجة التصريح الأمني", select("clearance_level_id", [["", "— بدون تحديد —"], ...levels.map(l => [l.id, l.name_ar])], "")),
    emp ? field("الموظف", emp, { span2: true, hint: "اختر موظفًا مسجّلًا، أو اتركه فارغًا ليُنشأ ملف الموظف في الإدارة المحددة" }) : null,
    newEmp,
    assign ? field("الدور", select("role_id", [["", "— بدون —"], ...roles.map(r => [r.id, r.name_ar + (r.is_protected ? " (محمي)" : "")])], defRole),
      { span2: true, hint: "يحدد ما يستطيع الحساب فعله؛ يمكن إضافة أدوار أخرى أو حصرها في إدارة من صفحة المستخدم" }) : null);
  const m = modal({ title: "مستخدم جديد", body: h("div", { class: "col" }, form,
    h("div", { class: "note info" }, "تُولَّد كلمة مرور مؤقتة قوية تلقائيًا وتُعرض مرة واحدة بعد الإنشاء، ويُلزَم المستخدم بتغييرها عند أول دخول.")),
  footer: [btn("إلغاء", () => m.close()), btn("إنشاء الحساب", async () => {
    const x = formValues(form);
    if (!/^[A-Za-z0-9._-]{3,64}$/.test(x.username)) { toast("اسم المستخدم غير صالح", "bad"); return; }
    if (x.display_name.length < 2) { toast("أدخل الاسم المعروض", "bad"); return; }
    if (!x.employee_id && !x.org_unit_id) { toast("اختر الموظف أو الإدارة التي يتبعها الحساب", "bad"); return; }
    const u = await api.post("/users", { username: x.username, display_name: x.display_name, email: x.email || null,
      employee_id: x.employee_id || null, clearance_level_id: x.clearance_level_id || null,
      org_unit_id: x.employee_id ? null : x.org_unit_id, position_id: x.employee_id ? null : x.position_id || null, phone: x.phone || null });
    m.close();
    if (x.role_id) {
      try { await withStepUp(() => api.post(`/users/${u.id}/roles`, { role_id: x.role_id, scope: "global", include_subunits: true, reason: "الدور الأولي عند إنشاء الحساب" })); }
      catch (e) { toastErr(e); }
    }
    toast(`أُنشئ الحساب ${u.username}`, "ok");
    if (u.temporary_password) passwordModal(u.temporary_password, `كلمة المرور المؤقتة — ${u.username}`, () => go("/users/" + u.id));
    else go("/users/" + u.id);
  }, { kind: "primary" })] });
}

// ------------------------------------------------------------------ user page
export async function user({ id }) {
  const wrap = h("div");
  const reload = () => section(wrap, async () => userPage(await api.get("/users/" + id), reload));
  await reload();
  return wrap;
}

async function userPage(u, reload) {
  const self = u.id === uid();
  const levels = await lk.levels().catch(() => []);
  const prot = u.roles.some(r => r.active && r.is_protected);
  const actions = [];
  if (!self && can("users.deactivate")) {
    if (u.status !== "active") actions.push(btn("تفعيل", () => statusAction(u, "active", prot, reload), { kind: "ok", ic: "check" }));
    if (u.status !== "inactive") actions.push(btn("تعطيل", () => statusAction(u, "inactive", prot, reload), { ic: "x" }));
    if (u.status !== "suspended") actions.push(btn("إيقاف", () => statusAction(u, "suspended", prot, reload), { kind: "danger", ic: "lock" }));
  }
  if (!self && can("users.reset_password")) actions.push(btn("إعادة تعيين كلمة المرور", async () => {
    const reason = await confirmDialog(`ستُولَّد كلمة مرور مؤقتة جديدة وتُنهى جميع جلسات المستخدم، وسيُطلب منه تغييرها عند الدخول.${prot ? " حساب محمي: يتطلب تحققًا حديثًا بخطوتين." : ""}`,
      { title: "إعادة تعيين كلمة المرور", ok: "إعادة التعيين", reason: true, reasonRequired: false, reasonLabel: "السبب (اختياري)" });
    if (reason === false) return;
    const r = await withStepUp(() => api.post(`/users/${u.id}/reset-password`, { reason: reason || null }));
    if (r) passwordModal(r.temporary_password, `كلمة المرور المؤقتة — ${u.username}`, reload);
  }, { ic: "key" }));
  if (can("users.edit")) actions.push(btn("تعديل", () => editUserDialog(u, levels, self, prot, reload), { ic: "edit" }));
  const empCard = card("سجل الموظف المرتبط", h("div", { class: "col" },
    u.employee_id ? h("div", { class: "row" }, icon("idcard"), can("employees.view") ? h("a", { href: "#/employees/" + u.employee_id, class: "bold" }, u.employee_name) : h("b", null, u.employee_name))
      : h("div", { class: "small muted" }, "الحساب غير مرتبط بسجل موظف (لن تظهر له المهام الشخصية أو الإجازات أو السلطات)"),
    !self && can("users.edit") ? h("div", { class: "row wrap" }, btn(u.employee_id ? "تغيير الربط" : "ربط بموظف", () => linkEmployeeDialog(u, reload), { small: true, ic: "link" }),
      u.employee_id ? btn("فك الربط", async () => {
        const reason = await confirmDialog("سيُفك ربط الحساب بسجل الموظف.", { title: "فك الربط", ok: "فك الربط", danger: true, reason: true });
        if (!reason) return; await api.post(`/users/${u.id}/employee`, { employee_id: null, reason }); toast("فُك الربط", "ok"); reload();
      }, { small: true, kind: "ghost" }) : null) : null));
  return h("div", null,
    pageHead({ title: u.display_name, sub: h("span", { class: "row wrap" }, h("span", { class: "mono" }, u.username), tag(USER_ST, u.status),
      u.locked ? h("span", { class: "badge bad" }, icon("lock"), "مقفل مؤقتًا") : null, u.mfa_enabled ? h("span", { class: "badge ok" }, icon("shield"), "تحقق بخطوتين") : h("span", { class: "badge" }, "بدون تحقق بخطوتين"),
      demoTag(u), u.is_service_account ? h("span", { class: "badge violet" }, "حساب خدمة") : null),
    crumbs: [{ label: "المستخدمون", href: "/users" }, { label: u.username }], actions }),
    self ? h("div", { class: "note info mb-12" }, "هذا حسابك: لا يمكنك تغيير حالته أو أدواره أو درجة تصريحه أو ربطه بموظف بنفسك.") : null,
    prot ? h("div", { class: "note lock row top mb-12" }, icon("lock"), h("div", { class: "grow" }, "يحمل هذا الحساب دورًا محميًا. تغيير حالته أو كلمة مروره أو أدواره يتطلب صلاحية إسناد الأدوار المحمية وتحققًا حديثًا بخطوتين، ويُسجَّل كحدث أمني حرج.")) : null,
    u.status !== "active" && u.status_reason ? h("div", { class: "note warn mb-12" }, `سبب الحالة: ${u.status_reason}`) : null,
    h("div", { class: "grid g-side" },
      h("div", { class: "col gap-12" }, rolesCard(u, self), can("users.manage_sessions") ? sessionsCard(u) : null),
      h("div", { class: "col gap-12 side-col" },
        card("بيانات الحساب", dl([["اسم المستخدم", h("span", { class: "mono" }, u.username)], ["البريد", u.email ? h("span", { class: "ltr" }, u.email) : null],
          ["اللغة المفضلة", u.preferred_lang === "en" ? "English" : "العربية"], ["درجة التصريح", u.clearance_name],
          ["آخر دخول", u.last_login_at ? dt(u.last_login_at) : "لم يدخل بعد"], ["آخر نشاط", u.last_activity_at ? rel(u.last_activity_at) : null],
          ["تغيير كلمة المرور", u.password_changed_at ? dt(u.password_changed_at) : null], ["مطلوب تغييرها", u.must_change_password ? "نعم — عند الدخول التالي" : "لا"],
          ["تفعيل التحقق بخطوتين", u.mfa_enrolled_at ? dt(u.mfa_enrolled_at) : null], ["الجلسات النشطة", num(u.active_sessions)], ["تاريخ الإنشاء", dt(u.created_at)]])),
        empCard)));
}

async function statusAction(u, status, prot, reload) {
  const L = { active: ["تفعيل الحساب", "تفعيل", "سيتمكن المستخدم من الدخول مجددًا."], inactive: ["تعطيل الحساب", "تعطيل", "سيُمنع الدخول وتُنهى جميع جلسات المستخدم."],
    suspended: ["إيقاف الحساب", "إيقاف", "سيُوقف الحساب وتُنهى جميع جلسات المستخدم."] }[status];
  const reason = await confirmDialog(L[2] + (prot ? " حساب محمي: يتطلب تحققًا حديثًا بخطوتين، ولا يمكن تعطيل آخر مدير نظام أعلى نشط." : ""),
    { title: L[0], ok: L[1], danger: status !== "active", reason: true });
  if (!reason) return;
  const r = await withStepUp(() => api.post(`/users/${u.id}/status`, { status, reason }));
  if (r) { toast("تم تحديث حالة الحساب", "ok"); reload(); }
}

function editUserDialog(u, levels, self, prot, reload) {
  const form = h("form", { class: "form-grid" },
    field("الاسم المعروض", input("display_name", { value: u.display_name }), { required: true }),
    field("البريد الإلكتروني", input("email", { value: u.email || "", dir: "ltr", type: "email" })),
    field("اللغة المفضلة", select("preferred_lang", [["ar", "العربية"], ["en", "English"]], u.preferred_lang || "ar")),
    self ? null : field("درجة التصريح الأمني", select("clearance_level_id", [["", "— بدون تحديد —"], ...levels.map(l => [l.id, l.name_ar])], u.clearance_level_id || ""),
      { hint: prot ? "حساب محمي: تغيير التصريح يتطلب تحققًا حديثًا بخطوتين" : "" }));
  const m = modal({ title: "تعديل الحساب", body: form, footer: [btn("إلغاء", () => m.close()), btn("حفظ", async () => {
    const x = formValues(form);
    const data = { display_name: x.display_name, email: x.email || null, preferred_lang: x.preferred_lang };
    if (!self) data.clearance_level_id = x.clearance_level_id || null;
    const changed = Object.fromEntries(Object.entries(data).filter(([k, v]) => (u[k] ?? null) !== v));
    if (!Object.keys(changed).length) { toast("لا توجد تغييرات", "bad"); return; }
    const r = await withStepUp(() => api.put("/users/" + u.id, changed));
    if (r) { m.close(); toast("تم الحفظ", "ok"); reload(); }
  }, { kind: "primary" })] });
}

function linkEmployeeDialog(u, reload) {
  const emp = empPicker("employee_id", { value: u.employee_id || "", label: u.employee_name || "" });
  const reason = textarea("reason", { rows: 2 });
  const m = modal({ title: "ربط الحساب بسجل موظف", body: h("div", { class: "col" }, field("الموظف", emp, { required: true }), field("السبب", reason),
    h("div", { class: "tiny muted" }, "لا يُربط الموظف بأكثر من حساب واحد.")),
  footer: [btn("إلغاء", () => m.close()), btn("ربط", async () => {
    if (!emp.sel.value) { toast("اختر الموظف", "bad"); return; }
    await api.post(`/users/${u.id}/employee`, { employee_id: emp.sel.value, reason: reason.value.trim() || null });
    m.close(); toast("تم الربط", "ok"); reload();
  }, { kind: "primary" })] });
}

function rolesCard(u, self) {
  const box = h("div");
  let ended = false;
  const manage = !self && can("users.assign_roles");
  const load = () => section(box, async () => {
    const items = await api.get(`/users/${u.id}/roles`, { include_ended: ended || undefined });
    return table({ rows: items, emptyText: "لا توجد أدوار مسندة", rowClass: a => (a.active ? "" : "muted"), columns: [
      { label: "الدور", render: a => h("div", { class: "row gap-4" }, a.is_protected ? h("span", { class: "lock-ic", title: "دور محمي — يتطلب تحققًا بخطوتين" }, icon("lock")) : null,
        can("roles.view") ? h("a", { href: "#/roles/" + a.role_id, class: "bold" }, a.role_name) : h("b", null, a.role_name)) },
      { label: "النطاق", render: a => (a.scope === "global" ? "كامل المؤسسة" : h("span", null, a.scope_unit_name, a.include_subunits ? h("span", { class: "tiny muted" }, " وما يتبعها") : null)) },
      { label: "من", render: a => (a.valid_from ? date(a.valid_from) : date(a.created_at)) },
      { label: "حتى", render: a => (a.valid_until ? dt(a.valid_until) : "مفتوح") },
      { label: "أسنده / السبب", render: a => h("div", { class: "small" }, a.assigned_by || "—", a.reason ? h("div", { class: "tiny muted" }, a.reason) : null) },
      { label: "الحالة", render: a => (a.active ? h("span", { class: "badge ok" }, "ساري") : h("span", { class: "badge" }, "منتهٍ")) },
      { label: "", render: a => (manage && a.active ? btn("سحب", async () => {
        const reason = await confirmDialog(`سحب الدور «${a.role_name}» من ${u.display_name}.${a.is_protected ? " دور محمي: يتطلب تحققًا حديثًا بخطوتين، ولا يمكن سحبه من آخر مدير نظام أعلى نشط." : ""}`,
          { title: "سحب دور", ok: "سحب الدور", danger: true, reason: true });
        if (!reason) return;
        const r = await withStepUp(() => api.post(`/users/${u.id}/roles/${a.id}/revoke`, { reason }));
        if (r) { toast("سُحب الدور", "ok"); load(); }
      }, { small: true, kind: "danger" }) : null) },
    ] });
  });
  const cb = checkbox("ended", "إظهار المنتهية");
  cb.querySelector("input").addEventListener("change", e => { ended = e.target.checked; load(); });
  load();
  return card("الأدوار المسندة", h("div", null, h("div", { class: "row between mb-8" }, cb, h("span", { class: "tiny muted" }, "الدور يمنح صلاحيات تقنية فقط ولا يمنح سلطة اعتماد رسمية")), box,
    h("div", { class: "tiny muted mt-8 row gap-4" }, icon("lock"), PROTECTED_NOTE)),
  { actions: [manage ? btn("إسناد دور", () => assignRoleDialog(u, load), { small: true, kind: "primary", ic: "plus" }) : null] });
}

async function assignRoleDialog(u, onDone, presetRoleId = "") {
  const [roles, units] = await Promise.all([api.get("/roles"), lk.units()]);
  const roleSel = select("role_id", [["", "— اختر الدور —"], ...roles.map(r => [r.id, r.name_ar + (r.is_protected ? " (محمي)" : "")])], presetRoleId);
  const scope = select("scope", [["global", "كامل المؤسسة"], ["department", "إدارة محددة"]], "global");
  const unitSel = select("scope_org_unit_id", [["", "— اختر الإدارة —"], ...unitTreeOpts(units)], "");
  const inc = checkbox("include_subunits", "تشمل الوحدات التابعة", true);
  const unitBox = h("div", { class: "form-grid hidden" }, field("الإدارة", unitSel, { required: true }), h("div", { class: "field" }, h("label", null, " "), inc));
  const until = input("valid_until", { type: "datetime-local" });
  const reason = textarea("reason", { rows: 2 });
  const info = h("div");
  const upd = () => {
    const r = roles.find(x => x.id === roleSel.value);
    if (r && r.is_protected) scope.value = "global";
    scope.disabled = !!(r && r.is_protected);
    unitBox.classList.toggle("hidden", scope.value !== "department");
    replace(info, r ? h("div", { class: "col gap-4" }, r.description ? h("div", { class: "small muted" }, r.description) : null,
      r.is_protected ? h("div", { class: "note lock row top" }, icon("lock"), h("div", { class: "grow" }, PROTECTED_NOTE)) : null,
      r.requires_mfa ? h("div", { class: "note info" }, "هذا الدور يُلزم صاحبه بتفعيل التحقق بخطوتين.") : null) : null);
  };
  [roleSel, scope].forEach(x => x.addEventListener("change", upd));
  upd();
  const m = modal({ title: "إسناد دور — " + u.display_name, body: h("div", { class: "col" },
    h("div", { class: "form-grid" }, field("الدور", roleSel, { required: true }), field("النطاق", scope)), info, unitBox,
    field("ينتهي في (اختياري)", until, { hint: "يُنهى الإسناد تلقائيًا في هذا الموعد" }), field("السبب", reason, { required: true })),
  footer: [btn("إلغاء", () => m.close()), btn("إسناد", async () => {
    if (!roleSel.value) { toast("اختر الدور", "bad"); return; }
    if (scope.value === "department" && !unitSel.value) { toast("اختر الإدارة", "bad"); return; }
    if (reason.value.trim().length < 3) { reason.classList.add("invalid"); return; }
    const r = await withStepUp(() => api.post(`/users/${u.id}/roles`, { role_id: roleSel.value, scope: scope.value,
      scope_org_unit_id: scope.value === "department" ? unitSel.value : null, include_subunits: inc.querySelector("input").checked,
      valid_until: naive(until.value), reason: reason.value.trim() }));
    if (r) { m.close(); toast("أُسند الدور", "ok"); onDone(); }
  }, { kind: "primary" })] });
}

function sessionsCard(u) {
  const box = h("div");
  let ended = false;
  const load = () => section(box, async () => {
    const items = await api.get(`/users/${u.id}/sessions`, { include_ended: ended || undefined });
    return table({ rows: items, emptyText: "لا توجد جلسات نشطة", columns: [
      { label: "بدأت", render: s => h("div", { class: "small" }, dt(s.created_at), s.current ? h("div", null, h("span", { class: "badge brand" }, "جلستك الحالية")) : null) },
      { label: "آخر نشاط", render: s => (s.last_seen_at ? h("span", { class: "small" }, rel(s.last_seen_at)) : null) },
      { label: "العنوان", render: s => h("span", { class: "mono" }, s.ip || "—") },
      { label: "المتصفح", render: s => h("span", { class: "tiny muted ua", title: s.user_agent || "" }, s.user_agent || "—") },
      { label: "تنتهي", render: s => h("span", { class: "small" }, dt(s.expires_at)) },
      { label: "تحقق بخطوتين", render: s => (s.mfa_verified_at ? h("span", { class: "small" }, rel(s.mfa_verified_at)) : null) },
      { label: "الحالة", render: s => (s.revoked_at ? h("span", { class: "badge" }, "منتهية — ", SESSION_END[s.revoked_reason] || s.revoked_reason || "") : h("span", { class: "badge ok" }, "نشطة")) },
      { label: "", render: s => (!s.revoked_at ? btn("إنهاء", async () => {
        if (!(await confirmDialog("ستُنهى هذه الجلسة فورًا وسيُطلب من المستخدم الدخول مجددًا.", { title: "إنهاء جلسة", ok: "إنهاء", danger: true }))) return;
        await api.post(`/users/${u.id}/sessions/${s.id}/revoke`); toast("أُنهيت الجلسة", "ok"); load();
      }, { small: true, kind: "ghost" }) : null) },
    ] });
  });
  const cb = checkbox("ended", "إظهار المنتهية");
  cb.querySelector("input").addEventListener("change", e => { ended = e.target.checked; load(); });
  load();
  return card("الجلسات", h("div", null, h("div", { class: "row mb-8" }, cb), box), { actions: [btn("إنهاء كل الجلسات", async () => {
    const reason = await confirmDialog("ستُنهى جميع جلسات هذا المستخدم فورًا.", { title: "إنهاء كل الجلسات", ok: "إنهاء الكل", danger: true, reason: true, reasonRequired: false, reasonLabel: "السبب (اختياري)" });
    if (reason === false) return;
    const r = await api.post(`/users/${u.id}/sessions/revoke-all`, { reason: reason || null });
    toast(`أُنهيت ${num(r.sessions_revoked)} جلسة`, "ok"); load();
  }, { small: true, kind: "danger" })] });
}

// ------------------------------------------------------------------ roles
export async function roles() {
  const body = h("div");
  let items = [];
  section(body, async () => {
    items = await api.get("/roles");
    return table({ rows: items, onRow: r => go("/roles/" + r.id), emptyText: "لا توجد أدوار", columns: [
      { label: "الدور", render: r => h("div", null, h("a", { href: "#/roles/" + r.id, class: "bold" }, r.name_ar),
        h("div", { class: "tiny muted" }, h("span", { class: "ltr" }, r.name_en || ""), " · ", h("span", { class: "mono" }, r.code))) },
      { label: "الوصف", render: r => (r.description ? h("span", { class: "small" }, r.description) : null) },
      { label: "الخصائص", render: r => h("div", { class: "row wrap gap-4" }, r.is_system ? h("span", { class: "badge info" }, "أساسي") : h("span", { class: "badge" }, "مخصص"),
        r.is_protected ? h("span", { class: "badge bad" }, icon("lock"), "محمي") : null, r.requires_mfa ? h("span", { class: "badge violet" }, icon("shield"), "يتطلب تحققًا بخطوتين") : null) },
      { label: "الصلاحيات", render: r => num(r.permission_count) },
      { label: "المستخدمون", render: r => num(r.user_count) },
      { label: "آخر تحديث", render: r => h("span", { class: "small muted" }, date(r.updated_at)) },
    ] });
  });
  return h("div", null,
    pageHead({ title: "الأدوار والصلاحيات", sub: "الأدوار التقنية وما تمنحه من صلاحيات داخل المنظومة", actions: [
      can("roles.manage") ? btn("دور جديد", () => createRoleDialog(items), { kind: "primary", ic: "plus" }) : null] }),
    h("div", { class: "note info row top mb-12" }, icon("info"), h("div", { class: "grow" }, TECH_NOTE)),
    h("div", { class: "card" }, body));
}

function createRoleDialog(items) {
  const form = h("form", { class: "form-grid" },
    field("رمز الدور", input("code", { dir: "ltr", class: "input mono", maxlength: 64 }), { required: true, hint: "حروف لاتينية صغيرة وأرقام و _ ويبدأ بحرف" }),
    field("نسخ الصلاحيات من دور", select("copy_from", [["", "— البدء بدون صلاحيات —"], ...items.map(r => [r.id, r.name_ar])], "")),
    field("الاسم بالعربية", input("name_ar"), { required: true }), field("الاسم بالإنجليزية", input("name_en", { dir: "ltr" }), { required: true }),
    field("الوصف", textarea("description", { rows: 2 }), { span2: true }),
    h("div", { class: "field span-2" }, checkbox("requires_mfa", "يُلزم أصحاب هذا الدور بالتحقق بخطوتين")));
  const m = modal({ title: "دور جديد", body: h("div", { class: "col" }, form, h("div", { class: "tiny muted" }, "بعد الإنشاء تُضبط الصلاحيات من منشئ الصلاحيات.")),
    footer: [btn("إلغاء", () => m.close()), btn("إنشاء", async () => {
      const x = formValues(form);
      if (!/^[a-z][a-z0-9_]{2,63}$/.test(x.code)) { toast("رمز الدور غير صالح", "bad"); return; }
      if (x.name_ar.length < 2 || x.name_en.length < 2) { toast("أدخل اسم الدور بالعربية والإنجليزية", "bad"); return; }
      const permissions = x.copy_from ? (await api.get("/roles/" + x.copy_from)).permissions : [];
      const r = await api.post("/roles", { code: x.code, name_ar: x.name_ar, name_en: x.name_en, description: x.description || null, requires_mfa: x.requires_mfa, permissions });
      m.close(); toast("أُنشئ الدور", "ok"); go("/roles/" + r.id);
    }, { kind: "primary" })] });
}

export async function role({ id }) {
  const wrap = h("div");
  const reload = () => section(wrap, async () => {
    const [r, cats] = await Promise.all([api.get("/roles/" + id), api.get("/permissions")]);
    return rolePage(r, cats, reload);
  });
  await reload();
  return wrap;
}

function rolePage(r, cats, reload) {
  const M = can("roles.manage");
  const sel = new Set(r.permissions), orig = new Set(r.permissions);
  const all = cats.flatMap(c => c.permissions);
  const f = { q: "", only: false };
  const grid = h("div", { class: "perm-grid" });
  const stat = h("div", { class: "row wrap small" });
  const reason = input("reason", { placeholder: "سبب التعديل (اختياري — يُسجَّل في سجل التدقيق)", class: "input wide" });
  const save = btn("حفظ الصلاحيات", async () => {
    const res = await withStepUp(() => api.put(`/roles/${r.id}/permissions`, { permissions: [...sel].sort(), reason: reason.value.trim() || null }));
    if (!res) return;
    toast(`حُفظت الصلاحيات (+${res.added.length} / −${res.removed.length})`, "ok"); reload();
  }, { kind: "primary", ic: "check" });
  const matches = p => (!f.q || [p.name_ar, p.name_en, p.code].some(v => v && v.toLowerCase().includes(f.q))) && (!f.only || sel.has(p.code));
  const drawStat = () => {
    const added = [...sel].filter(c => !orig.has(c)).length, removed = [...orig].filter(c => !sel.has(c)).length;
    replace(stat, h("span", null, h("b", null, num(sel.size)), ` من ${num(all.length)} صلاحية محددة`),
      added || removed ? h("span", { class: "badge warn" }, `تغييرات غير محفوظة: +${added} / −${removed}`) : h("span", { class: "badge ok" }, "لا توجد تغييرات غير محفوظة"));
    save.disabled = !(added || removed);
  };
  const draw = () => {
    const blocks = cats.map(c => {
      const vis = c.permissions.filter(matches);
      if (!vis.length) return null;
      const cnt = h("span", { class: "tiny muted" });
      const updCnt = () => { cnt.textContent = ` ${c.permissions.filter(p => sel.has(p.code)).length}/${c.permissions.length}`; };
      updCnt();
      return h("div", { class: "perm-cat" },
        h("h4", null, h("span", null, c.label, cnt), M ? h("span", { class: "row gap-4" },
          h("button", { type: "button", class: "link-btn tiny", onclick: () => { vis.forEach(p => sel.add(p.code)); draw(); } }, "تحديد الكل"),
          h("button", { type: "button", class: "link-btn tiny", onclick: () => { vis.forEach(p => sel.delete(p.code)); draw(); } }, "إلغاء الكل")) : null),
        vis.map(p => {
          const cb = h("input", { type: "checkbox", checked: sel.has(p.code), disabled: !M, "aria-label": p.name_ar });
          const row = h("label", { class: ["perm", sel.has(p.code) !== orig.has(p.code) && "changed"], title: p.description || p.name_en || "" }, cb,
            h("span", { class: "grow" }, h("span", { class: "small" }, p.name_ar), h("span", { class: "mono tiny muted perm-code" }, p.code)),
            p.is_sensitive ? h("span", { class: "badge bad", title: "صلاحية حساسة" }, icon("lock"), "حساسة") : null);
          cb.addEventListener("change", () => {
            cb.checked ? sel.add(p.code) : sel.delete(p.code);
            row.classList.toggle("changed", sel.has(p.code) !== orig.has(p.code));
            updCnt(); drawStat();
            if (f.only && !cb.checked) draw();
          });
          return row;
        }));
    }).filter(Boolean);
    replace(grid, blocks.length ? blocks : h("div", { class: "small muted" }, "لا توجد صلاحيات مطابقة"));
    drawStat();
  };
  draw();
  const q = input("q", { type: "search", placeholder: "بحث في الصلاحيات (الاسم أو الرمز)", class: "input wide" });
  q.addEventListener("input", debounce(() => { f.q = q.value.trim().toLowerCase(); draw(); }, 150));
  const only = checkbox("only", "المحددة فقط");
  only.querySelector("input").addEventListener("change", e => { f.only = e.target.checked; draw(); });
  const visible = () => all.filter(matches);
  const actions = [];
  if (M) actions.push(btn("تعديل البيانات", () => editRoleDialog(r, reload), { ic: "edit" }));
  if (M && !r.is_system && !r.is_protected) actions.push(btn("حذف الدور", async () => {
    if (r.user_count) { toast("لا يمكن حذف دور مسند لمستخدمين؛ اسحبه منهم أولًا", "bad"); return; }
    if (!(await confirmDialog(`سيُحذف الدور «${r.name_ar}» وصلاحياته نهائيًا، ويبقى أثره في سجل التدقيق.`, { title: "حذف الدور", ok: "حذف", danger: true }))) return;
    await api.del("/roles/" + r.id); toast("حُذف الدور", "ok"); go("/roles");
  }, { kind: "danger", ic: "trash" }));
  return h("div", null,
    pageHead({ title: r.name_ar, sub: h("span", { class: "row wrap" }, h("span", { class: "mono" }, r.code), r.name_en ? h("span", { class: "ltr muted" }, r.name_en) : null,
      r.is_system ? h("span", { class: "badge info" }, "أساسي") : h("span", { class: "badge" }, "مخصص"), r.is_protected ? h("span", { class: "badge bad" }, icon("lock"), "محمي") : null,
      r.requires_mfa ? h("span", { class: "badge violet" }, icon("shield"), "يتطلب تحققًا بخطوتين") : null),
    crumbs: [{ label: "الأدوار والصلاحيات", href: "/roles" }, { label: r.name_ar }], actions }),
    h("div", { class: "note info row top mb-12" }, icon("info"), h("div", { class: "grow" }, TECH_NOTE)),
    r.is_protected ? h("div", { class: "note lock row top mb-12" }, icon("lock"), h("div", { class: "grow" }, "دور محمي: أي تعديل على بياناته أو صلاحياته يتطلب تحققًا حديثًا بخطوتين من حساب مفعَّل عليه التحقق، ويُسجَّل كحدث أمني حرج.")) : null,
    r.description ? h("div", { class: "small muted mb-12" }, r.description) : null,
    card("منشئ الصلاحيات", h("div", { class: "col gap-12" },
      h("div", { class: "filters" }, q, only, h("div", { class: "grow" }),
        M ? btn("تحديد الكل", () => { visible().forEach(p => sel.add(p.code)); draw(); }, { small: true }) : null,
        M ? btn("إلغاء الكل", () => { visible().forEach(p => sel.delete(p.code)); draw(); }, { small: true }) : null),
      stat, grid,
      M ? h("div", { class: "row wrap save-bar" }, reason, save) : h("div", { class: "tiny muted" }, "عرض فقط — تعديل الصلاحيات يتطلب صلاحية إدارة الأدوار."),
      h("div", { class: "tiny muted" }, "«تحديد الكل / إلغاء الكل» يطبَّق على الصلاحيات الظاهرة حسب البحث. لا يمكنك إضافة صلاحيات إلى دور مسند إليك."))),
    card(`المستخدمون المسند إليهم (${num(r.assignments.length)})`, table({ rows: r.assignments, emptyText: "الدور غير مسند لأي مستخدم حاليًا", columns: [
      ...(can("users.assign_roles") ? [{ label: "", render: a => btn("سحب", async () => {
        const why = await confirmDialog(`سحب دور «${r.name_ar}» من ${a.user_name}؟`, { title: "سحب الدور", ok: "سحب", danger: true, reason: true });
        if (why === false) return;
        const ok = await withStepUp(() => api.post(`/users/${a.user_id}/roles/${a.id}/revoke`, { reason: why }));
        if (ok) { toast("سُحب الدور", "ok"); reload(); }
      }, { small: true, kind: "ghost", ic: "x" }) }] : []),
      { label: "المستخدم", render: a => (can("users.view") ? h("a", { href: "#/users/" + a.user_id, class: "bold" }, a.user_name) : a.user_name) },
      { label: "النطاق", render: a => (a.scope === "global" ? "كامل المؤسسة" : `${a.scope_unit_name || ""}${a.include_subunits ? " وما يتبعها" : ""}`) },
      { label: "حتى", render: a => (a.valid_until ? dt(a.valid_until) : "مفتوح") }, { label: "أسنده", render: a => a.assigned_by },
      { label: "السبب", render: a => (a.reason ? h("span", { class: "small" }, a.reason) : null) },
    ] }), { cls: "mt-12", actions: [can("users.assign_roles") ? btn("إسناد الدور لمستخدم", async () => {
      const list = await api.get("/users", { size: 200, sort: "display_name" });
      const users = (list.items || list).filter(u => u.status === "active" || u.status === "pending");
      const sel = select("user_id", [["", "— اختر المستخدم —"], ...users.map(u => [u.id, `${u.display_name} (${u.username})${u.unit_name ? " — " + u.unit_name : ""}`])], "");
      const box = h("div");
      const m = modal({ title: `إسناد دور «${r.name_ar}»`, size: "narrow", body: h("div", { class: "col" }, field("المستخدم", sel, { required: true }), box),
        footer: [btn("إلغاء", () => m.close()), btn("متابعة", async () => {
          const u = users.find(x => x.id === sel.value);
          if (!u) { toast("اختر المستخدم", "bad"); return; }
          m.close();
          assignRoleDialog(u, reload, r.id);
        }, { kind: "primary" })] });
    }, { small: true, kind: "primary", ic: "plus" }) : null] }));
}

function editRoleDialog(r, reload) {
  const form = h("form", { class: "form-grid" },
    field("الاسم بالعربية", input("name_ar", { value: r.name_ar }), { required: true }), field("الاسم بالإنجليزية", input("name_en", { value: r.name_en || "", dir: "ltr" }), { required: true }),
    field("الوصف", textarea("description", { rows: 2, value: r.description || "" }), { span2: true }),
    h("div", { class: "field span-2" }, checkbox("requires_mfa", "يُلزم أصحاب هذا الدور بالتحقق بخطوتين", !!r.requires_mfa)));
  const m = modal({ title: "تعديل بيانات الدور", body: form, footer: [btn("إلغاء", () => m.close()), btn("حفظ", async () => {
    const x = formValues(form);
    const data = { name_ar: x.name_ar, name_en: x.name_en, description: x.description || null, requires_mfa: x.requires_mfa };
    const changed = Object.fromEntries(Object.entries(data).filter(([k, v]) => (r[k] ?? null) !== v));
    if (!Object.keys(changed).length) { toast("لا توجد تغييرات", "bad"); return; }
    const res = await withStepUp(() => api.put("/roles/" + r.id, changed));
    if (res) { m.close(); toast("تم الحفظ", "ok"); reload(); }
  }, { kind: "primary" })] });
}
