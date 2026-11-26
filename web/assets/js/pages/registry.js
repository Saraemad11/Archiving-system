// رموز الصادر، الجهات المُخاطَبة، المجلدات — the lists the outgoing code is built from, kept as in the previous system.
import { api } from "../core/api.js";
import { setQuery } from "../core/router.js";
import { can } from "../core/session.js";
import * as lk from "../core/lookups.js";
import { num } from "../core/fmt.js";
import {
  h, replace, pageHead, card, table, btn, field, input, select, textarea, checkbox, formValues, modal, confirmDialog, toast, section, tabs, debounce,
} from "../core/ui.js";

const TABS = [["correspondents", "رموز الصادر (المُصدِرون)"], ["entities", "الجهات المُخاطَبة"], ["folders", "المجلدات"]];

export default async function registry(_, query) {
  const manage = can("registry.manage");
  let tab = TABS.some(([k]) => k === query.tab) ? query.tab : "correspondents";
  const body = h("div");
  const show = k => { tab = k; setQuery({ tab: k }); render(); };
  const render = () => section(body, async () => (tab === "correspondents" ? correspondents(manage, render) : tab === "entities" ? entities(manage, render, query) : folders(manage, render)));
  render();
  return h("div", null,
    pageHead({ title: "رموز الصادر والجهات المُخاطَبة", sub: "منها يتولّد رقم الصادر تلقائيًا: رمز المُصدِر + تسلسل الخطاب + كود الجهة + تاريخ الإصدار (مثال: ب99-هـ50-260908)" }),
    tabs(TABS.map(([key, label]) => ({ key, label })), tab, show),
    h("div", { class: "mt-12" }, body));
}

const invalidate = () => ["corr", "ents", "folders"].forEach(lk.invalidate);

async function saveOr(fn, close, reload) {
  await fn();
  toast("تم الحفظ", "ok");
  invalidate();
  close();
  reload();
}

// ------------------------------------------------------------------ issuers
async function correspondents(manage, reload) {
  const rows = await api.get("/registry/correspondents");
  const edit = c => {
    const form = h("form", { class: "form-grid" },
      field("الرمز (أ/ب/ج ...)", input("code", { required: true, value: c ? c.code : "" }), { required: true }),
      field("الاسم", input("name", { required: true, value: c ? c.name : "" }), { required: true }),
      field("الصفة", input("title", { value: c ? c.title || "" : "" })),
      field("الترتيب", input("sort_order", { type: "number", value: c ? c.sort_order : 0 })),
      field("الرقم التالي في التسلسل", input("next_seq", { type: "number", min: 1, value: c ? c.next_seq : 1 }), { hint: "لاستكمال الترقيم من حيث توقف النظام السابق" }),
      h("div", { class: "span-2" }, checkbox("is_active", "نشط", c ? c.is_active : true)));
    const m = modal({ title: c ? "تعديل مُصدِر" : "إضافة مُصدِر", body: form, footer: [
      btn("حفظ", () => saveOr(() => {
        const v = formValues(form);
        const payload = { code: v.code, name: v.name, title: v.title || null, sort_order: +v.sort_order || 0, is_active: !!v.is_active, next_seq: +v.next_seq || null };
        return c ? api.patch(`/registry/correspondents/${c.id}`, payload) : api.post("/registry/correspondents", payload);
      }, () => m.close(), reload), { kind: "primary" })] });
  };
  return card(null, h("div", null,
    manage ? h("div", { class: "row mb-12" }, btn("إضافة مُصدِر", () => edit(null), { kind: "primary", ic: "plus" })) : null,
    table({ rows, emptyText: "لا يوجد مُصدِرون بعد", columns: [
      { label: "الرمز", render: c => h("span", { class: "badge brand mono" }, c.code) },
      { label: "الاسم", render: c => h("b", null, c.name) },
      { label: "الصفة", render: c => c.title },
      { label: "الرقم التالي", render: c => h("span", { class: "mono" }, `${c.code}${c.next_seq}`) },
      { label: "خطابات", render: c => num(c.letters_count) },
      { label: "الحالة", render: c => h("span", { class: ["badge", c.is_active ? "ok" : ""] }, c.is_active ? "نشط" : "موقوف") },
      manage ? { label: "", render: c => h("div", { class: "row" }, btn("تعديل", () => edit(c), { small: true, kind: "ghost", ic: "edit" }),
        btn("حذف", async () => { if (!(await confirmDialog(`حذف المُصدِر ${c.code} — ${c.name}؟ (إن كان مستخدمًا في خطابات يُوقف فقط)`, { danger: true, ok: "حذف" }))) return;
          await api.del(`/registry/correspondents/${c.id}`); invalidate(); reload(); }, { small: true, kind: "ghost", ic: "trash" })) } : null,
    ].filter(Boolean) })));
}

