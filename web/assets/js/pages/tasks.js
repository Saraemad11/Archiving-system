// Tasks: "My Tasks" (views, filters, department workload) and the task page.
import { api } from "../core/api.js";
import { go, setQuery } from "../core/router.js";
import { can, uid, session } from "../core/session.js";
import * as lk from "../core/lookups.js";
import { dt, rel, L, num, toLocalInput } from "../core/fmt.js";
import {
  h, replace, icon, pageHead, card, table, pager, badge, priority, btn, linkBtn, field, input, select, textarea,
  dropzone, modal, confirmDialog, toast, tabs, section, empty, dl, avatar, debounce, errMsg,
} from "../core/ui.js";
import { decisionPanel } from "./stage-decision.js";

const OPEN = ["draft", "pending", "assigned", "in_progress", "under_review", "blocked", "returned"];
const STATUS_OPTS = [["", "كل الحالات"], ["assigned", "مسندة"], ["pending", "معلقة"], ["in_progress", "قيد التنفيذ"], ["under_review", "قيد المراجعة"],
  ["blocked", "متوقفة"], ["returned", "معادة"], ["completed", "مكتملة"], ["cancelled", "ملغاة"]];
const ROLE = { responsible: "مسؤول", delegate: "مفوَّض إليه", reviewer: "مراجع" };
const SOURCE = { manual: "مهمة يدوية", workflow: "مسار عمل", integration: "تكامل" };
const STAGE_ST = { active: ["info", "جارية"], completed: ["ok", "مكتملة"], returned: ["accent", "أُعيدت"], rejected: ["bad", "مرفوضة"], skipped: ["", "تم تخطيها"], cancelled: ["", "ملغاة"] };
const VIEWS = [
  { key: "mine", label: "المفتوحة", count: c => c.open },
  { key: "new", label: "الجديدة", count: c => c.new },
  { key: "in_progress", label: "قيد التنفيذ", count: c => c.in_progress },
  { key: "overdue", label: "المتأخرة", count: c => c.overdue },
  { key: "review", label: "مراجعات واعتمادات" },
  { key: "returned", label: "معادة للتعديل" },
  { key: "completed", label: "المكتملة" },
  { key: "delegated", label: "فوّضتها لغيري" },
  { key: "created", label: "أنشأتها" },
];

const userLabel = u => `${u.name}${u.unit ? " — " + u.unit : ""}`;
const isoOrNull = v => (v ? new Date(v).toISOString() : null);

// Units the current user may monitor for a department-scoped permission (subunits included when the grant says so).
async function scopedUnits(perm) {
  const all = await lk.units();
  const entries = (session.me && session.me.permissions[perm]) || [];
  if (entries.some(e => e.scope === "global")) return all;
  const out = new Map();
  const add = (id, sub) => {
    const u = all.find(x => x.id === id);
    if (!u || out.has(id)) return;
    out.set(id, u);
    if (sub) all.filter(x => x.parent_id === id).forEach(k => add(k.id, true));
  };
  entries.forEach(e => e.unit_id && add(e.unit_id, e.sub));
  return [...out.values()];
}

// Multi-user picker with a text filter. el.value -> array of user ids.
function userPicker(allUsers, selected = []) {
  const sel = new Set(selected);
  const users = [...allUsers].sort((a, b) => (sel.has(b.id) ? 1 : 0) - (sel.has(a.id) ? 1 : 0)); // current choices first
  const q = input("uq", { type: "search", placeholder: "تصفية بالاسم أو الإدارة" });
  const list = h("div", { class: "pick-list" });
  const count = h("div", { class: "tiny muted" });
  const upd = () => { count.textContent = sel.size ? `تم اختيار ${sel.size}` : "لم يتم اختيار أحد"; };
  const draw = () => {
    const s = q.value.trim().toLowerCase();
    const rows = users.filter(u => !s || `${u.name} ${u.unit || ""} ${u.username || ""}`.toLowerCase().includes(s)).slice(0, 150);
    replace(list, rows.length ? rows.map(u => {
      const cb = h("input", { type: "checkbox", checked: sel.has(u.id) });
      cb.addEventListener("change", () => { if (cb.checked) sel.add(u.id); else sel.delete(u.id); upd(); });
      return h("label", { class: "check" }, cb, h("span", null, u.name, u.unit ? h("span", { class: "tiny muted" }, " — " + u.unit) : null));
    }) : h("div", { class: "tiny muted" }, "لا توجد نتائج"));
  };
  q.addEventListener("input", draw);
  draw(); upd();
  const el = h("div", { class: "col gap-4" }, q, list, count);
  Object.defineProperty(el, "value", { get: () => [...sel] });
  return el;
}

