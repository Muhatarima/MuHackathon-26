"use client";
import { Suspense, useCallback, useEffect, useState } from "react";
import { useSearchParams } from "next/navigation";
import Link from "next/link";
import { api, ROLES } from "@/lib/api";

const W = 720, H = 340, L = 56, R = 24, T = 36, B = 48;
const X_MIN = -60, X_MAX = 5;
const x = (m) => L + ((m - X_MIN) / (X_MAX - X_MIN)) * (W - L - R);
const X_TICKS = [-60, -50, -40, -30, -20, -10, 0, 5];
const pct = (n) => (n * 100).toFixed(1) + "%";
const num = (n) => typeof n === "number" && Number.isFinite(n);
const ROLE_NAME = { "sre-demo": "sre", "platform-demo": "platform", "owner-demo": "owner", "manager-demo": "manager", "auto-agent": "agent" };
const ALLOWED = {
  analysis: ["sre", "platform", "agent"],
  accept: ["sre", "platform", "owner"],
  plan: ["sre", "platform", "agent"],
  approve: ["platform"],
  execute: ["sre", "platform", "agent"],
  verify: ["sre", "platform", "agent"],
  close: ["sre"],
};
const WHO = {
  analysis: "an SRE, a platform engineer or an agent",
  accept: "an SRE, a platform engineer or a service owner",
  plan: "an SRE, a platform engineer or an agent",
  approve: "a platform engineer",
  execute: "an SRE, a platform engineer or an agent",
  verify: "an SRE, a platform engineer or an agent",
  close: "an SRE",
};
const STATUS_TEXT = {
  DETECTED: "Just spotted",
  ATTRIBUTING: "Looking for the cause",
  ATTRIBUTED: "Cause found, ready to plan a fix",
  NEEDS_REVIEW: "Needs a person to take a look",
  PLANNING: "Planning the fix",
  AWAITING_APPROVAL: "Waiting for approval",
  EXECUTING: "Applying the fix",
  VERIFYING: "Checking the fix worked",
  RESOLVED: "Fixed",
  ESCALATED: "Handed to a person",
  UNATTRIBUTED: "Not enough evidence to find a cause",
};

function Graph({ points, changeAt }) {
  const pts = points.filter((p) => p.minute_offset >= X_MIN && p.minute_offset <= X_MAX);
  const peak = Math.max(0, ...pts.map((p) => p.error_rate * 100));
  const yMax = Math.max(4, Math.ceil(peak / 4) * 4);
  const y = (pct) => T + (1 - pct / yMax) * (H - T - B);
  const d = pts
    .map((p, i) => (i ? "L" : "M") + x(p.minute_offset).toFixed(1) + " " + y(p.error_rate * 100).toFixed(1))
    .join(" ");
  const showMarker = typeof changeAt === "number" && changeAt >= X_MIN && changeAt <= X_MAX;

  return (
    <svg viewBox={`0 0 ${W} ${H}`} className="w-full h-auto" role="img"
         aria-label="Share of failing requests in percent, minutes from minus 60 to plus 5">
      <defs>
        <linearGradient id="v2line" gradientUnits="userSpaceOnUse" x1={L} y1="0" x2={W - R} y2="0">
          <stop offset="0%" stopColor="#ff7a1a" />
          <stop offset="100%" stopColor="#ffb347" />
        </linearGradient>
        <filter id="v2glow" x="-20%" y="-20%" width="140%" height="140%">
          <feGaussianBlur stdDeviation="5" />
        </filter>
      </defs>

      {[0, 1, 2, 3, 4].map((i) => {
        const v = (yMax * i) / 4;
        return (
          <g key={i}>
            <line x1={L} x2={W - R} y1={y(v)} y2={y(v)} stroke="#ffffff" strokeOpacity="0.07" />
            <text x={L - 10} y={y(v) + 4} textAnchor="end" fontSize="11" fill="#8b8b95">{v}%</text>
          </g>
        );
      })}
      {X_TICKS.map((m) => (
        <text key={m} x={x(m)} y={H - B + 20} textAnchor="middle" fontSize="11" fill="#8b8b95">
          {m > 0 ? "+" + m : m}
        </text>
      ))}
      <text x={(L + W - R) / 2} y={H - 6} textAnchor="middle" fontSize="11" fill="#6b6b75">
        Minutes (0 = when we started watching)
      </text>

      {showMarker && (
        <g className="v2-fade" style={{ animationDelay: "1.4s" }}>
          <line x1={x(changeAt)} x2={x(changeAt)} y1={T - 6} y2={H - B}
                stroke="#ffb347" strokeOpacity="0.85" strokeDasharray="5 5" />
          <text x={x(changeAt)} y={T - 14} textAnchor="middle" fontSize="12" fill="#ffb347">
            Config changed
          </text>
        </g>
      )}

      <path d={d} fill="none" stroke="url(#v2line)" strokeWidth="6" strokeLinecap="round"
            strokeLinejoin="round" pathLength="1" filter="url(#v2glow)" opacity="0.6" className="v2-draw" />
      <path d={d} fill="none" stroke="url(#v2line)" strokeWidth="2.5" strokeLinecap="round"
            strokeLinejoin="round" pathLength="1" className="v2-draw" />
    </svg>
  );
}

