// Correspondence: incoming / outgoing / internal lists, registration forms, letter page, printable cover sheet.
import { api } from "../core/api.js";
import { go, setQuery } from "../core/router.js";
import { can, canAny, session } from "../core/session.js";
import * as lk from "../core/lookups.js";
import { dt, date, rel, L } from "../core/fmt.js";
import { trustedSvg } from "../core/dom.js";
import {
  h, replace, icon, pageHead, card, table, pager, badge, levelBadge, priority, btn, linkBtn, field, input, select, textarea, checkbox,
  formValues, dropzone, modal, confirmDialog, toast, toastErr, section, empty, dl, debounce, tabs, peoplePicker, processBar,
} from "../core/ui.js";

const RECEIPT = [["hand", "باليد"], ["courier", "مندوب / بريد سريع"], ["email", "بريد إلكتروني"], ["post", "بريد"], ["fax", "فاكس"], ["portal", "بوابة إلكترونية"], ["other", "أخرى"]];
const SEND = [["hand", "باليد"], ["courier", "مندوب / بريد سريع"], ["email", "بريد إلكتروني"], ["post", "بريد"], ["internal_system", "داخل المنظومة"], ["other", "أخرى"]];

function lettersList(direction) {
  return async (_, query) => {
    const state = { direction, q: query.q || "", status: query.status || "", priority: query.priority || "", department_id: query.department_id || "", page: +query.page || 1, archive_status: query.archive_status || "" };
    const units = await lk.units();
    const body = h("div");
    const load = () => section(body, async () => {
      setQuery({ ...state, direction: undefined, page: state.page > 1 ? state.page : "" });
      const r = await api.get("/letters", state);
      return h("div", null, table({
        rows: r.items, onRow: x => go("/letters/" + x.id), emptyText: "لا توجد خطابات ضمن نطاق صلاحياتك",
        columns: [
          { label: direction === "incoming" ? "رقم الوارد" : "رقم الصادر", render: x => h("span", { class: "mono bold" }, x.letter_number || "مسودة") },
          { label: "الموضوع", render: x => h("div", null, h("a", { href: "#/letters/" + x.id, class: "bold" }, x.subject), h("div", { class: "tiny muted mono" }, x.doc_code)) },
          { label: direction === "incoming" ? "الجهة المرسلة" : "الجهة المرسل إليها", render: x => x.external_entity || (x.department && x.department.name) },
          { label: direction === "incoming" ? "الإدارة المستلمة" : "الإدارة المُصدرة", render: x => x.department && x.department.name },
          { label: "السرية", render: x => levelBadge(x.confidentiality) },
          { label: "الأولوية", render: x => priority(x.priority) },
          { label: "الحالة", render: x => badge(x.status) },
          { label: "الأرشفة", render: x => badge(x.archive_status) },
          { label: direction === "incoming" ? "تاريخ القيد" : "تاريخ الإصدار", render: x => h("span", { class: "small" }, dt(direction === "incoming" ? x.registered_at : x.issue_date || x.registered_at)) },
        ],
      }), pager(r, p => { state.page = p; load(); }));
    });
    const q = input("q", { placeholder: "بحث: الرقم، الموضوع، الجهة، المرجع، معرّف المستند", value: state.q, style: { minWidth: "300px" } });
    q.addEventListener("input", debounce(() => { state.q = q.value.trim(); state.page = 1; load(); }));
    const statuses = direction === "incoming" ? ["registered", "routed", "in_progress", "under_review", "completed", "archived"] : ["draft", "under_review", "returned", "approved", "issued", "dispatched", "delivered", "archived", "cancelled"];
    load();
    const title = { incoming: "الوارد", outgoing: "الصادر", internal: "الخطابات الداخلية" }[direction];
    const newBtn = direction === "incoming" ? (can("letters.incoming.create") ? linkBtn("تسجيل وارد", "/letters/new/incoming", { kind: "primary", ic: "plus" }) : null)
      : (canAny("letters.outgoing.create", "letters.prepare_draft") ? linkBtn(direction === "internal" ? "خطاب داخلي جديد" : "خطاب صادر جديد", "/letters/new/outgoing" + (direction === "internal" ? "?internal=1" : ""), { kind: "primary", ic: "plus" }) : null);
    return h("div", null,
      pageHead({ title, sub: direction === "incoming" ? "تسجيل الخطابات الواردة وتحويلها ومتابعتها حتى الأرشفة" : "إعداد المسودات والمراجعة والاعتماد والإصدار الرسمي والإرسال",
        actions: [linkBtn("دفتر الفترة (أسبوع / شهر)", `/reports/letters?type=${direction}`, { ic: "chart" }),direction !== "incoming" ? h("div", { class: "segmented" }, [["outgoing", "الصادر"], ["internal", "الداخلي"]].map(([v, l]) => h("button", { type: "button", class: v === direction ? "on" : "", onclick: () => go("/letters/" + v) }, l))) : null, newBtn] }),
      card(null, h("div", { class: "filters" }, q,
        select("status", [["", "كل الحالات"], ...statuses.map(s => [s, L.status[s] ? L.status[s][0] : s])], state.status, { onchange: e => { state.status = e.target.value; state.page = 1; load(); } }),
        select("priority", [["", "كل الأولويات"], ...Object.entries(L.priority)], state.priority, { onchange: e => { state.priority = e.target.value; load(); } }),
        select("department_id", [["", "كل الإدارات"], ...units.map(u => [u.id, u.name])], state.department_id, { onchange: e => { state.department_id = e.target.value; load(); } }),
        select("archive_status", [["", "حالة الأرشفة"], ["not_archived", "غير مؤرشف"], ["archived", "مؤرشف"]], state.archive_status, { onchange: e => { state.archive_status = e.target.value; load(); } }))),
      h("div", { class: "card mt-12" }, body));
  };
}
export const incomingList = lettersList("incoming");

