// Application bootstrap: auth gate, shell (flat top navigation), router, global search, notifications.
import { api, onUnauthorized, onSessionChanged, setCsrf } from "./core/api.js";
import { h, replace, clear, trustedSvg } from "./core/dom.js";
import { icon } from "./core/icons.js";
import { route, parse, go } from "./core/router.js";
import { session, loadMe, can, canAny } from "./core/session.js";
import { t, lang, setLang, ensureDict } from "./core/i18n.js";
import { btn, field, input, toast, errorBox, loading, popover, debounce, avatar, errMsg, modal, countUp, revealOnScroll } from "./core/ui.js";
import { rel, dt } from "./core/fmt.js";

const root = document.getElementById("root");
const P = (file, name = "default") => () => import(`./pages/${file}.js`).then(m => m[name]);

// ------------------------------------------------------------------ routes
route("/", P("dashboard"));
route("/inbox", P("inbox"));
route("/requests", P("requests", "list"));
route("/requests/new", P("requests", "create"));
route("/requests/:id", P("requests", "workspace"));
route("/tasks", P("tasks", "list"));
route("/tasks/:id", P("tasks", "detail"));
route("/review", P("review", "reviewBox"));
route("/executive", P("review", "executive"));
route("/letters", P("hub", "letters"));
route("/letters/mine", P("letters", "myLetters"));
route("/letters/approvals", P("approvals"));
route("/approvals", P("approvals"));
route("/letters/incoming", P("letters", "incomingList"));
route("/letters/outgoing", P("letters", "outgoingList"));
route("/letters/internal", P("letters", "internalList"));
route("/letters/new/incoming", P("letters", "newIncoming"));
route("/letters/new/outgoing", P("generate"));
route("/letters/new/upload", P("letters", "newOutgoing"));
route("/letters/:id", P("letters", "detail"));
route("/letters/:id/cover", P("letters", "cover"));
route("/archive", P("documents", "archive"));
route("/documents/new", P("documents", "upload"));
route("/documents/:id", P("documents", "detail"));
route("/documents/:id/cover", P("documents", "cover"));
route("/dispatch", P("dispatch"));
route("/access-requests", P("access"));
route("/comms", P("comms", "list"));
route("/comms/:id", P("comms", "detail"));
route("/org", P("org", "chart"));
route("/org/units/:id", P("org", "unit"));
route("/employees", P("employees", "list"));
route("/employees/:id", P("employees", "profile"));
route("/hr", P("hr"));
route("/authority", P("authority"));
route("/admin", P("hub", "admin"));
route("/registry", P("registry"));
route("/users", P("admin", "users"));
route("/users/:id", P("admin", "user"));
route("/roles", P("admin", "roles"));
route("/roles/:id", P("admin", "role"));
route("/workflows", P("workflows", "list"));
route("/workflows/:id", P("workflows", "builder"));
route("/reports", P("reports"));
route("/reports/:key", P("reports"));
route("/audit", P("audit"));
route("/settings", P("settings", "settings"));
route("/integrations", P("settings", "integrations"));
route("/backups", P("settings", "backups"));
route("/health", P("settings", "health"));
route("/notifications", P("notifications"));
route("/account", P("account"));

