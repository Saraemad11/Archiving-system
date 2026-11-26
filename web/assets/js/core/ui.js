// Reusable UI components. Every component returns DOM nodes; data is always rendered as text.
import { h, append, clear, replace } from "./dom.js";
import { icon } from "./icons.js";
import { L, statusLabel, statusTone, dt, num } from "./fmt.js";

// ----------------------------------------------------------------- feedback
let toastHost;
export function toast(msg, tone = "") {
  if (!toastHost) { toastHost = h("div", { class: "toasts", role: "status", "aria-live": "polite" }); document.body.appendChild(toastHost); }
  const el = h("div", { class: ["toast", tone] }, icon(tone === "bad" ? "alert" : tone === "ok" ? "check" : "info"), h("div", null, msg));
  toastHost.appendChild(el);
  setTimeout(() => el.remove(), tone === "bad" ? 7000 : 4000);
}
export function errMsg(e) {
  if (!e) return "حدث خطأ";
  let m = e.message || String(e);
  if (Array.isArray(e.details)) m += " — " + e.details.map(d => (typeof d === "string" ? d : d.message ? `${d.field ? d.field + ": " : ""}${d.message}` : JSON.stringify(d))).join("، ");
  else if (e.details && e.details.missing) m += " — " + e.details.missing.join("، ");
  return m;
}
export const toastErr = e => toast(errMsg(e), "bad");

export function loading(text = "جارٍ التحميل…") {
  return h("div", { class: "skel-wrap", role: "status", "aria-live": "polite" },
    h("div", { class: "row small muted", style: { justifyContent: "center" } }, h("div", { class: "spinner" }), text),
    h("div", { class: "skel w1" }), h("div", { class: "skel w2" }), h("div", { class: "skel w3" }));
}
// numbers in summary tiles count up when they appear (respects reduced motion)
export function countUp(root) {
  if (!root || !root.querySelectorAll || (window.matchMedia && window.matchMedia("(prefers-reduced-motion: reduce)").matches)) return;
  root.querySelectorAll(".kpi .v, .stat-strip .v").forEach(el => {
    const txt = el.textContent.trim();
    if (!/^\d[\d,]*$/.test(txt)) return;
    const target = parseInt(txt.replace(/,/g, ""), 10);
    if (!(target > 1)) return;
    const t0 = performance.now();
    const step = t => {
      const k = Math.min(1, (t - t0) / 700);
      el.textContent = Math.round(target * (1 - Math.pow(1 - k, 3))).toLocaleString("en-US");
      if (k < 1) requestAnimationFrame(step);
    };
    el.textContent = "0";
    requestAnimationFrame(step);
  });
}
// ---- reveal on scroll: blocks below the fold rise gently into place as the reader reaches them.
// Calm by design (short distance, no bounce); skipped when the reader prefers reduced motion.
const RV_SEL = ".card, .kpi, .appr, .gen-card, .quick > a, .work-item, .oc-wrap, .empty, .note, tbody tr";
let rvIO = null;
function rvObserver() {
  if (rvIO || !("IntersectionObserver" in window)) return rvIO;
  rvIO = new IntersectionObserver(entries => {
    let i = 0;
    for (const e of entries) {
      if (!e.isIntersecting) continue;
      const el = e.target, delay = Math.min(i++, 6) * 60;
      rvIO.unobserve(el);
      el.style.transitionDelay = delay + "ms";
      el.classList.add("rv-in");
      setTimeout(() => { el.classList.remove("rv", "rv-in"); el.style.transitionDelay = ""; }, 820 + delay);
    }
  }, { rootMargin: "0px 0px -5% 0px", threshold: 0.01 });
  return rvIO;
}
export function markReveal(root) {
  if (!root || !root.querySelectorAll || (window.matchMedia && window.matchMedia("(prefers-reduced-motion: reduce)").matches)) return;
  const io = rvObserver(); if (!io) return;
  const fold = window.innerHeight;
  let n = 0;
  for (const el of root.querySelectorAll(RV_SEL)) {
    if (n >= 240) break;
    if (el.classList.contains("rv") || (el.parentElement && el.parentElement.closest(".rv, .modal, .pop, .oc-viewport, .search-pop"))) continue;
    const r = el.getBoundingClientRect();
    if (!r.height || r.top < fold) continue;  // hidden, or already on screen
    el.classList.add("rv"); io.observe(el); n++;
  }
}
// keeps watching a container: whatever is drawn into it later (tabs, filters, lists) is revealed the same way
export function revealOnScroll(container) {
  let queued = false;
  const run = () => { queued = false; markReveal(container); };
  new MutationObserver(() => { if (!queued) { queued = true; requestAnimationFrame(run); } }).observe(container, { childList: true, subtree: true });
}
export function empty(title = "لا توجد بيانات", text = "", ic = "inbox") { return h("div", { class: "empty" }, icon(ic), h("div", { class: "t" }, title), text ? h("div", { class: "small" }, text) : null); }
export function errorBox(e) { return h("div", { class: "err-box" }, h("div", { class: "row" }, icon("alert"), h("b", null, e && e.status === 403 ? "لا تملك الصلاحية" : "تعذر التحميل")), h("div", { class: "small mt-8" }, errMsg(e))); }

