// Dispatch & Delivery center: issued letters awaiting dispatch, dispatch attempts, status updates, retries and proof of delivery.
import { api } from "../core/api.js";
import { setQuery } from "../core/router.js";
import { can } from "../core/session.js";
import { dt, date, L, toLocalInput } from "../core/fmt.js";
import {
  h, replace, icon, pageHead, card, table, pager, badge, priority, btn, field, input, select, textarea, dropzone, modal,
  confirmDialog, toast, tabs, section, dl, errorBox, errMsg,
} from "../core/ui.js";

const METHODS = ["internal_system", "email", "hand", "courier", "post", "other"];
const DSTATUS = { pending: "معلّق", prepared: "جاهز للإرسال", sent: "مُرسل", awaiting_confirmation: "بانتظار تأكيد الاستلام", delivered: "تم التسليم", failed: "فشل الإرسال", returned: "مرتجع", cancelled: "ملغى" };
const STATUS_TABS = [["", "الكل"], ["prepared", "جاهزة للإرسال"], ["sent", "مُرسلة"], ["awaiting_confirmation", "بانتظار التأكيد"], ["delivered", "تم التسليم"], ["failed", "فشل"], ["returned", "مرتجعة"], ["cancelled", "ملغاة"]];
const dBadge = s => badge(s, DSTATUS[s] || s);
const methodLabel = m => L.method[m] || m;
const val = el => el.value.trim() || null;

function segmented(options, value) {
  let cur = value;
  const el = h("div", { class: "segmented" }, options.map(([v, l]) => {
    const b = h("button", { type: "button", class: v === cur ? "on" : "" }, l);
    b.addEventListener("click", () => { cur = v; el.querySelectorAll("button").forEach(x => x.classList.toggle("on", x === b)); if (el.onchange) el.onchange(v); });
    return b;
  }));
  Object.defineProperty(el, "value", { get: () => cur });
  return el;
}

function errPanel(slot, e, title = "تعذر الحفظ") {
  replace(slot, h("div", { class: "err-box" }, h("div", { class: "row" }, icon("alert"), h("b", null, e && e.code === "email_not_configured" ? "الإرسال بالبريد الإلكتروني غير متاح" : title)),
    h("div", { class: "small mt-8" }, errMsg(e))));
}