// ------------------------------------------------------------------ navigation (flat: section -> visible page tabs)
const HR_PERMS = ["hr.leave.request", "hr.attendance.view", "hr.leave.manage", "hr.performance.view"];
export const ADMIN_PAGES = [
  ["/admin", "نظرة عامة", null, "gear"],
  ["/registry", "رموز الصادر والجهات", ["registry.manage"], "mail"],
  ["/users", "المستخدمون", ["users.view"], "users"],
  ["/roles", "الأدوار والصلاحيات", ["roles.view"], "shield"],
  ["/workflows", "مسارات العمل", ["workflow.create", "workflow.edit", "workflow.publish"], "flow"],
  ["/audit", "سجل التدقيق", ["audit.view", "security.events"], "log"],
  ["/settings", "الإعدادات", ["settings.view", "documents.types.manage", "numbering.manage"], "gear"],
  ["/integrations", "التكاملات", ["integration.manage"], "plug"],
  ["/backups", "النسخ الاحتياطي", ["backup.manage"], "backup"],
  ["/health", "حالة النظام", ["system.health"], "shield"],
];
const ADMIN_PERMS = ADMIN_PAGES.flatMap(p => p[2] || []);
const SECTIONS = [
  { label: "الرئيسية", href: "/", ic: "home", match: p => p === "/" },
  { label: "صندوق العمل", href: "/inbox", ic: "inbox", cnt: "work", match: p => /^\/(inbox|tasks|review|executive|access-requests|comms)(\/|$)/.test(p),
    tabs: [["/inbox", "مطلوب مني"], ["/tasks", "مهامي"], ["/review", "المراجعة", ["workflow.review", "workflow.approve"]],
      ["/executive", "الاعتمادات التنفيذية", ["workflow.approve"]], ["/access-requests", "طلبات الوصول", ["access.request", "access.approve"]],
      ["/comms", "المراسلات الداخلية", ["comms.send"]]] },
  { label: "الاعتماد", href: "/approvals", ic: "stamp", cnt: "approvals", show: () => isExecutive(),
    match: p => /^\/(approvals|letters\/approvals)(\/|$)/.test(p) },
  { label: "المراسلات", href: "/letters", ic: "mail", cnt: "letters",
    match: p => /^\/(letters|dispatch)(\/|$)/.test(p),
    tabs: [["/letters/mine", "واردة إليّ"], ["/letters/incoming", "سجل الوارد", ["letters.incoming.view", "letters.incoming.create"]], ["/letters/outgoing", "الصادر", ["letters.outgoing.view", "letters.outgoing.create", "letters.prepare_draft"]],
      ["/letters/internal", "الداخلي", ["letters.outgoing.view", "letters.outgoing.create", "letters.prepare_draft"]], ["/dispatch", "الإرسال والتسليم", ["letters.dispatch"]]] },
  { label: "الأرشيف", href: "/archive", ic: "archive", perms: ["archive.view_metadata"], match: p => /^\/(archive|documents)(\/|$)/.test(p) },
  { label: "الطلبات", href: "/requests", ic: "req", match: p => /^\/requests(\/|$)/.test(p) },
  { label: "المؤسسة", href: "/org", ic: "org", perms: ["org.view", "employees.view", ...HR_PERMS, "authority.view"], match: p => /^\/(org|employees|hr|authority)(\/|$)/.test(p),
    tabs: [["/org", "الهيكل التنظيمي", ["org.view"]], ["/employees", "الموظفون", ["employees.view"]], ["/hr", "الموارد البشرية", HR_PERMS], ["/authority", "مصفوفة السلطات", ["authority.view"]]] },
  { label: "التقارير", href: "/reports", ic: "chart", perms: ["reports.view", "reports.security", "letters.incoming.view", "letters.outgoing.view", "letters.incoming.create"], match: p => /^\/reports(\/|$)/.test(p) },
  { label: "الإدارة", href: "/admin", ic: "gear", perms: ADMIN_PERMS, match: p => /^\/(admin|registry|users|roles|workflows|settings|audit|integrations|backups|health)(\/|$)/.test(p),
    tabs: ADMIN_PAGES.map(([href, label, perms]) => [href, label, perms]) },
];
const allowed = perms => !perms || !perms.length || canAny(...perms);
// the Executive Director (who is also the Super Admin) — the only one everything passes through
export const isExecutive = () => can("system.full_access") || ((session.me && session.me.roles) || []).includes("executive_director");

// ------------------------------------------------------------------ theme
function applyTheme(th) {
  if (th) document.documentElement.dataset.theme = th; else delete document.documentElement.dataset.theme;
  try { th ? localStorage.setItem("eims.theme", th) : localStorage.removeItem("eims.theme"); } catch { /* ignore */ }
}
try { applyTheme(localStorage.getItem("eims.theme")); } catch { /* ignore */ }

