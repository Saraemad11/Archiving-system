// Access Request Management: my requests, review queue, decisions (approve / reject / request info), bulk review.
import { api } from "../core/api.js";
import { setQuery } from "../core/router.js";
import { can, uid } from "../core/session.js";
import { dt, rel, L } from "../core/fmt.js";
import {
  h, replace, icon, pageHead, table, pager, badge, levelBadge, btn, field, input, select, textarea, checkbox, modal,
  confirmDialog, toast, tabs, section, dl, errMsg,
} from "../core/ui.js";

const REQUESTABLE = ["view_metadata", "view_original", "download", "print"];
const STATUS_OPTS = [["", "كل الحالات"], ["pending", "قيد المراجعة"], ["info_requested", "مطلوب معلومات"], ["approved", "معتمد"], ["rejected", "مرفوض"],
  ["expired", "منتهي"], ["revoked", "مسحوب"], ["cancelled", "ملغى"]];
const ST_LABEL = { pending: "قيد المراجعة", info_requested: "مطلوب معلومات", approved: "معتمد", rejected: "مرفوض", expired: "منتهي", revoked: "مسحوب", cancelled: "ملغى" };
const DURATIONS = [[24, "24 ساعة"], [48, "48 ساعة"], [72, "72 ساعة (3 أيام)"], [168, "7 أيام"], [336, "14 يومًا"], [720, "30 يومًا"]];
const OPEN = ["pending", "info_requested"];

const stBadge = s => badge(s, ST_LABEL[s] || s);
function durationText(hrs) {
  if (hrs === null || hrs === undefined) return "دائم";
  if (hrs % 24 === 0 && hrs >= 48) {
    const d = hrs / 24;
    return d === 2 ? "يومان" : d <= 10 ? `${d} أيام` : `${d} يومًا`;
  }
  return hrs === 1 ? "ساعة واحدة" : hrs === 2 ? "ساعتان" : hrs <= 10 ? `${hrs} ساعات` : `${hrs} ساعة`;
}
const actionChips = list => h("div", { class: "row wrap gap-4" }, (list || []).map(a => h("span", { class: "chip" }, L.actions[a] || a)));
// The API does not (yet) expose the grant's expiry on the request; show it when present.
const grantExpiry = a => a.grant_expires_at || a.expires_at || null;

function segmented(options, value, onChange) {
  let cur = value;
  const el = h("div", { class: "segmented" }, options.map(([v, l]) => {
    const b = h("button", { type: "button", class: v === cur ? "on" : "" }, l);
    b.addEventListener("click", () => { cur = v; el.querySelectorAll("button").forEach(x => x.classList.toggle("on", x === b)); if (onChange) onChange(v); });
    return b;
  }));
  Object.defineProperty(el, "value", { get: () => cur });
  return el;
}

function docCell(a) {
  const d = a.document;
  if (!d) return h("span", { class: "faint" }, "—");
  return h("div", null, h("a", { href: "#/documents/" + d.id, class: "mono small" }, d.doc_code),
    h("div", { class: "small" }, d.title), d.confidentiality ? h("div", { class: "mt-8" }, levelBadge(d.confidentiality)) : null);
}

