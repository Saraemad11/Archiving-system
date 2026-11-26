// Home: one clear page — search the archive, start a common action, see what is waiting for you.
import { api } from "../core/api.js";
import { session, can, canAny } from "../core/session.js";
import { go } from "../core/router.js";
import { lang } from "../core/i18n.js";
import { rel, dt, num, L } from "../core/fmt.js";
import { h, icon, card, table, badge, levelBadge, empty, linkBtn } from "../core/ui.js";
import { quickActions } from "../app.js";
import { loadWork, workRow } from "./inbox.js";

const safe = p => p.catch(() => null);
const QUICK_TEXT = {
  "/letters/new/incoming": ["سجّل خطابًا استلمته وارفع نسخته", "alt"],
  "/letters/new/outgoing": ["اكتب مسودة خطاب وأرسلها للمراجعة", ""],
  "/documents/new": ["احفظ مستندًا أو أكثر في الأرشيف", "navy"],
  "/requests/new": ["ابدأ طلبًا إداريًا أو طلب شراء أو مراجعة", ""],
  "/tasks?new=1": ["أسند عملًا لنفسك أو لزميل", "navy"],
  "/comms?new=1": ["أرسل رسالة داخلية لزميل أو إدارة", "navy"],
  "/hr?tab=leaves": ["قدّم طلب إجازة وتابع موافقته", "alt"],
};

