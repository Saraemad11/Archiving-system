// Reports & analytics center: permitted reports, shared filters, charts, tables, export, print and scheduled reports.
import { api } from "../core/api.js";
import { go, setQuery } from "../core/router.js";
import { can, session } from "../core/session.js";
import * as lk from "../core/lookups.js";
import { dt, num, L } from "../core/fmt.js";
import {
  h, replace, icon, pageHead, card, table, badge, btn, field, input, select, checkbox, modal, confirmDialog, toast, section, empty,
  kpi, barList, columnChart, tabs,
} from "../core/ui.js";

const REP_IC = { letters: "mail", archive: "archive", workflow: "flow", tasks: "tasks", security: "shield" };
const FREQ = { daily: "يومي", weekly: "أسبوعي", monthly: "شهري" };
const FREQ_SPAN = { daily: "آخر يوم", weekly: "آخر 7 أيام", monthly: "آخر 30 يومًا" };
const KPI_IC = {
  documents_total: "file", letters_incoming: "inbox", letters_outgoing: "send", letters_internal: "msg", archived: "archive",
  pending_archive: "clock", missing_metadata: "alert", incomplete_for_archive: "alert", confidential_plus: "lock", completeness_checked: "check",
  total: "req", drafts: "edit", completed: "check", pending: "clock", rejected: "x", cancelled: "x", overdue: "alert",
  avg_completion_hours: "clock", rework_rate: "refresh", requests_with_rework: "refresh", requests_in_workflow: "flow", active_stages: "flow",
  overdue_stages: "alert", blocked: "lock", returned: "reply", on_time_rate: "check", failed_logins: "alert", access_denied: "lock",
  denied_total: "x", confidential_views: "eye", confidential_downloads: "download", confidential_prints: "printer",
  role_permission_changes: "shield", active_temporary_grants: "key", open_security_events: "bell",
};
const KPI_TONE = {
  overdue: "bad", overdue_stages: "bad", blocked: "bad", failed_logins: "bad", access_denied: "bad", denied_total: "bad", open_security_events: "bad",
  missing_metadata: "warn", incomplete_for_archive: "warn", returned: "warn", rework_rate: "warn", requests_with_rework: "warn", pending_archive: "warn",
  confidential_plus: "violet", confidential_views: "violet", confidential_downloads: "violet", confidential_prints: "violet", active_temporary_grants: "info",
};
const PCT = new Set(["rework_rate", "on_time_rate"]);

// Period shortcuts (weeks start on Saturday, as in the rest of the system); dates are local (Cairo) calendar days.
const ymd = d => `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`;
const PERIODS = [["week", "هذا الأسبوع"], ["last_week", "الأسبوع الماضي"], ["month", "هذا الشهر"], ["last_month", "الشهر الماضي"],
  ["year", "هذه السنة"], ["all", "كل الفترات"]];
function periodRange(k) {
  const t = new Date(); t.setHours(0, 0, 0, 0);
  const sat = new Date(t); sat.setDate(t.getDate() - ((t.getDay() + 1) % 7));
  if (k === "week") return [ymd(sat), ymd(t)];
  if (k === "last_week") { const a = new Date(sat); a.setDate(sat.getDate() - 7); const b = new Date(sat); b.setDate(sat.getDate() - 1); return [ymd(a), ymd(b)]; }
  if (k === "month") return [ymd(new Date(t.getFullYear(), t.getMonth(), 1)), ymd(t)];
  if (k === "last_month") return [ymd(new Date(t.getFullYear(), t.getMonth() - 1, 1)), ymd(new Date(t.getFullYear(), t.getMonth(), 0))];
  if (k === "year") return [ymd(new Date(t.getFullYear(), 0, 1)), ymd(t)];
  return ["", ""];
}
const periodOf = (f, to) => (PERIODS.find(([k]) => { const [a, b] = periodRange(k); return a === f && b === to; }) || ["custom"])[0];
const SEV = { low: ["منخفضة", ""], medium: ["متوسطة", "warn"], high: ["مرتفعة", "bad"], critical: ["حرجة", "bad"] };

