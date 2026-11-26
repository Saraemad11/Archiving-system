// Archive center, document upload, document page (metadata, versions, secure viewer, access), document cover.
import { api } from "../core/api.js";
import { go, setQuery } from "../core/router.js";
import { can } from "../core/session.js";
import * as lk from "../core/lookups.js";
import { dt, date, rel, bytes, L } from "../core/fmt.js";
import {
  h, replace, icon, pageHead, card, table, pager, badge, levelBadge, btn, linkBtn, field, input, select, textarea, checkbox, formValues,
  dropzone, modal, confirmDialog, toast, toastErr, section, empty, dl, debounce, tabs, timeline,
} from "../core/ui.js";
import { coverView } from "./letters.js";

export async function archive(_, query) {
  const [types, levels, units] = await Promise.all([lk.docTypes(), lk.levels(), lk.units()]);
  const state = { q: query.q || "", type_id: query.type_id || "", level_id: query.level_id || "", department_id: query.department_id || "", status: query.status || "",
    source: query.source || "", date_from: query.date_from || "", date_to: query.date_to || "", party: query.party || "", content: query.content === "1", page: +query.page || 1, view: query.view || "table" };
  const body = h("div");
  const load = () => section(body, async () => {
    setQuery({ ...state, content: state.content ? "1" : "", page: state.page > 1 ? state.page : "" });
    const r = await api.get("/documents", { ...state, view: undefined, content: state.content || undefined, size: state.view === "grid" ? 24 : 25 });
    const content = state.view === "grid"
      ? (r.items.length ? h("div", { class: "grid g-4", style: { padding: "14px" } }, r.items.map(d => h("a", { class: "card", href: "#/documents/" + d.id, style: { padding: "12px", color: "inherit" } },
        h("div", { class: "row between" }, h("span", { class: "mono tiny" }, d.doc_code), levelBadge(d.confidentiality)),
        h("div", { class: "row mt-8", style: { alignItems: "flex-start" } }, icon(d.source === "incoming" ? "inbox" : d.source === "outgoing" ? "send" : "file"), h("div", { class: "bold small grow" }, d.title)),
        h("div", { class: "row between mt-8" }, h("span", { class: "tiny muted" }, d.document_type && d.document_type.name_ar), badge(d.status)),
        h("div", { class: "tiny faint mt-8" }, (d.department && d.department.name) || "", " · ", date(d.created_at))))) : empty("لا توجد مستندات ضمن نطاق صلاحياتك"))
      : table({ rows: r.items, onRow: d => go("/documents/" + d.id), emptyText: "لا توجد مستندات ضمن نطاق صلاحياتك", columns: [
        { label: "المعرّف", render: d => h("span", { class: "mono" }, d.doc_code) },
        { label: "العنوان", render: d => h("a", { href: "#/documents/" + d.id, class: "bold" }, d.title) },
        { label: "النوع", render: d => d.document_type && d.document_type.name_ar },
        { label: "المصدر", render: d => L.source[d.source] || d.source },
        { label: "الإدارة", render: d => d.department && d.department.name },
        { label: "السرية", render: d => levelBadge(d.confidentiality) },
        { label: "الحالة", render: d => badge(d.status) },
        { label: "التاريخ", render: d => h("span", { class: "small" }, date(d.created_at)) },
      ] });
    return h("div", null, content, pager(r, p => { state.page = p; load(); }));
  });
  const q = input("q", { placeholder: "بحث بالمعرّف، رقم الوارد/الصادر، رقم الأرشيف، رمز QR، العنوان", value: state.q, style: { minWidth: "320px" } });
  q.addEventListener("input", debounce(() => { state.q = q.value.trim(); state.page = 1; load(); }));
  const ch = (name, opts, val) => select(name, opts, val, { onchange: e => { state[name] = e.target.value; state.page = 1; load(); } });
  const party = input("party", { placeholder: "المرسل / المستلم", value: state.party });
  party.addEventListener("input", debounce(() => { state.party = party.value.trim(); load(); }));
  const df = input("date_from", { type: "date", value: state.date_from, onchange: e => { state.date_from = e.target.value; load(); } });
  const dtto = input("date_to", { type: "date", value: state.date_to, onchange: e => { state.date_to = e.target.value; load(); } });
  const cont = checkbox("content", "البحث داخل النص (للمستندات المصرح لك بفتحها)", state.content);
  cont.querySelector("input").addEventListener("change", e => { state.content = e.target.checked; load(); });
  const viewSeg = h("div", { class: "segmented" }, [["table", "جدول"], ["grid", "بطاقات"]].map(([v, l]) => h("button", { type: "button", class: state.view === v ? "on" : "", onclick: e => { state.view = v; e.target.parentNode.querySelectorAll("button").forEach(b => b.classList.toggle("on", b === e.target)); load(); } }, l)));
  load();
  return h("div", null,
    pageHead({ title: "مركز الأرشيف", sub: "أرشيف مركزي مشفّر — نتائج البحث تعرض فقط ما تسمح به صلاحياتك ودرجة السرية", actions: [viewSeg, can("archive.upload") ? linkBtn("رفع مستند", "/documents/new", { kind: "primary", ic: "upload" }) : null] }),
    card(null, h("div", { class: "col" }, h("div", { class: "filters" }, q, ch("type_id", [["", "كل الأنواع"], ...types.map(t => [t.id, t.name_ar])], state.type_id),
      ch("level_id", [["", "كل درجات السرية"], ...levels.map(l => [l.id, l.name_ar])], state.level_id),
      ch("department_id", [["", "كل الإدارات"], ...units.map(u => [u.id, u.name])], state.department_id),
      ch("source", [["", "كل المصادر"], ...Object.entries(L.source)], state.source),
      ch("status", [["", "الحالة (غير المتلف)"], ...["draft", "registered", "under_review", "official", "archived", "disposed"].map(s => [s, L.status[s][0]])], state.status)),
      h("div", { class: "filters" }, party, h("span", { class: "small muted" }, "من"), df, h("span", { class: "small muted" }, "إلى"), dtto, cont))),
    h("div", { class: "card mt-12" }, body));
}

