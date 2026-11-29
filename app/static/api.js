/* 共用 API 封装 */
async function fetchJSON(url, options = {}) {
  const resp = await fetch(url, options);
  if (resp.status === 204) return null;
  let body = null;
  try { body = await resp.json(); } catch (e) { body = null; }
  if (!resp.ok) {
    const msg = (body && body.error && body.error.message) ? body.error.message : `HTTP ${resp.status}`;
    const err = new Error(msg);
    err.code = body && body.error ? body.error.code : "internal";
    err.status = resp.status;
    throw err;
  }
  return body;
}

function showBanner(el, message) {
  if (!el) return;
  el.textContent = message;
  el.classList.add("show");
}

function hideBanner(el) {
  if (el) el.classList.remove("show");
}

function queryParam(name) {
  return new URLSearchParams(window.location.search).get(name);
}

function esc(s) {
  return String(s == null ? "" : s).replace(/[&<>"']/g, (c) => ({
    "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;",
  }[c]));
}

function pageFileURL(fileId) {
  return "./api/library/pages/" + encodeURI(fileId);
}

function pageThumbURL(fileId) {
  return "./api/library/pages/" + encodeURI(fileId) + "/thumb";
}

function statusBadge(status) {
  const map = {
    FINISHED: "ok", SUCCESS: "ok",
    FAILED: "fail",
    RUNNING: "run", DOWNLOADING: "run",
  };
  return `<span class="badge ${map[status] || ""}">${esc(status)}</span>`;
}
