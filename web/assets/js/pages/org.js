// Organisation: interactive structure (units tree / people chart / history), department page, person card,
// plus shared org helpers (labels, employee picker, unit options, step-up MFA) used by the HR / authority / admin pages.
import { api } from "../core/api.js";
import { orgChart, TYPE_TONE, TYPE_IC } from "./orgchart.js";
import { go, setQuery } from "../core/router.js";
import { can, session } from "../core/session.js";
import * as lk from "../core/lookups.js";
import { dt, date, num } from "../core/fmt.js";
import {
  h, replace, icon, pageHead, card, table, badge, btn, linkBtn, field, input, select, textarea, checkbox, formValues,
  modal, confirmDialog, toast, tabs, section, empty, dl, kpi, avatar, debounce,
} from "../core/ui.js";

// ------------------------------------------------------------------ labels
export const UNIT_TYPES = { general_assembly: "جمعية عامة", board: "مجلس", board_committee: "لجنة مجلس", executive_office: "مكتب تنفيذي",
  secretariat: "أمانة", sector: "قطاع", department: "إدارة", unit: "وحدة", section: "قسم", committee: "لجنة", other: "أخرى" };
export const REL_TYPES = { administrative_reporting: "تبعية إدارية", functional_reporting: "تبعية فنية", supervision: "إشراف", delegation: "تفويض", coordination: "تنسيق" };
// party A → party B: [how A relates to B, how B relates to A]
export const REL_PHRASE = { administrative_reporting: ["يتبع إداريًا", "يتبعه إداريًا"], functional_reporting: ["يتبع فنيًا", "يتبعه فنيًا"],
  supervision: ["تحت إشراف", "يشرف على"], delegation: ["مفوَّض من", "فوَّض إلى"], coordination: ["ينسق مع", "ينسق مع"] };
export const AUTH_TYPES = { approval: "اعتماد", execution: "تنفيذ", directive: "توجيه", supervision: "إشراف", review: "مراجعة", signature: "توقيع" };
export const AUTH_SOURCES = { bylaw: "النظام الأساسي / اللائحة", decision: "قرار", delegation: "تفويض", regulation: "لائحة تنظيمية" };
export const REL_SOURCES = { bylaw: "النظام الأساسي / اللائحة", decision: "قرار", delegation: "تفويض", structure: "الهيكل المعتمد", other: "أخرى" };
export const DEPT_REL = { coordination: "تنسيق", shared_responsibility: "مسؤولية مشتركة", service_provider: "تقديم خدمة", oversight: "رقابة / إشراف" };
export const COMM_MODE = { direct: "تواصل مباشر", via_hierarchy: "عبر التسلسل الإداري" };
export const EMP_STATUS = { active: ["على رأس العمل", "ok"], on_leave: ["في إجازة", "info"], suspended: ["موقوف", "bad"], resigned: ["مستقيل", ""],
  terminated: ["انتهت خدمته", ""], retired: ["متقاعد", ""] };
const UNIT_STATUS = [["approved", "معتمد"], ["pending_approval", "بانتظار الاعتماد"], ["draft", "مسودة"]];

export const empStatus = s => { const [l, t] = EMP_STATUS[s] || [s, ""]; return h("span", { class: ["badge", t] }, h("span", { class: "d" }), l); };
export const demoTag = x => (x && x.is_demo ? h("span", { class: "badge accent", title: "بيانات تجريبية للتشغيل فقط" }, "تجريبي") : null);
export const lines = text => (text ? h("div", { class: "pre" }, text) : null);

// Avatar with the employee photo when one exists (falls back to initials).
export function personAvatar(p, cls = "") {
  const a = avatar((p && (p.name || p.full_name_ar)) || "?", cls);
  if (p && p.id && p.has_photo) {
    const initials = a.textContent;
    const img = h("img", { src: `/api/v1/employees/${p.id}/photo`, alt: "" });
    img.addEventListener("error", () => { a.textContent = initials; });
    replace(a, img);
  }
  return a;
}

// Units as indented options in tree order. `exclude` drops a unit and its whole subtree (parent pickers).
export function unitTreeOpts(units, { exclude } = {}) {
  const ids = new Set(units.map(u => u.id));
  const kids = {};
  units.forEach(u => { (kids[ids.has(u.parent_id) ? u.parent_id : ""] ||= []).push(u); });
  const out = [];
  const walk = (pid, d) => (kids[pid] || []).forEach(u => {
    if (u.id === exclude) return;
    out.push([u.id, "   ".repeat(d) + (d ? "↲ " : "") + u.name]);
    walk(u.id, d + 1);
  });
  walk("", 0);
  return out;
}

// Searchable employee select (uses GET /employees, scoped by the server).
export function empPicker(name, { value = "", label = "", emptyLabel = "— اختر موظفًا —", status = "" } = {}) {
  const sel = select(name, [["", emptyLabel]], "");
  if (value) { sel.append(h("option", { value }, label || "الموظف الحالي")); sel.value = value; }
  const q = h("input", { class: "input", type: "search", placeholder: "ابحث بالاسم أو الرقم الوظيفي…", "aria-label": "بحث عن موظف" });
  let seq = 0;
  const load = async () => {
    const my = ++seq;
    try {
      const r = await api.get("/employees", { q: q.value.trim(), size: 50, status });
      if (my !== seq) return;
      const cur = sel.value, curLbl = sel.selectedOptions[0] ? sel.selectedOptions[0].textContent : "";
      replace(sel, h("option", { value: "" }, emptyLabel), r.items.map(e => h("option", { value: e.id },
        `${e.full_name_ar}${e.employee_no ? " — " + e.employee_no : ""}${e.unit_name ? " · " + e.unit_name : ""}`)));
      if (cur && !r.items.some(e => e.id === cur)) sel.append(h("option", { value: cur }, curLbl));
      sel.value = cur;
    } catch { /* directory not available to this user: keep the current value */ }
  };
  q.addEventListener("input", debounce(load, 250));
  load();
  const wrap = h("div", { class: "picker" }, q, sel);
  wrap.sel = sel;
  return wrap;
}

// Step-up MFA: retry `fn` once after the user re-verifies with their authenticator code.
export async function withStepUp(fn) {
  try { return await fn(); }
  catch (e) {
    if (!e || e.code !== "step_up_required") throw e;
    if (!(await stepUpDialog(e.message))) return undefined;
    return fn();
  }
}
function stepUpDialog(msg) {
  return new Promise(resolve => {
    const code = input("code", { inputmode: "numeric", autocomplete: "one-time-code", maxlength: 8, dir: "ltr", class: "input mono" });
    let done = false;
    const m = modal({ title: "تحقق إضافي مطلوب", size: "narrow",
      body: h("div", { class: "col" }, h("div", { class: "note warn" }, msg || "يتطلب هذا الإجراء إعادة التحقق برمز تطبيق المصادقة."), field("رمز التحقق", code, { required: true })),
      footer: [btn("إلغاء", () => m.close()), btn("تحقق ومتابعة", async () => {
        // direct fetch: a wrong code answers 401, which the shared client would treat as a lost session
        const res = await fetch("/api/v1/auth/mfa/verify", { method: "POST", credentials: "same-origin",
          headers: { "Content-Type": "application/json", Accept: "application/json", "X-CSRF-Token": session.me.csrf_token }, body: JSON.stringify({ code: code.value.trim() }) });
        if (!res.ok) { const b = await res.json().catch(() => null); code.value = ""; throw new Error((b && b.error && b.error.message) || "رمز التحقق غير صحيح"); }
        done = true; m.close(); resolve(true);
      }, { kind: "primary" })],
      onClose: () => { if (!done) resolve(false); } });
  });
}