// Run an async renderer into a container with loading/error states.
export async function section(container, fn) {
  replace(container, loading());
  try { const node = await fn(); if (node && node.classList) node.classList.add("sec-in"); replace(container, node); countUp(node); }
  catch (e) { console.error(e); replace(container, errorBox(e)); }
  return container;
}

// --------------------------------------------------------------- layout
export function pageHead({ title, sub, crumbs = [], actions = [] }) {
  return h("div", null,
    crumbs.length ? h("nav", { class: "crumbs", "aria-label": "breadcrumbs" }, crumbs.map((c, i) => [i ? h("span", { class: "sep" }, "‹") : null, c.href ? h("a", { href: "#" + c.href }, c.label) : h("span", null, c.label)])) : null,
    h("div", { class: "page-head" }, h("div", { class: "grow" }, h("h1", null, title), sub ? h("div", { class: "sub" }, sub) : null), h("div", { class: "row wrap" }, actions)));
}
export function card(title, body, { actions = [], flush = false, cls = "" } = {}) {
  return h("section", { class: ["card", cls] },
    title !== null && title !== undefined ? h("div", { class: "card-h" }, typeof title === "string" ? h("h3", { class: "grow" }, title) : title, ...actions) : null,
    h("div", { class: ["card-b", flush && "flush"] }, body));
}
export function kpi({ ic = "chart", label, value, tone = "", href, sub }) {
  const inner = [h("div", { class: "ico" }, icon(ic)), h("div", null, h("div", { class: "v" }, value === undefined ? "—" : typeof value === "number" ? num(value) : value), h("div", { class: "l" }, label), sub ? h("div", { class: "tiny faint" }, sub) : null)];
  return href ? h("a", { class: ["card kpi", tone], href: "#" + href }, inner) : h("div", { class: ["card kpi", tone] }, inner);
}
export function dl(pairs) {
  return h("dl", { class: "dl" }, pairs.filter(Boolean).map(([k, v]) => [h("dt", null, k), h("dd", null, v === null || v === undefined || v === "" ? h("span", { class: "faint" }, "—") : v)]));
}
export function btn(label, onClick, { kind = "", ic, title, disabled, small, type = "button" } = {}) {
  const b = h("button", { type, class: ["btn", kind, small && "sm"], title, disabled }, ic ? icon(ic) : null, label);
  if (onClick) b.addEventListener("click", async ev => {
    if (b.classList.contains("loading")) return;
    b.classList.add("loading");
    try { await onClick(ev); } catch (e) { toastErr(e); } finally { b.classList.remove("loading"); }
  });
  return b;
}
export const linkBtn = (label, href, { kind = "", ic, small } = {}) => h("a", { class: ["btn", kind, small && "sm"], href: "#" + href }, ic ? icon(ic) : null, label);

// --------------------------------------------------------------- badges
export function badge(status, text) { return h("span", { class: ["badge", statusTone(status)] }, h("span", { class: "d" }), text || statusLabel(status)); }
export function levelBadge(lv) {
  if (!lv) return h("span", { class: "faint" }, "—");
  return h("span", { class: "lvl", style: { color: lv.color, borderColor: lv.color + "66", background: lv.color + "12" } }, icon(lv.rank >= 3 ? "lock" : "shield"), lv.name_ar);
}
export function priority(p) { return h("span", { class: ["small bold", "pri-" + p] }, L.priority[p] || p); }
export function avatar(name = "?", cls = "") {
  const parts = String(name).replace(/\(.*?\)/g, "").trim().split(/\s+/);
  return h("span", { class: ["avatar", cls], title: name }, (parts[0] || "?")[0] + (parts[1] ? parts[1][0] : ""));
}

