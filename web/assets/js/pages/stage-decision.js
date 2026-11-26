// Shared workflow-stage decision panel (used by the task page, the Review Box and the Executive Approval Center).
// The server enforces every rule (assignee, permission, authority matrix); this only collects the decision.
import { api } from "../core/api.js";
import { can } from "../core/session.js";
import { L } from "../core/fmt.js";
import { h, replace, icon, btn, field, select, textarea, modal, confirmDialog, toast, loading, errorBox } from "../core/ui.js";
import { dt } from "../core/fmt.js";

const TONE = { completed: "primary", reviewed: "primary", approved: "ok", returned: "", rejected: "danger", forwarded: "", clarification_requested: "" };
const NEEDS_REASON = ["returned", "rejected", "clarification_requested", "forwarded"];

export const STAGE_HINTS = {
  issuance: "أصدر الخطاب رسميًا من صفحة الخطاب لمنحه رقم الصادر — تكتمل المرحلة تلقائيًا.",
  dispatch: "سجّل الإرسال وإثبات الاستلام من مركز الإرسال والتسليم — تكتمل المرحلة عند تأكيد التسليم.",
  archive: "أرشف المستند الرئيسي من صفحة المستند بعد استكمال بياناته — تكتمل المرحلة تلقائيًا.",
};

export function pickOne(title, options, label = "") {
  return new Promise(resolve => {
    const s = select("x", options, options[0] && options[0][0]);
    let done = false;
    const m = modal({
      title, size: "narrow", body: field(label, s),
      footer: [btn("إلغاء", () => m.close()), btn("اختيار", () => { done = true; m.close(); resolve(s.value); }, { kind: "primary" })],
      onClose: () => { if (!done) resolve(null); },
    });
  });
}

// Clear explanation when the server refuses an approval for lack of a formal authority (403 authority_required).
export function authorityNote(e) {
  const code = e && e.details && e.details.action_code;
  return h("div", { class: "err-box" },
    h("div", { class: "row" }, icon("scale"), h("b", null, "يتطلب سلطة اعتماد رسمية سارية")),
    h("div", { class: "small mt-8" }, e.message),
    code ? h("div", { class: "small mt-8" }, "رمز السلطة المطلوب: ", h("span", { class: "mono" }, code)) : null,
    h("div", { class: "small mt-8" }, "لا يُسجَّل الاعتماد أو الرفض الرسمي إلا لمن لديه سلطة سارية في مصفوفة السلطات تغطي إدارة الطلب ودرجة سريته. تواصل مع مسؤول مصفوفة السلطات لإسناد السلطة أو تفويضها رسميًا."),
    can("authority.view") ? h("div", { class: "mt-8" }, h("a", { href: "#/authority", class: "small" }, "فتح مصفوفة السلطات")) : null);
}

// decisions: allowed decision codes for the stage; formal: executive/official approval (asks for confirmation).
export function decisionPanel({ stageId, kind, decisions, formal = false, onDone, requestId }) {
  const need = decisions.filter(d => NEEDS_REASON.includes(d)).map(d => L.decision[d] || d);
  const comment = textarea("comment", { rows: 2, placeholder: "ملاحظات / سبب القرار" + (need.length ? ` (مطلوب عند: ${need.join("، ")})` : "") });
  const msg = h("div");
  const act = async d => {
    replace(msg);
    comment.classList.remove("invalid");
    if (NEEDS_REASON.includes(d) && comment.value.trim().length < 3) {
      comment.classList.add("invalid"); comment.focus(); toast("اكتب السبب / الملاحظة", "bad"); return;
    }
    let forward_to;
    if (d === "forwarded") {
      const cands = await api.get(`/workflow/stages/${stageId}/forward-candidates`);
      if (!cands.length) { toast("لا يوجد مراجعون مخولون آخرون في نطاق الطلب", "bad"); return; }
      forward_to = await pickOne("تحويل إلى مراجع آخر", cands.map(c => [c.id, c.name]), "المراجع");
      if (!forward_to) return;
    }
    if (formal && (d === "approved" || d === "rejected")) {
      const ok = await confirmDialog(d === "approved"
        ? "سيُسجَّل اعتماد رسمي باسمك استنادًا إلى سلطتك السارية في مصفوفة السلطات، ولا يمكن التراجع عنه."
        : "سيُرفض الطلب رسميًا ويُنهى مسار العمل الخاص به.", { title: d === "approved" ? "تأكيد الاعتماد الرسمي" : "تأكيد الرفض", ok: d === "approved" ? "اعتماد" : "رفض", danger: d === "rejected" });
      if (!ok) return;
    }
    try {
      await api.post(`/workflow/stages/${stageId}/act`, { decision: d, comment: comment.value.trim() || null, forward_to });
    } catch (e) {
      if (e && e.code === "authority_required") { replace(msg, authorityNote(e)); toast(e.message, "bad"); return; }
      throw e;
    }
    toast("تم تسجيل القرار", "ok");
    window.dispatchEvent(new Event("eims:refresh-badges"));
    if (onDone) onDone(d);
  };
  if (requestId && WORK_STAGES.includes(kind)) return stageSteps({ kind, requestId, onDone, finish: () => act("completed") });
  return h("div", { class: "col" },
    kind && STAGE_HINTS[kind] ? h("div", { class: "note info" }, STAGE_HINTS[kind]) : null,
    comment,
    h("div", { class: "row wrap" }, decisions.map(d => btn(L.decision[d] || d, () => act(d), { kind: TONE[d] || "", small: true }))),
    msg);
}