// ------------------------------------------------------------------ login
async function loginScreen(msg) {
  let branding = {};
  try { branding = await api.get("/public/branding"); } catch { /* offline */ }
  const user = input("username", { autocomplete: "username", required: true, dir: "ltr" });
  const pass = input("password", { type: "password", autocomplete: "current-password", required: true, dir: "ltr" });
  const err = h("div", { class: "err-box hidden" });
  const form = h("form", { class: "col gap-12" },
    msg ? h("div", { class: "note warn" }, msg) : null,
    field("اسم المستخدم", user, { required: true }), field("كلمة المرور", pass, { required: true }), err,
    h("button", { class: "btn primary", type: "submit", style: { height: "44px", fontSize: "15px" } }, "دخول"));
  form.addEventListener("submit", async e => {
    e.preventDefault();
    err.classList.add("hidden");
    try {
      const r = await api.post("/auth/login", { username: user.value.trim(), password: pass.value });
      setCsrf(r.csrf_token, r.user_id);
      afterLogin(r.user_id);
      if (r.mfa_required) return mfaStep(false);
      if (r.mfa_enrollment_required) return mfaStep(true);
      return boot();
    } catch (ex) { replace(err, errMsg(ex)); err.classList.remove("hidden"); pass.value = ""; pass.focus(); }
  });
  const binders = [["b1", "الوارد"], ["b2", "الصادر"], ["b3", "القرارات"], ["b4", "العقود"], ["b5", "المحاضر"], ["b6", "التقارير"]];
  replace(root, h("div", { class: "login2" },
    h("section", { class: "panel" },
      branding.has_logo ? h("img", { class: "login-logo", src: "/api/v1/public/logo", alt: branding.org_name || "" }) : h("b", null, branding.org_name || ""),
      h("div", null, h("h1", null, "تسجيل الدخول"), h("div", { class: "muted small mt-8" }, branding.system_name || "")),
      form,
      h("div", { class: "tiny muted" }, "الجلسة محمية وتنتهي تلقائيًا عند عدم النشاط، وكل عمليات الدخول مسجلة.")),
    h("section", { class: "art", "aria-hidden": "true" },
      h("div", { class: "shelf" }, binders.map(([c, l]) => h("div", { class: ["binder", c] }, h("span", { class: "lbl" }, l), h("span", { class: "ring" })))),
      h("h2", null, "كل مستند في مكانه، وكل إجراء له مسؤول"),
      h("p", null, "سجّل الوارد والصادر، تابع الطلبات حتى الإغلاق، واحفظ المستندات في أرشيف مشفّر لا يُفتح إلا بصلاحية."),
      h("div", { class: "feats" }, [
        ["archive", "أرشيف مركزي مشفّر وبحث فوري"], ["qr", "غلاف خارجي ورمز QR للتحقق"],
        ["flow", "مراحل واضحة من الإعداد حتى الأرشفة"], ["shield", "صلاحيات وسجل تدقيق لكل عملية"],
      ].map(([ic, txt]) => h("div", null, icon(ic), txt))))));
  user.focus();
}

async function mfaStep(enroll) {
  const code = input("code", { inputmode: "numeric", autocomplete: "one-time-code", maxlength: 8, dir: "ltr", style: { letterSpacing: "4px", textAlign: "center", fontSize: "18px" } });
  const body = h("div", { class: "col" }, h("h2", null, enroll ? "تفعيل التحقق بخطوتين" : "التحقق بخطوتين"));
  if (enroll) {
    try {
      const en = await api.post("/auth/mfa/enroll");
      body.append(h("div", { class: "note info" }, "حسابك يتطلب التحقق بخطوتين. امسح الرمز بتطبيق المصادقة (مثل Google Authenticator أو Microsoft Authenticator) ثم أدخل الرمز المكون من 6 أرقام."),
        h("div", { style: { textAlign: "center" } }, trustedSvg(en.qr_svg)), h("div", { class: "tiny muted mono", style: { textAlign: "center" } }, en.secret));
    } catch (e) { body.append(errorBox(e)); }
  } else body.append(h("p", { class: "muted" }, "أدخل الرمز من تطبيق المصادقة."));
  const err = h("div", { class: "err-box hidden" });
  const form = h("form", null, body, field("رمز التحقق", code, { required: true }), err, h("div", { class: "row mt-12" }, h("button", { class: "btn primary", type: "submit" }, "تحقق"),
    btn("خروج", async () => { await api.post("/auth/logout").catch(() => {}); loginScreen(); }, { kind: "ghost" })));
  form.addEventListener("submit", async e => {
    e.preventDefault();
    try { await api.post(enroll ? "/auth/mfa/activate" : "/auth/mfa/verify", { code: code.value.trim() }); boot(); }
    catch (ex) { replace(err, errMsg(ex)); err.classList.remove("hidden"); code.value = ""; }
  });
  replace(root, h("div", { class: "center-page" }, h("div", { class: "card", style: { width: "min(440px,100%)", padding: "26px" } }, form)));
  code.focus();
}