function dueCell(t) {
  if (!t.due_at) return null;
  return h("span", { class: t.overdue ? "pri-urgent bold small" : "small", title: dt(t.due_at) }, dt(t.due_at, false));
}
function progressCell(p) {
  return h("div", { class: "row", style: { minWidth: "96px" } }, h("div", { class: "progress grow" }, h("i", { style: { width: (p || 0) + "%" } })), h("span", { class: "tiny ltr" }, (p || 0) + "%"));
}
function statusCell(t) {
  return h("div", { class: "row wrap gap-4" }, badge(t.status), t.overdue ? badge("overdue") : null,
    t.escalation_level ? h("span", { class: "badge bad", title: "مستوى التصعيد" }, icon("alert"), `تصعيد ${t.escalation_level}`) : null);
}

// ------------------------------------------------------------------ list
export async function list(_, query) {
  const deptOk = can("tasks.view_department");
  const state = { view: query.view || "mine", q: query.q || "", priority: query.priority || "", status: query.status || "", unit_id: query.unit_id || "", page: +query.page || 1 };
  if (state.view === "department" && !deptOk) state.view = "mine";
  const units = deptOk ? await scopedUnits("tasks.view_department").catch(() => []) : [];
  const tabHost = h("div"), body = h("div"), side = h("div"), sub = h("span");
  const wrap = h("div", { class: "mt-12" });

  const drawTabs = counts => replace(tabHost, tabs([...VIEWS, deptOk ? { key: "department", label: "مهام الإدارة" } : null].filter(Boolean)
    .map(v => ({ key: v.key, label: v.label, count: v.count && counts ? v.count(counts) : undefined })), state.view, k => {
    state.view = k; state.page = 1; layout(); load();
  }));
  const loadCounts = async () => {
    try {
      const c = await api.get("/tasks/counts");
      drawTabs(c);
      sub.textContent = `أُنجزت ${num(c.completed_week || 0)} مهمة خلال آخر 7 أيام`;
    } catch { drawTabs(null); }
  };

  const load = () => {
    setQuery({ view: state.view !== "mine" ? state.view : "", q: state.q, priority: state.priority, status: state.status,
      unit_id: state.view === "department" ? state.unit_id : "", page: state.page > 1 ? state.page : "" });
    section(body, async () => {
      const r = await api.get("/tasks", { view: state.view, q: state.q, priority: state.priority, status: state.status,
        unit_id: state.view === "department" ? state.unit_id : "", page: state.page, size: 25 });
      const dept = state.view === "department";
      return h("div", null, table({
        rows: r.items, onRow: t => go("/tasks/" + t.id), rowClass: t => (t.overdue ? "overdue" : ""),
        emptyText: dept ? "لا توجد مهام في نطاق الإدارة المحدد" : "لا توجد مهام في هذا العرض",
        columns: [
          { label: "الرقم", render: t => h("span", { class: "mono" }, t.task_number) },
          { label: "المهمة", render: t => h("div", null, h("a", { href: "#/tasks/" + t.id, class: "bold" }, t.title),
            h("div", { class: "tiny muted row wrap gap-4" }, icon(t.source === "workflow" ? "flow" : "tasks", "ic ic-sm"), SOURCE[t.source] || t.source,
              t.request ? [h("span", null, "·"), h("a", { href: "#/requests/" + t.request.id, class: "mono" }, t.request.request_number)] : null)) },
          { label: "المسؤول", render: t => t.assignees.length ? h("span", { class: "small" }, t.assignees.map(a => a.name).join("، ")) : null },
          dept ? { label: "الإدارة", render: t => t.department && h("span", { class: "small" }, t.department.name) } : null,
          { label: "الموعد", render: dueCell },
          { label: "التقدم", render: t => progressCell(t.progress) },
          { label: "الأولوية", render: t => priority(t.priority) },
          { label: "الحالة", render: statusCell },
        ].filter(Boolean),
      }), pager(r, p => { state.page = p; load(); }));
    });
    if (state.view === "department") loadWorkload();
  };

  const loadWorkload = () => section(side, async () => {
    const w = await api.get("/tasks/workload", { unit_id: state.unit_id });
    const max = Math.max(1, ...w.map(x => x.open));
    return card("عبء العمل حسب الموظف", w.length ? h("div", { class: "wl-grid" }, w.map(x => h("div", { class: "wl-row" },
      h("div", { class: "row between" }, h("span", { class: "small bold" }, x.name || "—"), h("span", { class: "small ltr" }, num(x.open))),
      h("div", { class: "progress" }, h("i", { class: x.overdue ? "bad" : "", style: { width: (100 * x.open) / max + "%" } })),
      h("div", { class: "tiny muted" }, `قيد التنفيذ ${num(x.in_progress)} · `, h("span", { class: x.overdue ? "pri-urgent bold" : "" }, `متأخرة ${num(x.overdue)}`), ` · مكتملة ${num(x.completed)}`))))
      : empty("لا توجد مهام مسندة في النطاق", "", "users"));
  });

  // filters
  const q = input("q", { type: "search", placeholder: "بحث بالرقم أو العنوان", value: state.q });
  q.addEventListener("input", debounce(() => { state.q = q.value.trim(); state.page = 1; load(); }));
  const pr = select("priority", [["", "كل الأولويات"], ...Object.entries(L.priority)], state.priority, { onchange: e => { state.priority = e.target.value; state.page = 1; load(); } });
  const st = select("status", STATUS_OPTS, state.status, { onchange: e => { state.status = e.target.value; state.page = 1; load(); } });
  const un = select("unit_id", [["", units.length > 1 ? "كل الإدارات في نطاقي" : "إدارتي"], ...units.map(u => [u.id, u.name])], state.unit_id,
    { onchange: e => { state.unit_id = e.target.value; state.page = 1; load(); } });

  const layout = () => {
    const dept = state.view === "department";
    un.classList.toggle("hidden", !dept);
    replace(wrap, dept ? side : null, h("div", { class: ["card", dept && "mt-12"] }, body));
  };

  drawTabs(null);
  loadCounts();
  layout();
  load();
  if (query.new === "1" && can("tasks.create")) setTimeout(() => newTaskDialog({ onClose: () => setQuery({ ...state, view: state.view !== "mine" ? state.view : "", page: "" }) }), 80);

  return h("div", null,
    pageHead({ title: "مهامي", sub, actions: [can("tasks.create") ? btn("مهمة جديدة", () => newTaskDialog(), { kind: "primary", ic: "plus" }) : null] }),
    h("div", { class: "card" }, h("div", { class: "card-b" }, tabHost, h("div", { class: "filters" }, q, pr, st, un))),
    wrap);
}