// ---- stages that finish by doing the work itself (dispatch, archiving)
// They show that work as numbered steps with its own buttons and current state. The stage closes by itself when the
// last step is done; «إنجاز المرحلة» only appears if the work was already done before the stage became active.
export const WORK_STAGES = ["dispatch", "archive"];

export function stageSteps({ kind, requestId, onDone, finish }) {
  const box = h("div", { class: "stage-steps" }, loading());
  const done = () => { window.dispatchEvent(new Event("eims:refresh-badges")); if (onDone) onDone("completed"); };
  const draw = async () => {
    try { replace(box, await (kind === "dispatch" ? dispatchSteps(requestId, draw, done, finish) : archiveSteps(requestId, done, finish))); }
    catch (e) { replace(box, errorBox(e)); }
  };
  draw();
  return box;
}

const step = (n, title, state, ...body) => h("div", { class: ["st-step", state] },
  h("span", { class: "st-n" }, state === "done" ? icon("check") : String(n)),
  h("div", { class: "grow" }, h("div", { class: "st-t" }, title), ...body));
const stepBtns = (...b) => h("div", { class: "row wrap gap-6 mt-8" }, b.filter(Boolean));
const finishRow = (finish, text) => finish ? h("div", { class: "row wrap mt-8" }, h("span", { class: "small muted grow" }, text),
  btn("إنجاز المرحلة", finish, { kind: "primary", small: true, ic: "check" })) : null;

async function requestLetter(requestId) {
  const r = await api.get(`/requests/${requestId}`);
  const l = (r.letters || []).find(x => x.direction === "outgoing") || (r.letters || [])[0];
  return { r, letter: l ? await api.get(`/letters/${l.id}`) : null };
}