const monthLbl = k => {
  const [y, m] = String(k).split("-");
  if (!m) return k;
  return new Intl.DateTimeFormat(document.documentElement.lang === "en" ? "en-GB" : "ar-EG-u-nu-latn", { month: "short", timeZone: "UTC" }).format(new Date(Date.UTC(+y, +m - 1, 1))) + " " + y.slice(2);
};
const hrs = v => (v === null || v === undefined ? null : h("span", { class: "ltr" }, num(v)));
const bars = (rows, label = "name", value = "count", color) => barList((rows || []).map(r => ({ label: r[label] || "—", value: r[value] || 0, color: color ? color(r) : undefined })));
const tbl = (rows, cols, emptyText) => table({ rows: rows || [], emptyText: emptyText || "لا توجد بيانات", columns: cols.map(([label, render]) => ({ label, render })) });
const panel = (title, body, opts) => card(title, body, { cls: "rep-panel", ...opts });

// Download a file response (XLSX / CSV) via a temporary object URL.
export async function downloadRaw(path, query, fallback) {
  const r = await api.raw(path, query);
  const m = (r.headers.get("Content-Disposition") || "").match(/filename="?([^";]+)"?/);
  const url = URL.createObjectURL(await r.blob());
  const a = h("a", { href: url, download: m ? m[1] : fallback, class: "hidden" });
  document.body.appendChild(a); a.click(); a.remove();
  setTimeout(() => URL.revokeObjectURL(url), 2000);
}