// «واردة إليّ»: what was addressed or forwarded to me personally
export async function myLetters(_, query) {
  const state = { status: query.status || "open", page: +query.page || 1 };
  const body = h("div");
  const load = () => section(body, async () => {
    setQuery({ status: state.status, page: state.page > 1 ? state.page : "" });
    const r = await api.get("/letters/inbox/mine", state.status === "all" ? { page: state.page } : { status: state.status, page: state.page });
    return h("div", null, table({ rows: r.items, onRow: x => go("/letters/" + x.id), emptyText: state.status === "open" ? "لا توجد خطابات موجّهة إليك حاليًا" : "لا توجد خطابات",
      columns: [
        { label: "", render: x => (x.read_at ? null : h("span", { class: "badge accent" }, "جديد")) },
        { label: "الرقم", render: x => h("span", { class: "mono bold", dir: "auto" }, x.letter_number || "—") },
        { label: "الموضوع", render: x => h("div", null, h("a", { href: "#/letters/" + x.id, class: x.read_at ? "" : "bold" }, x.subject), x.note ? h("div", { class: "tiny muted" }, x.note) : null) },
        { label: "الجهة", render: x => h("span", { class: "small" }, x.external_entity || "") },
        { label: "صفتك", render: x => h("span", { class: "badge" }, x.route_role) },
        { label: "وجّهه إليك", render: x => h("span", { class: "small" }, x.routed_by || "") },
        { label: "التاريخ", render: x => h("span", { class: "small" }, dt(x.routed_at)) },
        { label: "الأولوية", render: x => priority(x.priority) },
      ] }), pager(r, p => { state.page = p; load(); }));
  });
  load();
  return h("div", null,
    pageHead({ title: "واردة إليّ", sub: "الخطابات الموجّهة أو المحوَّلة إليك شخصيًا — لا تظهر لغير المعنيين بها" }),
    h("div", { class: "mb-12" }, h("div", { class: "segmented" }, [["open", "قيد المتابعة"], ["done", "منتهية"], ["forwarded", "حوّلتها"], ["all", "الكل"]].map(([v, l]) =>
      h("button", { type: "button", class: v === state.status ? "on" : "", onclick: e => { state.status = v; state.page = 1; e.target.parentElement.querySelectorAll("button").forEach(b => b.classList.toggle("on", b === e.target)); load(); } }, l)))),
    h("div", { class: "card" }, body));
}
export const outgoingList = lettersList("outgoing");
export const internalList = lettersList("internal");

// ------------------------------------------------------------ new incoming
// Same fields, order and required/optional rules as the previous archive system; routing to a department is an optional extra.
const normCode = s => (s || "").replace(/ـ/g, "").replace(/[٠-٩]/g, d => "٠١٢٣٤٥٦٧٨٩".indexOf(d)).replace(/\s+/g, "").toLowerCase();

function entityPicker(ents, cats, value = "") {
  const sel = h("select", { class: "input", name: "addressed_entity_id", required: true });
  const fill = (q = "") => {
    const nq = normCode(q), cur = sel.value || value;
    const groups = cats.map(c => {
      const list = ents.filter(e => e.category === c.key && (!nq || normCode(`${e.code} ${e.name}`).includes(nq)));
      return list.length ? h("optgroup", { label: c.label }, list.map(e => h("option", { value: e.id }, `${e.code} — ${e.name}`))) : null;
    }).filter(Boolean);
    replace(sel, h("option", { value: "" }, ents.length ? "اختر الجهة (تدخل في كود الخطاب)" : "لا توجد جهات — أضِفها من الإدارة › الجهات المُخاطَبة"), ...groups);
    sel.value = cur;
    if (!sel.value && nq) { const first = sel.querySelector("option[value]:not([value=''])"); if (first) sel.value = first.value; }
    sel.dispatchEvent(new Event("change"));
  };
  const search = h("input", { class: "input", type: "search", placeholder: "ابحث بالكود أو الاسم", "aria-label": "بحث في الجهات" });
  search.addEventListener("input", debounce(() => fill(search.value), 150));
  fill();
  return { el: h("div", { class: "col gap-6" }, search, sel), sel };
}

function folderField(folders, required = true) {
  const opts = lk.folderOptions(folders);
  return opts.length ? field("المجلد", select("folder_id", [["", "اختر مجلد الحفظ"], ...opts], ""), { required }) : null;
}
const categoryField = cats => field("التصنيف", select("category_id", [["", "اختر تصنيفًا (اختياري)"], ...cats.map(c => [c.id, c.name])], ""));