// ------------------------------------------------------------------ new task / subtask
async function newTaskDialog({ parent = null, onDone, onClose } = {}) {
  const [allUsers, units] = await Promise.all([lk.users(), lk.units().catch(() => [])]);
  // الإدارة المسؤولة (required in the previous system): defaults to my own department
  const myUnit = (session.me.units && session.me.units[0] && session.me.units[0].id) || "";
  const deptSel = select("department_id", [["", "اختر الإدارة المسؤولة"], ...units.map(u => [u.id, u.name])], parent && parent.department ? parent.department.id : myUnit);
  const me = allUsers.find(u => u.id === uid()) || { id: uid(), name: session.me.user.display_name };
  const canAssign = can("tasks.assign");
  let linked = null;
  const pickerHost = h("div");
  let picker;
  const drawPicker = () => {
    const open = canAssign || !!(linked && linked.owner && linked.owner.id === uid());
    const prev = picker ? picker.value : [uid()];
    picker = userPicker(open ? allUsers : [me], open ? prev : [uid()]);
    replace(pickerHost, picker, open ? null : h("div", { class: "hint" }, "إسناد المهمة لغيرك يتطلب صلاحية إسناد المهام أو ملكية الطلب المرتبط."));
  };
  drawPicker();

  const title = input("title", { maxlength: 500 });
  const desc = textarea("description", { rows: 3 });
  const due = input("due_at", { type: "datetime-local" });
  const pri = select("priority", Object.entries(L.priority), "normal");

  // request link (search by number / title)
  const rq = input("rq", { type: "search", placeholder: "ابحث برقم الطلب أو عنوانه" });
  const results = h("div", { class: "pick-list hidden" });
  const linkedBox = h("div");
  const setLinked = r => {
    linked = r;
    results.classList.add("hidden"); rq.value = "";
    rq.classList.toggle("hidden", !!r);
    replace(linkedBox, r ? h("div", { class: "chip" }, icon("req", "ic ic-sm"), h("span", { class: "mono" }, r.request_number), r.title,
      h("button", { type: "button", class: "icon-btn sm", title: "إزالة الربط", onclick: () => setLinked(null) }, icon("x"))) : null);
    drawPicker();
  };
  rq.addEventListener("input", debounce(async () => {
    const s = rq.value.trim();
    if (s.length < 2) { results.classList.add("hidden"); return; }
    try {
      const r = await api.get("/requests", { q: s, size: 8 });
      const items = r.items.filter(x => !["closed", "cancelled", "rejected"].includes(x.status));
      replace(results, items.length ? items.map(x => h("button", { type: "button", class: "pick-item", onclick: () => setLinked(x) },
        h("span", { class: "mono" }, x.request_number), " ", x.title, h("span", { class: "tiny muted" }, " — " + (x.status_ar || x.status)))) : h("div", { class: "tiny muted" }, "لا توجد طلبات مفتوحة مطابقة"));
    } catch (e) { replace(results, h("div", { class: "tiny muted" }, errMsg(e))); }
    results.classList.remove("hidden");
  }, 300));

  const err = h("div");
  const body = h("div", { class: "form-grid" },
    parent ? h("div", { class: "note span-2" }, "مهمة فرعية من ", h("span", { class: "mono" }, parent.task_number), " — ", parent.title,
      parent.request ? h("span", { class: "tiny muted" }, " (ترتبط تلقائيًا بالطلب " + parent.request.request_number + ")") : null) : null,
    field("عنوان المهمة", title, { required: true, span2: true }),
    field("الوصف", desc, { span2: true }),
    field("الإدارة المسؤولة", deptSel, { required: true }),
    field("المسؤول عن التنفيذ", pickerHost, { required: true, span2: true }),
    field("الموعد النهائي", due),
    field("الأولوية", pri),
    parent ? null : field("ربط بطلب (اختياري)", h("div", { class: "col gap-4" }, rq, results, linkedBox), { span2: true }),
    h("div", { class: "span-2" }, err));
  let created = false;
  const m = modal({
    title: parent ? "مهمة فرعية جديدة" : "مهمة جديدة", body,
    onClose: () => { if (!created && onClose) onClose(); },
    footer: [btn("إلغاء", () => m.close()), btn("إنشاء", async () => {
      replace(err);
      const ids = picker.value;
      if (title.value.trim().length < 3) { title.classList.add("invalid"); title.focus(); toast("أدخل عنوانًا واضحًا للمهمة (3 أحرف على الأقل)", "bad"); return; }
      if (!ids.length) { toast("اختر مسؤولًا واحدًا على الأقل", "bad"); return; }
      if (!deptSel.value) { toast("اختر الإدارة المسؤولة", "bad"); return; }
      try {
        const r = await api.post("/tasks", { title: title.value.trim(), description: desc.value.trim() || null, assignee_ids: ids, due_at: isoOrNull(due.value),
          priority: pri.value, request_id: parent ? null : linked && linked.id, parent_task_id: parent ? parent.id : null, department_id: deptSel.value });
        created = true;
        m.close();
        toast(`تم إنشاء المهمة ${r.task_number}`, "ok");
        window.dispatchEvent(new Event("eims:refresh-badges"));
        if (onDone) onDone(r); else go("/tasks/" + r.id);
      } catch (e) { replace(err, h("div", { class: "err-box small" }, errMsg(e))); }
    }, { kind: "primary" })],
  });
}