export default async function reports(params = {}, query = {}) {
  const cat = await api.get("/reports");
  if (!cat.items.length) return h("div", null, pageHead({ title: "التقارير والتحليلات" }), empty("لا توجد تقارير متاحة لصلاحياتك", "", "chart"));
  const [units, docTypes, reqTypes] = await Promise.all([lk.units(), lk.docTypes(), lk.requestTypes().catch(() => [])]);
  const keys = cat.items.map(i => i.key);
  const want = params.key || query.key;
  const state = { key: keys.includes(want) ? want : keys[0], date_from: query.date_from || "", date_to: query.date_to || "", department_id: query.department_id || "", type: query.type || "" };
  if (!query.date_from && !query.date_to) [state.date_from, state.date_to] = periodRange("month");  // opens on this month
  const LETTER_TYPES = [["incoming", "الوارد فقط"], ["outgoing", "الصادر فقط"], ["internal", "الداخلي فقط"]];
  const typeOpts = key => (key === "letters" ? LETTER_TYPES : key === "archive" ? docTypes.map(t => [t.id, t.name_ar]) : key === "security" ? null : reqTypes.map(t => [t.id, t.name_ar]));
  const unitName = id => (units.find(u => u.id === id) || {}).name;
  const typeName = (key, id) => ((typeOpts(key) || []).find(([v]) => v === id) || [])[1] || id;

  const body = h("div");
  const printHead = h("div", { class: "print-only rep-print-head" });
  let current = null;
  const load = () => section(body, async () => {
    setQuery(state);
    const q = { date_from: state.date_from, date_to: state.date_to, department_id: state.department_id, type: typeOpts(state.key) ? state.type : "" };
    const rep = await api.get("/reports/" + state.key, q);
    current = rep;
    const f = [state.date_from && `من ${state.date_from}`, state.date_to && `إلى ${state.date_to}`, state.department_id && `الإدارة: ${unitName(state.department_id) || "—"}`, q.type && `النوع: ${typeName(state.key, q.type)}`].filter(Boolean).join(" · ") || "بدون مرشحات (كل الفترات)";
    const pk = periodOf(state.date_from, state.date_to);
    replace(printHead, h("div", { class: "bold" }, (session.me.settings || {}).org_name || ""), h("h2", null, rep.title + (pk !== "custom" && pk !== "all" ? " — " + PERIODS.find(([k]) => k === pk)[1] : "")),
      h("div", { class: "small" }, `أُنشئ في ${dt(rep.generated_at)} — ${f}`));
    return renderReport(rep, f);
  });

  // filters
  const seg = h("div", { class: "segmented period-seg" });
  const drawSeg = () => { const cur = periodOf(state.date_from, state.date_to);
    replace(seg, ...[...PERIODS, ["custom", "فترة محددة"]].map(([k, l]) => h("button", { type: "button", class: k === cur ? "on" : "",
      onclick: () => { if (k === "custom") { df.focus(); return; } [state.date_from, state.date_to] = periodRange(k); df.value = state.date_from; dto.value = state.date_to; drawSeg(); load(); } }, l))); };
  const df = input("date_from", { type: "date", value: state.date_from, onchange: e => { state.date_from = e.target.value; drawSeg(); load(); } });
  const dto = input("date_to", { type: "date", value: state.date_to, onchange: e => { state.date_to = e.target.value; drawSeg(); load(); } });
  drawSeg();
  const dep = select("department_id", [["", "كل الإدارات (ضمن نطاقك)"], ...units.map(u => [u.id, u.name])], state.department_id, { onchange: e => { state.department_id = e.target.value; load(); } });
  const typeSel = h("select", { class: "input", name: "type", onchange: e => { state.type = e.target.value; load(); } });
  const drawType = () => {
    const opts = typeOpts(state.key);
    typeSel.classList.toggle("hidden", !opts);
    replace(typeSel, [["", state.key === "letters" ? "الوارد والصادر والداخلي" : state.key === "archive" ? "كل أنواع المستندات" : "كل أنواع الطلبات"], ...(opts || [])].map(([v, l]) => h("option", { value: v, selected: v === state.type }, l)));
    if (opts && !opts.some(([v]) => v === state.type)) state.type = "";
  };
  drawType();
  const reset = btn("مسح المرشحات", () => { Object.assign(state, { date_from: "", date_to: "", department_id: "", type: "" }); df.value = ""; dto.value = ""; dep.value = ""; drawType(); drawSeg(); load(); }, { small: true, kind: "ghost", ic: "x" });
  const tabBar = tabs(cat.items.map(i => ({ key: i.key, label: i.title })), state.key, k => { state.key = k; state.type = ""; drawType(); load(); });
  load();

  const canExp = () => !!(cat.items.find(i => i.key === state.key) || {}).can_export;
  const exportBtn = fmt => btn(fmt === "xlsx" ? "Excel" : fmt.toUpperCase(), () => downloadRaw(`/reports/${state.key}/export`, { format: fmt, date_from: state.date_from, date_to: state.date_to, department_id: state.department_id, type: typeOpts(state.key) ? state.type : "" }, `report-${state.key}.${fmt}`), { ic: "download" });
  const expXlsx = exportBtn("xlsx"), expCsv = exportBtn("csv");
  const drawExp = () => [expXlsx, expCsv].forEach(b => b.classList.toggle("hidden", !canExp()));
  drawExp();
  tabBar.addEventListener("click", drawExp);
  const desc = h("div", { class: "small muted" });
  const drawDesc = () => replace(desc, (cat.items.find(i => i.key === state.key) || {}).description || "");
  drawDesc();
  tabBar.addEventListener("click", drawDesc);

  return h("div", { class: "rep-root" },
    h("div", { class: "no-print" }, pageHead({ title: "التقارير والتحليلات", sub: "كل تقرير يعرض فقط البيانات الواقعة ضمن صلاحياتك ونطاق إدارتك", actions: [
      expXlsx, expCsv,
      btn("طباعة / PDF", () => { if (!current) return; window.print(); }, { ic: "printer" })] }),
    card(null, h("div", { class: "col" }, tabBar, desc, h("div", { class: "row wrap gap-6" }, h("span", { class: "small bold" }, "الفترة:"), seg),
      h("div", { class: "filters" }, h("span", { class: "small muted" }, "من"), df, h("span", { class: "small muted" }, "إلى"), dto, dep, typeSel, reset)))),
    printHead,
    h("div", { class: "mt-12" }, body),
    can("reports.generate") && cat.can_schedule ? h("div", { class: "no-print mt-16" }, schedulesCard(cat, units, typeOpts, unitName, typeName)) : null);
}

// ---------------------------------------------------------------- render
function renderReport(rep, filtersText) {
  const s = rep.series || {};
  const T = k => (rep.series_titles || {})[k] || k;
  const kpis = Object.entries(rep.summary || {}).map(([k, v]) => kpi({
    ic: KPI_IC[k] || "chart", label: (rep.summary_labels || {})[k] || k,
    value: v === null || v === undefined ? "—" : PCT.has(k) ? `${num(v)}%` : v, tone: KPI_TONE[k] && v ? KPI_TONE[k] : "",
  }));
  const head = h("div", { class: "row wrap between mb-12 no-print" },
    h("div", { class: "small muted" }, `أُنشئ ${dt(rep.generated_at)} — ${filtersText}`),
    h("span", { class: ["badge", rep.scope === "global" ? "brand" : "info"] }, icon(REP_IC[rep.key] || "chart"), rep.scope === "global" ? "نطاق المؤسسة كاملة" : "نطاق إداراتك فقط"));
  const sections = ({ letters: lettersView, archive: archiveView, workflow: workflowView, tasks: tasksView, security: securityView }[rep.key] || genericView)(s, T, rep);
  return h("div", null, head, h("div", { class: "rep-kpis" }, kpis), sections);
}

