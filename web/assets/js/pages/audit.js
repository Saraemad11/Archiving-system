// Audit & security: append-only, hash-chained audit log (search + integrity check) and security events.
import { api } from "../core/api.js";
import { setQuery } from "../core/router.js";
import { can } from "../core/session.js";
import { dt, num } from "../core/fmt.js";
import {
  h, replace, icon, pageHead, card, table, pager, badge, btn, input, select, confirmDialog, toast, section, empty, tabs, debounce,
} from "../core/ui.js";

const RESULT = { success: ["ناجح", "ok"], denied: ["مرفوض", "bad"], failure: ["فشل", "warn"] };
const EV_STATUS = { open: ["مفتوح", "bad"], acknowledged: ["تم الإقرار", "warn"], resolved: ["تمت المعالجة", "ok"] };
const SEV = { low: ["منخفضة", ""], medium: ["متوسطة", "warn"], high: ["مرتفعة", "bad"], critical: ["حرجة", "bad"] };
const EV_TYPE = { account_locked: "قفل حساب بعد محاولات فاشلة", login_rate_limited: "تجاوز حد محاولات الدخول", audit_chain_broken: "انكسار سلسلة سجل التدقيق", protected_role_change: "تغيير على دور محمي" };
const tag = (map, k) => h("span", { class: ["badge", (map[k] || [])[1]] }, h("span", { class: "d" }), (map[k] || [k])[0]);
const json = v => h("pre", { class: "json-box" }, JSON.stringify(v, null, 2));

export default async function audit(_, query) {
  const tabsAvail = [can("audit.view") && { key: "log", label: "سجل التدقيق" }, can("security.events") && { key: "events", label: "الأحداث الأمنية" }].filter(Boolean);
  if (!tabsAvail.length) return h("div", null, pageHead({ title: "سجل التدقيق والأمان" }), empty("لا تملك صلاحية عرض سجل التدقيق", "", "lock"));
  let active = tabsAvail.some(t => t.key === query.tab) ? query.tab : tabsAvail[0].key;
  const body = h("div");
  const verifyBox = h("div");
  const show = k => { active = k; setQuery({ tab: k }); section(body, () => (k === "log" ? logTab(query) : eventsTab())); };
  show(active);
  return h("div", null,
    pageHead({ title: "سجل التدقيق والأمان", sub: "سجل غير قابل للتعديل لكل العمليات الحساسة في المنظومة", actions: [
      can("audit.verify") ? btn("التحقق من سلامة السجل", () => verify(verifyBox), { kind: "primary", ic: "shield" }) : null] }),
    h("div", { class: "note lock mb-12" }, h("div", { class: "row top" }, icon("lock"), h("div", null,
      h("b", null, "سجل إلحاقي ومتسلسل: "), "تمنع قاعدة البيانات تعديل أي قيد أو حذفه، وكل قيد يحمل بصمة (HMAC-SHA256) محسوبة من محتواه ومن بصمة القيد السابق، فيُكتشف أي تلاعب عند التحقق من السلسلة. ",
      "الاطلاع على السجل نفسه يُسجَّل أيضًا. ",
      h("span", { class: "muted" }, "هذا السجل مختلف عن «سجل النشاط» في صفحة الطلب أو المستند، الذي يعرض تسلسل العمل للمشاركين فيه.")))),
    verifyBox,
    h("div", { class: "card" }, h("div", { class: "card-b" }, tabs(tabsAvail, active, show), body)));
}

async function verify(box) {
  const r = await api.get("/audit/verify");
  replace(box, h("div", { class: ["note mb-12", r.valid ? "info" : "warn"] }, h("div", { class: "row top" },
    h("span", { class: ["badge", r.valid ? "ok" : "bad"] }, icon(r.valid ? "check" : "alert"), r.valid ? "السلسلة سليمة" : "السلسلة مكسورة"),
    h("div", { class: "grow small" },
      r.valid ? `تم التحقق من ${num(r.checked)} قيد دون أي اختلاف.` : `توقف التحقق عند القيد رقم ${num(r.broken_at_seq)} بعد فحص ${num(r.checked)} قيد — سُجّل حدث أمني حرج.`,
      r.head ? h("div", { class: "tiny muted" }, "بصمة آخر قيد: ", h("span", { class: "mono" }, r.head)) : null,
      r.broken_id ? h("div", { class: "tiny" }, "معرّف القيد: ", h("span", { class: "mono" }, r.broken_id)) : null,
      h("div", { class: "tiny muted" }, `وقت التحقق: ${dt(r.verified_at)}`)),
    h("button", { type: "button", class: "icon-btn", title: "إغلاق", onclick: () => replace(box) }, icon("x")))));
  toast(r.valid ? "سجل التدقيق سليم" : "تم اكتشاف خلل في سلسلة سجل التدقيق", r.valid ? "ok" : "bad");
}

