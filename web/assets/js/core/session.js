// Current session (from /auth/me). UI uses it only to hide actions; the server enforces every rule.
import { api, setCsrf } from "./api.js";

export const session = { me: null };

export async function loadMe() {
  const me = await api.get("/auth/me");
  session.me = me;
  setCsrf(me.csrf_token, me.user && me.user.id);
  return me;
}
export function can(perm, unitId) {
  const m = session.me; if (!m) return false;
  const entries = m.permissions[perm]; if (!entries || !entries.length) return false;
  if (unitId === undefined) return true;
  return entries.some(e => e.scope === "global" || e.unit_id === unitId);
}
export const canAny = (...perms) => perms.some(p => can(p));
export const isGlobal = perm => !!(session.me && (session.me.permissions[perm] || []).some(e => e.scope === "global"));
export const uid = () => session.me && session.me.user.id;
