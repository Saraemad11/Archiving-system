// Requests: list, create, Unified Request Workspace.
import { api } from "../core/api.js";
import { stageSteps, WORK_STAGES } from "./stage-decision.js";
import { go, setQuery } from "../core/router.js";
import { can, uid } from "../core/session.js";
import * as lk from "../core/lookups.js";
import { dt, rel, L } from "../core/fmt.js";
import {
  h, replace, icon, pageHead, card, table, pager, badge, levelBadge, priority, btn, linkBtn, field, input, select, textarea,
  checkbox, formValues, modal, confirmDialog, toast, toastErr, tabs, timeline, processBar, section, empty, dl, kpi, avatar, debounce,
} from "../core/ui.js";

const STATUS_OPTS = [["", "كل الحالات"], ["draft", "مسودة"], ["in_progress", "قيد التنفيذ"], ["pending_closure", "بانتظار الإغلاق"], ["closed", "مغلق"], ["rejected", "مرفوض"], ["cancelled", "ملغى"]];

export async function list(_, query) {
  const state = { box: query.box || "", status: query.status || "", q: query.q || "", type_id: query.type_id || "", priority: query.priority || "", page: +query.page || 1, overdue: query.overdue === "1" };
  const types = await lk.requestTypes();
  const body = h("div");
  const load = () => section(body, async () => {
    setQuery({ ...state, overdue: state.overdue ? "1" : "", page: state.page > 1 ? state.page : "" });
    const r = await api.get("/requests", { ...state, overdue: state.overdue || undefined });
    return h("div", null, table({
      rows: r.items, onRow: x => go("/requests/" + x.id),
      columns: [
        { label: "الرقم", render: x => h("span", { class: "mono" }, x.request_number) },
        { label: "العنوان", render: x => h("div", null, h("a", { href: "#/requests/" + x.id, class: "bold" }, x.title), h("div", { class: "tiny muted" }, x.type && x.type.name_ar)) },
        { label: "المرحلة الحالية", render: x => x.current_stage ? h("span", { class: "small" }, x.current_stage) : null },
        { label: "التقدم", render: x => h("div", { class: "row", style: { minWidth: "110px" } }, h("div", { class: "progress grow" }, h("i", { style: { width: (x.progress || 0) + "%" } })), h("span", { class: "tiny" }, (x.progress || 0) + "%")) },
        { label: "الحالة", render: x => badge(x.status) },
        { label: "الأولوية", render: x => priority(x.priority) },
        { label: "المالك", render: x => x.owner && x.owner.name },
        { label: "الموعد", render: x => x.deadline ? h("span", { class: x.overdue ? "pri-urgent bold small" : "small" }, dt(x.deadline, false)) : null },
        { label: "آخر تحديث", render: x => h("span", { class: "small muted" }, rel(x.updated_at)) },
      ],
      emptyText: "لا توجد طلبات ضمن نطاقك",
    }), pager(r, p => { state.page = p; load(); }));
  });
  const q = input("q", { placeholder: "بحث بالرقم أو العنوان", value: state.q });
  q.addEventListener("input", debounce(() => { state.q = q.value.trim(); state.page = 1; load(); }));
  const st = select("status", STATUS_OPTS, state.status, { onchange: e => { state.status = e.target.value; state.page = 1; load(); } });
  const ty = select("type", [["", "كل الأنواع"], ...types.map(t => [t.id, t.name_ar])], state.type_id, { onchange: e => { state.type_id = e.target.value; state.page = 1; load(); } });
  const pr = select("priority", [["", "كل الأولويات"], ...Object.entries(L.priority)], state.priority, { onchange: e => { state.priority = e.target.value; load(); } });
  const seg = h("div", { class: "segmented" }, [["", "كل ما يخصني"], ["mine", "طلباتي"], ["assigned", "المسندة إليّ"]].map(([v, l]) => {
    const b = h("button", { type: "button", class: state.box === v ? "on" : "" }, l);
    b.addEventListener("click", () => { state.box = v; state.page = 1; seg.querySelectorAll("button").forEach(x => x.classList.toggle("on", x === b)); load(); });
    return b;
  }));
  const od = checkbox("overdue", "المتأخرة فقط", state.overdue);
  od.querySelector("input").addEventListener("change", e => { state.overdue = e.target.checked; load(); });
  load();
  return h("div", null,
    pageHead({ title: "الطلبات", sub: "كل إجراء إداري أو مستندي يبدأ بطلب ويمر بمسار عمل واضح", actions: [
      can("requests.export") ? btn("تصدير CSV", async () => { const r = await api.raw("/requests/export", { status: state.status, type_id: state.type_id, q: state.q }); const b = await r.blob(); const a = h("a", { href: URL.createObjectURL(b), download: "requests.csv" }); a.click(); }, { ic: "download" }) : null,
      can("requests.create") ? linkBtn("طلب جديد", "/requests/new", { kind: "primary", ic: "plus" }) : null] }),
    card(null, h("div", { class: "filters" }, seg, q, st, ty, pr, od)),
    h("div", { class: "card mt-12" }, body));
}