// --------------------------------------------------------------- forms
export function field(label, control, { required, hint, span2, id } = {}) {
  const fid = id || control.id || ("f" + Math.random().toString(36).slice(2, 8));
  if (!control.id && control.tagName) control.id = fid;
  return h("div", { class: ["field", span2 && "span-2"] }, label ? h("label", { htmlFor: fid }, label, required ? h("span", { class: "req" }, " *") : null) : null, control, hint ? h("div", { class: "hint" }, hint) : null);
}
export const input = (name, attrs = {}) => h("input", { class: "input", name, type: "text", ...attrs });
export const textarea = (name, attrs = {}) => h("textarea", { class: "input", name, ...attrs });
export function select(name, options, value, attrs = {}) {
  const s = h("select", { class: "input", name, ...attrs });
  for (const o of options) {
    const [v, lbl] = Array.isArray(o) ? o : typeof o === "object" ? [o.value ?? o.id, o.label ?? o.name_ar ?? o.name] : [o, o];
    const opt = h("option", { value: v ?? "" }, lbl);
    if ((value ?? "") === (v ?? "")) opt.selected = true;
    s.appendChild(opt);
  }
  return s;
}
export function checkbox(name, label, checked = false) { return h("label", { class: "check" }, h("input", { type: "checkbox", name, checked }), label); }
export function formValues(form) {
  const out = {};
  for (const el of form.querySelectorAll("[name]")) {
    if (el.type === "file") continue;
    if (el.type === "checkbox") out[el.name] = el.checked;
    else if (el.multiple) out[el.name] = [...el.selectedOptions].map(o => o.value);
    else out[el.name] = el.value.trim();
  }
  return out;
}
export function dropzone({ multiple = false, accept = ".pdf,.png,.jpg,.jpeg,.tif,.tiff,.webp,.docx,.xlsx,.pptx,.txt,.csv", label = "اسحب الملف هنا أو اضغط للاختيار", capture } = {}) {
  let files = [];
  const inputEl = h("input", { type: "file", accept, multiple, class: "hidden", capture });
  const list = h("div", { class: "file-list" });
  const render = () => replace(list, files.map((f, i) => h("div", { class: "file-item" }, icon("file"), h("span", { class: "grow" }, f.name), h("span", { class: "tiny muted ltr" }, (f.size / 1024).toFixed(0) + " KB"),
    h("button", { type: "button", class: "icon-btn", title: "إزالة", onclick: () => { files.splice(i, 1); render(); } }, icon("x")))));
  const add = fl => { files = multiple ? files.concat([...fl]) : [...fl].slice(0, 1); render(); };
  inputEl.addEventListener("change", () => add(inputEl.files));
  const zone = h("div", { class: "drop", tabindex: "0", role: "button", onclick: () => inputEl.click(), onkeydown: e => { if (e.key === "Enter" || e.key === " ") inputEl.click(); } },
    icon("upload"), h("div", { class: "bold" }, label), h("div", { class: "tiny muted" }, "PDF، صور، مستندات Office — يتم فحص الملف وتشفيره قبل التخزين"));
  zone.addEventListener("dragover", e => { e.preventDefault(); zone.classList.add("over"); });
  zone.addEventListener("dragleave", () => zone.classList.remove("over"));
  zone.addEventListener("drop", e => { e.preventDefault(); zone.classList.remove("over"); add(e.dataTransfer.files); });
  const wrap = h("div", null, zone, inputEl, list);
  Object.defineProperty(wrap, "files", { get: () => files });
  wrap.reset = () => { files = []; render(); };
  return wrap;
}