export async function upload(_, query) {
  const [types, levels, units, folders, cats] = await Promise.all([lk.docTypes(), lk.levels(), lk.units(),
    lk.folders().catch(() => []), lk.categories().catch(() => [])]);
  const folderOpts = lk.folderOptions(folders);
  const active = types.filter(t => t.is_active);
  const typeSel = select("document_type_id", active.map(t => [t.id, t.name_ar]), (active.find(t => t.code === "administrative") || active[0]).id);
  const custom = h("div", { class: "form-grid span-2" });
  const drawCustom = () => {
    const t = active.find(x => x.id === typeSel.value);
    replace(custom, (t.fields_schema || []).map(f => field(f.label_ar, f.type === "select" ? select("cf_" + f.key, (f.options || []).map(o => [o, o]), "") : input("cf_" + f.key, { type: f.type === "number" ? "number" : f.type === "date" ? "date" : "text" }), { required: f.required })));
  };
  typeSel.addEventListener("change", drawCustom); drawCustom();
  const file = dropzone({ label: "الملف — اسحب أو اختر أو صوّر بالكاميرا", capture: "environment" });
  // same fields as the previous archive system (title, folder, category, reference no., date, notes) + type/secrecy/owner
  const form = h("form", { class: "form-grid" }, field("العنوان", input("title"), { required: true, span2: true }),
    folderOpts.length ? field("المجلد", select("folder_id", [["", "اختر مجلد الحفظ"], ...folderOpts], ""), { required: true }) : null,
    field("التصنيف", select("category_id", [["", "اختر تصنيفًا (اختياري)"], ...cats.map(c => [c.id, c.name])], "")),
    field("الرقم المرجعي", input("reference_no")), field("تاريخ المستند", input("doc_date", { type: "date" })),
    field("نوع المستند", typeSel, { required: true }),
    field("درجة السرية", select("confidentiality_level_id", [["", "الافتراضية لنوع المستند"], ...levels.map(l => [l.id, l.name_ar])], "")),
    field("الإدارة المالكة", select("department_id", [["", "—"], ...units.map(u => [u.id, u.name])], "")),
    field("الملاحظات / الملخص", textarea("summary", { rows: 3 }), { span2: true }), custom);
  const bar = h("div", { class: "progress hidden" }, h("i", { style: { width: "0%" } }));
  const progress = f => { bar.classList.remove("hidden"); bar.firstChild.style.width = Math.round(f * 100) + "%"; };
  const single = h("div", { class: "grid g-side" }, card("البيانات التعريفية", form), h("div", { class: "col gap-12" }, card("الملف", h("div", null, file, bar)),
    h("div", { class: "note warn" }, "الرفع وحده لا يعني الأرشفة الرسمية: يُستكمل المستند ثم يُؤرشف من صفحته بعد التحقق من اكتمال بياناته."),
    btn("رفع وتسجيل", async () => {
      const v = formValues(form);
      if (!v.title) { toast("أدخل العنوان", "bad"); return; }
      if (folderOpts.length && !v.folder_id) { toast("اختر المجلد", "bad"); return; }
      if (!file.files.length) { toast("اختر الملف", "bad"); return; }
      const meta = {}; Object.keys(v).filter(k => k.startsWith("cf_")).forEach(k => { meta[k.slice(3)] = v[k]; delete v[k]; });
      const r = await api.uploadProgress("/documents", { ...v, metadata: JSON.stringify(meta), request_id: query.request_id || "" }, { file: file.files[0] }, progress);
      toast(`تم تسجيل المستند ${r.doc_code}`, "ok");
      go(query.request_id ? "/requests/" + query.request_id : "/documents/" + r.id);
    }, { kind: "primary", ic: "upload" })));
  // batch registration
  const many = dropzone({ multiple: true, label: "اسحب عدة ملفات (حتى 50) — يُنشأ مستند لكل ملف" });
  const bbar = h("div", { class: "progress hidden" }, h("i", { style: { width: "0%" } }));
  const results = h("div");
  const bform = h("form", { class: "form-grid" }, field("نوع المستند", select("document_type_id", active.map(t => [t.id, t.name_ar]), typeSel.value), { required: true }),
    field("درجة السرية", select("confidentiality_level_id", [["", "الافتراضية لنوع المستند"], ...levels.map(l => [l.id, l.name_ar])], "")),
    field("الإدارة المالكة", select("department_id", [["", "—"], ...units.map(u => [u.id, u.name])], "")), field("بادئة العنوان (اختياري)", input("title_prefix")));
  const batch = h("div", { class: "grid g-side hidden" }, card("بيانات الدفعة", h("div", null, bform, h("div", { class: "mt-12" }, results))), h("div", { class: "col gap-12" }, card("الملفات", h("div", null, many, bbar)),
    h("div", { class: "note" }, "يُفحص كل ملف ويُشفّر على حدة؛ رفض ملف لا يوقف بقية الدفعة، وتظهر الملفات المكررة (مطابقة لمستند موجود)."),
    btn("تسجيل الدفعة", async () => {
      if (!many.files.length) { toast("اختر الملفات", "bad"); return; }
      const r = await api.uploadProgress("/documents/batch", formValues(bform), { files: many.files }, f => { bbar.classList.remove("hidden"); bbar.firstChild.style.width = Math.round(f * 100) + "%"; });
      const ok = r.results.filter(x => x.ok).length;
      toast(`تم تسجيل ${ok} من ${r.results.length} ملف`, ok === r.results.length ? "ok" : "");
      replace(results, table({ rows: r.results, columns: [
        { label: "الملف", key: "file" }, { label: "النتيجة", render: x => x.ok ? h("a", { href: "#/documents/" + x.id, class: "mono" }, x.doc_code) : h("span", { class: "badge bad" }, x.error) },
        { label: "ملاحظة", render: x => x.duplicate_of ? h("span", { class: "badge warn" }, "ملف مطابق لمستند موجود") : null },
      ] }));
      many.reset();
    }, { kind: "primary", ic: "upload" })));
  const mode = h("div", { class: "segmented" }, [["single", "مستند واحد"], ["batch", "رفع جماعي"]].map(([v, l]) => h("button", { type: "button", class: v === "single" ? "on" : "",
    onclick: e => { mode.querySelectorAll("button").forEach(b => b.classList.toggle("on", b === e.target)); single.classList.toggle("hidden", v !== "single"); batch.classList.toggle("hidden", v !== "batch"); } }, l)));
  return h("div", null,
    pageHead({ title: "رفع مستندات إلى الأرشيف", crumbs: [{ label: "مركز الأرشيف", href: "/archive" }, { label: "رفع" }], actions: [query.request_id ? null : mode] }),
    single, batch);
}

