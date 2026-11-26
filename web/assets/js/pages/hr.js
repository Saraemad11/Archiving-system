// HR center: attendance, leave (approved through the workflow engine), performance reviews and HR statistics.
import { api } from "../core/api.js";
import { setQuery } from "../core/router.js";
import { can, canAny, session, uid } from "../core/session.js";
import * as lk from "../core/lookups.js";
import { dt, date, num } from "../core/fmt.js";
import {
  h, replace, icon, pageHead, card, table, pager, btn, field, input, select, textarea, formValues, modal, confirmDialog,
  toast, toastErr, tabs, section, empty, dl, kpi, barList, debounce,
} from "../core/ui.js";
import { EMP_STATUS, empPicker, unitTreeOpts, lines } from "./org.js";

const ATT = { present: ["حاضر", "ok"], late: ["متأخر", "warn"], absent: ["غائب", "bad"], leave: ["إجازة", "info"], remote: ["عن بُعد", "violet"], holiday: ["عطلة", ""] };
const ATT_SRC = { self: "ذاتي", manual: "يدوي", device: "جهاز", import: "استيراد" };
const LEAVE_ST = { pending: ["قيد الاعتماد", "warn"], approved: ["معتمدة", "ok"], rejected: ["مرفوضة", "bad"], cancelled: ["ملغاة", ""] };
const REVIEW_ST = { draft: ["مسودة", ""], submitted: ["مُقدَّم — بانتظار اطلاع الموظف", "info"], acknowledged: ["اطّلع عليه الموظف", "ok"] };
const tag = (map, s) => { const [l, t] = map[s] || [s, ""]; return h("span", { class: ["badge", t] }, h("span", { class: "d" }), l); };
const opts = map => Object.entries(map).map(([k, v]) => [k, v[0]]);
const ld = (days = 0) => { const d = new Date(Date.now() + days * 86400000); return new Date(d.getTime() - d.getTimezoneOffset() * 60000).toISOString().slice(0, 10); };
const tmFmt = new Intl.DateTimeFormat(document.documentElement.lang === "en" ? "en-GB" : "ar-EG-u-nu-latn", { timeZone: "Africa/Cairo", hour: "2-digit", minute: "2-digit" });
const tm = v => (v ? tmFmt.format(new Date(v)) : "—");
const hhmm = v => { if (!v) return ""; const d = new Date(v); return `${String(d.getHours()).padStart(2, "0")}:${String(d.getMinutes()).padStart(2, "0")}`; };
const naiveUtc = (day, time) => (day && time ? new Date(`${day}T${time}`).toISOString().slice(0, 19) : null);
// Friday & Saturday are the weekly rest days (same rule as the server). Official holidays are not configured yet.
function workingDays(a, b) {
  if (!a || !b || b < a) return 0;
  let n = 0;
  for (let d = new Date(a + "T00:00:00Z"), end = new Date(b + "T00:00:00Z"); d <= end; d.setUTCDate(d.getUTCDate() + 1)) if (![5, 6].includes(d.getUTCDay())) n++;
  return n;
}
function scoreBar(v) {
  if (v === null || v === undefined) return h("span", { class: "faint" }, "—");
  return h("div", { class: "row score" }, h("div", { class: "progress grow" }, h("i", { style: { width: Math.max(0, Math.min(100, v)) + "%" } })), h("b", { class: "ltr" }, num(v)));
}
function seg(items, value, onChange) {
  const el = h("div", { class: "segmented" }, items.map(([v, l]) => h("button", { type: "button", class: v === value ? "on" : "", onclick: e => {
    el.querySelectorAll("button").forEach(b => b.classList.toggle("on", b === e.currentTarget)); onChange(v);
  } }, l)));
  return el;
}

