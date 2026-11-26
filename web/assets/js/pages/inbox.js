// "مطلوب مني" — one list of everything waiting for the current user: tasks, reviews/approvals, access decisions, unread mail.
import { api } from "../core/api.js";
import { can, canAny } from "../core/session.js";
import { rel, dt, L } from "../core/fmt.js";
import { h, replace, icon, card, empty, section, linkBtn } from "../core/ui.js";

const safe = p => p.catch(() => null);

export async function loadWork() {
  const [mine, reviews, access, mail, letters] = await Promise.all([
    safe(api.get("/tasks", { view: "mine", size: 100 })),
    canAny("workflow.review", "workflow.approve") ? safe(api.get("/tasks", { view: "review", size: 100 })) : null,
    safe(api.get("/access-requests", { box: "review", status: "pending,info_requested", size: 50 })),
    can("comms.send") ? safe(api.get("/comms/inbox", { unread: true, size: 30 })) : null,
    safe(api.get("/letters/inbox/mine", { status: "open", size: 50 })),
  ]);
  const reviewIds = new Set(((reviews && reviews.items) || []).map(t => t.id));
  const now = Date.now();
  const items = [];
  for (const t of (mine && mine.items) || []) {
    const kind = reviewIds.has(t.id) ? "approve" : "task";
    items.push({
      kind, title: t.title, sub: [t.request && t.request.request_number, t.task_number, L.status[t.status] ? L.status[t.status][0] : t.status].filter(Boolean).join(" · "),
      due: t.due_at, late: t.overdue, href: t.request && kind === "approve" ? "/requests/" + t.request.id : "/tasks/" + t.id,
      action: kind === "approve" ? "راجِع واتخذ القرار" : "افتح المهمة",
    });
  }
  for (const a of (access && access.items) || []) {
    if (!a.can_decide) continue;
    items.push({ kind: "access", title: `طلب وصول من ${a.requester_name || ""}`, sub: `${a.document ? a.document.doc_code : ""} · ${a.reason || ""}`,
      due: null, created: a.created_at, href: "/access-requests?box=review", action: "اتخذ القرار" });
  }
  for (const l of (letters && letters.items) || []) {
    items.push({ kind: "letter", title: l.subject, sub: [l.letter_number, l.route_role, l.routed_by ? "من " + l.routed_by : "", l.read_at ? "" : "جديد"].filter(Boolean).join(" · "),
      due: l.deadline, late: l.deadline && new Date(l.deadline).getTime() < now, created: l.routed_at, href: "/letters/" + l.id,
      action: l.read_at ? "تابِع الخطاب" : "اقرأ الخطاب" });
  }
  for (const m of (mail && mail.items) || []) {
    items.push({ kind: "msg", title: m.subject, sub: `من ${m.sender && m.sender.name ? m.sender.name : ""}`, due: null, created: m.created_at, href: "/comms/" + m.id, action: "اقرأ" });
  }
  const order = it => (it.late ? 0 : 1) * 1e13 + (it.due ? new Date(it.due).getTime() : now + 1e12);
  items.sort((a, b) => order(a) - order(b));
  return items;
}

const KINDS = { task: ["tasks", "مهمة"], approve: ["stamp", "مراجعة / اعتماد"], access: ["key", "طلب وصول"], letter: ["inbox", "خطاب وارد إليك"], msg: ["mail", "رسالة"] };

export function workRow(it) {
  const [ic, kindLabel] = KINDS[it.kind];
  return h("a", { class: "work-item", href: "#" + it.href },
    h("span", { class: ["wi", it.kind] }, icon(ic)),
    h("div", null, h("div", { class: "t1" }, it.title), h("div", { class: "t2" }, h("span", { class: "badge" }, kindLabel), " ", it.sub)),
    h("div", { class: ["due", it.late && "late"] }, it.due ? (it.late ? "متأخر — " : "مستحق ") + rel(it.due) : it.created ? rel(it.created) : "",
      h("div", { class: "small bold", style: { color: "var(--brand)" } }, it.action, " ‹")));
}

export default async function inbox(_, query) {
  const items = await loadWork();
  const state = { f: query.f || "all" };
  const counts = { all: items.length, task: 0, approve: 0, access: 0, letter: 0, msg: 0, late: 0 };
  items.forEach(i => { counts[i.kind]++; if (i.late) counts.late++; });
  const list = h("div");
  const draw = () => {
    const shown = items.filter(i => state.f === "all" || (state.f === "late" ? i.late : i.kind === state.f));
    replace(list, shown.length ? h("div", { class: "work-list" }, shown.map(workRow))
      : empty(state.f === "all" ? "لا يوجد ما ينتظرك الآن" : "لا توجد عناصر في هذا التصنيف", state.f === "all" ? "كل شيء منجز. ستظهر هنا أي مهمة أو اعتماد أو طلب يُسند إليك." : "", "check"));
  };
  const chips = h("div", { class: "chips" }, [["all", "الكل"], ["late", "المتأخر"], ["letter", "خطابات واردة إليّ"], ["approve", "مراجعات واعتمادات"], ["task", "مهام"], ["access", "طلبات وصول"], ["msg", "رسائل"]]
    .filter(([k]) => k === "all" || counts[k] > 0 || k === "late")
    .map(([k, label]) => {
      const b = h("button", { type: "button", class: state.f === k ? "on" : "" }, label, h("span", { class: "n" }, counts[k]));
      b.addEventListener("click", () => { state.f = k; chips.querySelectorAll("button").forEach(x => x.classList.toggle("on", x === b)); draw(); });
      return b;
    }));
  draw();
  return h("div", null,
    h("div", { class: "page-head" }, h("div", { class: "grow" }, h("h1", null, "مطلوب مني"),
      h("div", { class: "sub" }, "كل ما ينتظر قرارك أو عملك في مكان واحد — مرتب من الأقدم استحقاقًا"))),
    h("div", { class: "mb-12" }, chips),
    h("div", { class: "card" }, list),
    h("div", { class: "row wrap mt-12 small muted" }, "عرض تفصيلي:", linkBtn("كل مهامي", "/tasks", { small: true, kind: "ghost" }),
      canAny("workflow.review", "workflow.approve") ? linkBtn("سجل قرارات المراجعة", "/review", { small: true, kind: "ghost" }) : null,
      can("workflow.approve") ? linkBtn("الاعتمادات التنفيذية", "/executive", { small: true, kind: "ghost" }) : null));
}

export { section, card, dt };