// ---------------------------------------------------------------- detail
export async function detail({ id }) {
  const wrap = h("div");
  const reload = () => section(wrap, async () => build(await api.get("/documents/" + id), reload));
  await reload();
  return wrap;
}

function build(d, reload) {
  const P = d.permissions;
  const current = d.versions.find(v => v.id === d.current_version_id) || d.versions[0];
  const actions = [
    linkBtn("الغلاف", `/documents/${d.id}/cover`, { ic: "printer" }),
    d.letter ? linkBtn("الخطاب", "/letters/" + d.letter.id, { ic: d.letter.direction === "incoming" ? "inbox" : "send" }) : null,
    P.download && current ? btn("تنزيل", () => fileAction(d, current, "download"), { ic: "download" }) : null,
    P.print && current ? btn("طباعة", () => fileAction(d, current, "print"), { ic: "printer" }) : null,
    P.upload_version && !d.is_locked ? btn("رفع إصدار جديد", () => versionDialog(d, reload), { ic: "upload" }) : null,
    P.archive && !d.archive && d.status !== "disposed" ? btn("أرشفة", () => archiveDialog(d, reload), { kind: "primary", ic: "archive" }) : null,
    !P.view_original && can("access.request") ? linkBtn("طلب وصول", `/access-requests?document_id=${d.id}`, { kind: "accent", ic: "key" }) : null,
  ];
  const viewerBox = h("div");
  if (P.view_original && current && current.file) viewerBox.append(viewer(d, current));
  else viewerBox.append(h("div", { class: "viewer" }, h("div", { class: "empty", style: { color: "#cfdad8" } }, icon("lock"), h("div", { class: "t", style: { color: "#fff" } }, P.view_original ? "لا يوجد ملف بعد" : "المستند الأصلي محمي"),
    P.view_original ? null : h("div", { class: "small" }, "تظهر لك البيانات التعريفية فقط. يمكنك تقديم طلب وصول يوضح السبب والمدة."))));
  const tabBody = h("div");
  const showTab = k => section(tabBody, async () => ({
    meta: () => metaTab(d, reload), versions: () => versionsTab(d), access: () => accessTab(d, reload), activity: async () => timeline((await api.get(`/documents/${d.id}/activity`)).map(e => ({ ...e }))),
  })[k]());
  const tabBar = tabs([{ key: "meta", label: "البيانات التعريفية" }, { key: "versions", label: "الإصدارات", count: d.versions.length },
    P.manage_access ? { key: "access", label: "إدارة الوصول" } : null, { key: "activity", label: "سجل المستند" }].filter(Boolean), "meta", showTab);
  showTab("meta");
  return h("div", null,
    pageHead({ title: d.title, sub: h("span", { class: "row wrap" }, h("span", { class: "mono" }, d.doc_code), levelBadge(d.confidentiality), badge(d.status), d.is_locked ? h("span", { class: "badge brand" }, icon("lock"), "نسخة رسمية مثبتة") : null),
      crumbs: [{ label: "مركز الأرشيف", href: "/archive" }, { label: d.doc_code }], actions }),
    h("div", { class: "grid g-side" },
      h("div", null, card("عرض المستند", viewerBox, { actions: [current ? h("span", { class: "small muted" }, `الإصدار ${current.version_no}${current.is_official ? " (رسمي)" : " (مسودة)"}`) : null] }),
        h("div", { class: "card mt-12" }, h("div", { class: "card-b" }, tabBar, tabBody))),
      h("div", { class: "col gap-12" },
        card("التعريف", dl([["المعرّف", h("span", { class: "mono" }, d.doc_code)], ["النوع", d.document_type && d.document_type.name_ar], ["المصدر", L.source[d.source]],
          ["الإدارة المالكة", d.department && d.department.name], ["المالك", d.owner && d.owner.name], ["مسؤول الصلاحيات", d.access_manager && d.access_manager.name],
          ["سجّله", d.created_by && d.created_by.name], ["تاريخ التسجيل", dt(d.created_at)], ["الصفحات", d.page_count],
          ["النص للبحث (OCR)", d.ocr_status ? h("span", { class: "row wrap" }, h("span", { class: ["badge", ({ done: "ok", text_layer: "ok", pending: "warn", unavailable: "" })[d.ocr_status]] },
            ({ done: "تم استخراج النص", text_layer: "نص الملف مفهرس", pending: "قيد الاستخراج", unavailable: "OCR غير مفعّل بعد" })[d.ocr_status] || d.ocr_status),
            P.edit_metadata && d.ocr_status !== "unavailable" ? btn("إعادة الاستخراج", async () => {
              const r = await api.post(`/documents/${d.id}/ocr`); toast(`تم — ${r.chars} حرفًا قابلًا للبحث`, "ok");
            }, { small: true, kind: "ghost", ic: "refresh" }) : null) : null]])),
        card("اكتمال الأرشفة", h("ul", { class: "list-plain" }, d.completeness.map(c => h("li", { class: "row small" }, h("span", { class: ["badge", c.ok ? "ok" : "warn"] }, icon(c.ok ? "check" : "alert")), c.label))),
          { actions: [d.archive ? h("span", { class: "badge brand" }, d.archive.archive_number) : null] }),
        d.requests.length ? card("الطلبات المرتبطة", h("div", { class: "col" }, d.requests.map(r => h("a", { href: "#/requests/" + r.id, class: "row small" }, h("span", { class: "mono" }, r.request_number), h("span", { class: "grow" }, r.title), badge(r.status))))) : null,
        d.related.length ? card("مستندات مرتبطة", h("div", { class: "col" }, d.related.map(r => h("a", { href: "#/documents/" + r.document.id, class: "row small" }, h("span", { class: "badge" }, ({ attachment_of: "مرفق", reply_to: "رد", delivery_evidence: "إثبات تسليم", supersedes: "يحل محل", related: "مرتبط", annex: "ملحق" })[r.relation] || r.relation), h("span", { class: "mono" }, r.document.doc_code), h("span", { class: "grow" }, r.document.title))))) : null,
        card("صلاحياتك", h("div", { class: "row wrap" }, Object.entries(P).map(([k, v]) => h("span", { class: ["badge", v ? "ok" : ""] }, icon(v ? "check" : "x"), L.actions[k] || k)))))));
}