export default async function hrCenter(_, query) {
  const emp = session.me.employee;
  const units = await lk.units().catch(() => []);
  const T = [
    (emp || canAny("hr.attendance.view", "hr.attendance.manage")) && { key: "attendance", label: "الحضور والانصراف" },
    ((emp && can("hr.leave.request")) || can("hr.leave.manage")) && { key: "leaves", label: "الإجازات" },
    (emp || canAny("hr.performance.view", "hr.performance.manage")) && { key: "performance", label: "تقييم الأداء" },
    can("reports.view") && canAny("hr.attendance.view", "hr.leave.manage", "hr.performance.view") && { key: "reports", label: "تقارير الموارد البشرية" },
  ].filter(Boolean);
  const head = pageHead({ title: "الموارد البشرية", sub: "الحضور والإجازات وتقييم الأداء — تُعتمد الإجازات عبر مسار العمل المعتمد" });
  const note = h("div", { class: "note info row top mb-12" }, icon("calendar"), h("div", { class: "grow" },
    "العطلة الأسبوعية: الجمعة والسبت، وتُستبعد من أيام العمل تلقائيًا. العطلات الرسمية لم تُضبط بعد في المنظومة، لذا لا تُستبعد من حساب أيام الإجازة."));
  if (!T.length) return h("div", null, head, empty("لا توجد خدمات موارد بشرية متاحة لحسابك", emp ? "" : "حسابك غير مرتبط بسجل موظف", "lock"));
  const body = h("div");
  const F = { attendance: () => attendanceTab(units), leaves: () => leavesTab(units), performance: () => performanceTab(), reports: () => reportsTab(units) };
  const show = k => { setQuery({ tab: k === T[0].key ? "" : k }); return section(body, async () => F[k]()); };
  const first = T.find(t => t.key === query.tab) ? query.tab : T[0].key;
  const bar = tabs(T, first, show);
  show(first);
  return h("div", null, head, note, emp ? null : h("div", { class: "note warn mb-12" }, "حسابك غير مرتبط بسجل موظف؛ تظهر لك وظائف الإدارة فقط."), bar, body);
}

// ------------------------------------------------------------------ attendance
function attendanceTab(units) {
  const emp = session.me.employee;
  const view = can("hr.attendance.view");
  const lower = h("div");
  const parts = view ? seg([["records", "سجل الحضور"], ["summary", "الملخص الشهري"]], "records", v => replace(lower, v === "summary" ? summaryCard(units) : recordsCard(units))) : null;
  replace(lower, recordsCard(units));
  return h("div", { class: "col gap-12" }, emp ? todayCard() : null, parts ? h("div", null, parts) : null, lower);
}

function todayCard() {
  const box = h("div");
  const load = () => section(box, async () => {
    const a = await api.get("/hr/attendance/today");
    const cell = (l, v) => h("div", { class: "att-cell" }, h("div", { class: "tiny muted" }, l), h("div", { class: "v" }, v));
    return h("div", { class: "row wrap gap-16" },
      cell("الحضور", tm(a && a.check_in)), cell("الانصراف", tm(a && a.check_out)), cell("ساعات العمل", a && a.hours != null ? num(a.hours) : "—"),
      a ? tag(ATT, a.status) : h("span", { class: "badge" }, "لم يُسجَّل بعد"),
      h("div", { class: "grow" }),
      !a || !a.check_in ? btn("تسجيل الحضور", async () => { await api.post("/hr/attendance/check-in"); toast("سُجّل الحضور", "ok"); load(); }, { kind: "primary", ic: "clock" })
        : !a.check_out ? btn("تسجيل الانصراف", async () => { await api.post("/hr/attendance/check-out"); toast("سُجّل الانصراف", "ok"); load(); }, { kind: "accent", ic: "logout" })
          : h("span", { class: "badge ok" }, icon("check"), "اكتمل يوم العمل"));
  });
  load();
  return card(`يومي — ${date(ld())}`, h("div", null, box, h("div", { class: "tiny muted mt-8" }, "يُسجَّل الوقت من خادم المنظومة وليس من جهازك.")));
}

function recordsCard(units) {
  const view = can("hr.attendance.view"), manage = can("hr.attendance.manage");
  const f = { date_from: ld(-30), date_to: ld(), unit_id: "", status: "", q: "", page: 1 };
  const body = h("div");
  const load = () => section(body, async () => {
    const r = await api.get("/hr/attendance", f);
    return h("div", null, table({ rows: r.items, emptyText: "لا توجد سجلات في الفترة المحددة", columns: [
      view ? { label: "الموظف", render: a => h("a", { href: "#/employees/" + a.employee_id }, a.employee_name) } : null,
      view ? { label: "الإدارة", render: a => h("span", { class: "small" }, a.unit_name || "") } : null,
      { label: "التاريخ", render: a => date(a.work_date) }, { label: "الحضور", render: a => tm(a.check_in) }, { label: "الانصراف", render: a => tm(a.check_out) },
      { label: "الساعات", render: a => (a.hours != null ? num(a.hours) : null) }, { label: "الحالة", render: a => tag(ATT, a.status) },
      { label: "المصدر", render: a => ATT_SRC[a.source] || a.source }, { label: "ملاحظات", render: a => a.notes },
      manage ? { label: "", render: a => btn("تعديل", () => attendanceDialog(a, load), { small: true, kind: "ghost" }) } : null,
    ].filter(Boolean) }), pager(r, p => { f.page = p; load(); }));
  });
  const on = k => e => { f[k] = e.target.value; f.page = 1; load(); };
  load();
  return card(view ? "سجل الحضور" : "سجل حضوري", h("div", null,
    h("div", { class: "filters mb-12" }, h("span", { class: "small muted" }, "من"), input("date_from", { type: "date", value: f.date_from, onchange: on("date_from") }),
      h("span", { class: "small muted" }, "إلى"), input("date_to", { type: "date", value: f.date_to, onchange: on("date_to") }),
      view ? input("q", { type: "search", placeholder: "اسم الموظف أو رقمه", oninput: debounce(on("q"), 300) }) : null,
      view ? select("unit_id", [["", "كل الإدارات"], ...unitTreeOpts(units)], "", { onchange: on("unit_id") }) : null,
      select("status", [["", "كل الحالات"], ...opts(ATT)], "", { onchange: on("status") })),
    body), { actions: [manage ? btn("تسجيل يدوي", () => attendanceDialog(null, load), { small: true, kind: "primary", ic: "plus" }) : null] });
}