function lettersView(s, T) {
  const reg = (key, cols) => (s[key] && s[key].length ? panel(`${T(key)} (${num(s[key].length)})`, table({ rows: s[key], onRow: x => go("/letters/" + x.id),
    columns: cols.map(([label, render]) => ({ label, render })) }), { flush: true }) : null);
  const num_ = x => h("span", { class: "mono bold", dir: "auto" }, x.letter_number);
  const date_ = x => h("span", { class: "small nowrap" }, x.date);
  return h("div", null,
    h("div", { class: "grid g-2 mt-12" },
      panel(T("per_period"), columnChart((s.per_period || []).map(p => ({ ...p, label: p.period.slice(5) })), { series: [
        { key: "incoming", label: "وارد", color: "var(--brand)" }, { key: "outgoing", label: "صادر", color: "var(--accent)" }, { key: "internal", label: "داخلي", color: "var(--violet)" }] })),
      panel(T("by_entity"), bars(s.by_entity))),
    h("div", { class: "col gap-12 mt-12" },
      reg("incoming_register", [["رقم الوارد", num_], ["التاريخ", date_], ["الموضوع", x => x.subject], ["الجهة المرسلة", x => x.entity],
        ["الموجّه إليهم / الإدارة", x => x.recipients || x.department || "—"], ["الحالة", x => x.status_ar], ["الأرشفة", x => x.archive_ar]]),
      reg("outgoing_register", [["رقم الصادر", num_], ["التاريخ", date_], ["الموضوع", x => x.subject], ["الجهة المخاطبة", x => x.entity],
        ["المُصدِر", x => x.issuer || "—"], ["الحالة", x => x.status_ar], ["الأرشفة", x => x.archive_ar]]),
      reg("internal_register", [["الرقم", num_], ["التاريخ", date_], ["الموضوع", x => x.subject], ["من", x => x.department || "—"], ["إلى", x => x.entity || "—"],
        ["الحالة", x => x.status_ar]]),
      !(s.incoming_register || []).length && !(s.outgoing_register || []).length && !(s.internal_register || []).length
        ? empty("لا توجد خطابات في هذه الفترة", "جرّب فترة أخرى من أزرار الفترة بالأعلى", "mail") : null));
}

function archiveView(s, T, rep) {
  const levelColor = r => r.color || undefined;
  return h("div", null,
    h("div", { class: "grid g-2 mt-12" },
      panel(T("letters_per_month"), columnChart((s.letters_per_month || []).map(m => ({ ...m, label: monthLbl(m.month) })), { series: [
        { key: "incoming", label: "وارد", color: "var(--brand)" }, { key: "outgoing", label: "صادر", color: "var(--accent)" }, { key: "internal", label: "داخلي", color: "var(--violet)" }] })),
      panel(T("by_confidentiality"), bars(s.by_confidentiality, "name", "count", levelColor))),
    h("div", { class: "grid g-3 mt-12" },
      panel(T("by_document_type"), bars((s.by_document_type || []).slice(0, 12))),
      panel(T("by_department"), bars((s.by_department || []).slice(0, 12))),
      panel(T("archive_status"), h("div", { class: "col gap-12" }, bars(s.archive_status, "label", "count", r => (r.status === "archived" ? "var(--ok)" : "var(--warn)")),
        (s.letters_archive_status || []).length ? h("div", null, h("div", { class: "section-title" }, T("letters_archive_status")), bars(s.letters_archive_status, "label")) : null))),
    h("div", { class: "grid g-2 mt-12" },
      panel(T("missing_metadata_sample"), tbl(s.missing_metadata_sample, [
        ["رقم المستند", r => h("a", { href: "#/documents/" + r.id, class: "mono" }, r.doc_code)], ["العنوان", r => r.title],
        ["البيانات الناقصة", r => h("span", { class: "small" }, (r.missing || []).join("، "))]], "لا توجد مستندات ببيانات ناقصة"),
      { flush: true, actions: [h("span", { class: "tiny muted" }, `فُحص ${num(rep.summary.completeness_checked)} مستند غير مؤرشف (حد أقصى 500)`)] }),
      panel(T("recent_activity"), tbl(s.recent_activity, [
        ["التاريخ", r => h("span", { class: "small nowrap" }, dt(r.at))], ["المستند", r => h("a", { href: "#/documents/" + r.document_id, class: "mono" }, r.doc_code)],
        ["الوصف", r => h("span", { class: "small" }, r.summary)], ["المنفذ", r => r.actor]]), { flush: true })));
}