// ------------------------------------------------------------ audit log
async function logTab(query) {
  const acts = await api.get("/audit/actions").catch(() => ({ items: [] }));
  const prefixes = [...new Set(acts.items.map(a => a.action.split(".")[0]).filter(p => acts.items.some(a => a.action.startsWith(p + "."))))];
  const state = { actor: query.actor || "", action: query.action || "", result: "", target_type: query.target_type || "", target_id: query.target_id || "", ip: "", date_from: "", date_to: "", page: 1 };
  const out = h("div");
  const open = new Set();
  const load = () => section(out, async () => {
    const r = await api.get("/audit/logs", { ...state, size: 30 });
    const tb = table({ rows: r.items, emptyText: "لا توجد قيود مطابقة", rowClass: e => "ar-" + e.seq, onRow: e => toggle(e), columns: [
      { label: "#", render: e => h("span", { class: "mono tiny" }, e.seq) },
      { label: "الوقت", render: e => h("span", { class: "small nowrap" }, dt(e.created_at)) },
      { label: "المنفذ", render: e => h("span", { class: "small" }, e.actor_name || e.actor_label || "النظام") },
      { label: "الإجراء", render: e => h("span", { class: "mono" }, e.action) },
      { label: "الهدف", render: e => (e.target_type ? h("span", { class: "tiny mono" }, `${e.target_type}${e.target_id ? ":" + e.target_id : ""}`) : null) },
      { label: "النتيجة", render: e => tag(RESULT, e.result) },
      { label: "IP", render: e => h("span", { class: "mono tiny" }, e.ip || "—") },
      { label: "", render: e => h("button", { type: "button", class: "icon-btn", title: "التفاصيل", onclick: () => toggle(e) }, icon("chevd")) },
    ] });
    function toggle(e) {
      const tr = tb.querySelector("tr.ar-" + e.seq);
      if (!tr) return;
      if (open.has(e.seq)) { open.delete(e.seq); tr.nextElementSibling && tr.nextElementSibling.classList.contains("audit-detail") && tr.nextElementSibling.remove(); return; }
      open.add(e.seq);
      tr.after(h("tr", { class: "audit-detail" }, h("td", { colSpan: 8 }, detail(e))));
    }
    open.clear();
    return h("div", null, tb, pager(r, p => { state.page = p; load(); }));
  });
  const txt = (name, ph, attrs = {}) => {
    const el = input(name, { placeholder: ph, value: state[name], ...attrs });
    el.addEventListener("input", debounce(() => { state[name] = el.value.trim(); state.page = 1; load(); }, 450));
    return el;
  };
  const sel = (name, opts) => select(name, opts, state[name], { onchange: e => { state[name] = e.target.value; state.page = 1; load(); } });
  const date = name => input(name, { type: "date", onchange: e => { state[name] = e.target.value; state.page = 1; load(); } });
  load();
  return h("div", null,
    h("div", { class: "filters mb-12" },
      txt("actor", "المنفذ (اسم أو معرّف)"),
      sel("action", [["", "كل الإجراءات"], ...prefixes.map(p => [p + ".*", `${p}.* — كل إجراءات ${p}`]), ...acts.items.map(a => [a.action, `${a.action} (${num(a.count)})`])]),
      sel("result", [["", "كل النتائج"], ...Object.entries(RESULT).map(([k, v]) => [k, v[0]])]),
      txt("target_type", "نوع الهدف", { dir: "ltr" }), txt("target_id", "معرّف الهدف", { dir: "ltr" }), txt("ip", "عنوان IP", { dir: "ltr" }),
      h("span", { class: "small muted" }, "من"), date("date_from"), h("span", { class: "small muted" }, "إلى"), date("date_to")),
    out);
}