export default async function home() {
  const me = session.me;
  const hour = Number(new Intl.DateTimeFormat("en-GB", { hour: "numeric", hour12: false, timeZone: "Africa/Cairo" }).format(new Date()));
  const name = me.user.display_name.replace(/\s*\(.*?\)/, "");
  const [work, myReq, incoming, outgoing, counts, dash, myLetters, outAppr] = await Promise.all([
    safe(loadWork()),
    safe(api.get("/requests", { box: "mine", status: "draft,submitted,in_progress,pending_closure", size: 5 })),
    can("letters.incoming.view") ? safe(api.get("/letters", { direction: "incoming", size: 6 })) : null,
    can("letters.outgoing.view") ? safe(api.get("/letters", { direction: "outgoing", size: 6 })) : null,
    safe(api.get("/tasks/counts")),
    safe(api.get("/dashboard")),
    safe(api.get("/letters/inbox/mine", { status: "open", size: 5 })),
    can("workflow.approve") ? safe(api.get("/executive/approvals")) : null,
  ]);
  const W = (dash && dash.widgets) || {};
  const items = work || [];
  const late = items.filter(i => i.late).length;

  const search = h("input", { type: "search", placeholder: "ابحث في الأرشيف: رقم وارد أو صادر، رقم مستند، موضوع، جهة، أو رمز QR", "aria-label": "بحث في الأرشيف" });
  search.addEventListener("keydown", e => {
    if (e.key !== "Enter" || search.value.trim().length < 2) return;
    const q = encodeURIComponent(search.value.trim());
    go(can("archive.view_metadata") ? "/archive?q=" + q : "/requests?q=" + q);
  });
  const hero = h("section", { class: "home-hero" },
    h("div", null,
      h("h1", null, `${hour < 12 ? "صباح الخير" : "مساء الخير"}، ${name}`),
      h("div", { class: "date" }, new Intl.DateTimeFormat(lang() === "ar" ? "ar-EG-u-nu-latn" : "en-GB", { weekday: "long", year: "numeric", month: "long", day: "numeric", timeZone: "Africa/Cairo" }).format(new Date()),
        me.units.length ? " — " + me.units.map(u => u.name).join("، ") : ""),
      h("div", { class: "big-search" }, icon("search"), search, h("div", { class: "hint" }, "اضغط Enter للبحث. النتائج تعرض فقط ما تسمح به صلاحياتك."))),
    h("div", { class: "stat-strip", style: { flexDirection: "column", minWidth: "190px" } },
      h("a", { href: "#/inbox", class: late ? "bad" : "" }, h("div", { class: "v" }, num(items.length)), h("div", { class: "l" }, late ? `مطلوب منك — منها ${late} متأخر` : "مطلوب منك الآن")),
      counts ? h("a", { href: "#/tasks?view=completed" }, h("div", { class: "v" }, num(counts.completed_week)), h("div", { class: "l" }, "أنجزتها هذا الأسبوع")) : null));

  const actions = quickActions();
  const quick = actions.length ? h("section", { class: "mt-16" }, h("div", { class: "section-title" }, "ابدأ من هنا"),
    h("div", { class: "quick" }, actions.map(([label, href, ic]) => {
      const [txt, tone] = QUICK_TEXT[href] || ["", ""];
      return h("a", { href: "#" + href, class: tone }, h("span", { class: "qi" }, icon(ic)), h("b", null, label), txt ? h("span", null, txt) : null);
    }))) : null;

  const workCard = card(h("div", { class: "row grow" }, h("h3", null, "مطلوب منك"), items.length ? h("span", { class: "badge accent" }, num(items.length)) : null),
    items.length ? h("div", { class: "work-list" }, items.slice(0, 6).map(workRow)) : empty("لا يوجد ما ينتظرك الآن", "ستظهر هنا أي مهمة أو اعتماد يُسند إليك", "check"),
    { flush: true, actions: [items.length > 6 ? linkBtn("عرض الكل", "/inbox", { small: true, kind: "ghost" }) : null] });

  const letters = [...((incoming && incoming.items) || []), ...((outgoing && outgoing.items) || [])]
    .sort((a, b) => (b.registered_at || "").localeCompare(a.registered_at || "")).slice(0, 7);
  const lettersCard = (incoming || outgoing) ? card("أحدث المراسلات", letters.length ? table({ rows: letters, onRow: l => go("/letters/" + l.id), columns: [
    { label: "", render: l => h("span", { class: ["badge", l.direction === "incoming" ? "info" : "brand"] }, L.direction[l.direction]) },
    { label: "الرقم", render: l => h("span", { class: "mono" }, l.letter_number || "مسودة") },
    { label: "الموضوع", render: l => h("span", { class: "small" }, l.subject) },
    { label: "الجهة", render: l => h("span", { class: "small muted" }, l.external_entity || "") },
    { label: "الحالة", render: l => badge(l.status) },
  ] }) : empty("لا توجد مراسلات بعد", "", "mail"), { flush: true, actions: [linkBtn("كل المراسلات", "/letters", { small: true, kind: "ghost" })] }) : null;

  const reqCard = card("طلباتي المفتوحة", myReq && myReq.items.length ? h("div", { class: "work-list" }, myReq.items.map(r => h("a", { class: "work-item", href: "#/requests/" + r.id },
    h("span", { class: "wi" }, icon("req")),
    h("div", null, h("div", { class: "t1" }, r.title), h("div", { class: "t2" }, `${r.request_number} · ${r.current_stage || L.status[r.status][0]}`)),
    h("div", { class: "due" }, h("div", { class: "progress", style: { width: "90px" } }, h("i", { style: { width: (r.progress || 0) + "%" } })), h("div", { class: "tiny" }, (r.progress || 0) + "%")))))
    : empty("لا توجد طلبات مفتوحة", "", "req"), { flush: true, actions: [can("requests.create") ? linkBtn("طلب جديد", "/requests/new", { small: true, ic: "plus" }) : null] });

  // role-specific: what this person is responsible for, first
  const tile = (label, v, href, tone = "") => h("a", { class: ["kpi", tone], href: "#" + href }, h("div", { class: "v" }, num(v)), h("div", { class: "l" }, label));
  const admin = W.admin ? card("ملخص النظام", h("div", { class: "col gap-12" },
    h("div", { class: "kpi-row" },
      tile("مستخدمون نشطون", (W.admin.users || {}).active, "/users"), tile("إدارات", (W.admin.users || {}).departments, "/org"),
      tile("تنبيهات أمنية مفتوحة", (W.admin.security_alerts || {}).open || 0, "/audit", (W.admin.security_alerts || {}).open ? "bad" : ""),
      W.department ? tile("مهام متأخرة في المؤسسة", W.department.overdue_tasks, "/tasks?view=department", W.department.overdue_tasks ? "bad" : "") : null,
      W.archive ? tile("وارد اليوم", W.archive.incoming_today, "/letters/incoming") : null,
      W.archive ? tile("طلبات وصول مفتوحة", W.archive.open_access_requests, "/access-requests?box=review") : null),
    h("div", { class: "row wrap gap-6" }, ...[["/org", "الهيكل والموظفين"], ["/hr?tab=attendance", "الحضور والانصراف"], ["/requests", "كل الطلبات"],
      ["/letters/incoming", "كل الخطابات"], ["/archive", "الأرشيف"], ["/audit", "سجل التدقيق"]].map(([href, l]) => h("a", { class: "btn small", href: "#" + href }, l))))) : null;
  const dept = W.department && !W.admin ? card(W.department.scope === "all" ? "متابعة المهام" : `إدارتي${W.department.units && W.department.units.length ? " — " + W.department.units.map(u => u.name).join("، ") : ""}`,
    h("div", { class: "col gap-12" },
      h("div", { class: "kpi-row" }, tile("مهام مفتوحة", W.department.open_tasks, "/tasks?view=department"),
        tile("متأخرة", W.department.overdue_tasks, "/tasks?view=department", W.department.overdue_tasks ? "bad" : "")),
      (W.department.workload_per_employee || []).length ? table({ rows: W.department.workload_per_employee.slice(0, 8), columns: [
        { label: "الموظف", render: x => x.name }, { label: "مفتوحة", render: x => num(x.open) },
        { label: "متأخرة", render: x => (x.overdue ? h("span", { class: "badge bad" }, num(x.overdue)) : "0") }] }) : null)) : null;
  const arch = W.archive && !W.admin ? card("الأرشيف والمراسلات", h("div", { class: "kpi-row" },
    tile("وارد اليوم", W.archive.incoming_today, "/letters/incoming"), tile("بانتظار التوجيه", W.archive.incoming_awaiting_routing, "/letters/incoming?status=registered"),
    tile("صادر بانتظار الإصدار", W.archive.outgoing_awaiting_issuance, "/letters/outgoing?status=approved"),
    tile("بانتظار الأرشفة", W.archive.pending_archiving, "/archive"))) : null;
  const mine = myLetters && myLetters.items.length ? card(`خطابات واردة إليّ${myLetters.unread ? ` (${myLetters.unread} جديد)` : ""}`,
    h("div", { class: "work-list" }, myLetters.items.map(l => h("a", { class: "work-item", href: "#/letters/" + l.id },
      h("span", { class: "wi letter" }, icon("inbox")),
      h("div", null, h("div", { class: ["t1", !l.read_at && "bold"] }, l.subject), h("div", { class: "t2" }, [l.letter_number, l.routed_by ? "من " + l.routed_by : ""].filter(Boolean).join(" · ")))))),
    { flush: true, actions: [linkBtn("الكل", "/letters/mine", { small: true, kind: "ghost" })] }) : null;
  // the Executive Director's own box: outgoing letters that are sent only with his approval
  const KL = { letters: "خطاب صادر", documents: "قرار / تقرير", other: "طلب" };
  const appr = outAppr && outAppr.count ? card(h("div", { class: "row grow" }, h("h3", null, "بانتظار اعتمادك قبل أن يصدر"), h("span", { class: "badge accent" }, num(outAppr.count))),
    h("div", { class: "work-list" }, outAppr.items.slice(0, 6).map(x => h("a", { class: "work-item", href: "#/approvals" + (x.kind === "all" ? "" : "?kind=" + x.kind) },
      h("span", { class: "wi approve" }, icon(x.kind === "letters" ? "send" : x.kind === "documents" ? "stamp" : "req")),
      h("div", null, h("div", { class: "t1" }, x.title), h("div", { class: "t2" }, [KL[x.kind], x.kind === "letters" ? `إلى ${x.entity || "—"}` : x.doc_code,
        x.requested_by ? `أعدّه ${x.requested_by}` : "", x.expected_number].filter(Boolean).join(" · "))),
      h("div", { class: "due" }, h("div", { class: "small bold", style: { color: "var(--brand)" } }, "قرّر ‹"))))),
    { flush: true, actions: [linkBtn("فتح «الاعتماد»", "/approvals", { small: true, kind: "primary" })] }) : null;
  return h("div", null, hero,
    appr ? h("div", { class: "mt-16" }, appr) : null,
    admin ? h("div", { class: "mt-16" }, admin) : null,
    dept ? h("div", { class: "mt-16" }, dept) : null,
    arch ? h("div", { class: "mt-16" }, arch) : null,
    h("div", { class: "grid g-2 mt-16" }, workCard, mine || lettersCard || reqCard),
    quick,
    mine && lettersCard ? h("div", { class: "mt-16" }, lettersCard) : null,
    mine || lettersCard ? h("div", { class: "mt-16" }, reqCard) : null);
}

export { canAny, dt, levelBadge };