export async function newIncoming() {
  const [units, levels, types, users, corrs, folders, cats] = await Promise.all([lk.units(), lk.levels(), lk.docTypes(), lk.users(),
    lk.correspondents().catch(() => []), lk.folders().catch(() => []), lk.categories().catch(() => [])]);
  const inTypes = types.filter(t => t.is_active && (t.applies_to || []).includes("incoming"));
  const main = dropzone({ label: "اسحب ملف الخطاب هنا أو اضغط للاختيار" });
  const atts = dropzone({ multiple: true, label: "المرفقات (اختياري)" });
  const dept = select("department_id", [["", "بدون إحالة — تسجيل وحفظ فقط"], ...units.map(u => [u.id, u.name])], "");
  const resp = select("responsible_user_id", [["", "مدير الإدارة (تلقائيًا)"], ...users.map(u => [u.id, `${u.name}${u.unit ? " — " + u.unit : ""}`])], "");
  dept.addEventListener("change", () => {
    const inUnit = users.filter(u => u.unit_id === dept.value);
    replace(resp, h("option", { value: "" }, "مدير الإدارة (تلقائيًا)"), ...(inUnit.length ? inUnit : users).map(u => h("option", { value: u.id }, `${u.name}${u.unit ? " — " + u.unit : ""}`)));
  });
  const toPeople = peoplePicker(users, { placeholder: "ابحث عن موظف بالاسم أو الإدارة…" });
  const ccPeople = peoplePicker(users, { placeholder: "للعلم (اختياري)…" });
  const followSel = select("follow_up_user_id", [["", "— نفس الموجّه إليه —"], ...users.map(u => [u.id, `${u.name}${u.unit ? " — " + u.unit : ""}`])], "");
  const form = h("form", { class: "col gap-16" },
    h("div", { class: "form-grid" },
      field("الموجّه إليه", select("correspondent_id", [["", "اختر الشخص (اختياري)"], ...corrs.map(c => [c.id, `${c.name}${c.title ? ` (${c.title})` : ""}`])], "")),
      field("الجهة المُرسِلة (بالاسم)", input("external_entity", { required: true, placeholder: "اسم الجهة أو الشخص المُرسِل" }), { required: true }),
      field("موضوع الخطاب", input("subject", { required: true, placeholder: "موضوع/عنوان الخطاب" }), { required: true, span2: true }),
      field("رقم الوارد", input("letter_number", { placeholder: "رقم الوارد إن وُجد — يتولّد تلقائيًا إن تُرك فارغًا" })),
      field("تاريخ الخطاب", input("letter_date", { type: "date" })),
      folderField(folders),
      categoryField(cats),
      field("ملخص الموضوع", textarea("summary", { rows: 2, required: true, placeholder: "ملخص قصير للمضمون — يُطبع في الغلاف" }), { required: true, span2: true })),
    h("div", { class: "form-sec" }, h("div", { class: "form-sec-t" }, icon("users"), " التوجيه داخل التحالف"),
      h("div", { class: "form-grid" },
        field("يُوجَّه إلى (موظف أو أكثر)", toPeople, { span2: true, hint: "يظهر الخطاب في صندوق «واردة إليّ» لكل منهم فقط، مع إشعار" }),
        field("للعلم", ccPeople, { span2: true }),
        field("مسؤول المتابعة", followSel),
        field("ملاحظة التوجيه", input("route_note", { placeholder: "مثال: للإفادة بالرأي قبل الخميس" })))),
    h("details", { class: "more" }, h("summary", null, "خيارات إضافية (اختياري)"),
      h("div", { class: "form-grid" },
        field("إحالة إلى إدارة", dept, { hint: "عند اختيار إدارة يُحوَّل الخطاب لها للمعالجة" }),
        field("الموظف المسؤول", resp),
        field("درجة السرية", select("confidentiality_level_id", levels.map(l => [l.id, l.name_ar]), (levels.find(l => l.code === "internal") || {}).id)),
        field("درجة الأهمية", select("priority", Object.entries(L.priority), "normal")),
        field("نوع المستند", select("document_type_id", inTypes.map(t => [t.id, t.name_ar]), (inTypes.find(t => t.code === "incoming_letter") || {}).id)),
        field("اسم المرسل لدى الجهة", input("contact_name")),
        field("رقم الخطاب لدى الجهة", input("external_ref_number", { dir: "ltr" })),
        field("طريقة الاستلام", select("receipt_method", RECEIPT, "hand")),
        field("الموعد النهائي للإجراء", input("deadline", { type: "date" })),
        field("الإجراء المطلوب", textarea("required_action", { rows: 2 }), { span2: true }),
        h("div", { class: "span-2" }, atts))));
  const save = async () => {
    const v = formValues(form);
    if (!v.external_entity || !v.subject) { toast("أكمل الجهة المُرسِلة وموضوع الخطاب", "bad"); return; }
    if (!(v.summary || "").trim()) { toast("اكتب ملخص الموضوع", "bad"); return; }
    if (folders.length && !v.folder_id) { toast("اختر المجلد", "bad"); return; }
    if (!main.files.length) { toast("اختر ملف الخطاب", "bad"); return; }
    const r = await api.upload("/letters/incoming", { ...v, start_processing: v.department_id ? "true" : "false",
      recipient_user_ids: toPeople.values(), cc_user_ids: ccPeople.values() }, { file: main.files[0], attachments: atts.files });
    toast(`تم تسجيل الوارد برقم ${r.letter_number}`, "ok");
    go("/letters/" + r.id);
  };
  return h("div", null,
    pageHead({ title: "تسجيل خطاب وارد", crumbs: [{ label: "الوارد", href: "/letters/incoming" }, { label: "تسجيل" }] }),
    h("div", { class: "col gap-12 form-flow" },
      card(null, form),
      card(null, h("div", null, h("div", { class: "step-title" }, icon("file"), "ملف الخطاب ", h("span", { class: "req" }, "*")), main)),
      h("div", { class: "row wrap" }, btn("حفظ", save, { kind: "primary", ic: "check" }), linkBtn("إلغاء", "/letters/incoming", { kind: "ghost" }))));
}

