import { useEffect, useRef, useState } from "react";
import { fmt } from "./fmt.js";

// phase-folded light curve: binned flux (dots) + the box model CI measured (line)
const M = { l: 58, r: 12, t: 12, b: 38 };

function ticks(lo, hi, n) {
  const step0 = (hi - lo) / n, p = 10 ** Math.floor(Math.log10(step0)), e = step0 / p;
  const step = (e >= 5 ? 10 : e >= 2 ? 5 : e >= 1.5 ? 2 : 1) * p, out = [];
  for (let t = Math.ceil(lo / step) * step; t <= hi + 1e-9; t += step) out.push(+t.toPrecision(12));
  return out;
}

export default function Chart({ c }) {
  const [on, setOn] = useState(null);
  const box = useRef(null);
  const [W, setW] = useState(640);
  useEffect(() => {
    // below 640px wide the viewBox matches the real width, so labels stay 11px instead of shrinking
    const o = new ResizeObserver(([e]) => setW(Math.min(640, Math.round(e.contentRect.width)) || 640));
    o.observe(box.current);
    return () => o.disconnect();
  }, []);
  const H = W < 640 ? 240 : 270;
  const pts = c.vet.fold, depth = c.vet.depth_ppm, h = c.duration_hours / 2;
  const x0 = pts[0][0], x1 = pts[pts.length - 1][0];
  let y0 = Math.min(...pts.map((p) => p[1]), -depth), y1 = Math.max(...pts.map((p) => p[1]), 0);
  const pad = (y1 - y0) * 0.1;
  y0 -= pad;
  y1 += pad;
  const X = (v) => M.l + ((v - x0) / (x1 - x0)) * (W - M.l - M.r);
  const Y = (v) => M.t + ((y1 - v) / (y1 - y0)) * (H - M.t - M.b);
  const model = `M${X(x0)},${Y(0)}H${X(Math.max(-h, x0))}V${Y(-depth)}H${X(Math.min(h, x1))}V${Y(0)}H${X(x1)}`;

  const move = (e) => {
    const r = e.currentTarget.getBoundingClientRect(), x = ((e.clientX - r.left) / r.width) * W;
    let i = 0;
    pts.forEach((p, j) => Math.abs(X(p[0]) - x) < Math.abs(X(pts[i][0]) - x) && (i = j));
    setOn(i);
  };
  const label = "fill-muted text-[11px]";

  return (
    <>
      <div aria-hidden className="mb-1 flex gap-5 text-xs text-ink-2">
        <span className="inline-flex items-center gap-1.5"><i className="size-2 rounded-full bg-series-1" />Binned flux</span>
        <span className="inline-flex items-center gap-1.5"><i className="h-0.5 w-4 rounded bg-series-2" />Box model, {fmt(depth)} ppm deep</span>
      </div>
      <div ref={box} className="relative">
        <svg viewBox={`0 0 ${W} ${H}`} role="img" aria-labelledby="ct cd" className="block w-full touch-pan-y" onPointerDown={move} onPointerMove={move} onPointerLeave={() => setOn(null)}>
          <title id="ct">Phase-folded light curve of TIC {c.tic}</title>
          <desc id="cd">
            Flux around mid-transit, folded at {c.period_days} days: a {fmt(depth)} ppm dip lasting {fmt(c.duration_hours, 2)} hours, stacked over {c.vet.n_transits} transits.
          </desc>
          {ticks(y0, y1, 5).map((t) => (
            <g key={t}>
              <line x1={M.l} x2={W - M.r} y1={Y(t)} y2={Y(t)} className="stroke-line" />
              <text x={M.l - 8} y={Y(t) + 4} textAnchor="end" className={label}>{fmt(t)}</text>
            </g>
          ))}
          {ticks(x0, x1, W < 480 ? 4 : 6).map((t) => (
            <text key={t} x={X(t)} y={H - M.b + 16} textAnchor="middle" className={label}>{fmt(t, Math.abs(t) < 1 && t ? 1 : 0)}</text>
          ))}
          <text x={(M.l + W - M.r) / 2} y={H - 4} textAnchor="middle" className={label}>Hours from mid-transit</text>
          <text transform={`translate(12 ${(M.t + H - M.b) / 2}) rotate(-90)`} textAnchor="middle" className={label}>Flux − 1 (ppm)</text>
          <path d={model} className="fill-none stroke-series-2 stroke-2" strokeLinejoin="round" />
          {on != null && <line x1={X(pts[on][0])} x2={X(pts[on][0])} y1={M.t} y2={H - M.b} className="stroke-muted" />}
          {pts.map(([x, y], i) => (
            <circle key={x} cx={X(x)} cy={Y(y)} r={i === on ? 6 : 4} className="fill-series-1 stroke-surface stroke-2" />
          ))}
        </svg>
        {on != null && (
          <div
            role="tooltip"
            className="pointer-events-none absolute rounded-md bg-ink px-2 py-1 text-xs whitespace-nowrap text-surface tabular-nums"
            style={{
              left: `${(X(pts[on][0]) / W) * 100}%`,
              top: `calc(${(Y(pts[on][1]) / H) * 100}% - 10px)`,
              transform: `translate(${X(pts[on][0]) > W * 0.7 ? "-100%" : "8px"}, -100%)`,
            }}
          >
            {fmt(pts[on][0], 2)} h · {fmt(pts[on][1])} ppm
          </div>
        )}
      </div>
      <details className="mt-2 text-sm">
        <summary className="cursor-pointer">Data table</summary>
        <table className="tabular-nums">
          <thead><tr><th className="px-2 text-right font-medium text-muted">Hours</th><th className="px-2 text-right font-medium text-muted">Flux − 1 (ppm)</th></tr></thead>
          <tbody>{pts.map(([x, y]) => <tr key={x}><td className="px-2 text-right">{fmt(x, 2)}</td><td className="px-2 text-right">{fmt(y)}</td></tr>)}</tbody>
        </table>
      </details>
    </>
  );
}