export async function create(_, query) {
  const [types, units, levels] = await Promise.all([lk.requestTypes(), lk.units(), lk.levels()]);
  const usable = types.filter(t => !["outgoing_letter", "incoming_letter", "hr_leave"].includes(t.code));
  const typeSel = select("request_type_id", usable.map(t => [t.id, t.name_ar]), query.type || usable[0] && usable[0].id);
  const custom = h("div", { class: "form-grid span-2" });
  const drawCustom = () => {
    const t = usable.find(x => x.id === typeSel.value);
    replace(custom, (t && t.fields_schema || []).map(f => f.type === "checkbox" ? h("div", { class: "field" }, checkbox("cf_" + f.key, f.label_ar)) :
      field(f.label_ar, input("cf_" + f.key, { type: f.type === "number" ? "number" : f.type === "date" ? "date" : "text" }), { required: f.required })));
  };
  typeSel.addEventListener("change", drawCustom);
  drawCustom();
  const form = h("form", { class: "form-grid" },
    field("نوع الطلب", typeSel, { required: true }),
    field("الأولوية", select("priority", Object.entries(L.priority), "normal")),
    field("عنوان الطلب", input("title", { required: true, minlength: 3 }), { required: true, span2: true }),
    field("الوصف والتفاصيل", textarea("description", { rows: 4 }), { span2: true }),
    field("الإدارة", select("department_id", [["", "إدارتي"], ...units.map(u => [u.id, u.name])], "")),
    field("الموعد النهائي", input("deadline", { type: "datetime-local" })),
    field("درجة السرية", select("confidentiality_level_id", [["", "بدون"], ...levels.map(l => [l.id, l.name_ar])], "")),
    custom);
  const submit = async (andSubmit) => {
    const v = formValues(form);
    if (!v.title || v.title.length < 3) { toast("أدخل عنوانًا واضحًا للطلب", "bad"); return; }
    const cf = {};
    Object.keys(v).filter(k => k.startsWith("cf_")).forEach(k => { cf[k.slice(3)] = v[k]; delete v[k]; });
    const r = await api.post("/requests", { ...v, department_id: v.department_id || null, confidentiality_level_id: v.confidentiality_level_id || null,
      deadline: v.deadline ? new Date(v.deadline).toISOString() : null, custom_fields: cf, submit: andSubmit });
    toast(`تم إنشاء الطلب ${r.request_number}`, "ok");
    go("/requests/" + r.id);
  };
  return h("div", null,
    pageHead({ title: "طلب جديد", crumbs: [{ label: "الطلبات", href: "/requests" }, { label: "جديد" }] }),
    card("بيانات الطلب", form, { actions: [] }),
    h("div", { class: "row mt-12" }, btn("حفظ كمسودة", () => submit(false)), btn("حفظ وتقديم", () => submit(true), { kind: "primary", ic: "send" })),
    h("div", { class: "note info mt-12" }, "عند التقديم يبدأ مسار العمل المعتمد لنوع الطلب تلقائيًا ويُنشئ المهام ويُبلغ المسؤولين."));
}

// ------------------------------------------------------------ workspace
export async function workspace({ id }) {
  const wrap = h("div");
  const reload = () => section(wrap, async () => build(await api.get("/requests/" + id), reload));
  await reload();
  return wrap;
}