// ------------------------------------------------------------ new outgoing
// Outgoing number = issuer code + sequence - entity code - date (e.g. ب99-هـ50-260908), generated from the choices below.
export async function newOutgoing(_, query) {
  const internal = query.internal === "1";
  const [units, levels, types, corrs, ents, entCats, folders, cats] = await Promise.all([lk.units(), lk.levels(), lk.docTypes(),
    lk.correspondents().catch(() => []), lk.entities().catch(() => []), lk.entityCategories().catch(() => []),
    lk.folders().catch(() => []), lk.categories().catch(() => [])]);
  const outTypes = types.filter(t => t.is_active && (t.applies_to || []).includes(internal ? "internal" : "outgoing"));
  let reply = null;
  if (query.reply_to) { try { reply = await api.get("/letters/" + query.reply_to); } catch { reply = null; } }
  const canRegister = can("system.full_access") && !internal;  // only the Executive Director (Super Admin) sends directly
  let mode = canRegister ? "now" : "draft";
  const file = dropzone({ label: "اسحب ملف الخطاب هنا أو اضغط للاختيار" });
  const fileTitle = h("span", null, "ملف الخطاب");
  const fileReq = h("span", { class: "req" }, "*");

  const corrSel = select("correspondent_id", [["", "اختر المُصدِر"], ...corrs.map(c => [c.id, `${c.code} — ${c.name}${c.title ? ` (${c.title})` : ""}`])], "", { required: true });
  const ent = entityPicker(ents, entCats);
  const dateIn = input("letter_date", { type: "date", value: new Date().toISOString().slice(0, 10) });
  const numberIn = input("letter_number", { placeholder: "اتركه فارغًا للتوليد التلقائي" });
  const numberField = field("رقم الصادر (اختياري — يتولّد تلقائيًا)", numberIn);
  const preview = h("b", { class: "mono", dir: "auto" }, "—");
  const refresh = debounce(async () => {
    if (!corrSel.value || !ent.sel.value) { preview.textContent = "—"; return; }
    try { const r = await api.get("/registry/preview-code", { correspondent_id: corrSel.value, entity_id: ent.sel.value, on: dateIn.value || undefined }); preview.textContent = r.code; }
    catch { preview.textContent = "—"; }
  }, 120);
  [corrSel, ent.sel, dateIn].forEach(x => x.addEventListener("change", refresh));
  const codeNote = h("div", { class: "note info span-2" },
    h("div", null, "رقم الصادر يتولّد تلقائيًا بالصيغة: رمز المُصدِر + تسلسل الخطاب + كود الجهة + تاريخ الإصدار."),
    h("div", { class: "mt-6" }, "الرقم المتوقع: ", preview));
  const modeHint = h("span", { class: "small muted" });
  const segBtns = [["now", "خطاب موقّع — تسجيل الآن"], ["draft", "مسودة — مراجعة واعتماد أولًا"]].map(([v, l]) =>
    h("button", { type: "button", onclick: () => setMode(v) }, l));
  const setMode = m => {
    mode = m;
    segBtns.forEach((b, i) => b.classList.toggle("on", ["now", "draft"][i] === m));
    numberField.classList.toggle("hidden", m !== "now");
    fileTitle.textContent = m === "now" ? "ملف الخطاب" : "مسودة الخطاب (يمكن رفعها لاحقًا)";
    fileReq.classList.toggle("hidden", m !== "now");
    modeHint.textContent = m === "now" ? "يُمنح الرقم فور الحفظ ويُنشأ الغلاف الخارجي." : "يُرسل للمدير التنفيذي للموافقة على الإرسال، ويُمنح الرقم تلقائيًا عند الموافقة.";
  };

  const recipient = internal
    ? field("إلى أي إدارة؟", select("recipient_unit_id", [["", "اختر"], ...units.map(u => [u.id, u.name])], ""), { required: true })
    : null;
  const form = h("form", { class: "col gap-16" },
    h("div", { class: "form-grid" },
      internal ? null : field("المُصدِر/الموقّع (الرمز)", corrSel, { required: true }),
      internal ? null : field("الجهة المُخاطَبة", ent.el, { required: true }),
      internal ? null : codeNote,
      recipient,
      field("موضوع الخطاب", input("subject", { required: true, placeholder: "موضوع/عنوان الخطاب", value: reply ? "رد على: " + reply.subject : "" }), { required: true, span2: true }),
      internal ? null : numberField,
      field("تاريخ الخطاب", dateIn),
      folderField(folders),
      categoryField(cats),
      field("ملخص الموضوع", textarea("summary", { rows: 2, required: true, placeholder: "ملخص قصير للمضمون — يُطبع في الغلاف" }), { required: true, span2: true })),
    h("details", { class: "more" }, h("summary", null, "خيارات إضافية (اختياري)"),
      h("div", { class: "form-grid" },
        field("درجة السرية", select("confidentiality_level_id", levels.map(l => [l.id, l.name_ar]), reply && reply.confidentiality ? reply.confidentiality.id : (levels.find(l => l.code === "internal") || {}).id)),
        field("درجة الأهمية", select("priority", Object.entries(L.priority), "normal")),
        field(internal ? "اسم المستلم" : "اسم المخاطَب (إن اختلف عن المفوّض)", input("contact_name", { value: reply ? reply.contact_name || "" : "" })),
        field("الإدارة المُصدرة", select("department_id", [["", "إدارتي"], ...units.map(u => [u.id, u.name])], "")),
        field("نوع المستند", select("document_type_id", outTypes.map(t => [t.id, t.name_ar]), (outTypes.find(t => t.code === (internal ? "internal_letter" : "outgoing_letter")) || {}).id)),
        internal ? null : field("طريقة الإرسال", select("sending_method", SEND, "hand")),
        h("div", { class: "span-2" }, checkbox("requires_executive", "يحتاج اعتماد المدير التنفيذي (للمسودات)")))));
  const save = async () => {
    const v = formValues(form);
    if (!internal && (!v.correspondent_id || !v.addressed_entity_id)) { toast("اختر المُصدِر والجهة المُخاطَبة", "bad"); return; }
    if (internal && !v.recipient_unit_id) { toast("اختر الإدارة المستلمة", "bad"); return; }
    if (!v.subject) { toast("أدخل موضوع الخطاب", "bad"); return; }
    if (!(v.summary || "").trim()) { toast("اكتب ملخص الموضوع", "bad"); return; }
    if (folders.length && !v.folder_id) { toast("اختر المجلد", "bad"); return; }
    if (mode === "now" && !file.files.length) { toast("اختر ملف الخطاب", "bad"); return; }
    const fields = { ...v, direction: internal ? "internal" : "outgoing", recipient_type: internal ? "internal" : "external",
      related_incoming_id: reply ? reply.id : "", register_now: mode === "now" ? "true" : "false" };
    if (mode !== "now") delete fields.letter_number;
    const r = await api.upload("/letters/outgoing", fields, { file: file.files[0] });
    if (r.letter_number) { toast(`تم تسجيل الصادر برقم ${r.letter_number}`, "ok"); go("/letters/" + r.id); }
    else { toast(`أُرسل الخطاب للمدير التنفيذي للموافقة — الطلب ${r.request_number}`, "ok"); go("/letters/" + r.id); }
  };
  setMode(mode);
  return h("div", null,
    pageHead({ title: internal ? "خطاب داخلي جديد" : "تسجيل خطاب صادر", crumbs: [{ label: internal ? "الداخلي" : "الصادر", href: internal ? "/letters/internal" : "/letters/outgoing" }, { label: "جديد" }] }),
    reply ? h("div", { class: "note info mb-12" }, icon("reply"), ` رد على الوارد ${reply.letter_number}: ${reply.subject}`) : null,
    !internal && (!corrs.length || !ents.length) ? h("div", { class: "note warn mb-12" }, icon("alert"), " لم تُضَف رموز الصادر أو الجهات المُخاطَبة بعد — ",
      can("registry.manage") ? h("a", { href: "#/registry" }, "أضِفها من هنا") : "اطلب من مدير الأرشيف إضافتها") : null,
    h("div", { class: "col gap-12 form-flow" },
      canRegister ? h("div", { class: "row wrap" }, h("div", { class: "segmented" }, segBtns), modeHint) : null,
      card(null, form),
      card(null, h("div", null, h("div", { class: "step-title" }, icon("file"), fileTitle, " ", fileReq), file)),
      h("div", { class: "row wrap" }, btn("حفظ", save, { kind: "primary", ic: "check" }), linkBtn("إلغاء", internal ? "/letters/internal" : "/letters/outgoing", { kind: "ghost" }))));
}