function workflowView(s, T) {
  return h("div", null,
    h("div", { class: "grid g-2 mt-12" },
      panel(T("per_month"), columnChart((s.per_month || []).map(m => ({ ...m, label: monthLbl(m.month) })), { series: [
        { key: "created", label: "طلبات جديدة", color: "var(--brand)" }, { key: "closed", label: "طلبات مغلقة", color: "var(--accent)" }] })),
      panel(T("by_status"), bars(s.by_status, "label"))),
    h("div", { class: "grid g-2 mt-12" },
      panel(T("by_type"), bars((s.by_type || []).slice(0, 12))),
      panel(T("by_department"), tbl(s.by_department, [["الإدارة", r => r.name], ["الإجمالي", r => num(r.total)], ["مفتوحة", r => num(r.open)],
        ["منجزة", r => num(r.completed)], ["متأخرة", r => (r.overdue ? h("b", { class: "pri-urgent" }, num(r.overdue)) : "0")]]), { flush: true })),
    h("div", { class: "grid g-2 mt-12" },
      panel(T("stage_durations"), h("div", null, bars((s.stage_durations || []).slice(0, 8).filter(r => r.avg_hours).map(r => ({ ...r, avg_hours: Math.round(r.avg_hours) })), "stage", "avg_hours"),
        h("div", { class: "mt-12" }, tbl(s.stage_durations, [["المرحلة", r => r.stage], ["النوع", r => L.kind[r.kind] || r.kind], ["عدد المرات", r => num(r.count)], ["متوسط المدة (ساعة)", r => hrs(r.avg_hours)]])))),
      panel(T("bottlenecks"), h("div", null, bars(s.bottlenecks, "stage", "active", r => (r.overdue ? "var(--bad)" : "var(--accent)")),
        h("div", { class: "mt-12" }, tbl(s.bottlenecks, [["المرحلة", r => r.stage], ["النوع", r => L.kind[r.kind] || r.kind], ["نشطة", r => num(r.active)],
          ["متأخرة", r => (r.overdue ? h("b", { class: "pri-urgent" }, num(r.overdue)) : "0")], ["متوسط الانتظار (ساعة)", r => hrs(r.avg_waiting_hours)]], "لا توجد مراحل نشطة")),
        h("div", { class: "tiny muted mt-8" }, "اللون الأحمر: مرحلة بها عناصر تجاوزت موعدها")))));
}

function tasksView(s, T) {
  return h("div", null,
    h("div", { class: "grid g-2 mt-12" },
      panel(T("by_status"), bars(s.by_status, "label")),
      panel("عبء العمل (المهام المفتوحة لكل موظف)", bars((s.workload_per_assignee || []).slice(0, 12), "user", "open", r => (r.overdue ? "var(--bad)" : undefined)))),
    h("div", { class: "grid g-2 mt-12" },
      panel(T("workload_per_assignee"), tbl(s.workload_per_assignee, [["الموظف", r => r.user], ["مفتوحة", r => num(r.open)],
        ["متأخرة", r => (r.overdue ? h("b", { class: "pri-urgent" }, num(r.overdue)) : "0")], ["منجزة", r => num(r.completed)]]), { flush: true }),
      panel(T("per_department"), tbl(s.per_department, [["الإدارة", r => r.name], ["الإجمالي", r => num(r.total)], ["مفتوحة", r => num(r.open)],
        ["منجزة", r => num(r.completed)], ["متأخرة", r => (r.overdue ? h("b", { class: "pri-urgent" }, num(r.overdue)) : "0")]]), { flush: true })));
}

