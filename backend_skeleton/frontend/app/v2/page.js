"use client";
import { Suspense, useEffect, useState } from "react";
import { useSearchParams } from "next/navigation";
import { api } from "@/lib/api";

const W = 720, H = 340, L = 56, R = 24, T = 36, B = 48;
const X_MIN = -60, X_MAX = 5;
const x = (m) => L + ((m - X_MIN) / (X_MAX - X_MIN)) * (W - L - R);
const X_TICKS = [-60, -50, -40, -30, -20, -10, 0, 5];
const pct = (n) => (n * 100).toFixed(1) + "%";
const num = (n) => typeof n === "number" && Number.isFinite(n);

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

  useEffect(() => {
    let live = true;
    setRes(null);
    setInd(null);
    api("/incidents/" + encodeURIComponent(id) + "/timeline", { user: "sre-demo" })
      .then((r) => { if (live) setRes(r); });
    api("/incidents/" + encodeURIComponent(id) + "/indicator", { user: "sre-demo" })
      .then((r) => { if (live) setInd(r.ok ? r.data?.indicator || r.data : null); });
    return () => { live = false; };
  }, [id]);

  const points = res?.ok ? res.data?.points || [] : [];
  const boxes = [
    num(ind?.error_rate) && ["Failing requests", pct(ind.error_rate)],
    num(ind?.burn_rate) && ["How bad", ind.burn_rate <= 1 ? "Within the allowed level" : (ind.burn_rate >= 10 ? Math.round(ind.burn_rate) : ind.burn_rate.toFixed(1)) + "x worse than allowed"],
    num(ind?.error_budget_consumed) && ["Error allowance used", pct(ind.error_budget_consumed)],
    num(ind?.failed) && num(ind?.counted) && ["Requests that failed", ind.failed.toLocaleString("en-US") + " of " + ind.counted.toLocaleString("en-US")],
  ].filter(Boolean);

  return (
    <section className="v2-fade rounded-2xl border border-white/10 bg-white/[0.03] p-6 shadow-[0_0_60px_-20px_rgba(255,122,26,0.35)]">
      <h1 className="text-lg font-semibold tracking-tight">
        {id.replace(/^INC-/, "Incident ")} <span className="text-zinc-400 font-normal">· failing requests</span>
      </h1>
      <div className="mt-4">
        {!res && <p className="text-sm text-zinc-500">Loading...</p>}
        {res && !res.ok && (
          <p className="text-sm text-zinc-400">{res.data?.message || "Could not load the timeline."}</p>
        )}
        {res?.ok && points.length === 0 && (
          <p className="text-sm text-zinc-400">
            No per-minute data for this incident, so there is nothing to graph.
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
      <div className="mx-auto max-w-3xl">
        <Suspense fallback={<p className="text-sm text-zinc-500">Loading...</p>}>
          <Timeline />
        </Suspense>
      </div>
    </main>
  );
}
