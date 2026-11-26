// Authority & responsibility matrix (formal power — separate from system permissions) and the employee relations register.
import { api } from "../core/api.js";
import { setQuery } from "../core/router.js";
import { can, canAny } from "../core/session.js";
import * as lk from "../core/lookups.js";
import { dt, date, num } from "../core/fmt.js";
import {
  h, replace, icon, pageHead, card, table, pager, btn, field, input, select, textarea, checkbox, formValues, modal, confirmDialog,
  toast, tabs, section, empty, dl, debounce,
} from "../core/ui.js";
import { AUTH_TYPES, AUTH_SOURCES, REL_TYPES, REL_PHRASE, REL_SOURCES, empPicker, unitTreeOpts, limitsText, withStepUp, openPersonCard, lines } from "./org.js";

const AUTH_ST = { draft: ["مسودة", ""], active: ["سارية", "ok"], suspended: ["موقوفة", "warn"], expired: ["منتهية", ""], revoked: ["ملغاة", "bad"] };
const REL_ST = { active: ["سارية", "ok"], ended: ["منتهية", ""], pending_approval: ["بانتظار الاعتماد", "warn"] };
const BASE_CODES = ["letter.outgoing.approve", "letter.outgoing.issue", "access.document.approve", "hr.leave.approve"]; // codes the engine checks
const tag = (map, s) => { const [l, t] = map[s] || [s, ""]; return h("span", { class: ["badge", t] }, h("span", { class: "d" }), l); };
const ld = () => { const d = new Date(); return new Date(d.getTime() - d.getTimezoneOffset() * 60000).toISOString().slice(0, 10); };
function seg(items, value, onChange) {
  const el = h("div", { class: "segmented" }, items.map(([v, l]) => h("button", { type: "button", class: v === value ? "on" : "", onclick: e => {
    el.querySelectorAll("button").forEach(b => b.classList.toggle("on", b === e.currentTarget)); onChange(v);
  } }, l)));
  return el;
}
const person = (id, name) => (id ? h("button", { type: "button", class: "link-btn", title: "بطاقة الشخص", onclick: () => openPersonCard(id) }, name || "—") : h("span", { class: "faint" }, "—"));
function holderCell(holder) {
  if (holder.type === "employee") return h("div", { class: "row gap-4" }, icon("user"), person(holder.id, holder.name));
  return h("div", null, h("div", { class: "row gap-4" }, icon("idcard"), h("b", { class: "small" }, "منصب: " + (holder.name || "—"))),
    h("div", { class: "tiny muted" }, holder.occupants && holder.occupants.length ? "يشغله: " + holder.occupants.map(o => o.name).join("، ") : "المنصب شاغر حاليًا"));
}

export default async function authorityPage(_, query) {
  const [units, levels] = await Promise.all([lk.units().catch(() => []), lk.levels().catch(() => [])]);
  const body = h("div");
  const T = { auth: () => authoritiesTab(units, levels), rel: () => relationsTab() };
  const first = query.tab === "relations" ? "rel" : "auth";
  const show = k => { setQuery({ tab: k === "rel" ? "relations" : "" }); return section(body, async () => T[k]()); };
  const bar = tabs([{ key: "auth", label: "مصفوفة السلطات" }, { key: "rel", label: "العلاقات الإدارية بين الموظفين" }], first, show);
  show(first);
  return h("div", null,
    pageHead({ title: "مصفوفة السلطات والمسؤوليات", sub: "من يعتمد ماذا، وفي أي نطاق، وبأي حدود، وبناءً على أي مرجع رسمي" }),
    h("div", { class: "note warn row top mb-12 big-note" }, icon("scale"), h("div", { class: "grow" },
      h("b", null, "صلاحيات النظام لا تمنح سلطة رسمية؛ الاعتماد يتطلب سلطة سارية في هذه المصفوفة."),
      h("div", { class: "small mt-8" }, "مدير النظام الأعلى ليس معتمدًا افتراضيًا. تُدخَل السلطة كمسودة، ويعتمدها شخص مخوَّل غير مُدخلها وغير صاحبها، بمرجع رسمي (لائحة / قرار / تفويض)، وأي تعديل عليها يعيدها إلى مسودة."))),
    bar, body);
}

