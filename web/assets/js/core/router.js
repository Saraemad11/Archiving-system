// Hash router: routes are "/path/:param" -> () => import(module). Modules export default async (params, query) => Node.
const routes = [];
export function route(pattern, loader, opts = {}) {
  const keys = [];
  const rx = new RegExp("^" + pattern.replace(/:[^/]+/g, m => { keys.push(m.slice(1)); return "([^/]+)"; }) + "/?$");
  routes.push({ pattern, rx, keys, loader, ...opts });
}
export function parse(hash = location.hash) {
  const raw = (hash || "#/").replace(/^#/, "") || "/";
  const [path, qs] = raw.split("?");
  const query = Object.fromEntries(new URLSearchParams(qs || ""));
  for (const r of routes) {
    const m = path.match(r.rx);
    if (m) return { route: r, params: Object.fromEntries(r.keys.map((k, i) => [k, decodeURIComponent(m[i + 1])])), query, path };
  }
  return { route: null, params: {}, query, path };
}
export function go(path) { if (location.hash !== "#" + path) location.hash = path; else window.dispatchEvent(new HashChangeEvent("hashchange")); }
export function setQuery(q) {
  const { path } = parse();
  const s = new URLSearchParams(Object.entries(q).filter(([, v]) => v !== undefined && v !== null && v !== "")).toString();
  history.replaceState(null, "", "#" + path + (s ? "?" + s : ""));
}