function securityView(s, T) {
  return h("div", null,
    h("div", { class: "grid g-2 mt-12" },
      panel(T("failed_logins_per_day"), columnChart((s.failed_logins_per_day || []).slice(-31).map(d => ({ label: String(d.day).slice(5), count: d.count })), { series: [{ key: "count", label: "محاولة", color: "var(--bad)" }] })),
      panel(T("confidential_document_actions"), bars(s.confidential_document_actions, "label", "count", () => "var(--violet)"))),
    h("div", { class: "grid g-3 mt-12" },
      panel(T("failed_logins_top_ips"), bars(s.failed_logins_top_ips, "ip")),
      panel(T("access_denied_by_target"), bars(s.access_denied_by_target, "target_type")),
      panel(T("security_events"), tbl(s.security_events, [["الحالة", r => badge(r.status === "acknowledged" ? "in_progress" : r.status, r.label)],
        ["الخطورة", r => h("span", { class: ["badge", (SEV[r.severity] || [])[1]] }, (SEV[r.severity] || [r.severity])[0])], ["العدد", r => num(r.count)]], "لا توجد أحداث"), { flush: true })),
    h("div", { class: "grid g-2 mt-12" },
      panel(T("top_confidential_documents"), tbl(s.top_confidential_documents, [["المستند", r => h("a", { href: "#/documents/" + r.id, class: "mono" }, r.doc_code)],
        ["درجة السرية", r => r.confidentiality], ["عدد العمليات", r => num(r.count)]]), { flush: true }),
      panel(T("role_changes"), tbl(s.role_changes, [["التاريخ", r => h("span", { class: "small nowrap" }, dt(r.at))], ["المنفذ", r => r.actor],
        ["الإجراء", r => h("span", { class: "mono" }, r.action)], ["الهدف", r => h("span", { class: "tiny mono" }, `${r.target_type || ""}:${r.target || ""}`)]]), { flush: true })),
    h("div", { class: "mt-12" }, panel(T("temporary_grants"), tbl(s.temporary_grants, [
      ["المستند", r => h("a", { href: "#/documents/" + r.document_id, class: "mono" }, r.doc_code)],
      ["الممنوح له", r => `${({ user: "مستخدم", org_unit: "إدارة", role: "دور" })[r.grantee_type] || r.grantee_type}: ${r.grantee}`],
      ["الصلاحيات", r => h("span", { class: "small" }, (r.actions || []).map(a => L.actions[a] || a).join("، "))],
      ["ينتهي في", r => h("span", { class: "small nowrap" }, dt(r.expires_at))], ["المصدر", r => (r.source === "access_request" ? "طلب وصول" : r.source)]], "لا توجد صلاحيات مؤقتة نشطة"), { flush: true })));
}

function genericView(s, T) {
  return h("div", null, Object.entries(s).map(([k, rows]) => {
    const cols = [...new Set((rows || []).flatMap(r => Object.keys(r)))].filter(c => c !== "id" && !c.endsWith("_id"));
    return h("div", { class: "mt-12" }, panel(T(k), tbl(rows, cols.map(c => [c, r => (typeof r[c] === "object" && r[c] !== null ? JSON.stringify(r[c]) : r[c])])), { flush: true }));
  }));
}