// ------------------------------------------------------------------ authorities
function authoritiesTab(units, levels) {
  const f = { employee_id: "", unit_id: "", action_code: "", status: "", authority_type: "", page: 1 };
  let mode = "table";
  const body = h("div");
  const load = () => section(body, async () => (mode === "matrix" ? matrixView() : tableView()));
  async function tableView() {
    const r = await api.get("/authorities", f);
    return h("div", null, table({ rows: r.items, onRow: a => authorityDetail(a.id, levels, load), emptyText: "لا توجد سلطات مسجلة مطابقة", columns: [
      { label: "صاحب السلطة", render: a => holderCell(a.holder) },
      { label: "النوع", render: a => h("span", { class: "badge brand" }, AUTH_TYPES[a.authority_type] || a.authority_type) },
      { label: "الإجراء", render: a => h("div", null, h("div", { class: "small bold" }, a.action_label_ar || "—"), h("div", { class: "mono tiny muted" }, a.action_code)) },
      { label: "النطاق والحدود", render: a => h("div", { class: "small" }, a.scope_unit_name, a.scope_org_unit_id && a.include_subunits ? h("span", { class: "muted" }, " وما يتبعها") : null,
        limitsText(a.limits, levels) ? h("div", { class: "tiny muted" }, limitsText(a.limits, levels)) : null,
        a.requires_higher_approval ? h("div", null, h("span", { class: "badge warn" }, "يتطلب اعتمادًا أعلى")) : null) },
      { label: "المصدر والمدة", render: a => h("div", { class: "small" }, AUTH_SOURCES[a.source_type] || a.source_type, a.source_ref ? h("span", { class: "muted" }, " — " + a.source_ref) : null,
        h("div", { class: "tiny muted nowrap" }, `${a.start_date ? date(a.start_date) : "—"} ← ${a.end_date ? date(a.end_date) : "مفتوحة"}`)) },
      { label: "الحالة", render: a => h("div", { class: "col gap-4" }, tag(AUTH_ST, a.status), a.status === "active" && !a.effective ? h("span", { class: "tiny muted" }, "خارج مدة السريان") : null) },
      { label: "", render: a => h("div", { class: "row gap-4" }, actionsFor(a, levels, load)) },
    ] }), pager(r, p => { f.page = p; load(); }));
  }
  async function matrixView() {
    const r = await api.get("/authorities", { ...f, page: 1, size: 200 });
    const rows = new Map();
    r.items.forEach(a => {
      const k = a.holder.type + ":" + a.holder.id;
      if (!rows.has(k)) rows.set(k, { holder: a.holder, by: {} });
      (rows.get(k).by[a.authority_type] ||= []).push(a);
    });
    const types = Object.keys(AUTH_TYPES);
    return h("div", { class: "card-b" },
      r.total > r.items.length ? h("div", { class: "note warn mb-8" }, `تُعرض أول ${num(r.items.length)} سلطة من ${num(r.total)}؛ ضيّق التصفية لعرض الكل.`) : null,
      rows.size ? h("div", { class: "table-wrap" }, h("table", { class: "t matrix" },
        h("thead", null, h("tr", null, h("th", null, "صاحب السلطة"), types.map(t => h("th", null, AUTH_TYPES[t])))),
        h("tbody", null, [...rows.values()].map(x => h("tr", null, h("td", null, holderCell(x.holder)), types.map(t => h("td", null,
          (x.by[t] || []).length ? h("div", { class: "col gap-4" }, x.by[t].map(a => h("button", { type: "button", class: ["mx-chip", a.status],
            title: `${a.action_code} — ${(AUTH_ST[a.status] || [a.status])[0]} — ${a.scope_unit_name}`, onclick: () => authorityDetail(a.id, levels, load) },
          a.action_label_ar || a.action_code))) : h("span", { class: "faint" }, "—")))))))) : empty("لا توجد سلطات مطابقة", "", "scale"),
      h("div", { class: "legend mt-8" }, Object.entries(AUTH_ST).map(([k, [l]]) => h("span", null, h("i", { class: "mx-dot " + k }), l))));
  }
  const on = k => e => { f[k] = e.target.value; f.page = 1; load(); };
  const emp = empPicker("employee_id", { emptyLabel: "كل الموظفين" });
  emp.sel.addEventListener("change", on("employee_id"));
  const code = input("action_code", { type: "search", placeholder: "رمز الإجراء", dir: "ltr" });
  code.addEventListener("input", debounce(() => { f.action_code = code.value.trim(); f.page = 1; load(); }));
  load();
  return h("div", null, card(null, h("div", { class: "filters" }, emp,
      select("unit_id", [["", "كل النطاقات"], ...unitTreeOpts(units)], "", { onchange: on("unit_id") }), code,
      select("authority_type", [["", "كل الأنواع"], ...Object.entries(AUTH_TYPES)], "", { onchange: on("authority_type") }),
      select("status", [["", "كل الحالات"], ...Object.entries(AUTH_ST).map(([k, [l]]) => [k, l])], "", { onchange: on("status") }),
      h("div", { class: "grow" }),
      seg([["table", "جدول"], ["matrix", "مصفوفة"]], mode, v => { mode = v; load(); }),
      can("authority.manage") ? btn("سلطة جديدة", () => authorityDialog(null, levels, load), { kind: "primary", ic: "plus", small: true }) : null)),
    h("div", { class: "card mt-12" }, body));
}

