"use client";
import { useCallback, useEffect, useState } from "react";
import { api, ROLES } from "@/lib/api";

const ROLE_NAME = { "sre-demo": "sre", "platform-demo": "platform", "owner-demo": "owner", "manager-demo": "manager", "auto-agent": "agent" };
const ALLOWED = {
  analysis: ["sre", "platform", "agent"],
  accept: ["sre", "platform", "owner"],
  plan: ["sre", "platform", "agent"],
  approve: ["platform"],
  execute: ["sre", "platform", "agent"],
  verify: ["sre", "platform", "agent"],
  close: ["sre"],
  reset: ["platform"],
};
const WHO = {
  analysis: "SRE, platform engineer or agent",
  accept: "SRE, platform engineer or service owner",
  plan: "SRE, platform engineer or agent",
  approve: "a platform engineer",
  execute: "SRE, platform engineer or agent",
  verify: "SRE, platform engineer or agent",
  close: "an SRE",
  reset: "a platform engineer",
};
const SEV = { "SEV-1": "bg-red-100 text-red-800", "SEV-2": "bg-orange-100 text-orange-800", "SEV-3": "bg-yellow-100 text-yellow-800" };
const pct = (n) => (typeof n === "number" ? (n * 100).toFixed(2) + "%" : "-");

function Badge({ children, cls = "bg-gray-100 text-gray-800" }) {
  return <span className={"inline-block rounded px-2 py-0.5 text-xs font-medium " + cls}>{children}</span>;
}
function Card({ title, children }) {
  return (
    <section className="border rounded-lg p-4 mb-4 bg-white">
      <h2 className="text-sm font-semibold text-gray-700 mb-3">{title}</h2>
      {children}
    </section>
  );
}

