export const API_BASE = `http://${window.location.hostname}:5001`;

// sessionStorage (not localStorage) is the point -- isolated per tab/
// window even for the same origin (confirmed browser behavior), so
// "New Window" genuinely gets its own id, matching the backend's own
// per-session model state (see server.py's _sessions): a different model
// loaded in a new tab no longer invalidates the original tab's node ids.
// A plain page reload keeps the same id (sessionStorage survives reload,
// just not new tabs).
function sessionId() {
  let id = sessionStorage.getItem('kkitSessionId');
  if (!id) {
    id = crypto.randomUUID();
    sessionStorage.setItem('kkitSessionId', id);
  }
  return id;
}

export function apiFetch(path, options = {}) {
  return fetch(`${API_BASE}${path}`, {
    ...options,
    headers: { ...options.headers, 'X-Session-Id': sessionId() },
  });
}
