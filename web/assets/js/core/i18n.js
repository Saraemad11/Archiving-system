// Arabic is the primary language (RTL). English switches the WHOLE interface: direction becomes LTR and every
// Arabic UI string (labels, buttons, placeholders, tooltips, messages from the server) is replaced from the
// generated dictionary in i18n-en.js. Data people typed (subjects, names) is left as written.
let current = (() => { try { return localStorage.getItem("eims.lang"); } catch { return null; } })() || "ar";
let DICT = null;            // Arabic -> English (exact)
let PATTERNS = [];          // [{ re, out }] for strings with {0} placeholders
const AR = /[؀-ۿ]/;

export const lang = () => current;

export async function ensureDict() {
  if (current !== "en" || DICT) return;
  const mod = await import("./i18n-en.js");
  DICT = new Map();
  const pats = [];
  for (const [k, v] of Object.entries(mod.default)) {
    if (/\{\d+\}/.test(k)) {
      const src = k.trim().replace(/[.*+?^$()|[\]\\]/g, "\\$&").replace(/\\?\{(\d+)\\?\}/g, (_, n) => `(?<g${n}>.+?)`);
      try { pats.push({ re: new RegExp("^" + src + "$", "s"), out: v.trim(), weight: k.replace(/\{\d+\}/g, "").length }); } catch { /* skip */ }
    } else DICT.set(k.trim(), v.trim());
  }
  PATTERNS = pats.sort((a, b) => b.weight - a.weight);
}

function tr(s) {
  const key = s.trim();
  if (!key || !AR.test(key)) return null;
  const hit = DICT.get(key);
  if (hit !== undefined) return hit;
  for (const p of PATTERNS) {
    const m = p.re.exec(key);
    if (m) return p.out.replace(/\{(\d+)\}/g, (_, n) => { const g = m.groups[`g${n}`] || ""; return DICT.get(g.trim()) || g; });
  }
  // joined pieces ("الوارد — الإدارة", "a · b", "label: value")
  for (const sep of [" — ", " · ", " - ", "، ", ": ", " / ", " ← "]) {
    if (key.includes(sep)) {
      const parts = key.split(sep);
      const outp = parts.map(x => (AR.test(x) ? (tr(x) ?? x) : x));
      if (outp.some((x, i) => x !== parts[i])) return outp.join(sep === "، " ? ", " : sep === " ← " ? " → " : sep);
    }
  }
  return null;
}

export const t = s => (current === "ar" || !DICT ? s : (tr(s) ?? s));

const ATTRS = ["placeholder", "title", "aria-label", "alt"];
function translateEl(el) {
  for (const a of ATTRS) {
    const v = el.getAttribute && el.getAttribute(a);
    if (v && AR.test(v)) { const o = tr(v); if (o) el.setAttribute(a, o); }
  }
  if (el.tagName === "OPTGROUP" && AR.test(el.label)) { const o = tr(el.label); if (o) el.label = o; }
}
function translateText(node) {
  const v = node.nodeValue;
  if (!v || !AR.test(v)) return;
  const o = tr(v);
  if (o === null) return;
  const lead = v.match(/^\s*/)[0], trail = v.match(/\s*$/)[0];
  node.nodeValue = lead + o + trail;
}
export function translateTree(root) {
  if (current !== "en" || !DICT || !root) return;
  if (root.nodeType === 3) { translateText(root); return; }
  if (root.nodeType !== 1 && root.nodeType !== 11) return;
  if (root.nodeType === 1) translateEl(root);
  const w = document.createTreeWalker(root, NodeFilter.SHOW_ELEMENT | NodeFilter.SHOW_TEXT);
  for (let n = w.nextNode(); n; n = w.nextNode()) {
    if (n.nodeType === 3) {
      const p = n.parentNode;
      if (p && (p.closest && p.closest("[data-no-tr], textarea, script, style"))) continue;
      translateText(n);
    } else translateEl(n);
  }
}

let observer = null;
function watch() {
  if (observer || typeof MutationObserver === "undefined") return;
  observer = new MutationObserver(muts => {
    if (current !== "en" || !DICT) return;
    for (const m of muts) {
      if (m.type === "characterData") translateText(m.target);
      else if (m.type === "attributes") translateEl(m.target);
      else m.addedNodes.forEach(translateTree);
    }
  });
  observer.observe(document.documentElement, { childList: true, subtree: true, characterData: true, attributes: true, attributeFilter: ATTRS });
}

export async function setLang(l) {
  current = l;
  try { localStorage.setItem("eims.lang", l); } catch { /* storage may be unavailable */ }
  document.documentElement.lang = l;
  document.documentElement.dir = l === "ar" ? "rtl" : "ltr";
  if (l === "en") { await ensureDict(); watch(); translateTree(document.body); if (document.title && AR.test(document.title)) document.title = tr(document.title) || document.title; }
}
document.documentElement.lang = current;
document.documentElement.dir = current === "ar" ? "rtl" : "ltr";
if (current === "en") ensureDict().then(() => { watch(); translateTree(document.body); });
