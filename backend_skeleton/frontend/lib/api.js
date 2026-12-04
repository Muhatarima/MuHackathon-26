const BASE = process.env.NEXT_PUBLIC_API || "http://localhost:8000";

export const ROLES = [
  { id: "sre-demo", label: "SRE" },
  { id: "platform-demo", label: "Platform engineer" },
  { id: "owner-demo", label: "Service owner" },
  { id: "manager-demo", label: "Manager" },
  { id: "auto-agent", label: "Agent" },
];

export async function api(path, { method = "GET", body, user } = {}) {
  try {
    const res = await fetch(BASE + path, {
      method,
      headers: {
        "Content-Type": "application/json",
        "X-User": user || "sre-demo",
      },
      body: body ? JSON.stringify(body) : undefined,
    });
    let data = null;
    try { data = await res.json(); } catch {}
    return { ok: res.ok, status: res.status, data };
  } catch (e) {
    return { ok: false, status: 0, data: { message: "Cannot reach the backend" } };
  }
}