// --------------------------------------------------------------- overlays
export function modal({ title, body, footer = [], size = "", onClose } = {}) {
  const prev = document.activeElement;
  const close = () => { back.remove(); document.removeEventListener("keydown", onKey); prev && prev.focus && prev.focus(); onClose && onClose(); };
  const onKey = e => { if (e.key === "Escape") close(); };
  const box = h("div", { class: ["modal", size], role: "dialog", "aria-modal": "true", "aria-label": title },
    h("div", { class: "modal-h" }, h("h2", { class: "grow" }, title), h("button", { class: "icon-btn", type: "button", title: "إغلاق", onclick: close }, icon("x"))),
    h("div", { class: "modal-b" }, body), footer.length ? h("div", { class: "modal-f" }, footer) : null);
  const back = h("div", { class: "modal-back", onmousedown: e => { if (e.target === back) close(); } }, box);
  document.body.appendChild(back);
  document.addEventListener("keydown", onKey);
  setTimeout(() => { const f = box.querySelector("input,select,textarea,button.primary"); f && f.focus(); }, 30);
  return { close, el: box };
}
export function confirmDialog(text, { title = "تأكيد", ok = "تأكيد", danger = false, reason = false, reasonLabel = "السبب", reasonRequired = true } = {}) {
  return new Promise(resolve => {
    const ta = reason ? textarea("reason", { rows: 3 }) : null;
    let done = false;
    const m = modal({
      title, size: "narrow",
      body: h("div", { class: "col" }, h("p", null, text), ta ? field(reasonLabel, ta, { required: reasonRequired }) : null),
      footer: [btn("إلغاء", () => m.close()), btn(ok, () => {
        if (ta && reasonRequired && ta.value.trim().length < 3) { ta.classList.add("invalid"); ta.focus(); return; }
        done = true; m.close(); resolve(ta ? ta.value.trim() : true);
      }, { kind: danger ? "danger solid" : "primary" })],
      onClose: () => { if (!done) resolve(false); },
    });
  });
}
// Dropdown layer: attached to <body> (never inside the button, so its links work and nothing can clip or hide it),
// placed under the anchor and kept inside the viewport. A second click on the same anchor closes it.
let openPop = null;
export function popover(anchor, content, { cls = "" } = {}) {
  if (openPop && openPop.anchor === anchor) { openPop.close(); return null; }
  if (openPop) openPop.close();
  const pop = h("div", { class: ["pop", cls], role: "menu" }, content);
  pop.style.position = "fixed";
  pop.style.visibility = "hidden";
  document.body.appendChild(pop);
  const place = () => {
    const r = anchor.getBoundingClientRect(), w = pop.offsetWidth, vw = document.documentElement.clientWidth;
    const rtl = document.documentElement.dir === "rtl";
    let left = rtl ? r.left : r.right - w;               // open toward the page body
    left = Math.max(8, Math.min(left, vw - w - 8));
    pop.style.left = left + "px";
    pop.style.top = Math.round(r.bottom + 6) + "px";
    pop.style.maxHeight = Math.max(200, window.innerHeight - r.bottom - 20) + "px";
    pop.style.visibility = "visible";
  };
  const close = () => { pop.remove(); document.removeEventListener("mousedown", off); window.removeEventListener("resize", close); window.removeEventListener("hashchange", close); if (openPop && openPop.pop === pop) openPop = null; };
  const off = e => { if (!pop.contains(e.target) && !anchor.contains(e.target)) close(); };
  pop.addEventListener("click", e => { if (e.target.closest("a")) close(); });
  setTimeout(() => document.addEventListener("mousedown", off), 0);
  window.addEventListener("resize", close);
  window.addEventListener("hashchange", close);
  place();
  openPop = { anchor, pop, close };
  pop.close = close;
  return pop;
}

// --------------------------------------------------------------- tabs
export function tabs(items, active, onChange) {
  const bar = h("div", { class: "tabs", role: "tablist" });
  for (const it of items) {
    const b = h("button", { type: "button", role: "tab", class: it.key === active ? "on" : "", "aria-selected": String(it.key === active) }, it.label, it.count !== undefined && it.count !== null ? h("span", { class: "n" }, num(it.count)) : null);
    b.addEventListener("click", () => { bar.querySelectorAll("button").forEach(x => x.classList.remove("on")); b.classList.add("on"); onChange(it.key); });
    bar.appendChild(b);
  }
  return bar;
}