function changePasswordScreen() {
  const cur = input("current", { type: "password", dir: "ltr", autocomplete: "current-password" });
  const nw = input("new", { type: "password", dir: "ltr", autocomplete: "new-password" });
  const err = h("div", { class: "err-box hidden" });
  const form = h("form", { class: "col" }, h("h2", null, "تغيير كلمة المرور"), h("p", { class: "muted small" }, "يجب تعيين كلمة مرور جديدة قبل المتابعة: 12 حرفًا على الأقل مع 3 أنواع من (حروف صغيرة، كبيرة، أرقام، رموز)."),
    field("كلمة المرور الحالية", cur), field("كلمة المرور الجديدة", nw), err, h("button", { class: "btn primary", type: "submit" }, "حفظ"));
  form.addEventListener("submit", async e => {
    e.preventDefault();
    try { await api.post("/auth/change-password", { current_password: cur.value, new_password: nw.value }); toast("تم تغيير كلمة المرور", "ok"); boot(); }
    catch (ex) { replace(err, errMsg(ex)); err.classList.remove("hidden"); }
  });
  replace(root, h("div", { class: "center-page" }, h("div", { class: "card", style: { width: "min(460px,100%)", padding: "26px" } }, form)));
}

// ------------------------------------------------------------------ verify (public)
async function verifyPage(ref) {
  const box = h("div", { class: "card verify-card" }, h("div", { class: "card-b" }, loading()));
  replace(root, h("div", { class: "center-page" }, box));
  try {
    const v = await api.get(`/public/verify/${encodeURIComponent(ref)}`);
    const rows = v.valid ? [["رقم المستند", h("span", { class: "mono" }, v.doc_code)], ["النوع", v.document_type], v.direction ? ["الاتجاه", v.direction] : null,
      v.letter_number ? ["رقم القيد", h("span", { class: "mono" }, v.letter_number)] : null, ["تاريخ التسجيل", dt(v.registered_at)],
      ["الحالة", v.status], ["الجهة المسجلة", v.registering_entity]].filter(Boolean) : [];
    replace(box, h("div", { class: "card-b", style: { padding: "26px" } },
      h("div", { class: ["seal", !v.valid && "bad"] }, icon(v.valid ? "check" : "x")),
      h("h2", { style: { textAlign: "center" } }, v.valid ? "مستند مسجل وصحيح" : "تعذر التحقق"),
      v.valid ? h("dl", { class: "dl mt-16" }, rows.map(([k, val]) => [h("dt", null, k), h("dd", null, val)])) : h("p", { class: "muted", style: { textAlign: "center" } }, v.message),
      v.notice ? h("div", { class: "note info mt-16" }, v.notice) : null,
      h("div", { class: "row mt-16", style: { justifyContent: "center" } }, h("a", { class: "btn primary", href: "/#/" }, "الدخول إلى المنظومة"))));
  } catch (e) { replace(box, h("div", { class: "card-b" }, errorBox(e))); }
}