export default async function dispatchCenter(_, query) {
  const head = pageHead({ title: "الإرسال والتسليم", sub: "إرسال الخطابات الصادرة رسميًا ومتابعة تسليمها وتوثيق إثبات الاستلام" });
  if (!can("letters.dispatch")) return h("div", null, head, errorBox({ status: 403, message: "هذا المركز متاح لمن يملك صلاحية إرسال الخطابات ومتابعة التسليم." }));

  const state = { status: STATUS_TABS.some(t => t[0] === (query.status || "")) ? query.status || "" : "", method: query.method || "", page: +query.page || 1 };
  const pendingBox = h("div"), recBox = h("div");
  const pendingCount = h("span", { class: "badge warn" }, "…");

  const loadPending = () => section(pendingBox, async () => {
    const rows = await api.get("/dispatches/pending-letters");
    pendingCount.textContent = String(rows.length);
    return table({ rows, emptyText: "لا توجد خطابات صادرة بانتظار الإرسال", columns: [
      { label: "رقم الصادر", render: l => h("a", { href: "#/letters/" + l.id, class: "mono" }, l.letter_number) },
      { label: "الموضوع", render: l => h("a", { href: "#/letters/" + l.id }, l.subject) },
      { label: "الجهة المرسل إليها", render: l => l.external_entity },
      { label: "طريقة الإرسال المقترحة", render: l => l.sending_method ? methodLabel(l.sending_method) : null },
      { label: "تاريخ الإصدار", render: l => l.issue_date ? h("span", { class: "small" }, date(l.issue_date)) : null },
      { label: "الأولوية", render: l => l.priority ? priority(l.priority) : null },
      { label: "", render: l => btn("تجهيز / إرسال", () => sendModal({ letter: l }, reloadAll), { small: true, kind: "primary", ic: "send" }) },
    ] });
  });

  const loadRecords = () => section(recBox, async () => {
    setQuery({ status: state.status, method: state.method, page: state.page > 1 ? state.page : "" });
    const r = await api.get("/dispatches", { status: state.status, method: state.method, page: state.page, size: 25 });
    const retried = new Set(r.items.map(d => d.previous_attempt_id).filter(Boolean));
    return h("div", null, table({
      rows: r.items, onRow: d => detailModal(d), emptyText: "لا توجد سجلات إرسال بهذه الحالة",
      rowClass: d => (["failed", "returned"].includes(d.status) ? "overdue" : ""),
      columns: [
        { label: "الخطاب", render: d => h("div", null, h("a", { href: "#/letters/" + d.letter.id, class: "mono" }, d.letter.letter_number || "—"), h("div", { class: "tiny muted" }, d.letter.subject)) },
        { label: "المحاولة", render: d => h("span", { class: "small" }, `#${d.attempt_no}`, d.previous_attempt_id ? h("span", { class: "tiny muted" }, " (إعادة)") : null) },
        { label: "الطريقة", render: d => h("span", { class: "small" }, methodLabel(d.method)) },
        { label: "المستلم", render: d => h("div", { class: "small" }, d.recipient_org || d.recipient_name || "—",
          d.recipient_org && d.recipient_name ? h("div", { class: "tiny muted" }, d.recipient_name) : null,
          d.recipient_email ? h("div", { class: "tiny muted ltr" }, d.recipient_email) : null) },
        { label: "رقم التتبع", render: d => d.tracking_no ? h("span", { class: "mono" }, d.tracking_no) : null },
        { label: "الحالة", render: d => dBadge(d.status) },
        { label: "الإرسال", render: d => d.sent_at ? h("div", { class: "small" }, dt(d.sent_at), d.sent_by_name ? h("div", { class: "tiny muted" }, d.sent_by_name) : null) : null },
        { label: "سبب الفشل", render: d => d.failure_reason ? h("span", { class: "small pri-urgent" }, d.failure_reason) : null },
        { label: "الإجراءات", render: d => rowActions(d, reloadAll, retried.has(d.id)) },
      ],
    }), pager(r, p => { state.page = p; loadRecords(); }));
  });

  const reloadAll = () => { loadPending(); loadRecords(); };
  const statusTabs = tabs(STATUS_TABS.map(([k, l]) => ({ key: k, label: l })), state.status, k => { state.status = k; state.page = 1; loadRecords(); });
  const methodSel = select("method", [["", "كل طرق الإرسال"], ...METHODS.map(k => [k, methodLabel(k)])], state.method, { onchange: e => { state.method = e.target.value; state.page = 1; loadRecords(); } });
  reloadAll();

  return h("div", null, head,
    card(h("div", { class: "row grow" }, h("h3", null, "خطابات صادرة بانتظار الإرسال"), pendingCount), pendingBox, { flush: true }),
    card("سجلات الإرسال والتسليم", h("div", null,
      h("div", { class: "card-b" }, statusTabs, h("div", { class: "filters" }, methodSel,
        h("div", { class: "tiny muted grow" }, "إعادة المحاولة تُنشئ محاولة إرسال جديدة مرتبطة بالسابقة دون إعادة إنشاء الطلب أو الخطاب، ويُحتفظ بسجل كل المحاولات."))),
      recBox), { flush: true }));
}