function attendanceDialog(a, reload) {
  const who = empPicker("employee_id", { value: a ? a.employee_id : "", label: a ? a.employee_name : "", status: "active" });
  const form = h("form", { class: "form-grid" },
    field("الموظف", who, { required: true, span2: true }),
    field("التاريخ", input("work_date", { type: "date", value: a ? a.work_date : ld() }), { required: true }),
    field("الحالة", select("status", opts(ATT), a ? a.status : "present")),
    field("وقت الحضور", input("check_in", { type: "time", value: a ? hhmm(a.check_in) : "" })),
    field("وقت الانصراف", input("check_out", { type: "time", value: a ? hhmm(a.check_out) : "" })),
    field("ملاحظات", textarea("notes", { rows: 2, value: a ? a.notes || "" : "" }), { span2: true }));
  const m = modal({ title: a ? "تعديل سجل حضور" : "تسجيل حضور يدوي", body: h("div", { class: "col" },
    h("div", { class: "note" }, "يحل التسجيل اليدوي محل سجل اليوم نفسه للموظف إن وُجد، ويُسجَّل في سجل التدقيق."), form),
  footer: [btn("إلغاء", () => m.close()), btn("حفظ", async () => {
    const x = formValues(form);
    if (!x.employee_id || !x.work_date) { toast("اختر الموظف والتاريخ", "bad"); return; }
    await api.post("/hr/attendance", { employee_id: x.employee_id, work_date: x.work_date, status: x.status, notes: x.notes || null,
      check_in: naiveUtc(x.work_date, x.check_in), check_out: naiveUtc(x.work_date, x.check_out) });
    m.close(); toast("تم الحفظ", "ok"); reload();
  }, { kind: "primary" })] });
}

function summaryCard(units) {
  const f = { month: ld().slice(0, 7), unit_id: "" };
  const body = h("div");
  const load = () => section(body, async () => {
    const r = await api.get("/hr/attendance/summary", f);
    return h("div", null,
      h("div", { class: "row wrap mb-12" }, h("span", { class: "chip" }, `أيام العمل في الشهر: ${num(r.working_days)}`),
        Object.entries(r.totals).map(([k, n]) => h("span", { class: "chip" }, `${(ATT[k] || [k])[0]}: ${num(n)}`))),
      table({ rows: r.employees, emptyText: "لا يوجد موظفون ضمن النطاق", columns: [
        { label: "الموظف", render: x => h("a", { href: "#/employees/" + x.employee_id }, x.employee_name) }, { label: "الوحدة", render: x => x.unit_name },
        { label: "السجلات", render: x => num(x.records) },
        ...["present", "late", "absent", "leave", "remote"].map(k => ({ label: ATT[k][0], render: x => (x.by_status[k] ? num(x.by_status[k]) : h("span", { class: "faint" }, "0")) })),
        { label: "ساعات العمل", render: x => num(x.total_hours) },
      ] }));
  });
  load();
  return card("الملخص الشهري للحضور", h("div", null, h("div", { class: "filters mb-12" },
    input("month", { type: "month", value: f.month, onchange: e => { f.month = e.target.value; load(); } }),
    select("unit_id", [["", "كل الوحدات"], ...unitTreeOpts(units)], "", { onchange: e => { f.unit_id = e.target.value; load(); } })), body));
}

