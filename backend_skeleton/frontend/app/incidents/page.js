"use client";

import { useCallback, useEffect, useState } from "react";
import { DEMO_USERS, fmtTime, ops, pct, post } from "@/lib/ops";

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
  const [budget, setBudget] = useState(null);
  const [ai, setAi] = useState(null);
  const [collector, setCollector] = useState(null);
  const [fix, setFix] = useState({ target: "narrative", corrected: "", reason: "" });

  const loadList = useCallback(async () => setList(await ops("/incidents", user)), [user]);
  const loadOne = useCallback(async () => setInc(await ops(`/incidents/${sel}`, user)), [user, sel]);
  const loadExtras = useCallback(async () => {
    const [b, a, c] = await Promise.all([
      ops("/budget", user), ops(`/incidents/${sel}/ai-analysis`, user), ops("/collector/status", user),
    ]);
    setBudget(b); setAi(a); setCollector(c);
  }, [user, sel]);
  const refresh = useCallback(async () => {
    try { await Promise.all([loadList(), loadOne(), loadExtras()]); } catch (e) { setErr(e); }
  }, [loadList, loadOne, loadExtras]);

  useEffect(() => {
    let live = true;
    Promise.all([ops("/incidents", user), ops(`/incidents/${sel}`, user), ops("/budget", user),
      ops(`/incidents/${sel}/ai-analysis`, user), ops("/collector/status", user)])
      .then(([l, i, b, a, c]) => { if (live) { setList(l); setInc(i); setBudget(b); setAi(a); setCollector(c); } })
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
  const resume = () => run(() => ops(base, user, { method: "PATCH", body: JSON.stringify({ status: "ATTRIBUTING" }) }));
  const ownerReject = () => run(async () => {
    const reason = window.prompt("Why do you reject this attribution?") || "";
    if (!reason) return;
    await post(`${base}/ai-corrections`, user, {
      target: "attribution", original: cause ? `${cause.object_kind}/${cause.object_name} ${cause.field}` : "",
      corrected: "rejected by service owner", reason,
    });
    await post(`${base}/attribution`, user, {
      object_kind: "n/a", object_name: "n/a", field: "n/a", previous_value: "", current_value: "",
      change_event: "n/a", actor: user, decline: true, reason: `Rejected by service owner: ${reason}`,
    });
  });
  const reopen = () => run(async () => {
    const reason = window.prompt("Why is this being reopened?") || "";
    if (reason) await post(`${base}/reopen`, user, { reason });
  });
  const runAi = () => run(() => post(`${base}/ai-analysis`, user));
  const correct = () => run(async () => {
    await post(`${base}/ai-corrections`, user, fix);
    setFix({ ...fix, corrected: "", reason: "" });
  });
  const outage = () => run(() => post("/collector/outage", user, { seconds: 90 }));
  const recover = () => run(() => post("/collector/recover", user));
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

      {collector?.mode === "degraded" && (
        <div className="border border-yellow-600 bg-yellow-50 text-yellow-900 p-3 rounded text-sm">
          <b>DEGRADED MODE.</b> {collector.note}
        </div>
      )}
      <div className="flex gap-2 items-center text-xs opacity-80">
        <span>Telemetry collector: <b>{collector?.mode || "…"}</b></span>
        <button className="underline" onClick={outage}>Inject 90s outage</button>
        <button className="underline" onClick={recover}>Recover</button>
      </div>

      {budget && (
        <section className="border p-3 rounded text-sm space-y-1">
          <h2 className="font-bold">Error budget ({budget.window_days}-day, SLO {(budget.objective * 100).toFixed(1)}%)</h2>
          <div>Remaining: <b>{(budget.remaining * 100).toFixed(1)}%</b>; consumed {(budget.consumed * 100).toFixed(1)}%</div>
          <ul className="list-disc pl-5">
            {budget.incidents.filter((i) => i.error_budget_consumed > 0).map((i) => (
              <li key={i.id}>{i.id} {i.severity}: {(i.error_budget_consumed * 100).toFixed(2)}%</li>
            ))}
          </ul>
          <p className="opacity-60">{budget.note}</p>
        </section>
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
            <ol className="flex gap-1 flex-wrap text-xs">
              {inc.stages?.map((st) => (
                <li key={st.stage} className={`px-2 py-0.5 rounded border ${st.done ? "bg-green-600 text-white" : "opacity-60"}`}>{st.stage}</li>
              ))}
            </ol>
            {inc.indicator && (
              <div className="text-xs border p-2 rounded space-y-0.5">
                <div>Counted {inc.indicator.counted} requests, {inc.indicator.failed} failed, over {inc.indicator.window?.seconds}s at {inc.indicator.window?.rate_per_second} req/s. Removed: {Object.entries(inc.indicator.removed || {}).map(([k, v]) => `${k} ${v}`).join(", ")}.</div>
                <div>Cross-check from metric series: {pct(inc.indicator.from_metrics.error_rate)} ({inc.indicator.from_metrics.burn_rate}x), {inc.indicator.paths_agree ? "agrees with request rows" : "DISAGREES with request rows"}.</div>
                <div>Canary: {inc.indicator.canary_health.failed}/{inc.indicator.canary_health.requests} failed. Mesh shed rate: {pct(inc.indicator.shed_rate)}.</div>
                <div>Long window assumption: <b>{inc.ladder_assumption}</b> (the fixture is 5 minutes; the failure is assumed to have lasted the whole long window).</div>
              </div>
            )}
          </section>

          <section className="space-y-2">
            <h2 className="font-bold">Suspected cause</h2>
            {cause ? (
              <div className="text-sm border p-3 rounded space-y-1">
                <div><b>{cause.object_kind}/{cause.object_name}</b> {cause.field}: {cause.previous_value} → {cause.current_value}</div>
                <div>Commit {cause.change_event}. Evidence: {Object.entries(cause.evidence || {}).map(([k, v]) => <code key={k} className="mr-2" title={k}>{[].concat(v).join(", ")}</code>)}</div>
                {cause.ruled_out?.length > 0 && <div>Ruled out: {cause.ruled_out.join("; ")}</div>}
                {cause.ai_disagrees && <div className="text-orange-700">The AI reading disagrees with this cause; review before accepting.</div>}
                <ul className="list-disc pl-5">{(cause.reasons || []).map((r) => <li key={r}>{r}</li>)}</ul>
              </div>
            ) : <p className="text-sm opacity-70">{inc.analysis ? "No suspect has enough evidence." : "Not analysed yet."}</p>}
            <div className="flex gap-2">
              {inc.status === "ATTRIBUTING" && !inc.analysis && <Btn busy={busy} onClick={analyse}>Run analysis</Btn>}
              {inc.status === "ATTRIBUTING" && inc.analysis && <Btn busy={busy} onClick={accept}>Accept cause</Btn>}
            </div>
          </section>

          {user === "owner-demo" && cause && (
            <section className="border-2 border-blue-500 p-3 rounded text-sm space-y-2">
              <h2 className="font-bold">Service owner: does this attribution name your service?</h2>
              <p>The platform names <b>{cause.object_kind}/{cause.object_name}</b> ({cause.field}: {cause.previous_value} → {cause.current_value}, commit {cause.change_event}).</p>
              <p>Evidence you can check: {Object.values(cause.evidence || {}).flat().map((id) => <code key={id} className="mr-2">{id}</code>)}</p>
              {cause.ruled_out?.length > 0 && <p>Ruled out: {cause.ruled_out.join("; ")}</p>}
              {inc.status === "ATTRIBUTING" ? (
                <div className="flex gap-2"><Btn busy={busy} onClick={accept}>Accept</Btn><Btn busy={busy} onClick={ownerReject}>Reject (records a correction)</Btn></div>
              ) : <p className="opacity-70">Already {inc.status}; nothing to decide.</p>}
            </section>
          )}

          {user === "platform-demo" && act && inc.attributed_cause && (
            <section className="border-2 border-purple-500 p-3 rounded text-sm space-y-1">
              <h2 className="font-bold">Platform engineer: the change and the proof</h2>
              <p>Set <b>{inc.attributed_cause.object_kind}/{inc.attributed_cause.object_name}</b> field <code>{inc.attributed_cause.field}</code> back to <b>{inc.attributed_cause.previous_value}</b> (currently {inc.attributed_cause.current_value}).</p>
              <ul className="list-disc pl-5">
                <li>Guard that fired: <b>{act.guard}</b>. {act.reason}</li>
                <li>Self-heal conflict: {act.guard === "selfheal_conflict" ? "YES, a controller would revert this within 30 seconds" : "none found for this path"}</li>
                <li>Recent human change: {act.guard === "human_recency" ? "YES, approval needed" : "no"}</li>
                <li>Idempotent: {act.idempotency_class}. Reversible: {act.reversibility}. Blast radius: {(act.blast_radius || []).join(", ")}</li>
              </ul>
            </section>
          )}

          <section className="space-y-2">
            <h2 className="font-bold">AI reading of the evidence</h2>
            {ai?.status === "unavailable" && (
              <div className="border border-yellow-600 text-yellow-900 p-2 rounded text-sm">
                AI unavailable: {ai.error}. The input is preserved (run {ai.run_id}); rules continue. <Btn busy={busy} onClick={runAi}>Retry AI</Btn>
              </div>
            )}
            {ai?.status === "needs_manual_review" && (
              <div className="border border-orange-600 text-orange-800 p-2 rounded text-sm">
                Needs manual review: the model could not interpret this evidence with enough support. Input kept below.
                {inc.status === "NEEDS_REVIEW" && <> <Btn busy={busy} onClick={resume}>Resume after review</Btn></>}
              </div>
            )}
            {ai?.status === "not_run" && <p className="text-sm opacity-70">Not run yet. <Btn busy={busy} onClick={runAi}>Run AI analysis</Btn></p>}
            {ai?.findings && (
              <div className="text-sm border p-3 rounded space-y-2">
                <div className="opacity-70">Model: {ai.model}. Support is a label, not a probability.</div>
                <p>{ai.findings.narrative}</p>
                <div><b>Still unknown:</b>
                  <ul className="list-disc pl-5">{(ai.findings.unknowns || []).map((u) => <li key={u}>{u}</li>)}</ul></div>
                <div><b>Logs:</b> {(ai.findings.log_findings || []).map((f) => <span key={f.log_id} className="mr-2"><code>{f.log_id}</code> {f.failure_mode}</span>)}</div>
                <div><b>Changes:</b>
                  <ul className="list-disc pl-5">{(ai.findings.change_assessments || []).map((c) => (
                    <li key={c.change_id}><code>{c.change_id}</code> ({c.support}): {c.intent}. {c.reasoning}</li>))}</ul></div>
                {ai.findings.trace_origin && <div><b>Trace:</b> <code>{ai.findings.trace_origin.span_id}</code> originates at {ai.findings.trace_origin.origin_service}. {ai.findings.trace_origin.reasoning}</div>}
                {ai.findings.rejected_refs?.length > 0 && <div className="text-orange-700">Dropped unknown citations: {ai.findings.rejected_refs.join(", ")}</div>}
              </div>
            )}
            {ai?.input && (
              <details className="text-xs"><summary>Input sent to the model</summary>
                <pre className="overflow-auto max-h-48 border p-2">{JSON.stringify(ai.input, null, 2)}</pre></details>
            )}
            {(ai?.corrections || []).length > 0 && (
              <ul className="text-sm list-disc pl-5">{ai.corrections.map((c) => (
                <li key={c.id}><b>{c.target}</b> corrected by {c.actor} ({fmtTime(c.created_at)}): {c.corrected} <span className="opacity-70">({c.reason})</span></li>))}</ul>
            )}
            {["sre-demo", "platform-demo", "owner-demo"].includes(user) && ai?.status !== "not_run" && (
              <div className="flex gap-2 flex-wrap text-sm">
                <input className="border p-1" placeholder="target e.g. narrative or change_assessment:CFG-014" value={fix.target} onChange={(e) => setFix({ ...fix, target: e.target.value })} />
                <input className="border p-1 flex-1" placeholder="your correction" value={fix.corrected} onChange={(e) => setFix({ ...fix, corrected: e.target.value })} />
                <input className="border p-1" placeholder="reason" value={fix.reason} onChange={(e) => setFix({ ...fix, reason: e.target.value })} />
                <Btn busy={busy || !fix.corrected || !fix.reason} onClick={correct}>Record correction</Btn>
              </div>
            )}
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
              {inc.status === "RESOLVED" && user === "sre-demo" && <Btn busy={busy} onClick={reopen}>Reopen</Btn>}
            </div>
          </section>

          {inc.closure_history?.length > 0 && (
            <section className="text-sm space-y-1">
              <h2 className="font-bold">Closures (kept on reopen)</h2>
              <ul className="list-disc pl-5">{inc.closure_history.map((cl, n) => (
                <li key={n}>{fmtTime(cl.closed_at)} by {cl.closed_by}: {cl.recovery}; budget consumed {(cl.error_budget_consumed * 100).toFixed(2)}%</li>))}</ul>
            </section>
          )}

          <section className="space-y-1">
            <h2 className="font-bold">Timeline</h2>
            <ol className="text-sm border-l pl-4 space-y-1">
              {inc.history.map((h) => (
                <li key={h.id}><span className="opacity-60">{fmtTime(h.timestamp)}</span> <b>{h.event_type}</b> by {h.actor} ({h.role}) <span className="opacity-70">{h.note}</span></li>
              ))}
            </ol>
          </section>
        </>
      )}
    </main>
  );
}