// ------------------------------------------------------------------ addressed entities
async function entities(manage, reload, query) {
  const cats = await lk.entityCategories();
  let cat = cats.some(c => c.key === query.cat) ? query.cat : cats[0].key;
  let q = "";
  const list = h("div");
  const load = () => section(list, async () => {
    const rows = await api.get("/registry/entities", { category: cat, q: q || undefined });
    const label = (cats.find(c => c.key === cat) || {}).label;
    return table({ rows, emptyText: `لا توجد جهات في «${label}» بعد`, columns: [
      { label: "الكود", render: e => h("span", { class: "badge info mono" }, e.code) },
      { label: "الاسم", render: e => h("b", null, e.name) },
      { label: "المفوّض للمخاطبة", render: e => e.delegate_name ? `${e.delegate_name}${e.delegate_title ? " — " + e.delegate_title : ""}` : "—" },
      { label: "المستوى الأعلى للمخاطبة", render: e => e.senior_name ? `${e.senior_name}${e.senior_title ? " — " + e.senior_title : ""}` : "—" },
      { label: "خطابات", render: e => num(e.letters_count) },
      manage ? { label: "", render: e => h("div", { class: "row" }, btn("تعديل", () => edit(e), { small: true, kind: "ghost", ic: "edit" }),
        btn("حذف", async () => { if (!(await confirmDialog(`حذف الجهة ${e.code} — ${e.name}؟`, { danger: true, ok: "حذف" }))) return;
          await api.del(`/registry/entities/${e.id}`); invalidate(); load(); }, { small: true, kind: "ghost", ic: "trash" })) } : null,
    ].filter(Boolean) });
  });
  const edit = e => {
    const label = (cats.find(c => c.key === (e ? e.category : cat)) || {}).label;
    const form = h("form", { class: "form-grid" },
      field("الكود", input("code", { required: true, value: e ? e.code : "", placeholder: cat === "member" ? "مثال: م٢٧" : "كود الجهة" }), { required: true }),
      field("اسم الجهة", input("name", { required: true, value: e ? e.name : "" }), { required: true }),
      field("الفئة", select("category", cats.map(c => [c.key, c.label]), e ? e.category : cat)),
      field("الترتيب", input("sort_order", { type: "number", value: e ? e.sort_order : 0 })),
      field("الشخص المفوّض للمخاطبة", input("delegate_name", { value: e ? e.delegate_name || "" : "" })),
      field("وظيفته", input("delegate_title", { value: e ? e.delegate_title || "" : "" })),
      field("المستوى الأعلى للمخاطبة", input("senior_name", { value: e ? e.senior_name || "" : "" })),
      field("وظيفته", input("senior_title", { value: e ? e.senior_title || "" : "" })),
      field("ملاحظات", textarea("notes", { rows: 2, value: e ? e.notes || "" : "" }), { span2: true }),
      h("div", { class: "span-2" }, checkbox("is_active", "نشطة", e ? e.is_active : true)));
    const m = modal({ title: e ? "تعديل جهة" : `إضافة جهة إلى «${label}»`, body: form, footer: [
      btn("حفظ", () => saveOr(() => {
        const v = formValues(form);
        const payload = { ...v, sort_order: +v.sort_order || 0, is_active: !!v.is_active };
        return e ? api.patch(`/registry/entities/${e.id}`, payload) : api.post("/registry/entities", payload);
      }, () => m.close(), load), { kind: "primary" })] });
  };
  const search = input("q", { type: "search", placeholder: "بحث بالكود أو الاسم", style: { maxWidth: "280px" } });
  search.addEventListener("input", debounce(() => { q = search.value.trim(); load(); }));
  load();
  return card(null, h("div", null,
    tabs(cats.map(c => ({ key: c.key, label: c.label })), cat, k => { cat = k; setQuery({ tab: "entities", cat: k }); load(); }),
    h("div", { class: "row wrap mt-12 mb-12" }, search, manage ? btn("إضافة جهة", () => edit(null), { kind: "primary", ic: "plus" }) : null),
    list));
}

// ------------------------------------------------------------------ folders
async function folders(manage, reload) {
  const rows = await api.get("/registry/folders");
  const opts = lk.folderOptions(rows);
  const byId = Object.fromEntries(rows.map(f => [f.id, f]));
  const edit = f => {
    const form = h("form", { class: "form-grid" },
      field("اسم المجلد", input("name", { required: true, value: f ? f.name : "" }), { required: true }),
      field("داخل مجلد", select("parent_id", [["", "— مجلد رئيسي —"], ...opts.filter(([id]) => !f || id !== f.id)], f ? f.parent_id || "" : "")),
      field("الوصف", textarea("description", { rows: 2, value: f ? f.description || "" : "" }), { span2: true }));
    const m = modal({ title: f ? "تعديل مجلد" : "مجلد جديد", body: form, footer: [
      btn("حفظ", () => saveOr(() => {
        const v = formValues(form);
        const payload = { name: v.name, parent_id: v.parent_id || null, description: v.description || null, sort_order: f ? f.sort_order : 0 };
        return f ? api.patch(`/registry/folders/${f.id}`, payload) : api.post("/registry/folders", payload);
      }, () => m.close(), reload), { kind: "primary" })] });
  };
  return card(null, h("div", null,
    manage ? h("div", { class: "row mb-12" }, btn("مجلد جديد", () => edit(null), { kind: "primary", ic: "plus" })) : null,
    table({ rows: opts.map(([id, label]) => ({ ...byId[id], label })), emptyText: "لا توجد مجلدات بعد", columns: [
      { label: "المجلد", render: f => h("span", { style: { whiteSpace: "pre" } }, f.label) },
      { label: "الوصف", render: f => f.description },
      { label: "مستندات", render: f => num(f.documents_count) },
      manage ? { label: "", render: f => h("div", { class: "row" }, btn("تعديل", () => edit(f), { small: true, kind: "ghost", ic: "edit" }),
        btn("حذف", async () => { if (!(await confirmDialog(`حذف المجلد «${f.name}»؟ (يجب أن يكون فارغًا)`, { danger: true, ok: "حذف" }))) return;
          await api.del(`/registry/folders/${f.id}`); invalidate(); reload(); }, { small: true, kind: "ghost", ic: "trash" })) } : null,
    ].filter(Boolean) })));
}

export { replace };
