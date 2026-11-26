// Notifications center: my notifications (unread / event filters, mark read) and per-event delivery preferences.
import { api } from "../core/api.js";
import { go, setQuery } from "../core/router.js";
import { dt, rel, num } from "../core/fmt.js";
import { h, replace, icon, pageHead, card, pager, btn, select, toast, section, empty, tabs } from "../core/ui.js";

const refreshBadges = () => window.dispatchEvent(new Event("eims:refresh-badges"));
// Scheduled-report notifications link to /reports/{key}?…; the router serves the reports center at /reports?key=…
const fixLink = l => (l && /^\/reports\/[a-z_]+/.test(l) ? "/reports?key=" + l.slice(9).replace("?", "&") : l);

export default async function notifications(_, query) {
  const prefs = await api.get("/notifications/preferences").catch(() => ({ items: [] }));
  const labels = Object.fromEntries(prefs.items.map(p => [p.event_type, p.label]));
  const body = h("div");
  let active = query.tab === "prefs" ? "prefs" : "list";
  const show = k => { active = k; setQuery(k === "prefs" ? { tab: "prefs" } : {}); section(body, () => (k === "prefs" ? prefsTab() : listTab(labels, query))); };
  show(active);
  return h("div", null,
    pageHead({ title: "الإشعارات", sub: "كل ما يحتاج انتباهك داخل المنظومة" }),
    h("div", { class: "card" }, h("div", { class: "card-b" }, tabs([{ key: "list", label: "الإشعارات" }, { key: "prefs", label: "تفضيلات الإشعارات" }], active, show), body)));
}

async function listTab(labels, query) {
  const state = { unread: query.unread === "1", event_type: query.event_type || "", page: 1 };
  const out = h("div");
  const seg = h("div", { class: "segmented" });
  const markAll = btn("تعليم الكل كمقروء", async () => { const r = await api.post("/notifications/read-all"); toast(r.marked ? `تم تعليم ${num(r.marked)} إشعار كمقروء` : "لا توجد إشعارات غير مقروءة", "ok"); refreshBadges(); load(); }, { small: true, ic: "check" });
  const load = () => section(out, async () => {
    setQuery({ unread: state.unread ? "1" : "", event_type: state.event_type });
    const r = await api.get("/notifications", { unread: state.unread || undefined, event_type: state.event_type, page: state.page, size: 20 });
    replace(seg, [[false, "الكل"], [true, `غير المقروءة${r.unread ? ` (${num(r.unread)})` : ""}`]].map(([v, l]) =>
      h("button", { type: "button", class: state.unread === v ? "on" : "", onclick: () => { state.unread = v; state.page = 1; load(); } }, l)));
    markAll.disabled = !r.unread;
    if (!r.items.length) return empty(state.unread ? "لا توجد إشعارات غير مقروءة" : "لا توجد إشعارات", "", "bell");
    const open = async n => { if (!n.is_read) { await api.post(`/notifications/${n.id}/read`).catch(() => {}); refreshBadges(); } if (n.link) go(fixLink(n.link)); else load(); };
    return h("div", null, h("div", { class: "notif-list" }, r.items.map(n => h("div", { class: ["notif-row", !n.is_read && "unread"] },
      h("span", { class: ["notif-ic", n.priority === "high" && "high"] }, icon(n.priority === "high" ? "alert" : "bell")),
      h("div", { class: "grow" },
        h("div", { class: "row wrap gap-4" }, h("a", { href: "#" + (fixLink(n.link) || "/notifications"), class: "bold small", onclick: e => { e.preventDefault(); open(n); } }, n.title),
          n.event_label || labels[n.event_type] ? h("span", { class: "chip tiny" }, n.event_label || labels[n.event_type]) : null),
        n.body ? h("div", { class: "small muted pre-line" }, n.body) : null,
        h("div", { class: "tiny faint", title: dt(n.created_at) }, rel(n.created_at), n.is_read && n.read_at ? ` · قُرئ ${rel(n.read_at)}` : "")),
      n.is_read ? null : btn("تعليم كمقروء", async () => { await api.post(`/notifications/${n.id}/read`); refreshBadges(); load(); }, { small: true, kind: "ghost", ic: "check" })))),
    pager(r, p => { state.page = p; load(); }));
  });
  const ev = select("event_type", [["", "كل أنواع الأحداث"], ...Object.entries(labels)], state.event_type, { onchange: e => { state.event_type = e.target.value; state.page = 1; load(); } });
  load();
  return h("div", null, h("div", { class: "filters mb-12" }, seg, ev, h("div", { class: "grow" }), markAll), out);
}

async function prefsTab() {
  const p = await api.get("/notifications/preferences");
  const rows = p.items.map(i => ({ ...i }));
  const toggle = (r, k) => h("input", { type: "checkbox", checked: r[k], "aria-label": k, onchange: e => { r[k] = e.target.checked; } });
  const all = k => btn(k === "in_app" ? "تفعيل الكل داخل النظام" : "تفعيل الكل بالبريد", () => { rows.forEach(r => { r[k] = true; }); replace(list, draw()); }, { small: true, kind: "ghost" });
  const draw = () => h("div", { class: "table-wrap" }, h("table", { class: "t" },
    h("thead", null, h("tr", null, h("th", null, "الحدث"), h("th", { class: "c" }, "داخل النظام"), h("th", { class: "c" }, "البريد الإلكتروني"))),
    h("tbody", null, rows.map(r => h("tr", null, h("td", null, h("div", null, r.label), h("div", { class: "tiny mono faint" }, r.event_type)),
      h("td", { class: "c" }, toggle(r, "in_app")), h("td", { class: "c" }, toggle(r, "email")))))));
  const list = h("div", null, draw());
  return h("div", { class: "col gap-12" },
    h("div", { class: ["note", p.email_configured ? "info" : "warn"] }, h("div", { class: "row top" }, icon("mail"), h("div", null, p.email_note,
      p.email_configured && !p.user_has_email ? h("div", { class: "tiny" }, "لا يوجد بريد إلكتروني مسجل لحسابك؛ تواصل مع مسؤول النظام لإضافته.") : null))),
    card(null, list, { flush: true, actions: [] }),
    h("div", { class: "row wrap" }, btn("حفظ التفضيلات", async () => {
      const r = await api.put("/notifications/preferences", { items: rows.map(({ event_type, in_app, email }) => ({ event_type, in_app, email })) });
      r.items.forEach((x, i) => Object.assign(rows[i], x)); toast("تم حفظ التفضيلات", "ok");
    }, { kind: "primary", ic: "check" }), all("in_app"), all("email")));
}