// --------------------------------------------------------------- table
// columns: [{label, render:(row)=>node|string, cls, width}]
export function table({ columns, rows, onRow, selectable = false, onSelect, emptyText = "لا توجد عناصر", rowClass }) {
  if (!rows || !rows.length) return empty(emptyText);
  const selected = new Set();
  const head = h("tr", null, selectable ? h("th", { class: "cb" }, h("input", { type: "checkbox", "aria-label": "تحديد الكل", onchange: e => {
    tbody.querySelectorAll("input.rcb").forEach((cb, i) => { cb.checked = e.target.checked; const id = rows[i].id; e.target.checked ? selected.add(id) : selected.delete(id); cb.closest("tr").classList.toggle("sel", e.target.checked); });
    onSelect && onSelect([...selected]);
  } })) : null, columns.map(c => h("th", { style: c.width ? { width: c.width } : null }, c.label)));
  const tbody = h("tbody");
  rows.forEach(r => {
    const tr = h("tr", { class: [onRow && "clickable", rowClass && rowClass(r)] });
    if (selectable) tr.appendChild(h("td", { class: "cb", onclick: e => e.stopPropagation() }, h("input", { type: "checkbox", class: "rcb", "aria-label": "تحديد", onchange: e => {
      e.target.checked ? selected.add(r.id) : selected.delete(r.id); tr.classList.toggle("sel", e.target.checked); onSelect && onSelect([...selected]);
    } })));
    for (const c of columns) {
      const v = c.render ? c.render(r) : r[c.key];
      tr.appendChild(h("td", { class: c.cls }, v === null || v === undefined || v === "" ? h("span", { class: "faint" }, "—") : v));
    }
    if (onRow) tr.addEventListener("click", e => { if (!e.target.closest("a,button,input")) onRow(r); });
    tbody.appendChild(tr);
  });
  return h("div", { class: "table-wrap" }, h("table", { class: "t" }, h("thead", null, head), tbody));
}
export function pager(data, onPage) {
  if (!data || data.pages <= 1) return data && data.total ? h("div", { class: "pager" }, `${num(data.total)} عنصر`) : null;
  return h("div", { class: "pager" }, h("span", { class: "grow" }, `${num(data.total)} عنصر — صفحة ${data.page} من ${data.pages}`),
    btn("السابق", () => onPage(data.page - 1), { small: true, disabled: data.page <= 1 }),
    btn("التالي", () => onPage(data.page + 1), { small: true, disabled: data.page >= data.pages }));
}

// --------------------------------------------------------------- charts
export function barList(items, { max, color } = {}) {
  if (!items || !items.length) return empty("لا توجد بيانات");
  const m = max || Math.max(...items.map(i => i.value), 1);
  return h("div", { class: "bars" }, items.map(i => h("div", { class: "bar-row" }, h("span", { class: "lbl", title: i.label }, i.label),
    h("div", { class: "track" }, h("div", { class: "fill", style: { width: `${(100 * i.value) / m}%`, background: i.color || color || "" } })), h("b", { class: "ltr" }, num(i.value)))));
}
export function columnChart(points, { series = [{ key: "value", label: "", color: "var(--brand)" }], height = 190 } = {}) {
  if (!points || !points.length) return empty("لا توجد بيانات");
  const NS = "http://www.w3.org/2000/svg";
  const W = 640, H = height, pad = 28, bw = (W - pad * 2) / points.length;
  const max = Math.max(1, ...points.flatMap(p => series.map(s => p[s.key] || 0)));
  const svg = document.createElementNS(NS, "svg");
  svg.setAttribute("viewBox", `0 0 ${W} ${H}`); svg.setAttribute("class", "vchart"); svg.setAttribute("role", "img");
  for (let g = 0; g <= 4; g++) {
    const y = pad + ((H - pad * 2) * g) / 4;
    const ln = document.createElementNS(NS, "line");
    Object.entries({ x1: pad, x2: W - pad, y1: y, y2: y, stroke: "var(--line)", "stroke-width": 1 }).forEach(([k, v]) => ln.setAttribute(k, v));
    svg.appendChild(ln);
  }
  points.forEach((p, i) => {
    const gw = bw * 0.7, each = gw / series.length;
    series.forEach((s, j) => {
      const v = p[s.key] || 0, bh = ((H - pad * 2) * v) / max;
      const r = document.createElementNS(NS, "rect");
      const x = W - pad - (i + 1) * bw + (bw - gw) / 2 + j * each; // RTL: first point on the right
      Object.entries({ x, y: H - pad - bh, width: Math.max(2, each - 2), height: bh, rx: 3, fill: s.color }).forEach(([k, val]) => r.setAttribute(k, val));
      const tt = document.createElementNS(NS, "title"); tt.textContent = `${p.label}: ${v}${s.label ? " " + s.label : ""}`; r.appendChild(tt);
      svg.appendChild(r);
    });
    const tx = document.createElementNS(NS, "text");
    Object.entries({ x: W - pad - (i + 0.5) * bw, y: H - 8, "text-anchor": "middle", "font-size": 10.5, fill: "var(--muted)" }).forEach(([k, v]) => tx.setAttribute(k, v));
    tx.textContent = p.label; svg.appendChild(tx);
  });
  const legend = series.length > 1 ? h("div", { class: "legend" }, series.map(s => h("span", null, h("i", { style: { background: s.color } }), s.label))) : null;
  return h("div", null, svg, legend);
}