// ------------------------------------------------------------------ leaves
async function leavesTab(units) {
  const emp = session.me.employee, manage = can("hr.leave.manage");
  const types = await api.get("/hr/leave-types");
  const balBox = h("div"), mineBox = h("div"), allBox = h("div");
  const loadBal = () => section(balBox, async () => {
    const r = await api.get("/hr/leave-balances");
    return r.balances.length ? h("div", { class: "grid g-3" }, r.balances.map(b => h("div", { class: "bal" },
      h("div", { class: "bold small" }, b.name_ar),
      h("div", { class: "v" }, b.requires_balance ? num(b.available_days) : "—", b.requires_balance ? h("span", { class: "tiny muted" }, " يوم متاح") : h("span", { class: "tiny muted" }, " غير مقيدة برصيد")),
      h("div", { class: "tiny muted" }, `المستحق ${num(b.entitled_days)} · التسوية ${num(b.adjusted_days)} · المستخدم ${num(b.used_days)} · قيد الاعتماد ${num(b.pending_days)}`))))
      : empty("لا توجد أنواع إجازات مفعّلة");
  });
  const mineF = { page: 1 };
  const loadMine = () => section(mineBox, async () => {
    const r = await api.get("/hr/leaves", { mine: true, page: mineF.page });
    return h("div", null, leavesTable(r.items, false, refresh), pager(r, p => { mineF.page = p; loadMine(); }));
  });
  const allF = { status: "", unit_id: "", year: String(new Date().getFullYear()), page: 1 };
  const loadAll = () => section(allBox, async () => {
    const r = await api.get("/hr/leaves", allF);
    return h("div", null, leavesTable(r.items, true, refresh), pager(r, p => { allF.page = p; loadAll(); }));
  });
  function refresh() { if (emp) { loadBal(); loadMine(); } if (manage) loadAll(); }
  refresh();
  const y = new Date().getFullYear();
  const onAll = k => e => { allF[k] = e.target.value; allF.page = 1; loadAll(); };
  const newBtn = (emp && can("hr.leave.request")) || manage ? btn("طلب إجازة", () => leaveDialog(types, refresh), { kind: "primary", ic: "plus", small: true }) : null;
  return h("div", { class: "col gap-12" },
    emp ? card(`أرصدة إجازاتي — ${y}`, balBox, { actions: [newBtn] }) : null,
    emp ? card("طلبات إجازتي", h("div", null, h("div", { class: "tiny muted mb-8" }, "كل طلب إجازة يُنشئ طلبًا في مسار العمل ويُعتمد وفق المسار المعتمد ومصفوفة السلطات."), mineBox)) : null,
    manage ? card("كل طلبات الإجازة ضمن نطاقك", h("div", null, h("div", { class: "filters mb-12" },
      select("status", [["", "كل الحالات"], ...opts(LEAVE_ST)], "", { onchange: onAll("status") }),
      select("unit_id", [["", "كل الوحدات"], ...unitTreeOpts(units)], "", { onchange: onAll("unit_id") }),
      select("year", [y - 1, y, y + 1].map(v => [String(v), String(v)]), allF.year, { onchange: onAll("year") })), allBox),
    { actions: [emp ? null : newBtn, btn("تعديل رصيد", () => balanceDialog(types, refresh), { small: true, ic: "edit" })] }) : null);
}

function leavesTable(items, showEmp, reload) {
  return table({ rows: items, emptyText: "لا توجد طلبات إجازة", columns: [
    showEmp ? { label: "الموظف", render: l => h("a", { href: "#/employees/" + l.employee_id }, l.employee_name) } : null,
    { label: "النوع", render: l => h("div", null, l.leave_type && l.leave_type.name_ar, l.reason ? h("div", { class: "tiny muted" }, l.reason) : null) },
    { label: "من", render: l => date(l.start_date) }, { label: "إلى", render: l => date(l.end_date) },
    { label: "أيام العمل", render: l => h("b", null, num(l.days)) }, { label: "الحالة", render: l => tag(LEAVE_ST, l.status) },
    { label: "طلب الاعتماد", render: l => (l.request ? h("a", { href: "#/requests/" + l.request.id, class: "mono" }, l.request.request_number) : null) },
    { label: "تاريخ التقديم", render: l => h("span", { class: "small muted" }, date(l.created_at)) },
    { label: "", render: l => (l.status === "pending" ? btn("إلغاء", async () => {
      const reason = await confirmDialog("سيُلغى طلب الإجازة ويتوقف مسار اعتماده مع الاحتفاظ بالسجل.", { title: "إلغاء طلب الإجازة", ok: "إلغاء الطلب", danger: true, reason: true });
      if (!reason) return;
      await api.post(`/hr/leaves/${l.id}/cancel`, { reason }); toast("أُلغي طلب الإجازة", "ok"); reload();
    }, { small: true, kind: "danger" }) : null) },
  ].filter(Boolean) });
}