function rowActions(d, reload, hasNewerAttempt) {
  const s = d.status;
  const b = [];
  if (["pending", "prepared"].includes(s)) b.push(btn("تسجيل الإرسال", () => markSentModal(d, reload), { small: true, kind: "primary", ic: "send" }));
  if (["prepared", "sent"].includes(s)) b.push(btn("بانتظار التأكيد", async () => {
    await api.patch(`/dispatches/${d.id}`, { status: "awaiting_confirmation" }); toast("تم تحديث الحالة", "ok"); reload();
  }, { small: true }));
  if (["prepared", "sent", "awaiting_confirmation"].includes(s)) b.push(btn("تأكيد التسليم", () => deliveryModal(d, reload), { small: true, kind: "ok", ic: "check" }));
  if (["sent", "awaiting_confirmation"].includes(s)) b.push(btn("فشل / مرتجع", () => failModal(d, reload), { small: true, kind: "danger" }));
  if (["failed", "returned"].includes(s) && !hasNewerAttempt) b.push(btn("إعادة المحاولة", () => sendModal({ retryOf: d }, reload), { small: true, ic: "refresh" }));
  if (["pending", "prepared"].includes(s)) b.push(btn("إلغاء", async () => {
    const ok = await confirmDialog("سيُلغى سجل الإرسال هذا مع الاحتفاظ به في السجل.", { title: "إلغاء الإرسال", ok: "إلغاء السجل", danger: true });
    if (!ok) return;
    await api.patch(`/dispatches/${d.id}`, { status: "cancelled" }); toast("تم الإلغاء", "ok"); reload();
  }, { small: true, kind: "ghost" }));
  return b.length ? h("div", { class: "row wrap gap-4" }, b) : null;
}

// New dispatch for an issued letter, or a retry (attempt + 1) of a failed / returned attempt.
function sendModal({ letter, retryOf }, done) {
  const src = retryOf || {};
  const m0 = retryOf ? retryOf.method : METHODS.includes(letter.sending_method) ? letter.sending_method : "hand";
  const method = select("method", METHODS.map(k => [k, methodLabel(k)]), m0);
  const rtype = select("recipient_type", [["external", "جهة خارجية"], ["internal", "جهة داخلية"]], src.recipient_type || "external");
  const org = input("recipient_org", { value: src.recipient_org || (letter && letter.external_entity) || "" });
  const name = input("recipient_name", { value: src.recipient_name || "" });
  const email = input("recipient_email", { type: "email", dir: "ltr", value: src.recipient_email || "" });
  const addr = textarea("recipient_address", { rows: 2, value: src.recipient_address || "" });
  const courier = input("courier_name");
  const tracking = input("tracking_no", { dir: "ltr" });
  const notes = textarea("notes", { rows: 2 });
  const status = segmented([["prepared", "تجهيز فقط"], ["sent", "تم الإرسال الآن"]], "prepared");
  const emailF = field("البريد الإلكتروني للمستلم", email, { required: true });
  const addrF = field("العنوان", addr, { span2: true });
  const courierF = field("اسم المندوب / شركة الشحن", courier);
  const statusF = field("حالة السجل", status, { span2: true, hint: "«تجهيز فقط» يسجل الإرسال كجاهز ثم تحدّث حالته عند الإرسال الفعلي." });
  const emailNote = h("div", { class: "note warn span-2" });
  const err = h("div", { class: "span-2" });
  const sync = () => {
    const v = method.value;
    emailF.classList.toggle("hidden", v !== "email");
    addrF.classList.toggle("hidden", !["post", "courier", "hand"].includes(v));
    courierF.classList.toggle("hidden", v !== "courier");
    emailNote.classList.toggle("hidden", v !== "email");
    statusF.classList.toggle("hidden", v === "email");
    replace(emailNote, retryOf
      ? "إعادة المحاولة بالبريد الإلكتروني تُسجَّل كمحاولة جاهزة للإرسال؛ حدّث حالتها بعد التحقق من الإرسال الفعلي."
      : "يتم الإرسال بالبريد الإلكتروني عبر مزود البريد المُعد في المنظومة، ويُسجَّل بحالة «بانتظار تأكيد الاستلام». إن لم يكن المزود مُعدًا يرفض النظام العملية ولا يُسجَّل أي إرسال.");
  };
  method.addEventListener("change", sync);
  sync();
  const body = h("div", { class: "form-grid" },
    retryOf ? h("div", { class: "note info span-2" }, `ستُنشأ المحاولة رقم ${retryOf.attempt_no + 1} مرتبطة بالمحاولة #${retryOf.attempt_no}. لا يُعاد إنشاء الطلب أو الخطاب، ويبقى سجل المحاولة السابقة وسبب فشلها محفوظًا.`)
      : h("div", { class: "note span-2" }, h("span", { class: "mono" }, letter.letter_number), " — ", letter.subject),
    field("طريقة الإرسال", method, { required: true }), field("نوع المستلم", rtype),
    field("الجهة المستلمة", org), field("اسم المستلم", name),
    emailF, emailNote, addrF, courierF, field("رقم التتبع / المرجع", tracking),
    field("ملاحظات", notes, { span2: true }), statusF, err);
  const m = modal({ title: retryOf ? "إعادة محاولة الإرسال" : "تجهيز / إرسال الخطاب", body, footer: [btn("إلغاء", () => m.close()), btn(retryOf ? "إنشاء المحاولة" : "حفظ", async () => {
    replace(err);
    const isEmail = method.value === "email";
    if (isEmail && !val(email)) { email.classList.add("invalid"); email.focus(); toast("حدد البريد الإلكتروني للمستلم", "bad"); return; }
    const payload = { method: method.value, recipient_type: rtype.value, recipient_org: val(org), recipient_name: val(name),
      recipient_email: isEmail ? val(email) : null, recipient_address: val(addr), courier_name: method.value === "courier" ? val(courier) : null,
      tracking_no: val(tracking), notes: val(notes), status: isEmail ? "prepared" : status.value };
    try {
      if (retryOf) await api.post(`/dispatches/${retryOf.id}/retry`, payload);
      else await api.post(`/letters/${letter.id}/dispatches`, payload);
    } catch (e) { errPanel(err, e); return; }
    m.close();
    toast(retryOf ? "تم إنشاء محاولة إرسال جديدة" : "تم تسجيل الإرسال", "ok");
    done();
  }, { kind: "primary" })] });
}

