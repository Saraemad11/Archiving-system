// Internal correspondence: inbox / sent / department boxes, compose (with request / document link), thread, reply, forward, close.
import { api } from "../core/api.js";
import { go, setQuery } from "../core/router.js";
import { can, session } from "../core/session.js";
import * as lk from "../core/lookups.js";
import { dt, rel, L } from "../core/fmt.js";
import {
  h, replace, icon, pageHead, card, table, pager, badge, levelBadge, priority, btn, field, input, select, textarea, modal, confirmDialog,
  toast, section, empty, tabs, debounce, avatar,
} from "../core/ui.js";

const refreshBadges = () => window.dispatchEvent(new Event("eims:refresh-badges"));
const party = (u, unit) => [u && u.name, unit && unit.name].filter(Boolean).join(" / ") || "—";
const hierNote = "المستلم خارج خط التسلسل الإداري المباشر للمرسل (ليس مديرًا أو مرؤوسًا مباشرًا ولا في الإدارة نفسها أو إدارة مرتبطة مباشرة). يُسجَّل ذلك للمعلومية فقط.";
const hierBadge = c => (c.via_hierarchy ? h("span", { class: "badge accent", title: hierNote }, icon("org"), "خارج التسلسل المباشر") : null);
const links = c => [c.request ? h("a", { class: "chip", href: "#/requests/" + c.request.id, title: c.request.title }, icon("req"), h("span", { class: "mono" }, c.request.request_number)) : null,
  c.document ? h("a", { class: "chip", href: "#/documents/" + c.document.id, title: c.document.title }, icon("file"), h("span", { class: "mono" }, c.document.doc_code)) : null];
const STATUSES = [["", "كل الحالات"], ["sent", "مُرسلة"], ["read", "مقروءة"], ["actioned", "تم الإجراء"], ["closed", "مغلقة"]];

export async function list(_, query) {
  const boxes = [{ key: "inbox", label: "الوارد" }, { key: "sent", label: "المرسل" }, can("comms.view_department") ? { key: "department", label: "مراسلات الإدارة" } : null].filter(Boolean);
  const state = { box: boxes.some(b => b.key === query.box) ? query.box : "inbox", q: query.q || "", status: query.status || "", unread: query.unread === "1", page: 1 };
  const body = h("div");
  const load = () => section(body, async () => {
    setQuery({ box: state.box === "inbox" ? "" : state.box, q: state.q, status: state.status, unread: state.unread && state.box === "inbox" ? "1" : "" });
    const r = await api.get("/comms/" + state.box, { q: state.q, status: state.status, unread: state.box === "inbox" && state.unread ? true : undefined, page: state.page, size: 25 });
    const unreadMine = c => c.is_recipient && !c.is_read;
    return h("div", null, table({ rows: r.items, onRow: c => go("/comms/" + c.id), rowClass: c => (unreadMine(c) ? "unread-row" : ""),
      emptyText: state.box === "inbox" ? "لا توجد مراسلات واردة" : state.box === "sent" ? "لم ترسل أي مراسلات بعد" : "لا توجد مراسلات ضمن نطاق إدارتك",
      columns: [
        { label: "", width: "18px", render: c => (unreadMine(c) ? h("span", { class: "unread-dot", title: "غير مقروءة" }) : h("span")) },
        { label: "الرقم", render: c => h("span", { class: "mono small" }, c.comm_number) },
        { label: "الموضوع", render: c => h("div", null, h("a", { href: "#/comms/" + c.id, class: unreadMine(c) ? "bold" : "" }, c.kind === "forward" ? "↪ " : c.kind === "reply" ? "↩ " : "", c.subject),
          h("div", { class: "row wrap gap-4 mt-4" }, links(c), hierBadge(c))) },
        { label: state.box === "sent" ? "إلى" : state.box === "inbox" ? "من" : "من ← إلى", render: c => h("span", { class: "small" },
          state.box === "sent" ? party(c.recipient_user, c.recipient_unit) : state.box === "inbox" ? party(c.sender, c.sender_unit) : `${party(c.sender, c.sender_unit)} ← ${party(c.recipient_user, c.recipient_unit)}`) },
        { label: "الأولوية", render: c => priority(c.priority) },
        { label: "السرية", render: c => (c.confidentiality ? levelBadge(c.confidentiality) : null) },
        { label: "الحالة", render: c => badge(c.status) },
        { label: "التاريخ", render: c => h("span", { class: "small nowrap", title: dt(c.created_at) }, rel(c.created_at)) },
      ] }), pager(r, p => { state.page = p; load(); }));
  });
  const q = input("q", { placeholder: "بحث بالرقم أو الموضوع", value: state.q });
  q.addEventListener("input", debounce(() => { state.q = q.value.trim(); state.page = 1; load(); }));
  const st = select("status", STATUSES, state.status, { onchange: e => { state.status = e.target.value; state.page = 1; load(); } });
  const un = h("label", { class: "check" }, h("input", { type: "checkbox", checked: state.unread, onchange: e => { state.unread = e.target.checked; state.page = 1; load(); } }), "غير المقروءة فقط");
  un.classList.toggle("hidden", state.box !== "inbox");
  const bar = tabs(boxes, state.box, k => { state.box = k; state.page = 1; un.classList.toggle("hidden", k !== "inbox"); load(); });
  load();
  if (query.new === "1" && can("comms.send")) setTimeout(() => compose({ request_id: query.request_id, document_id: query.document_id, to: query.to }), 0);
  return h("div", null,
    pageHead({ title: "المراسلات الداخلية", sub: "مراسلات موثّقة بين الموظفين والإدارات، مرتبطة بالطلبات والمستندات عند الحاجة", actions: [
      can("comms.send") ? btn("مراسلة جديدة", () => compose({}), { kind: "primary", ic: "plus" }) : null] }),
    h("div", { class: "card" }, h("div", { class: "card-b" }, bar, h("div", { class: "filters mb-12" }, q, st, un), body)));
}

