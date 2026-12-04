// Client for the incident API. Demo identity is the X-User header (Clerk is not wired to the backend yet).
const API_URL = process.env.NEXT_PUBLIC_API_URL || "http://localhost:8000";

export const DEMO_USERS = [
  { id: "sre-demo", label: "SRE" },
  { id: "platform-demo", label: "Platform engineer" },
  { id: "owner-demo", label: "Service owner" },
  { id: "manager-demo", label: "Manager" },
  { id: "auto-agent", label: "Agent" },
];

export async function ops(path, user, options = {}) {
  const res = await fetch(`${API_URL}${path}`, {
    ...options,
    headers: { "Content-Type": "application/json", "X-User": user, ...(options.headers || {}) },
  });
  const body = await res.json().catch(() => ({}));
  if (!res.ok) {
    const e = new Error(body.message || `Request failed: ${res.status}`);
    e.detail = body.detail;
    e.code = body.error;
    throw e;
  }
  return body;
}

export const post = (path, user, body = {}) =>
  ops(path, user, { method: "POST", body: JSON.stringify(body) });
