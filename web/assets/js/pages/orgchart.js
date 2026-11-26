// Hierarchical org chart: the top of the structure in the middle, each level branching below it with connectors.
// Drag to move, zoom in/out/fit, expand/collapse branches, search highlights and brings the match into view.
import { h, icon } from "../core/ui.js";

const countAll = n => (n.children || []).reduce((a, c) => a + 1 + countAll(c), 0);

export function orgChart(roots, { card, collapsed = new Set(), onToggle, filtering = false, label = "الهيكل", legend = true } = {}) {
  const viewport = h("div", { class: "oc-viewport", dir: "ltr", tabindex: "0", "aria-label": label });
  const canvas = h("div", { class: "oc-canvas" });
  let scale = 1;
  const node = (n, depth) => {
    const kids = n.children || [];
    const open = filtering || !collapsed.has(n.id);
    const tg = kids.length ? h("button", { type: "button", class: ["oc-tg", !open && "closed"], title: open ? "طي الفرع" : "إظهار الفرع",
      "aria-expanded": String(open), onclick: e => { e.stopPropagation(); onToggle && onToggle(n.id); } },
      open ? "−" : `+${countAll(n)}`) : null;
    const c = card(n, depth);
    c.classList.add("oc-card");
    c.style.setProperty("--d", Math.min(depth, 6));
    if (n._hit) c.classList.add("hit");
    // children are laid out left-to-right in the DOM; reversed so the first unit sits on the right (Arabic reading order)
    return h("li", null, h("div", { class: "oc-item", dir: "rtl" }, c, tg),
      open && kids.length ? h("ul", null, [...kids].reverse().map(k => node(k, depth + 1))) : null);
  };
  const tree = h("ul", { class: ["oc", filtering && "filtering"] }, [...roots].reverse().map(r => node(r, 0)));
  canvas.append(tree);
  viewport.append(canvas);

  const pct = h("span", { class: "oc-pct" }, "100%");
  const apply = () => { canvas.style.zoom = scale; pct.textContent = Math.round(scale * 100) + "%"; };
  const center = () => { viewport.scrollLeft = Math.max(0, (viewport.scrollWidth - viewport.clientWidth) / 2); };
  const zoomBy = f => { const cx = viewport.scrollLeft + viewport.clientWidth / 2, ratio = cx / Math.max(1, viewport.scrollWidth);
    scale = Math.min(1.6, Math.max(0.35, +(scale * f).toFixed(2))); apply();
    viewport.scrollLeft = ratio * viewport.scrollWidth - viewport.clientWidth / 2; };
  const fit = () => {
    scale = 1; apply();
    const w = tree.scrollWidth + 48;
    scale = Math.max(0.35, Math.min(1, (viewport.clientWidth - 8) / w));
    apply(); requestAnimationFrame(center);
  };
  const bar = h("div", { class: "oc-tools no-print", dir: "rtl" },
    h("button", { type: "button", class: "icon-btn sm", title: "تكبير", onclick: () => zoomBy(1.15) }, "+"),
    pct,
    h("button", { type: "button", class: "icon-btn sm", title: "تصغير", onclick: () => zoomBy(1 / 1.15) }, "−"),
    h("button", { type: "button", class: "btn small ghost", onclick: fit }, icon("layers"), "ملاءمة الشاشة"),
    h("button", { type: "button", class: "btn small ghost", onclick: () => { scale = 1; apply(); center(); } }, "الحجم الطبيعي"),
    legend ? h("div", { class: "oc-legend" }, [["gov", "الحوكمة"], ["com", "اللجان"], ["exec", "التنفيذي والأمانة"], ["dept", "القطاعات والإدارات"], ["unit", "الوحدات والأقسام"]]
      .map(([k, l]) => h("span", null, h("i", { class: "t-" + k }), l))) : null,
    h("span", { class: "oc-hint" }, "اسحب للتنقل · Ctrl + العجلة للتكبير"));

  // drag the background to move around; Ctrl + wheel zooms
  let drag = null;
  viewport.addEventListener("pointerdown", e => {
    if (e.button !== 0 || e.target.closest(".oc-card, .oc-tg, button, a")) return;
    drag = { x: e.clientX, y: e.clientY, l: viewport.scrollLeft, t: viewport.scrollTop };
    viewport.classList.add("dragging"); viewport.setPointerCapture(e.pointerId);
  });
  viewport.addEventListener("pointermove", e => { if (!drag) return; viewport.scrollLeft = drag.l - (e.clientX - drag.x); viewport.scrollTop = drag.t - (e.clientY - drag.y); });
  const end = () => { drag = null; viewport.classList.remove("dragging"); };
  viewport.addEventListener("pointerup", end); viewport.addEventListener("pointercancel", end);
  viewport.addEventListener("wheel", e => { if (!e.ctrlKey) return; e.preventDefault(); zoomBy(e.deltaY < 0 ? 1.1 : 1 / 1.1); }, { passive: false });

  // first paint: fit wide structures, otherwise centre; bring the first search match into view
  const ro = new ResizeObserver(() => {
    if (!viewport.isConnected || !viewport.clientWidth) return;
    ro.disconnect();
    if (tree.scrollWidth + 48 > viewport.clientWidth) fit(); else center();
    const hit = canvas.querySelector(".oc-card.hit");
    if (hit) setTimeout(() => hit.scrollIntoView({ block: "center", inline: "center", behavior: "smooth" }), 120);
  });
  ro.observe(viewport);
  return h("div", { class: "oc-wrap" }, bar, viewport);
}

// visual tone per unit type (governance at the top, executive, departments, units)
export const TYPE_TONE = { general_assembly: "gov", board: "gov", board_committee: "com", committee: "com", executive_office: "exec",
  secretariat: "exec", sector: "dept", department: "dept", unit: "unit", section: "unit", other: "other" };
export const TYPE_IC = { general_assembly: "users", board: "users", board_committee: "flow", committee: "flow", executive_office: "stamp",
  secretariat: "stamp", sector: "layers", department: "org", unit: "org", section: "org", other: "org" };