export default async function accessRequests(_, query) {
  const state = { box: query.box === "review" ? "review" : "mine", status: query.status || "", page: +query.page || 1 };
  const body = h("div"), bulkHost = h("div");
  let selected = [];
  let rowsCache = [];

  const drawBulk = () => {
    if (state.box !== "review" || !selected.length) { replace(bulkHost); return; }
    const decidable = selected.filter(id => (rowsCache.find(r => r.id === id) || {}).can_decide);
    replace(bulkHost, h("div", { class: "bulk-bar" }, h("span", { class: "grow" }, `تم تحديد ${selected.length} طلب`, decidable.length !== selected.length ? ` (${decidable.length} قابلة للبت)` : ""),
      btn("موافقة على المحدد", () => bulkDecide("approve", decidable), { small: true, kind: "ok", disabled: !decidable.length }),
      btn("رفض المحدد", () => bulkDecide("reject", decidable), { small: true, kind: "danger", disabled: !decidable.length })));
  };

  const bulkDecide = async (decision, ids) => {
    const reason = await confirmDialog(decision === "approve"
      ? `ستتم الموافقة على ${ids.length} طلب بالصلاحيات والمدة المطلوبة في كل طلب (وصول مؤقت).`
      : `سيتم رفض ${ids.length} طلب.`, { title: decision === "approve" ? "موافقة جماعية" : "رفض جماعي", ok: decision === "approve" ? "موافقة" : "رفض", danger: decision === "reject", reason: true, reasonLabel: "السبب / الملاحظة" });
    if (!reason) return;
    const r = await api.post("/access-requests/bulk-decide", { ids, decision, reason });
    const res = r.results || {};
    const okN = Object.values(res).filter(v => v === "ok").length;
    const m = modal({ title: "نتيجة البت الجماعي", body: h("div", { class: "col" },
      h("div", { class: ["note", okN === ids.length ? "info" : "warn"] }, `تم تنفيذ ${okN} من ${ids.length}.`),
      h("ul", { class: "list-plain" }, Object.entries(res).map(([id, v]) => {
        const row = rowsCache.find(x => x.id === id);
        return h("li", { class: "row" }, h("span", { class: ["badge", v === "ok" ? "ok" : "bad"] }, icon(v === "ok" ? "check" : "x")),
          h("span", { class: "mono small" }, row ? row.request_no : id), h("span", { class: "grow small" }, v === "ok" ? "تم" : v));
      }))), footer: [btn("إغلاق", () => m.close(), { kind: "primary" })] });
    load();
  };

  const load = () => section(body, async () => {
    setQuery({ box: state.box !== "mine" ? state.box : "", status: state.status, page: state.page > 1 ? state.page : "" });
    selected = []; drawBulk();
    const r = await api.get("/access-requests", { box: state.box, status: state.status, page: state.page, size: 25 });
    rowsCache = r.items;
    const review = state.box === "review";
    return h("div", null, bulkHost, table({
      rows: r.items, onRow: a => detailModal(a, load), selectable: review, onSelect: ids => { selected = ids; drawBulk(); },
      emptyText: review ? "لا توجد طلبات وصول بانتظار مراجعتك" : "لم تقدم طلبات وصول بعد",
      columns: [
        { label: "رقم الطلب", render: a => h("span", { class: "mono" }, a.request_no) },
        { label: "المستند", render: docCell },
        review ? { label: "مقدم الطلب", render: a => a.requester_name } : null,
        { label: "الصلاحيات المطلوبة", render: a => actionChips(a.actions) },
        { label: "المدة", render: a => h("span", { class: "small" }, durationText(a.duration_hours)) },
        { label: "الحالة", render: a => h("div", { class: "col gap-4" }, stBadge(a.status), a.escalation_level ? h("span", { class: "badge bad" }, `تصعيد ${a.escalation_level}`) : null) },
        { label: "المراجع", render: a => a.reviewer_name ? h("span", { class: "small" }, a.reviewer_name) : h("span", { class: "small faint" }, "غير محدد") },
        { label: "التاريخ", render: a => h("span", { class: "small muted", title: dt(a.created_at) }, rel(a.created_at)) },
        { label: "ينتهي", render: a => grantExpiry(a) ? h("span", { class: "small" }, dt(grantExpiry(a))) : null },
        { label: "", render: a => rowActions(a, load) },
      ].filter(Boolean),
    }), pager(r, p => { state.page = p; load(); }));
  });

  const boxTabs = tabs([{ key: "mine", label: "طلباتي" }, { key: "review", label: "للمراجعة" }], state.box, k => { state.box = k; state.page = 1; load(); });
  const st = select("status", STATUS_OPTS, state.status, { onchange: e => { state.status = e.target.value; state.page = 1; load(); } });
  load();
  if (query.document_id && can("access.request")) setTimeout(() => newRequestModal({ documentId: query.document_id }, () => { state.box = "mine"; load(); }), 80);

  return h("div", null,
    pageHead({ title: "طلبات الوصول", sub: "طلب صلاحيات مؤقتة على المستندات المقيدة والبت فيها مع توثيق السبب والمدة", actions: [
      can("access.request") ? btn("طلب وصول جديد", () => newRequestModal({}, () => { state.box = "mine"; load(); }), { kind: "primary", ic: "key" }) : null] }),
    h("div", { class: "card" }, h("div", { class: "card-b" }, boxTabs, h("div", { class: "filters" }, st,
      h("div", { class: "tiny muted grow" }, "يُمنح الوصول مؤقتًا وينتهي تلقائيًا بانتهاء المدة. لا يمكن البت في طلبك الشخصي.")))),
    h("div", { class: "card mt-12" }, body));
}