function viewer(d, v) {
  const pages = (v.file && v.file.pages) || 1;
  let page = 0;
  const img = h("img", { alt: "صفحة المستند", draggable: "false", oncontextmenu: e => e.preventDefault() });
  const label = h("span");
  const show = () => {
    img.src = `/api/v1/documents/${d.id}/versions/${v.id}/pages/${page}?t=${Date.now()}`;
    label.textContent = `صفحة ${page + 1} من ${pages}`;
  };
  img.addEventListener("error", () => { img.replaceWith(h("div", { class: "empty", style: { color: "#cfdad8" } }, icon("file"), h("div", { class: "t", style: { color: "#fff" } }, "المعاينة غير متاحة لهذا النوع"), h("div", { class: "small" }, "يمكن تنزيل الملف إذا كانت لديك صلاحية التنزيل"))); }, { once: true });
  show();
  const nav = pages > 1 ? h("div", { class: "viewer-bar" }, h("button", { class: "btn sm", type: "button", onclick: () => { if (page > 0) { page--; show(); } } }, "السابق"), label,
    h("button", { class: "btn sm", type: "button", onclick: () => { if (page < pages - 1) { page++; show(); } } }, "التالي")) : h("div", { class: "viewer-bar" }, label);
  return h("div", { class: "viewer" }, nav, img, h("div", { class: "viewer-bar tiny" }, icon("shield"), " يُعرض المستند كصورة من الخادم بعد التحقق من صلاحيتك، مع علامة مائية للمستندات الحساسة. كل عرض مُسجل."));
}