function markSentModal(d, done) {
  const tracking = input("tracking_no", { dir: "ltr", value: d.tracking_no || "" });
  const notes = textarea("notes", { rows: 2 });
  const err = h("div");
  const m = modal({ title: "تسجيل الإرسال", size: "narrow", body: h("div", { class: "col" },
    h("div", { class: "small muted" }, `${methodLabel(d.method)} — ${d.recipient_org || d.recipient_name || ""}`),
    field("رقم التتبع / المرجع", tracking), field("ملاحظات", notes), err),
  footer: [btn("إلغاء", () => m.close()), btn("تسجيل الإرسال", async () => {
    try { await api.patch(`/dispatches/${d.id}`, { status: "sent", tracking_no: val(tracking), notes: val(notes) }); }
    catch (e) { errPanel(err, e); return; }
    m.close(); toast("تم تسجيل الإرسال", "ok"); done();
  }, { kind: "primary" })] });
}

function failModal(d, done) {
  const kind = segmented([["failed", "فشل الإرسال"], ["returned", "مرتجع من الجهة"]], "failed");
  const reason = textarea("failure_reason", { rows: 3 });
  const err = h("div");
  const m = modal({ title: "تسجيل فشل / إرجاع", size: "narrow", body: h("div", { class: "col" },
    field("الحالة", kind), field("السبب", reason, { required: true }),
    h("div", { class: "tiny muted" }, "يُبلَّغ معد الخطاب والمسؤول عنه، ويمكن بعدها إنشاء محاولة إرسال جديدة."), err),
  footer: [btn("إلغاء", () => m.close()), btn("تسجيل", async () => {
    if (reason.value.trim().length < 3) { reason.classList.add("invalid"); reason.focus(); return; }
    try { await api.patch(`/dispatches/${d.id}`, { status: kind.value, failure_reason: reason.value.trim() }); }
    catch (e) { errPanel(err, e); return; }
    m.close(); toast("تم تسجيل الحالة", "ok"); done();
  }, { kind: "danger solid" })] });
}