function build(r, reload) {
  const actions = [];
  if (r.can.submit) actions.push(btn("تقديم الطلب", async () => { await api.post(`/requests/${r.id}/submit`); toast("تم التقديم وبدء مسار العمل", "ok"); reload(); }, { kind: "primary", ic: "send" }));
  if (r.can.close) actions.push(btn("إغلاق الطلب", async () => {
    const note = await confirmDialog("سيتم التحقق من قائمة الإغلاق قبل الإغلاق.", { title: "إغلاق الطلب", ok: "إغلاق", reason: true, reasonLabel: "ملاحظة الإغلاق", reasonRequired: false });
    if (note === false) return;
    await api.post(`/requests/${r.id}/close`, { note }); toast("تم إغلاق الطلب", "ok"); reload();
  }, { kind: "ok", ic: "check" }));
  if (r.can.reopen) actions.push(btn("إعادة فتح", () => reopenDialog(r, reload), { ic: "refresh" }));
  if (r.can.cancel) actions.push(btn("إلغاء", async () => {
    const reason = await confirmDialog("سيتم إلغاء الطلب وإيقاف مساره ومهامه المفتوحة مع الاحتفاظ بالسجل.", { title: "إلغاء الطلب", ok: "إلغاء الطلب", danger: true, reason: true });
    if (!reason) return; await api.post(`/requests/${r.id}/cancel`, { reason }); toast("تم الإلغاء", "ok"); reload();
  }, { kind: "danger", ic: "x" }));

  const myStages = r.my_active_stages.length ? card("مطلوب منك الآن", h("div", { class: "col" }, r.my_active_stages.map(s => stageActions(r, s, reload))), { cls: "", actions: [] }) : null;
  const overview = card("نظرة عامة", h("div", { class: "grid g-2" },
    dl([["نوع الطلب", r.type && r.type.name_ar], ["المالك", r.owner && r.owner.name], ["الإدارة", r.department && r.department.name], ["الأولوية", priority(r.priority)],
      ["درجة السرية", r.confidentiality ? levelBadge(r.confidentiality) : null]]),
    dl([["تاريخ الإنشاء", dt(r.created_at)], ["تاريخ التقديم", r.submitted_at ? dt(r.submitted_at) : null], ["الموعد النهائي", r.deadline ? h("span", { class: r.overdue ? "pri-urgent bold" : "" }, dt(r.deadline)) : null],
      ["تاريخ الإغلاق", r.closed_at ? dt(r.closed_at) : null], ["سبب التأخير", r.delay_reason]])),
    { actions: [r.can.edit ? btn("تعديل", () => editDialog(r, reload), { small: true, ic: "edit" }) : null] });
  const desc = r.description ? h("div", { class: "note mt-12", style: { whiteSpace: "pre-wrap" } }, r.description) : null;
  const custom = (r.fields_schema || []).length ? dl(r.fields_schema.map(f => [f.label_ar, f.type === "checkbox" ? (r.custom_fields[f.key] ? "نعم" : "لا") : r.custom_fields[f.key]])) : null;

  const tabBody = h("div");
  const T = {
    timeline: () => timelineTab(r),
    tasks: () => tasksTab(r, reload),
    docs: () => docsTab(r, reload),
    approvals: () => approvalsTab(r),
    comments: () => commentsTab(r, reload),
    delivery: () => deliveryTab(r),
    access: () => accessTab(r),
    closure: () => closureTab(r),
  };
  const showTab = k => section(tabBody, async () => T[k]());
  const tabBar = tabs([
    { key: "timeline", label: "سجل النشاط" }, { key: "tasks", label: "المهام", count: r.tasks.length }, { key: "docs", label: "المستندات والإصدارات", count: r.documents.length },
    { key: "approvals", label: "سجل الاعتمادات", count: r.approvals.length }, { key: "comments", label: "التعليقات", count: r.comments.length },
    r.letters.length ? { key: "delivery", label: "الخطابات والإرسال" } : null, { key: "access", label: "صلاحيات الوصول" }, { key: "closure", label: "قائمة الإغلاق والأرشفة" },
  ].filter(Boolean), "timeline", showTab);
  showTab("timeline");

  return h("div", null,
    pageHead({ title: r.title, sub: h("span", { class: "row wrap" }, h("span", { class: "mono" }, r.request_number), badge(r.status), r.overdue ? h("span", { class: "badge bad" }, "متأخر") : null),
      crumbs: [{ label: "الطلبات", href: "/requests" }, { label: r.request_number }], actions }),
    card("مسار التنفيذ", processBar(r.process, { under: nowStrip(r) }), { actions: [] }),
    myStages ? h("div", { class: "mt-12" }, myStages) : null,
    h("div", { class: "grid g-side mt-12" },
      h("div", null, overview, desc, custom ? card("بيانات إضافية", custom) : null, h("div", { class: "card mt-12" }, h("div", { class: "card-b" }, tabBar, tabBody))),
      h("div", null, sideCard(r))));
}