// ------------------------------------------------------------------ chart
export async function chart(_, query) {
  const units = await lk.units().catch(() => []);
  const body = h("div");
  let current = ["people", "history"].includes(query.view) ? query.view : "units";
  const seg = h("div", { class: "segmented" }, [["units", "الوحدات التنظيمية"], ["people", "خريطة الأشخاص"], ["history", "الهيكل في تاريخ سابق"]]
    .map(([v, l]) => h("button", { type: "button", dataset: { v }, onclick: () => show(v) }, l)));
  function show(v) {
    current = v;
    setQuery({ view: v === "units" ? "" : v });
    seg.querySelectorAll("button").forEach(b => b.classList.toggle("on", b.dataset.v === v));
    replace(body, v === "people" ? peopleView(units) : v === "history" ? historyView() : unitsView());
  }
  show(current);
  return h("div", { class: "org-page" },
    pageHead({ title: "الهيكل التنظيمي", sub: "الوحدات التنظيمية وخطوط التبعية وحدود السلطة كما تُدخلها المؤسسة وتعتمدها", actions: [
      btn("طباعة / حفظ PDF", () => window.print(), { ic: "printer" }),
      can("org.manage") ? btn("إضافة وحدة", () => unitDialog(null), { kind: "primary", ic: "plus" }) : null] }),
    h("details", { class: "note warn mb-12 org-note" }, h("summary", null, icon("info"), " الوحدات بخط متقطع لم تُعتمد بعد، والموسومة «تجريبي» بيانات تشغيل تجريبية."),
      h("div", { class: "small mt-8" }, "الهيكل الداخلي يُدخَل ويُعتمد من المؤسسة نفسها؛ أي وحدة أو منصب غير معتمد لا يُعد جزءًا من الهيكل الرسمي، وأي تعديل يعيد العنصر إلى مسودة حتى إعادة اعتماده بمرجع قرار.")),
    h("div", { class: "print-only print-title" }, `الهيكل التنظيمي — طُبع في ${dt(new Date().toISOString())}`),
    h("div", { class: "row wrap mb-12 no-print" }, seg),
    body);
}

// Prune a tree to the nodes matching `hit` (plus their ancestors). Returns null when nothing matches.
function prune(n, hit, filtering) {
  const children = (n.children || []).map(c => prune(c, hit, filtering)).filter(Boolean);
  const ok = hit(n);
  return ok || children.length ? { ...n, children, _hit: filtering && ok } : null;
}
function toggleBtn(n, open, onToggle) {
  if (!n.children.length) return h("span", { class: "tg ghost", "aria-hidden": "true" });
  return h("button", { type: "button", class: "tg", "aria-expanded": String(open), title: open ? "طي" : "توسيع",
    onclick: e => { e.stopPropagation(); onToggle(); } }, open ? "−" : "+");
}
const treeBox = roots => h("div", { class: "org-tree" }, h("ul", null, roots));
const initials = name => (name || "").replace(/\(.*?\)/g, "").trim().split(/\s+/).filter(w => !/^(أ\.|د\.|م\.|السيد|السيدة)$/.test(w)).slice(0, 2).map(w => w[0]).join(" ");
const go2 = id => () => go("/org/units/" + id);
// one top card for the alliance itself, so the separate top units read as one structure
function withOrgRoot(roots) {
  if (roots.length < 2) return roots;
  const st = (session.me && session.me.settings) || {};
  return [{ id: "__org", _root: true, name_ar: st.org_name || "المؤسسة", has_logo: st.has_logo, children: roots }];
}
function rootCard(n) {
  return h("div", { class: "oc-unit oc-root" },
    n.has_logo ? h("img", { class: "oc-logo", src: "/api/v1/public/logo", alt: n.name_ar }) : h("div", { class: "oc-name" }, n.name_ar),
    h("div", { class: "oc-type", style: { textAlign: "center" } }, `${num(n.children.length)} جهات رئيسية`));
}
function unitCard(n) {
  if (n._root) return rootCard(n);
  const tone = TYPE_TONE[n.unit_type] || "other";
  return h("div", { class: ["oc-unit", "t-" + tone, n.status === "archived" && "dim", n.status !== "approved" && n.status !== "archived" && "pending"],
    role: "link", tabindex: "0", title: "فتح صفحة الوحدة", onclick: go2(n.id), onkeydown: e => { if (e.key === "Enter") go("/org/units/" + n.id); } },
    h("div", { class: "oc-top" }, h("span", { class: "oc-ic" }, icon(TYPE_IC[n.unit_type] || "org")), h("span", { class: "oc-type" }, UNIT_TYPES[n.unit_type] || n.unit_type),
      h("span", { class: "grow" }), demoTag(n)),
    h("div", { class: "oc-name" }, n.name_ar),
    h("div", { class: "oc-mgr" }, n.manager_name ? [h("span", { class: "oc-av" }, initials(n.manager_name)), h("span", null, n.manager_name)]
      : h("span", { class: "faint" }, "لم يُحدَّد مدير")),
    h("div", { class: "oc-stats" },
      h("span", { title: "موظفو الوحدة" }, icon("users"), num(n.employee_count)),
      n.child_count ? h("span", { title: "مع الوحدات التابعة" }, icon("layers"), num(n.employee_total)) : null,
      h("span", { title: "المناصب" }, icon("idcard"), num(n.position_count)),
      n.status !== "approved" ? badge(n.status) : null));
}
function personCard(n) {
  return h("div", { class: "oc-unit oc-person", role: "button", tabindex: "0", title: "عرض بطاقة الشخص",
    onclick: () => openPersonCard(n.id), onkeydown: e => { if (e.key === "Enter") openPersonCard(n.id); } },
    h("div", { class: "oc-top" }, personAvatar(n), h("div", { class: "grow" }, h("div", { class: "oc-name sm" }, n.name),
      h("div", { class: "oc-type" }, n.position_title || "بدون منصب مسجل")), demoTag(n)),
    h("div", { class: "oc-mgr" }, h("span", { class: "faint" }, [n.unit_name, n.admin_level ? `المستوى ${n.admin_level}` : null].filter(Boolean).join(" · ") || "—")),
    n.external_manager ? h("div", { class: "tiny muted" }, icon("link"), ` يتبع: ${n.external_manager.name}`) : null);
}
const DEPTH_COLLAPSE = (roots, set, from = 2) => { const walk = (ns, d) => ns.forEach(n => { if (d >= from && n.children.length) set.add(n.id); walk(n.children, d + 1); }); walk(roots, 0); };

function unitsView() {
  const f = { q: "", type: "", status: "", archived: false };
  const collapsed = new Set();
  let data = [];
  const out = h("div");
  const flat = (ns, acc = []) => { ns.forEach(n => { acc.push(n); flat(n.children, acc); }); return acc; };
  const view = () => {
    const filtering = !!(f.q || f.type || f.status);
    const q = f.q.toLowerCase();
    const hit = n => (!q || [n.name_ar, n.name_en, n.code, n.manager_name].some(v => v && v.toLowerCase().includes(q)))
      && (!f.type || n.unit_type === f.type) && (!f.status || n.status === f.status);
    const roots = data.map(n => prune(n, hit, filtering)).filter(Boolean);
    const all = flat(data);
    const cnt = s => all.filter(n => n.status === s).length;
    const nodeEl = n => {
      const open = filtering || !collapsed.has(n.id);
      const el = h("div", { class: ["org-node", n._hit && "hit", n.status === "archived" && "dim"], role: "link", tabindex: "0",
        onclick: () => go("/org/units/" + n.id), onkeydown: e => { if (e.key === "Enter") go("/org/units/" + n.id); } },
        toggleBtn(n, open, () => { collapsed.has(n.id) ? collapsed.delete(n.id) : collapsed.add(n.id); draw(); }),
        h("div", { class: "grow" },
          h("div", { class: "row wrap gap-4" }, h("b", null, n.name_ar), n.code ? h("span", { class: "mono tiny muted" }, n.code) : null),
          h("div", { class: "tiny muted" }, [UNIT_TYPES[n.unit_type] || n.unit_type, n.manager_name ? "المدير: " + n.manager_name : "لم يُحدَّد مدير"].join(" · ")),
          h("div", { class: "tiny faint" }, `${num(n.employee_count)} موظف`, n.child_count ? ` · ${num(n.employee_total)} مع الوحدات التابعة` : "", ` · ${num(n.position_count)} منصب`)),
        h("div", { class: "col gap-4 end-col" }, badge(n.status), demoTag(n)));
      return h("li", null, el, open && n.children.length ? h("ul", null, n.children.map(nodeEl)) : null);
    };
    return [
      h("div", { class: "small muted mb-8" }, `${num(all.length)} وحدة — ${num(cnt("approved"))} معتمدة · ${num(cnt("pending_approval"))} بانتظار الاعتماد · ${num(cnt("draft"))} مسودة`,
        f.archived ? ` · ${num(cnt("archived"))} مؤرشفة` : ""),
      roots.length ? orgChart(filtering ? roots : withOrgRoot(roots), { card: unitCard, collapsed, filtering, label: "الهيكل التنظيمي",
        onToggle: id => { collapsed.has(id) ? collapsed.delete(id) : collapsed.add(id); draw(); } })
        : empty(data.length ? "لا توجد وحدات مطابقة" : "لم تُسجَّل وحدات تنظيمية بعد", data.length ? "" : "يبدأ الهيكل بإدخال الوحدات ثم اعتمادها", "org")];
  };
  const draw = () => replace(out, view());
  let first = true;
  const load = () => section(out, async () => {
    data = await api.get("/org/tree", { include_archived: f.archived || undefined });
    if (first && flat(data).length > 30) DEPTH_COLLAPSE(data, collapsed);  // big structures open on their first levels
    first = false;
    return view();
  });
  const q = input("q", { type: "search", placeholder: "بحث باسم الوحدة أو رمزها أو مديرها", class: "input wide" });
  q.addEventListener("input", debounce(() => { f.q = q.value.trim(); draw(); }, 200));
  const arch = checkbox("archived", "إظهار المؤرشف");
  arch.querySelector("input").addEventListener("change", e => { f.archived = e.target.checked; load(); });
  load();
  return card(null, h("div", null,
    h("div", { class: "filters mb-12 no-print" }, q,
      select("unit_type", [["", "كل الأنواع"], ...Object.entries(UNIT_TYPES)], "", { onchange: e => { f.type = e.target.value; draw(); } }),
      select("status", [["", "كل الحالات"], ...UNIT_STATUS], "", { onchange: e => { f.status = e.target.value; draw(); } }), arch,
      h("div", { class: "grow" }),
      btn("توسيع الكل", () => { collapsed.clear(); draw(); }, { small: true, kind: "ghost" }),
      btn("طي الكل", () => { flat(data).forEach(n => n.children.length && collapsed.add(n.id)); draw(); }, { small: true, kind: "ghost" })),
    out));
}