function actionsFor(a, levels, reload, after) {
  const done = () => { if (after) after(); reload(); };
  const live = !["revoked", "expired"].includes(a.status);
  return [
    can("authority.manage") && live ? btn("تعديل", () => { if (after) after(); authorityDialog(a, levels, reload); }, { small: true }) : null,
    can("authority.approve") && ["draft", "suspended"].includes(a.status) ? btn("اعتماد", () => approveDialog(a, done), { small: true, kind: "ok" }) : null,
    a.status === "active" && canAny("authority.approve", "authority.manage") ? btn("إيقاف", async () => {
      const reason = await confirmDialog("تُوقف السلطة مؤقتًا ولا يمكن الاعتماد بها حتى إعادة اعتمادها.", { title: "إيقاف السلطة", ok: "إيقاف", reason: true });
      if (!reason) return; await api.post(`/authorities/${a.id}/suspend`, { reason }); toast("أُوقفت السلطة", "ok"); done();
    }, { small: true }) : null,
    can("authority.approve") && live ? btn("إلغاء", async () => {
      const reason = await confirmDialog("تُلغى السلطة نهائيًا مع كل التفويضات المشتقة منها، ويُحتفظ بها في السجل.", { title: "إلغاء السلطة", ok: "إلغاء السلطة", danger: true, reason: true });
      if (!reason) return; await api.post(`/authorities/${a.id}/revoke`, { reason }); toast("أُلغيت السلطة", "ok"); done();
    }, { small: true, kind: "danger" }) : null,
  ].filter(Boolean);
}

function approveDialog(a, done) {
  const ref = input("source_ref", { value: a.source_ref || "", placeholder: "رقم اللائحة / القرار / التفويض وتاريخه" });
  const reason = textarea("reason", { rows: 2 });
  const m = modal({ title: "اعتماد سلطة رسمية", size: "narrow", body: h("div", { class: "col" },
    h("div", { class: "small" }, h("b", null, a.action_label_ar || a.action_code), " — ", a.holder.name || ""),
    h("div", { class: "note info" }, "لا يجوز أن تكون مُدخل هذه السلطة أو صاحبها. قد يُطلب منك إعادة التحقق برمز المصادقة."),
    field("المرجع الرسمي", ref, { required: true }), field("مسوّغ الاعتماد", reason, { required: true })),
  footer: [btn("إلغاء", () => m.close()), btn("اعتماد", async () => {
    if (ref.value.trim().length < 2) { ref.classList.add("invalid"); return; }
    if (reason.value.trim().length < 3) { reason.classList.add("invalid"); return; }
    const r = await withStepUp(() => api.post(`/authorities/${a.id}/approve`, { reason: reason.value.trim(), source_ref: ref.value.trim() }));
    if (!r) return;
    m.close(); toast("اعتُمدت السلطة وأصبحت سارية", "ok"); done();
  }, { kind: "ok", ic: "check" })] });
}