async function fileAction(d, v, purpose) {
  const t = await api.post(`/documents/${d.id}/versions/${v.id}/token`, { purpose });
  if (purpose === "print") window.open(t.url, "_blank", "noopener");
  else { const a = h("a", { href: t.url, download: "" }); document.body.appendChild(a); a.click(); a.remove(); }
  toast(purpose === "print" ? "تم فتح نسخة الطباعة (مُعلَّمة ومسجلة)" : "بدأ التنزيل (الرابط صالح لمرة واحدة ولمدة دقيقة)", "ok");
}

function metaTab(d, reload) {
  const schema = d.fields_schema || [];
  return h("div", null,
    d.summary ? h("p", { style: { whiteSpace: "pre-wrap" } }, d.summary) : h("p", { class: "faint" }, "لا يوجد ملخص"),
    schema.length ? dl(schema.map(f => [f.label_ar, d.metadata_fields[f.key]])) : null,
    h("div", { class: "row mt-12" }, d.permissions.edit_metadata ? btn("تعديل البيانات", () => editDialog(d, reload), { small: true, ic: "edit" }) : null,
      d.archive ? h("span", { class: "small muted" }, `مؤرشف برقم ${d.archive.archive_number} في ${dt(d.archive.archived_at)}${d.archive.physical_location ? " — " + d.archive.physical_location : ""}`) : null));
}

