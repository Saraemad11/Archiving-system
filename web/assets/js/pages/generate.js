// «إنشاء مستند من قالب» — same screens, fields and rules as the previous archive system's /generate page:
// pick the type first (خطاب خارجي / قرار داخلي / تقرير), then its form; the document is produced on the alliance
// letterhead. Outgoing letters: the Executive Director (Super Admin) issues at once; anyone else's letter goes to him.
import { api } from "../core/api.js";
import { go, setQuery } from "../core/router.js";
import { can } from "../core/session.js";
import * as lk from "../core/lookups.js";
import { h, replace, icon, pageHead, card, btn, linkBtn, field, input, select, textarea, toast, debounce } from "../core/ui.js";

const TYPES = [
  { key: "external_letter", name: "خطاب خارجي", ic: "send", desc: "خطاب رسمي لجهة خارجية بترويسة التحالف — يتولّد رقم الصادر من رمز المُصدِر وكود الجهة والتاريخ" },
  { key: "internal_decision", name: "قرار داخلي", ic: "stamp", desc: "قرار برقم وسنة، أسانيد «بعد الاطلاع على» والمواد، وتوقيع المختص" },
  { key: "report", name: "تقرير", ic: "chart", desc: "تقرير داخلي أو خارجي: أولاً عام، ثانياً التفصيلات، ثالثاً الإجراءات أو المخرجات" },
];

export default async function generate(params, query) {
  if (query.internal === "1" || query.reply_to) {  // internal letter to a department / reply: the upload form
    const m = await import("./letters.js");
    return m.newOutgoing(params, query);
  }
  const t = TYPES.find(x => x.key === query.t);
  return t ? formPage(t) : chooser();
}

function chooser() {
  const direct = can("system.full_access");
  return h("div", { class: "gen-page" },
    pageHead({ title: "إنشاء مستند من قالب", sub: "اختر نوع المستند لتوليده مباشرة بترويسة التحالف الرسمية وحفظه في الأرشيف تلقائيًا.",
      crumbs: [{ label: "الصادر", href: "/letters/outgoing" }, { label: "جديد" }] }),
    h("div", { class: "gen-cards" }, TYPES.map((x, i) => h("button", { type: "button", class: "gen-card", style: { "--i": i },
      onclick: () => { setQuery({ t: x.key }); go(`/letters/new/outgoing?t=${x.key}`); } },
      h("span", { class: "gen-ic" }, icon(x.ic)), h("b", null, x.name), h("span", { class: "small muted" }, x.desc), h("span", { class: "gen-go" }, "ابدأ ‹")))),
    h("div", { class: ["note", direct ? "info" : "warn", "mt-16"] }, icon(direct ? "check" : "info"), " ",
      direct ? "بصفتك المدير التنفيذي: الخطاب الخارجي يصدر فور التوليد برقم الصادر."
        : "الخطاب الخارجي يُرسل للمدير التنفيذي للموافقة على إرساله، ويُمنح رقم الصادر تلقائيًا عند الموافقة."),
    h("div", { class: "row wrap gap-6 mt-12" }, h("span", { class: "small muted" }, "أو:"),
      linkBtn("تسجيل خطاب صادر جاهز (رفع ملف)", "/letters/new/upload", { small: true, kind: "ghost", ic: "upload" }),
      linkBtn("خطاب داخلي لإدارة", "/letters/new/outgoing?internal=1", { small: true, kind: "ghost", ic: "msg" })));
}

// a list of short texts (أسانيد إضافية / نقاط) with add/remove, as in the previous system
function listField(addLabel, placeholder) {
  const box = h("div", { class: "col gap-6" });
  const add = (v = "") => {
    const inp = input("", { value: v, placeholder });
    const row = h("div", { class: "row gap-6 list-row" }, inp, h("button", { type: "button", class: "icon-btn sm", title: "حذف", onclick: () => row.remove() }, icon("x")));
    box.append(row);
    inp.focus();
  };
  const el = h("div", { class: "col gap-6" }, box, h("div", null, btn(addLabel, () => add(), { small: true, kind: "ghost", ic: "plus" })));
  el.values = () => [...box.querySelectorAll("input")].map(i => i.value.trim()).filter(Boolean);
  return el;
}