// ------------------------------------------------------------ letter page
export async function detail({ id }) {
  const wrap = h("div");
  const reload = () => section(wrap, async () => {
    const l = await api.get("/letters/" + id);
    const page = build(l, reload);
    if (l.request) {  // the workflow of this letter, right on its page
      const box = h("div", { class: "mb-12" });
      page.insertBefore(box, page.children[1] || null);
      Promise.all([api.get("/requests/" + l.request.id), import("./requests.js")]).then(([r, m]) => {
        replace(box, card("مسار الخطاب", processBar(r.process, { under: m.nowStrip(r) }),
          { actions: [linkBtn(r.my_active_stages.length ? "اتخذ الإجراء المطلوب" : "صفحة الطلب", "/requests/" + r.id, { small: true, kind: r.my_active_stages.length ? "primary" : "ghost" })] }));
      }).catch(() => box.remove());
    }
    return page;
  });
  await reload();
  return wrap;
}

async function forwardDialog(l, reload) {
  const users = (await lk.users()).filter(u => u.id !== (session.me && session.me.user.id));
  const pp = peoplePicker(users);
  const role = select("role", [["to", "للتنفيذ / الإفادة"], ["cc", "للعلم"], ["follow_up", "للمتابعة"]], "to");
  const note = textarea("note", { rows: 2, placeholder: "ماذا تريد منهم؟" });
  const m = modal({ title: "تحويل الخطاب", body: h("div", { class: "col" }, field("إلى", pp, { required: true }), field("الغرض", role), field("ملاحظة", note),
    h("div", { class: "tiny muted" }, "يظهر الخطاب في صندوق «واردة إليّ» لكل منهم مع إشعار، ويُحفظ سجل التحويل كاملًا.")),
  footer: [btn("إلغاء", () => m.close()), btn("تحويل", async () => {
    if (!pp.values().length) { toast("اختر مستلمًا واحدًا على الأقل", "bad"); return; }
    await api.post(`/letters/${l.id}/forward`, { user_ids: pp.values(), role: role.value, note: note.value.trim() || null });
    m.close(); toast("تم التحويل", "ok"); reload();
  }, { kind: "primary", ic: "forward" })] });
}