function versionsTab(d) {
  const a = select("a", d.versions.map(v => [v.id, `الإصدار ${v.version_no}`]), d.versions[1] ? d.versions[1].id : "");
  const b = select("b", d.versions.map(v => [v.id, `الإصدار ${v.version_no}`]), d.versions[0] ? d.versions[0].id : "");
  const out = h("div");
  return h("div", null, table({ rows: d.versions, emptyText: "لا توجد إصدارات", columns: [
    { label: "الإصدار", render: v => h("b", null, v.version_no) }, { label: "النوع", render: v => v.is_official ? h("span", { class: "badge brand" }, icon("lock"), "رسمي معتمد") : h("span", { class: "badge" }, "مسودة") },
    { label: "رفعه", render: v => v.uploaded_by }, { label: "التاريخ", render: v => dt(v.uploaded_at) }, { label: "وصف التغيير", render: v => v.change_description },
    { label: "المراجعة / الاعتماد", render: v => h("span", { class: "small" }, `${v.review_status} / ${v.approval_status}`) },
    { label: "الملف", render: v => v.file ? h("span", { class: "small ltr" }, `${v.file.mime.split("/").pop()} · ${bytes(v.file.size)}${v.file.pages ? " · " + v.file.pages + " ص" : ""}`) : null },
    { label: "الفحص", render: v => v.file ? badge(v.file.scan_status === "clean" ? "completed" : "failed", v.file.scan_status === "clean" ? "سليم" : v.file.scan_status) : null },
  ] }),
  d.versions.length > 1 && d.permissions.view_original ? h("div", { class: "mt-12" }, h("div", { class: "filters" }, a, b, btn("مقارنة", async () => {
    const r = await api.get(`/documents/${d.id}/compare`, { a: a.value, b: b.value });
    replace(out, h("div", { class: "col mt-8" }, table({ rows: r.metadata, columns: [{ label: "الحقل", key: "field" }, { label: "أ", render: x => String(x.a ?? "—") }, { label: "ب", render: x => String(x.b ?? "—") }] }),
      r.text_available ? h("pre", { class: "note mono", style: { whiteSpace: "pre-wrap", maxHeight: "320px", overflow: "auto", direction: "rtl" } }, (r.text_diff || []).join("\n") || "لا اختلاف في النص") : h("div", { class: "note" }, "مقارنة النص متاحة لملفات PDF النصية فقط")));
  }, { small: true })), out) : null);
}

