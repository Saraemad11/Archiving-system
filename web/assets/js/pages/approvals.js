// «الاعتماد» — the Executive Director's own place. Nothing goes out without passing through him:
// outgoing letters (approved -> issued and numbered at once), decisions/reports to be issued, and other approvals.
import { api } from "../core/api.js";
import { setQuery } from "../core/router.js";
import { dt } from "../core/fmt.js";
import { h, icon, pageHead, card, btn, linkBtn, empty, section, confirmDialog, toast, priority, tabs } from "../core/ui.js";

const KINDS = [["all", "الكل"], ["letters", "الخطابات الصادرة"], ["documents", "القرارات والتقارير"], ["other", "طلبات أخرى"]];

export default async function approvals(_, query) {
  const st = { status: query.status === "decided" ? "decided" : "pending", kind: KINDS.some(([k]) => k === query.kind) ? query.kind : "all" };
  const body = h("div");
  const tabHost = h("div");
  const load = () => section(body, async () => {
    setQuery({ status: st.status === "pending" ? "" : st.status, kind: st.kind === "all" ? "" : st.kind });
    const r = await api.get("/executive/approvals", { status: st.status, kind: st.kind });
    const c = r.counts || {};
    tabHost.replaceChildren(tabs(KINDS.map(([key, label]) => ({ key, label, count: key === "all" ? (c.letters || 0) + (c.documents || 0) + (c.other || 0) : c[key] || 0 })),
      st.kind, k => { st.kind = k; load(); }));
    if (!r.items.length) return empty(st.status === "pending" ? "لا يوجد ما ينتظر اعتمادك" : "لا توجد قرارات سابقة هنا",
      st.status === "pending" ? "كل خطاب صادر أو قرار أو تقرير يعدّه غيرك يصل هنا قبل أن يصدر" : "", st.status === "pending" ? "check" : "inbox");
    return h("div", { class: "col gap-12" }, r.items.map((x, i) => item(x, i, load)));
  });
  load();
  const seg = h("div", { class: "segmented" }, [["pending", "بانتظار قرارك"], ["decided", "تم البت فيها"]].map(([v, l]) =>
    h("button", { type: "button", class: v === st.status ? "on" : "", onclick: e => { st.status = v; seg.querySelectorAll("button").forEach(b => b.classList.toggle("on", b === e.currentTarget)); load(); } }, l)));
  return h("div", null,
    pageHead({ title: "الاعتماد", sub: "كل ما يحتاج موافقتك قبل أن يصدر أو يُرسل — لا يخرج شيء إلا من تحت يدك",
      actions: [linkBtn("خطاب صادر جديد", "/letters/new/outgoing", { kind: "primary", ic: "plus" })] }),
    h("div", { class: "row wrap between gap-6 mb-12" }, seg),
    tabHost, h("div", { class: "mt-12" }, body));
}

function item(x, i, reload) {
  const verb = x.kind === "letters" ? ["موافقة وإرسال", "سيصدر الخطاب برقم " + (x.expected_number || "الصادر التالي") + " ويُطبع الرقم عليه."]
    : x.kind === "documents" ? ["اعتماد الإصدار", "سيصبح المستند رسميًا ومثبتًا."] : ["اعتماد", "سينتقل الطلب للمرحلة التالية."];
  const decide = async decision => {
    let comment = null;
    if (decision === "approved") {
      if (!(await confirmDialog(`«${x.title}» — ${verb[1]}`, { title: verb[0], ok: verb[0] }))) return;
    } else {
      comment = await confirmDialog(decision === "returned" ? "اكتب المطلوب تعديله ليعود لمُعدّه." : "اكتب سبب الرفض.",
        { title: decision === "returned" ? "إرجاع للتعديل" : "رفض", ok: decision === "returned" ? "إرجاع" : "رفض", danger: decision === "rejected", reason: true });
      if (!comment) return;
    }
    await api.post(`/workflow/stages/${x.stage_id}/act`, { decision, comment });
    toast(decision === "approved" ? (x.kind === "letters" ? "تمت الموافقة وصدر الخطاب" : "تم الاعتماد") : decision === "returned" ? "أُعيد لمُعدّه" : "تم الرفض", "ok");
    window.dispatchEvent(new Event("eims:refresh-badges"));
    reload();
  };
  const D = { approved: ["ok", "تم الاعتماد"], returned: ["warn", "أُعيد للتعديل"], rejected: ["bad", "مرفوض"], completed: ["ok", "تم"] };
  const IC = { letters: "send", documents: "stamp", other: "req" };
  const KL = { letters: "خطاب صادر", documents: x.doc_type || "مستند", other: x.request_type || "طلب" };
  const meta = x.kind === "letters"
    ? [h("span", null, "إلى: ", h("b", null, x.entity || "—")), x.issuer ? h("span", null, "· المُصدِر: ", x.issuer) : null]
    : [x.doc_code ? h("span", { class: "mono" }, x.doc_code) : h("span", { class: "mono" }, x.request_number)];
  return card(null, h("div", { class: "appr", style: { "--i": i } },
    h("div", { class: "row wrap between gap-6" },
      h("div", { class: "row gap-12 grow", style: { alignItems: "flex-start" } },
        h("span", { class: ["appr-ic", x.kind] }, icon(IC[x.kind])),
        h("div", { class: "col gap-4 grow" },
          h("div", { class: "row wrap gap-6" }, h("span", { class: "badge" }, KL[x.kind]), h("a", { href: "#/requests/" + x.request_id, class: "appr-t" }, x.title)),
          h("div", { class: "row wrap gap-6 small muted" }, ...meta,
            h("span", null, `· أعدّه: ${x.requested_by || "—"}${x.department ? " — " + x.department : ""}`), h("span", null, "· " + dt(x.submitted_at))))),
      h("div", { class: "col gap-4", style: { alignItems: "flex-end" } },
        x.letter_number ? h("span", { class: "mono bold", dir: "auto" }, x.letter_number)
          : x.expected_number ? h("span", { class: "small muted" }, "الرقم عند الموافقة: ", h("b", { class: "mono", dir: "auto" }, x.expected_number)) : null,
        x.decision ? h("span", { class: ["badge", (D[x.decision] || [""])[0]] }, (D[x.decision] || [, x.decision])[1]) : priority(x.priority))),
    x.summary ? h("div", { class: "appr-sum" }, x.summary) : null,
    x.decision_comment ? h("div", { class: "note small mt-8" }, "ملاحظتك: ", x.decision_comment) : null,
    h("div", { class: "row wrap gap-6 mt-12" },
      x.document_id ? linkBtn(x.kind === "letters" ? "عرض الخطاب" : "عرض المستند", "/documents/" + x.document_id, { small: true, ic: "eye" }) : null,
      linkBtn("صفحة الطلب", "/requests/" + x.request_id, { small: true, kind: "ghost", ic: "req" }),
      x.stage_status === "active" ? [
        btn(verb[0], () => decide("approved"), { small: true, kind: "primary", ic: "check" }),
        btn("إرجاع للتعديل", () => decide("returned"), { small: true, ic: "reply" }),
        btn("رفض", () => decide("rejected"), { small: true, kind: "danger", ic: "x" })] : null)));
}