function Timeline() {
  const id = useSearchParams().get("id") || "INC-A";
  const [res, setRes] = useState(null);
  const [ind, setInd] = useState(null);
  const [inc, setInc] = useState(null);
  const [role, setRole] = useState(ROLES[0].id);
  const [msg, setMsg] = useState(null);
  const [busy, setBusy] = useState(false);

  const base = "/incidents/" + encodeURIComponent(id);

  const load = useCallback(async () => {
    const [t, i, d] = await Promise.all([
      api(base + "/timeline", { user: "sre-demo" }),
      api(base + "/indicator", { user: "sre-demo" }),
      api(base, { user: "sre-demo" }),
    ]);
    setRes(t);
    setInd(i.ok ? i.data?.indicator || i.data : null);
    setInc(d.ok ? d.data : null);
  }, [base]);

  useEffect(() => {
    setRes(null);
    setInd(null);
    setInc(null);
    setMsg(null);
    load();
  }, [load]);

  useEffect(() => {
    const saved = localStorage.getItem("v2-role");
    if (ROLES.some((r) => r.id === saved)) setRole(saved);
  }, []);

  const points = res?.ok ? res.data?.points || [] : [];
  const boxes = [
    num(ind?.error_rate) && ["Failing requests", pct(ind.error_rate)],
    num(ind?.burn_rate) && ["How bad", ind.burn_rate <= 1 ? "Within the allowed level" : (ind.burn_rate >= 10 ? Math.round(ind.burn_rate) : ind.burn_rate.toFixed(1)) + "x worse than allowed"],
    num(ind?.error_budget_consumed) && ["Error allowance used", pct(ind.error_budget_consumed)],
    num(ind?.failed) && num(ind?.counted) && ["Requests that failed", ind.failed.toLocaleString("en-US") + " of " + ind.counted.toLocaleString("en-US")],
  ].filter(Boolean);

  const rn = ROLE_NAME[role];
  const status = inc?.status;
  const plan = inc?.plans?.length ? inc.plans[inc.plans.length - 1] : null;
  const action = plan?.actions?.[0];
  const steps = [
    { k: "analysis", label: "Analyze", ready: status === "ATTRIBUTING" && !inc?.proposed_cause, path: base + "/analysis", done: "The analysis is finished." },
    { k: "accept", label: "Accept cause", ready: status === "ATTRIBUTING" && !!inc?.proposed_cause, path: base + "/attribution/accept", done: "The cause was accepted." },
    { k: "plan", label: "Create plan", ready: status === "ATTRIBUTED" || status === "PLANNING", path: base + "/plans", body: { note: "" }, done: "A plan was created." },
    { k: "approve", label: "Approve", ready: status === "AWAITING_APPROVAL", path: base + "/approvals", body: plan && { plan_id: plan.id, decision: "approve", reason: "approved from dashboard" }, done: "The plan was approved." },
    { k: "execute", label: "Execute", ready: status === "EXECUTING" && !!action, path: base + "/actions", body: action && { plan_id: plan.id, action_id: action.action_id, action: action.action, target: action.target, idempotency_key: plan.id + "-" + action.action_id }, done: "The fix was applied." },
    { k: "verify", label: "Verify", ready: status === "VERIFYING" && !inc?.verified, path: base + "/verification", done: "The fix was checked." },
    { k: "close", label: "Close", ready: !!inc?.verified && status !== "RESOLVED", path: base + "/closure", done: "This error is closed." },
  ];
  const next = steps.find((s) => s.ready);
  const nextText = !inc ? "" : status === "RESOLVED" ? "All done. There is nothing more to do."
    : !next ? "There is nothing to do right now."
    : ALLOWED[next.k].includes(rn) ? "Next: press “" + next.label + "”."
    : "Next: “" + next.label + "”. Only " + WHO[next.k] + " can do this, so change who you are acting as.";

  async function reset() {
    setBusy(true);
    const r = await api("/admin/reset", { method: "POST", body: {}, user: "platform-demo" });
    setBusy(false);
    setMsg(r.ok ? { bad: false, text: "Everything was set back to the start." }
                : { bad: true, text: (r.data?.message || "That did not work") + "." });
    await load();
  }

  async function run(s) {
    setBusy(true);
    const r = await api(s.path, { method: "POST", body: s.body || {}, user: role });
    setBusy(false);
    if (r.ok) setMsg({ bad: false, text: s.done });
    else {
      const d = r.data || {};
      setMsg({ bad: true, text: [d.message || "That did not work", typeof d.detail === "string" && d.detail].filter(Boolean).join(". ") + "." });
    }
    await load();
  }

  return (
    <section className="v2-fade rounded-2xl border border-white/10 bg-white/[0.03] p-6 shadow-[0_0_60px_-20px_rgba(255,122,26,0.35)]">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <h1 className="text-lg font-semibold tracking-tight">
          {id.replace(/^INC-/, "Error ")} <span className="text-zinc-400 font-normal">· failing requests</span>
        </h1>
        <div className="flex items-center gap-3">
        <Link href="/v2/all" className="text-sm text-[#ffb347] underline-offset-4 hover:underline">All errors</Link>
        <label className="flex items-center gap-2 text-sm text-zinc-400" htmlFor="v2role">
          Acting as
          <select id="v2role" value={role} onChange={(e) => { setRole(e.target.value); localStorage.setItem("v2-role", e.target.value); setMsg(null); }}
                  className="rounded-xl border border-white/10 bg-white/5 px-3 py-2 text-sm text-zinc-100 outline-none transition-colors focus:border-[#ff7a1a]/60">
            {ROLES.map((r) => <option key={r.id} value={r.id} className="bg-[#0a0a0c]">{r.label}</option>)}
          </select>
        </label>
        <button onClick={reset} disabled={busy}
                className="rounded-xl border border-white/10 bg-white/5 px-3 py-2 text-sm text-zinc-200 transition-colors hover:border-[#ff7a1a]/60 disabled:opacity-40">
          Reset demo
        </button>
        </div>
      </div>
      {inc && (
        <span className="mt-3 inline-block rounded-full border border-[#ff7a1a]/40 bg-[#ff7a1a]/10 px-3 py-1 text-xs text-[#ffb347] transition-colors duration-300">
          {STATUS_TEXT[status] || String(status).toLowerCase().replaceAll("_", " ")}
        </span>
      )}
      <div className="mt-4">
        {!res && <p className="text-sm text-zinc-500">Loading...</p>}
        {res && !res.ok && (
          <p className="text-sm text-zinc-400">{res.data?.message || "Could not load the timeline."}</p>
        )}
        {res?.ok && points.length === 0 && (
          <p className="text-sm text-zinc-400">
            No minute-by-minute data for this error, so there is nothing to graph.
          </p>
        )}
        {res?.ok && points.length > 0 && (
          <>
            <Graph key={id} points={points} changeAt={res.data.change_at} />
            <p className="mt-3 text-xs text-zinc-500">
              Normal level before the change is a simulated reference.
            </p>
          </>
        )}
      </div>
      {boxes.length > 0 && (
        <div className="mt-6 grid grid-cols-2 gap-3 sm:grid-cols-4">
          {boxes.map(([label, value], i) => (
            <div key={label} className="v2-fade rounded-xl border border-white/10 bg-white/[0.04] p-4"
                 style={{ animationDelay: 0.5 + i * 0.12 + "s" }}>
              <p className="text-xs text-zinc-400">{label}</p>
              <p className="mt-1 bg-gradient-to-r from-[#ff7a1a] to-[#ffb347] bg-clip-text text-lg font-semibold text-transparent">{value}</p>
            </div>
          ))}
        </div>
      )}
      {inc && (
        <>
          <div className="mt-6 flex gap-2 overflow-x-auto pb-1">
            {steps.map((s) => {
              const roleOk = ALLOWED[s.k].includes(rn);
              const on = roleOk && s.ready && !busy;
              return (
                <button key={s.k} disabled={!on} onClick={() => run(s)}
                        title={!s.ready ? "Not possible right now" : !roleOk ? "Only " + WHO[s.k] + " can do this" : s.label}
                        className={"flex-1 whitespace-nowrap rounded-2xl px-4 py-4 text-base font-semibold transition-all duration-300 " +
                          (on ? "bg-gradient-to-b from-[#ffb347] to-[#ff7a1a] text-black shadow-[inset_0_1px_0_rgba(255,255,255,0.45),0_0_28px_rgba(255,122,26,0.55)] hover:brightness-110"
                              : "cursor-not-allowed border border-white/10 bg-white/5 text-zinc-500")}>
                  {s.label}
                </button>
              );
            })}
          </div>
          {msg && <p key={msg.text} className={"v2-fade mt-4 text-sm " + (msg.bad ? "text-red-300" : "text-zinc-200")}>{msg.text}</p>}
          <p className="mt-1 text-sm text-zinc-400">{nextText}</p>
        </>
      )}
    </section>
  );
}

export default function Page() {
  return (
    <main className="min-h-screen bg-[#0a0a0c] text-zinc-100 font-sans px-6 py-10">
      <style>{`
        @keyframes v2draw { to { stroke-dashoffset: 0; } }
        @keyframes v2fade { from { opacity: 0; transform: translateY(6px); } to { opacity: 1; transform: none; } }
        .v2-draw { stroke-dasharray: 1; stroke-dashoffset: 1; animation: v2draw 2.2s cubic-bezier(.4,0,.2,1) .3s forwards; }
        .v2-fade { animation: v2fade .8s ease-out both; }
      `}</style>
      <div className="mx-auto max-w-4xl">
        <Suspense fallback={<p className="text-sm text-zinc-500">Loading...</p>}>
          <Timeline />
        </Suspense>
      </div>
    </main>
  );
}