// ------------------------------------------------------------------ shell
let shell = null;
// a short film of the system (captions, no voice) — played inside the app, from its own assets
function openTour() {
  const v = h("video", { class: "tour-video", src: "/assets/media/nacdw-eims-demo.mp4", poster: "/assets/media/nacdw-eims-demo.jpg", controls: true, autoplay: true, playsinline: true, preload: "auto" });
  modal({ title: t("جولة تعريفية بالنظام"), size: "wide", body: v, onClose: () => v.pause() });
  v.play().catch(() => { /* the browser may wait for a press on play */ });
}
function buildShell() {
  const me = session.me;
  const s = me.settings || {};
  const sections = SECTIONS.filter(sec => allowed(sec.perms) && (!sec.show || sec.show()));
  const navEl = h("nav", { class: "mainnav", "aria-label": "الأقسام الرئيسية" },
    sections.map(sec => h("a", { href: "#" + sec.href, dataset: { cnt: sec.cnt || "" } }, icon(sec.ic), h("span", null, sec.label), sec.cnt ? h("span", { class: "cnt hidden" }) : null)));
  const logo = h("a", { class: "brand-logo", href: "#/", title: s.org_name || "" },
    s.has_logo ? h("img", { src: "/api/v1/public/logo", alt: s.org_name || "" })
      : [h("span", { class: "mono-mark" }, "ت.و"), h("span", { class: "bt" }, h("b", null, s.org_name || ""), h("span", null, s.system_name || ""))]);
  // search
  const sInput = h("input", { type: "search", placeholder: "ابحث برقم أو موضوع…", "aria-label": "بحث" });
  const sWrap = h("div", { class: "search" }, icon("search"), sInput, h("kbd", null, "Ctrl K"));
  let pop = null;
  const runSearch = debounce(async () => {
    const q = sInput.value.trim();
    if (pop) { pop.remove(); pop = null; }
    if (q.length < 2) return;
    try {
      const res = await api.get("/search", { q });
      pop = h("div", { class: "search-pop" });
      let any = false;
      for (const g of res.groups || []) {
        if (!g.items || !g.items.length) continue;
        any = true;
        pop.append(h("div", { class: "grp" }, g.label), ...g.items.map(it => h("a", { href: "#" + it.link, onclick: () => { pop.remove(); pop = null; sInput.value = ""; } },
          h("div", { class: "bold small" }, it.title), it.subtitle ? h("div", { class: "tiny muted" }, it.subtitle) : null)));
      }
      if (!any) pop.append(h("div", { class: "empty small" }, "لا توجد نتائج ضمن صلاحياتك"));
      sWrap.append(pop);
    } catch { /* ignore */ }
  }, 250);
  sInput.addEventListener("input", runSearch);
  sInput.addEventListener("keydown", e => { if (e.key === "Enter" && sInput.value.trim().length >= 2 && can("archive.view_metadata")) { go("/archive?q=" + encodeURIComponent(sInput.value.trim())); if (pop) { pop.remove(); pop = null; } } });
  document.onkeydown = e => { if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "k") { e.preventDefault(); sInput.focus(); } };
  document.addEventListener("mousedown", e => { if (pop && !sWrap.contains(e.target)) { pop.remove(); pop = null; } });

  const bell = h("button", { class: "icon-btn", title: t("الإشعارات"), "aria-label": t("الإشعارات") }, icon("bell"), h("span", { class: "dot hidden" }));
  bell.addEventListener("click", () => openNotifications(bell));
  const quick = h("button", { class: "btn primary", type: "button" }, icon("plus"), "جديد");
  quick.addEventListener("click", () => {
    const items = quickActions();
    popover(quick, items.map(([l, href, ic]) => h("a", { href: "#" + href }, icon(ic), l)));
  });
  const userBtn = h("button", { class: "user-chip", type: "button" }, avatar(me.user.display_name),
    h("div", { class: "small uc-name", style: { textAlign: "start", lineHeight: 1.3 } }, h("div", { class: "bold" }, me.user.display_name), h("div", { class: "tiny muted" }, me.units[0] ? me.units[0].name : me.user.username)),
    icon("chevd", "ic"));
  userBtn.addEventListener("click", () => {
    let pp = null;
    const done = fn => () => { if (pp) pp.close(); fn(); };
    pp = popover(userBtn, [
      h("div", { class: "pop-head" }, h("b", null, me.user.display_name), h("div", { class: "tiny muted" }, `${me.user.username}${me.units[0] ? " — " + me.units[0].name : ""}`)),
      h("a", { href: "#/account" }, icon("user"), t("حسابي")),
      h("a", { href: "#/notifications" }, icon("bell"), t("الإشعارات")),
      h("button", { class: "mi", onclick: done(openTour) }, icon("play"), t("جولة تعريفية بالنظام")),
      h("button", { class: "mi", onclick: done(() => { const cur = document.documentElement.dataset.theme; applyTheme(cur === "dark" ? "light" : "dark"); }) }, icon("moon"), t("تبديل الوضع الليلي")),
      h("button", { class: "mi", dataset: { noTr: "1" }, onclick: done(() => { setLang(lang() === "ar" ? "en" : "ar").then(rebuild); }) }, icon("globe"), lang() === "ar" ? "English" : "العربية"),
      h("button", { class: "mi danger", onclick: done(logout) }, icon("logout"), t("تسجيل الخروج")),
    ]);
  });
  const menuBtn = h("button", { class: "icon-btn menu-btn", title: "القائمة", onclick: () => openDrawer(sections) }, icon("menu"));
  const langBtn = h("button", { class: "icon-btn lang-btn", type: "button", dataset: { noTr: "1" }, title: lang() === "ar" ? "English" : "العربية",
    onclick: () => setLang(lang() === "ar" ? "en" : "ar").then(rebuild) }, lang() === "ar" ? "EN" : "ع");
  // two rows: tools on top, the full menu below it — every section stays visible (it wraps instead of hiding)
  const top = h("header", { class: "topbar" },
    h("div", { class: "topbar-in" }, menuBtn, logo, sWrap, h("div", { class: "top-actions" }, quick, langBtn, bell, userBtn)),
    h("div", { class: "navrow" }, h("div", { class: "navrow-in" }, navEl)),
    h("div", { class: "scroll-line", "aria-hidden": "true" }));
  const subnav = h("div", { class: "subnav hidden" }, h("div", { class: "subnav-in" }));
  const content = h("main", { class: "content", id: "content", tabindex: "-1" });
  const banner = s.demo_mode ? h("div", { class: "demo-banner" }, "بيئة تجريبية — الإدارات والأشخاص والسلطات المعروضة تجريبية ومُعلَّمة بـ«تجريبي» إلى حين إدخال الهيكل الرسمي واعتماده") : null;
  const app = h("div", { class: "app" }, banner, top, subnav, h("div", { class: "main" }, content));
  replace(root, app);
  shell = { content, navEl, bell, subnav, sections };
  revealOnScroll(content);
  refreshBadges();
}