function rowActions(a, reload) {
  const b = [];
  if (a.can_decide) b.push(btn("بت", () => decideModal(a, reload), { small: true, kind: "primary" }));
  if (a.status === "info_requested" && isMine(a)) b.push(btn("الرد", () => respondModal(a, reload), { small: true, kind: "primary", ic: "reply" }));
  if (OPEN.includes(a.status) && isMine(a)) b.push(btn("إلغاء", () => cancelReq(a, reload), { small: true, kind: "ghost" }));
  return b.length ? h("div", { class: "row wrap gap-4" }, b) : null;
}
const isMine = a => a.requester_id === uid();

async function cancelReq(a, reload) {
  const ok = await confirmDialog(`سيتم إلغاء طلب الوصول ${a.request_no}.`, { title: "إلغاء الطلب", ok: "إلغاء الطلب", danger: true });
  if (!ok) return;
  await api.post(`/access-requests/${a.id}/cancel`); toast("تم إلغاء الطلب", "ok"); reload();
}

function respondModal(a, reload) {
  const note = textarea("note", { rows: 3 });
  const m = modal({ title: "الرد على طلب المعلومات", size: "narrow", body: h("div", { class: "col" },
    a.info_note ? h("div", { class: "note warn" }, h("b", null, "المطلوب: "), a.info_note) : null,
    field("الرد / المعلومات الإضافية", note, { required: true })),
  footer: [btn("إلغاء", () => m.close()), btn("إرسال الرد", async () => {
    if (note.value.trim().length < 3) { note.classList.add("invalid"); note.focus(); return; }
    await api.post(`/access-requests/${a.id}/respond`, { note: note.value.trim() });
    m.close(); toast("تم إرسال الرد وإعادة الطلب للمراجعة", "ok"); reload();
  }, { kind: "primary" })] });
}