async function dispatchSteps(requestId, redraw, done, finish) {
  const D = await import("./dispatch.js");
  const { letter: lt } = await requestLetter(requestId);
  if (!lt) return h("div", { class: "note warn" }, "لا يوجد خطاب مرتبط بهذا الطلب.");
  const ref = { id: lt.id, letter_number: lt.letter_number, subject: lt.subject };
  const ds = [...(lt.dispatches || [])].sort((a, b) => a.attempt_no - b.attempt_no);
  const latest = ds[ds.length - 1];
  const delivered = ds.find(d => d.status === "delivered");
  const sent = ds.find(d => ["sent", "awaiting_confirmation", "delivered"].includes(d.status));
  const open = ds.find(d => ["pending", "prepared", "sent", "awaiting_confirmation"].includes(d.status));
  const failed = latest && ["failed", "returned"].includes(latest.status) ? latest : null;
  const may = lt.can && lt.can.dispatch;
  const withRef = d => ({ ...d, letter: ref });

  let s1;
  if (sent) {
    s1 = step(1, "تسجيل الإرسال", "done", h("div", { class: "small muted" },
      `${D.methodLabel(sent.method)}${sent.recipient_org ? " — " + sent.recipient_org : ""}${sent.sent_at ? " — " + dt(sent.sent_at) : ""}${sent.sent_by_name ? " — " + sent.sent_by_name : ""}`));
  } else if (open) {
    s1 = step(1, "تسجيل الإرسال", "now", h("div", { class: "small muted" }, `مُجهّز (${D.methodLabel(open.method)}) ولم يُسجَّل خروجه بعد.`),
      may ? stepBtns(btn("تسجيل الإرسال", () => D.markSentModal(withRef(open), redraw), { kind: "primary", small: true, ic: "send" })) : null);
  } else if (failed) {
    s1 = step(1, "تسجيل الإرسال", "now", h("div", { class: "small pri-urgent" }, `${failed.status === "returned" ? "مرتجع" : "تعذّر الإرسال"} — ${failed.failure_reason || ""}`),
      may ? stepBtns(btn("إعادة المحاولة", () => D.sendModal({ retryOf: withRef(failed) }, redraw), { kind: "primary", small: true, ic: "refresh" })) : null);
  } else {
    s1 = step(1, "تسجيل الإرسال", "now", h("div", { class: "small muted" }, "سجّل كيف خرج الخطاب: باليد، مندوب، بريد… ولمن."),
      may ? stepBtns(btn("تسجيل الإرسال", () => D.sendModal({ letter: { ...ref, external_entity: lt.external_entity, sending_method: lt.sending_method } }, redraw),
        { kind: "primary", small: true, ic: "send" })) : null);
  }
  let s2;
  if (delivered) {
    const dv = delivered.delivery || {};
    s2 = step(2, "تأكيد التسليم وإثبات الاستلام", "done", h("div", { class: "small muted" },
      [dv.received_by_name && "استلمه: " + dv.received_by_name, dv.recipient_reference_no && "رقم الوارد لدى الجهة: " + dv.recipient_reference_no,
        dv.evidence_document_id && "إيصال الاستلام مرفق"].filter(Boolean).join(" — ") || "تم التسليم"));
  } else if (open && open.status !== "pending") {
    s2 = step(2, "تأكيد التسليم وإثبات الاستلام", sent ? "now" : "",
      h("div", { class: "small muted" }, "اسم المستلم، أو رقم الوارد لدى الجهة، أو صورة إيصال الاستلام — واحد منها على الأقل."),
      may ? stepBtns(btn("تأكيد التسليم", () => D.deliveryModal(withRef(open), done), { kind: "ok", small: true, ic: "check" }),
        sent ? btn("فشل / مرتجع", () => D.failModal(withRef(open), redraw), { small: true, kind: "danger" }) : null) : null);
  } else {
    s2 = step(2, "تأكيد التسليم وإثبات الاستلام", "", h("div", { class: "small faint" }, "يُتاح بعد تسجيل الإرسال."));
  }
  return h("div", { class: "col" },
    h("div", { class: "small" }, "خطوات هذه المرحلة — ", h("a", { href: "#/letters/" + lt.id, class: "mono" }, lt.letter_number || lt.subject)),
    s1, s2,
    may ? null : h("div", { class: "note warn small" }, "تنفيذ هذه الخطوات لمن يملك صلاحية الإرسال ومتابعة التسليم."),
    delivered && finish ? finishRow(finish, "اكتمل الإرسال والتسليم؛ أنهِ المرحلة لتنتقل إلى الأرشفة.")
      : h("div", { class: "note info small" }, icon("info"), " عند تأكيد التسليم تكتمل هذه المرحلة تلقائيًا وينتقل الطلب إلى «الأرشفة»."));
}

async function archiveSteps(requestId, done, finish) {
  const { r, letter } = await requestLetter(requestId);
  const docId = (letter && letter.document_id) || ((r.documents || []).find(x => x.link_role === "main") || {}).id;
  if (!docId) return h("div", { class: "note warn" }, "لا يوجد مستند رئيسي مرتبط بهذا الطلب.");
  const d = await api.get(`/documents/${docId}`);
  const missing = (d.completeness || []).filter(c => !c.ok);
  const may = d.permissions && d.permissions.archive;
  const docLink = h("a", { href: "#/documents/" + d.id, class: "mono" }, d.doc_code);
  let s1;
  if (d.archive) {
    s1 = step(1, "أرشفة المستند الرئيسي", "done", h("div", { class: "small muted" }, `رقم الأرشيف ${d.archive.archive_number || ""}${d.archive.physical_location ? " — " + d.archive.physical_location : ""}`));
  } else {
    const D = await import("./documents.js");
    s1 = step(1, "أرشفة المستند الرئيسي", "now",
      missing.length ? h("div", { class: "small pri-urgent" }, "ينقص قبل الأرشفة: ", missing.map(c => c.label).join("، "))
        : h("div", { class: "small muted" }, "يُمنح رقم أرشيف وتُحسب مدة الاحتفاظ، ويمكن تسجيل مكان النسخة الورقية."),
      may ? stepBtns(btn("أرشفة الآن", () => D.archiveDialog(d, done), { kind: "primary", small: true, ic: "archive" }),
        h("a", { href: "#/documents/" + d.id, class: "btn small ghost" }, "فتح المستند")) : null);
  }
  return h("div", { class: "col" },
    h("div", { class: "small" }, "خطوات هذه المرحلة — ", docLink),
    s1,
    may ? null : h("div", { class: "note warn small" }, "الأرشفة لمن يملك صلاحية الأرشفة على هذا المستند."),
    d.archive && finish ? finishRow(finish, "المستند مؤرشف؛ أنهِ المرحلة لإغلاق المسار.")
      : h("div", { class: "note info small" }, icon("info"), " عند الأرشفة تكتمل هذه المرحلة تلقائيًا."));
}