function peopleView(units) {
  const f = { relation_type: "administrative_reporting", unit_id: "", q: "" };
  const collapsed = new Set();
  let data = { nodes: [] };
  const out = h("div");
  const view = () => {
    const byId = new Map(data.nodes.map(n => [n.id, { ...n, children: [] }]));
    const roots = [];
    byId.forEach(n => (n.manager_id && byId.has(n.manager_id) ? byId.get(n.manager_id).children.push(n) : roots.push(n)));
    const q = f.q.toLowerCase();
    const hit = n => !q || [n.name, n.name_en, n.position_title, n.unit_name, n.employee_no].some(v => v && String(v).toLowerCase().includes(q));
    const linked = roots.filter(n => n.children.length || n.external_manager).map(n => prune(n, hit, !!q)).filter(Boolean);
    const alone = roots.filter(n => !n.children.length && !n.external_manager && hit(n));
    const nodeEl = n => {
      const open = !!q || !collapsed.has(n.id);
      const el = h("div", { class: ["org-node person", n._hit && "hit"], role: "button", tabindex: "0", title: "عرض بطاقة الشخص",
        onclick: () => openPersonCard(n.id), onkeydown: e => { if (e.key === "Enter") openPersonCard(n.id); } },
        toggleBtn(n, open, () => { collapsed.has(n.id) ? collapsed.delete(n.id) : collapsed.add(n.id); draw(); }),
        personAvatar(n),
        h("div", { class: "grow" }, h("div", { class: "bold small" }, n.name), h("div", { class: "tiny muted" }, n.position_title || "بدون منصب مسجل"),
          h("div", { class: "tiny faint" }, [n.unit_name, n.admin_level ? `المستوى ${n.admin_level}` : null].filter(Boolean).join(" · "))),
        demoTag(n));
      return h("li", null, el,
        n.external_manager ? h("div", { class: "tiny muted ext" }, icon("link"), ` يتبع: ${n.external_manager.name} (خارج نطاق التصفية)`) : null,
        open && n.children.length ? h("ul", null, n.children.map(nodeEl)) : null);
    };
    return [
      linked.length ? orgChart(linked, { card: personCard, collapsed, filtering: !!q, label: "خريطة الأشخاص", legend: false,
        onToggle: id => { collapsed.has(id) ? collapsed.delete(id) : collapsed.add(id); draw(); } })
        : empty(data.nodes.length ? "لا توجد علاقات مسجلة من هذا النوع ضمن التصفية" : "لا يوجد موظفون نشطون ضمن النطاق", "", "users"),
      alone.length ? h("div", { class: "mt-12" }, h("div", { class: "section-title" }, `بدون خط ${REL_TYPES[f.relation_type]} مسجل (${num(alone.length)})`),
        h("div", { class: "row wrap" }, alone.map(n => h("button", { type: "button", class: "chip link", onclick: () => openPersonCard(n.id) }, personAvatar(n, "sm"), n.name,
          n.position_title ? h("span", { class: "tiny muted" }, "· " + n.position_title) : null)))) : null];
  };
  const draw = () => replace(out, view());
  const load = () => section(out, async () => { data = await api.get("/org/chart", { relation_type: f.relation_type, unit_id: f.unit_id }); return view(); });
  const q = input("q", { type: "search", placeholder: "بحث عن موظف بالاسم أو المنصب", class: "input wide" });
  q.addEventListener("input", debounce(() => { f.q = q.value.trim(); draw(); }, 200));
  load();
  return card(null, h("div", null,
    h("div", { class: "filters mb-12 no-print" },
      select("relation_type", [["administrative_reporting", "التبعية الإدارية"], ["functional_reporting", "التبعية الفنية"], ["supervision", "الإشراف"]], f.relation_type,
        { onchange: e => { f.relation_type = e.target.value; load(); } }),
      select("unit_id", [["", "كل الوحدات"], ...unitTreeOpts(units)], "", { onchange: e => { f.unit_id = e.target.value; load(); } }), q,
      h("div", { class: "grow" }),
      btn("توسيع الكل", () => { collapsed.clear(); draw(); }, { small: true, kind: "ghost" }),
      btn("طي الكل", () => { data.nodes.forEach(n => collapsed.add(n.id)); draw(); }, { small: true, kind: "ghost" })),
    h("div", { class: "tiny muted mb-8" }, "اضغط على أي شخص لعرض بطاقته: موقعه، رؤساؤه، مرؤوسوه، علاقاته، والسلطات المسندة إليه وحدودها."),
    out));
}