// ------------------------------------------------------------------ detail
export async function detail({ id }) {
  const wrap = h("div");
  const reload = () => section(wrap, async () => build(await api.get("/tasks/" + id), reload));
  await reload();
  return wrap;
}

function build(t, reload) {
  const open = OPEN.includes(t.status);
  const manual = t.source !== "workflow";
  const alertSlot = h("div");
  const setStatus = async (status, reason) => {
    replace(alertSlot);
    try {
      await api.post(`/tasks/${t.id}/status`, { status, reason: reason || null });
    } catch (e) {
      replace(alertSlot, h("div", { class: "err-box mb-12" }, h("div", { class: "row" }, icon("alert"), h("b", null, "تعذر تغيير حالة المهمة")), h("div", { class: "small mt-8" }, errMsg(e))));
      throw e;
    }
    toast("تم تحديث حالة المهمة", "ok");
    window.dispatchEvent(new Event("eims:refresh-badges"));
    reload();
  };

  const actions = [];
  if (t.can.update && open) {
    if (["pending", "assigned", "returned"].includes(t.status)) actions.push(btn("بدء التنفيذ", () => setStatus("in_progress"), { kind: "primary", ic: "play" }));
    if (t.status === "blocked") actions.push(btn("استئناف التنفيذ", () => setStatus("in_progress"), { kind: "primary", ic: "play" }));
    if (manual && t.status === "in_progress") actions.push(btn("إرسال للمراجعة", () => setStatus("under_review"), { ic: "review" }));
    if (manual && t.status === "under_review") actions.push(btn("إعادة للتنفيذ", () => setStatus("in_progress"), { ic: "refresh" }));
    if (manual && t.status !== "blocked") actions.push(btn("تسجيل تعطل", async () => {
      const reason = await confirmDialog("سجّل سبب تعطل المهمة ليظهر للمتابعين وفي التقارير.", { title: "تعطل المهمة", ok: "تسجيل", reason: true, reasonLabel: "سبب التعطل" });
      if (reason) await setStatus("blocked", reason);
    }, { ic: "alert" }));
    if (manual) actions.push(btn("إنجاز المهمة", async () => {
      const note = await confirmDialog("سيتم التحقق من اكتمال المهام الفرعية الإلزامية والمهام التي تعتمد عليها هذه المهمة.", { title: "إنجاز المهمة", ok: "إنجاز", reason: true, reasonLabel: "ملاحظة الإنجاز (اختياري)", reasonRequired: false });
      if (note !== false) await setStatus("completed", note);
    }, { kind: "ok", ic: "check" }));
    if (manual && t.can.manage) actions.push(btn("إلغاء المهمة", async () => {
      const reason = await confirmDialog("ستُلغى المهمة مع الاحتفاظ بسجلها.", { title: "إلغاء المهمة", ok: "إلغاء المهمة", danger: true, reason: true, reasonLabel: "سبب الإلغاء" });
      if (reason) await setStatus("cancelled", reason);
    }, { kind: "danger", ic: "x" }));
  }

  const stage = t.stage;
  const stageCard = stage ? card("مرحلة مسار العمل", h("div", { class: "col" },
    h("div", { class: "row wrap" }, h("b", null, stage.name_ar), h("span", { class: "badge" }, L.kind[stage.kind] || stage.kind),
      h("span", { class: ["badge", (STAGE_ST[stage.status] || [""])[0]] }, (STAGE_ST[stage.status] || [, stage.status])[1])),
    stage.decisions && stage.decisions.length
      ? decisionPanel({ stageId: stage.id, kind: stage.kind, decisions: stage.decisions, formal: stage.kind === "executive_approval", onDone: reload, requestId: t.request && t.request.id })
      : h("div", { class: "small muted" }, stage.status === "active" ? "قرار المرحلة متاح للمسؤول الحالي عنها." : "المرحلة غير نشطة حاليًا."),
    t.request ? h("div", null, linkBtn("فتح مساحة عمل الطلب", "/requests/" + t.request.id, { small: true, ic: "req" })) : null)) : null;

  const overview = card("بيانات المهمة", h("div", { class: "grid ov-grid" },
    dl([
      ["الحالة", statusCell(t)],
      ["الأولوية", priority(t.priority)],
      ["الموعد النهائي", t.due_at ? h("span", { class: t.overdue ? "pri-urgent bold" : "" }, dt(t.due_at), t.overdue ? " — متأخرة" : "") : null],
      ["تاريخ البدء", t.start_at ? dt(t.start_at) : null],
      ["تاريخ الإنجاز", t.completed_at ? dt(t.completed_at) : null],
      ["مستوى التصعيد", t.escalation_level ? h("span", { class: "badge bad" }, icon("alert"), String(t.escalation_level)) : "لا يوجد"],
    ]),
    dl([
      ["المصدر", SOURCE[t.source] || t.source],
      ["الإدارة", t.department && t.department.name],
      ["أنشأها", t.created_by || (t.source === "workflow" ? "النظام (مسار العمل)" : null)],
      ["الطلب المرتبط", t.request ? h("a", { href: "#/requests/" + t.request.id }, h("span", { class: "mono" }, t.request.request_number), " — ", t.request.title) : null],
      ["المهمة الرئيسية", t.parent_task_id ? h("a", { href: "#/tasks/" + t.parent_task_id }, "فتح المهمة الرئيسية") : null],
      ["إلزامية", t.is_required ? "نعم" : "لا"],
    ])),
  { actions: [t.can.manage && open ? btn("تعديل", () => editDialog(t, reload), { small: true, ic: "edit" }) : null] });

  // progress
  const canProgress = t.can.update && open;
  const rng = h("input", { type: "range", min: "0", max: "100", step: "5", class: "range grow", value: String(t.progress || 0), disabled: !canProgress, "aria-label": "نسبة الإنجاز" });
  const val = h("b", { class: "ltr" }, (t.progress || 0) + "%");
  const saveP = btn("حفظ", async () => {
    await api.patch("/tasks/" + t.id, { progress: +rng.value });
    toast("تم تحديث نسبة الإنجاز", "ok"); reload();
  }, { small: true, kind: "primary", disabled: true });
  rng.addEventListener("input", () => { val.textContent = rng.value + "%"; saveP.disabled = +rng.value === (t.progress || 0); });
  const progressCard = card("نسبة الإنجاز", h("div", { class: "row" }, rng, val, canProgress ? saveP : null));

  const tabBody = h("div");
  const T = {
    subtasks: () => subtasksTab(t, reload, open),
    deps: () => depsTab(t, reload, open),
    files: () => filesTab(t, reload, open),
    comments: () => commentsTab(t, reload),
    history: () => historyTab(t),
  };
  const showTab = k => section(tabBody, async () => T[k]());
  const tabBar = tabs([
    { key: "subtasks", label: "المهام الفرعية", count: t.subtasks.length }, { key: "deps", label: "تعتمد على", count: t.dependencies.length },
    { key: "files", label: "المرفقات", count: t.attachments.length }, { key: "comments", label: "التعليقات", count: t.comments.length },
    { key: "history", label: "سجل الإسناد", count: t.assignment_history.length },
  ], "subtasks", showTab);
  showTab("subtasks");

  const side = h("div", { class: "col gap-12" },
    card("المسؤولون", h("div", { class: "col" },
      t.assignees.length ? t.assignees.map(a => h("div", { class: "row" }, avatar(a.name), h("span", { class: "small bold grow" }, a.name), a.id === uid() ? h("span", { class: "badge brand" }, "أنت") : null))
        : h("div", { class: "small muted" }, "لا يوجد مسؤول نشط"),
      h("div", { class: "row wrap" },
        t.can.manage && open ? btn("إعادة الإسناد", () => reassignDialog(t, reload), { small: true, ic: "users" }) : null,
        t.can.delegate ? btn("تفويض", () => delegateDialog(t, reload), { small: true, ic: "forward" }) : null))),
    card("سبب التأخير", h("div", { class: "col" },
      h("div", { class: "small", style: { whiteSpace: "pre-wrap" } }, t.delay_reason || h("span", { class: "faint" }, "لم يُسجل")),
      t.can.update && open ? h("div", null, btn("تسجيل سبب تأخير", async () => {
        const reason = await confirmDialog("سجّل سبب التأخير ليظهر في المتابعة والتقارير.", { title: "سبب التأخير", ok: "حفظ", reason: true });
        if (!reason) return;
        await api.post(`/tasks/${t.id}/delay-reason`, { reason }); toast("تم الحفظ", "ok"); reload();
      }, { small: true })) : null)));

  return h("div", null,
    pageHead({ title: t.title, sub: h("span", { class: "row wrap" }, h("span", { class: "mono" }, t.task_number), badge(t.status), priority(t.priority),
      t.overdue ? h("span", { class: "badge bad" }, "متأخرة") : null,
      t.due_at ? h("span", { class: "small muted" }, "مستحقة " + rel(t.due_at)) : null),
    crumbs: [{ label: "مهامي", href: "/tasks" }, { label: t.task_number }], actions }),
    alertSlot,
    t.status === "blocked" && t.block_reason ? h("div", { class: "note warn mb-12" }, h("b", null, "سبب التعطل: "), t.block_reason) : null,
    h("div", { class: "grid g-side" },
      h("div", { class: "col gap-12" }, stageCard, overview,
        t.description ? card("الوصف", h("div", { style: { whiteSpace: "pre-wrap" } }, t.description)) : null,
        progressCard,
        h("div", { class: "card" }, h("div", { class: "card-b" }, tabBar, tabBody))),
      side));
}

