// API client: same-origin cookie session + per-session CSRF header. All authorization is enforced by the server.
const BASE = "/api/v1";
let csrf = null;
let currentUid = null;
const listeners = { unauthorized: [], sessionChanged: [] };

export function setCsrf(t, uid) { csrf = t; if (uid !== undefined) currentUid = uid; }
export function onUnauthorized(fn) { listeners.unauthorized.push(fn); }
// Another account signed in from another tab of this browser (the session cookie is shared by all tabs).
export function onSessionChanged(fn) { listeners.sessionChanged.push(fn); }

// The CSRF token belongs to the session. When the server rejects it, find out why instead of failing:
//   same user, token refreshed (e.g. re-login in another tab) -> take the new token and retry once;
//   a different user is now signed in -> never replay the action under that account; tell the page;
//   no session -> normal "signed out" handling.
async function recoverCsrf() {
  const res = await fetch(BASE + "/auth/me", { headers: { Accept: "application/json" }, credentials: "same-origin" });
  if (res.status === 401) return "lost";
  if (!res.ok) return "fail";
  const me = await safeJson(res);
  if (!me || !me.user) return "fail";
  if (!currentUid || me.user.id !== currentUid) { listeners.sessionChanged.forEach(f => f(me)); return "changed"; }  // never replay without knowing it is the same user
  csrf = me.csrf_token;
  return "retry";
}

export class ApiError extends Error {
  constructor(status, body) {
    const e = (body && body.error) || {};
    super(e.message || `خطأ (${status})`);
    this.status = status; this.code = e.code; this.details = e.details;
  }
}

async function request(method, path, opts = {}, retried = false) {
  const { json, form, query, raw } = opts;
  let url = path.startsWith("http") ? path : BASE + path;
  if (query) {
    const q = new URLSearchParams();
    for (const [k, v] of Object.entries(query)) if (v !== undefined && v !== null && v !== "") q.set(k, v);
    const s = q.toString(); if (s) url += (url.includes("?") ? "&" : "?") + s;
  }
  const headers = { Accept: "application/json" };
  if (method !== "GET" && csrf) headers["X-CSRF-Token"] = csrf;
  let body;
  if (json !== undefined) { headers["Content-Type"] = "application/json"; body = JSON.stringify(json); }
  else if (form) body = form;
  const res = await fetch(url, { method, headers, body, credentials: "same-origin" });
  if (res.status === 403 && method !== "GET" && !retried && !path.startsWith("/auth/login")) {
    const peek = await res.clone().json().catch(() => null);
    if (peek && peek.error && peek.error.code === "csrf_failed") {
      const r = await recoverCsrf();
      if (r === "retry") return request(method, path, opts, true);
      if (r === "lost") { const e = new ApiError(401, { error: { message: "انتهت الجلسة، يرجى تسجيل الدخول مجددًا", code: "session_expired" } }); listeners.unauthorized.forEach(f => f(e)); throw e; }
      if (r === "changed") throw new ApiError(409, { error: { message: "تم تسجيل الدخول بحساب آخر في نافذة أخرى من هذا المتصفح — لم يُنفَّذ الإجراء. أعد تحميل الصفحة للمتابعة بالحساب الحالي.", code: "session_changed" } });
    }
  }
  if (raw) { if (!res.ok) throw new ApiError(res.status, await safeJson(res)); return res; }
  const data = res.status === 204 ? null : await safeJson(res);
  if (!res.ok) {
    const err = new ApiError(res.status, data);
    // A wrong password / MFA code (401 from /auth/*) is a form error, not a lost session.
    if (res.status === 401 && !path.startsWith("/auth/") && !path.startsWith("/public")) listeners.unauthorized.forEach(f => f(err));
    throw err;
  }
  // any successful change may affect cached pick-lists (users, units, codes…): tell them to refresh
  if (method !== "GET" && typeof window !== "undefined") window.dispatchEvent(new Event("eims:mutated"));
  return data;
}
async function safeJson(res) { try { return await res.json(); } catch { return null; } }

export const api = {
  get: (p, query) => request("GET", p, { query }),
  post: (p, json) => request("POST", p, { json: json ?? {} }),
  put: (p, json) => request("PUT", p, { json }),
  patch: (p, json) => request("PATCH", p, { json }),
  del: (p) => request("DELETE", p),
  upload: (p, fields, files) => {
    const fd = new FormData();
    for (const [k, v] of Object.entries(fields || {})) {
      if (v === undefined || v === null || v === "") continue;
      if (Array.isArray(v)) { v.forEach(x => fd.append(k, x)); continue; }  // repeated field = list on the server
      fd.append(k, typeof v === "boolean" ? String(v) : v);
    }
    for (const [k, v] of Object.entries(files || {})) {
      if (!v) continue;
      (Array.isArray(v) ? v : [v]).forEach(f => fd.append(k, f, f.name));
    }
    return request("POST", p, { form: fd });
  },
  raw: (p, query) => request("GET", p, { raw: true, query }),
  // Multipart upload with progress callback (0..1), via XHR (fetch has no upload progress).
  uploadProgress: (p, fields, files, onProgress, retried = false) => new Promise((resolve, reject) => {
    const fd = new FormData();
    for (const [k, v] of Object.entries(fields || {})) if (v !== undefined && v !== null && v !== "") fd.append(k, typeof v === "boolean" ? String(v) : v);
    for (const [k, v] of Object.entries(files || {})) (Array.isArray(v) ? v : [v]).filter(Boolean).forEach(f => fd.append(k, f, f.name));
    const xhr = new XMLHttpRequest();
    xhr.open("POST", BASE + p);
    if (csrf) xhr.setRequestHeader("X-CSRF-Token", csrf);
    xhr.setRequestHeader("Accept", "application/json");
    xhr.upload.onprogress = e => { if (e.lengthComputable && onProgress) onProgress(e.loaded / e.total); };
    xhr.onload = () => {
      let data = null; try { data = JSON.parse(xhr.responseText); } catch { /* empty */ }
      if (xhr.status >= 200 && xhr.status < 300) resolve(data);
      else if (xhr.status === 403 && !retried && data && data.error && data.error.code === "csrf_failed") {
        recoverCsrf().then(r => {
          if (r === "retry") api.uploadProgress(p, fields, files, onProgress, true).then(resolve, reject);
          else reject(new ApiError(r === "changed" ? 409 : 401, { error: { message: r === "changed" ? "تم تسجيل الدخول بحساب آخر في نافذة أخرى — لم يُنفَّذ الرفع." : "انتهت الجلسة، يرجى تسجيل الدخول مجددًا" } }));
        }, reject);
      } else { const err = new ApiError(xhr.status, data); if (xhr.status === 401) listeners.unauthorized.forEach(f => f(err)); reject(err); }
    };
    xhr.onerror = () => reject(new ApiError(0, { error: { message: "تعذر الاتصال بالخادم — يمكن إعادة المحاولة بأمان" } }));
    xhr.send(fd);
  }),
};