async function authorityDetail(id, levels, reload) {
  const a = await api.get("/authorities/" + id);
  const m = modal({ title: "تفاصيل السلطة", size: "wide", body: h("div", { class: "col gap-12" },
    h("div", { class: "grid g-2" },
      dl([["صاحب السلطة", holderCell(a.holder)], ["النوع", AUTH_TYPES[a.authority_type] || a.authority_type], ["الإجراء", a.action_label_ar],
        ["رمز الإجراء", h("span", { class: "mono" }, a.action_code)], ["النطاق", `${a.scope_unit_name}${a.scope_org_unit_id && a.include_subunits ? " وما يتبعها" : ""}`],
        ["الحدود", limitsText(a.limits, levels) || "بدون حدود إضافية"], ["اعتماد أعلى", a.requires_higher_approval ? "مطلوب" : "غير مطلوب"]]),
      dl([["الحالة", h("span", { class: "row gap-4" }, tag(AUTH_ST, a.status), a.effective ? h("span", { class: "badge ok" }, "نافذة الآن") : null)],
        ["المصدر", `${AUTH_SOURCES[a.source_type] || a.source_type}${a.source_ref ? " — " + a.source_ref : ""}`],
        ["المدة", `${a.start_date ? date(a.start_date) : "—"} ← ${a.end_date ? date(a.end_date) : "مفتوحة"}`],
        ["أدخلها", a.created_by_name], ["اعتمدها", a.approved_by_name], ["تاريخ الاعتماد", a.approved_at ? dt(a.approved_at) : null],
        ["مفوَّضة من سلطة", a.delegated_from_id ? "نعم" : null]])),
    a.notes ? h("div", { class: "note" }, lines(a.notes)) : null,
    h("div", { class: "section-title" }, `التفويضات المشتقة (${num(a.delegations.length)})`),
    table({ rows: a.delegations, emptyText: "لا توجد تفويضات مشتقة من هذه السلطة", columns: [
      { label: "المفوَّض إليه", render: d => holderCell(d.holder) }, { label: "الإجراء", render: d => h("span", { class: "mono small" }, d.action_code) },
      { label: "النطاق", render: d => d.scope_unit_name }, { label: "المدة", render: d => `${d.start_date ? date(d.start_date) : "—"} ← ${d.end_date ? date(d.end_date) : "مفتوحة"}` },
      { label: "الحالة", render: d => tag(AUTH_ST, d.status) }] })),
  footer: [btn("إغلاق", () => m.close()), ...actionsFor(a, levels, reload, () => m.close())] });
}