// One line under the stage bar that answers: where is it, who has it, what is needed from me, who is next.
export function nowStrip(r) {
  const p = r.process || {};
  const act = (p.stages || []).filter(s => s.status === "active");
  const returned = (p.stages || []).some(s => s.status === "returned");
  const who = act.flatMap(s => (s.assignees || []).map(a => a.name));
  const mine = (r.my_active_stages || []).length;
  const cell = (label, value, tone = "") => h("div", { class: ["now-cell", tone] }, h("div", { class: "tiny muted" }, label), h("div", { class: "bold small" }, value || "—"));
  const done = ["closed", "completed", "pending_closure", "rejected", "cancelled"].includes(r.status);
  return h("div", { class: "now-strip" },
    cell("أين وصل الطلب", done ? ({ closed: "مغلق", completed: "مكتمل", pending_closure: "بانتظار الإغلاق", rejected: "مرفوض", cancelled: "ملغى" })[r.status]
      : act.map(s => s.name_ar).join(" + ") || "لم يبدأ"),
    cell("المسؤول الآن", who.join("، ")),
    cell("المطلوب منك", mine ? "قرار في «مطلوب منك الآن» أدناه" : "لا شيء الآن", mine ? "you" : ""),
    cell("بعد ذلك", p.next ? `${p.next.stage}${p.next.candidates && p.next.candidates.length ? " — " + p.next.candidates.join("، ") : ""}` : done ? "—" : "نهاية المسار"),
    r.overdue || returned || r.delay_reason ? cell("تنبيه", [r.overdue ? "متأخر عن الموعد" : null, returned ? "أُعيد للتعديل" : null, r.delay_reason].filter(Boolean).join(" — "), "warn") : null);
}

function sideCard(r) {
  return h("div", { class: "col gap-12" },
    card("المشاركون", h("div", { class: "col" },
      h("div", { class: "row" }, avatar(r.owner.name), h("div", null, h("div", { class: "bold small" }, r.owner.name), h("div", { class: "tiny muted" }, "مالك الطلب"))),
      ...r.assignees.map(a => h("div", { class: "row" }, avatar(a.name), h("div", null, h("div", { class: "small" }, a.name), h("div", { class: "tiny muted" }, a.role === "watcher" ? "متابع" : a.role === "coordinator" ? "منسق" : "مسند إليه")))),
      r.can.assign ? btn("إسناد / إضافة متابع", () => assignDialog(r), { small: true, ic: "plus" }) : null)),
    r.letters.length ? card("الخطابات المرتبطة", h("div", { class: "col" }, r.letters.map(l => h("a", { href: "#/letters/" + l.id, class: "row" }, icon(l.direction === "incoming" ? "inbox" : "send"),
      h("div", { class: "grow" }, h("div", { class: "mono small" }, l.letter_number || "يُمنح عند الإصدار"), h("div", { class: "tiny muted" }, l.subject)), badge(l.status))))) : null,
    r.process && r.process.next ? card("الخطوة التالية", h("div", { class: "small" }, h("b", null, r.process.next.stage), h("div", { class: "muted" }, r.process.next.candidates.join("، ") || "يُحدد عند الوصول للمرحلة"))) : null,
    r.can.edit || r.owner.id === uid() ? card("سبب التأخير", h("div", { class: "col" }, h("div", { class: "small" }, r.delay_reason || h("span", { class: "faint" }, "لم يُسجل")),
      btn("تسجيل سبب تأخير", async () => { const reason = await confirmDialog("سجّل سبب التأخير ليظهر في المتابعة والتقارير.", { title: "سبب التأخير", ok: "حفظ", reason: true }); if (reason) { await api.post(`/requests/${r.id}/delay-reason`, { reason }); toast("تم الحفظ", "ok"); go("/requests/" + r.id); } }, { small: true }))) : null);
}