function routingCard(l) {
  if (!l.recipients || !l.recipients.length) return null;
  const st = { active: ["info", "لديه"], forwarded: ["", "حوّله"], done: ["ok", "أنهاه"] };
  return card("مسار التوجيه داخل التحالف", h("ol", { class: "route-list" }, l.recipients.map(r => h("li", null,
    h("div", { class: "row wrap gap-6" }, h("b", null, r.user || r.unit || "—"), h("span", { class: "badge" }, r.role_label),
      h("span", { class: ["badge", (st[r.status] || [""])[0]] }, (st[r.status] || [, r.status])[1]),
      r.read_at ? h("span", { class: "tiny muted" }, "اطّلع " + dt(r.read_at)) : h("span", { class: "tiny muted" }, "لم يطّلع بعد")),
    h("div", { class: "tiny muted" }, `${r.routed_by ? "من " + r.routed_by + " — " : ""}${dt(r.routed_at)}`), r.note ? h("div", { class: "small" }, r.note) : null))));
}

function build(l, reload) {
  const inc = l.direction === "incoming";
  if (l.my_recipient && !l.my_recipient.read_at) api.post(`/letters/${l.id}/read`).catch(() => {});
  const actions = [
    l.my_recipient ? btn("أنهيت ما يخصني", async () => { await api.post(`/letters/${l.id}/done`); toast("تم", "ok"); reload(); }, { kind: "primary", ic: "check" }) : null,
    l.can_forward ? btn("تحويل", () => forwardDialog(l, reload), { ic: "forward" }) : null,
    linkBtn("الغلاف الخارجي", `/letters/${l.id}/cover`, { ic: "printer" }),
    linkBtn("المستند", "/documents/" + l.document_id, { ic: "file" }),
    l.request ? linkBtn("صفحة الطلب", "/requests/" + l.request.id, { ic: "req" }) : null,
    inc && canAny("letters.outgoing.create", "letters.prepare_draft") ? linkBtn("إنشاء رد صادر", `/letters/new/outgoing?reply_to=${l.id}`, { ic: "reply" }) : null,
    !inc && l.can.issue && !l.letter_number && l.active_stage && l.active_stage.kind === "issuance" ? btn("إصدار رسمي ومنح رقم", async () => {
      if (!(await confirmDialog("سيتم منح رقم الصادر واعتماد النسخة الحالية كنسخة رسمية وتثبيتها (لا يمكن تعديلها بعد ذلك).", { title: "الإصدار الرسمي", ok: "إصدار" }))) return;
      const r = await api.post(`/letters/${l.id}/issue`); toast(`صدر الخطاب برقم ${r.letter_number}`, "ok"); reload();
    }, { kind: "primary", ic: "stamp" }) : null,
    l.can.dispatch ? linkBtn("الإرسال والتسليم", "/dispatch", { ic: "truck" }) : null,
  ];
  const info = card("بيانات الخطاب", h("div", { class: "grid g-2" },
    dl([[inc ? "رقم الوارد" : "رقم الصادر", h("span", { class: "mono bold", dir: "auto" }, l.letter_number || "يُمنح عند الإصدار الرسمي")],
      [inc ? "الموجّه إليه" : "المُصدِر/الموقّع", l.correspondent ? `${inc ? "" : l.correspondent.code + " — "}${l.correspondent.name}${l.correspondent.title ? ` (${l.correspondent.title})` : ""}` : null],
      inc ? null : ["الجهة المُخاطَبة", l.addressed_entity ? `${l.addressed_entity.code} — ${l.addressed_entity.name}` : null],
      ["المجلد", l.folder ? l.folder.name : null], ["التصنيف", l.category ? l.category.name : null],
      ["معرّف المستند", h("span", { class: "mono" }, l.doc_code)],
      ["نوع الموضوع", l.subject_type], ["نوع المستند", l.document_type], [inc ? "الجهة المرسلة" : "الجهة المرسل إليها", l.external_entity || (l.recipient_unit && l.recipient_unit.name)],
      [inc ? "المرسل" : "المستلم", l.contact_name], ["رقم الجهة المرجعي", l.external_ref_number ? h("span", { class: "mono" }, l.external_ref_number) : null],
      ["تاريخ الخطاب", l.letter_date ? date(l.letter_date) : null]]),
    dl([[inc ? "الإدارة المستلمة" : "الإدارة المُصدرة", l.department && l.department.name], ["المسؤول", l.responsible && l.responsible.name], ["درجة السرية", levelBadge(l.confidentiality)],
      ["الأهمية", priority(l.priority)], [inc ? "طريقة الاستلام" : "طريقة الإرسال", L.method[inc ? l.receipt_method : l.sending_method]], ["مقر الاستلام", l.receiving_branch],
      ["عدد المرفقات / الصفحات", `${l.attachments_count} / ${l.pages_count || "—"}`], ["الموعد النهائي", l.deadline ? date(l.deadline) : null]])));
  const people = card("المسؤوليات", dl([
    inc ? ["سجّله", l.people.created_by] : ["أعدّه", l.people.prepared_by], inc ? ["استلمه", l.people.received_by_user_id] : ["راجعه", l.people.reviewed_by],
    inc ? null : ["اعتمده", l.people.approved_by], inc ? null : ["أصدره", l.people.issued_by], ["تاريخ القيد", dt(l.registered_at)], inc ? null : ["تاريخ الإصدار", l.issue_date ? dt(l.issue_date) : null],
  ].filter(Boolean)));
  const text = (l.summary || l.required_action) ? card("الملخص والإجراء المطلوب", h("div", null, l.summary ? h("p", { style: { whiteSpace: "pre-wrap" } }, l.summary) : null,
    l.required_action ? h("div", { class: "note warn" }, h("b", null, "الإجراء المطلوب: "), l.required_action) : null)) : null;
  const disp = card("الإرسال والتسليم", l.dispatches.length ? table({ rows: l.dispatches, columns: [
    { label: "المحاولة", render: d => d.attempt_no }, { label: "الطريقة", render: d => L.method[d.method] }, { label: "الحالة", render: d => badge(d.status) },
    { label: "الإرسال", render: d => d.sent_at ? `${dt(d.sent_at)} — ${d.sent_by_name || ""}` : null },
    { label: "إثبات الاستلام", render: d => d.delivery ? h("div", { class: "small" }, d.delivery.received_by_name, d.delivery.recipient_reference_no ? h("div", { class: "mono" }, "رقم الوارد لدى الجهة: " + d.delivery.recipient_reference_no) : null, d.delivery.evidence_document_id ? h("a", { href: "#/documents/" + d.delivery.evidence_document_id }, "الإيصال") : null) : null },
    { label: "سبب الفشل", render: d => d.failure_reason },
  ] }) : empty(inc ? "خطاب وارد" : "لم يُرسل بعد", inc ? "" : "يُرسل بعد الإصدار الرسمي"));
  const rel_ = [];
  if (l.related_incoming) rel_.push(h("a", { href: "#/letters/" + l.related_incoming.id, class: "row" }, icon("reply"), "رد على الوارد ", h("span", { class: "mono" }, l.related_incoming.letter_number)));
  l.replies.forEach(r => rel_.push(h("a", { href: "#/letters/" + r.id, class: "row" }, icon("send"), "رد صادر ", h("span", { class: "mono" }, r.letter_number || "مسودة"), badge(r.status))));
  l.attachments.forEach(a => rel_.push(h("a", { href: "#/documents/" + a.id, class: "row" }, icon("file"), h("span", { class: "mono" }, a.doc_code), " ", a.title)));
  return h("div", null,
    pageHead({ title: l.subject, sub: h("span", { class: "row wrap" }, h("span", { class: "badge brand" }, L.direction[l.direction]), badge(l.status), badge(l.archive_status), l.active_stage ? h("span", { class: "badge info" }, "المرحلة: " + l.active_stage.name_ar) : null),
      crumbs: [{ label: inc ? "الوارد" : "الصادر", href: inc ? "/letters/incoming" : "/letters/outgoing" }, { label: l.letter_number || l.doc_code }], actions }),
    h("div", { class: "grid g-side" }, h("div", null, info, text ? h("div", { class: "mt-12" }, text) : null, h("div", { class: "mt-12" }, disp)),
      h("div", { class: "col gap-12" }, routingCard(l), people, rel_.length ? card("مرتبطات", h("div", { class: "col" }, rel_)) : null,
        card("صلاحياتك على المستند", h("div", { class: "row wrap" }, Object.entries(l.document_permissions).filter(([, v]) => v).map(([k]) => h("span", { class: "chip" }, L.actions[k] || k)))))));
}