async function formPage(t) {
  const [folders, cats, corrs, ents, entCats, levels] = await Promise.all([lk.folders().catch(() => []), lk.categories().catch(() => []),
    lk.correspondents().catch(() => []), lk.entities().catch(() => []), lk.entityCategories().catch(() => []), lk.levels().catch(() => [])]);
  const direct = can("system.full_access");
  const today = new Date().toISOString().slice(0, 10);
  const folderOpts = lk.folderOptions(folders);
  const v = {};  // named controls
  const F = (name, el) => (v[name] = el);
  const common = [
    field(t.key === "report" ? "موضوع التقرير" : "عنوان/موضوع المستند", F("title", input("title", { placeholder: "عنوان مختصر يُستخدم لحفظ المستند في الأرشيف" })), { required: true, span2: true }),
    folderOpts.length ? field("مجلد الحفظ", F("folder_id", select("folder_id", [["", "اختر مجلدًا"], ...folderOpts], "")), { required: true }) : null,
    field("التاريخ", F("doc_date", input("doc_date", { type: "date", value: today }))),
    field("التصنيف", F("category_id", select("category_id", [["", "اختياري"], ...cats.map(c => [c.id, c.name])], ""))),
    field("درجة السرية", F("confidentiality_level_id", select("confidentiality_level_id", levels.map(l => [l.id, l.name_ar]), (levels.find(l => l.code === "internal") || {}).id))),
  ];
  let specific = [], lists = {};
  const preview = h("b", { class: "mono", dir: "auto" }, "—");
  if (t.key === "external_letter") {
    const corrSel = F("correspondent_id", select("correspondent_id", [["", "اختر المُصدِر"], ...corrs.map(c => [c.id, `${c.code} — ${c.name}`])], ""));
    const entSel = F("addressed_entity_id", h("select", { class: "input", name: "addressed_entity_id" },
      h("option", { value: "" }, ents.length ? "اختر الجهة" : "لا توجد جهات — أضِفها من رموز الصادر والجهات"),
      entCats.map(c => { const list = ents.filter(e => e.category === c.key); return list.length ? h("optgroup", { label: c.label }, list.map(e => h("option", { value: e.id }, `${e.code} — ${e.name}`))) : null; })));
    const sName = F("sender_name", input("sender_name", { placeholder: "يُملأ تلقائيًا حسب المُصدِر" }));
    const sTitle = F("sender_title", input("sender_title", { placeholder: "يُملأ تلقائيًا حسب المُصدِر" }));
    corrSel.addEventListener("change", () => { const c = corrs.find(x => x.id === corrSel.value); if (c) { sName.value = c.name; sTitle.value = c.title || ""; } });
    const refresh = debounce(async () => {
      if (!corrSel.value || !entSel.value) { preview.textContent = "—"; return; }
      try { const r = await api.get("/registry/preview-code", { correspondent_id: corrSel.value, entity_id: entSel.value, on: v.doc_date.value || undefined }); preview.textContent = r.code; }
      catch { preview.textContent = "—"; }
    }, 120);
    [corrSel, entSel, v.doc_date].forEach(x => x.addEventListener("change", refresh));
    specific = [
      field("المُصدِر (رمز الصادر)", corrSel, { required: true }), field("الجهة المُخاطَبة", entSel, { required: true }),
      h("div", { class: "note info span-2" }, direct ? "رقم الصادر الذي سيُطبع على الخطاب: " : "رقم الصادر المتوقع (يُمنح عند موافقة المدير التنفيذي): ", preview),
      field("اسم المخاطَب (بعد «معالي السيد/»)", F("recipient_name", input("recipient_name", { placeholder: "مثال: أ.د. فلان الفلاني" }))),
      field("منصب المخاطَب", F("recipient_title", input("recipient_title", { placeholder: "مثال: وزير التضامن الاجتماعي" }))),
      field("سبب التحية الافتتاحية (نظرًا لـ...)", F("greeting_reason", input("greeting_reason", { placeholder: "مثال: ما نلمسه من دعم دائم لقضايا العمل الأهلي" })), { span2: true }),
      field("بالإشارة إلى...", F("reference_text", input("reference_text", { placeholder: "مثال: خطابكم رقم ... بتاريخ ..." })), { span2: true }),
      field("في إطار التعاون المشترك...", F("cooperation_context", input("cooperation_context", { placeholder: "مثال: برنامج دعم الأسر الأولى بالرعاية" })), { span2: true }),
      field("نرجو التكرم بـ...", F("request_body", textarea("request_body", { rows: 3, placeholder: "مضمون الطلب الأساسي في الخطاب" })), { required: true, span2: true }),
      field("اسم الموقّع", sName), field("صفة الموقّع", sTitle),
    ];
  } else if (t.key === "internal_decision") {
    lists.extra_legal_basis = listField("إضافة سند", "نص السند القانوني");
    const signer = F("signer_person", select("signer_person", [["", "يملأ الاسم والصفة تلقائيًا"], ...corrs.map(c => [c.id, `${c.code} — ${c.name}`])], ""));
    const n = F("signer_name", input("signer_name", { placeholder: "مثال: السفيرة / نبيلة مكرم" }));
    const ti = F("signer_title", input("signer_title", { placeholder: "مثال: رئيس الأمانة الفنية" }));
    signer.addEventListener("change", () => { const c = corrs.find(x => x.id === signer.value); if (c) { n.value = c.name; ti.value = c.title || ""; } });
    specific = [
      field("رقم القرار", F("decision_no", input("decision_no", { placeholder: "مثال: 12" })), { required: true }),
      field("السنة", F("decision_year", input("decision_year", { placeholder: String(new Date().getFullYear()) }))),
      field("أسانيد إضافية (بعد الاطلاع على...) — اختياري", lists.extra_legal_basis, { span2: true }),
      field("المادة الأولى", F("article1_text", textarea("article1_text", { rows: 2 })), { required: true, span2: true }),
      field("المادة الثانية", F("article2_text", textarea("article2_text", { rows: 2 })), { span2: true }),
      h("div", { class: "small muted span-2" }, "المادة الثالثة ثابتة: «على جميع الجهات المختصة تنفيذ هذا القرار كل فيما يخصه.»"),
      h("div", { class: "divider span-2" }, h("span", null, "الموقّع")),
      field("اختيار الموقّع (اختياري)", signer, { span2: true }), field("اسم الموقّع", n), field("صفة الموقّع", ti),
    ];
  } else {
    lists.section3_points = listField("إضافة نقطة", "نقطة/إجراء");
    const kind = F("report_kind", h("div", { class: "segmented" }));
    let kv = "internal";
    const drawKind = () => replace(kind, ...[["internal", "تقرير داخلي"], ["external", "تقرير خارجي"]].map(([k, l]) =>
      h("button", { type: "button", class: k === kv ? "on" : "", onclick: () => { kv = k; drawKind(); } }, l)));
    drawKind();
    specific = [
      field("نوع التقرير", kind, { span2: true }),
      field("أولاً: عام", F("section1_text", textarea("section1_text", { rows: 3, placeholder: "مقدمة عامة عن موضوع التقرير" })), { required: true, span2: true }),
      field("ثانياً: التفصيلات", F("section2_text", textarea("section2_text", { rows: 4, placeholder: "تفاصيل الموضوع" })), { required: true, span2: true }),
      field("ثالثاً: الإجراءات أو المخرجات (نقاط)", lists.section3_points, { span2: true }),
    ];
    v.report_kind = { get value() { return kv; } };
  }
  const form = h("form", { class: "form-grid gen-form" }, ...common, h("div", { class: "divider span-2" }, h("span", null, "بيانات المستند")), ...specific);
  const val = k => (v[k] && v[k].value !== undefined ? String(v[k].value).trim() : "");
  const save = async () => {
    const need = [["title", "العنوان"]];
    if (folderOpts.length) need.push(["folder_id", "مجلد الحفظ"]);
    if (t.key === "external_letter") need.push(["correspondent_id", "المُصدِر"], ["addressed_entity_id", "الجهة المُخاطَبة"], ["request_body", "«نرجو التكرم بـ...»"]);
    if (t.key === "internal_decision") need.push(["decision_no", "رقم القرار"], ["article1_text", "المادة الأولى"]);
    if (t.key === "report") need.push(["section1_text", "«أولاً: عام»"], ["section2_text", "«ثانياً: التفصيلات»"]);
    const miss = need.filter(([k]) => !val(k));
    if (miss.length) { toast("مطلوب: " + miss.map(x => x[1]).join("، "), "bad"); const el = v[miss[0][0]]; if (el && el.focus) el.focus(); return; }
    const body = { template_key: t.key };
    for (const k of Object.keys(v)) { const x = val(k); if (x) body[k] = x; }
    for (const [k, el] of Object.entries(lists)) body[k] = el.values();
    const r = await api.post("/letters/generate", body);
    if (r.kind === "letter") { toast(`صدر الخطاب برقم ${r.letter_number}`, "ok"); go("/letters/" + r.id); }
    else if (r.kind === "request") { toast(`أُرسل الخطاب للمدير التنفيذي للموافقة — الطلب ${r.request_number}`, "ok"); go("/letters/" + r.id); }
    else { toast("تم توليد المستند بنجاح", "ok"); go("/documents/" + r.id); }
  };
  return h("div", { class: "gen-page" },
    h("div", { class: "page-head" }, h("div", { class: "row wrap gap-6 grow" }, linkBtn("القوالب", "/letters/new/outgoing", { kind: "ghost", ic: "chev" }),
      h("h1", { class: "gen-title" }, h("span", { class: "gen-ic sm" }, icon(t.ic)), t.name)),
      btn(t.key === "external_letter" && !direct ? "توليد وإرسال للموافقة" : "توليد وحفظ", save, { kind: "primary", ic: "check" })),
    card(null, form, { cls: "gen-form-card" }),
    h("div", { class: "row wrap mt-12" }, btn(t.key === "external_letter" && !direct ? "توليد وإرسال للموافقة" : "توليد وحفظ", save, { kind: "primary", ic: "check" }),
      linkBtn("إلغاء", "/letters/new/outgoing", { kind: "ghost" })));
}