function leaveDialog(types, onDone) {
  const manage = can("hr.leave.manage"), emp = session.me.employee;
  const who = manage ? empPicker("employee_id", { emptyLabel: emp ? "— نفسي —" : "— اختر موظفًا —", status: "active" }) : null;
  const type = select("leave_type_id", types.map(t => [t.id, t.name_ar]), types[0] && types[0].id);
  const s = input("start_date", { type: "date", value: ld(1) }), e = input("end_date", { type: "date", value: ld(1) });
  const est = h("div", { class: "note info" });
  const bal = h("div", { class: "small muted" });
  const upd = () => {
    e.min = s.value;
    replace(est, !s.value || !e.value ? "حدد بداية الإجازة ونهايتها" : e.value < s.value ? "تاريخ النهاية يسبق تاريخ البداية"
      : `أيام العمل التقديرية: ${workingDays(s.value, e.value)} يوم (تُستبعد الجمعة والسبت) — يحتسبها الخادم نهائيًا عند التقديم.`);
  };
  const loadBal = async () => {
    replace(bal, "");
    const eid = who && who.sel.value;
    if (!eid && !emp) return;
    try {
      const r = await api.get("/hr/leave-balances", { employee_id: eid || undefined });
      const b = r.balances.find(x => x.leave_type_id === type.value);
      if (b) replace(bal, b.requires_balance ? `الرصيد المتاح لهذا النوع: ${num(b.available_days)} يوم (بعد خصم الطلبات قيد الاعتماد)` : "هذا النوع غير مقيد برصيد");
    } catch (ex) { replace(bal, ""); }
  };
  [s, e].forEach(x => x.addEventListener("change", upd));
  type.addEventListener("change", loadBal);
  if (who) who.sel.addEventListener("change", loadBal);
  upd(); loadBal();
  const reason = textarea("reason", { rows: 2 });
  const m = modal({ title: "طلب إجازة جديد", body: h("div", { class: "form-grid" },
    who ? field("الموظف", who, { span2: true, hint: "لمسؤولي الإجازات: التقديم نيابة عن موظف" }) : null,
    field("نوع الإجازة", type, { required: true, span2: true }), h("div", { class: "span-2" }, bal),
    field("من", s, { required: true }), field("إلى", e, { required: true }), h("div", { class: "span-2" }, est),
    field("السبب / ملاحظات", reason, { span2: true })),
  footer: [btn("إلغاء", () => m.close()), btn("تقديم الطلب", async () => {
    if (!type.value || !s.value || !e.value) { toast("أكمل بيانات الطلب", "bad"); return; }
    if (who && !who.sel.value && !emp) { toast("اختر الموظف", "bad"); return; }
    const r = await api.post("/hr/leaves", { leave_type_id: type.value, start_date: s.value, end_date: e.value, reason: reason.value.trim() || null,
      employee_id: (who && who.sel.value) || null });
    m.close();
    toast(`قُدّم طلب الإجازة: ${num(r.days)} يوم عمل${r.request ? " — رقم الطلب " + r.request.request_number : ""}`, "ok");
    window.dispatchEvent(new Event("eims:refresh-badges"));
    onDone();
  }, { kind: "primary", ic: "send" })] });
}

function balanceDialog(types, onDone) {
  const who = empPicker("employee_id", { status: "active" });
  const bt = types.filter(t => t.requires_balance);
  const type = select("leave_type_id", bt.map(t => [t.id, t.name_ar]), bt[0] && bt[0].id);
  const year = input("year", { type: "number", min: 2000, max: 2100, value: String(new Date().getFullYear()) });
  const ent = input("entitled_days", { type: "number", min: 0, max: 366, step: "0.5" });
  const adj = input("adjusted_days", { type: "number", min: -366, max: 366, step: "0.5", value: "0" });
  const reason = textarea("reason", { rows: 2 });
  const cur = h("div", { class: "small muted span-2" });
  const loadCur = async () => {
    replace(cur, "");
    if (!who.sel.value || !type.value) return;
    try {
      const r = await api.get("/hr/leave-balances", { employee_id: who.sel.value, year: year.value });
      const b = r.balances.find(x => x.leave_type_id === type.value);
      if (!b) return;
      ent.value = b.entitled_days; adj.value = b.adjusted_days;
      replace(cur, `الحالي: مستحق ${num(b.entitled_days)} · تسوية ${num(b.adjusted_days)} · مستخدم ${num(b.used_days)} · قيد الاعتماد ${num(b.pending_days)} · متاح ${num(b.available_days)}`);
    } catch (e) { toastErr(e); }
  };
  [who.sel, type, year].forEach(x => x.addEventListener("change", loadCur));
  const m = modal({ title: "تعديل رصيد إجازة", body: h("div", { class: "form-grid" }, field("الموظف", who, { required: true, span2: true }),
    field("نوع الإجازة", type, { required: true }), field("السنة", year, { required: true }), cur,
    field("الأيام المستحقة", ent, { required: true }), field("أيام التسوية (+/−)", adj),
    field("سبب التعديل", reason, { required: true, span2: true, hint: "يُسجَّل في سجل التدقيق" })),
  footer: [btn("إلغاء", () => m.close()), btn("حفظ", async () => {
    if (!who.sel.value || !type.value || ent.value === "") { toast("أكمل البيانات", "bad"); return; }
    if (reason.value.trim().length < 3) { reason.classList.add("invalid"); return; }
    await api.put("/hr/leave-balances", { employee_id: who.sel.value, leave_type_id: type.value, year: +year.value, entitled_days: +ent.value, adjusted_days: +adj.value || 0, reason: reason.value.trim() });
    m.close(); toast("تم تعديل الرصيد", "ok"); onDone();
  }, { kind: "primary" })] });
}

