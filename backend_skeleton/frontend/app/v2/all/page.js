"use client";
import { useEffect, useState } from "react";
import { useRouter } from "next/navigation";
import { api } from "@/lib/api";

const W = 760, H = 380, L = 56, R = 90, T = 24, B = 48;
const X_MIN = -60, X_MAX = 5;
const x = (m) => L + ((m - X_MIN) / (X_MAX - X_MIN)) * (W - L - R);
const X_TICKS = [-60, -50, -40, -30, -20, -10, 0, 5];
const nameOf = (id) => id.replace(/^INC-/, "Error ");
const titleOf = (s) => (typeof s === "string" ? s.split(": error rate")[0].trim() : "") || null;
const NICE_STEPS = [0.1, 0.2, 0.25, 0.5, 1, 2, 2.5, 5, 10, 20, 25, 50];
const axis = (peak) => {
  const target = Math.min(100, Math.max(0.5, peak * 1.1));
  const step = NICE_STEPS.find((s) => Math.ceil(target / s - 1e-9) <= 5) ?? 50;
  const n = Math.ceil(target / step - 1e-9);
  return { top: n * step, step, n };
};
const clock = (ws, m) => {
  const t = Date.parse(ws);
  return Number.isNaN(t) ? null
    : new Intl.DateTimeFormat("en-GB", { hour: "2-digit", minute: "2-digit", hourCycle: "h23", timeZone: "Asia/Dhaka" })
        .format(new Date(t + m * 60000));
};