// --------------------------------------------------------------- timeline
export function timeline(events) {
  if (!events || !events.length) return empty("لا توجد أحداث بعد", "", "clock");
  const tone = a => (/rejected|failed|denied|cancel/.test(a) ? "bad" : /returned|escalat|delay|overdue|clarification/.test(a) ? "warn" : /skipped|activated/.test(a) ? "sys" : "");
  return h("div", { class: "tl" }, events.map(e => h("div", { class: ["tl-i", tone(e.action || "")] },
    h("div", { class: "when" }, dt(e.at), " — ", h("b", null, e.actor || "النظام")),
    h("div", { class: "what" }, e.summary),
    e.reason ? h("div", { class: "why" }, e.reason) : null)));
}

// --------------------------------------------------------------- process bar
export function processBar(proc, { onSelect, under } = {}) {
  if (!proc || !proc.stages || !proc.stages.length) return empty("لم يبدأ مسار العمل بعد", "", "flow");
  const detail = h("div");
  let sel = proc.stages.findIndex(s => s.status === "active");
  const bar = h("div", { class: "process" });
  const draw = () => {
    clear(bar);
    proc.stages.forEach((s, i) => {
      const cls = ["pstep", s.status, s.delayed && "delayed", i === sel && "sel"];
      const node = s.status === "completed" ? icon("check") : s.status === "skipped" ? icon("chev") : s.status === "returned" || s.status === "rejected" ? icon("x") : String(i + 1);
      const st = s.status === "active" ? (s.delayed ? "متأخرة" : "جارية") : s.status === "completed" ? "مكتملة" : s.status === "skipped" ? "تم تخطيها" : s.status === "returned" ? "أُعيدت" : s.status === "rejected" ? "مرفوضة" : s.status === "cancelled" ? "ملغاة" : "لم تبدأ";
      const b = h("button", { type: "button", class: cls, title: s.name_ar }, s.parallel ? h("span", { class: "par" }, "متوازٍ") : null,
        h("span", { class: "node" }, node), h("span", { class: "nm" }, s.name_ar), h("span", { class: "st" }, st + (s.iterations > 1 ? ` · دورة ${s.iteration || s.iterations}` : "")));
      b.addEventListener("click", () => { sel = i; draw(); onSelect && onSelect(s); });
      bar.appendChild(b);
    });
    replace(detail, sel >= 0 ? stageDetail(proc.stages[sel], proc) : null);
  };
  draw();
  return h("div", null,
    h("div", { class: "row between mb-8" }, h("div", { class: "small muted" }, proc.workflow ? `${proc.workflow.name_ar} — الإصدار ${proc.workflow.version_no}` : ""),
      h("div", { class: "row", style: { minWidth: "220px" } }, h("span", { class: "small bold" }, `${proc.progress}%`), h("div", { class: "progress grow" }, h("i", { style: { width: proc.progress + "%" } })))),
    bar, under || null, detail);
}
export function stageDetail(s, proc) {
  const hrs = v => (v === null || v === undefined ? "—" : `${v} ساعة`);
  return h("div", { class: "stage-detail" },
    h("div", { class: "row between mb-8" }, h("h3", null, s.name_ar), h("div", { class: "row" }, h("span", { class: "badge" }, L.kind[s.kind] || s.kind), badge(s.status === "not_started" ? "pending" : s.status, s.status === "not_started" ? "لم تبدأ" : undefined))),
    h("div", { class: "grid g-2" },
      dl([
        ["المسؤول", s.assignees && s.assignees.length ? s.assignees.map(a => a.name).join("، ") : null],
        ["الإدارة", null],
        ["تاريخ البدء", s.started_at ? dt(s.started_at) : null],
        ["تاريخ الانتهاء", s.completed_at ? dt(s.completed_at) : null],
        ["الموعد المستحق", s.due_at ? dt(s.due_at) : null],
      ].filter(([k]) => k !== "الإدارة")),
      dl([
        ["الوقت المتوقع", hrs(s.expected_hours)],
        ["الوقت الفعلي", hrs(s.actual_hours)],
        ["التأخير", s.delayed ? h("span", { class: "badge bad" }, "متأخرة") : "لا يوجد"],
        ["سبب التأخير", s.delay_reason],
        ["القرار", s.decision ? `${L.decision[s.decision] || s.decision}${s.decision_by ? " — " + s.decision_by : ""}` : null],
      ])),
    s.decision_reason ? h("div", { class: "note mt-8" }, h("b", null, "الملاحظات: "), s.decision_reason) : null,
    s.skip_reason ? h("div", { class: "note mt-8" }, s.skip_reason) : null,
    s.authority_action ? h("div", { class: "tiny muted mt-8" }, "تتطلب سلطة رسمية: ", h("span", { class: "mono" }, s.authority_action)) : null,
    s.tasks && s.tasks.length ? h("div", { class: "mt-8" }, h("div", { class: "section-title" }, "مهام المرحلة"), s.tasks.map(t => h("div", { class: "row small" }, h("a", { href: "#/tasks/" + t.id, class: "mono" }, t.task_number), h("span", { class: "grow" }, t.title), badge(t.status)))) : null,
    proc && proc.next && s.status === "active" ? h("div", { class: "tiny muted mt-8" }, "التالي في المسار: ", h("b", null, proc.next.stage), proc.next.candidates.length ? ` — ${proc.next.candidates.join("، ")}` : "", proc.next.conditional ? " (مرحلة مشروطة)" : "") : null);
}