function historyView() {
  const today = new Date().toISOString().slice(0, 10);
  const at = input("at", { type: "date", value: today, max: today });
  const out = h("div");
  const load = () => section(out, async () => {
    if (!at.value) return empty("اختر تاريخًا");
    const r = await api.get("/org/history", { at: at.value });
    const nodeEl = n => h("li", null,
      h("div", { class: "org-node static" }, h("div", { class: "grow" }, h("div", { class: "row wrap gap-4" }, h("b", null, n.name_ar), badge(n.status), demoTag(n)),
        h("div", { class: "tiny muted" }, [UNIT_TYPES[n.unit_type] || n.unit_type, n.manager_name ? "المدير: " + n.manager_name : null].filter(Boolean).join(" · ")),
        n.assignments.length ? h("ul", { class: "assign" }, n.assignments.map(a => h("li", { class: "tiny" }, h("b", null, a.employee_name), " — ", a.position_title || "",
          a.assignment_type !== "permanent" ? ` (${ASSIGN_TYPES[a.assignment_type] || a.assignment_type})` : "", h("span", { class: "faint" }, ` · منذ ${date(a.start_date)}`)))) : null)),
      n.children.length ? h("ul", null, n.children.map(nodeEl)) : null);
    return h("div", null,
      h("div", { class: "small muted mb-8" }, `الهيكل كما كان في ${date(r.at)} وفق تواريخ سريان الوحدات والتعيينات المسجلة في المنظومة.`),
      r.units.length ? orgChart(withOrgRoot(r.units), { label: "الهيكل في تاريخ سابق", card: n => n._root ? rootCard(n) : h("div", { class: ["oc-unit", "t-" + (TYPE_TONE[n.unit_type] || "other")] },
        h("div", { class: "oc-top" }, h("span", { class: "oc-ic" }, icon(TYPE_IC[n.unit_type] || "org")), h("span", { class: "oc-type" }, UNIT_TYPES[n.unit_type] || n.unit_type),
          h("span", { class: "grow" }), demoTag(n)),
        h("div", { class: "oc-name" }, n.name_ar),
        h("div", { class: "oc-mgr" }, n.manager_name ? [h("span", { class: "oc-av" }, initials(n.manager_name)), h("span", null, n.manager_name)] : h("span", { class: "faint" }, "لم يُحدَّد مدير")),
        n.assignments.length ? h("div", { class: "oc-assign" }, n.assignments.slice(0, 4).map(a => h("div", { class: "tiny" }, h("b", null, a.employee_name), a.position_title ? " — " + a.position_title : "")),
          n.assignments.length > 4 ? h("div", { class: "tiny faint" }, `و${num(n.assignments.length - 4)} آخرون`) : null) : null) })
        : empty("لا توجد وحدات سارية في هذا التاريخ"),
      h("div", { class: "section-title" }, `العلاقات السارية في ذلك التاريخ (${num(r.relations.length)})`),
      table({ rows: r.relations, emptyText: "لا توجد علاقات مسجلة", columns: [
        { label: "النوع", render: x => REL_TYPES[x.relation_type] || x.relation_type },
        { label: "الطرف", render: x => x.party_a_name }, { label: "العلاقة", render: x => h("span", { class: "muted small" }, (REL_PHRASE[x.relation_type] || [""])[0]) },
        { label: "الطرف الآخر", render: x => x.party_b_name },
        { label: "من", render: x => date(x.start_date) }, { label: "إلى", render: x => (x.end_date ? date(x.end_date) : "مستمرة") },
      ] }));
  });
  at.addEventListener("change", load);
  load();
  return card(null, h("div", null, h("div", { class: "filters mb-12 no-print" }, h("span", { class: "small muted" }, "الهيكل في تاريخ"), at), out));
}
export const ASSIGN_TYPES = { permanent: "دائم", acting: "بالإنابة", secondment: "انتداب", assignment: "تكليف" };

// ------------------------------------------------------------------ unit dialogs
async function unitDialog(u, { parentId = "" } = {}) {
  const units = await lk.units();
  const v = u || {};
  const mgr = empPicker("manager_employee_id", { value: v.manager_employee_id || "", label: v.manager_name || "", emptyLabel: "— بدون —" });
  const form = h("form", { class: "form-grid" },
    field("الوحدة الأم", select("parent_id", [["", "— بدون (أعلى الهيكل) —"], ...unitTreeOpts(units, { exclude: v.id })], u ? v.parent_id || "" : parentId)),
    field("نوع الوحدة", select("unit_type", Object.entries(UNIT_TYPES), v.unit_type || "department"), { required: true }),
    field("الاسم بالعربية", input("name_ar", { value: v.name_ar || "" }), { required: true }),
    field("الاسم بالإنجليزية", input("name_en", { value: v.name_en || "", dir: "ltr" })),
    field("الرمز", input("code", { value: v.code || "", dir: "ltr" }), { hint: "حروف لاتينية وأرقام و _ - فقط (اختياري)" }),
    field("مدير الوحدة", mgr),
    field("الوصف", textarea("description", { rows: 2, value: v.description || "" }), { span2: true }),
    field("المسؤوليات والاختصاصات", textarea("responsibilities", { rows: 3, value: v.responsibilities || "" }), { span2: true }),
    field("مصدر التوثيق", textarea("source_note", { rows: 2, value: v.source_note || "" }), { span2: true, hint: "اللائحة أو القرار أو المحضر الذي يقرّ هذه الوحدة" }),
    field("تاريخ السريان", input("valid_from", { type: "date", value: v.valid_from || "" })),
    field("ترتيب العرض", input("sort_order", { type: "number", min: 0, value: String(v.sort_order ?? 0) })));
  const m = modal({ title: u ? "تعديل الوحدة التنظيمية" : "إضافة وحدة تنظيمية", size: "wide",
    body: h("div", { class: "col" }, h("div", { class: "note warn" }, u ? "أي تعديل يعيد الوحدة إلى حالة المسودة ويتطلب إعادة اعتمادها بمرجع قرار." : "تُحفظ الوحدة كمسودة، ثم تُرفع للاعتماد ويعتمدها صاحب صلاحية الاعتماد بمرجع قرار."), form),
    footer: [btn("إلغاء", () => m.close()), btn("حفظ كمسودة", async () => {
      const x = formValues(form);
      if (x.name_ar.length < 2) { toast("أدخل اسم الوحدة", "bad"); return; }
      const data = { name_ar: x.name_ar, name_en: x.name_en || null, code: x.code || null, parent_id: x.parent_id || null, unit_type: x.unit_type,
        description: x.description || null, responsibilities: x.responsibilities || null, manager_employee_id: x.manager_employee_id || null,
        source_note: x.source_note || null, valid_from: x.valid_from || null, sort_order: +x.sort_order || 0 };
      let r;
      if (u) {
        const changed = Object.fromEntries(Object.entries(data).filter(([k, val]) => (v[k] ?? null) !== val));
        if (!Object.keys(changed).length) { toast("لا توجد تغييرات", "bad"); return; }
        r = await api.put("/org/units/" + v.id, changed);
      } else r = await api.post("/org/units", data);
      lk.invalidate("units");
      m.close();
      toast(u ? (v.status !== "draft" ? "حُفظت التعديلات — الوحدة الآن مسودة حتى إعادة اعتمادها" : "حُفظت التعديلات") : "أُنشئت الوحدة كمسودة", "ok");
      go("/org/units/" + r.id);
    }, { kind: "primary" })] });
}

function approveUnitDialog(u, reload) {
  const ref = input("approval_ref", { placeholder: "رقم القرار / المحضر وتاريخه" });
  const note = textarea("note", { rows: 2 });
  const m = modal({ title: "اعتماد الوحدة التنظيمية", size: "narrow",
    body: h("div", { class: "col" }, h("div", { class: "note info" }, "الاعتماد يجعل الوحدة جزءًا من الهيكل الرسمي، ويُسجَّل مرجع القرار في سجل التدقيق."),
      field("مرجع الاعتماد", ref, { required: true }), field("ملاحظة", note)),
    footer: [btn("إلغاء", () => m.close()), btn("اعتماد", async () => {
      if (ref.value.trim().length < 2) { ref.classList.add("invalid"); ref.focus(); return; }
      await api.post(`/org/units/${u.id}/approve`, { approval_ref: ref.value.trim(), note: note.value.trim() || null });
      lk.invalidate("units"); m.close(); toast("تم اعتماد الوحدة", "ok"); reload();
    }, { kind: "ok", ic: "check" })] });
}

function positionDialog(u, p, reload) {
  const v = p || {};
  const form = h("form", { class: "form-grid" },
    field("المسمى الوظيفي بالعربية", input("title_ar", { value: v.title_ar || "" }), { required: true }),
    field("المسمى بالإنجليزية", input("title_en", { value: v.title_en || "", dir: "ltr" })),
    field("الرمز", input("code", { value: v.code || "", dir: "ltr" }), { hint: "اختياري" }),
    field("المستوى الإداري", input("admin_level", { type: "number", min: 1, max: 20, value: String(v.admin_level ?? 5) }), { hint: "1 = أعلى مستوى" }),
    h("div", { class: "field span-2" }, checkbox("is_manager", "منصب إشرافي (مدير / رئيس وحدة)", !!v.is_manager)),
    field("مسؤوليات المنصب", textarea("responsibilities", { rows: 3, value: v.responsibilities || "" }), { span2: true }));
  const m = modal({ title: p ? "تعديل المنصب" : "إضافة منصب", body: h("div", { class: "col" },
    h("div", { class: "note warn" }, p ? "تعديل المنصب يعيده إلى مسودة حتى إعادة اعتماده." : "يُنشأ المنصب كمسودة ويحتاج إلى اعتماد."), form),
  footer: [btn("إلغاء", () => m.close()), btn("حفظ", async () => {
    const x = formValues(form);
    if (x.title_ar.length < 2) { toast("أدخل المسمى الوظيفي", "bad"); return; }
    const data = { title_ar: x.title_ar, title_en: x.title_en || null, code: x.code || null, admin_level: +x.admin_level || 5, is_manager: x.is_manager, responsibilities: x.responsibilities || null };
    if (p) {
      const changed = Object.fromEntries(Object.entries(data).filter(([k, val]) => (v[k] ?? null) !== val));
      if (!Object.keys(changed).length) { toast("لا توجد تغييرات", "bad"); return; }
      await api.put("/org/positions/" + p.id, changed);
    } else await api.post("/org/positions", { ...data, org_unit_id: u.id });
    m.close(); toast("تم حفظ المنصب", "ok"); reload();
  }, { kind: "primary" })] });
}