// ------------------------------------------------------------------ performance
function performanceTab() {
  const emp = session.me.employee, manage = can("hr.performance.manage"), scoped = canAny("hr.performance.view", "hr.performance.manage");
  const f = { status: "", page: 1, mine: !scoped };
  const body = h("div");
  const load = () => section(body, async () => {
    const r = await api.get("/hr/performance", { status: f.status, page: f.page, mine: f.mine || undefined });
    return h("div", null, table({ rows: r.items, onRow: x => reviewView(x.id, load), emptyText: f.mine ? "لا توجد تقييمات مقدَّمة لك بعد" : "لا توجد تقييمات ضمن نطاقك", columns: [
      { label: "الموظف", render: x => h("b", null, x.employee_name) },
      { label: "الفترة", render: x => h("div", null, x.period_label, x.period_start ? h("div", { class: "tiny muted" }, `${date(x.period_start)} — ${x.period_end ? date(x.period_end) : ""}`) : null) },
      { label: "النتيجة", render: x => scoreBar(x.overall_score) }, { label: "التقدير", render: x => x.rating },
      { label: "المقيِّم", render: x => x.reviewer_name }, { label: "الحالة", render: x => tag(REVIEW_ST, x.status) },
      { label: "آخر تحديث", render: x => h("span", { class: "small muted" }, date(x.updated_at)) },
    ] }), pager(r, p => { f.page = p; load(); }));
  });
  load();
  return card("تقييمات الأداء", h("div", null,
    h("div", { class: "filters mb-12" },
      emp && scoped ? seg([["", "ضمن نطاقي"], ["mine", "تقييماتي"]], "", v => { f.mine = v === "mine"; f.page = 1; load(); }) : null,
      select("status", [["", "كل الحالات"], ...opts(REVIEW_ST)], "", { onchange: e => { f.status = e.target.value; f.page = 1; load(); } })),
    body), { actions: [manage ? btn("تقييم جديد", () => reviewEditor(null, load), { small: true, kind: "primary", ic: "plus" }) : null] });
}

async function reviewView(id, reload) {
  const r = await api.get("/hr/performance/" + id);
  const own = session.me.employee && session.me.employee.id === r.employee_id;
  const editable = r.status === "draft" && (r.reviewer_user_id === uid() || can("hr.performance.manage"));
  const m = modal({ title: `تقييم الأداء — ${r.employee_name}`, size: "wide", body: h("div", { class: "col gap-12" },
    h("div", { class: "grid g-2" }, dl([["الموظف", r.employee_name], ["الفترة", r.period_label], ["من / إلى", r.period_start ? `${date(r.period_start)} — ${r.period_end ? date(r.period_end) : ""}` : null],
      ["المقيِّم", r.reviewer_name]]),
    dl([["الحالة", tag(REVIEW_ST, r.status)], ["النتيجة الإجمالية", scoreBar(r.overall_score)], ["التقدير", r.rating], ["تاريخ الاطلاع", r.acknowledged_at ? dt(r.acknowledged_at) : null]])),
    table({ rows: r.criteria || [], columns: [{ label: "المعيار", render: c => c.label }, { label: "الوزن", render: c => num(c.weight) },
      { label: "الدرجة (من 100)", render: c => (c.score != null ? num(c.score) : null) }, { label: "ملاحظة", render: c => c.comment }] }),
    r.strengths ? h("div", null, h("div", { class: "section-title" }, "نقاط القوة"), h("div", { class: "note" }, lines(r.strengths))) : null,
    r.improvements ? h("div", null, h("div", { class: "section-title" }, "مجالات التحسين"), h("div", { class: "note" }, lines(r.improvements))) : null),
  footer: [btn("إغلاق", () => m.close()),
    editable ? btn("تعديل", () => { m.close(); reviewEditor(r, reload); }, { ic: "edit" }) : null,
    editable ? btn("تقديم للموظف", async () => {
      if (!(await confirmDialog("بعد التقديم لا يمكن تعديل التقييم، ويُبلَّغ الموظف للاطلاع عليه.", { title: "تقديم التقييم", ok: "تقديم" }))) return;
      await api.post(`/hr/performance/${r.id}/submit`); m.close(); toast("قُدّم التقييم", "ok"); reload();
    }, { kind: "primary", ic: "send" }) : null,
    own && r.status === "submitted" ? btn("تأكيد الاطلاع", async () => {
      await api.post(`/hr/performance/${r.id}/acknowledge`); m.close(); toast("تم تأكيد الاطلاع", "ok"); reload();
    }, { kind: "ok", ic: "check" }) : null].filter(Boolean) });
}