export function quickActions() {
  return [
    can("letters.incoming.create") && ["تسجيل خطاب وارد", "/letters/new/incoming", "inbox"],
    canAny("letters.outgoing.create", "letters.prepare_draft") && ["إنشاء خطاب صادر", "/letters/new/outgoing", "send"],
    can("archive.upload") && ["رفع مستند للأرشيف", "/documents/new", "upload"],
    can("requests.create") && ["طلب جديد", "/requests/new", "req"],
    can("tasks.create") && ["مهمة جديدة", "/tasks?new=1", "tasks"],
    can("comms.send") && ["مراسلة داخلية", "/comms?new=1", "msg"],
    can("hr.leave.request") && ["طلب إجازة", "/hr?tab=leaves", "calendar"],
  ].filter(Boolean);
}

function openDrawer(sections) {
  const { path } = parse();
  const back = h("div", { class: "drawer-back" });
  const close = () => { back.remove(); drawer.remove(); };
  back.addEventListener("click", close);
  const drawer = h("nav", { class: "drawer", "aria-label": "القائمة" },
    sections.map(sec => h("a", { href: "#" + sec.href, class: sec.match(path) ? "active" : "", onclick: close }, icon(sec.ic), sec.label)));
  document.body.append(back, drawer);
}

async function rebuild() { buildShell(); render(); }

async function refreshBadges() {
  if (!shell) return;
  try {
    const c = await api.get("/notifications/unread-count");
    const n = c.count ?? c.unread ?? 0;
    const dot = shell.bell.querySelector(".dot");
    dot.textContent = n > 99 ? "99+" : n; dot.classList.toggle("hidden", !n);
  } catch { /* ignore */ }
  try {
    const [c, acc] = await Promise.all([api.get("/tasks/counts"), api.get("/access-requests", { box: "review", status: "pending", size: 1 }).catch(() => ({ total: 0 }))]);
    const n = (c.open || 0) + (acc.total || 0);
    const el = shell.navEl.querySelector('[data-cnt="work"] .cnt');
    if (el) { el.textContent = n; el.classList.toggle("hidden", !n); }
  } catch { /* ignore */ }
  try {  // unread letters addressed to me
    const r = await api.get("/letters/inbox/mine", { status: "open", size: 1 });
    const el = shell.navEl.querySelector('[data-cnt="letters"] .cnt');
    if (el) { el.textContent = r.unread; el.classList.toggle("hidden", !r.unread); }
  } catch { /* ignore */ }
  if (isExecutive()) try {  // everything waiting for the Executive Director's approval
    const a = await api.get("/executive/approvals", { size: 1 });
    const el = shell.navEl.querySelector('[data-cnt="approvals"] .cnt');
    if (el) { el.textContent = a.count; el.classList.toggle("hidden", !a.count); }
  } catch { /* ignore */ }
}