function deliveryModal(d, done) {
  const nm = input("received_by_name");
  const at = input("received_at", { type: "datetime-local", value: toLocalInput(new Date().toISOString()) });
  const ref = input("recipient_reference_no", { dir: "ltr" });
  const branch = input("recipient_branch");
  const notes = textarea("notes", { rows: 2 });
  const dz = dropzone({ label: "اسحب صورة إيصال الاستلام هنا أو اضغط للاختيار", accept: ".pdf,.png,.jpg,.jpeg,.tif,.tiff,.webp" });
  const err = h("div", { class: "span-2" });
  const m = modal({ title: "تأكيد التسليم وإثبات الاستلام", body: h("div", { class: "form-grid" },
    h("div", { class: "note span-2" }, h("span", { class: "mono" }, d.letter.letter_number || ""), " — ", d.letter.subject),
    field("اسم المستلم", nm), field("تاريخ ووقت الاستلام", at),
    field("رقم الوارد لدى الجهة المستلمة", ref, { hint: "رقم القيد الذي سجلت به الجهة المستلمة الخطاب لديها" }), field("مقر الجهة", branch),
    field("ملاحظات", notes, { span2: true }),
    field("إيصال الاستلام (صورة ضوئية)", dz, { span2: true }),
    h("div", { class: "tiny muted span-2" }, "يُحفظ الإيصال في الأرشيف كمستند إثبات مرتبط بالخطاب والطلب. عند تأكيد التسليم تكتمل مرحلة الإرسال في مسار الطلب تلقائيًا."),
    err),
  footer: [btn("إلغاء", () => m.close()), btn("تأكيد التسليم", async () => {
    replace(err);
    if (!val(nm) && !val(ref) && !dz.files.length) { errPanel(err, { message: "أدخل اسم المستلم أو رقم الوارد لدى الجهة المستلمة، أو أرفق إيصال الاستلام." }, "بيانات الاستلام ناقصة"); return; }
    try {
      await api.upload(`/dispatches/${d.id}/delivery`, {
        received_by_name: val(nm), received_at: at.value ? new Date(at.value).toISOString() : null, recipient_reference_no: val(ref),
        recipient_branch: val(branch), notes: val(notes),
      }, { evidence: dz.files[0] });
    } catch (e) { errPanel(err, e); return; }
    m.close(); toast("تم تأكيد التسليم", "ok"); done();
  }, { kind: "ok" })] });
}

function detailModal(d) {
  const m = modal({ title: `سجل الإرسال — المحاولة #${d.attempt_no}`, body: h("div", { class: "col" },
    dl([
      ["الخطاب", h("a", { href: "#/letters/" + d.letter.id, onclick: () => m.close() }, h("span", { class: "mono" }, d.letter.letter_number || "—"), " — ", d.letter.subject)],
      ["الحالة", dBadge(d.status)], ["طريقة الإرسال", methodLabel(d.method)],
      ["نوع المستلم", d.recipient_type === "internal" ? "جهة داخلية" : "جهة خارجية"],
      ["الجهة المستلمة", d.recipient_org], ["اسم المستلم", d.recipient_name],
      ["البريد الإلكتروني", d.recipient_email ? h("span", { class: "ltr" }, d.recipient_email) : null], ["العنوان", d.recipient_address],
      ["المندوب / شركة الشحن", d.courier_name], ["رقم التتبع", d.tracking_no ? h("span", { class: "mono" }, d.tracking_no) : null],
      ["وقت الإرسال", d.sent_at ? dt(d.sent_at) : null], ["أرسل بواسطة", d.sent_by_name],
      ["سبب الفشل / الإرجاع", d.failure_reason], ["ملاحظات", d.notes],
      ["تاريخ الإنشاء", dt(d.created_at)], ["آخر تحديث", dt(d.updated_at)],
    ]),
    d.previous_attempt_id ? h("div", { class: "note small" }, "هذه محاولة إعادة إرسال لمحاولة سابقة فشلت أو أُرجعت.") : null,
    d.status === "delivered" ? h("div", { class: "note small" }, "تفاصيل إثبات الاستلام تظهر في صفحة الخطاب ومساحة عمل الطلب.") : null),
  footer: [btn("إغلاق", () => m.close())] });
}

export { sendModal, markSentModal, deliveryModal, failModal, methodLabel, dBadge };
