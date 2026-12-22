const BASE = import.meta.env.VITE_API_BASE || "";

async function request(path, options = {}) {
  const res = await fetch(BASE + path, options);
  const ct = res.headers.get("content-type") || "";
  if (!res.ok) {
    let detail = res.statusText;
    try {
      const body = await res.json();
      detail = body.detail || JSON.stringify(body);
    } catch {
      detail = await res.text();
    }
    throw new Error(detail);
  }
  if (ct.includes("application/json")) return res.json();
  return res;
}

export const api = {
  health: () => request("/api/health"),
  fields: () => request("/api/fields"),
  listDocuments: () => request("/api/documents"),
  getDocument: (id) => request(`/api/documents/${id}`),
  getResult: (id) => request(`/api/documents/${id}/result`),
  getJob: (id) => request(`/api/jobs/${id}`),
  getEvents: (id, after = 0) => request(`/api/jobs/${id}/events?after=${after}`),
  eventsUrl: (id, after = 0) => `${BASE}/api/jobs/${id}/events/stream?after=${after}`,
  upload: (files) => {
    const fd = new FormData();
    for (const f of files) fd.append("files", f);
    return request("/api/documents", { method: "POST", body: fd });
  },
  editField: (docId, fieldId, body) =>
    request(`/api/documents/${docId}/fields/${fieldId}`, {
      method: "PATCH",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body),
    }),
  retry: (docId) => request(`/api/documents/${docId}/retry`, { method: "POST" }),
  remove: (docId) => request(`/api/documents/${docId}`, { method: "DELETE" }),
  pageUrl: (docId, page) => `${BASE}/api/documents/${docId}/pages/${page}`,
  exportUrl: (docId, format) => `${BASE}/api/documents/${docId}/export?format=${format}`,
};

export function statusLabel(status) {
  return (
    {
      present: "Extracted",
      needs_review: "Review",
      not_found: "Not found",
      error: "Error",
      done: "Done",
      running: "Running",
      queued: "Queued",
      failed: "Failed",
    }[status] || status
  );
}