async function deptRelDialog(u, rel, reload) {
  const units = await lk.units();
  const coord = empPicker("coordinator_employee_id", { value: rel ? rel.coordinator_employee_id || "" : "", label: rel ? rel.coordinator_name || "" : "", emptyLabel: "— بدون —" });
  const form = h("form", { class: "form-grid" },
    rel ? null : field("الوحدة الأخرى", select("unit_b_id", [["", "— اختر —"], ...unitTreeOpts(units).filter(([id]) => id !== u.id)], ""), { required: true }),
    rel ? null : field("نوع العلاقة", select("relation_type", Object.entries(DEPT_REL), "coordination"), { required: true }),
    field("أسلوب التواصل", select("communication_mode", Object.entries(COMM_MODE), rel ? rel.communication_mode : "via_hierarchy")),
    field("منسق العلاقة", coord),
    field("طبيعة العلاقة / الوصف", textarea("description", { rows: 3, value: rel ? rel.description || "" : "" }), { span2: true }));
  const m = modal({ title: rel ? "تعديل العلاقة مع " + ((rel.other_unit && rel.other_unit.name) || "") : "علاقة جديدة مع إدارة أخرى", body: form,
    footer: [btn("إلغاء", () => m.close()), btn("حفظ", async () => {
      const x = formValues(form);
      const data = { communication_mode: x.communication_mode, coordinator_employee_id: x.coordinator_employee_id || null, description: x.description || null };
      if (rel) {
        const changed = Object.fromEntries(Object.entries(data).filter(([k, val]) => (rel[k] ?? null) !== val));
        if (!Object.keys(changed).length) { toast("لا توجد تغييرات", "bad"); return; }
        await api.put("/org/department-relations/" + rel.id, changed);
      } else {
        if (!x.unit_b_id) { toast("اختر الوحدة الأخرى", "bad"); return; }
        await api.post("/org/department-relations", { ...data, unit_a_id: u.id, unit_b_id: x.unit_b_id, relation_type: x.relation_type });
      }
      m.close(); toast("تم الحفظ", "ok"); reload();
    }, { kind: "primary" })] });
}

async function respDialog(u, reload) {
  const units = await lk.units();
  const form = h("form", { class: "form-grid" },
    field("المسؤولية", input("title"), { required: true, span2: true }),
    field("التفاصيل", textarea("description", { rows: 3 }), { span2: true }),
    field("مشتركة مع وحدة", select("shared_with_unit_id", [["", "— لا —"], ...unitTreeOpts(units).filter(([id]) => id !== u.id)], "")),
    field("المرجع", input("source_ref"), { hint: "اللائحة أو القرار المحدِّد للمسؤولية" }));
  const m = modal({ title: "إضافة مسؤولية للوحدة", body: form, footer: [btn("إلغاء", () => m.close()), btn("حفظ", async () => {
    const x = formValues(form);
    if (x.title.length < 2) { toast("أدخل المسؤولية", "bad"); return; }
    await api.post("/org/responsibilities", { owner_type: "org_unit", owner_id: u.id, title: x.title, description: x.description || null,
      shared_with_unit_id: x.shared_with_unit_id || null, source_ref: x.source_ref || null });
    m.close(); toast("تمت الإضافة", "ok"); reload();
  }, { kind: "primary" })] });
}

// ------------------------------------------------------------------ unit page
export async function unit({ id }) {
  const wrap = h("div");
  const st = { tab: "employees" };
  const reload = () => section(wrap, async () => unitPage(await api.get("/org/units/" + id), reload, st));
  await reload();
  return wrap;
}

const kpiBox = (label, n, tone = "") => h("div", { class: ["kpi", tone] }, h("div", { class: "v" }, num(n)), h("div", { class: "l" }, label));

