// Workflow designer: workflow list, request-type binding and a visual, versioned workflow builder.
// Definition format: {"steps": [stage | {"key", "join": "all"|"any", "parallel": [stage, ...]}]}
import { api } from "../core/api.js";
import { go } from "../core/router.js";
import { can } from "../core/session.js";
import * as lk from "../core/lookups.js";
import { dt, L, num } from "../core/fmt.js";
import {
  h, replace, icon, pageHead, card, table, badge, btn, field, input, select, textarea, checkbox, modal, confirmDialog, toast,
  section, empty, dl, errMsg,
} from "../core/ui.js";

const CLOSURE = [
  ["require_workflow_complete", "اكتمال جميع مراحل مسار العمل والموافقات", true],
  ["require_tasks", "إنجاز جميع المهام الإلزامية", true],
  ["require_letter_issued", "إصدار الخطاب رسميًا (منح رقم الصادر)", false],
  ["require_dispatch", "تسجيل إرسال الخطاب", false],
  ["require_delivery_proof", "إثبات التسليم (عند تفعيله في إعدادات المنظومة)", false],
  ["require_archive", "أرشفة المستند الرئيسي", false],
];
const CATEGORY = { letter: "خطابات", review: "مراجعة", approval: "اعتماد", administrative: "إداري", procurement: "مشتريات", hr: "موارد بشرية", correspondence: "مراسلات", internal: "داخلي" };
const OPS_AR = { eq: "يساوي", ne: "لا يساوي", in: "ضمن القائمة", not_in: "ليس ضمن القائمة", gt: "أكبر من", gte: "أكبر من أو يساوي", lt: "أصغر من", lte: "أصغر من أو يساوي", exists: "له قيمة", truthy: "مُفعّل (نعم)" };
const NO_VALUE = ["exists", "truthy"];
const VSTATUS = { draft: ["warn", "مسودة"], active: ["ok", "نشط"], retired: ["", "متقاعد"] };
const KIND_TONE = { task: "", review: "violet", approval: "info", executive_approval: "brand", issuance: "accent", dispatch: "warn", archive: "ok" };
const APPROVAL_KINDS = ["approval", "executive_approval"];
const clone = o => JSON.parse(JSON.stringify(o));

// ================================================================== list
export async function list() {
  const wfBox = h("div"), rtBox = h("div");
  const loadWf = () => section(wfBox, async () => {
    const rows = await api.get("/workflows");
    return table({ rows, onRow: w => go("/workflows/" + w.id), emptyText: "لا توجد مسارات عمل بعد", columns: [
      { label: "المسار", render: w => h("div", null, h("a", { href: "#/workflows/" + w.id, class: "bold" }, w.name_ar), h("div", { class: "tiny muted mono" }, w.code)) },
      { label: "الإصدار النشط", render: w => w.active_version_no ? h("span", { class: "badge ok" }, `الإصدار ${w.active_version_no}`) : h("span", { class: "badge warn" }, "لا يوجد إصدار منشور") },
      { label: "المراحل", render: w => num(w.stage_count) },
      { label: "أنواع الطلبات", render: w => w.request_types.length ? h("div", { class: "row wrap gap-4" }, w.request_types.map(n => h("span", { class: "chip" }, n))) : h("span", { class: "small faint" }, "غير مرتبط") },
      { label: "طلبات جارية", render: w => num(w.running_instances) },
      { label: "الإصدارات", render: w => num(w.versions) },
      { label: "الحالة", render: w => w.is_active ? badge("active", "مفعّل") : badge("inactive", "موقوف") },
    ] });
  });
  const loadRt = () => section(rtBox, async () => {
    const types = await api.get("/request-types", { include_inactive: true });
    return table({ rows: types, emptyText: "لا توجد أنواع طلبات", columns: [
      { label: "نوع الطلب", render: t => h("div", null, h("b", null, t.name_ar), h("div", { class: "tiny muted mono" }, t.code)) },
      { label: "الفئة", render: t => h("span", { class: "small" }, CATEGORY[t.category] || t.category) },
      { label: "مسار العمل", render: t => t.workflow ? h("a", { href: "#/workflows/" + t.workflow.id }, t.workflow.name_ar) : h("span", { class: "badge warn" }, "غير مرتبط") },
      { label: "قواعد الإغلاق", render: t => { const on = CLOSURE.filter(([k, , def]) => (t.closure_rules && k in t.closure_rules ? !!t.closure_rules[k] : def));
        return on.length ? h("div", { class: "row wrap gap-4" }, on.map(([, l]) => h("span", { class: "chip" }, l))) : h("span", { class: "small faint" }, "لا توجد"); } },
      { label: "الحالة", render: t => h("div", { class: "row wrap gap-4" }, t.is_active ? badge("active", "مفعّل") : badge("inactive", "غير مفعّل"), t.is_system ? h("span", { class: "badge" }, "نظامي") : null) },
      { label: "", render: t => can("workflow.edit") ? btn("تعديل", () => editTypeModal(t, loadRt), { small: true, ic: "edit" }) : null },
    ] });
  });
  loadWf(); loadRt();
  return h("div", null,
    pageHead({ title: "مسارات العمل", sub: "تصميم مسارات العمل بإصدارات مستقلة: الطلبات الجارية تكمل على الإصدار الذي بدأت عليه", actions: [
      can("workflow.create") ? btn("مسار جديد", () => createModal(), { kind: "primary", ic: "plus" }) : null] }),
    card("مسارات العمل", wfBox, { flush: true }),
    card("أنواع الطلبات وربطها بالمسارات", h("div", null,
      h("div", { class: "card-b small muted" }, "يبدأ كل طلب مسار العمل المرتبط بنوعه عند تقديمه، ولا يُغلق إلا بعد تحقق قواعد الإغلاق المحددة."), rtBox), { flush: true }));
}