async function accessTab(d, reload) {
  const info = await api.get(`/documents/${d.id}/access`);
  return h("div", null,
    h("div", { class: "row between mb-8" }, h("div", { class: "section-title", style: { margin: 0 } }, "الصلاحيات الصريحة"), btn("منح صلاحية", () => grantDialog(d, reload), { small: true, kind: "primary", ic: "plus" })),
    table({ rows: info.grants, emptyText: "لا توجد صلاحيات صريحة", rowClass: g => (g.active ? "" : "faint"), columns: [
      { label: "الجهة", render: g => `${({ user: "مستخدم", org_unit: "إدارة", role: "دور" })[g.grantee_type]}: ${g.grantee_name}` },
      { label: "الصلاحيات", render: g => (g.actions || []).map(a => L.actions[a] || a).join("، ") },
      { label: "المصدر", render: g => g.source === "access_request" ? "طلب وصول" : g.source },
      { label: "تنتهي", render: g => g.expires_at ? dt(g.expires_at) : "دائمة" },
      { label: "الحالة", render: g => g.revoked_at ? badge("revoked") : g.active ? badge("active") : badge("expired") },
      { label: "", render: g => g.active ? btn("سحب", async () => { const reason = await confirmDialog("سحب هذه الصلاحية فورًا.", { title: "سحب صلاحية", ok: "سحب", danger: true, reason: true }); if (!reason) return; await api.post(`/documents/${d.id}/grants/${g.id}/revoke`, { reason }); toast("تم السحب", "ok"); reload(); }, { small: true, kind: "danger" }) : null },
    ] }),
    h("div", { class: "section-title" }, "طلبات الوصول"),
    table({ rows: info.requests, emptyText: "لا توجد طلبات", columns: [
      { label: "الرقم", render: r => h("span", { class: "mono" }, r.request_no) }, { label: "مقدم الطلب", render: r => r.requester_name },
      { label: "الصلاحيات", render: r => (r.actions || []).map(a => L.actions[a] || a).join("، ") }, { label: "السبب", render: r => r.reason },
      { label: "الحالة", render: r => badge(r.status) }, { label: "التاريخ", render: r => dt(r.created_at) },
    ] }),
    h("div", { class: "row mt-8" }, linkBtn("فتح صندوق طلبات الوصول", "/access-requests?box=review", { small: true })));
}

async function grantDialog(d, reload) {
  const [users, units] = await Promise.all([lk.users(), lk.units()]);
  const type = select("grantee_type", [["user", "مستخدم"], ["org_unit", "إدارة"]], "user");
  const who = select("grantee_id", users.map(u => [u.id, u.name]), "");
  type.addEventListener("change", () => replace(who, ...(type.value === "user" ? users.map(u => h("option", { value: u.id }, u.name)) : units.map(u => h("option", { value: u.id }, u.name)))));
  const acts = h("div", { class: "row wrap" }, ["view_metadata", "view_original", "download", "print", "edit_metadata", "upload_version"].map(a => checkbox("act_" + a, L.actions[a], a === "view_metadata")));
  const hours = select("hours", [["24", "يوم"], ["72", "3 أيام"], ["168", "أسبوع"], ["720", "30 يومًا"], ["", "دائمة"]], "72");
  const reason = textarea("reason", { rows: 2 });
  const m = modal({ title: "منح صلاحية على المستند", body: h("div", { class: "col" }, h("div", { class: "form-grid" }, field("نوع الجهة", type), field("الجهة", who)), field("الصلاحيات", acts), field("المدة", hours), field("السبب", reason, { required: true })),
    footer: [btn("إلغاء", () => m.close()), btn("منح", async () => {
      const actions = [...acts.querySelectorAll("input:checked")].map(i => i.name.slice(4));
      await api.post(`/documents/${d.id}/grants`, { grantee_type: type.value, grantee_id: who.value, actions, hours: hours.value ? +hours.value : null, reason: reason.value.trim() });
      m.close(); toast("تم المنح", "ok"); reload();
    }, { kind: "primary" })] });
}