function stageActions(r, s, reload) {
  if (WORK_STAGES.includes(s.kind)) {
    return h("div", { class: "stage-detail" },
      h("div", { class: "row between" }, h("div", null, h("b", null, s.name_ar), h("span", { class: "badge mt-8", style: { marginInlineStart: "8px" } }, L.kind[s.kind])),
        s.due_at ? h("span", { class: "small muted" }, "مستحقة: " + dt(s.due_at)) : null),
      h("div", { class: "mt-8" }, stageSteps({ kind: s.kind, requestId: r.id, onDone: reload,
        finish: async () => { await api.post(`/workflow/stages/${s.id}/act`, { decision: "completed", comment: null }); toast("تم تسجيل القرار", "ok"); reload(); } })));
  }
  const comment = textarea("comment", { rows: 2, placeholder: "ملاحظات / سبب القرار (مطلوب عند الإرجاع أو الرفض)" });
  const tone = { completed: "primary", reviewed: "primary", approved: "ok", returned: "", rejected: "danger", forwarded: "", clarification_requested: "" };
  const act = async d => {
    let forward_to;
    if (d === "forwarded") {
      const cands = await api.get(`/workflow/stages/${s.id}/forward-candidates`);
      if (!cands.length) { toast("لا يوجد مراجعون مخولون آخرون في نطاق الطلب", "bad"); return; }
      forward_to = await pick("تحويل إلى", cands.map(c => [c.id, c.name]));
      if (!forward_to) return;
    }
    if (["returned", "rejected", "clarification_requested", "forwarded"].includes(d) && comment.value.trim().length < 3) { comment.classList.add("invalid"); toast("اكتب السبب / الملاحظة", "bad"); return; }
    await api.post(`/workflow/stages/${s.id}/act`, { decision: d, comment: comment.value.trim() || null, forward_to });
    toast("تم تسجيل القرار", "ok");
    window.dispatchEvent(new Event("eims:refresh-badges"));
    reload();
  };
  const hints = { issuance: "أصدر الخطاب رسميًا من صفحة الخطاب لمنحه رقم الصادر — تكتمل المرحلة تلقائيًا.", dispatch: "سجّل الإرسال وإثبات الاستلام من صفحة الخطاب — تكتمل المرحلة عند تأكيد التسليم.", archive: "أرشف المستند الرئيسي من صفحة المستند بعد استكمال بياناته — تكتمل المرحلة تلقائيًا." };
  return h("div", { class: "stage-detail" },
    h("div", { class: "row between" }, h("div", null, h("b", null, s.name_ar), h("span", { class: "badge mt-8", style: { marginInlineStart: "8px" } }, L.kind[s.kind])), s.due_at ? h("span", { class: "small muted" }, "مستحقة: " + dt(s.due_at)) : null),
    hints[s.kind] ? h("div", { class: "note info mt-8" }, hints[s.kind]) : null,
    h("div", { class: "mt-8" }, comment),
    h("div", { class: "row wrap mt-8" }, s.decisions.map(d => btn(L.decision[d] || d, () => act(d), { kind: tone[d] || "", small: true }))));
}

function pick(title, options) {
  return new Promise(resolve => {
    const s = select("x", options, options[0] && options[0][0]);
    let done = false;
    const m = modal({ title, size: "narrow", body: field("", s), footer: [btn("إلغاء", () => m.close()), btn("اختيار", () => { done = true; m.close(); resolve(s.value); }, { kind: "primary" })], onClose: () => { if (!done) resolve(null); } });
  });
}

async function timelineTab(r) {
  const filters = { actor_id: "", action: "", stage_key: "" };
  const box = h("div");
  const users = [...new Map((await api.get(`/requests/${r.id}/timeline`)).filter(e => e.actor_id).map(e => [e.actor_id, e.actor])).entries()];
  const load = async () => replace(box, timeline(await api.get(`/requests/${r.id}/timeline`, filters)));
  const stages = (r.process.stages || []).map(s => [s.key, s.name_ar]);
  await load();
  return h("div", null,
    h("div", { class: "filters mb-12" },
      select("actor", [["", "كل الأشخاص"], ...users], "", { onchange: e => { filters.actor_id = e.target.value; load(); } }),
      select("stage", [["", "كل المراحل"], ...stages], "", { onchange: e => { filters.stage_key = e.target.value; load(); } }),
      select("action", [["", "كل الإجراءات"], ["stage_*", "قرارات المراحل"], ["task_*", "المهام"], ["comment", "التعليقات"], ["document_*", "المستندات"], ["escalated", "التصعيد"]], "", { onchange: e => { filters.action = e.target.value; load(); } })),
    box);
}

