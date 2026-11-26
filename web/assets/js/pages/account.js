// My account: profile summary, password change, two-step verification (TOTP), active sessions, theme & language.
import { api } from "../core/api.js";
import { trustedSvg } from "../core/dom.js";
import { session, loadMe } from "../core/session.js";
import * as lk from "../core/lookups.js";
import { dt, rel } from "../core/fmt.js";
import { h, replace, icon, pageHead, card, table, btn, field, input, toast, section, dl, avatar, confirmDialog, errMsg } from "../core/ui.js";

const store = (k, v) => { try { v === null ? localStorage.removeItem(k) : localStorage.setItem(k, v); } catch { /* storage unavailable */ } };
const read = k => { try { return localStorage.getItem(k); } catch { return null; } };
const browser = ua => {
  if (!ua) return "—";
  const b = /Edg\//.test(ua) ? "Edge" : /OPR\//.test(ua) ? "Opera" : /Firefox\//.test(ua) ? "Firefox" : /Chrome\//.test(ua) ? "Chrome" : /Safari\//.test(ua) ? "Safari" : "متصفح";
  const os = /Windows/.test(ua) ? "Windows" : /Android/.test(ua) ? "Android" : /iPhone|iPad/.test(ua) ? "iOS" : /Mac OS/.test(ua) ? "macOS" : /Linux/.test(ua) ? "Linux" : "";
  return os ? `${b} — ${os}` : b;
};

export default async function account() {
  const me = session.me;
  const levels = await lk.levels().catch(() => []);
  const lv = levels.filter(l => l.rank <= me.clearance_rank).sort((a, b) => b.rank - a.rank)[0];
  const profile = card("الملف الشخصي", h("div", null,
    h("div", { class: "row mb-12" }, avatar(me.user.display_name, "lg"), h("div", null, h("h2", null, me.user.display_name), h("div", { class: "small muted ltr" }, "@" + me.user.username),
      me.user.is_demo ? h("span", { class: "badge warn" }, "حساب تجريبي") : null)),
    dl([
      ["البريد الإلكتروني", me.user.email ? h("span", { class: "ltr" }, me.user.email) : null],
      me.employee ? ["الموظف", `${me.employee.name}${me.employee.employee_no ? " — " + me.employee.employee_no : ""}`] : null,
      ["الإدارات", me.units.length ? me.units.map(u => u.name).join("، ") : null],
      ["الأدوار", me.roles.length ? h("div", { class: "row wrap gap-4" }, me.roles.map(r => h("span", { class: "chip small", title: r }, (me.role_names && me.role_names[r]) || r))) : null],
      ["التصريح الأمني", lv ? h("span", { class: "lvl", style: { color: lv.color, borderColor: lv.color + "66" } }, icon("shield"), `${lv.name_ar} (المستوى ${me.clearance_rank})`) : `المستوى ${me.clearance_rank}`],
      ["آخر دخول", me.user.last_login_at ? `${dt(me.user.last_login_at)} (${rel(me.user.last_login_at)})` : null],
      ["التحقق بخطوتين", h("span", { class: ["badge", me.user.mfa_enabled ? "ok" : "warn"] }, me.user.mfa_enabled ? "مفعّل" : "غير مفعّل")],
    ]),
    h("div", { class: "tiny muted mt-12" }, "تعديل بياناتك الوظيفية أو أدوارك يتم عبر مسؤول النظام أو الموارد البشرية.")));

  const mfaBox = h("div");
  const sessBox = h("div");
  const drawMfa = () => replace(mfaBox, mfaCard(drawMfa));
  drawMfa();
  const loadSessions = () => section(sessBox, () => sessionsCard(loadSessions));
  loadSessions();

  return h("div", null,
    pageHead({ title: "حسابي", sub: "بياناتك وإعدادات الأمان وتفضيلات العرض" }),
    h("div", { class: "grid g-2" }, h("div", { class: "col gap-12" }, profile, prefsCard()), h("div", { class: "col gap-12" }, passwordCard(), mfaBox)),
    h("div", { class: "mt-16" }, sessBox));
}