function versionDialog(d, reload) {
  const f = dropzone({ label: "ملف الإصدار الجديد" });
  const desc = textarea("change_description", { rows: 2 });
  const m = modal({ title: "رفع إصدار جديد", body: h("div", { class: "col" }, h("div", { class: "note" }, "لا يُستبدل الإصدار السابق؛ يُحتفظ بكل الإصدارات وتاريخها."), f, field("وصف التغيير", desc, { required: true })),
    footer: [btn("إلغاء", () => m.close()), btn("رفع", async () => {
      if (!f.files.length || !desc.value.trim()) { toast("اختر الملف واكتب وصف التغيير", "bad"); return; }
      const r = await api.upload(`/documents/${d.id}/versions`, { change_description: desc.value.trim() }, { file: f.files[0] });
      m.close(); toast(`تم رفع الإصدار ${r.version_no}` + (r.duplicate_of ? " — تنبيه: ملف مطابق موجود في مستند آخر" : ""), r.duplicate_of ? "" : "ok"); reload();
    }, { kind: "primary" })] });
}

export function archiveDialog(d, reload) {
  const loc = input("physical_location", { placeholder: "مثال: خزانة 3 — رف 2 — ملف 14" });
  const notes = textarea("notes", { rows: 2 });
  const missing = d.completeness.filter(c => !c.ok);
  const m = modal({ title: "أرشفة المستند", body: h("div", { class: "col" },
    missing.length ? h("div", { class: "note warn" }, "لم تكتمل الشروط: ", missing.map(c => c.label).join("، ")) : h("div", { class: "note info" }, "سيُمنح رقم أرشيف وتُحسب مدة الاحتفاظ وفق السياسة."),
    field("الموقع الفعلي للنسخة الورقية (إن وجدت)", loc), field("ملاحظات", notes)),
    footer: [btn("إلغاء", () => m.close()), btn("أرشفة", async () => {
      const r = await api.post(`/documents/${d.id}/archive`, { physical_location: loc.value.trim() || null, notes: notes.value.trim() || null });
      m.close(); toast(`تمت الأرشفة برقم ${r.archive_number}`, "ok"); reload();
    }, { kind: "primary" })] });
}

async function editDialog(d, reload) {
  const levels = await lk.levels();
  const schema = d.fields_schema || [];
  const form = h("form", { class: "form-grid" }, field("العنوان", input("title", { value: d.title }), { span2: true }), field("الملخص", textarea("summary", { value: d.summary || "" }), { span2: true }),
    d.permissions.manage_access ? field("درجة السرية", select("confidentiality_level_id", levels.map(l => [l.id, l.name_ar]), d.confidentiality.id)) : null,
    ...schema.map(f => field(f.label_ar, input("cf_" + f.key, { value: d.metadata_fields[f.key] || "" }))),
    field("سبب التعديل", input("reason"), { span2: true, hint: "مطلوب عند تغيير درجة السرية" }));
  const m = modal({ title: "تعديل البيانات التعريفية", body: form, footer: [btn("إلغاء", () => m.close()), btn("حفظ", async () => {
    const v = formValues(form);
    const body = { title: v.title, summary: v.summary, reason: v.reason || null };
    if (v.confidentiality_level_id && v.confidentiality_level_id !== d.confidentiality.id) body.confidentiality_level_id = v.confidentiality_level_id;
    if (schema.length) { body.metadata_fields = { ...d.metadata_fields }; schema.forEach(f => { body.metadata_fields[f.key] = v["cf_" + f.key]; }); }
    await api.patch("/documents/" + d.id, body); m.close(); toast("تم الحفظ", "ok"); reload();
  }, { kind: "primary" })] });
}

export async function cover({ id }) {
  const wrap = h("div");
  const load = () => section(wrap, async () => {
    try {
      const c = await api.get(`/letters/covers/by-document/${id}`);
      return coverView(c, { back: "/documents/" + id, regenerate: can("letters.cover.generate") ? async () => { await api.post(`/documents/${id}/cover`); toast("تم إنشاء غلاف جديد", "ok"); load(); } : null });
    } catch (e) {
      if (e.status !== 404) throw e;
      return h("div", null, pageHead({ title: "الغلاف الخارجي", crumbs: [{ label: "رجوع", href: "/documents/" + id }] }),
        empty("لم يُنشأ غلاف لهذا المستند بعد"), can("letters.cover.generate") ? h("div", { class: "row", style: { justifyContent: "center" } }, btn("إنشاء الغلاف", async () => { await api.post(`/documents/${id}/cover`); load(); }, { kind: "primary" })) : null);
    }
  });
  await load();
  return wrap;
}