function tasksTab(r, reload) {
  const roots = r.tasks.filter(t => !t.parent_task_id);
  const children = id => r.tasks.filter(t => t.parent_task_id === id);
  const rowOf = (t, depth = 0) => [h("div", { class: "row", style: { padding: "8px 0", borderBottom: "1px solid var(--line-2)", paddingInlineStart: depth * 22 + "px" } },
    icon(t.source === "workflow" ? "flow" : "tasks"), h("a", { href: "#/tasks/" + t.id, class: "mono small" }, t.task_number), h("span", { class: "grow" }, t.title),
    h("span", { class: "small muted" }, t.assignees.filter(a => a.active).map(a => a.name).join("، ")), t.due_at ? h("span", { class: t.overdue ? "small pri-urgent bold" : "small muted" }, dt(t.due_at, false)) : null, badge(t.overdue && t.status !== "completed" ? "overdue" : t.status)),
    ...children(t.id).map(c => rowOf(c, depth + 1))];
  return h("div", null,
    r.can.add_task ? h("div", { class: "row end mb-8" }, btn("مهمة جديدة", () => newTaskDialog(r, reload), { small: true, kind: "primary", ic: "plus" })) : null,
    roots.length ? roots.map(t => rowOf(t)) : empty("لا توجد مهام"));
}

async function newTaskDialog(r, reload) {
  const users = await lk.users();
  const parent = select("parent_task_id", [["", "بدون (مهمة رئيسية)"], ...r.tasks.map(t => [t.id, `${t.task_number} — ${t.title}`])], "");
  const assignee = select("assignee", users.map(u => [u.id, `${u.name}${u.unit ? " — " + u.unit : ""}`]), uid());
  const deps = h("select", { class: "input", name: "depends_on", multiple: true, size: 4 }, r.tasks.map(t => h("option", { value: t.id }, `${t.task_number} — ${t.title}`)));
  const form = h("form", { class: "form-grid" }, field("العنوان", input("title"), { required: true, span2: true }), field("الوصف", textarea("description"), { span2: true }),
    field("المسؤول", assignee, { required: true }), field("الموعد النهائي", input("due_at", { type: "datetime-local" })),
    field("الأولوية", select("priority", Object.entries(L.priority), "normal")), field("مهمة فرعية من", parent),
    field("تعتمد على", deps, { span2: true, hint: "لا يمكن البدء/الإنجاز قبل اكتمال هذه المهام" }));
  const m = modal({ title: "مهمة جديدة", body: form, footer: [btn("إلغاء", () => m.close()), btn("إنشاء", async () => {
    const v = formValues(form);
    await api.post("/tasks", { title: v.title, description: v.description || null, request_id: r.id, parent_task_id: v.parent_task_id || null,
      assignee_ids: [v.assignee], due_at: v.due_at ? new Date(v.due_at).toISOString() : null, priority: v.priority, depends_on: v.depends_on || [] });
    m.close(); toast("تم إنشاء المهمة", "ok"); reload();
  }, { kind: "primary" })] });
}

function docsTab(r, reload) {
  return h("div", null,
    r.hidden_documents ? h("div", { class: "note lock mb-8" }, icon("lock"), ` يوجد ${r.hidden_documents} مستند مرتبط خارج نطاق صلاحياتك (لا تظهر بياناته).`) : null,
    table({ rows: r.documents, onRow: d => go("/documents/" + d.id), emptyText: "لا توجد مستندات مرتبطة", columns: [
      { label: "المعرّف", render: d => h("span", { class: "mono" }, d.doc_code) }, { label: "العنوان", render: d => h("a", { href: "#/documents/" + d.id }, d.title) },
      { label: "الدور", render: d => ({ main: "رئيسي", attachment: "مرفق", evidence: "إثبات", draft: "مسودة", reference: "مرجع" })[d.link_role] || d.link_role },
      { label: "السرية", render: d => levelBadge(d.confidentiality) }, { label: "الحالة", render: d => badge(d.status) },
      { label: "الأصل", render: d => d.can_view_original ? h("span", { class: "badge ok" }, "متاح") : h("span", { class: "badge" }, icon("lock"), "مقيد") },
    ] }),
    r.can.attach && can("archive.upload") ? h("div", { class: "row mt-12" }, btn("رفع مستند وربطه", () => go(`/documents/new?request_id=${r.id}`), { small: true, ic: "upload" })) : null);
}