function taskRow(x) {
  return h("div", { class: "row list-row" }, icon("tasks", "ic ic-sm"), h("a", { href: "#/tasks/" + x.id, class: "mono small" }, x.task_number),
    h("a", { href: "#/tasks/" + x.id, class: "grow" }, x.title), badge(x.status));
}

function subtasksTab(t, reload, open) {
  return h("div", null,
    can("tasks.create") && open ? h("div", { class: "row end mb-8" }, btn("إضافة مهمة فرعية", () => newTaskDialog({ parent: t, onDone: () => reload() }), { small: true, kind: "primary", ic: "plus" })) : null,
    t.subtasks.length ? t.subtasks.map(taskRow) : empty("لا توجد مهام فرعية", "", "tasks"));
}

async function depsTab(t, reload, open) {
  const pending = t.dependencies.filter(d => d.status !== "completed");
  const editable = t.can.manage && open;
  let adder = null;
  if (editable && t.request) {
    const req = await api.get("/requests/" + t.request.id);
    const taken = new Set([t.id, ...t.dependencies.map(d => d.id)]);
    const cands = req.tasks.filter(x => !taken.has(x.id));
    if (cands.length) {
      const sel = select("dep", cands.map(x => [x.id, `${x.task_number} — ${x.title}`]), cands[0].id);
      adder = h("div", { class: "filters mb-8" }, sel, btn("إضافة اعتماد", async () => {
        await api.post(`/tasks/${t.id}/dependencies`, { depends_on_id: sel.value }); toast("تمت الإضافة", "ok"); reload();
      }, { small: true, kind: "primary", ic: "plus" }));
    }
  }
  return h("div", null,
    h("div", { class: ["note mb-8", pending.length && "warn"] }, pending.length
      ? `لا يمكن بدء هذه المهمة أو إنجازها قبل اكتمال ${pending.length} من المهام التي تعتمد عليها.`
      : "لا يمكن بدء المهمة أو إنجازها قبل اكتمال المهام التي تعتمد عليها."),
    adder,
    t.dependencies.length ? t.dependencies.map(d => h("div", { class: "row" }, h("div", { class: "grow" }, taskRow(d)),
      editable ? btn("إزالة", async () => { await api.del(`/tasks/${t.id}/dependencies/${d.id}`); toast("تمت الإزالة", "ok"); reload(); }, { small: true, kind: "ghost" }) : null))
      : empty("لا تعتمد هذه المهمة على مهام أخرى", "", "link"));
}