// ------------------------------------------------------------ cover sheet
export async function cover({ id }) {
  const wrap = h("div");
  const load = () => section(wrap, async () => {
    const c = await api.get(`/letters/${id}/cover`);
    return coverView(c, { back: "/letters/" + id, regenerate: can("letters.cover.generate") ? async () => {
      const notes = await confirmDialog("إعادة إنشاء الغلاف بأحدث البيانات (يُحتفظ بالمراجعة السابقة).", { title: "إعادة إنشاء الغلاف", ok: "إنشاء", reason: true, reasonLabel: "ملاحظات إدارية (اختياري)", reasonRequired: false });
      if (notes === false) return;
      await api.post(`/letters/${id}/cover`, { admin_notes: notes || null }); toast("تم إنشاء مراجعة جديدة للغلاف", "ok"); load();
    } : null });
  });
  await load();
  return wrap;
}

export function coverView(c, { back, regenerate } = {}) {
  const s = c.snapshot, tpl = c.template || {}, f = new Set([...(tpl.fields || []), "letter_number", "issuer", "subject", "summary", "document_type", "routed_to", "responsible", "attachments_count"]);
  const lvl = s.confidentiality || {};
  const rowsDef = [
    ["letter_number", s.title === "غلاف مرفق" ? "مرفق بالخطاب رقم" : s.direction === "incoming" ? "رقم الوارد" : s.direction ? "رقم الصادر" : "رقم المستند", s.letter_number],
    ["issuer", "المُصدِر/الموقّع", s.issuer],
    ["doc_code", "معرّف المستند", s.letter_number && s.letter_number !== s.doc_code ? null : s.doc_code], ["registered_at", "تاريخ ووقت التسجيل", dt(s.registered_at)], ["letter_date", "تاريخ الخطاب", s.letter_date ? date(s.letter_date) : null],
    ["source", "جهة الوارد / المصدر", s.source], ["recipient", "الجهة المستقبلة", s.recipient], ["department", "الإدارة المختصة", s.department], ["routed_to", "موجّه إلى", s.routed_to], ["responsible", "الموظف المسؤول", s.responsible],
    ["document_type", "نوع المستند", (s.document_type || "") + (s.subject_type ? ` — ${s.subject_type}` : "")], ["subject", "الموضوع", s.subject], ["summary", "ملخص الموضوع", s.summary || "—"],
    ["confidentiality", "درجة السرية", lvl.name_ar], ["priority", "درجة الأهمية", L.priority[s.priority]], ["attachments_count", "عدد المرفقات", s.attachments_count],
    ["pages_count", "عدد الصفحات", s.pages_count], ["receipt_method", s.direction === "incoming" ? "طريقة الاستلام" : "طريقة الإرسال", L.method[s.receipt_method]],
    ["receiving_branch", "المقر", s.receiving_branch], ["external_ref", "رقم الجهة المرجعي", s.external_ref], ["required_action", "الإجراء المطلوب", s.required_action],
    ["registered_by", "سجّله", s.registered_by], ["admin_notes", "ملاحظات إدارية", s.admin_notes],
  ].filter(([k, , v]) => f.has(k) && v !== null && v !== undefined && v !== "")
    // outgoing: no code, no issuer symbol, no entity and no other reference numbers on the outer cover
    .filter(([k]) => !(s.sealed || s.direction === "outgoing") || !["letter_number", "issuer", "doc_code", "source", "recipient", "routed_to", "external_ref"].includes(k));
  const sealed = !!(s.sealed || s.direction === "outgoing");
  const sheet = h("div", { class: "cover-sheet", style: { "--cv-accent": tpl.accent || "#106B62" } },
    // With the official logo (which already carries the name) the text name is not repeated.
    h("div", { class: "hdr" },
      tpl.show_logo !== false && c.has_logo
        ? h("img", { class: "logo", src: "/api/v1/public/logo", alt: s.org_name || "" })
        : h("div", null, h("div", { class: "org" }, s.org_name), s.org_name_en ? h("div", { class: "org-en" }, s.org_name_en) : null),
      (tpl.header_lines || []).length ? h("div", { class: "small", style: { textAlign: "end" } }, tpl.header_lines.map(x => h("div", null, x))) : null),
    h("div", { class: "title" }, s.title || "غلاف مستند"),
    h("table", null, h("tbody", null, rowsDef.map(([key, k, v]) => h("tr", { class: key === "letter_number" ? "cv-num" : null }, h("td", { class: "k" }, k), h("td", { dir: key === "letter_number" ? "auto" : null }, String(v)))))),
    h("div", { class: "codes" },
      tpl.show_barcode !== false ? h("div", { style: { textAlign: "center" } }, trustedSvg(c.barcode_svg),
        sealed ? null : h("div", { class: "mono", dir: "auto", style: { fontSize: "9pt", fontWeight: 700 } }, s.letter_number || s.doc_code)) : null,
      tpl.show_qr !== false ? h("div", { style: { textAlign: "center" } }, trustedSvg(c.qr_svg), h("div", { style: { fontSize: "8.5pt" } }, sealed ? "رمز الأرشفة" : "امسح للتحقق من التسجيل")) : null),
    h("div", { class: "foot" }, tpl.footer_note || "", sealed ? null : h("div", { class: "mono", style: { fontSize: "8pt", marginTop: "4px" } }, `${c.cover_no} · مراجعة ${c.revision}`)));
  return h("div", null,
    h("div", { class: "no-print" }, pageHead({ title: "الغلاف الخارجي", sub: "ورقة تعريفية فقط — لا تحتوي على محتوى الخطاب ولا تمنح حق الاطلاع عليه", crumbs: back ? [{ label: "رجوع", href: back }] : [],
      actions: [regenerate ? btn("إعادة الإنشاء", regenerate, { ic: "refresh" }) : null, btn("طباعة", async () => { window.print(); try { await api.post(`/letters/covers/${c.id}/printed`); } catch { /* audit best-effort */ } }, { kind: "primary", ic: "printer" })] }),
      h("div", { class: "note lock mb-12" }, icon("lock"), sealed
        ? " غلاف الصادر لا يُظهر رقم الصادر ولا رمز المُصدِر أو الجهة؛ الرقم مطبوع داخل الخطاب، ورمز QR والباركود يحملانه فقط."
        : " مبدأ الفصل: الغلاف ≠ المستند الأصلي. رمز QR يفتح صفحة تحقق عامة لا تعرض المحتوى، ولا يحتوي على أي رمز دخول أو رابط مباشر للملف."),
      h("div", { class: "small muted mb-12" }, `رقم الغلاف ${c.cover_no} — مراجعة ${c.revision} — أنشئ ${dt(c.generated_at)} — طُبع ${c.print_count} مرة`)),
    sheet);
}