async function openNotifications(anchor) {
  const list = h("div", null, loading());
  const pop = popover(anchor, [h("div", { class: "row between", style: { padding: "10px 14px", borderBottom: "1px solid var(--line-2)" } }, h("b", null, t("الإشعارات")),
    h("div", { class: "row" }, h("a", { href: "#/notifications", class: "small" }, t("عرض الكل")), btn(t("تعليم الكل كمقروء"), async () => { await api.post("/notifications/read-all"); refreshBadges(); load(); }, { small: true, kind: "ghost" }))), list], { cls: "notif-pop" });
  if (!pop) return;
  async function load() {
    try {
      const r = await api.get("/notifications", { size: 15 });
      const items = r.items || r;
      replace(list, items.length ? items.map(n => h("a", { class: ["notif", !n.is_read && "unread"], href: "#" + (n.link || "/notifications"), onclick: () => { api.post(`/notifications/${n.id}/read`).then(refreshBadges).catch(() => {}); } },
        icon(n.priority === "high" ? "alert" : "bell"), h("div", { class: "grow" }, h("div", { class: "small bold" }, n.title), n.body ? h("div", { class: "tiny muted" }, n.body) : null, h("div", { class: "tiny faint" }, rel(n.created_at))))) : h("div", { class: "empty small" }, "لا توجد إشعارات"));
    } catch (e) { replace(list, errorBox(e)); }
  }
  load();
}

async function logout() {
  try { await api.post("/auth/logout"); } catch { /* ignore */ }
  session.me = null; shell = null; announceSession(null); loginScreen();
}

// ---------------------------------------------------------- one browser, several tabs
// All tabs share the session cookie, so signing in/out in one tab changes the account behind the others.
// Tell the other tabs at once (instead of letting their next action fail on the CSRF check).
let resume = null; // { uid, hash } kept when a session expires, so the same user returns to the same page
function announceSession(uid) { try { localStorage.setItem("eims.session", JSON.stringify({ uid, t: Date.now() })); } catch { /* storage may be blocked */ } }
function afterLogin(uid) {
  announceSession(uid || "?");
  const back = resume && resume.uid && resume.uid === uid ? resume.hash : "";
  resume = null;
  history.replaceState(null, "", location.pathname + (back || "#/"));  // every sign-in starts on the user's own home page
}
let changedOpen = false;
async function sessionChanged(me) {
  if (changedOpen || !session.me) return;
  const was = session.me.user.display_name;
  if (!me) { try { me = await api.get("/auth/me"); } catch { me = null; } }
  if (me && me.user && me.user.id === session.me.user.id) { setCsrf(me.csrf_token, me.user.id); return; }
  changedOpen = true;
  const m = modal({ title: "تغيّر الحساب في هذا المتصفح", size: "narrow", onClose: () => { changedOpen = false; },
    body: h("div", { class: "col gap-12" },
      h("div", { class: "note warn" }, me && me.user
        ? `تم تسجيل الدخول بحساب «${me.user.display_name}» في نافذة أخرى، وكانت هذه الصفحة تعمل بحساب «${was}». لن يُنفَّذ أي إجراء من هذه الصفحة بالحساب الجديد.`
        : `تم تسجيل الخروج من نافذة أخرى، وكانت هذه الصفحة تعمل بحساب «${was}».`),
      h("div", { class: "small muted" }, "لتجربة أكثر من حساب في نفس الوقت: افتح كل حساب في نافذة تصفح خاصة (Incognito) أو في متصفح مختلف.")),
    footer: [btn(me && me.user ? "المتابعة بالحساب الحالي" : "تسجيل الدخول", () => { changedOpen = false; m.close(); history.replaceState(null, "", location.pathname + "#/"); shell = null; boot(); }, { kind: "primary" })] });
}
window.addEventListener("storage", e => {
  if (e.key !== "eims.session" || !session.me) return;
  let v = null; try { v = JSON.parse(e.newValue || "null"); } catch { v = null; }
  if (!v || v.uid !== session.me.user.id) sessionChanged(null);
});
onSessionChanged(me => sessionChanged(me));

