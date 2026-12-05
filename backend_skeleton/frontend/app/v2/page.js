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
const titleOf = (s) => (typeof s === "string" ? s.split(": error rate")[0].trim() : "") || null;
const NICE_STEPS = [0.1, 0.2, 0.25, 0.5, 1, 2, 2.5, 5, 10, 20, 25, 50];
const axis = (peak) => {
  const target = Math.min(100, Math.max(0.5, peak * 1.1));
  const step = NICE_STEPS.find((s) => Math.ceil(target / s - 1e-9) <= 5) ?? 50;
  const n = Math.ceil(target / step - 1e-9);
  return { top: n * step, step, n };
};
const fine = (n) => (n * 100).toFixed(n < 0.01 ? 2 : 1) + "%";
const clock = (ws, m) => {
  const t = Date.parse(ws);
  return Number.isNaN(t) ? null
    : new Intl.DateTimeFormat("en-GB", { hour: "2-digit", minute: "2-digit", hourCycle: "h23", timeZone: "Asia/Dhaka" })
        .format(new Date(t + m * 60000));
};
const ID = "(?:LOG|SPN|MET|CFG|ACC|REQ)-[\\w-]+";
const ID_LIST = new RegExp(ID + "(?:\\s*(?:,\\s*(?:and\\s+|or\\s+)?|\\band\\b\\s*|\\bor\\b\\s*|\\bthrough\\b\\s*|\\bto\\b\\s*)" + ID + ")*", "g");
const MARK = "\u0001";
const NOUN = "(?:traces?|spans?|logs?|metrics?|changes?|revisions?)";
const rx = (src, flags = "gi") => new RegExp(src, flags);
const plain = (t) => {
  let s = String(t).replace(ID_LIST, MARK);
  s = s
    .replace(rx("\\s*[\\[(]\\s*(?:see\\s+|per\\s+)?" + MARK + "\\s*[\\])]"), "")
    .replace(rx(",?\\s*\\b(?:as\\s+)?(?:recorded|shown|seen|logged|reported|captured|noted|visible|evidenced|observed|indicated|documented|detailed|described)\\s+(?:in|by|on|at)\\s+" + MARK), "")
    .replace(rx("\\s*\\b(?:across|along|throughout|in|on|from|via|through)\\s+(?:the\\s+)?" + NOUN + "\\s+" + MARK), "")
    .replace(rx("\\s*\\b(?:via|through|using|by|from|in|on|at|within|for|of|under|with|alongside|see|per|citing)\\s+" + MARK), "")
    .replace(rx(MARK, "g"), "");
  s = s
    .replace(/\b(?:and|or)\s*([,.;])/gi, "$1")
    .replace(/,\s*(?:and|or)\s*,/gi, ",")
    .replace(/([,;])\s*([,.;])/g, "$2")
    .replace(/\s+([,.;])/g, "$1")
    .replace(/\s{2,}/g, " ")
    .replace(/\b(and|or)\s+(?:and|or)\b/gi, "$1")
    .trim();
  const kept = (s.match(/(?:[^.!?]|[.!?](?!\s|$))+[.!?]*/g) || [])
    .map((x) => x.trim())
    .filter((x) => x && !/\b(?:also|too|were|was|is|are|and|or|by|in|on|at|as|via|with)[.!?]*$/i.test(x));
  s = kept.join(" ").replace(/(^|[.!?]\s+)([a-z])/g, (m, a, b) => a + b.toUpperCase());
  return s && !/[.!?]$/.test(s) ? s + "." : s;
};
const MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];
const TITLE = "bg-gradient-to-r from-[#ff7a1a] to-[#ffb347] bg-clip-text text-sm font-semibold text-transparent";
const CARD = "v2-fade mt-6 break-words rounded-xl border border-white/10 bg-white/[0.04] p-4";
const has = (v) => v !== undefined && v !== null && v !== "";
const svc = (t) => String(t).split("/").pop().replaceAll("-", " ");
const fieldWords = (f) => String(f).split(".").pop().replace(/([a-z0-9])([A-Z])/g, "$1 $2").toLowerCase();
const personName = (e) => String(e).split("@")[0].split(/[._-]+/).map((w) => w.charAt(0).toUpperCase() + w.slice(1)).join(" ");
const when = (iso) => {
  const m = /^(\d{4})-(\d{2})-(\d{2})T(\d{2}:\d{2})/.exec(String(iso));
  return m ? Number(m[3]) + " " + MONTHS[Number(m[2]) - 1] + ", " + m[4] : null;
};
const reasonText = (r) => {
  const m = /changed (\d+) min before the incident/.exec(r);
  if (m) return "it changed " + m[1] + " minutes before the failures began";
  if (/^on the edge request path/.test(r)) return "it sits on the main path every payment takes";
  return null;
};
const GUARD_TEXT = {
  human_recency: "A person changed this very recently",
  emergency_pattern: "The change was marked as an emergency",
  selfheal_conflict: "An automatic system would undo a manual rollback",
  sync_window: "A rollout is still in progress",
  idempotency: "The fix could not be safely repeated or undone",
  blast_radius: "The fix touches more than one service",
  autonomy_level: "The system is set to look only, not act",
  approval: "No person has approved this yet",
};
const guardText = (a) => {
  const m = a.guard === "human_recency" && /(\d+) minutes ago.*limit (\d+) minutes/.exec(a.reason || "");
  return m ? "A person changed this " + m[1] + " minutes ago, and our safety limit is " + m[2] + " minutes."
           : (GUARD_TEXT[a.guard] || "A safety check needs a person to look") + ".";
};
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