// ---------------------------------------------------------------- pickers
async function recipientFields(pre = {}) {
  const [users, units] = await Promise.all([lk.users(), lk.units()]);
  const me = session.me.user.id;
  const user = select("recipient_user_id", [["", "— بدون —"], ...users.filter(u => u.id !== me).map(u => [u.id, u.unit ? `${u.name} — ${u.unit}` : u.name])], pre.to || "");
  const unit = select("recipient_unit_id", [["", "— بدون —"], ...units.map(u => [u.id, u.name])], "");
  return { user, unit, el: h("div", { class: "form-grid" }, field("الموظف المستلم", user), field("الإدارة المستلمة", unit),
    h("div", { class: "hint span-2" }, "حدد موظفًا أو إدارة أو كليهما. عند الإرسال لإدارة يُخطَر مديرها وتظهر في وارد أعضائها.")) };
}
function linkPicker(kind, initial) {
  let chosen = initial || null;
  const out = h("div");
  const results = h("div", { class: "pick-results" });
  const q = input("q_" + kind, { placeholder: kind === "request" ? "ابحث برقم الطلب أو عنوانه" : "ابحث بمعرّف المستند أو عنوانه" });
  const draw = () => replace(out, chosen ? h("div", { class: "row" }, h("span", { class: "chip" }, icon(kind === "request" ? "req" : "file"), h("span", { class: "mono" }, chosen.code), chosen.title ? " " + chosen.title : ""),
    h("button", { type: "button", class: "icon-btn", title: "إزالة الربط", onclick: () => { chosen = null; draw(); } }, icon("x"))) : h("div", null, q, results));
  q.addEventListener("input", debounce(async () => {
    const term = q.value.trim();
    if (term.length < 2) { replace(results); return; }
    try {
      const r = await api.get(kind === "request" ? "/requests" : "/documents", { q: term, size: 8 });
      replace(results, r.items.length ? r.items.map(x => h("button", { type: "button", class: "pick-item", onclick: () => {
        chosen = kind === "request" ? { id: x.id, code: x.request_number, title: x.title } : { id: x.id, code: x.doc_code, title: x.title }; draw();
      } }, h("span", { class: "mono small" }, kind === "request" ? x.request_number : x.doc_code), h("span", { class: "small" }, x.title))) : h("div", { class: "tiny muted" }, "لا توجد نتائج ضمن صلاحياتك"));
    } catch { replace(results, h("div", { class: "tiny muted" }, "تعذر البحث")); }
  }, 300));
  draw();
  out.value = () => (chosen ? chosen.id : null);
  return out;
}

