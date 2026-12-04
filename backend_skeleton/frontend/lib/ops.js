// Client for the incident API. Demo identity is the X-User header.
const API_URL = process.env.NEXT_PUBLIC_API_URL || "http://localhost:8000";

export const DEMO_USERS = [
  { id: "sre-demo", label: "SRE" },
  { id: "platform-demo", label: "Platform engineer" },
  { id: "owner-demo", label: "Service owner" },
  { id: "manager-demo", label: "Manager" },
  { id: "auto-agent", label: "Agent" },
];

// Which API instance served the last request (from the X-Instance header set by the backend).
export const served = { by: null };

export async function ops(path, user, options = {}) {
  const res = await fetch(`${API_URL}${path}`, {
    ...options,
    headers: { "Content-Type": "application/json", "X-User": user, ...(options.headers || {}) },
  });
  served.by = res.headers.get("X-Instance") || served.by;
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

// The API stores UTC; operators read UTC+6 (Asia/Dhaka has no daylight saving).
export function fmtTime(iso) {
  if (!iso) return "";
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return iso;
  const t = new Intl.DateTimeFormat("en-GB", {
    timeZone: "Asia/Dhaka", year: "numeric", month: "2-digit", day: "2-digit",
    hour: "2-digit", minute: "2-digit", second: "2-digit", hour12: false,
  }).format(d);
  return `${t} UTC+6`;
}

export const pct = (x) => `${(x * 100).toFixed(1)}%`;