function detail(e) {
  const meta = [["السبب", e.reason], ["الجلسة", e.session_id && h("span", { class: "mono" }, e.session_id)], ["المتصفح", e.user_agent && h("span", { class: "tiny ltr" }, e.user_agent)],
    ["معرّف المنفذ", e.actor_user_id && h("span", { class: "mono" }, e.actor_user_id)], ["البصمة", h("span", { class: "mono tiny" }, e.hash)], ["البصمة السابقة", h("span", { class: "mono tiny" }, e.prev_hash)]];
  return h("div", { class: "audit-box" },
    h("dl", { class: "dl" }, meta.filter(([, v]) => v).map(([k, v]) => [h("dt", null, k), h("dd", null, v)])),
    h("div", { class: "grid g-2 mt-8" },
      h("div", null, h("div", { class: "section-title" }, "القيم السابقة"), e.old_values ? json(e.old_values) : h("div", { class: "faint small" }, "—")),
      h("div", null, h("div", { class: "section-title" }, "القيم الجديدة"), e.new_values ? json(e.new_values) : h("div", { class: "faint small" }, "—"))));
}

// ------------------------------------------------------- security events
async function eventsTab() {
  const state = { status: "open", severity: "", page: 1 };
  const out = h("div");
  const seg = h("div", { class: "segmented" });
  const load = () => section(out, async () => {
    const r = await api.get("/security/events", { ...state, size: 25 });
    replace(seg, [["open", "مفتوحة"], ["acknowledged", "تم الإقرار"], ["resolved", "تمت المعالجة"], ["", "الكل"]].map(([k, l]) =>
      h("button", { type: "button", class: state.status === k ? "on" : "", onclick: () => { state.status = k; state.page = 1; load(); } }, l, k && r.counts ? ` (${num(r.counts[k] || 0)})` : "")));
    const act = async (e, kind) => {
      const note = await confirmDialog(kind === "acknowledge" ? "الإقرار بالاطلاع على هذا الحدث والبدء في متابعته." : "إغلاق هذا الحدث بعد معالجته.",
        { title: kind === "acknowledge" ? "إقرار بحدث أمني" : "إغلاق حدث أمني", ok: kind === "acknowledge" ? "إقرار" : "إغلاق", reason: true, reasonRequired: false, reasonLabel: "ملاحظة (اختيارية)" });
      if (note === false) return;
      await api.post(`/security/events/${e.id}/${kind}`, { note: typeof note === "string" && note ? note : null });
      toast("تم التحديث", "ok"); load();
    };
    return h("div", null, table({ rows: r.items, emptyText: "لا توجد أحداث أمنية", columns: [
      { label: "الوقت", render: e => h("span", { class: "small nowrap" }, dt(e.created_at)) },
      { label: "الحدث", render: e => h("div", null, h("div", { class: "small bold" }, EV_TYPE[e.event_type] || e.event_type), h("div", { class: "tiny mono muted" }, e.event_type)) },
      { label: "الخطورة", render: e => tag(SEV, e.severity) },
      { label: "المستخدم", render: e => e.user_name },
      { label: "IP", render: e => h("span", { class: "mono tiny" }, e.ip || "—") },
      { label: "التفاصيل", render: e => (e.details && Object.keys(e.details).length ? h("span", { class: "tiny mono", title: JSON.stringify(e.details) }, Object.entries(e.details).map(([k, v]) => `${k}=${typeof v === "object" ? JSON.stringify(v) : v}`).join(" · ")) : null) },
      { label: "الحالة", render: e => h("div", null, tag(EV_STATUS, e.status), e.resolved_by_name ? h("div", { class: "tiny muted" }, `${e.resolved_by_name} — ${dt(e.resolved_at)}`) : null) },
      { label: "", render: e => h("div", { class: "row" },
        e.status === "open" ? btn("إقرار", () => act(e, "acknowledge"), { small: true }) : null,
        e.status !== "resolved" ? btn("إغلاق", () => act(e, "resolve"), { small: true, kind: "primary" }) : null) },
    ] }), pager(r, p => { state.page = p; load(); }));
  });
  const sev = select("severity", [["", "كل درجات الخطورة"], ...Object.entries(SEV).map(([k, v]) => [k, v[0]])], "", { onchange: e => { state.severity = e.target.value; state.page = 1; load(); } });
  load();
  return h("div", null, h("div", { class: "filters mb-12" }, seg, sev), out);
}