function unitPage(u, reload, st) {
  const M = u.can_manage && u.status !== "archived", A = u.can_approve && u.status !== "archived";
  const actions = [
    M ? btn("تعديل", () => unitDialog(u), { ic: "edit" }) : null,
    M && u.status === "draft" ? btn("رفع للاعتماد", async () => {
      if (!(await confirmDialog("سترفع الوحدة للاعتماد ولن تُعد رسمية حتى يعتمدها صاحب صلاحية الاعتماد.", { title: "رفع للاعتماد", ok: "رفع" }))) return;
      await api.post(`/org/units/${u.id}/submit`); toast("رُفعت الوحدة للاعتماد", "ok"); reload();
    }, { ic: "send" }) : null,
    A && u.status !== "approved" ? btn("اعتماد", () => approveUnitDialog(u, reload), { kind: "ok", ic: "check" }) : null,
    M ? btn("وحدة فرعية", () => unitDialog(null, { parentId: u.id }), { ic: "plus" }) : null,
    M ? btn("أرشفة", async () => {
      const reason = await confirmDialog("لا تُحذف الوحدات: تُؤرشف بتاريخ انتهاء مع الاحتفاظ بتاريخها. يجب نقل الموظفين والوحدات الفرعية أولًا.", { title: "أرشفة الوحدة", ok: "أرشفة", danger: true, reason: true });
      if (!reason) return;
      await api.post(`/org/units/${u.id}/archive`, { reason }); lk.invalidate("units"); toast("أُرشفت الوحدة", "ok"); reload();
    }, { kind: "danger", ic: "archive" }) : null,
  ];
  const c = u.counts;
  const statusNote = u.status === "approved"
    ? h("div", { class: "note lock row top mb-12" }, icon("check"), h("div", { class: "grow" }, `وحدة معتمدة — مرجع الاعتماد: ${u.approval_ref || "—"}`, u.approved_at ? ` (${date(u.approved_at)})` : ""))
    : u.status === "archived" ? h("div", { class: "note mb-12" }, `وحدة مؤرشفة${u.valid_to ? " منذ " + date(u.valid_to) : ""} — محفوظة للتاريخ فقط.`)
      : h("div", { class: "note warn row top mb-12" }, icon("alert"), h("div", { class: "grow" }, `هذه الوحدة ${u.status === "pending_approval" ? "بانتظار الاعتماد" : "مسودة"} ولا تُعد جزءًا من الهيكل الرسمي حتى اعتمادها بمرجع قرار.`));
  const tabBody = h("div");
  const T = {
    employees: () => table({ rows: u.employees, onRow: e => go("/employees/" + e.id), emptyText: "لا يوجد موظفون أساسيون في هذه الوحدة", columns: [
      { label: "الموظف", render: e => h("div", { class: "row" }, personAvatar(e), h("div", null, h("a", { href: "#/employees/" + e.id, class: "bold" }, e.name), h("div", { class: "tiny muted mono" }, e.employee_no))) },
      { label: "المنصب", render: e => e.position_title }, { label: "المستوى", render: e => e.admin_level },
      { label: "الحالة", render: e => empStatus(e.status) }, { label: "", render: e => demoTag(e) },
      { label: "", render: e => btn("البطاقة", () => openPersonCard(e.id), { small: true, kind: "ghost", ic: "idcard" }) },
    ] }),
    positions: () => h("div", null, M ? h("div", { class: "row end mb-8" }, btn("إضافة منصب", () => positionDialog(u, null, reload), { small: true, kind: "primary", ic: "plus" })) : null,
      table({ rows: u.positions, emptyText: "لم تُسجَّل مناصب لهذه الوحدة", columns: [
        { label: "المنصب", render: p => h("div", null, h("b", null, p.title_ar), p.title_en ? h("div", { class: "tiny muted ltr" }, p.title_en) : null) },
        { label: "الرمز", render: p => (p.code ? h("span", { class: "mono" }, p.code) : null) }, { label: "المستوى", render: p => p.admin_level },
        { label: "إشرافي", render: p => (p.is_manager ? h("span", { class: "badge brand" }, "إشرافي") : null) },
        { label: "الشاغل", render: p => (p.occupants.length ? h("div", { class: "col gap-4" }, p.occupants.map(o => h("a", { href: "#/employees/" + o.id, class: "small" }, o.name))) : h("span", { class: "faint small" }, "شاغر")) },
        { label: "الحالة", render: p => h("div", { class: "row gap-4" }, badge(p.status), demoTag(p)) },
        { label: "", render: p => h("div", { class: "row gap-4" },
          M && p.status !== "archived" ? btn("تعديل", () => positionDialog(u, p, reload), { small: true }) : null,
          u.can_approve && ["draft", "pending_approval"].includes(p.status) ? btn("اعتماد", async () => {
            const note = await confirmDialog(`اعتماد المنصب «${p.title_ar}».`, { title: "اعتماد منصب", ok: "اعتماد", reason: true, reasonLabel: "ملاحظة (اختياري)", reasonRequired: false });
            if (note === false) return; await api.post(`/org/positions/${p.id}/approve`, { note: note || null }); toast("تم اعتماد المنصب", "ok"); reload();
          }, { small: true, kind: "ok" }) : null,
          M && p.status !== "archived" ? btn("أرشفة", async () => {
            const reason = await confirmDialog("لا يمكن أرشفة منصب مشغول حاليًا.", { title: "أرشفة المنصب", ok: "أرشفة", danger: true, reason: true });
            if (!reason) return; await api.post(`/org/positions/${p.id}/archive`, { reason }); toast("أُرشف المنصب", "ok"); reload();
          }, { small: true, kind: "danger" }) : null) },
      ] })),
    children: () => h("div", null, M ? h("div", { class: "row end mb-8" }, btn("إضافة وحدة فرعية", () => unitDialog(null, { parentId: u.id }), { small: true, kind: "primary", ic: "plus" })) : null,
      table({ rows: u.children, onRow: x => go("/org/units/" + x.id), emptyText: "لا توجد وحدات فرعية", columns: [
        { label: "الوحدة", render: x => h("a", { href: "#/org/units/" + x.id, class: "bold" }, x.name_ar) }, { label: "النوع", render: x => UNIT_TYPES[x.unit_type] || x.unit_type },
        { label: "المدير", render: x => x.manager_name }, { label: "الموظفون", render: x => num(x.employee_count) },
        { label: "الحالة", render: x => h("div", { class: "row gap-4" }, badge(x.status), demoTag(x)) },
      ] })),
    relations: () => h("div", null, M ? h("div", { class: "row end mb-8" }, btn("إضافة علاقة", () => deptRelDialog(u, null, reload), { small: true, kind: "primary", ic: "plus" })) : null,
      table({ rows: u.department_relations, emptyText: "لا توجد علاقات مسجلة مع إدارات أخرى", columns: [
        { label: "الإدارة", render: r => (r.other_unit ? h("a", { href: "#/org/units/" + r.other_unit.id, class: "bold" }, r.other_unit.name) : null) },
        { label: "طبيعة العلاقة", render: r => h("span", { class: "badge info" }, DEPT_REL[r.relation_type] || r.relation_type) },
        { label: "الوصف", render: r => (r.description ? h("span", { class: "small" }, r.description) : null) },
        { label: "المنسق", render: r => (r.coordinator_employee_id ? h("a", { href: "#/employees/" + r.coordinator_employee_id }, r.coordinator_name) : null) },
        { label: "التواصل", render: r => COMM_MODE[r.communication_mode] || r.communication_mode },
        { label: "", render: r => (M ? h("div", { class: "row gap-4" }, btn("تعديل", () => deptRelDialog(u, r, reload), { small: true }),
          btn("إنهاء", async () => { if (!(await confirmDialog("تُنهى العلاقة ويُحتفظ بها في السجل.", { title: "إنهاء العلاقة", ok: "إنهاء", danger: true }))) return;
            await api.del("/org/department-relations/" + r.id); toast("أُنهيت العلاقة", "ok"); reload(); }, { small: true, kind: "danger" })) : null) },
      ] })),
    resp: () => h("div", null, M ? h("div", { class: "row end mb-8" }, btn("إضافة مسؤولية", () => respDialog(u, reload), { small: true, kind: "primary", ic: "plus" })) : null,
      lines(u.responsibilities) ? h("div", { class: "note mb-12" }, h("div", { class: "bold small mb-8" }, "الاختصاصات العامة"), lines(u.responsibilities)) : null,
      h("div", { class: "section-title" }, "مسؤوليات الوحدة"), respList(u.responsibility_items, M, reload),
      h("div", { class: "section-title" }, "مسؤوليات مشتركة مع جهات أخرى"), respList(u.shared_responsibilities, false, reload, true)),
  };
  // work of the department, read from the same records the rest of the system uses (server checks each list)
  const noAccess = e => h("div", { class: "note" }, e && e.status === 403 ? "لا تملك صلاحية عرض هذا الجزء لهذه الإدارة." : (e && e.message) || "تعذر التحميل");
  const ago = d => { const x = new Date(); x.setDate(x.getDate() - d); return x.toISOString().slice(0, 10); };
  T.tasks = async () => {
    let r; try { r = await api.get("/tasks", { view: "department", unit_id: u.id, size: 200 }); } catch (e) { return noAccess(e); }
    const items = r.items || [];
    const open = items.filter(t => !["completed", "cancelled"].includes(t.status));
    const late = open.filter(t => t.overdue), done = items.filter(t => t.status === "completed");
    const per = {};
    for (const t of open) for (const a of t.assignees || []) { (per[a.name] ||= { n: 0, late: 0 }).n++; if (t.overdue) per[a.name].late++; }
    return h("div", { class: "col gap-12" },
      h("div", { class: "kpi-row" }, kpiBox("مفتوحة", open.length), kpiBox("متأخرة", late.length, late.length ? "bad" : ""), kpiBox("مكتملة", done.length, "ok")),
      Object.keys(per).length ? h("div", null, h("div", { class: "section-title" }, "المهام الحالية لكل موظف"),
        table({ rows: Object.entries(per).map(([name, v]) => ({ name, ...v })), columns: [
          { label: "الموظف", render: x => x.name }, { label: "مفتوحة", render: x => num(x.n) },
          { label: "متأخرة", render: x => (x.late ? h("span", { class: "badge bad" }, num(x.late)) : "0") }] })) : null,
      table({ rows: items, onRow: t => go("/tasks/" + t.id), emptyText: "لا توجد مهام لهذه الإدارة", columns: [
        { label: "المهمة", render: t => h("div", null, h("a", { href: "#/tasks/" + t.id, class: "bold" }, t.title), h("div", { class: "tiny muted mono" }, t.task_number)) },
        { label: "المسؤول", render: t => (t.assignees || []).map(a => a.name).join("، ") },
        { label: "الحالة", render: t => h("span", { class: "row gap-4" }, badge(t.status), t.overdue ? h("span", { class: "badge bad" }, "متأخرة") : null) },
        { label: "الاستحقاق", render: t => (t.due_at ? date(t.due_at) : "—") }] }));
  };
  T.requests = async () => {
    let r; try { r = await api.get("/requests", { department_id: u.id, size: 100 }); } catch (e) { return noAccess(e); }
    return table({ rows: r.items, onRow: x => go("/requests/" + x.id), emptyText: "لا توجد طلبات لهذه الإدارة", columns: [
      { label: "الطلب", render: x => h("div", null, h("a", { href: "#/requests/" + x.id, class: "bold" }, x.title), h("div", { class: "tiny muted mono" }, x.request_number)) },
      { label: "المرحلة", render: x => x.current_stage || "—" }, { label: "الحالة", render: x => badge(x.status) },
      { label: "التقدم", render: x => `${x.progress || 0}%` }] });
  };
  T.attendance = async () => {
    let r; try { r = await api.get("/hr/attendance", { unit_id: u.id, date_from: ago(14), size: 200 }); } catch (e) { return noAccess(e); }
    const ATT = { present: ["حاضر", "ok"], late: ["متأخر", "warn"], absent: ["غائب", "bad"], leave: ["إجازة", "info"], remote: ["عن بُعد", "info"], mission: ["مأمورية", "info"], holiday: ["عطلة", ""] };
    const tmv = v => (v ? new Date(v.endsWith("Z") ? v : v + "Z").toLocaleTimeString("ar-EG", { hour: "2-digit", minute: "2-digit", timeZone: "Africa/Cairo" }) : "—");
    return h("div", null, h("div", { class: "small muted mb-8" }, "آخر 14 يومًا — ", h("a", { href: "#/hr?tab=attendance" }, "السجل الكامل والتصفية")),
      table({ rows: r.items, emptyText: "لا توجد سجلات حضور في هذه الفترة", columns: [
        { label: "الموظف", render: a => h("a", { href: "#/employees/" + a.employee_id }, a.employee_name) }, { label: "التاريخ", render: a => date(a.work_date) },
        { label: "الحضور", render: a => tmv(a.check_in) }, { label: "الانصراف", render: a => tmv(a.check_out) },
        { label: "الحالة", render: a => h("span", { class: ["badge", (ATT[a.status] || [, ""])[1]] }, (ATT[a.status] || [a.status])[0]) }] }));
  };
  T.documents = async () => {
    let r; try { r = await api.get("/documents", { department_id: u.id, size: 100 }); } catch (e) { return noAccess(e); }
    return table({ rows: r.items, onRow: d => go("/documents/" + d.id), emptyText: "لا توجد مستندات تخص هذه الإدارة ضمن صلاحياتك", columns: [
      { label: "المستند", render: d => h("div", null, h("a", { href: "#/documents/" + d.id, class: "bold" }, d.title), h("div", { class: "tiny muted mono" }, d.doc_code)) },
      { label: "النوع", render: d => (d.document_type ? d.document_type.name_ar || d.document_type : "") }, { label: "الحالة", render: d => badge(d.status) },
      { label: "التاريخ", render: d => date(d.created_at) }] });
  };
  const showTab = k => { st.tab = k; return section(tabBody, async () => T[k]()); };
  const tabBar = tabs([{ key: "employees", label: "الموظفون", count: u.employees.length }, { key: "tasks", label: "المهام" }, { key: "requests", label: "الطلبات" },
    { key: "attendance", label: "الحضور" }, { key: "documents", label: "المستندات" },
    { key: "resp", label: "المسؤوليات", count: u.responsibility_items.length + u.shared_responsibilities.length }, { key: "positions", label: "المناصب", count: u.positions.length },
    { key: "children", label: "الوحدات الفرعية", count: u.children.length }, { key: "relations", label: "العلاقات مع الإدارات", count: u.department_relations.length }], st.tab, showTab);
  showTab(st.tab);
  return h("div", null,
    pageHead({ title: u.name_ar, sub: h("span", { class: "row wrap" }, h("span", null, UNIT_TYPES[u.unit_type] || u.unit_type), u.code ? h("span", { class: "mono" }, u.code) : null, badge(u.status), demoTag(u)),
      crumbs: [{ label: "الهيكل التنظيمي", href: "/org" }, ...u.breadcrumb.map(b => ({ label: b.name, href: "/org/units/" + b.id })), { label: u.name_ar }], actions }),
    statusNote,
    h("div", { class: "kpi-row mb-12" },
      kpi({ ic: "users", label: "الموظفون", value: c.employees }), kpi({ ic: "idcard", label: "المناصب", value: c.positions }), kpi({ ic: "org", label: "الوحدات الفرعية", value: c.children }),
      kpi({ ic: "req", label: "الطلبات المفتوحة", value: c.open_requests, sub: `من إجمالي ${num(c.requests)}`, href: "/requests?department_id=" + u.id, tone: "info" }),
      kpi({ ic: "inbox", label: "الخطابات", value: c.letters, href: "/letters/incoming?department_id=" + u.id, tone: "violet" }),
      kpi({ ic: "tasks", label: "المهام المفتوحة", value: c.open_tasks, sub: `من إجمالي ${num(c.tasks)}`, href: "/tasks?view=department&unit_id=" + u.id, tone: "warn" })),
    h("div", { class: "grid g-side" },
      h("div", null,
        card("التعريف", h("div", { class: "col" }, dl([["الاسم بالإنجليزية", u.name_en ? h("span", { class: "ltr" }, u.name_en) : null], ["النوع", UNIT_TYPES[u.unit_type] || u.unit_type],
          ["الوحدة الأم", u.breadcrumb.length ? h("a", { href: "#/org/units/" + u.breadcrumb[u.breadcrumb.length - 1].id }, u.breadcrumb[u.breadcrumb.length - 1].name) : "أعلى الهيكل"],
          ["مصدر التوثيق", lines(u.source_note)]]), u.description ? h("div", { class: "note" }, lines(u.description)) : null)),
        h("div", { class: "card mt-12" }, h("div", { class: "card-b" }, tabBar, tabBody))),
      h("div", { class: "col gap-12 side-col" },
        card("مدير الوحدة", u.manager ? h("div", { class: "col" }, h("div", { class: "row" }, personAvatar(u.manager, "lg"), h("div", null, h("div", { class: "bold" }, u.manager.name),
          h("div", { class: "small muted" }, u.manager.position_title || ""), demoTag(u.manager))),
        h("div", { class: "row wrap" }, btn("بطاقة الشخص", () => openPersonCard(u.manager.id), { small: true, ic: "idcard" }), linkBtn("الملف الوظيفي", "/employees/" + u.manager.id, { small: true, kind: "ghost" })))
          : h("div", { class: "small muted" }, "لم يُحدَّد مدير للوحدة")),
        card("سجل الاعتماد", dl([["الحالة", badge(u.status)], ["مرجع الاعتماد", u.approval_ref], ["تاريخ الاعتماد", u.approved_at ? dt(u.approved_at) : null],
          ["ساري من", u.valid_from ? date(u.valid_from) : null], ["ساري حتى", u.valid_to ? date(u.valid_to) : null], ["أُنشئت", dt(u.created_at)], ["آخر تحديث", dt(u.updated_at)]])),
        card("روابط", h("div", { class: "col" }, linkBtn("طلبات الوحدة", "/requests?department_id=" + u.id, { ic: "req", kind: "ghost" }),
          linkBtn("الوارد الخاص بالوحدة", "/letters/incoming?department_id=" + u.id, { ic: "inbox", kind: "ghost" }),
          linkBtn("مهام الوحدة", "/tasks?view=department&unit_id=" + u.id, { ic: "tasks", kind: "ghost" }),
          linkBtn("خريطة أشخاص الوحدة", "/org?view=people", { ic: "users", kind: "ghost" }))))));
}