export default function Home() {
  const [role, setRole] = useState(ROLES[0].id);
  const [list, setList] = useState([]);
  const [sel, setSel] = useState("INC-A");
  const [inc, setInc] = useState(null);
  const [ind, setInd] = useState(null);
  const [sus, setSus] = useState([]);
  const [ai, setAi] = useState(null);
  const [note, setNote] = useState(null);
  const [busy, setBusy] = useState(false);
  const rn = ROLE_NAME[role];

  const load = useCallback(async () => {
    const l = await api("/incidents", { user: role });
    if (!l.ok) { setNote({ bad: true, text: l.data?.message || "Could not load incidents" }); return; }
    setList(l.data);
    const d = await api("/incidents/" + sel, { user: role });
    if (d.ok) setInc(d.data);
    const i = await api("/incidents/" + sel + "/indicator", { user: role });
    setInd(i.ok ? (i.data.indicator || i.data) : null);
    const s = await api("/incidents/" + sel + "/suspects", { user: role });
    setSus(s.ok && Array.isArray(s.data) ? s.data : []);
    const a = await api("/incidents/" + sel + "/ai-analysis", { user: role });
    setAi(a.ok ? a.data : null);
  }, [role, sel]);

  useEffect(() => { load(); }, [load]);

  async function run(label, path, body, method = "POST") {
    setBusy(true);
    const r = await api(path, { method, body: body || {}, user: role });
    setBusy(false);
    if (r.ok) setNote({ bad: false, text: label + " done" });
    else {
      const d = r.data || {};
      const detail = typeof d.detail === "string" ? " " + d.detail : "";
      setNote({ bad: true, text: (d.message || "Request failed (" + r.status + ")") + detail });
    }
    await load();
  }

  const status = inc?.status;
  const plan = inc?.plans?.length ? inc.plans[inc.plans.length - 1] : null;
  const action = plan?.actions?.[0];
  const base = "/incidents/" + sel;

  const steps = [
    { k: "analysis", label: "Run analysis", ready: status === "ATTRIBUTING" && !inc?.proposed_cause, why: "Available while the incident is ATTRIBUTING", go: () => run("Analysis", base + "/analysis") },
    { k: "accept", label: "Accept cause", ready: status === "ATTRIBUTING" && !!inc?.proposed_cause, why: "Run the analysis first", go: () => run("Cause accepted", base + "/attribution/accept") },
    { k: "plan", label: "Create plan", ready: status === "ATTRIBUTED" || status === "PLANNING", why: "Accept a cause first", go: () => run("Plan", base + "/plans", { note: "" }) },
    { k: "approve", label: "Approve", ready: status === "AWAITING_APPROVAL", why: "Only needed when the plan requires approval", go: () => run("Approval", base + "/approvals", { plan_id: plan.id, decision: "approve", reason: "approved from dashboard" }) },
    { k: "execute", label: "Execute", ready: status === "EXECUTING" && !!action, why: "Needs an approved plan", go: () => run("Action", base + "/actions", { plan_id: plan.id, action_id: action.action_id, action: action.action, target: action.target, idempotency_key: plan.id + "-" + action.action_id }) },
    { k: "verify", label: "Verify", ready: status === "VERIFYING" && !inc?.verified, why: "Execute the action first", go: () => run("Verification", base + "/verification", {}) },
    { k: "close", label: "Close incident", ready: !!inc?.verified && status !== "RESOLVED", why: "Verification must pass first", go: () => run("Incident closed", base + "/closure", {}) },
  ];

  return (
    <main className="min-h-screen bg-gray-50 text-gray-900">
      <header className="flex flex-wrap items-center justify-between gap-3 border-b bg-white px-6 py-3">
        <h1 className="text-lg font-semibold">CHA-BAGAN OPS AI</h1>
        <div className="flex items-center gap-3">
          <label className="text-sm text-gray-600" htmlFor="role">Acting as</label>
          <select id="role" value={role} onChange={(e) => { setRole(e.target.value); setNote(null); }} className="border rounded px-2 py-1 text-sm">
            {ROLES.map((r) => <option key={r.id} value={r.id}>{r.label}</option>)}
          </select>
          <button
            disabled={!ALLOWED.reset.includes(rn) || busy}
            title={ALLOWED.reset.includes(rn) ? "Reset all incidents to the start" : "Only " + WHO.reset + " can reset the demo"}
            onClick={() => run("Reset", "/admin/reset")}
            className="border rounded px-3 py-1 text-sm disabled:opacity-40"
          >Reset demo</button>
        </div>
      </header>

      {note && (
        <div className={"mx-6 mt-4 rounded border px-3 py-2 text-sm " + (note.bad ? "border-red-300 bg-red-50 text-red-800" : "border-green-300 bg-green-50 text-green-800")}>
          {note.text}
        </div>
      )}

      <div className="grid gap-6 p-6 lg:grid-cols-[320px_1fr]">
        <aside>
          <h2 className="text-sm font-semibold text-gray-700 mb-2">Incidents</h2>
          {list.length === 0 && <p className="text-sm text-gray-500">No incidents to show.</p>}
          <ul className="space-y-2">
            {list.map((i) => (
              <li key={i.id}>
                <button onClick={() => setSel(i.id)} className={"w-full text-left border rounded-lg p-3 bg-white " + (i.id === sel ? "border-teal-600 ring-1 ring-teal-600" : "")}>
                  <div className="flex items-center justify-between">
                    <span className="font-medium text-sm">{i.id}</span>
                    <Badge cls={SEV[i.severity]}>{i.severity}</Badge>
                  </div>
                  <p className="text-xs text-gray-600 mt-1 break-words">{i.summary}</p>
                  <div className="mt-2"><Badge>{i.status}</Badge></div>
                </button>
              </li>
            ))}
          </ul>
        </aside>

        <div>
          {!inc && <p className="text-sm text-gray-500">No incident selected. Choose one from the list.</p>}
          {inc && (
            <>
              <Card title={inc.id + " - scenario " + inc.scenario}>
                <p className="text-sm break-words mb-2">{inc.summary}</p>
                <div className="flex flex-wrap gap-2 items-center">
                  <Badge cls={SEV[inc.severity]}>{inc.severity}</Badge>
                  <Badge>{inc.status}</Badge>
                  <span className="text-xs text-gray-600">Error rate {pct(ind?.error_rate)} | Burn rate {typeof ind?.burn_rate === "number" ? ind.burn_rate.toFixed(1) + "x" : "-"} | Budget used {pct(inc.error_budget_consumed)}</span>
                </div>
                {inc.severity_reason && <p className="text-xs text-gray-600 mt-2">{inc.severity_reason}</p>}
              </Card>

              <Card title="Actions">
                <div className="flex flex-wrap gap-2">
                  {steps.map((s) => {
                    const roleOk = ALLOWED[s.k].includes(rn);
                    const on = roleOk && s.ready && !busy;
                    return (
                      <button key={s.k} disabled={!on} onClick={s.go}
                        title={!roleOk ? "Only " + WHO[s.k] + " can do this" : !s.ready ? s.why : s.label}
                        className="rounded border px-3 py-1.5 text-sm bg-teal-700 text-white disabled:bg-gray-100 disabled:text-gray-400">
                        {s.label}
                      </button>
                    );
                  })}
                  {status === "AWAITING_APPROVAL" && (
                    <button disabled={!ALLOWED.approve.includes(rn) || busy}
                      title={ALLOWED.approve.includes(rn) ? "Reject this plan" : "Only " + WHO.approve + " can do this"}
                      onClick={() => run("Rejection", base + "/approvals", { plan_id: plan.id, decision: "reject", reason: "rejected from dashboard" })}
                      className="rounded border px-3 py-1.5 text-sm disabled:opacity-40">Reject</button>
                  )}
                </div>
              </Card>

              <Card title="Suspects (ranked)">
                {sus.length === 0 ? <p className="text-sm text-gray-500">No suspects.</p> : (
                  <ul className="space-y-2">
                    {sus.slice(0, 2).map((s, i) => (
                      <li key={i} className="border rounded p-2 text-sm">
                        <div className="flex justify-between">
                          <span className="font-medium break-all">{s.change?.id} - {s.change?.object_name}</span>
                          <Badge cls="bg-teal-100 text-teal-800">score {s.score}</Badge>
                        </div>
                        <p className="text-xs text-gray-600 break-words">{s.change?.field}: {s.change?.previous_value} to {s.change?.current_value}</p>
                        <p className="text-xs text-gray-500">{(s.reasons || []).join("; ")}</p>
                      </li>
                    ))}
                  </ul>
                )}
              </Card>

              {ai?.findings?.narrative && (
                <Card title="AI analysis">
                  <p className="text-sm break-words">{ai.findings.narrative}</p>
                  <div className="mt-2 flex flex-wrap gap-2">
                    {(ai.findings.change_assessments || []).map((a) => (
                      <Badge key={a.change_id} cls="bg-teal-100 text-teal-800">{a.change_id}: {a.support}</Badge>
                    ))}
                  </div>
                  <p className="text-xs text-gray-500 mt-2">{ai.model}</p>
                </Card>
              )}

              {plan && action && (
                <Card title={"Plan " + plan.id}>
                  <p className="text-sm">{action.action} on <span className="break-all">{action.target}</span></p>
                  <p className="text-xs text-gray-600 mt-1">Safety check: {action.guard}. {action.reason}</p>
                  <div className="mt-2 flex gap-2">
                    <Badge cls={action.blocked ? "bg-red-100 text-red-800" : action.requires_approval ? "bg-orange-100 text-orange-800" : "bg-green-100 text-green-800"}>
                      {action.blocked ? "blocked" : action.requires_approval ? "needs approval" : "allowed"}
                    </Badge>
                    <Badge>{plan.approval_state}</Badge>
                  </div>
                </Card>
              )}

              <Card title="History">
                {(inc.history || []).length === 0 ? <p className="text-sm text-gray-500">No events yet.</p> : (
                  <ol className="space-y-2">
                    {inc.history.map((h) => (
                      <li key={h.id} className="text-sm border-l-2 border-teal-600 pl-3">
                        <div className="flex flex-wrap gap-x-2 items-baseline">
                          <span className="font-medium">{h.event_type.replaceAll("_", " ")}</span>
                          <span className="text-xs text-gray-500">{h.actor} ({h.role})</span>
                        </div>
                        <p className="text-xs text-gray-600 break-words">{h.note}</p>
                      </li>
                    ))}
                  </ol>
                )}
              </Card>
            </>
          )}
        </div>
      </div>
    </main>
  );
}