// ------------------------------------------------------------ schedules
function schedulesCard(cat, units, typeOpts, unitName, typeName) {
  const body = h("div");
  const load = () => section(body, async () => {
    const r = await api.get("/reports/schedules");
    return h("div", null,
      h("div", { class: "note info mb-12" }, h("div", { class: "row top" }, icon("bell"), h("div", null, r.note || "تُسلَّم التقارير المجدولة كإشعار داخل النظام.",
        h("div", { class: "tiny muted" }, "كل تشغيل يغطي الفترة الأخيرة حسب التكرار (يومي: آخر يوم، أسبوعي: آخر 7 أيام، شهري: آخر 30 يومًا) مع مرشحَي الإدارة والنوع فقط.")))),
      table({ rows: r.items, emptyText: "لا توجد تقارير مجدولة", rowClass: x => (x.is_active ? "" : "faint"), columns: [
        { label: "التقرير", render: x => h("b", null, x.title) },
        { label: "التكرار", render: x => `${FREQ[x.frequency] || x.frequency} — ${FREQ_SPAN[x.frequency] || ""}` },
        { label: "المرشحات", render: x => h("span", { class: "small" }, [x.filters.department_id && `الإدارة: ${unitName(x.filters.department_id) || "—"}`, x.filters.type && `النوع: ${typeName(x.report_key, x.filters.type)}`].filter(Boolean).join(" · ") || "بدون") },
        { label: "التسليم", render: () => h("span", { class: "badge info" }, icon("bell"), "إشعار داخلي") },
        { label: "الحالة", render: x => badge(x.is_active ? "active" : "inactive") },
        { label: "آخر تشغيل", render: x => h("span", { class: "small" }, x.last_run_at ? dt(x.last_run_at) : "لم يُشغَّل") },
        { label: "التشغيل التالي", render: x => h("span", { class: "small" }, x.is_active && x.next_run_at ? dt(x.next_run_at) : "—") },
        { label: "", render: x => h("div", { class: "row" },
          btn("تشغيل الآن", async () => {
            const res = await api.post(`/reports/schedules/${x.id}/run`);
            if (res.result.status === "notified") toast("تم إنشاء التقرير وإرسال إشعار داخلي برابط عرضه", "ok");
            else toast("أُوقفت الجدولة: " + (res.result.reason || ""), "bad");
            window.dispatchEvent(new Event("eims:refresh-badges")); load();
          }, { small: true, ic: "play" }),
          btn("تعديل", () => scheduleDialog(x), { small: true, kind: "ghost", ic: "edit" }),
          btn("حذف", async () => {
            if (!(await confirmDialog(`حذف جدولة «${x.title}»؟ لن تصلك إشعارات هذا التقرير بعد الآن.`, { title: "حذف تقرير مجدول", ok: "حذف", danger: true }))) return;
            await api.del(`/reports/schedules/${x.id}`); toast("تم الحذف", "ok"); load();
          }, { small: true, kind: "danger", ic: "trash" })) },
      ] }));
  });

  function scheduleDialog(x) {
    const repSel = select("report_key", cat.items.map(i => [i.key, i.title]), x ? x.report_key : cat.items[0].key, { disabled: !!x });
    const freq = select("frequency", Object.entries(FREQ), x ? x.frequency : "weekly");
    const dep = select("department_id", [["", "كل الإدارات (ضمن نطاقك)"], ...units.map(u => [u.id, u.name])], x ? x.filters.department_id || "" : "");
    const typeWrap = h("div");
    let typeSel = null;
    const drawType = () => {
      const opts = typeOpts(repSel.value);
      typeSel = opts ? select("type", [["", "كل الأنواع"], ...opts], x && x.report_key === repSel.value ? x.filters.type || "" : "") : null;
      replace(typeWrap, typeSel ? field(repSel.value === "archive" ? "نوع المستند" : "نوع الطلب", typeSel) : null);
    };
    repSel.addEventListener("change", drawType); drawType();
    const active = checkbox("is_active", "الجدولة مفعّلة", x ? x.is_active : true);
    const m = modal({ title: x ? "تعديل تقرير مجدول" : "جدولة تقرير", body: h("div", { class: "col" },
      h("div", { class: "form-grid" }, field("التقرير", repSel, { required: true }), field("التكرار", freq, { required: true }), field("الإدارة", dep), typeWrap),
      active, h("div", { class: "note" }, "يصلك التقرير كإشعار داخل النظام برابط لعرضه وتصديره؛ لا يُرسل بالبريد الإلكتروني.")),
    footer: [btn("إلغاء", () => m.close()), btn("حفظ", async () => {
      const filters = { department_id: dep.value || undefined, type: typeSel && typeSel.value ? typeSel.value : undefined };
      const payload = { frequency: freq.value, filters: JSON.parse(JSON.stringify(filters)), is_active: active.querySelector("input").checked };
      if (x) await api.put(`/reports/schedules/${x.id}`, payload);
      else await api.post("/reports/schedules", { report_key: repSel.value, ...payload });
      m.close(); toast("تم الحفظ", "ok"); load();
    }, { kind: "primary" })] });
  }

  load();
  return card("التقارير المجدولة", body, { actions: [btn("جدولة تقرير", () => scheduleDialog(null), { small: true, kind: "primary", ic: "plus" })] });
}