function respList(items, manage, reload, shared = false) {
  if (!items.length) return h("div", { class: "small muted mb-8" }, shared ? "لا توجد" : "لم تُسجَّل مسؤوليات تفصيلية بعد");
  return h("ul", { class: "list-plain" }, items.map(r => h("li", { class: "row top" }, h("div", { class: "grow" }, h("b", { class: "small" }, r.title),
    r.description ? h("div", { class: "small muted pre" }, r.description) : null,
    h("div", { class: "tiny faint" }, [shared ? `الجهة: ${r.owner_name || "—"}` : null, r.shared_with_unit_name ? `مشتركة مع: ${r.shared_with_unit_name}` : null, r.source_ref ? `المرجع: ${r.source_ref}` : null].filter(Boolean).join(" · "))),
  manage ? btn("إيقاف", async () => { if (!(await confirmDialog("تُوقف المسؤولية ويُحتفظ بها في السجل.", { title: "إيقاف مسؤولية", ok: "إيقاف", danger: true }))) return;
    await api.del("/org/responsibilities/" + r.id); toast("تم", "ok"); reload(); }, { small: true, kind: "ghost" }) : null)));
}

// ------------------------------------------------------------------ person card
export function openPersonCard(employeeId) {
  const body = h("div");
  const stack = [];
  const m = modal({ title: "بطاقة الشخص", size: "wide", body, onClose: () => window.removeEventListener("hashchange", m.close) });
  window.addEventListener("hashchange", m.close);
  const show = pid => section(body, async () => {
    const [c, levels] = await Promise.all([api.get(`/org/people/${pid}/card`), lk.levels().catch(() => [])]);
    return h("div", null,
      stack.length ? h("div", { class: "mb-8" }, btn("رجوع", () => show(stack.pop()), { small: true, kind: "ghost" })) : null,
      personCardView(c, { levels, onPerson: nid => { if (nid && nid !== pid) { stack.push(pid); show(nid); } } }));
  });
  show(employeeId);
}