function decideModal(a, reload) {
  const reason = textarea("reason", { rows: 3 });
  const actsBox = h("div", { class: "row wrap" });
  const acts = a.actions.map(x => { const c = checkbox("act_" + x, L.actions[x] || x, true); actsBox.append(c); return [x, c.querySelector("input")]; });
  const durSel = select("duration", [...DURATIONS.map(([v, l]) => [String(v), l]), ...(DURATIONS.some(d => d[0] === a.duration_hours) || !a.duration_hours ? [] : [[String(a.duration_hours), durationText(a.duration_hours) + " (المطلوبة)"]])],
    String(a.duration_hours || 72));
  const canPermanent = can("access.manage_temporary");
  const perm = checkbox("permanent", "منح وصول دائم (بدون تاريخ انتهاء)", false);
  const permWarn = h("div", { class: "note warn hidden" }, "الوصول الدائم لا ينتهي تلقائيًا ويبقى حتى يُسحب يدويًا. استخدمه فقط عند وجود مبرر عمل مستمر وموثق.");
  perm.querySelector("input").addEventListener("change", e => { permWarn.classList.toggle("hidden", !e.target.checked); durSel.disabled = e.target.checked; });
  const approveBox = h("div", { class: "col" },
    field("الصلاحيات الممنوحة", actsBox, { hint: "يمكن تضييق الصلاحيات المطلوبة ولا يمكن توسيعها" }),
    field("مدة الوصول", durSel),
    canPermanent ? perm : null, permWarn);
  const err = h("div");
  let decision = "approve";
  const seg = segmented([["approve", "موافقة"], ["reject", "رفض"], ["request_info", "طلب معلومات"]], decision, v => {
    decision = v; approveBox.classList.toggle("hidden", v !== "approve");
    reasonF.querySelector("label").firstChild.textContent = v === "request_info" ? "المعلومات المطلوبة" : v === "reject" ? "سبب الرفض" : "ملاحظة الموافقة";
  });
  const reasonF = field("ملاحظة الموافقة", reason, { required: true });
  const m = modal({ title: `البت في طلب الوصول ${a.request_no}`, body: h("div", { class: "col" },
    dl([["المستند", docCell(a)], ["مقدم الطلب", a.requester_name], ["الصلاحيات المطلوبة", actionChips(a.actions)], ["المدة المطلوبة", durationText(a.duration_hours)],
      ["السبب", a.reason], ["الغرض من الاستخدام", a.business_purpose ? h("span", { style: { whiteSpace: "pre-wrap" } }, a.business_purpose) : null]]),
    h("hr", { class: "sep" }), field("القرار", seg), approveBox, reasonF, err),
  footer: [btn("إلغاء", () => m.close()), btn("تسجيل القرار", async () => {
    replace(err);
    if (reason.value.trim().length < 3) { reason.classList.add("invalid"); reason.focus(); toast("اكتب السبب / الملاحظة", "bad"); return; }
    const payload = { decision, reason: reason.value.trim() };
    if (decision === "approve") {
      const chosen = acts.filter(([, cb]) => cb.checked).map(([x]) => x);
      if (!chosen.length) { toast("اختر صلاحية واحدة على الأقل", "bad"); return; }
      payload.actions = chosen;
      const permanent = canPermanent && perm.querySelector("input").checked;
      if (permanent) payload.permanent = true; else payload.duration_hours = +durSel.value;
    }
    try { await api.post(`/access-requests/${a.id}/decide`, payload); }
    catch (e) { replace(err, h("div", { class: "err-box small" }, errMsg(e))); return; }
    m.close();
    toast(decision === "approve" ? "تمت الموافقة ومنح الوصول" : decision === "reject" ? "تم رفض الطلب" : "تم طلب معلومات إضافية من مقدم الطلب", "ok");
    reload();
  }, { kind: "primary" })] });
}

function detailModal(a, reload) {
  const footer = [btn("إغلاق", () => m.close())];
  if (a.can_decide) footer.unshift(btn("بت في الطلب", () => { m.close(); decideModal(a, reload); }, { kind: "primary" }));
  if (a.status === "info_requested" && isMine(a)) footer.unshift(btn("الرد على طلب المعلومات", () => { m.close(); respondModal(a, reload); }, { kind: "primary" }));
  const m = modal({ title: `طلب الوصول ${a.request_no}`, body: h("div", { class: "col" },
    a.status === "info_requested" && a.info_note ? h("div", { class: "note warn" }, h("b", null, "مطلوب معلومات إضافية: "), a.info_note) : null,
    dl([
      ["الحالة", stBadge(a.status)], ["المستند", docCell(a)], ["مقدم الطلب", a.requester_name],
      ["الصلاحيات المطلوبة", actionChips(a.actions)], ["المدة المطلوبة", durationText(a.duration_hours)],
      ["السبب", a.reason], ["الغرض من الاستخدام", a.business_purpose ? h("span", { style: { whiteSpace: "pre-wrap" } }, a.business_purpose) : null],
      ["مُوجَّه إلى", a.reviewer_name], ["تاريخ الطلب", dt(a.created_at)],
      ["القرار بواسطة", a.decided_by_name], ["تاريخ القرار", a.decided_at ? dt(a.decided_at) : null], ["ملاحظة القرار", a.decision_reason],
      ["ينتهي الوصول", grantExpiry(a) ? dt(grantExpiry(a)) : null],
      a.escalation_level ? ["مستوى التصعيد", String(a.escalation_level)] : null,
    ]),
    a.status === "approved" && !grantExpiry(a) ? h("div", { class: "tiny muted" }, "يظهر تاريخ انتهاء الوصول الممنوح في صفحة المستند ضمن صلاحيات الوصول.") : null),
  footer });
}