async function authorityDialog(a, levels, reload) {
  const units = await lk.units();
  const v = a || { authority_type: "approval", include_subunits: true, source_type: "decision", limits: {} };
  const lim = v.limits || {};
  let holderType = a ? a.holder.type : "employee";
  const emp = empPicker("employee_id", { status: "active" });
  const posSel = select("position_id", [["", "— اختر المنصب —"]], "");
  const delSel = select("delegated_from_id", [["", "— لا (سلطة أصلية) —"]], "");
  const codeList = h("datalist", { id: "auth-codes-dl" });
  (async () => {
    try { (await api.get("/org/positions")).forEach(p => posSel.append(h("option", { value: p.id }, `${p.title_ar} — ${p.unit_name || ""}${p.occupants.length ? " (" + p.occupants.map(o => o.name).join("، ") + ")" : " (شاغر)"}`))); } catch { /* ignore */ }
    const codes = new Set(BASE_CODES);
    try { (await lk.requestTypes()).forEach(t => codes.add(`request.${t.code}.approve`)); } catch { /* ignore */ }
    try {
      const act = await api.get("/authorities", { status: "active", size: 200 });
      act.items.forEach(x => { codes.add(x.action_code); delSel.append(h("option", { value: x.id }, `${x.action_label_ar || x.action_code} — ${x.holder.name || ""} (${x.scope_unit_name})`)); });
    } catch { /* ignore */ }
    [...codes].sort().forEach(c => codeList.append(h("option", { value: c })));
  })();
  const holderBox = h("div", { class: "span-2" });
  const drawHolder = () => replace(holderBox, holderType === "employee" ? field("الموظف صاحب السلطة", emp, { required: true })
    : field("المنصب صاحب السلطة", posSel, { required: true, hint: "تنتقل السلطة تلقائيًا لمن يشغل المنصب" }));
  drawHolder();
  const form = h("form", { class: "form-grid" },
    a ? h("div", { class: "field span-2" }, h("label", null, "صاحب السلطة"), holderCell(a.holder)) : h("div", { class: "field span-2" }, h("label", null, "صاحب السلطة"),
      seg([["employee", "موظف بعينه"], ["position", "منصب"]], holderType, t => { holderType = t; drawHolder(); })),
    a ? null : holderBox,
    field("نوع السلطة", select("authority_type", Object.entries(AUTH_TYPES), v.authority_type), { required: true }),
    field("رمز الإجراء", input("action_code", { value: v.action_code || "", dir: "ltr", list: "auth-codes-dl", class: "input mono" }), { required: true,
      hint: "حروف لاتينية صغيرة وأرقام و . _ ويمكن إنهاؤه بـ .* ليشمل الإجراءات المتفرعة" }),
    field("وصف الإجراء بالعربية", input("action_label_ar", { value: v.action_label_ar || "" }), { span2: true }),
    field("نطاق الوحدة", select("scope_org_unit_id", [["", "كامل المؤسسة"], ...unitTreeOpts(units)], v.scope_org_unit_id || "")),
    h("div", { class: "field" }, h("label", null, " "), checkbox("include_subunits", "تشمل الوحدات التابعة", !!v.include_subunits)),
    field("أعلى درجة سرية مسموحة", select("max_confidentiality_rank", [["", "بدون حد"], ...levels.map(l => [String(l.rank), `${l.name_ar} (${l.rank})`])],
      lim.max_confidentiality_rank !== undefined && lim.max_confidentiality_rank !== null ? String(lim.max_confidentiality_rank) : "")),
    field("الحد المالي الأقصى", input("max_amount", { type: "number", min: 0, step: "any", value: lim.max_amount !== undefined && lim.max_amount !== null ? String(lim.max_amount) : "" }), { hint: "اتركه فارغًا إن لم يوجد حد" }),
    h("div", { class: "field span-2" }, checkbox("requires_higher_approval", "يتطلب اعتمادًا من مستوى أعلى بعد ممارسة السلطة", !!v.requires_higher_approval)),
    field("مصدر السلطة", select("source_type", Object.entries(AUTH_SOURCES), v.source_type || "decision"), { required: true }),
    field("المرجع", input("source_ref", { value: v.source_ref || "" }), { hint: "رقم المادة / القرار / التفويض — مطلوب عند الاعتماد" }),
    a ? null : field("مفوَّضة من سلطة سارية", delSel, { span2: true, hint: "عند الاختيار يصبح المصدر «تفويض» ولا يتجاوز نطاق السلطة الأصلية" }),
    field("تاريخ البدء", input("start_date", { type: "date", value: v.start_date || "" })),
    field("تاريخ الانتهاء", input("end_date", { type: "date", value: v.end_date || "" })),
    field("ملاحظات", textarea("notes", { rows: 2, value: v.notes || "" }), { span2: true }));
  const m = modal({ title: a ? "تعديل سلطة" : "سلطة جديدة", size: "wide", body: h("div", { class: "col" },
    h("div", { class: "note warn" }, a ? "أي تعديل يعيد السلطة إلى مسودة ويوقف نفاذها حتى إعادة اعتمادها." : "تُحفظ السلطة كمسودة ولا تُعد سارية حتى يعتمدها شخص مخوَّل آخر."), form, codeList),
  footer: [btn("إلغاء", () => m.close()), btn("حفظ كمسودة", async () => {
    const x = formValues(form);
    const limits = {};
    if (x.max_confidentiality_rank !== "") limits.max_confidentiality_rank = +x.max_confidentiality_rank;
    if (x.max_amount !== "") limits.max_amount = +x.max_amount;
    const data = { authority_type: x.authority_type, action_code: x.action_code.trim().toLowerCase(), action_label_ar: x.action_label_ar || null,
      scope_org_unit_id: x.scope_org_unit_id || null, include_subunits: x.include_subunits, limits, requires_higher_approval: x.requires_higher_approval,
      source_type: x.source_type, source_ref: x.source_ref || null, start_date: x.start_date || null, end_date: x.end_date || null, notes: x.notes || null };
    if (!/^[a-z0-9_.*]+$/.test(data.action_code)) { toast("رمز الإجراء غير صالح", "bad"); return; }
    if (data.start_date && data.end_date && data.end_date < data.start_date) { toast("تاريخ الانتهاء يسبق تاريخ البدء", "bad"); return; }
    if (a) {
      const changed = Object.fromEntries(Object.entries(data).filter(([k, val]) => (k === "limits" ? JSON.stringify(a.limits || {}) !== JSON.stringify(val) : (a[k] ?? null) !== val)));
      if (!Object.keys(changed).length) { toast("لا توجد تغييرات", "bad"); return; }
      await api.put("/authorities/" + a.id, changed);
    } else {
      const holder = holderType === "employee" ? { employee_id: x.employee_id || null } : { position_id: x.position_id || null };
      if (!holder.employee_id && !holder.position_id) { toast("حدد صاحب السلطة", "bad"); return; }
      await api.post("/authorities", { ...data, ...holder, delegated_from_id: x.delegated_from_id || null });
    }
    m.close(); toast("حُفظت السلطة كمسودة — تحتاج إلى اعتماد", "ok"); reload();
  }, { kind: "primary" })] });
}

