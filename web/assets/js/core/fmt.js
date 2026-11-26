// Formatting + label dictionaries (Arabic first, English fallback).
import { lang } from "./i18n.js";

const TZ = "Africa/Cairo";
// The server stores and returns UTC; values without an explicit offset are treated as UTC.
const asDate = v => {
  if (!v) return null;
  const s = String(v);
  if (s.length <= 10) return new Date(s + "T00:00:00Z");
  return new Date(/[zZ]|[+-]\d\d:?\d\d$/.test(s) ? s : s + "Z");
};

export function dt(v, withTime = true) {
  const d = asDate(v); if (!d || isNaN(d)) return "—";
  const o = { timeZone: TZ, year: "numeric", month: "short", day: "numeric" };
  if (withTime) Object.assign(o, { hour: "2-digit", minute: "2-digit" });
  return new Intl.DateTimeFormat(lang() === "ar" ? "ar-EG-u-nu-latn" : "en-GB", o).format(d);
}
export const date = v => dt(v, false);
export function rel(v) {
  const d = asDate(v); if (!d) return "—";
  const s = (Date.now() - d.getTime()) / 1000;
  const rtf = new Intl.RelativeTimeFormat(lang() === "ar" ? "ar-EG-u-nu-latn" : "en", { numeric: "auto" });
  const abs = Math.abs(s);
  if (abs < 60) return rtf.format(-Math.round(s), "second");
  if (abs < 3600) return rtf.format(-Math.round(s / 60), "minute");
  if (abs < 86400) return rtf.format(-Math.round(s / 3600), "hour");
  if (abs < 86400 * 30) return rtf.format(-Math.round(s / 86400), "day");
  return date(v);
}
export const num = n => (n === null || n === undefined ? "—" : new Intl.NumberFormat("en-US").format(n));
export function bytes(n) { if (!n) return "0"; const u = ["B", "KB", "MB", "GB"]; let i = 0; while (n >= 1024 && i < 3) { n /= 1024; i++; } return `${n.toFixed(i ? 1 : 0)} ${u[i]}`; }
export function toLocalInput(v) { const d = asDate(v); if (!d) return ""; const off = d.getTimezoneOffset(); return new Date(d - off * 60000).toISOString().slice(0, 16); }

export const L = {
  status: {
    draft: ["مسودة", ""], submitted: ["مقدم", "info"], in_progress: ["قيد التنفيذ", "info"], pending_closure: ["بانتظار الإغلاق", "violet"],
    closed: ["مغلق", "ok"], rejected: ["مرفوض", "bad"], cancelled: ["ملغى", ""],
    pending: ["معلق", "warn"], assigned: ["مسندة", "info"], under_review: ["قيد المراجعة", "violet"], blocked: ["متوقفة", "bad"],
    returned: ["معادة للتعديل", "accent"], completed: ["مكتملة", "ok"], overdue: ["متأخرة", "bad"],
    registered: ["مسجل", "info"], routed: ["محوّل للمختص", "info"], approved: ["معتمد", "ok"], issued: ["صادر رسميًا", "brand"],
    dispatched: ["مُرسل", "violet"], delivered: ["تم التسليم", "ok"], archived: ["مؤرشف", "brand"], official: ["رسمي", "brand"],
    disposed: ["متلف", "bad"], active: ["نشط", "ok"], inactive: ["غير نشط", ""], suspended: ["موقوف", "bad"],
    info_requested: ["مطلوب معلومات", "accent"], expired: ["منتهي", ""], revoked: ["مسحوب", "bad"],
    prepared: ["جاهز للإرسال", "info"], sent: ["مُرسل", "violet"], awaiting_confirmation: ["بانتظار التأكيد", "warn"], failed: ["فشل", "bad"],
    skipped: ["تم تخطيها", ""], not_started: ["لم تبدأ", ""], running: ["جارٍ", "info"], pending_approval: ["بانتظار الاعتماد", "warn"],
    retired: ["متقاعد", ""], not_archived: ["غير مؤرشف", ""], open: ["مفتوح", "warn"], resolved: ["تمت المعالجة", "ok"],
    success: ["ناجح", "ok"], denied: ["مرفوض", "bad"], failure: ["فشل", "bad"], read: ["مقروءة", ""], actioned: ["تم الإجراء", "ok"],
  },
  priority: { low: "منخفضة", normal: "عادية", high: "مرتفعة", urgent: "عاجلة" },
  direction: { incoming: "وارد", outgoing: "صادر", internal: "داخلي" },
  kind: { task: "مهمة تنفيذية", review: "مراجعة", approval: "اعتماد", executive_approval: "اعتماد تنفيذي", issuance: "إصدار رسمي", dispatch: "إرسال وتسليم", archive: "أرشفة" },
  decision: { completed: "إنجاز المرحلة", reviewed: "اعتماد للمرحلة التالية", approved: "اعتماد", returned: "إرجاع للتعديل", rejected: "رفض", forwarded: "تحويل لمراجع آخر", clarification_requested: "طلب إيضاح" },
  method: { hand: "باليد", courier: "مندوب / بريد سريع", email: "بريد إلكتروني", post: "بريد", fax: "فاكس", portal: "بوابة إلكترونية", internal_system: "داخل المنظومة", other: "أخرى" },
  actions: { view_metadata: "عرض البيانات التعريفية", view_original: "عرض المستند الأصلي", download: "تنزيل", print: "طباعة", edit_metadata: "تعديل البيانات", upload_version: "رفع إصدار", share: "مشاركة", forward: "تحويل", approve: "اعتماد", issue: "إصدار", archive: "أرشفة", delete: "إتلاف", manage_access: "إدارة الوصول" },
  source: { incoming: "وارد", outgoing: "صادر", internal: "داخلي", hr: "موارد بشرية", general: "عام" },
};

export function statusLabel(s) { return (L.status[s] || [s, ""])[0]; }
export function statusTone(s) { return (L.status[s] || [s, ""])[1]; }
