// Review & Approval Center (review/approval stages) and the Executive Director Approval Center (formal approvals).
import { api } from "../core/api.js";
import { setQuery } from "../core/router.js";
import { can } from "../core/session.js";
import { dt, rel, L, num } from "../core/fmt.js";
import { h, replace, icon, pageHead, pager, priority, linkBtn, tabs, section, empty } from "../core/ui.js";
import { decisionPanel } from "./stage-decision.js";

const REVIEW_TABS = [
  ["pending", "بانتظار قراري", "مراحل مراجعة واعتماد مسندة إليك وتنتظر قرارك."],
  ["under_review", "بانتظار إيضاح", "مراحل طلبت فيها إيضاحًا من مالك الطلب؛ يمكنك اتخاذ القرار بعد وصول الإيضاح."],
  ["returned", "أعدتها للتعديل", "مراحل أعدتها لمالك الطلب للتعديل."],
  ["reviewed", "راجعتها", "مراحل راجعتها واعتمدتها للمرحلة التالية."],
  ["rejected", "رفضتها", "مراحل رفضتها."],
  ["forwarded", "حوّلتها", "مراحل حوّلتها إلى مراجع آخر."],
  ["forwarded_for_approval", "محالة للاعتماد", "طلبات راجعتها وهي الآن في مرحلة اعتماد لدى غيرك."],
  ["completed", "مكتملة", "طلبات شاركت في مراجعتها واكتمل مسارها أو أُغلقت."],
];
const EXEC_TABS = [
  ["pending", "بانتظار الاعتماد", "طلبات وصلت إلى مرحلة اعتماد المدير التنفيذي وتنتظر قرارك الرسمي."],
  ["approved", "معتمدة", "طلبات اعتمدتها رسميًا."],
  ["rejected", "مرفوضة", "طلبات رفضتها رسميًا."],
  ["returned", "معادة للتعديل", "طلبات أعدتها للتعديل قبل الاعتماد."],
  ["history", "السجل الكامل", "جميع قراراتك في مرحلة اعتماد المدير التنفيذي."],
];
const ACTIVE_TABS = ["pending", "under_review"];
const STAGE_ST = { active: ["info", "جارية"], completed: ["ok", "مكتملة"], returned: ["accent", "أُعيدت"], rejected: ["bad", "مرفوضة"], skipped: ["", "تم تخطيها"], cancelled: ["", "ملغاة"] };

function meta(label, value, bad) {
  if (value === null || value === undefined || value === "") return null;
  return h("span", null, label + ": ", h("b", { class: bad ? "pri-urgent" : "" }, value));
}

function itemCard(it, { active, formal, onDone }) {
  const r = it.request;
  const st = STAGE_ST[it.status] || ["", it.status];
  return h("article", { class: ["rv-item", it.overdue && "overdue", formal && "exec"] },
    h("div", { class: "row wrap between" },
      h("div", { class: "row wrap" }, h("span", { class: "mono" }, r.request_number), r.type ? h("span", { class: "chip" }, r.type) : null, priority(r.priority),
        it.overdue ? h("span", { class: "badge bad" }, "متأخرة") : null,
        it.awaiting_clarification ? h("span", { class: "badge accent" }, "بانتظار إيضاح") : null),
      h("div", { class: "row wrap" },
        formal ? h("span", { class: "official" }, icon("stamp", "ic ic-sm"), "اعتماد رسمي") : h("span", { class: "badge" }, L.kind[it.kind] || it.kind),
        h("span", { class: ["badge", st[0]] }, st[1]))),
    h("h3", { class: "mt-8" }, h("a", { href: "#/requests/" + r.id }, r.title)),
    h("div", { class: "rv-meta mt-8" },
      meta("المرحلة", it.stage + (it.iteration > 1 ? ` (دورة ${it.iteration})` : "")),
      meta("الإدارة", r.department), meta("مالك الطلب", r.owner),
      meta("بدأت", it.started_at ? rel(it.started_at) : null),
      meta("الاستحقاق", it.due_at ? dt(it.due_at) : null, it.overdue),
      meta("انتهت", it.completed_at ? dt(it.completed_at) : null),
      meta("القرار", it.decision ? L.decision[it.decision] || it.decision : null)),
    active && it.decisions && it.decisions.length ? h("div", { class: "stage-detail mt-8" },
      decisionPanel({ stageId: it.stage_id, kind: it.kind, decisions: it.decisions, formal: formal || it.kind === "executive_approval", onDone, requestId: r.id })) : null,
    h("div", { class: "row end mt-8" }, linkBtn("فتح مساحة عمل الطلب", "/requests/" + r.id, { small: true, ic: "req", kind: "ghost" })));
}