async function newRequestModal({ documentId = "" }, done) {
  // the document page passes its id; otherwise people type what they know: document no., letter no. or the cover reference
  const ref = input("reference", { placeholder: "مثال: ب99-هـ50-260908 أو DOC-2026-000012" });
  const docInfo = h("div");
  const refF = field("رقم المستند أو رقم الخطاب", ref, { required: true, hint: "رقم الوارد/الصادر، أو رقم المستند، أو المرجع المطبوع على الغلاف" });
  if (documentId) refF.classList.add("hidden");
  const actsBox = h("div", { class: "row wrap" });
  const acts = REQUESTABLE.map(x => { const c = checkbox("act_" + x, L.actions[x] || x, x === "view_original"); actsBox.append(c); return [x, c.querySelector("input")]; });
  const reason = textarea("reason", { rows: 3 });
  const purpose = textarea("business_purpose", { rows: 2 });
  const durN = input("duration_n", { type: "number", min: "1", value: "72" });
  const durU = select("duration_u", [["h", "ساعة"], ["d", "يوم"]], "h");
  const err = h("div");
  if (documentId) {
    api.get("/documents/" + documentId).then(d => replace(docInfo, h("div", { class: "note small" }, h("span", { class: "mono" }, d.doc_code), " — ", d.title)))
      .catch(() => replace(docInfo, h("div", { class: "note lock small" }, icon("lock", "ic ic-sm"), " مستند مقيد — لا تظهر بياناته قبل منح الوصول.")));
  }
  const m = modal({ title: "طلب وصول إلى مستند", body: h("div", { class: "col" },
    refF, docInfo,
    field("الصلاحيات المطلوبة", actsBox, { required: true }),
    field("سبب الطلب", reason, { required: true, hint: "5 أحرف على الأقل" }),
    field("الغرض من الاستخدام", purpose),
    field("مدة الوصول المطلوبة", h("div", { class: "row" }, durN, durU), { hint: "الوصول مؤقت وينتهي تلقائيًا؛ الحد الأقصى تحدده إعدادات المنظومة." }),
    err),
  footer: [btn("إلغاء", () => m.close()), btn("إرسال الطلب", async () => {
    replace(err);
    const actions = acts.filter(([, cb]) => cb.checked).map(([x]) => x);
    const n = Math.max(1, Math.round(+durN.value || 0));
    const payload = { actions, reason: reason.value.trim(), business_purpose: purpose.value.trim() || null, duration_hours: durU.value === "d" ? n * 24 : n };
    if (documentId) payload.document_id = documentId;
    else { if (!ref.value.trim()) { ref.classList.add("invalid"); ref.focus(); return; } payload.reference = ref.value.trim(); }
    if (!actions.length) { toast("اختر صلاحية واحدة على الأقل", "bad"); return; }
    if (payload.reason.length < 5) { reason.classList.add("invalid"); reason.focus(); toast("اكتب سببًا واضحًا للطلب (5 أحرف على الأقل)", "bad"); return; }
    let r;
    try { r = await api.post("/access-requests", payload); }
    catch (e) { replace(err, h("div", { class: "err-box small" }, errMsg(e))); return; }
    m.close();
    toast(`تم إرسال الطلب ${r.request_no}` + (r.routed_to ? ` وتوجيهه إلى ${r.routed_to}` : ""), "ok");
    if (done) done();
  }, { kind: "primary" })] });
}