function createModal() {
  const code = input("code", { dir: "ltr", placeholder: "مثال: wf_procurement", maxlength: 60 });
  const name = input("name_ar");
  const nameEn = input("name_en", { dir: "ltr" });
  const desc = textarea("description", { rows: 2 });
  const err = h("div", { class: "span-2" });
  const m = modal({ title: "مسار عمل جديد", body: h("div", { class: "form-grid" },
    field("الرمز", code, { required: true, hint: "حروف لاتينية صغيرة وأرقام و _ (3 أحرف على الأقل)" }), field("الاسم بالعربية", name, { required: true }),
    field("الاسم بالإنجليزية", nameEn), field("الوصف", desc, { span2: true }),
    h("div", { class: "note info span-2" }, "يُنشأ المسار بإصدار مسودة أول لتصميم مراحله، ثم يُنشر ليصبح متاحًا للطلبات."), err),
  footer: [btn("إلغاء", () => m.close()), btn("إنشاء", async () => {
    replace(err);
    if (!/^[a-z0-9_]{3,60}$/.test(code.value.trim())) { code.classList.add("invalid"); code.focus(); return; }
    if (name.value.trim().length < 3) { name.classList.add("invalid"); name.focus(); return; }
    let r;
    try { r = await api.post("/workflows", { code: code.value.trim(), name_ar: name.value.trim(), name_en: nameEn.value.trim() || null, description: desc.value.trim() || null }); }
    catch (e) { replace(err, h("div", { class: "err-box small" }, errMsg(e))); return; }
    m.close(); toast("تم إنشاء المسار", "ok"); go("/workflows/" + r.id);
  }, { kind: "primary" })] });
}

async function editTypeModal(rt, reload) {
  const wfs = await api.get("/workflows");
  const name = input("name_ar", { value: rt.name_ar });
  const nameEn = input("name_en", { value: rt.name_en || "", dir: "ltr" });
  const wsel = select("workflow_id", [["", "— بدون مسار —"], ...wfs.map(w => [w.id, w.name_ar + (w.active_version_no ? "" : " (بدون إصدار منشور)") + (w.is_active ? "" : " (موقوف)")])], rt.workflow_id || "");
  const rules = rt.closure_rules || {};
  const cbs = CLOSURE.map(([k, l, def]) => [k, checkbox("cr_" + k, l, k in rules ? !!rules[k] : def)]);
  const active = checkbox("is_active", "نوع الطلب مفعّل ويظهر عند إنشاء الطلبات", !!rt.is_active);
  const err = h("div", { class: "span-2" });
  const m = modal({ title: `تعديل نوع الطلب — ${rt.name_ar}`, body: h("div", { class: "form-grid" },
    field("الاسم بالعربية", name, { required: true }), field("الاسم بالإنجليزية", nameEn),
    field("مسار العمل", wsel, { span2: true, hint: "تغيير المسار يسري على الطلبات الجديدة فقط" }),
    field("قواعد الإغلاق", h("div", { class: "col gap-4" }, cbs.map(([, c]) => c)), { span2: true }),
    h("div", { class: "span-2" }, active), err),
  footer: [btn("إلغاء", () => m.close()), btn("حفظ", async () => {
    replace(err);
    if (!name.value.trim()) { name.classList.add("invalid"); return; }
    const closure = { ...rules };
    cbs.forEach(([k, c]) => { closure[k] = c.querySelector("input").checked; });
    try {
      await api.put("/request-types/" + rt.id, { name_ar: name.value.trim(), name_en: nameEn.value.trim() || null, category: rt.category, workflow_id: wsel.value || null,
        numbering_key: rt.numbering_key || "REQ", closure_rules: closure, fields_schema: rt.fields_schema || [], is_active: active.querySelector("input").checked });
    } catch (e) { replace(err, h("div", { class: "err-box small" }, errMsg(e))); return; }
    lk.invalidate("rtypes");
    m.close(); toast("تم حفظ نوع الطلب", "ok"); reload();
  }, { kind: "primary" })] });
}

// ================================================================== builder
const isPar = st => !!st && Array.isArray(st.parallel);
const stagesOf = st => (isPar(st) ? st.parallel : [st]);