function center({ endpoint, tabDefs, query, formal, onData }) {
  const keys = tabDefs.map(t => t[0]);
  const state = { tab: keys.includes(query.tab) ? query.tab : "pending", page: +query.page || 1 };
  const tabHost = h("div"), descEl = h("div", { class: "small muted mb-12" }), body = h("div");
  let counts = {};
  const drawTabs = () => replace(tabHost, tabs(tabDefs.map(([k, l]) => ({ key: k, label: l, count: counts[k] })), state.tab, k => { state.tab = k; state.page = 1; load(); }));
  const load = () => {
    setQuery({ tab: state.tab !== "pending" ? state.tab : "", page: state.page > 1 ? state.page : "" });
    descEl.textContent = (tabDefs.find(t => t[0] === state.tab) || [])[2] || "";
    return section(body, async () => {
      const r = await api.get(endpoint, { tab: state.tab, page: state.page, size: 20 });
      counts = onData(r) || {};
      drawTabs();
      const active = ACTIVE_TABS.includes(state.tab);
      return h("div", null,
        r.items.length ? h("div", { class: "rv-list" }, r.items.map(it => itemCard(it, { active, formal, onDone: () => load() })))
          : empty(state.tab === "pending" ? "لا توجد عناصر بانتظار قرارك" : "لا توجد عناصر في هذا التبويب", "", formal ? "stamp" : "review"),
        pager(r, p => { state.page = p; load(); }));
    });
  };
  drawTabs();
  load();
  return h("div", null, tabHost, descEl, body);
}

// ------------------------------------------------------------------ review box
export async function reviewBox(_, query) {
  return h("div", null,
    pageHead({ title: "صندوق المراجعة والاعتماد", sub: "مراحل المراجعة والاعتماد المسندة إليك في مسارات العمل، وسجل قراراتك السابقة" }),
    h("div", { class: "card" }, h("div", { class: "card-b" },
      center({ endpoint: "/review-box", tabDefs: REVIEW_TABS, query, formal: false, onData: r => r.counts || {} }))));
}

// ------------------------------------------------------------------ executive approvals
export async function executive(_, query) {
  const pendingEl = h("div", { class: "v ltr" }, "—");
  const banner = h("div", { class: "exec-banner" },
    h("div", { class: "seal-ic" }, icon("stamp")),
    h("div", { class: "grow" },
      h("div", { class: "tiny exec-kicker" }, "اعتماد رسمي"),
      h("h2", null, "مركز اعتمادات المدير التنفيذي"),
      h("div", { class: "small mt-8" }, "القرار في هذا المركز اعتماد رسمي يُسجَّل باسمك ويُربط بسلطة سارية في مصفوفة السلطات تغطي إدارة الطلب ودرجة سريته. إن لم توجد لديك سلطة سارية لهذا الإجراء يرفض النظام الاعتماد أو الرفض الرسمي."),
      can("authority.view") ? h("a", { href: "#/authority", class: "small exec-link" }, "مراجعة مصفوفة السلطات") : null),
    h("div", { class: "exec-count" }, pendingEl, h("div", { class: "tiny" }, "بانتظار الاعتماد")));
  return h("div", null,
    pageHead({ title: "اعتمادات المدير التنفيذي", sub: "الاعتمادات الرسمية للطلبات والخطابات وفق مصفوفة السلطات" }),
    banner,
    h("div", { class: "card exec-card" }, h("div", { class: "card-b" },
      center({ endpoint: "/executive-approvals", tabDefs: EXEC_TABS, query, formal: true, onData: r => { pendingEl.textContent = num(r.pending_count || 0); return { pending: r.pending_count }; } }))));
}

