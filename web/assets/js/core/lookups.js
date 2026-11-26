// Cached reference lists for pickers (cleared on reload).
import { api } from "./api.js";
const cache = {};
// Pick-lists are cached only until something changes: any successful create/update/delete clears them,
// so a user, unit or code created a moment ago appears everywhere at once.
if (typeof window !== "undefined") window.addEventListener("eims:mutated", () => { for (const k of Object.keys(cache)) delete cache[k]; });
const once = (k, fn) => (cache[k] ||= fn().catch(e => { delete cache[k]; throw e; }));
export const units = () => once("units", () => api.get("/directory/units"));
export const users = () => once("users", () => api.get("/directory/users", { limit: 200 }));
export const levels = () => once("levels", () => api.get("/confidentiality-levels"));
export const docTypes = () => once("types", () => api.get("/document-types"));
export const requestTypes = () => once("rtypes", () => api.get("/request-types"));
export const correspondents = () => once("corr", () => api.get("/registry/correspondents", { active: true }));
export const entities = () => once("ents", () => api.get("/registry/entities", { active: true }));
export const entityCategories = () => once("entcat", () => api.get("/registry/entity-categories"));
export const folders = () => once("folders", () => api.get("/registry/folders"));
export const categories = () => once("cats", () => api.get("/registry/categories"));
// folder tree flattened for a <select>, indented like the previous system ("↳ " per level)
export function folderOptions(list) {
  const kids = {};
  list.forEach(f => { (kids[f.parent_id || ""] ||= []).push(f); });
  const out = [];
  const walk = (pid, depth) => (kids[pid] || []).forEach(f => { out.push([f.id, `${"  ".repeat(depth)}${depth ? "↳ " : ""}${f.name}`]); walk(f.id, depth + 1); });
  walk("", 0);
  return out;
}
export const invalidate = k => { delete cache[k]; };
export const opt = (list, labelKey = "name", valueKey = "id") => list.map(x => [x[valueKey], x[labelKey]]);