async function compose(pre = {}) {
  const levels = (await lk.levels()).filter(l => l.is_active !== false && l.rank <= session.me.clearance_rank);
  const rec = await recipientFields(pre);
  let reqInit = null, docInit = null;
  if (pre.request_id) reqInit = await api.get("/requests/" + pre.request_id).then(r => ({ id: r.id, code: r.request_number, title: r.title })).catch(() => null);
  if (pre.document_id) docInit = await api.get("/documents/" + pre.document_id).then(d => ({ id: d.id, code: d.doc_code, title: d.title })).catch(() => null);
  const subject = input("subject", { maxlength: 500 });
  const body = textarea("body", { rows: 7 });
  const prio = select("priority", Object.entries(L.priority), "normal");
  const lvl = select("confidentiality_level_id", [["", "بدون تصنيف"], ...levels.map(l => [l.id, l.name_ar])], "");
  const reqP = linkPicker("request", reqInit), docP = linkPicker("document", docInit);
  const m = modal({ title: "مراسلة داخلية جديدة", size: "wide", body: h("div", { class: "col" }, rec.el,
    field("الموضوع", subject, { required: true }), field("نص المراسلة", body, { required: true }),
    h("div", { class: "form-grid" }, field("الأولوية", prio), field("درجة السرية", lvl, { hint: "لا يُقبل مستلم تصريحه أقل من درجة المراسلة" }),
      field("ربط بطلب (اختياري)", reqP), field("ربط بمستند (اختياري)", docP))),
  footer: [btn("إلغاء", () => m.close()), btn("إرسال", async () => {
    if (!rec.user.value && !rec.unit.value) { toast("حدد المستلم (موظف أو إدارة)", "bad"); return; }
    if (!subject.value.trim() || !body.value.trim()) { toast("أدخل الموضوع ونص المراسلة", "bad"); return; }
    const c = await api.post("/comms", { recipient_user_id: rec.user.value || null, recipient_unit_id: rec.unit.value || null, subject: subject.value.trim(), body: body.value,
      priority: prio.value, confidentiality_level_id: lvl.value || null, request_id: reqP.value(), document_id: docP.value() });
    m.close();
    toast(`أُرسلت المراسلة ${c.comm_number}` + (c.via_hierarchy ? " — مُسجَّلة كمراسلة خارج التسلسل المباشر" : ""), "ok");
    go("/comms/" + c.id);
  }, { kind: "primary", ic: "send" })] });
}

// ---------------------------------------------------------------- detail
export async function detail({ id }) {
  const wrap = h("div");
  const load = () => section(wrap, async () => {
    let c = await api.get("/comms/" + id);
    if (c.can.read) {
      try { const rr = await api.post(`/comms/${id}/read`); refreshBadges(); c = { ...c, is_read: true, status: rr.status, read_at: rr.read_at, can: { ...c.can, read: false } }; } catch { /* non-blocking */ }
    }
    return view(c, load);
  });
  await load();
  return wrap;
}

function message(c, current) {
  return h("article", { class: ["msg", current && "current"] },
    h("div", { class: "msg-h" }, avatar(c.sender.name || "?"), h("div", { class: "grow" },
      h("div", { class: "small" }, h("b", null, c.sender.name || "—"), c.sender_unit ? h("span", { class: "muted" }, ` — ${c.sender_unit.name}`) : null),
      h("div", { class: "tiny muted" }, "إلى: ", party(c.recipient_user, c.recipient_unit), " · ", dt(c.created_at), c.read_at ? ` · قُرئت ${rel(c.read_at)}` : "")),
      h("span", { class: "mono tiny muted" }, c.comm_number)),
    current ? null : h("div", { class: "small bold mt-8" }, c.subject),
    h("div", { class: "msg-b" }, c.body || ""),
    h("div", { class: "row wrap gap-4" }, links(c), hierBadge(c), c.confidentiality ? levelBadge(c.confidentiality) : null));
}