export async function builder({ id }, query = {}) {
  const [meta, users] = await Promise.all([api.get("/workflow/meta"), lk.users().catch(() => [])]);
  const canEdit = can("workflow.edit"), canPublish = can("workflow.publish");
  const S = { wf: null, vid: null, def: { steps: [] }, sel: null, dirty: false, errors: null, note: undefined };

  const headHost = h("div"), verBar = h("div"), toolbar = h("div", { class: "wb-toolbar" }), errBox = h("div");
  const canvas = h("div", { class: "wb-canvas", role: "list", "aria-label": "مخطط مسار العمل" });
  const insp = h("div", { class: "wb-insp" });
  const dlAuth = h("datalist", { id: "wb-auth-actions" }, (meta.authority_actions || []).map(a => h("option", { value: a })));
  const dlFields = h("datalist", { id: "wb-cond-fields" });

  const ver = () => S.wf && S.wf.versions.find(v => v.id === S.vid);
  const editable = () => canEdit && !!ver() && ver().status === "draft";
  const steps = () => S.def.steps;
  const allStages = () => steps().flatMap(stagesOf);
  const selStage = () => (S.sel && steps()[S.sel.i] ? stagesOf(steps()[S.sel.i])[S.sel.j] : null);
  const stageKeys = () => new Set(allStages().map(s => s.key));
  const nextKey = (prefix, taken) => { let n = 1; while (taken.has(prefix + n)) n++; return prefix + n; };
  const roleName = code => ((meta.roles || []).find(r => r.code === code) || {}).name_ar || code;
  const userName = uid => (users.find(u => u.id === uid) || {}).name;
  const fieldLabel = f => (meta.condition_fields || {})[f] || f;

  function assigneeSummary(s) {
    const a = s.assignee || {};
    switch (a.mode) {
      case "request_owner": return "مالك الطلب";
      case "department_manager": return "مدير الإدارة";
      case "direct_manager": return "الرئيس المباشر لمالك الطلب";
      case "role": return `دور: ${a.role ? roleName(a.role) : "—"}${a.scope === "request_department" ? " (إدارة الطلب)" : ""}`;
      case "user": return `مستخدم: ${userName(a.user_id) || "—"}`;
      case "authority": return `صاحب السلطة: ${a.action || s.authority_action || "—"}`;
      case "position": { const p = (meta.positions || []).find(x => x.id === a.position_id); return `شاغل منصب: ${p ? p.title_ar : a.position_id || "—"}`; }
      default: return (meta.assignee_modes || {})[a.mode] || "غير محدد";
    }
  }
  const fmtVal = v => (Array.isArray(v) ? v.join("، ") : v === undefined || v === null ? "" : String(v));
  function condSummary(c) {
    if (!c) return "";
    if (c.all) return c.all.map(condSummary).join(" و ");
    if (c.any) return c.any.map(condSummary).join(" أو ");
    return `${fieldLabel(c.field)} ${OPS_AR[c.op] || c.op}${NO_VALUE.includes(c.op) ? "" : " " + fmtVal(c.value)}`;
  }
  function coerce(fieldName, op, raw) {
    const one = v => {
      v = String(v).trim();
      if (v === "true") return true;
      if (v === "false") return false;
      if ((fieldName === "confidentiality_rank" || ["gt", "gte", "lt", "lte"].includes(op)) && v !== "" && !isNaN(+v)) return +v;
      return v;
    };
    if (op === "in" || op === "not_in") return String(raw).split(/[,،]/).map(x => x.trim()).filter(Boolean).map(one);
    return one(raw);
  }

  // ---------------------------------------------------------------- data
  async function loadWf(preferVid) {
    S.wf = await api.get("/workflows/" + id);
    const vers = S.wf.versions;
    const v = (preferVid && vers.find(x => x.id === preferVid)) || vers.find(x => x.status === "draft") || vers.find(x => x.id === S.wf.active_version_id) || vers[0];
    useVersion(v);
    // custom request fields of the request types bound to this workflow -> condition field suggestions
    const custom = [];
    (S.wf.request_types || []).forEach(rt => (rt.fields_schema || []).forEach(f => custom.push([`custom.${f.key}`, `${f.label_ar || f.key} (${rt.name_ar})`])));
    replace(dlFields, [...Object.entries(meta.condition_fields || {}).map(([k, l]) => [k === "custom.<key>" ? "custom." : k, l]), ...custom]
      .map(([v2, l]) => h("option", { value: v2, label: l })));
  }
  function useVersion(v) {
    S.vid = v ? v.id : null;
    S.def = clone(v && v.definition && Array.isArray(v.definition.steps) ? v.definition : { steps: [] });
    S.sel = null; S.dirty = false; S.errors = null; S.note = undefined;
    drawAll();
  }
  function changed(structural) {
    S.dirty = true;
    if (structural) drawAll();
    else { drawCanvas(); drawToolbar(); }
  }

  // ---------------------------------------------------------------- actions
  const newStage = () => ({ key: nextKey("s", stageKeys()), name_ar: "مرحلة جديدة", name_en: "", kind: "task", assignee: { mode: "request_owner" }, sla_hours: 24, required: true });
  function selectStage(i, j) { S.sel = { i, j }; drawToolbar(); drawCanvas(); drawInspector(); }
  function addStage() {
    const at = S.sel ? S.sel.i + 1 : steps().length;
    steps().splice(at, 0, newStage());
    S.sel = { i: at, j: 0 };
    changed(true);
  }
  function addParallel() {
    if (!S.sel) { toast("اختر مرحلة لإضافة فرع موازٍ لها", "bad"); return; }
    const i = S.sel.i, step = steps()[i], ns = newStage();
    if (isPar(step)) { step.parallel.push(ns); S.sel = { i, j: step.parallel.length - 1 }; }
    else {
      const taken = new Set([...stageKeys(), ...steps().filter(isPar).map(x => x.key)]);
      steps()[i] = { key: nextKey("p", taken), join: "all", parallel: [step, ns] };
      S.sel = { i, j: 1 };
    }
    changed(true);
  }
  function splitOut() {
    const { i, j } = S.sel, step = steps()[i];
    if (!isPar(step)) return;
    const [s] = step.parallel.splice(j, 1);
    if (step.parallel.length === 1) steps()[i] = step.parallel[0];
    steps().splice(i + 1, 0, s);
    S.sel = { i: i + 1, j: 0 };
    changed(true);
  }
  async function removeStage() {
    const s = selStage();
    if (!s) return;
    const ok = await confirmDialog(`سيتم حذف المرحلة «${s.name_ar || s.key}» من هذه المسودة.`, { title: "حذف مرحلة", ok: "حذف", danger: true });
    if (!ok) return;
    const { i, j } = S.sel, step = steps()[i];
    if (isPar(step)) {
      step.parallel.splice(j, 1);
      if (step.parallel.length === 1) steps()[i] = step.parallel[0];
      else if (!step.parallel.length) steps().splice(i, 1);
    } else steps().splice(i, 1);
    let cleared = 0;
    allStages().forEach(x => { if (x.rework_to === s.key) { delete x.rework_to; cleared++; } });
    if (cleared) toast(`أُزيل الإرجاع إلى هذه المرحلة من ${cleared} مرحلة أخرى`);
    S.sel = null;
    changed(true);
  }
  function move(dir) {
    if (!S.sel) return;
    const i = S.sel.i, k = i + dir, st = steps();
    if (k < 0 || k >= st.length) return;
    [st[i], st[k]] = [st[k], st[i]];
    S.sel = { i: k, j: S.sel.j };
    changed(true);
  }
  async function save(quiet = false) {
    const v = ver();
    const r = await api.put(`/workflows/${id}/versions/${v.id}`, { definition: S.def, change_note: S.note !== undefined ? S.note || null : undefined });
    v.definition = clone(S.def);
    v.change_note = r.change_note;
    S.dirty = false; S.note = undefined;
    S.errors = r.errors || [];
    drawToolbar(); drawErrors(); drawVersions();
    if (!quiet) toast(S.errors.length ? `تم الحفظ — توجد ${S.errors.length} ملاحظة تحقق` : "تم الحفظ والمسار صالح للنشر", S.errors.length ? "" : "ok");
    return S.errors;
  }
  async function validate() {
    if (editable() && S.dirty) { await save(); return S.errors; }
    const r = await api.post(`/workflows/${id}/versions/${S.vid}/validate`);
    S.errors = r.errors || [];
    drawErrors();
    toast(S.errors.length ? `توجد ${S.errors.length} ملاحظة تحقق` : "المسار صالح", S.errors.length ? "bad" : "ok");
    return S.errors;
  }
  async function publish() {
    const errs = S.dirty ? await save(true) : (await api.post(`/workflows/${id}/versions/${S.vid}/validate`)).errors || [];
    S.errors = errs; drawErrors();
    if (errs.length) { toast("صحّح ملاحظات التحقق قبل النشر", "bad"); return; }
    const v = ver(), active = S.wf.versions.find(x => x.status === "active");
    const ok = await confirmDialog(`سيصبح الإصدار ${v.version_no} هو الإصدار النشط وتستخدمه الطلبات الجديدة عند تقديمها${active ? `، ويُحال الإصدار ${active.version_no} للتقاعد` : ""}. الطلبات الجارية تكمل على الإصدار الذي بدأت عليه ولا تتأثر، ولا يمكن تعديل الإصدار بعد نشره.`, { title: "نشر الإصدار", ok: "نشر" });
    if (!ok) return;
    let r;
    try { r = await api.post(`/workflows/${id}/versions/${v.id}/publish`); }
    catch (e) { if (Array.isArray(e.details)) { S.errors = e.details; drawErrors(); } throw e; }
    toast(r.note || "تم نشر الإصدار", "ok");
    await loadWf(v.id);
  }
  async function newVersion() {
    const ok = await confirmDialog("سيُنشأ إصدار مسودة جديد بنسخة من الإصدار النشط لتعديله ثم نشره. الطلبات الجارية لا تتأثر.", { title: "إنشاء إصدار جديد", ok: "إنشاء" });
    if (!ok) return;
    const v = await api.post(`/workflows/${id}/versions`, {});
    toast(`تم إنشاء الإصدار ${v.version_no} كمسودة`, "ok");
    await loadWf(v.id);
  }
  async function switchVersion(v) {
    if (v.id === S.vid) return;
    if (S.dirty && !(await confirmDialog("لديك تغييرات غير محفوظة على المسودة. هل تريد تجاهلها؟", { title: "تغييرات غير محفوظة", ok: "تجاهل التغييرات", danger: true }))) return;
    useVersion(v);
  }
  async function toggleActive() {
    const on = S.wf.is_active;
    const ok = await confirmDialog(on ? "عند الإيقاف لا يمكن بدء طلبات جديدة على هذا المسار؛ الطلبات الجارية تكمل مسارها." : "سيُفعّل المسار للطلبات الجديدة المرتبطة به.",
      { title: on ? "إيقاف المسار" : "تفعيل المسار", ok: on ? "إيقاف" : "تفعيل", danger: on });
    if (!ok) return;
    await api.post(`/workflows/${id}/active`, { is_active: !on });
    S.wf.is_active = !on;
    toast(on ? "تم إيقاف المسار" : "تم تفعيل المسار", "ok");
    drawHead();
  }

  // ---------------------------------------------------------------- drawing
  function drawHead() {
    const w = S.wf;
    const av = w.versions.find(v => v.id === w.active_version_id);
    replace(headHost, pageHead({
      title: w.name_ar,
      sub: h("span", { class: "row wrap" }, h("span", { class: "mono" }, w.code), w.is_active ? badge("active", "مفعّل") : badge("inactive", "موقوف"),
        av ? h("span", { class: "small muted" }, `الإصدار النشط: ${av.version_no}`) : h("span", { class: "badge warn" }, "لا يوجد إصدار منشور"),
        (w.request_types || []).length ? h("span", { class: "small muted" }, "يستخدمه: " + w.request_types.map(t => t.name_ar).join("، ")) : null),
      crumbs: [{ label: "مسارات العمل", href: "/workflows" }, { label: w.name_ar }],
      actions: [canPublish ? btn(w.is_active ? "إيقاف المسار" : "تفعيل المسار", toggleActive, { kind: w.is_active ? "danger" : "ok", ic: w.is_active ? "x" : "check" }) : null],
    }));
  }
  function drawVersions() {
    const vers = S.wf.versions, v = ver();
    const hasDraft = vers.some(x => x.status === "draft");
    const noteIn = v && editable() ? input("change_note", { value: S.note !== undefined ? S.note : v.change_note || "", placeholder: "ملخص التغييرات في هذا الإصدار" }) : null;
    if (noteIn) noteIn.addEventListener("input", () => { S.note = noteIn.value; S.dirty = true; drawToolbar(); });
    replace(verBar, h("div", { class: "col" },
      h("div", { class: "row wrap" }, h("div", { class: "ver-list grow" }, vers.map(x => {
        const [tone, lbl] = VSTATUS[x.status] || ["", x.status];
        const b = h("button", { type: "button", class: ["ver-chip", x.id === S.vid && "on"], title: x.change_note || "" },
          h("b", null, `الإصدار ${x.version_no}`), h("span", { class: ["badge", tone] }, lbl), h("span", { class: "tiny muted" }, `${num(x.instances)} طلب`));
        b.addEventListener("click", () => switchVersion(x));
        return b;
      })), !hasDraft && canEdit ? btn("إنشاء إصدار جديد", newVersion, { small: true, kind: "primary", ic: "plus" }) : null),
      v ? h("div", { class: "grid g-2" },
        dl([["أنشأه", v.created_by_name ? `${v.created_by_name} — ${dt(v.created_at)}` : dt(v.created_at)],
          ["نشره", v.published_at ? (v.published_by_name ? `${v.published_by_name} — ` : "") + dt(v.published_at) : null]]),
        noteIn ? field("ملاحظة التغيير", noteIn) : dl([["ملاحظة التغيير", v.change_note]])) : null));
  }
  function drawToolbar() {
    const v = ver();
    if (!v) return replace(toolbar, h("span", { class: "muted small" }, "لا توجد إصدارات"));
    if (!editable()) {
      const why = !canEdit ? "لا تملك صلاحية تعديل مسارات العمل — العرض للاطلاع فقط."
        : `الإصدار ${v.version_no} ${v.status === "active" ? "منشور" : "متقاعد"} وغير قابل للتعديل؛ الطلبات التي بدأت عليه تكمل به. لإجراء تغييرات أنشئ إصدارًا جديدًا.`;
      return replace(toolbar, h("div", { class: "row grow" }, icon("lock", "ic ic-sm"), h("span", { class: "small muted grow" }, why)),
        btn("تحقق", validate, { small: true, ic: "check" }));
    }
    const step = S.sel ? steps()[S.sel.i] : null;
    const par = isPar(step);
    let joinSeg = null;
    if (par) {
      joinSeg = h("div", { class: "segmented", title: "شرط اكتمال الخطوة المتوازية" }, [["all", "دمج: جميع الفروع"], ["any", "دمج: أي فرع"]].map(([k, l]) => {
        const b = h("button", { type: "button", class: (step.join || "all") === k ? "on" : "" }, l);
        b.addEventListener("click", () => { step.join = k; changed(true); });
        return b;
      }));
    }
    replace(toolbar,
      btn("إضافة مرحلة", addStage, { small: true, kind: "primary", ic: "plus", title: S.sel ? "تُضاف بعد الخطوة المحددة" : "تُضاف في نهاية المسار" }),
      btn("فرع متوازٍ", addParallel, { small: true, ic: "layers", disabled: !S.sel, title: "إضافة مرحلة تعمل بالتوازي مع الخطوة المحددة" }),
      btn("↑ تقديم", () => move(-1), { small: true, disabled: !S.sel || S.sel.i === 0, title: "تحريك الخطوة لأعلى" }),
      btn("↓ تأخير", () => move(1), { small: true, disabled: !S.sel || S.sel.i >= steps().length - 1, title: "تحريك الخطوة لأسفل" }),
      joinSeg, par ? btn("فصل كمرحلة مستقلة", splitOut, { small: true }) : null,
      btn("حذف المرحلة", removeStage, { small: true, kind: "danger", ic: "trash", disabled: !S.sel }),
      h("span", { class: "grow" }),
      S.dirty ? h("span", { class: "dirty-dot" }, "● تغييرات غير محفوظة") : h("span", { class: "tiny muted" }, "محفوظ"),
      btn("تحقق", validate, { small: true, ic: "check" }),
      btn("حفظ المسودة", () => save(), { small: true, kind: "primary" }),
      canPublish ? btn("نشر الإصدار", publish, { small: true, kind: "ok", ic: "send" }) : null);
  }
  function drawErrors() {
    if (S.errors === null) return replace(errBox);
    replace(errBox, S.errors.length
      ? h("div", { class: "err-box mt-12" }, h("div", { class: "row" }, icon("alert", "ic ic-sm"), h("b", null, `ملاحظات التحقق (${S.errors.length})`)),
        h("ul", { class: "small mt-8 err-list" }, S.errors.map(e => h("li", null, typeof e === "string" ? e : JSON.stringify(e)))))
      : h("div", { class: "note info mt-12 row" }, icon("check", "ic ic-sm"), "المسار صالح ويمكن نشره."));
  }
  function stageCard(s, i, j, par) {
    const sel = !!S.sel && S.sel.i === i && S.sel.j === j;
    const rw = s.rework_to ? allStages().find(x => x.key === s.rework_to) : null;
    const el = h("div", { class: ["wb-stage", sel && "sel"], tabindex: "0", role: "button", "aria-pressed": String(sel), title: "اضغط لعرض خصائص المرحلة" },
      s.condition ? h("span", { class: "cond", title: condSummary(s.condition) }, "مشروطة") : null,
      h("div", { class: "top" }, h("span", { class: "k" }, h("span", { class: "no" }, par ? `${i + 1}.${j + 1}` : String(i + 1)), " ", h("span", { class: "mono" }, s.key || "؟")),
        h("span", { class: ["badge", KIND_TONE[s.kind]] }, (meta.stage_kinds || {})[s.kind] || s.kind || "—")),
      h("div", { class: "nm" }, s.name_ar || h("span", { class: "faint" }, "بدون اسم")),
      h("div", { class: "meta" }, icon("user", "ic ic-sm"), h("span", null, assigneeSummary(s))),
      s.sla_hours ? h("div", { class: "meta" }, icon("clock", "ic ic-sm"), h("span", null, `المهلة ${s.sla_hours} ساعة`)) : null,
      s.authority_action ? h("div", { class: "meta" }, icon("scale", "ic ic-sm"), h("span", { class: "mono" }, s.authority_action)) : null,
      s.condition ? h("div", { class: "meta cond-sum" }, icon("info", "ic ic-sm"), h("span", null, "إذا: " + condSummary(s.condition))) : null,
      s.rework_to ? h("div", { class: "rw" }, "↩ الإرجاع إلى: ", rw ? rw.name_ar : s.rework_to) : null,
      s.required === false ? h("div", { class: "tiny muted" }, "مرحلة غير إلزامية") : null);
    el.addEventListener("click", () => selectStage(i, j));
    el.addEventListener("keydown", e => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); selectStage(i, j); } });
    return el;
  }
  function drawCanvas() {
    const st = steps();
    if (!st.length) {
      return replace(canvas, empty("لا توجد مراحل بعد", editable() ? "ابدأ بإضافة المرحلة الأولى من شريط الأدوات" : "", "flow"));
    }
    replace(canvas,
      h("div", { class: "wb-cap" }, icon("play", "ic ic-sm"), "تقديم الطلب"),
      st.map((step, i) => {
        const par = isPar(step);
        return h("div", { class: ["wb-step", par && "par"], role: "listitem" },
          par ? h("div", { class: "par-lbl" }, `خطوة متوازية — ${step.join === "any" ? "يكفي اكتمال أحد الفروع" : "يلزم اكتمال جميع الفروع"}`) : null,
          stagesOf(step).map((s, j) => stageCard(s, i, j, par)));
      }),
      h("div", { class: "wb-cap end" }, icon("check", "ic ic-sm"), "اكتمال المسار — الطلب جاهز للإغلاق"));
  }

  function condEditor(s, ro) {
    const host = h("div", { class: "col gap-4" });
    const blank = () => ({ field: "priority", op: "eq", value: "" });
    const draw = () => {
      const c = s.condition;
      const mode = !c ? "none" : c.all ? "all" : c.any ? "any" : "one";
      const list = mode === "one" ? [c] : mode === "none" ? [] : c[mode];
      if (list.some(r => r && (r.all || r.any))) { // nested groups: edit as JSON
        const ta = textarea("cjson", { rows: 7, dir: "ltr", class: "input mono", value: JSON.stringify(c, null, 2), disabled: ro });
        ta.addEventListener("change", () => {
          try { s.condition = JSON.parse(ta.value); ta.classList.remove("invalid"); changed(false); } catch { ta.classList.add("invalid"); toast("صيغة JSON غير صالحة", "bad"); }
        });
        return replace(host, h("div", { class: "tiny muted" }, "شرط مركب بمجموعات متداخلة — يُحرر بصيغة JSON."), ta,
          ro ? null : btn("إزالة الشرط", () => { delete s.condition; draw(); changed(false); }, { small: true, kind: "ghost" }));
      }
      const modeSel = select("cmode", [["none", "بدون شرط — تُنفّذ دائمًا"], ["one", "قاعدة واحدة"], ["all", "جميع القواعد متحققة (و)"], ["any", "أي قاعدة متحققة (أو)"]], mode, { disabled: ro });
      modeSel.addEventListener("change", () => {
        const m = modeSel.value, rules = list.length ? list : [blank()];
        if (m === "none") delete s.condition;
        else if (m === "one") s.condition = rules[0];
        else s.condition = { [m]: rules };
        draw(); changed(false);
      });
      const rows = list.map((r, idx) => {
        const fIn = input("cf", { value: r.field || "", dir: "ltr", list: "wb-cond-fields", placeholder: "الحقل", disabled: ro, "aria-label": "الحقل" });
        const opSel = select("op", (meta.operators || Object.keys(OPS_AR)).map(o => [o, OPS_AR[o] || o]), r.op || "eq", { disabled: ro, "aria-label": "العامل" });
        const vIn = input("cv", { value: fmtVal(r.value), placeholder: ["in", "not_in"].includes(r.op) ? "قيم مفصولة بفواصل" : "القيمة", disabled: ro, "aria-label": "القيمة" });
        vIn.classList.toggle("hidden", NO_VALUE.includes(r.op));
        fIn.addEventListener("input", () => { r.field = fIn.value.trim(); changed(false); });
        opSel.addEventListener("change", () => {
          r.op = opSel.value;
          if (NO_VALUE.includes(r.op)) delete r.value; else r.value = coerce(r.field, r.op, vIn.value);
          vIn.classList.toggle("hidden", NO_VALUE.includes(r.op));
          vIn.placeholder = ["in", "not_in"].includes(r.op) ? "قيم مفصولة بفواصل" : "القيمة";
          changed(false);
        });
        vIn.addEventListener("input", () => { r.value = coerce(r.field, r.op, vIn.value); changed(false); });
        const rm = !ro && list.length > 1 ? h("button", { type: "button", class: "icon-btn sm", title: "حذف القاعدة", onclick: () => { list.splice(idx, 1); draw(); changed(false); } }, icon("x")) : null;
        return h("div", { class: "cond-rule" }, fIn, opSel, vIn, rm);
      });
      replace(host, modeSel, rows,
        !ro && (mode === "all" || mode === "any") ? h("div", null, btn("إضافة قاعدة", () => { list.push(blank()); draw(); changed(false); }, { small: true, ic: "plus", kind: "ghost" })) : null,
        mode !== "none" ? h("div", { class: "hint" }, "عند عدم تحقق الشرط تُتخطى المرحلة ويُسجَّل سبب التخطي. الحقول المخصصة تُكتب بصيغة custom.اسم_الحقل؛ القيم الرقمية تُحفظ كأرقام و true/false كقيم منطقية.") : null);
    };
    draw();
    return host;
  }

  function drawInspector() {
    const s = selStage();
    if (!s) {
      return replace(insp, card("خصائص المرحلة", h("div", { class: "col" },
        empty("اختر مرحلة من المخطط", "لعرض خصائصها" + (editable() ? " وتعديلها" : ""), "flow"),
        h("div", { class: "small muted" }, `عدد الخطوات: ${steps().length} — عدد المراحل: ${allStages().length}`))));
    }
    const ro = !editable();
    const i = S.sel.i;
    s.assignee = s.assignee || { mode: "request_owner" };
    const a = s.assignee;
    const onIn = (el, fn) => { el.addEventListener("input", () => { fn(el); changed(false); }); return el; };

    const key = input("key", { value: s.key || "", dir: "ltr", disabled: ro, maxlength: 40 });
    key.addEventListener("change", () => {
      const nk = key.value.trim();
      if (!/^[A-Za-z0-9_-]{1,40}$/.test(nk)) { toast("المفتاح يقبل حروفًا لاتينية وأرقامًا و _ و - فقط", "bad"); key.value = s.key; return; }
      if (nk !== s.key && stageKeys().has(nk)) { toast("المفتاح مستخدم لمرحلة أخرى", "bad"); key.value = s.key; return; }
      const old = s.key;
      s.key = nk;
      allStages().forEach(x => { if (x.rework_to === old) x.rework_to = nk; });
      changed(true);
    });
    const nameAr = onIn(input("name_ar", { value: s.name_ar || "", disabled: ro }), el => { s.name_ar = el.value; });
    const nameEn = onIn(input("name_en", { value: s.name_en || "", dir: "ltr", disabled: ro }), el => { s.name_en = el.value; });
    const kind = select("kind", Object.entries(meta.stage_kinds || {}), s.kind, { disabled: ro });
    kind.addEventListener("change", () => { s.kind = kind.value; changed(true); });
    const mode = select("mode", Object.entries(meta.assignee_modes || {}), a.mode, { disabled: ro });
    mode.addEventListener("change", () => { s.assignee = { mode: mode.value }; changed(true); });

    let modeFields = null;
    if (a.mode === "role") {
      const r = select("role", [["", "— اختر الدور —"], ...(meta.roles || []).map(x => [x.code, x.name_ar])], a.role || "", { disabled: ro });
      r.addEventListener("change", () => { a.role = r.value || undefined; changed(false); });
      const sc = checkbox("scope", "من يحمل الدور ضمن إدارة الطلب فقط", a.scope === "request_department");
      const scIn = sc.querySelector("input");
      scIn.disabled = ro;
      scIn.addEventListener("change", () => { if (scIn.checked) a.scope = "request_department"; else delete a.scope; changed(false); });
      modeFields = [field("الدور", r, { required: true }), sc];
    } else if (a.mode === "user") {
      const u = select("user", [["", "— اختر المستخدم —"], ...users.map(x => [x.id, `${x.name}${x.unit ? " — " + x.unit : ""}`])], a.user_id || "", { disabled: ro });
      u.addEventListener("change", () => { a.user_id = u.value || undefined; changed(false); });
      modeFields = [field("المستخدم", u, { required: true })];
    } else if (a.mode === "position") {
      const ps = select("position_id", [["", "— اختر المنصب —"], ...(meta.positions || []).map(p => [p.id, `${p.title_ar} — ${p.unit}`])], a.position_id || "", { disabled: ro });
      ps.addEventListener("change", () => { a.position_id = ps.value || undefined; changed(false); });
      modeFields = [field("المنصب", ps, { required: true, hint: "تُسند المرحلة لشاغلي المنصب الحاليين" })];
    } else if (a.mode === "authority") {
      modeFields = [field("رمز السلطة", onIn(input("action", { value: a.action || "", dir: "ltr", list: "wb-auth-actions", disabled: ro }), el => { a.action = el.value.trim() || undefined; }),
        { required: !s.authority_action, hint: "تُسند المرحلة لأصحاب السلطة السارية لهذا الرمز في مصفوفة السلطات" })];
    }

    const sla = onIn(input("sla_hours", { type: "number", min: "1", value: s.sla_hours ?? "", dir: "ltr", disabled: ro }), el => {
      const n = parseInt(el.value, 10);
      if (n > 0) s.sla_hours = n; else delete s.sla_hours;
    });
    const showAuth = APPROVAL_KINDS.includes(s.kind) || !!s.authority_action;
    const auth = showAuth ? onIn(input("authority_action", { value: s.authority_action || "", dir: "ltr", list: "wb-auth-actions", disabled: ro }), el => {
      const v = el.value.trim(); if (v) s.authority_action = v; else delete s.authority_action;
    }) : null;

    const earlier = steps().slice(0, i).flatMap(stagesOf);
    const rwSel = select("rework_to", [["", "— الخطوة السابقة مباشرة —"], ...earlier.map(x => [x.key, `${x.name_ar || x.key} (${x.key})`]),
      ...(s.rework_to && !earlier.some(x => x.key === s.rework_to) ? [[s.rework_to, `${s.rework_to} — غير صالح (ليست مرحلة سابقة)`]] : [])], s.rework_to || "", { disabled: ro });
    rwSel.addEventListener("change", () => { if (rwSel.value) s.rework_to = rwSel.value; else delete s.rework_to; changed(false); });

    const req = checkbox("required", "مرحلة إلزامية (مهمتها ضمن المهام الإلزامية لإغلاق الطلب)", s.required !== false);
    const reqIn = req.querySelector("input");
    reqIn.disabled = ro;
    reqIn.addEventListener("change", () => { s.required = reqIn.checked; changed(false); });
    const instr = onIn(textarea("instructions", { rows: 3, value: s.instructions || "", disabled: ro }), el => { if (el.value.trim()) s.instructions = el.value; else delete s.instructions; });

    const decisions = ((meta.decisions || {})[s.kind] || []).map(d => L.decision[d] || d);
    const step = steps()[i];
    replace(insp, card("خصائص المرحلة", h("div", { class: "col" },
      isPar(step) ? h("div", { class: "note small" }, `ضمن خطوة متوازية (${step.key}) — ${step.join === "any" ? "يكفي اكتمال أحد الفروع لاكتمال الخطوة" : "يلزم اكتمال جميع الفروع"}`) : null,
      h("div", { class: "form-grid" },
        field("المفتاح", key, { required: true, hint: "معرّف فريد داخل المسار" }), field("نوع المرحلة", kind, { required: true }),
        field("الاسم بالعربية", nameAr, { required: true, span2: true }), field("الاسم بالإنجليزية", nameEn, { span2: true })),
      decisions.length ? h("div", { class: "tiny muted" }, "القرارات المتاحة: " + decisions.join("، ")) : null,
      h("div", { class: "section-title" }, "المسؤول عن المرحلة"),
      field("طريقة التحديد", mode, { required: true }), modeFields,
      h("div", { class: "section-title" }, "المهلة والسلطة"),
      h("div", { class: "form-grid" }, field("المهلة (ساعات)", sla, { hint: "تُحسب منها مواعيد الاستحقاق والتصعيد" }),
        auth ? field("رمز سلطة الاعتماد", auth, { hint: "يُشترط وجود سلطة سارية به عند الاعتماد أو الرفض" }) : null),
      h("div", { class: "section-title" }, "الإرجاع والتعليمات"),
      field("عند الإرجاع للتعديل يعود الطلب إلى", rwSel),
      req, field("تعليمات للمسؤول", instr, { hint: "تظهر كوصف لمهمة المرحلة" }),
      h("div", { class: "section-title" }, "شرط التنفيذ"),
      condEditor(s, ro))));
  }

  function drawAll() { drawHead(); drawVersions(); drawToolbar(); drawCanvas(); drawInspector(); drawErrors(); }

  const root = h("div", null, headHost, dlAuth, dlFields,
    card("الإصدارات", verBar),
    h("div", { class: "card mt-12" }, h("div", { class: "card-b" }, toolbar)),
    errBox,
    h("div", { class: "wb mt-12" }, h("div", { class: "wb-main" }, canvas), insp));
  const onUnload = e => {
    if (!root.isConnected) { window.removeEventListener("beforeunload", onUnload); return; }
    if (S.dirty) { e.preventDefault(); e.returnValue = ""; }
  };
  window.addEventListener("beforeunload", onUnload);
  await loadWf(query.v);
  return root;
}