function approvalsTab(r) {
  return table({ rows: r.approvals, emptyText: "لا توجد قرارات بعد", columns: [
    { label: "التاريخ", render: a => dt(a.at) }, { label: "المرحلة", render: a => a.stage }, { label: "القرار", render: a => badge(a.decision === "approved" || a.decision === "reviewed" || a.decision === "completed" ? "completed" : a.decision === "rejected" ? "rejected" : "returned", L.decision[a.decision] || a.decision) },
    { label: "بواسطة", render: a => a.actor }, { label: "سلطة رسمية", render: a => a.with_authority ? h("span", { class: "badge brand" }, icon("scale"), "مُسندة") : null }, { label: "الملاحظات", render: a => a.comment },
  ] });
}

function commentsTab(r, reload) {
  const ta = textarea("body", { rows: 3, placeholder: "اكتب تعليقًا…" });
  return h("div", null,
    r.comments.length ? h("div", { class: "col" }, r.comments.map(c => h("div", { class: "row top" }, avatar(c.author), h("div", { class: "grow" }, h("div", { class: "small" }, h("b", null, c.author), h("span", { class: "muted" }, " — " + dt(c.at))), h("div", { style: { whiteSpace: "pre-wrap" } }, c.body))))) : empty("لا توجد تعليقات"),
    h("hr", { class: "sep" }), ta, h("div", { class: "row end mt-8" }, btn("إضافة تعليق", async () => { if (!ta.value.trim()) return; await api.post(`/requests/${r.id}/comments`, { body: ta.value.trim() }); toast("تمت الإضافة", "ok"); reload(); }, { kind: "primary", small: true })));
}

function deliveryTab(r) {
  return h("div", null, r.dispatches.length ? table({ rows: r.dispatches, columns: [
    { label: "المحاولة", render: d => d.attempt_no }, { label: "الطريقة", render: d => L.method[d.method] || d.method }, { label: "الجهة", render: d => d.recipient_org },
    { label: "الحالة", render: d => badge(d.status) }, { label: "وقت الإرسال", render: d => d.sent_at ? dt(d.sent_at) : null },
    { label: "الاستلام", render: d => d.delivery ? h("div", { class: "small" }, d.delivery.received_by_name || "", d.delivery.recipient_reference_no ? h("div", { class: "mono" }, "رقم الوارد لدى الجهة: " + d.delivery.recipient_reference_no) : null) : null },
    { label: "سبب الفشل", render: d => d.failure_reason },
  ] }) : empty("لم يتم الإرسال بعد", "يتم الإرسال بعد الإصدار الرسمي من صفحة الخطاب", "truck"),
  h("div", { class: "row mt-12" }, r.letters.map(l => linkBtn(`فتح الخطاب ${l.letter_number || ""}`, "/letters/" + l.id, { small: true, ic: "send" }))));
}

function accessTab(r) {
  return h("div", null, h("div", { class: "note mb-12" }, "الوصول إلى المستندات يُقيَّم لحظيًا: المشاركة الحالية في مهمة نشطة تمنح الاطلاع مؤقتًا وتنتهي تلقائيًا بانتهاء المشاركة. الصلاحيات الصريحة أدناه تظهر فقط لمسؤولي صلاحيات المستندات."),
    table({ rows: r.access_grants, emptyText: "لا توجد صلاحيات صريحة ظاهرة لك", columns: [
      { label: "المستند", render: g => h("span", { class: "mono" }, g.doc_code) }, { label: "الجهة", render: g => `${g.grantee_type}: ${g.grantee_id.slice(-6)}` },
      { label: "الصلاحيات", render: g => (g.actions || []).map(a => L.actions[a] || a).join("، ") }, { label: "تنتهي", render: g => g.expires_at ? dt(g.expires_at) : "دائمة" }, { label: "المصدر", render: g => g.source },
    ] }));
}