function passwordCard() {
  const cur = input("current_password", { type: "password", dir: "ltr", autocomplete: "current-password" });
  const nw = input("new_password", { type: "password", dir: "ltr", autocomplete: "new-password" });
  const cf = input("confirm", { type: "password", dir: "ltr", autocomplete: "new-password" });
  const err = h("div", { class: "err-box hidden" });
  const rules = [["len", "12 حرفًا على الأقل", p => p.length >= 12], ["cls", "3 أنواع على الأقل من: حروف صغيرة، كبيرة، أرقام، رموز", p => [/[a-z]/, /[A-Z]/, /\d/, /[^A-Za-z0-9]/].filter(r => r.test(p)).length >= 3],
    ["usr", "لا تحتوي على اسم المستخدم", p => !!p && !p.toLowerCase().includes(session.me.user.username.toLowerCase())], ["eq", "التأكيد مطابق", p => !!p && p === cf.value]];
  const hints = h("ul", { class: "pw-rules" });
  const upd = () => replace(hints, rules.map(([, l, f]) => h("li", { class: f(nw.value) ? "ok" : "" }, icon(f(nw.value) ? "check" : "x"), l)));
  nw.addEventListener("input", upd); cf.addEventListener("input", upd); upd();
  const form = h("form", { class: "col" }, field("كلمة المرور الحالية", cur, { required: true }), field("كلمة المرور الجديدة", nw, { required: true }), field("تأكيد كلمة المرور الجديدة", cf, { required: true }), hints, err,
    h("div", { class: "row" }, h("button", { class: "btn primary", type: "submit" }, "تغيير كلمة المرور")),
    h("div", { class: "tiny muted" }, "بعد التغيير تُنهى جلساتك الأخرى تلقائيًا وتبقى هذه الجلسة فقط."));
  form.addEventListener("submit", async e => {
    e.preventDefault();
    err.classList.add("hidden");
    if (nw.value !== cf.value) { replace(err, "كلمة المرور الجديدة وتأكيدها غير متطابقين"); err.classList.remove("hidden"); return; }
    try {
      await api.post("/auth/change-password", { current_password: cur.value, new_password: nw.value });
      form.reset(); upd(); toast("تم تغيير كلمة المرور وإنهاء الجلسات الأخرى", "ok");
    } catch (ex) { replace(err, errMsg(ex)); err.classList.remove("hidden"); }
  });
  return card("تغيير كلمة المرور", form);
}

function mfaCard(redraw) {
  const enabled = session.me.user.mfa_enabled;
  const area = h("div");
  const start = async () => {
    if (enabled && !(await confirmDialog("سيُستبدل مفتاح المصادقة الحالي فور البدء، ولن تعمل الرموز من التطبيق القديم. أكمل التفعيل بالرمز الجديد قبل مغادرة الصفحة.", { title: "تسجيل جهاز مصادقة جديد", ok: "متابعة" }))) return;
    const en = await api.post("/auth/mfa/enroll");
    const code = input("code", { inputmode: "numeric", autocomplete: "one-time-code", maxlength: 8, dir: "ltr", class: "input otp" });
    const err = h("div", { class: "err-box hidden" });
    const form = h("form", { class: "col" },
      h("div", { class: "note info" }, "امسح الرمز بتطبيق المصادقة (مثل Google Authenticator أو Microsoft Authenticator)، أو أدخل المفتاح يدويًا، ثم اكتب الرمز المكون من 6 أرقام."),
      h("div", { class: "mfa-qr" }, trustedSvg(en.qr_svg)), h("div", { class: "mono small center" }, en.secret),
      field("رمز التحقق", code, { required: true }), err,
      h("div", { class: "row" }, h("button", { class: "btn primary", type: "submit" }, "تفعيل"), btn("إلغاء", () => { replace(area); startBtn.classList.remove("hidden"); }, { kind: "ghost" })));
    form.addEventListener("submit", async e => {
      e.preventDefault();
      try {
        await api.post("/auth/mfa/activate", { code: code.value.trim() });
        await loadMe(); toast("تم تفعيل التحقق بخطوتين", "ok"); redraw();
      } catch (ex) { replace(err, errMsg(ex)); err.classList.remove("hidden"); code.value = ""; code.focus(); }
    });
    replace(area, form);
    startBtn.classList.add("hidden");
    code.focus();
  };
  const startBtn = btn(enabled ? "تسجيل جهاز مصادقة جديد" : "تفعيل التحقق بخطوتين", start, { kind: enabled ? "" : "primary", ic: "qr" });
  return card("التحقق بخطوتين", h("div", { class: "col" },
    h("div", { class: "row" }, h("span", { class: ["badge", enabled ? "ok" : "warn"] }, icon(enabled ? "check" : "alert"), enabled ? "مفعّل لحسابك" : "غير مفعّل"),
      session.me.mfa_verified_at ? h("span", { class: "tiny muted" }, `آخر تحقق في هذه الجلسة: ${rel(session.me.mfa_verified_at)}`) : null),
    h("div", { class: "small muted" }, enabled ? "يُطلب رمز من تطبيق المصادقة عند كل دخول وقبل الإجراءات عالية الحساسية." : "يضيف رمزًا متغيرًا من هاتفك إلى كلمة المرور لحماية حسابك. قد يكون إلزاميًا لبعض الأدوار."),
    area, h("div", { class: "row" }, startBtn)));
}