// ------------------------------------------------------------------ relations
function relationsTab() {
  const f = { relation_type: "", employee_id: "", status: "active" };
  const manage = can("relations.manage");
  const body = h("div");
  const load = () => section(body, async () => {
    const r = await api.get("/org/relations", f);
    return table({ rows: r, emptyText: "لا توجد علاقات مطابقة", columns: [
      { label: "النوع", render: x => h("span", { class: "badge info" }, REL_TYPES[x.relation_type] || x.relation_type) },
      { label: "الطرف (أ)", render: x => person(x.party_a_id, x.party_a_name) },
      { label: "العلاقة", render: x => h("span", { class: "small muted" }, (REL_PHRASE[x.relation_type] || [""])[0]) },
      { label: "الطرف (ب)", render: x => person(x.party_b_id, x.party_b_name) },
      { label: "النطاق / ملاحظات", render: x => (x.scope_note ? h("span", { class: "small" }, x.scope_note) : null) },
      { label: "المصدر", render: x => (x.source_type || x.source_ref ? h("span", { class: "small" }, [REL_SOURCES[x.source_type], x.source_ref].filter(Boolean).join(" — ")) : null) },
      { label: "المدة", render: x => h("span", { class: "small nowrap" }, `${x.start_date ? date(x.start_date) : "—"} ← ${x.end_date ? date(x.end_date) : "مستمرة"}`) },
      { label: "الحالة", render: x => tag(REL_ST, x.status) },
      { label: "سجّلها", render: x => h("span", { class: "tiny muted" }, x.created_by_name || "") },
      { label: "", render: x => (manage && x.status === "active" ? btn("إنهاء", () => endRelationDialog(x, load), { small: true, kind: "ghost" }) : null) },
    ] });
  });
  const emp = empPicker("employee_id", { emptyLabel: "كل الموظفين" });
  emp.sel.addEventListener("change", () => { f.employee_id = emp.sel.value; load(); });
  load();
  return h("div", null, h("div", { class: "note mb-12" }, "العلاقة تُقرأ من الطرف (أ) إلى الطرف (ب): يتبع إداريًا / فنيًا، تحت إشراف، مفوَّض من، ينسق مع. يرفض النظام أي علاقة تُحدث تبعية دائرية في التسلسل."),
    card(null, h("div", { class: "filters" },
      select("relation_type", [["", "كل الأنواع"], ...Object.entries(REL_TYPES)], "", { onchange: e => { f.relation_type = e.target.value; load(); } }), emp,
      select("status", [["active", "السارية"], ["ended", "المنتهية"]], "active", { onchange: e => { f.status = e.target.value; load(); } }),
      h("div", { class: "grow" }),
      manage ? btn("علاقة جديدة", () => relationDialog(load), { kind: "primary", ic: "plus", small: true }) : null)),
    h("div", { class: "card mt-12" }, body));
}