export function debounce(fn, ms = 300) { let t; return (...a) => { clearTimeout(t); t = setTimeout(() => fn(...a), ms); }; }
export { h, append, clear, replace, icon };

// ------------------------------------------------------------ people picker (several users)
// Search by name, username or department; chosen people show as removable chips. `.values()` gives the ids.
export function peoplePicker(users, { placeholder = "ابحث بالاسم أو الإدارة واختر…", value = [] } = {}) {
  const chosen = new Map();
  const chips = h("div", { class: "row wrap gap-6" });
  const sel = h("select", { class: "input" });
  const q = h("input", { class: "input", type: "search", placeholder, "aria-label": placeholder });
  const norm = s => (s || "").replace(/[ًٌٍَُِّْـ]/g, "").replace(/[أإآ]/g, "ا").replace(/ة/g, "ه").replace(/ى/g, "ي").toLowerCase();
  const fill = () => {
    const nq = norm(q.value.trim());
    const list = users.filter(u => !chosen.has(u.id) && (!nq || norm(`${u.name} ${u.username || ""} ${u.unit || ""}`).includes(nq)));
    replace(sel, h("option", { value: "" }, list.length ? `— اختر (${list.length}) —` : "لا توجد نتائج"),
      ...list.slice(0, 200).map(u => h("option", { value: u.id }, `${u.name}${u.unit ? " — " + u.unit : ""}`)));
  };
  const draw = () => replace(chips, ...[...chosen.values()].map(u => h("span", { class: "chip" }, u.name,
    h("button", { type: "button", class: "chip-x", "aria-label": "إزالة", onclick: () => { chosen.delete(u.id); draw(); fill(); } }, "×"))));
  sel.addEventListener("change", () => { const u = users.find(x => x.id === sel.value); if (u) { chosen.set(u.id, u); q.value = ""; draw(); fill(); } });
  q.addEventListener("input", debounce(fill, 120));
  value.forEach(id => { const u = users.find(x => x.id === id); if (u) chosen.set(id, u); });
  fill(); draw();
  const el = h("div", { class: "col gap-6 people-picker" }, h("div", { class: "row gap-6" }, q, sel), chips);
  el.values = () => [...chosen.keys()];
  return el;
}
