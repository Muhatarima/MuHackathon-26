"use client";

import { useCallback, useEffect, useState } from "react";
import { DEMO_USERS, ops, post } from "@/lib/ops";

const SEV = { "SEV-1": "bg-red-600", "SEV-2": "bg-orange-500", "SEV-3": "bg-yellow-500", UNATTRIBUTED: "bg-gray-500" };

function Btn({ onClick, children, busy }) {
  return (
    <button disabled={busy} onClick={onClick} className="border px-3 py-1 rounded disabled:opacity-50">{children}</button>
  );
}

export default function Incidents() {
  const [user, setUser] = useState("sre-demo");
  const [list, setList] = useState([]);
  const [sel, setSel] = useState("INC-A");
  const [inc, setInc] = useState(null);
  const [err, setErr] = useState(null);
  const [busy, setBusy] = useState(false);

  const loadList = useCallback(async () => setList(await ops("/incidents", user)), [user]);
  const loadOne = useCallback(async () => setInc(await ops(`/incidents/${sel}`, user)), [user, sel]);
  const refresh = useCallback(async () => {
    try { await Promise.all([loadList(), loadOne()]); } catch (e) { setErr(e); }
  }, [loadList, loadOne]);

  useEffect(() => {
    let live = true;
    Promise.all([ops("/incidents", user), ops(`/incidents/${sel}`, user)])
      .then(([l, i]) => { if (live) { setList(l); setInc(i); } })
      .catch((e) => { if (live) setErr(e); });
    return () => { live = false; };
  }, [user, sel]);

  async function run(fn) {
    setBusy(true); setErr(null);
    try { await fn(); } catch (e) { setErr(e); }
    await refresh();
    setBusy(false);
  }

  const base = `/incidents/${sel}`;
  const plan = inc?.plans?.[inc.plans.length - 1];
  const act = plan?.actions?.[0];
  const cause = inc?.proposed_cause;

  const analyse = () => run(() => post(`${base}/analysis`, user === "auto-agent" ? user : "auto-agent"));
  const accept = () => run(() => post(`${base}/attribution/accept`, user));
  const makePlan = () => run(() => post(`${base}/plans`, "auto-agent"));
  const decide = (decision) => run(() => post(`${base}/approvals`, user, { plan_id: plan.plan_id || plan.id, decision }));
  const execute = () => run(() => post(`${base}/actions`, "auto-agent", {
    plan_id: plan.id, action_id: act.action_id, action: act.action, target: act.target,
    idempotency_key: `${sel}-${plan.id}`,
  }));
  const verify = () => run(() => post(`${base}/verification`, "auto-agent"));
  const close = () => run(() => post(`${base}/closure`, user));
  const reset = () => run(() => post("/admin/reset", user));

  return (
    <main className="p-6 max-w-4xl mx-auto space-y-5">
      <div className="flex items-center gap-3">
        <h1 className="font-bold text-xl flex-1">Incidents</h1>
        <label className="text-sm">Acting as{" "}
          <select className="border p-1" value={user} onChange={(e) => setUser(e.target.value)}>
            {DEMO_USERS.map((u) => <option key={u.id} value={u.id}>{u.label}</option>)}
          </select>
        </label>
        <Btn busy={busy} onClick={reset}>Reset demo</Btn>
      </div>

      {err && (
        <div className="border border-red-600 text-red-700 p-3 rounded">
          <b>{err.code || "Error"}:</b> {err.message}
          {err.detail && <div className="text-sm">{err.detail}</div>}
        </div>
      )}

      <div className="flex gap-2 flex-wrap">
        {list.map((i) => (
          <button key={i.id} onClick={() => setSel(i.id)}
            className={`border px-3 py-1 rounded ${sel === i.id ? "bg-black text-white" : ""}`}>
            {i.scenario} <span className="text-xs opacity-70">{i.status}</span>
          </button>
        ))}
      </div>

      {inc && (
        <>
          <section className="space-y-1">
            <h2 className="font-bold">{inc.id}: {inc.summary}</h2>
            <div className="flex gap-4 items-center text-sm">
              <span className={`text-white px-2 rounded ${SEV[inc.severity] || "bg-gray-400"}`}>{inc.severity || "unassessed"}</span>
              <span>Status: <b>{inc.status}</b></span>
              <span>Error rate: <b>{(inc.error_rate * 100).toFixed(1)}%</b></span>
              <span>Burn rate: <b>{inc.burn_rate}x</b></span>
            </div>
            {inc.severity_reason && <p className="text-sm opacity-80">{inc.severity_reason}</p>}
          </section>

          <section className="space-y-2">
            <h2 className="font-bold">Suspected cause</h2>
            {cause ? (
              <div className="text-sm border p-3 rounded space-y-1">
                <div><b>{cause.object_kind}/{cause.object_name}</b> {cause.field}: {cause.previous_value} → {cause.current_value}</div>
                <div>Commit {cause.change_event}. Evidence: {Object.values(cause.evidence || {}).join(", ")}</div>
                <ul className="list-disc pl-5">{(cause.reasons || []).map((r) => <li key={r}>{r}</li>)}</ul>
              </div>
            ) : <p className="text-sm opacity-70">{inc.analysis ? "No suspect has enough evidence." : "Not analysed yet."}</p>}
            <div className="flex gap-2">
              {inc.status === "ATTRIBUTING" && !inc.analysis && <Btn busy={busy} onClick={analyse}>Run analysis</Btn>}
              {inc.status === "ATTRIBUTING" && inc.analysis && <Btn busy={busy} onClick={accept}>Accept cause</Btn>}
            </div>
          </section>

          <section className="space-y-2">
            <h2 className="font-bold">Plan</h2>
            {act ? (
              <div className="text-sm border p-3 rounded space-y-1">
                <div><b>{act.action}</b> {act.target}</div>
                {(act.requires_approval || act.blocked) && (
                  <div className="text-orange-700">Warning: {act.reason}</div>
                )}
                <div>Approval state: {plan.approval_state}</div>
              </div>
            ) : <p className="text-sm opacity-70">No plan yet.</p>}
            <div className="flex gap-2">
              {["ATTRIBUTED", "PLANNING"].includes(inc.status) && <Btn busy={busy} onClick={makePlan}>Create plan</Btn>}
              {inc.status === "AWAITING_APPROVAL" && <>
                <Btn busy={busy} onClick={() => decide("approve")}>Approve</Btn>
                <Btn busy={busy} onClick={() => decide("reject")}>Reject</Btn>
                <Btn busy={busy} onClick={() => decide("escalate")}>Escalate</Btn>
              </>}
              {inc.status === "EXECUTING" && <Btn busy={busy} onClick={execute}>Execute (agent)</Btn>}
              {inc.status === "VERIFYING" && <Btn busy={busy} onClick={verify}>Verify recovery</Btn>}
              {inc.verified === 1 && inc.status === "VERIFYING" && <Btn busy={busy} onClick={close}>Close incident</Btn>}
            </div>
          </section>

          <section className="space-y-1">
            <h2 className="font-bold">Timeline</h2>
            <ol className="text-sm border-l pl-4 space-y-1">
              {inc.history.map((h) => (
                <li key={h.id}><b>{h.event_type}</b> by {h.actor} ({h.role}) <span className="opacity-70">{h.note}</span></li>
              ))}
            </ol>
          </section>
        </>
      )}
    </main>
  );
}