function view(c, reload) {
  const replyBox = h("div");
  const actions = [
    c.can.reply ? btn("رد", () => openReply(), { kind: "primary", ic: "reply" }) : null,
    c.can.forward ? btn("تحويل", () => forwardDialog(c), { ic: "forward" }) : null,
    c.can.close ? btn("إغلاق المراسلة", async () => {
      const note = await confirmDialog("إغلاق المراسلة يمنع الرد عليها لاحقًا. يمكن إضافة ملاحظة تُسجَّل مع الإغلاق.", { title: "إغلاق مراسلة", ok: "إغلاق", reason: true, reasonRequired: false, reasonLabel: "ملاحظة (اختيارية)" });
      if (note === false) return;
      await api.post(`/comms/${c.id}/close`, { note: note || null }); toast("تم إغلاق المراسلة", "ok"); reload();
    }, { kind: "ghost", ic: "check" }) : null,
  ];
  function openReply() {
    const body = textarea("body", { rows: 5, placeholder: "اكتب ردك…" });
    const to = c.is_mine ? party(c.recipient_user, c.recipient_unit) : party(c.sender, null);
    replace(replyBox, card("الرد", h("div", { class: "col" }, h("div", { class: "small muted" }, "إلى: ", h("b", null, to)), body,
      h("div", { class: "row" }, btn("إرسال الرد", async () => {
        if (!body.value.trim()) { toast("اكتب نص الرد", "bad"); return; }
        const r = await api.post("/comms", { parent_id: c.id, subject: (c.subject.startsWith("رد: ") ? c.subject : "رد: " + c.subject).slice(0, 500), body: body.value, priority: c.priority,
          recipient_user_id: c.is_mine ? (c.recipient_user && c.recipient_user.id) || null : c.sender.id, recipient_unit_id: c.is_mine ? (c.recipient_unit && c.recipient_unit.id) || null : null,
          confidentiality_level_id: c.confidentiality ? c.confidentiality.id : null, request_id: c.request ? c.request.id : null, document_id: c.document ? c.document.id : null });
        toast(`أُرسل الرد ${r.comm_number}`, "ok"); go("/comms/" + r.id);
      }, { kind: "primary", ic: "send" }), btn("إلغاء", () => replace(replyBox), { kind: "ghost" })))));
    body.focus();
  }
  return h("div", null,
    pageHead({ title: c.subject, crumbs: [{ label: "المراسلات الداخلية", href: "/comms" }, { label: c.comm_number }],
      sub: h("span", { class: "row wrap" }, h("span", { class: "mono" }, c.comm_number), badge(c.status), priority(c.priority), c.kind === "forward" ? h("span", { class: "badge info" }, "تحويل") : c.kind === "reply" ? h("span", { class: "badge" }, "رد") : null),
      actions }),
    c.via_hierarchy ? h("div", { class: "note warn mb-12" }, h("div", { class: "row top" }, icon("org"), h("div", null, hierNote))) : null,
    h("div", { class: "grid g-side" },
      h("div", { class: "col gap-12" },
        c.thread.length ? h("div", { class: "col gap-12" }, h("div", { class: "section-title" }, `سياق المراسلة (${c.thread.length})`), c.thread.map(x => h("a", { href: "#/comms/" + x.id, class: "msg-link" }, message(x)))) : null,
        message(c, true), replyBox,
        c.replies.length ? card(`الردود والتحويلات (${c.replies.length})`, h("div", { class: "col" }, c.replies.map(r => h("a", { href: "#/comms/" + r.id, class: "row small reply-link" },
          icon(r.kind === "forward" ? "forward" : "reply"), h("span", { class: "mono" }, r.comm_number), h("span", { class: "grow" }, r.subject),
          h("span", { class: "muted" }, party(r.sender, null)), badge(r.status), h("span", { class: "tiny faint" }, rel(r.created_at)))))) : null),
      h("div", { class: "col gap-12" },
        card("التفاصيل", h("dl", { class: "dl dl-side" }, [["المرسل", party(c.sender, c.sender_unit)], ["المستلم", party(c.recipient_user, c.recipient_unit)], ["التاريخ", dt(c.created_at)],
          ["القراءة", c.read_at ? dt(c.read_at) : "لم تُقرأ بعد"], ["الطلب المرتبط", c.request ? h("a", { href: "#/requests/" + c.request.id }, c.request.request_number) : "—"],
          ["المستند المرتبط", c.document ? h("a", { href: "#/documents/" + c.document.id }, c.document.doc_code) : "—"]].map(([k, v]) => [h("dt", null, k), h("dd", null, v)]))),
        c.status === "closed" ? h("div", { class: "note" }, icon("lock"), " المراسلة مغلقة ولا تقبل ردودًا جديدة.") : null)));
}

async function forwardDialog(c) {
  const rec = await recipientFields();
  const note = textarea("note", { rows: 4, placeholder: "ملاحظة التحويل (اختيارية)" });
  const prio = select("priority", Object.entries(L.priority), c.priority);
  const m = modal({ title: `تحويل المراسلة ${c.comm_number}`, body: h("div", { class: "col" }, rec.el, field("الأولوية", prio), field("ملاحظة", note),
    h("div", { class: "note info" }, "يطّلع المستلم الجديد على هذه المراسلة وسياقها السابق، وتبقى بدرجة السرية نفسها.")),
  footer: [btn("إلغاء", () => m.close()), btn("تحويل", async () => {
    if (!rec.user.value && !rec.unit.value) { toast("حدد المستلم", "bad"); return; }
    const f = await api.post(`/comms/${c.id}/forward`, { recipient_user_id: rec.user.value || null, recipient_unit_id: rec.unit.value || null, note: note.value.trim() || null, priority: prio.value });
    m.close(); toast(`تم التحويل بالمراسلة ${f.comm_number}` + (f.via_hierarchy ? " — خارج التسلسل المباشر" : ""), "ok"); go("/comms/" + f.id);
  }, { kind: "primary", ic: "forward" })] });
}