function relationDialog(reload) {
  const type = select("relation_type", Object.entries(REL_TYPES), "administrative_reporting");
  const a = empPicker("party_a_id", { status: "active" }), b = empPicker("party_b_id", { status: "active" });
  const sentence = h("div", { class: "note info span-2" });
  const repl = h("div", { class: "field span-2" }, checkbox("replace_existing", "استبدال الرئيس المباشر الإداري الحالي للطرف (أ) إن وُجد — تُنهى العلاقة الحالية من تاريخ البدء"));
  const nm = (p, dflt) => (p.sel.value && p.sel.selectedOptions[0] ? p.sel.selectedOptions[0].textContent.split(" — ")[0] : dflt);
  const upd = () => {
    replace(sentence, h("b", null, nm(a, "الطرف (أ)")), ` ${REL_PHRASE[type.value][0]} `, h("b", null, nm(b, "الطرف (ب)")));
    repl.classList.toggle("hidden", type.value !== "administrative_reporting");
  };
  [type, a.sel, b.sel].forEach(x => x.addEventListener("change", upd));
  upd();
  const form = h("form", { class: "form-grid" },
    field("نوع العلاقة", type, { required: true, span2: true }),
    field("الطرف (أ)", a, { required: true }), field("الطرف (ب)", b, { required: true }), sentence,
    field("النطاق / ملاحظات", textarea("scope_note", { rows: 2 }), { span2: true }),
    field("المصدر", select("source_type", [["", "—"], ...Object.entries(REL_SOURCES)], "")), field("المرجع", input("source_ref")),
    field("تاريخ البدء", input("start_date", { type: "date", value: ld() })), field("تاريخ الانتهاء", input("end_date", { type: "date" })), repl);
  const m = modal({ title: "علاقة إدارية جديدة", size: "wide", body: form, footer: [btn("إلغاء", () => m.close()), btn("حفظ", async () => {
    const x = formValues(form);
    if (!x.party_a_id || !x.party_b_id) { toast("اختر الطرفين", "bad"); return; }
    if (x.party_a_id === x.party_b_id) { toast("لا يمكن إنشاء علاقة بين الموظف ونفسه", "bad"); return; }
    try {
      await api.post("/org/relations", { relation_type: x.relation_type, party_a_id: x.party_a_id, party_b_id: x.party_b_id, scope_note: x.scope_note || null,
        source_type: x.source_type || null, source_ref: x.source_ref || null, start_date: x.start_date || null, end_date: x.end_date || null,
        replace_existing: x.relation_type === "administrative_reporting" && x.replace_existing });
    } catch (e) {
      if (e.code === "manager_exists") repl.classList.add("hl");
      throw e;
    }
    m.close(); toast("سُجّلت العلاقة", "ok"); reload();
  }, { kind: "primary" })] });
}

function endRelationDialog(x, reload) {
  const end = input("end_date", { type: "date", value: ld(), min: x.start_date || undefined });
  const reason = textarea("reason", { rows: 2 });
  const m = modal({ title: "إنهاء العلاقة", size: "narrow", body: h("div", { class: "col" },
    h("div", { class: "small" }, h("b", null, x.party_a_name), ` ${(REL_PHRASE[x.relation_type] || [""])[0]} `, h("b", null, x.party_b_name)),
    field("تاريخ الانتهاء", end, { required: true }), field("السبب", reason, { required: true })),
  footer: [btn("إلغاء", () => m.close()), btn("إنهاء", async () => {
    if (reason.value.trim().length < 3) { reason.classList.add("invalid"); return; }
    await api.post(`/org/relations/${x.id}/end`, { reason: reason.value.trim(), end_date: end.value || null });
    m.close(); toast("أُنهيت العلاقة", "ok"); reload();
  }, { kind: "danger solid" })] });
}