const limitsText = (l, levels = []) => {
  const parts = [];
  if (l && l.max_confidentiality_rank !== undefined && l.max_confidentiality_rank !== null) {
    const lv = levels.find(x => x.rank === +l.max_confidentiality_rank);
    parts.push(`حتى درجة السرية: ${lv ? lv.name_ar : l.max_confidentiality_rank}`);
  }
  if (l && l.max_amount !== undefined && l.max_amount !== null) parts.push(`حد مالي أقصى: ${num(+l.max_amount)}`);
  return parts.join(" · ");
};
export { limitsText };

export function authorityLine(a, levels) {
  return h("div", { class: "auth-item" },
    h("div", { class: "row wrap gap-4" }, h("b", { class: "small" }, a.action_label_ar || a.action_code), h("span", { class: "mono tiny muted" }, a.action_code),
      a.requires_higher_approval ? h("span", { class: "badge warn" }, "يتطلب اعتمادًا أعلى") : null,
      a.holder && a.holder.type === "position" ? h("span", { class: "badge" }, "عبر المنصب: " + (a.holder.name || "")) : null),
    h("div", { class: "tiny muted" }, [`النطاق: ${a.scope_unit_name || "كامل المؤسسة"}${a.scope_org_unit_id && a.include_subunits ? " وما يتبعها" : ""}`,
      limitsText(a.limits, levels) || "بدون حدود إضافية",
      `المصدر: ${AUTH_SOURCES[a.source_type] || a.source_type}${a.source_ref ? " — " + a.source_ref : ""}`,
      `المدة: ${a.start_date ? date(a.start_date) : "—"} ← ${a.end_date ? date(a.end_date) : "مفتوحة"}`].join(" · ")));
}

export function personCardView(c, { levels = [], onPerson, header = true } = {}) {
  const e = c.employee || {};
  const who = p => (p ? h("button", { type: "button", class: "chip link", title: "عرض البطاقة", onclick: () => (onPerson ? onPerson(p.id) : openPersonCard(p.id)) },
    personAvatar(p, "sm"), h("span", null, p.name), p.position_title ? h("span", { class: "tiny muted" }, "· " + p.position_title) : null) : null);
  const relRows = [];
  for (const t of ["functional_reporting", "supervision", "delegation", "coordination"]) {
    const r = c.relations[t] || { up: [], down: [] };
    r.up.forEach(x => relRows.push([t, REL_PHRASE[t][0], x]));
    r.down.forEach(x => relRows.push([t, REL_PHRASE[t][1], x]));
  }
  const auth = c.authorities;
  const authTypes = auth ? Object.keys(AUTH_TYPES).filter(t => (auth[t] || []).length) : [];
  return h("div", { class: "col gap-12" },
    header ? h("div", { class: "pc-head" }, personAvatar(e, "lg"), h("div", { class: "grow" },
      h("div", { class: "row wrap gap-4" }, h("h2", null, e.name || "—"), demoTag(e)),
      e.name_en ? h("div", { class: "small muted ltr" }, e.name_en) : null,
      h("div", { class: "small" }, [c.position && c.position.title, c.unit && c.unit.name, c.position && c.position.admin_level ? `المستوى الإداري ${c.position.admin_level}` : null].filter(Boolean).join(" · ") || "لم يُسنَد منصب بعد")),
    can("employees.view") ? linkBtn("الملف الوظيفي", "/employees/" + e.id, { small: true, ic: "idcard" }) : null) : null,
    h("div", { class: "grid g-2" },
      card("الموقع في الهيكل", dl([
        ["المنصب", c.position ? h("span", { class: "row wrap gap-4" }, c.position.title, c.position.is_manager ? h("span", { class: "badge brand" }, "إشرافي") : null, c.position.status !== "approved" ? badge(c.position.status) : null) : null],
        ["الوحدة", c.unit ? h("span", { class: "row wrap gap-4" }, h("a", { href: "#/org/units/" + c.unit.id }, c.unit.name), c.unit.status !== "approved" ? badge(c.unit.status) : null) : null],
        ["مدير الوحدة", who(c.unit && c.unit.manager)],
        ["الرئيس المباشر", who(c.direct_manager) || h("span", { class: "faint" }, "غير مسجل")],
        ["الرئيس الأعلى", who(c.higher_manager)],
        ["مكان العمل", e.work_location], ["البريد", e.email ? h("span", { class: "ltr" }, e.email) : null], ["الهاتف", e.phone ? h("span", { class: "ltr" }, e.phone) : null]])),
      card(`المرؤوسون المباشرون (${num(c.subordinates.length)})`, c.subordinates.length ? h("div", { class: "row wrap" }, c.subordinates.filter(Boolean).map(who))
        : h("div", { class: "small muted" }, "لا يوجد مرؤوسون مباشرون مسجلون (تبعية إدارية)"))),
    card("المسؤوليات", h("div", { class: "col" },
      e.responsibilities ? h("div", null, h("div", { class: "section-title" }, "مسؤوليات الموظف"), lines(e.responsibilities)) : null,
      c.position && c.position.responsibilities ? h("div", null, h("div", { class: "section-title" }, "مسؤوليات المنصب"), lines(c.position.responsibilities)) : null,
      c.responsibility_items.length ? h("ul", { class: "list-plain" }, c.responsibility_items.map(r => h("li", null, h("b", { class: "small" }, r.title),
        r.description ? h("div", { class: "small muted pre" }, r.description) : null, r.source_ref ? h("div", { class: "tiny faint" }, "المرجع: " + r.source_ref) : null))) : null,
      !e.responsibilities && !(c.position && c.position.responsibilities) && !c.responsibility_items.length ? h("div", { class: "small muted" }, "لم تُسجَّل مسؤوليات بعد") : null)),
    card("العلاقات الأخرى (فنية / إشراف / تفويض / تنسيق)", relRows.length ? h("ul", { class: "list-plain" }, relRows.map(([t, phrase, x]) => h("li", { class: "row wrap" },
      h("span", { class: "badge info" }, REL_TYPES[t]), h("span", { class: "small" }, phrase), who(x.employee),
      h("span", { class: "tiny muted grow" }, [x.scope_note, x.source_ref ? `${REL_SOURCES[x.source_type] || ""} ${x.source_ref}`.trim() : null, x.start_date ? `من ${date(x.start_date)}` : null, x.end_date ? `حتى ${date(x.end_date)}` : null].filter(Boolean).join(" · ")))))
      : h("div", { class: "small muted" }, "لا توجد علاقات أخرى مسجلة")),
    card("الإدارات التي يتعامل معها", c.departments.length ? table({ rows: c.departments, columns: [
      { label: "الإدارة", render: d => (d.other_unit ? h("a", { href: "#/org/units/" + d.other_unit.id }, d.other_unit.name) : null) },
      { label: "طبيعة العلاقة", render: d => DEPT_REL[d.relation_type] || d.relation_type },
      { label: "التواصل", render: d => COMM_MODE[d.communication_mode] || d.communication_mode },
      { label: "المنسق", render: d => d.coordinator_name }, { label: "الوصف", render: d => (d.description ? h("span", { class: "small" }, d.description) : null) },
    ] }) : h("div", { class: "small muted" }, "لا توجد علاقات مسجلة بين وحدته والإدارات الأخرى")),
    card("السلطات الرسمية وحدودها", auth === null || auth === undefined
      ? h("div", { class: "note lock" }, icon("lock"), " عرض السلطات يتطلب صلاحية الاطلاع على مصفوفة السلطات.")
      : authTypes.length ? h("div", { class: "col" }, authTypes.map(t => h("div", null, h("div", { class: "section-title" }, `${AUTH_TYPES[t]} (${num(auth[t].length)})`), auth[t].map(a => authorityLine(a, levels)))))
        : h("div", { class: "note" }, "لا توجد سلطات رسمية سارية لهذا الشخص؛ لا يملك اعتماد أي إجراء رسميًا أيًّا كانت صلاحياته في النظام."),
    { actions: [can("authority.view") ? linkBtn("مصفوفة السلطات", "/authority", { small: true, kind: "ghost", ic: "scale" }) : null] }),
    h("div", { class: "tiny muted" }, "صلاحيات النظام (الأدوار) لا تمنح سلطة رسمية؛ الاعتماد يتطلب سلطة سارية مسجلة في مصفوفة السلطات ضمن نطاقها وحدودها."));
}