function TypedInner({ text }) {
  const [n, setN] = useState(() =>
    typeof window !== "undefined" && window.matchMedia("(prefers-reduced-motion: reduce)").matches ? text.length : 0);
  useEffect(() => {
    if (n >= text.length) return;
    const t = setTimeout(() => setN((v) => Math.min(text.length, v + 2)), 14);
    return () => clearTimeout(t);
  }, [n, text]);
  return (
    <>
      <span className="sr-only">{text}</span>
      <span aria-hidden="true">
        {text.slice(0, n)}
        {n < text.length && <span className="v2-cursor" />}
        <span className="invisible">{text.slice(n)}</span>
      </span>
    </>
  );
}
const Typed = ({ text }) => <TypedInner key={text} text={text} />;
const Dots = () => (
  <span aria-hidden="true">
    {[0, 1, 2].map((i) => <span key={i} className="v2-dot" style={{ animationDelay: i * 0.2 + "s" }}>.</span>)}
  </span>
);

function Graph({ points, windowStart }) {
  const pts = points.filter((p) => p.minute_offset >= X_MIN && p.minute_offset <= X_MAX);
  const peak = Math.max(0, ...pts.map((p) => p.error_rate * 100));
  const { top: yMax, step, n } = axis(peak);
  const y = (pct) => T + (1 - pct / yMax) * (H - T - B);
  const d = pts
    .map((p, i) => (i ? "L" : "M") + x(p.minute_offset).toFixed(1) + " " + y(p.error_rate * 100).toFixed(1))
    .join(" ");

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

      {Array.from({ length: n + 1 }, (_, i) => i).map((i) => {
        const v = i * step;
        return (
          <g key={i}>
            <line x1={L} x2={W - R} y1={y(v)} y2={y(v)} stroke="#ffffff" strokeOpacity="0.07" />
            <text x={L - 10} y={y(v) + 4} textAnchor="end" fontSize="13" fill="#8b8b95">{+v.toFixed(2)}%</text>
          </g>
        );
      })}
      {X_TICKS.map((m) => (
        <text key={m} x={x(m)} y={H - B + 20} textAnchor="middle" fontSize="13" fill="#8b8b95">
          {clock(windowStart, m) ?? (m > 0 ? "+" + m : m)}
        </text>
      ))}
      <text x={(L + W - R) / 2} y={H - 6} textAnchor="middle" fontSize="12" fill="#6b6b75">
        {clock(windowStart, 0) ? "Dhaka time" : "Minutes (0 = when we started watching)"}
      </text>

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
  const [ai, setAi] = useState(null);
  const [thinking, setThinking] = useState(false);
  const [planning, setPlanning] = useState(false);
  const [role, setRole] = useState(ROLES[0].id);
  const [msg, setMsg] = useState(null);
  const [busy, setBusy] = useState(false);

  const base = "/incidents/" + encodeURIComponent(id);

  const load = useCallback(async () => {
    const [t, i, d, a] = await Promise.all([
      api(base + "/timeline", { user: "sre-demo" }),
      api(base + "/indicator", { user: "sre-demo" }),
      api(base, { user: "sre-demo" }),
      api(base + "/ai-analysis", { user: "sre-demo" }),
    ]);
    setRes(t);
    setInd(i.ok ? i.data?.indicator || i.data : null);
    setInc(d.ok ? d.data : null);
    setAi(a.ok ? a.data : null);
  }, [base]);

  useEffect(() => {
    setRes(null);
    setInd(null);
    setInc(null);
    setAi(null);
    setMsg(null);
    load();
  }, [load]);

  useEffect(() => {
    const saved = localStorage.getItem("v2-role");
    if (ROLES.some((r) => r.id === saved)) setRole(saved);
  }, []);

  const hist = inc?.history || [];
  const checkIdx = hist.reduce((acc, e, i) => (e.event_type === "verification_failed" || e.event_type === "recovery_verified"
    || (e.event_type === "incident_escalated" && /recovery failed/.test(e.note || "")) ? i : acc), -1);
  const checkFailed = checkIdx >= 0 && hist[checkIdx].event_type !== "recovery_verified"
    && !hist.slice(checkIdx + 1).some((e) => e.event_type === "action_executed");
  const failMatch = checkFailed && /rate ([\d.]+)%/.exec(hist[checkIdx].note || "");
  const failedRate = failMatch ? parseFloat(failMatch[1]) / 100 : null;
  const failText = "The fix did not work" + (num(failedRate) ? ": " + fine(failedRate) + " of requests still fail" : "")
    + (inc?.status === "ESCALATED" ? ". The case was handed to a person." : ". A new plan is needed.");
  const points = res?.ok ? res.data?.points || [] : [];
  const boxes = [
    num(ind?.error_rate) && ["Failing requests", pct(ind.error_rate)],
    num(ind?.burn_rate) && ["How bad", ind.burn_rate <= 1 ? "Within the allowed level" : (ind.burn_rate >= 10 ? Math.round(ind.burn_rate) : ind.burn_rate.toFixed(1)) + "x worse than allowed"],
    num(ind?.error_budget_consumed) && ["Error allowance used", pct(ind.error_budget_consumed)],
    num(ind?.failed) && num(ind?.counted) && ["Requests that failed", ind.failed.toLocaleString("en-US") + " of " + ind.counted.toLocaleString("en-US")],
    (inc?.verified || inc?.status === "RESOLVED") && num(inc?.verification?.error_rate) && ["After the fix", fine(inc.verification.error_rate)],
    checkFailed && num(failedRate) && ["After the fix", fine(failedRate)],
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

  const cause = inc?.proposed_cause || inc?.attributed_cause;
  const sus = inc?.analysis?.suspects;
  const change = (sus?.find((s) => s.change?.commit_sha === cause?.change_event) || sus?.[0])?.change;
  const why = (cause?.reasons || []).map(reasonText).filter(Boolean);
  const f = ai?.findings;
  const roleLabel = ROLES.find((r) => r.id === role)?.label;
  const execNote = [...(inc?.history || [])].reverse().find((h) => h.event_type === "action_executed")?.note;
  const execParts = execNote && /^(.+): (.*) -> (.*)$/.exec(execNote);
  const planText = action && (action.action === "roll_back"
    ? "Put the earlier setting back on the " + svc(action.target)
      + (has(cause?.field) && has(cause?.previous_value) && has(cause?.current_value)
          ? " (" + fieldWords(cause.field) + ": " + cause.current_value + " back to " + cause.previous_value + ")" : "") + "."
    : action.action === "restart_pod" ? "Restart the crashed copy of the " + svc(action.target) + "."
    : "Apply the fix to the " + svc(action.target) + ".");
  const safety = action && (!action.guard || action.guard === "none"
    ? ["Passed", "All safety checks passed."]
    : [action.blocked ? "Blocked" : action.requires_approval ? (status === "AWAITING_APPROVAL" ? "Needs approval" : "Approved by a person") : "Passed", guardText(action)]);
  const results = [
    execParts && "The fix was applied: on the " + svc(execParts[1]) + " the value went from " + execParts[2] + " to " + execParts[3] + ".",
    num(inc?.verification?.error_rate) && inc.verification.recovered
      && "The fix worked: failing requests dropped to " + pct(inc.verification.error_rate) + ".",
    checkFailed && failText,
    has(inc?.closure?.closed_at) && "This error is closed."
      + (num(inc.closure.error_budget_consumed) ? " " + pct(inc.closure.error_budget_consumed) + " of the error allowance was used." : ""),
  ].filter(Boolean);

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
    if (s.k === "analysis") setThinking(true);
    if (s.k === "plan") setPlanning(true);
    const r = await api(s.path, { method: "POST", body: s.body || {}, user: role });
    setBusy(false);
    if (r.ok) setMsg(s.k === "verify" && r.data?.recovered === false
      ? { bad: true, text: "The fix did not work" + (num(r.data.error_rate) ? ": " + fine(r.data.error_rate) + " of requests still fail" : "")
          + (r.data.status === "ESCALATED" ? ". The case was handed to a person." : ". A new plan is needed.") }
      : { bad: false, text: s.done });
    else {
      const d = r.data || {};
      setMsg({ bad: true, text: [d.message || "That did not work", typeof d.detail === "string" && d.detail].filter(Boolean).join(". ") + "." });
    }
    await load();
    setThinking(false);
    setPlanning(false);
  }

  return (
    <section className="v2-fade rounded-2xl border border-white/10 bg-white/[0.03] p-4 shadow-[0_0_60px_-20px_rgba(255,122,26,0.35)] sm:p-6">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <h1 className="text-lg font-semibold tracking-tight">
          {id.replace(/^INC-/, "Error ")} <span className="text-zinc-400 font-normal">· {titleOf(inc?.summary) || "failing requests"}</span>
        </h1>
        <div className="flex flex-wrap items-center gap-3">
        <Link href="/v2/all" className="inline-flex min-h-[44px] items-center text-sm text-[#ffb347] underline-offset-4 hover:underline">All errors</Link>
        <label className="flex items-center gap-2 text-sm text-zinc-400" htmlFor="v2role">
          Acting as
          <select id="v2role" value={role} onChange={(e) => { setRole(e.target.value); localStorage.setItem("v2-role", e.target.value); setMsg(null); }}
                  className="min-h-[44px] rounded-xl border border-white/10 bg-white/5 px-3 py-2 text-sm text-zinc-100 outline-none transition-colors focus:border-[#ff7a1a]/60">
            {ROLES.map((r) => <option key={r.id} value={r.id} className="bg-[#0a0a0c]">{r.label}</option>)}
          </select>
        </label>
        <button onClick={reset} disabled={busy}
                className="min-h-[44px] rounded-xl border border-white/10 bg-white/5 px-3 py-2 text-sm text-zinc-200 transition-colors hover:border-[#ff7a1a]/60 disabled:opacity-40">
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
            <div className="v2-bg">
              <div className="v2-glow" aria-hidden="true" />
              <div className="v2-grid" aria-hidden="true" />
              <div className="relative">
                <Graph key={id} points={points} windowStart={res.data.window_start} />
              </div>
            </div>
            <p className="mt-3 text-xs text-zinc-500">
              Normal level before the change is a simulated reference.
            </p>
          </>
        )}
      </div>
      {boxes.length > 0 && (
        <>
        <div className="mt-6 grid grid-cols-1 gap-3 sm:grid-cols-4">
          {boxes.map(([label, value], i) => (
            <div key={label} className="v2-fade rounded-xl border border-white/10 bg-white/[0.04] p-4"
                 style={{ animationDelay: 0.5 + i * 0.12 + "s" }}>
              <p className="text-xs text-zinc-400">{label}</p>
              <p className="mt-1 break-words bg-gradient-to-r from-[#ff7a1a] to-[#ffb347] bg-clip-text text-lg font-semibold text-transparent">{value}</p>
            </div>
          ))}
        </div>
        <p className="mt-2 text-xs text-zinc-500">
          Numbers from the failure window.{boxes.some(([label]) => label === "After the fix") ? " “After the fix” is measured once the fix was applied." : ""}
        </p>
        </>
      )}
      {inc && (
        <>
          <div className="mt-6 grid grid-cols-2 gap-2 sm:flex sm:overflow-x-auto sm:pb-1">
            {steps.map((s) => {
              const roleOk = ALLOWED[s.k].includes(rn);
              const on = roleOk && s.ready && !busy;
              return (
                <button key={s.k} disabled={!on} onClick={() => run(s)}
                        title={!s.ready ? "Not possible right now" : !roleOk ? "Only " + WHO[s.k] + " can do this" : s.label}
                        className={"min-h-[52px] rounded-2xl px-4 py-3 text-base font-semibold transition-all duration-300 last:col-span-2 sm:flex-1 sm:whitespace-nowrap sm:last:col-span-1 " +
                          (on ? "bg-gradient-to-b from-[#ffb347] to-[#ff7a1a] text-black shadow-[inset_0_1px_0_rgba(255,255,255,0.45),0_0_28px_rgba(255,122,26,0.55)] hover:brightness-110"
                              : "cursor-not-allowed border border-white/10 bg-white/5 text-zinc-500")}>
                  {s.label}
                </button>
              );
            })}
          </div>
          {msg && <p key={msg.text} className={"v2-fade mt-4 text-sm " + (msg.bad ? "text-red-300" : "text-zinc-200")}>{msg.text}</p>}
          <p className="mt-1 text-sm text-zinc-400">{nextText}</p>
          {(cause || thinking) && (
            <div className={CARD}>
              <h2 className={TITLE}>{cause ? "Cause found" : "The cause"}</h2>
              {!cause && <p className="mt-2 text-sm text-zinc-300">Finding the cause<Dots /></p>}
              {cause && (
                <>
                  <ul className="mt-2 space-y-1 text-sm text-zinc-200">
                    {has(cause.object_name) && <li><Typed text={"Service: " + svc(cause.object_name)} /></li>}
                    {has(cause.field) && has(cause.previous_value) && has(cause.current_value) && (
                      <li><Typed text={"Setting that changed: " + fieldWords(cause.field) + ", from " + cause.previous_value + " to " + cause.current_value} /></li>
                    )}
                    {has(change?.author) && (
                      <li><Typed text={"Changed by " + personName(change.author) + (when(change.committed_at) ? ", " + when(change.committed_at) : "")} /></li>
                    )}
                    {why.length > 0 && <li><Typed text={"Why we think so: " + why.join(", ") + "."} /></li>}
                  </ul>
                  <div className="mt-3 border-t border-white/10 pt-3 text-sm">
                    <p className="text-xs text-zinc-400">What the AI thinks</p>
                    {thinking ? <p className="mt-1 text-zinc-400">Thinking...</p>
                      : f?.narrative ? <p className="mt-1 text-zinc-200"><Typed text={plain(f.narrative)} /></p>
                      : <p className="mt-1 text-zinc-400"><Typed text="The AI is not available right now. A simple rule-based check was used instead." /></p>}
                  </div>
                </>
              )}
            </div>
          )}
          {(planning || (plan && action)) && (
            <div className={CARD}>
              <h2 className={TITLE}>The plan</h2>
              {planning ? <p className="mt-2 text-sm text-zinc-300">Building a plan<Dots /></p> : (
                <>
                  <p className="mt-2 text-sm text-zinc-200"><Typed text={planText} /></p>
                  <p className="mt-2 text-sm text-zinc-200">
                    <span className="mr-2 rounded-full border border-[#ff7a1a]/40 bg-[#ff7a1a]/10 px-2 py-0.5 text-xs text-[#ffb347]">{safety[0]}</span>
                    <Typed text={safety[1]} />
                  </p>
                  {status === "AWAITING_APPROVAL" && (
                    <p className="mt-2 text-sm text-[#ffb347]">
                      <Typed text={"A platform engineer must approve this plan. " + (ALLOWED.approve.includes(rn)
                        ? "You can approve it now."
                        : "You are acting as " + roleLabel + ", so Approve is greyed out. Switch to Platform engineer to go on.")} />
                    </p>
                  )}
                </>
              )}
            </div>
          )}
          {results.length > 0 && (
            <div className={CARD}>
              <h2 className={TITLE}>What happened</h2>
              <ul className="mt-2 space-y-1 text-sm text-zinc-200">
                {results.map((line) => <li key={line} className="v2-fade"><Typed text={line} /></li>)}
              </ul>
            </div>
          )}
        </>
      )}
    </section>
  );
}