function reviewEditor(r, reload) {
  const v = r || {};
  const who = r ? null : empPicker("employee_id", { status: "active" });
  const rows = (v.criteria || []).map(c => ({ ...c, score: c.score ?? "", comment: c.comment || "" }));
  const newKey = () => { let i = rows.length + 1; while (rows.some(c => c.key === "c" + i)) i++; return "c" + i; };
  if (!rows.length) rows.push({ key: newKey(), label: "", weight: "", score: "", comment: "" });
  const list = h("div", { class: "crit" });
  const total = h("div", { class: "row wrap small mt-8" });
  const recalc = () => {
    const scored = rows.filter(c => c.score !== "" && +c.weight > 0);
    const tw = scored.reduce((s, c) => s + +c.weight, 0);
    const score = tw ? Math.round((scored.reduce((s, c) => s + +c.weight * +c.score, 0) / tw) * 100) / 100 : null;
    replace(total, h("span", null, "مجموع الأوزان: ", h("b", null, num(rows.reduce((s, c) => s + (+c.weight || 0), 0)))), h("span", { class: "grow" }), h("span", null, "النتيجة الإجمالية:"), scoreBar(score));
  };
  const inp = (c, k, attrs, recalcOn) => {
    const el = h("input", { class: "input", value: c[k] === "" || c[k] == null ? "" : String(c[k]), ...attrs });
    el.addEventListener("input", () => { c[k] = el.value; if (recalcOn) recalc(); });
    return el;
  };
  const draw = () => {
    replace(list, h("div", { class: "crit-row head tiny muted" }, h("span", null, "المعيار"), h("span", null, "الوزن"), h("span", null, "الدرجة (0–100)"), h("span", null, "ملاحظة"), h("span")),
      rows.map((c, i) => h("div", { class: "crit-row" }, inp(c, "label", { placeholder: "اسم المعيار", "aria-label": "المعيار" }),
        inp(c, "weight", { type: "number", min: 0.1, max: 100, step: "any", "aria-label": "الوزن" }, true),
        inp(c, "score", { type: "number", min: 0, max: 100, step: "any", "aria-label": "الدرجة" }, true),
        inp(c, "comment", { placeholder: "اختياري", "aria-label": "ملاحظة" }),
        h("button", { type: "button", class: "icon-btn", title: "حذف المعيار", disabled: rows.length < 2, onclick: () => { rows.splice(i, 1); draw(); } }, icon("x")))));
    recalc();
  };
  draw();
  const form = h("form", { class: "form-grid" },
    who ? field("الموظف", who, { required: true, span2: true }) : null,
    field("الفترة", input("period_label", { value: v.period_label || "" }), { required: true }),
    field("التقدير العام", input("rating", { value: v.rating || "", maxlength: 32 }), { hint: "اختياري" }),
    field("بداية الفترة", input("period_start", { type: "date", value: v.period_start || "" })),
    field("نهاية الفترة", input("period_end", { type: "date", value: v.period_end || "" })),
    field("نقاط القوة", textarea("strengths", { rows: 2, value: v.strengths || "" }), { span2: true }),
    field("مجالات التحسين", textarea("improvements", { rows: 2, value: v.improvements || "" }), { span2: true }));
  const m = modal({ title: r ? "تعديل تقييم الأداء" : "تقييم أداء جديد", size: "wide", body: h("div", { class: "col" }, form,
    h("div", { class: "section-title" }, "معايير التقييم الموزونة"), list,
    h("div", null, btn("إضافة معيار", () => { rows.push({ key: newKey(), label: "", weight: "", score: "", comment: "" }); draw(); }, { small: true, ic: "plus" })), total,
    h("div", { class: "tiny muted" }, "النتيجة = مجموع (الوزن × الدرجة) ÷ مجموع أوزان المعايير المقيَّمة، ويحتسبها الخادم نهائيًا. يُحفظ التقييم كمسودة حتى تقديمه للموظف.")),
  footer: [btn("إلغاء", () => m.close()), btn("حفظ كمسودة", async () => {
    const x = formValues(form);
    const crit = rows.filter(c => c.label.trim() || c.weight !== "").map(c => ({ key: c.key, label: c.label.trim(), weight: +c.weight,
      score: c.score === "" ? null : +c.score, comment: (c.comment || "").trim() || null }));
    if (!r && !x.employee_id) { toast("اختر الموظف", "bad"); return; }
    if (x.period_label.length < 2) { toast("أدخل الفترة", "bad"); return; }
    if (!crit.length || crit.some(c => !c.label || !(c.weight > 0 && c.weight <= 100) || (c.score !== null && (c.score < 0 || c.score > 100)))) {
      toast("لكل معيار اسم ووزن بين 0 و100، والدرجة بين 0 و100", "bad"); return;
    }
    const data = { period_label: x.period_label, period_start: x.period_start || null, period_end: x.period_end || null, criteria: crit,
      rating: x.rating || null, strengths: x.strengths || null, improvements: x.improvements || null };
    if (r) await api.put("/hr/performance/" + r.id, data); else await api.post("/hr/performance", { ...data, employee_id: x.employee_id });
    m.close(); toast("حُفظ التقييم كمسودة", "ok"); reload();
  }, { kind: "primary" })] });
}