// ------------------------------------------------------------------ render
function updateNav(rawPath) {
  const { query } = parse();
  // creation pages belong to the list they create into
  const path = rawPath === "/letters/new/incoming" ? "/letters/incoming"
    : rawPath === "/letters/new/outgoing" ? (query.internal === "1" ? "/letters/internal" : "/letters/outgoing") : rawPath;
  let current = null;
  shell.navEl.querySelectorAll("a").forEach((a, i) => {
    const on = shell.sections[i].match(path);
    a.classList.toggle("active", on);
    if (on) current = shell.sections[i];
  });
  const tabs = current && current.tabs ? current.tabs.filter(([, , perms]) => allowed(perms)) : [];
  shell.subnav.classList.toggle("hidden", tabs.length < 2);
  if (tabs.length >= 2) {
    const best = tabs.map(([href]) => href).filter(href => path === href || path.startsWith(href + "/")).sort((a, b) => b.length - a.length)[0];
    replace(shell.subnav.firstChild, tabs.map(([href, label]) => h("a", { href: "#" + href, class: href === best ? "active" : "" }, label)));
  }
}

let renderSeq = 0;
// ---- navigation feel: a thin progress bar while a page loads, the new page rises in, smooth return to the top
const routeBar = h("div", { class: "route-bar", "aria-hidden": "true" });
const toTop = h("button", { class: "to-top", type: "button", title: "إلى أعلى الصفحة", "aria-label": "إلى أعلى الصفحة",
  onclick: () => window.scrollTo({ top: 0, behavior: "smooth" }) }, icon("chevd"));
document.body.append(routeBar, toTop);
let scrollTick = false;
window.addEventListener("scroll", () => {
  if (scrollTick) return;
  scrollTick = true;
  requestAnimationFrame(() => {
    document.body.classList.toggle("scrolled", window.scrollY > 6);
    const room = document.documentElement.scrollHeight - window.innerHeight;
    document.documentElement.style.setProperty("--read", room > 40 ? Math.min(1, window.scrollY / room).toFixed(4) : 0);
    toTop.classList.toggle("show", window.scrollY > 500);
    scrollTick = false;
  });
}, { passive: true });
function barStart() { routeBar.classList.remove("done"); void routeBar.offsetWidth; routeBar.classList.add("on"); }
function barDone() { routeBar.classList.remove("on"); routeBar.classList.add("done"); }

async function render() {
  const { route: r, params, query, path } = parse();
  if (!shell) return;
  updateNav(path);
  const seq = ++renderSeq;
  const samePage = shell.lastPath === path;  // only the query changed (filters, tabs): stay where you are
  shell.lastPath = path;
  barStart();
  if (!samePage) replace(shell.content, loading());
  if (!r) { barDone(); replace(shell.content, errorBox({ message: "الصفحة غير موجودة" })); return; }
  try {
    const fn = await r.loader();
    const node = await fn(params, query);
    if (seq !== renderSeq) return;
    if (node && node.classList && !samePage) node.classList.add("page-enter");
    replace(shell.content, node);
    if (!samePage) countUp(node);
    shell.content.focus({ preventScroll: true });
    if (!samePage) window.scrollTo({ top: 0, behavior: window.scrollY > 900 ? "auto" : "smooth" });
    barDone();
  } catch (e) {
    barDone();
    console.error(e);
    if (seq !== renderSeq) return;
    if (e && e.status === 401) return;
    replace(shell.content, errorBox(e));
  }
}
window.addEventListener("hashchange", render);
window.addEventListener("eims:refresh-badges", refreshBadges);
setInterval(() => { if (shell) refreshBadges(); }, 60000);

onUnauthorized(e => { resume = session.me ? { uid: session.me.user.id, hash: location.hash } : null; session.me = null; shell = null; loginScreen(e.code === "session_idle" ? "انتهت الجلسة بسبب عدم النشاط" : "انتهت الجلسة، يرجى تسجيل الدخول"); });

async function boot() {
  try { await ensureDict(); } catch { /* falls back to Arabic */ }
  const verifyMatch = location.pathname.match(/^\/verify\/([^/]+)$/) || (location.hash.match(/^#\/verify\/([^/?]+)/));
  if (verifyMatch) return verifyPage(verifyMatch[1]);
  try {
    const me = await loadMe();
    if (me.pending_mfa) return mfaStep(!me.user.mfa_enabled);
    if (me.user.must_change_password) return changePasswordScreen();
    document.title = (me.settings && me.settings.system_name) || document.title;
    buildShell();
    render();
  } catch (e) {
    if (e.status === 401) return loginScreen();
    replace(root, h("div", { class: "center-page" }, errorBox(e)));
  }
}
boot();
export { go, clear };