export default function Page() {
  return (
    <main className="min-h-screen bg-[#0a0a0c] text-zinc-100 font-sans px-3 py-6 sm:px-6 sm:py-10">
      <style>{`
        @keyframes v2draw { to { stroke-dashoffset: 0; } }
        @keyframes v2fade { from { opacity: 0; transform: translateY(6px); } to { opacity: 1; transform: none; } }
        .v2-draw { stroke-dasharray: 1; stroke-dashoffset: 1; animation: v2draw 2.2s cubic-bezier(.4,0,.2,1) .3s forwards; }
        .v2-fade { animation: v2fade .8s ease-out both; }
        .v2-bg { position: relative; overflow: hidden; border-radius: .75rem; padding: .5rem; background: #08080a; }
        .v2-glow { position: absolute; inset: -30%; pointer-events: none;
          background: radial-gradient(40% 40% at 30% 40%, rgba(255,122,26,.16), transparent 70%),
                      radial-gradient(35% 35% at 70% 60%, rgba(255,179,71,.10), transparent 70%);
          animation: v2glow 18s ease-in-out infinite alternate; }
        .v2-grid { position: absolute; inset: 0; pointer-events: none; opacity: .5; background-size: 32px 32px;
          background-image: linear-gradient(rgba(255,255,255,.04) 1px, transparent 1px), linear-gradient(90deg, rgba(255,255,255,.04) 1px, transparent 1px);
          -webkit-mask-image: radial-gradient(ellipse at center, #000 40%, transparent 100%);
          mask-image: radial-gradient(ellipse at center, #000 40%, transparent 100%);
          animation: v2grid 30s linear infinite; }
        @keyframes v2glow { from { transform: translate3d(-4%, -3%, 0) scale(1); } to { transform: translate3d(4%, 3%, 0) scale(1.08); } }
        @keyframes v2grid { to { background-position: 32px 32px; } }
        .v2-cursor { display: inline-block; width: 2px; height: 1em; margin-right: -2px; vertical-align: -0.12em; background: #ffb347; animation: v2blink 1s ease-in-out infinite; }
        @keyframes v2blink { 0%, 100% { opacity: .8; } 50% { opacity: .1; } }
        .v2-dot { animation: v2dot 1.2s ease-in-out infinite; }
        @keyframes v2dot { 0%, 80%, 100% { opacity: .2; } 40% { opacity: 1; } }
        @media (prefers-reduced-motion: reduce) { .v2-glow, .v2-grid, .v2-cursor, .v2-dot { animation: none; } }
      `}</style>
      <div className="mx-auto max-w-4xl">
        <Suspense fallback={<p className="text-sm text-zinc-500">Loading...</p>}>
          <Timeline />
        </Suspense>
      </div>
    </main>
  );
}