function filesTab(t, reload, open) {
  const ttl = input("title", { placeholder: "عنوان المرفق (اختياري)" });
  const dz = dropzone();
  return h("div", null,
    t.attachments.length ? t.attachments.map(d => h("div", { class: "row list-row" }, icon("file", "ic ic-sm"), h("a", { href: "#/documents/" + d.id, class: "mono small" }, d.doc_code),
      h("a", { href: "#/documents/" + d.id, class: "grow" }, d.title))) : empty("لا توجد مرفقات ظاهرة لك", "", "file"),
    t.can.update && open ? h("div", { class: "mt-12" }, h("div", { class: "section-title" }, "إرفاق ملف"),
      h("div", { class: "col" }, field("العنوان", ttl), dz,
        h("div", { class: "row end" }, btn("رفع وإرفاق", async () => {
          if (!dz.files.length) { toast("اختر ملفًا أولًا", "bad"); return; }
          const r = await api.upload(`/tasks/${t.id}/attachments/upload`, { title: ttl.value.trim() }, { file: dz.files[0] });
          toast(`تم رفع المرفق ${r.doc_code || ""}`, "ok"); reload();
        }, { kind: "primary", small: true, ic: "upload" })),
        h("div", { class: "tiny muted" }, "يُحفظ المرفق في الأرشيف كمستند مستقل بدرجة سرية الطلب المرتبط، ويرتبط بالطلب تلقائيًا."))) : null);
}