async function sessionsCard(reload) {
  const rows = await api.get("/auth/sessions");
  const others = rows.filter(s => !s.current);
  const revoke = async s => { await api.post(`/auth/sessions/${s.id}/revoke`); };
  return card("جلساتي النشطة", table({ rows, emptyText: "لا توجد جلسات نشطة", columns: [
    { label: "الجهاز", render: s => h("div", null, h("div", { class: "small bold" }, browser(s.user_agent)), h("div", { class: "tiny faint ltr", title: s.user_agent || "" }, (s.user_agent || "").slice(0, 70))) },
    { label: "عنوان IP", render: s => h("span", { class: "mono" }, s.ip || "—") },
    { label: "بدأت", render: s => h("span", { class: "small" }, dt(s.created_at)) },
    { label: "آخر نشاط", render: s => h("span", { class: "small" }, rel(s.last_seen_at)) },
    { label: "", render: s => (s.current ? h("span", { class: "badge ok" }, "هذه الجلسة") : btn("إنهاء", async () => { await revoke(s); toast("تم إنهاء الجلسة", "ok"); reload(); }, { small: true, kind: "danger" })) },
  ] }), { flush: true, actions: [others.length ? btn("إنهاء كل الجلسات الأخرى", async () => {
    if (!(await confirmDialog(`إنهاء ${others.length} جلسة أخرى على أجهزة مختلفة؟`, { title: "إنهاء الجلسات", ok: "إنهاء", danger: true }))) return;
    for (const s of others) await revoke(s);
    toast("تم إنهاء الجلسات الأخرى", "ok"); reload();
  }, { small: true, kind: "danger", ic: "logout" }) : null] });
}

function prefsCard() {
  const seg = (items, cur, onPick) => {
    const el = h("div", { class: "segmented" });
    items.forEach(([v, l, ic]) => el.append(h("button", { type: "button", class: cur === v ? "on" : "", onclick: e => {
      el.querySelectorAll("button").forEach(b => b.classList.toggle("on", b === e.currentTarget)); onPick(v);
    } }, ic ? icon(ic) : null, l)));
    return el;
  };
  const theme = read("eims.theme") || "";
  const themeSeg = seg([["", "حسب النظام", "gear"], ["light", "فاتح", "sun"], ["dark", "داكن", "moon"]], theme, v => {
    if (v) document.documentElement.dataset.theme = v; else delete document.documentElement.dataset.theme;
    store("eims.theme", v || null);
  });
  const lang = read("eims.lang") || "ar";
  const langSeg = seg([["ar", "العربية"], ["en", "English"]], lang, v => { if (v === lang) return; store("eims.lang", v); location.reload(); });
  return card("تفضيلات العرض", h("div", { class: "col gap-12" },
    field("المظهر", themeSeg, { hint: "يُحفظ على هذا المتصفح فقط" }),
    field("لغة الواجهة", langSeg, { hint: "تُعاد تحميل الصفحة لتطبيق اللغة واتجاه الكتابة. المحتوى المؤسسي يبقى بالعربية." })));
}