export default function AllErrors() {
  const router = useRouter();
  const [data, setData] = useState(null);
  const [hover, setHover] = useState(null);

  useEffect(() => {
    let live = true;
    (async () => {
      const l = await api("/incidents", { user: "sre-demo" });
      if (!l.ok || !Array.isArray(l.data)) { if (live) setData(false); return; }
      const all = await Promise.all(l.data.map(async (i) => {
        const t = await api("/incidents/" + encodeURIComponent(i.id) + "/timeline", { user: "sre-demo" });
        const points = t.ok
          ? (t.data?.points || []).filter((p) => p.minute_offset >= X_MIN && p.minute_offset <= X_MAX)
          : [];
        return { id: i.id, title: titleOf(i.summary), points, windowStart: t.ok ? t.data?.window_start : undefined,
                 peak: Math.max(0, ...points.map((p) => p.error_rate)) };
      }));
      if (live) setData({ series: all.filter((s) => s.points.length), skipped: all.filter((s) => !s.points.length).map((s) => s.id),
                         windowStart: all.find((s) => s.windowStart)?.windowStart });
    })();
    return () => { live = false; };
  }, []);

  const series = data?.series || [];
  const { top: yMax, step, n } = axis(Math.max(0, ...series.map((s) => s.peak * 100)));
  const y = (pct) => T + (1 - pct / yMax) * (H - T - B);
  const top = new Set([...series].sort((a, b) => b.peak - a.peak).slice(0, 3).map((s) => s.id));
  const shown = hover ? series.find((s) => s.id === hover) : null;
  const rank = (s) => (hover === s.id ? 2 : top.has(s.id) ? 1 : 0);
  const drawOrder = [...series].sort((a, b) => rank(a) - rank(b));

  const labels = series
    .filter((s) => top.has(s.id) || hover === s.id)
    .map((s) => ({ s, y: y(s.points[s.points.length - 1].error_rate * 100) }))
    .sort((a, b) => a.y - b.y);
  labels.forEach((l, i) => { if (i && l.y < labels[i - 1].y + 13) l.y = labels[i - 1].y + 13; });

  const open = (id, e) => {
    if (e?.nativeEvent?.pointerType === "touch" && hover !== id) { setHover(id); return; }
    router.push("/v2?id=" + encodeURIComponent(id));
  };
  const mouseOnly = (fn) => (e) => { if (e.pointerType === "mouse") fn(); };

  return (
    <main className="min-h-screen bg-[#0a0a0c] text-zinc-100 font-sans px-6 py-10">
      <style>{`
        @keyframes v2draw { to { stroke-dashoffset: 0; } }
        @keyframes v2fade { from { opacity: 0; transform: translateY(6px); } to { opacity: 1; transform: none; } }
        .v2-draw { stroke-dasharray: 1; stroke-dashoffset: 1; animation: v2draw 2.2s cubic-bezier(.4,0,.2,1) .3s forwards; }
        .v2-fade { animation: v2fade .8s ease-out both; }
      `}</style>
      <div className="mx-auto max-w-4xl">
        <section className="v2-fade rounded-2xl border border-white/10 bg-white/[0.03] p-6 shadow-[0_0_60px_-20px_rgba(255,122,26,0.35)]">
          <h1 className="text-lg font-semibold tracking-tight">
            All errors <span className="text-zinc-400 font-normal">· failing requests</span>
          </h1>
          {data === null && <p className="mt-4 text-sm text-zinc-500">Loading...</p>}
          {data === false && <p className="mt-4 text-sm text-zinc-400">Could not load the errors.</p>}
          {data && series.length === 0 && (
            <p className="mt-4 text-sm text-zinc-400">No minute-by-minute data for any error, so there is nothing to graph.</p>
          )}
          {data && series.length > 0 && (
            <>
              <p className="mt-2 min-h-5 text-sm text-zinc-300">
                {shown
                  ? nameOf(shown.id) + (shown.title ? " · " + shown.title : "") + " · " + (shown.peak * 100).toFixed(1) + "% failing"
                  : "Point at or tap a line to see which error it is. Click it to open that error."}
              </p>
              <svg viewBox={`0 0 ${W} ${H}`} className="mt-2 w-full h-auto" role="img"
                   aria-label="Share of failing requests in percent for every error, minutes from minus 60 to plus 5">
                <defs>
                  <linearGradient id="v2allline" gradientUnits="userSpaceOnUse" x1={L} y1="0" x2={W - R} y2="0">
                    <stop offset="0%" stopColor="#ff7a1a" />
                    <stop offset="100%" stopColor="#ffb347" />
                  </linearGradient>
                  <filter id="v2allglow" x="-20%" y="-20%" width="140%" height="140%">
                    <feGaussianBlur stdDeviation="5" />
                  </filter>
                </defs>

                {Array.from({ length: n + 1 }, (_, i) => i).map((i) => {
                  const v = i * step;
                  return (
                    <g key={i}>
                      <line x1={L} x2={W - R} y1={y(v)} y2={y(v)} stroke="#ffffff" strokeOpacity="0.07" />
                      <text x={L - 10} y={y(v) + 4} textAnchor="end" fontSize="11" fill="#8b8b95">{+v.toFixed(2)}%</text>
                    </g>
                  );
                })}
                {X_TICKS.map((m) => (
                  <text key={m} x={x(m)} y={H - B + 20} textAnchor="middle" fontSize="11" fill="#8b8b95">
                    {clock(data.windowStart, m) ?? (m > 0 ? "+" + m : m)}
                  </text>
                ))}
                <text x={(L + W - R) / 2} y={H - 6} textAnchor="middle" fontSize="11" fill="#6b6b75">
                  {clock(data.windowStart, 0) ? "Dhaka time" : "Minutes (0 = when we started watching)"}
                </text>

                {drawOrder.map((s, i) => {
                  const d = s.points
                    .map((p, k) => (k ? "L" : "M") + x(p.minute_offset).toFixed(1) + " " + y(p.error_rate * 100).toFixed(1))
                    .join(" ");
                  const active = hover === s.id;
                  const bright = hover ? active : top.has(s.id);
                  const delay = { animationDelay: 0.3 + i * 0.08 + "s", transition: "opacity .3s, stroke-width .3s" };
                  return (
                    <g key={s.id}>
                      {bright && (
                        <path d={d} fill="none" stroke="url(#v2allline)" strokeWidth="6" strokeLinecap="round"
                              strokeLinejoin="round" pathLength="1" filter="url(#v2allglow)" opacity="0.55"
                              className="v2-draw" style={delay} />
                      )}
                      <path d={d} fill="none" stroke="url(#v2allline)" strokeWidth={active ? 3.5 : bright ? 2.5 : 1.5}
                            strokeLinecap="round" strokeLinejoin="round" pathLength="1"
                            opacity={bright ? 1 : 0.22} className="v2-draw" style={delay} />
                      <path d={d} fill="none" stroke="transparent" strokeWidth="14" style={{ cursor: "pointer" }}
                            onPointerEnter={mouseOnly(() => setHover(s.id))}
                            onPointerLeave={mouseOnly(() => setHover(null))}
                            onClick={(e) => open(s.id, e)} />
                    </g>
                  );
                })}

                {labels.map(({ s, y: ly }) => {
                  const last = s.points[s.points.length - 1].minute_offset;
                  const lit = hover ? hover === s.id : top.has(s.id);
                  return (
                    <text key={s.id} x={x(last) + 8} y={ly + 4} fontSize="12" fill={lit ? "#ffb347" : "#8b8b95"}
                          style={{ cursor: "pointer", transition: "fill .3s" }}
                          onPointerEnter={mouseOnly(() => setHover(s.id))}
                          onPointerLeave={mouseOnly(() => setHover(null))}
                          onClick={(e) => open(s.id, e)}>
                      {nameOf(s.id)}
                    </text>
                  );
                })}
              </svg>
              <div className="mt-4 flex flex-wrap gap-2">
                {series.map((s) => (
                  <button key={s.id} type="button" title={s.title || undefined}
                          onPointerEnter={mouseOnly(() => setHover(s.id))}
                          onPointerLeave={mouseOnly(() => setHover(null))}
                          onClick={(e) => open(s.id, e)}
                          className={"rounded-full border px-3 py-1 text-sm transition-colors duration-300 " +
                            (hover === s.id
                              ? "border-[#ff7a1a]/70 bg-[#ff7a1a]/15 text-[#ffb347]"
                              : "border-white/10 bg-white/5 text-zinc-300 hover:border-[#ff7a1a]/40")}>
                    {nameOf(s.id)}
                  </button>
                ))}
              </div>
              <p className="mt-3 text-xs text-zinc-500">The quiet level before the failure is simulated.</p>
              {data.skipped.length > 0 && (
                <p className="mt-2 text-xs text-zinc-500">
                  No minute-by-minute data for {data.skipped.map(nameOf).join(", ")}, so they are not shown.
                </p>
              )}
            </>
          )}
        </section>
      </div>
    </main>
  );
}