function commentsTab(t, reload) {
  const ta = textarea("body", { rows: 3, placeholder: "اكتب تعليقًا…" });
  return h("div", null,
    t.comments.length ? h("div", { class: "col" }, t.comments.map(c => h("div", { class: "row top" }, avatar(c.author || "?"),
      h("div", { class: "grow" }, h("div", { class: "small" }, h("b", null, c.author || "—"), h("span", { class: "muted" }, " — " + dt(c.at))),
        h("div", { style: { whiteSpace: "pre-wrap" } }, c.body))))) : empty("لا توجد تعليقات", "", "msg"),
    h("hr", { class: "sep" }), ta,
    h("div", { class: "row end mt-8" }, btn("إضافة تعليق", async () => {
      if (!ta.value.trim()) return;
      await api.post(`/tasks/${t.id}/comments`, { body: ta.value.trim() }); toast("تمت إضافة التعليق", "ok"); reload();
    }, { kind: "primary", small: true })));
}

function historyTab(t) {
  return table({ rows: t.assignment_history, emptyText: "لا يوجد سجل إسناد", columns: [
    { label: "المستخدم", render: a => a.user },
    { label: "الدور", render: a => ROLE[a.role] || a.role },
    { label: "مفوَّض من", render: a => a.from },
    { label: "تاريخ الإسناد", render: a => h("span", { class: "small" }, dt(a.assigned_at)) },
    { label: "انتهى في", render: a => a.ended_at ? h("span", { class: "small" }, dt(a.ended_at)) : null },
    { label: "الحالة", render: a => a.active ? h("span", { class: "badge ok" }, "نشط") : h("span", { class: "badge" }, "منتهٍ") },
  ] });
}