function closureTab(r) {
  return h("div", null,
    h("div", { class: "section-title" }, "قائمة الإغلاق"),
    r.closure_checklist.length ? h("ul", { class: "list-plain" }, r.closure_checklist.map(i => h("li", { class: "row" }, h("span", { class: ["badge", i.ok ? "ok" : "bad"] }, icon(i.ok ? "check" : "x")), h("span", { class: "grow" }, i.label), i.detail ? h("span", { class: "small muted" }, i.detail) : null))) : empty("تظهر بعد تقديم الطلب"),
    r.archive.length ? h("div", null, h("div", { class: "section-title" }, "بيانات الأرشفة"), r.archive.map(a => dl([["المستند", h("span", { class: "mono" }, a.doc_code)], ["رقم الأرشيف", h("span", { class: "mono" }, a.archive_number)], ["تاريخ الأرشفة", dt(a.archived_at)], ["الموقع الفعلي", a.physical_location], ["الاحتفاظ حتى", a.retention_until]]))) : null,
    r.closures.length ? h("div", null, h("div", { class: "section-title" }, "سجل الإغلاق وإعادة الفتح"), r.closures.map(c => h("div", { class: "note mb-8 small" },
      `أُغلق ${dt(c.closed_at)} بواسطة ${c.closed_by || "—"}`, c.reopened_at ? h("div", null, `أعيد فتحه ${dt(c.reopened_at)} بواسطة ${c.reopened_by} — السبب: ${c.reopen_reason} — الإجراءات: ${c.reopen_actions}`) : null))) : null);
}

function editDialog(r, reload) {
  const form = h("form", { class: "form-grid" }, field("العنوان", input("title", { value: r.title }), { span2: true }), field("الوصف", textarea("description", { value: r.description || "" }), { span2: true }),
    field("الأولوية", select("priority", Object.entries(L.priority), r.priority)), field("الموعد النهائي", input("deadline", { type: "datetime-local", value: r.deadline ? r.deadline.slice(0, 16) : "" })));
  const m = modal({ title: "تعديل الطلب", body: form, footer: [btn("إلغاء", () => m.close()), btn("حفظ", async () => {
    const v = formValues(form);
    await api.patch("/requests/" + r.id, { title: v.title, description: v.description, priority: v.priority, deadline: v.deadline ? new Date(v.deadline).toISOString() : null });
    m.close(); toast("تم الحفظ", "ok"); reload();
  }, { kind: "primary" })] });
}

async function assignDialog(r) {
  const users = await lk.users();
  const u = select("user_id", users.map(x => [x.id, `${x.name}${x.unit ? " — " + x.unit : ""}`]), "");
  const role = select("role", [["assignee", "مسند إليه"], ["coordinator", "منسق"], ["watcher", "متابع"]], "assignee");
  const m = modal({ title: "إسناد الطلب", size: "narrow", body: h("div", { class: "col" }, field("المستخدم", u), field("الدور", role)), footer: [btn("إلغاء", () => m.close()), btn("إسناد", async () => {
    await api.post(`/requests/${r.id}/assignees`, { user_id: u.value, role: role.value }); m.close(); toast("تم الإسناد", "ok"); go("/requests/" + r.id);
  }, { kind: "primary" })] });
}

function reopenDialog(r, reload) {
  const reason = textarea("reason", { rows: 2 }), actions = textarea("actions", { rows: 2 });
  const m = modal({ title: "إعادة فتح الطلب", body: h("div", { class: "col" }, h("div", { class: "note warn" }, "يُحتفظ بتاريخ الإغلاق السابق، وتُنشأ مهمة متابعة لمالك الطلب."), field("سبب إعادة الفتح", reason, { required: true }), field("الإجراءات الجديدة المطلوبة", actions, { required: true })),
    footer: [btn("إلغاء", () => m.close()), btn("إعادة فتح", async () => { await api.post(`/requests/${r.id}/reopen`, { reason: reason.value.trim(), actions: actions.value.trim() }); m.close(); toast("أعيد فتح الطلب", "ok"); reload(); }, { kind: "primary" })] });
}

export { kpi };