// ------------------------------------------------------------------ reports
function reportsTab(units) {
  const y = new Date().getFullYear();
  const f = { year: String(y), unit_id: "" };
  const body = h("div");
  const load = () => section(body, async () => {
    const r = await api.get("/hr/reports/summary", f);
    const bars = (items, lab, val) => barList(items.map(x => ({ label: lab(x), value: val(x) })));
    return h("div", { class: "col gap-12" },
      h("div", { class: "grid g-4" }, kpi({ ic: "users", label: "إجمالي الموظفين", value: r.employees.total }), kpi({ ic: "check", label: "على رأس العمل", value: r.employees.active, tone: "info" }),
        kpi({ ic: "calendar", label: `طلبات الإجازة ${r.year}`, value: r.leave.requests, tone: "violet" }), kpi({ ic: "clock", label: `أيام الإجازة المستخدمة ${r.year}`, value: r.leave.used_days_total, tone: "warn" })),
      h("div", { class: "grid g-3" },
        card("الموظفون النشطون حسب الوحدة", bars(r.employees.by_unit, x => x.unit_name || "غير محدد", x => x.count)),
        card("الموظفون حسب الحالة الوظيفية", bars(r.employees.by_status, x => (EMP_STATUS[x.key] || [x.key])[0], x => x.count)),
        card("النشطون حسب نوع التعاقد", bars(r.employees.by_contract_type, x => x.key, x => x.count))),
      h("div", { class: "grid g-3" },
        card("طلبات الإجازة حسب الحالة", bars(r.leave.by_status, x => (LEAVE_ST[x.key] || [x.key])[0], x => x.count)),
        card("أيام الإجازات المعتمدة حسب النوع", bars(r.leave.approved_days_by_type, x => x.type, x => x.days)),
        card(`الحضور — ${r.attendance.month}`, h("div", null, h("div", { class: "small muted mb-8" }, `أيام العمل في الشهر: ${num(r.attendance.working_days)}`),
          bars(Object.entries(r.attendance.by_status), ([k]) => (ATT[k] || [k])[0], ([, n]) => n)))),
      h("div", { class: "tiny muted" }, `أُعدّ في ${dt(r.generated_at)} — يشمل الموظفين ضمن نطاق صلاحياتك فقط.`));
  });
  load();
  return h("div", null, card(null, h("div", { class: "filters" },
    select("year", [y - 2, y - 1, y].map(v => [String(v), String(v)]), f.year, { onchange: e => { f.year = e.target.value; load(); } }),
    select("unit_id", [["", "كل الوحدات"], ...unitTreeOpts(units)], "", { onchange: e => { f.unit_id = e.target.value; load(); } }))), h("div", { class: "mt-12" }, body));
}