function editDialog(t, reload) {
  const title = input("title", { value: t.title, maxlength: 500 });
  const desc = textarea("description", { rows: 3, value: t.description || "" });
  const due = input("due_at", { type: "datetime-local", value: t.due_at ? toLocalInput(t.due_at) : "" });
  const pri = select("priority", Object.entries(L.priority), t.priority);
  const m = modal({ title: "تعديل المهمة", body: h("div", { class: "form-grid" },
    field("العنوان", title, { required: true, span2: true }), field("الوصف", desc, { span2: true }), field("الموعد النهائي", due), field("الأولوية", pri),
    t.source === "workflow" ? h("div", { class: "note info span-2" }, "هذه مهمة مسار عمل؛ تغيير موعدها لا يغير مهلة المرحلة في المسار.") : null),
  footer: [btn("إلغاء", () => m.close()), btn("حفظ", async () => {
    if (title.value.trim().length < 3) { title.classList.add("invalid"); return; }
    const body = { title: title.value.trim(), description: desc.value.trim() || null, priority: pri.value };
    if (due.value) body.due_at = isoOrNull(due.value);
    await api.patch("/tasks/" + t.id, body);
    m.close(); toast("تم الحفظ", "ok"); reload();
  }, { kind: "primary" })] });
}

async function reassignDialog(t, reload) {
  const users = await lk.users();
  const picker = userPicker(users, t.assignees.map(a => a.id));
  const reason = textarea("reason", { rows: 2 });
  const m = modal({ title: "إعادة إسناد المهمة", body: h("div", { class: "col" },
    h("div", { class: "note" }, "ينتهي إسناد المسؤولين الحاليين ويُسند العمل للمختارين أدناه، مع الاحتفاظ بالسجل."),
    field("المسؤولون الجدد", picker, { required: true }), field("سبب إعادة الإسناد", reason, { required: true })),
  footer: [btn("إلغاء", () => m.close()), btn("إعادة الإسناد", async () => {
    if (!picker.value.length) { toast("اختر مسؤولًا واحدًا على الأقل", "bad"); return; }
    if (reason.value.trim().length < 3) { reason.classList.add("invalid"); reason.focus(); return; }
    await api.post(`/tasks/${t.id}/reassign`, { user_ids: picker.value, reason: reason.value.trim() });
    m.close(); toast("تمت إعادة الإسناد", "ok"); reload();
  }, { kind: "primary" })] });
}

async function delegateDialog(t, reload) {
  const users = (await lk.users()).filter(u => u.id !== uid());
  const u = select("user_id", users.map(x => [x.id, userLabel(x)]), "");
  const reason = textarea("reason", { rows: 2 });
  const m = modal({ title: "تفويض المهمة", size: "narrow", body: h("div", { class: "col" },
    h("div", { class: "note" }, "يُضاف المفوَّض إليه مسؤولًا مشاركًا عن المهمة وتبقى مسؤولًا عنها. لا يمكن تفويض مراحل الاعتماد الرسمي من هنا."),
    field("التفويض إلى", u, { required: true }), field("سبب التفويض", reason, { required: true })),
  footer: [btn("إلغاء", () => m.close()), btn("تفويض", async () => {
    if (reason.value.trim().length < 3) { reason.classList.add("invalid"); reason.focus(); return; }
    await api.post(`/tasks/${t.id}/delegate`, { user_id: u.value, reason: reason.value.trim() });
    m.close(); toast("تم التفويض", "ok"); reload();
  }, { kind: "primary" })] });
}
