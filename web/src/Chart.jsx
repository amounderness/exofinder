import { useEffect, useRef, useState } from "react";
import { fmt } from "./fmt.js";

const M = { l: 58, r: 12, t: 12, b: 38 };

function ticks(lo, hi, n) {
  const step0 = (hi - lo) / n, p = 10 ** Math.floor(Math.log10(step0)), e = step0 / p;
  const step = (e >= 5 ? 10 : e >= 2 ? 5 : e >= 1.5 ? 2 : 1) * p, out = [];
  for (let t = Math.ceil(lo / step) * step; t <= hi + 1e-9; t += step) out.push(+t.toPrecision(12));
  return out;
}

// below 640px wide the viewBox matches the real width, so labels stay 11px instead of shrinking
function useWidth() {
  const box = useRef(null);
  const [W, setW] = useState(640);
  useEffect(() => {
    const o = new ResizeObserver(([e]) => setW(Math.min(640, Math.round(e.contentRect.width)) || 640));
    o.observe(box.current);
    return () => o.disconnect();
  }, []);
  return [box, W];
}

// axes, grid, hover crosshair + tooltip and a data table around one folded light curve
function Plot({ id, pts, legend, title, desc, xLabel, xCol, xFmt, yMin, under, over, dots }) {
  const [on, setOn] = useState(null);
  const [box, W] = useWidth();
  const H = W < 640 ? 240 : 270;
  const x0 = pts[0][0], x1 = pts[pts.length - 1][0];
  let y0 = Math.min(...pts.map((p) => p[1]), yMin), y1 = Math.max(...pts.map((p) => p[1]), 0);
  const pad = (y1 - y0) * 0.1;
  y0 -= pad;
  y1 += pad;
  const X = (v) => M.l + ((v - x0) / (x1 - x0)) * (W - M.l - M.r);
  const Y = (v) => M.t + ((y1 - v) / (y1 - y0)) * (H - M.t - M.b);
  const move = (e) => {
    const r = e.currentTarget.getBoundingClientRect(), x = ((e.clientX - r.left) / r.width) * W;
    let i = 0;
    pts.forEach((p, j) => Math.abs(X(p[0]) - x) < Math.abs(X(pts[i][0]) - x) && (i = j));
    setOn(i);
  };
  const label = "fill-muted text-[11px]";
  return (
    <>
      <div aria-hidden className="mb-1 flex flex-wrap gap-x-5 gap-y-1 text-xs text-ink-2">{legend}</div>
      <div ref={box} className="relative">
        <svg viewBox={`0 0 ${W} ${H}`} role="img" aria-labelledby={`${id}t ${id}d`} className="block w-full touch-pan-y" onPointerDown={move} onPointerMove={move} onPointerLeave={() => setOn(null)}>
          <title id={`${id}t`}>{title}</title>
          <desc id={`${id}d`}>{desc}</desc>
          {under?.(X, Y, H)}
          {ticks(y0, y1, 5).map((t) => (
            <g key={t}>
              <line x1={M.l} x2={W - M.r} y1={Y(t)} y2={Y(t)} className="stroke-line" />
              <text x={M.l - 8} y={Y(t) + 4} textAnchor="end" className={label}>{fmt(t)}</text>
            </g>
          ))}
          {ticks(x0, x1, W < 480 ? 4 : 6).map((t) => (
            <text key={t} x={X(t)} y={H - M.b + 16} textAnchor="middle" className={label}>{xFmt(t)}</text>
          ))}
          <text x={(M.l + W - M.r) / 2} y={H - 4} textAnchor="middle" className={label}>{xLabel}</text>
          <text transform={`translate(12 ${(M.t + H - M.b) / 2}) rotate(-90)`} textAnchor="middle" className={label}>Flux − 1 (ppm)</text>
          {over(X, Y)}
          {on != null && <line x1={X(pts[on][0])} x2={X(pts[on][0])} y1={M.t} y2={H - M.b} className="stroke-muted" />}
          {dots
            ? pts.map(([x, y], i) => <circle key={x} cx={X(x)} cy={Y(y)} r={i === on ? 6 : 4} className="fill-series-1 stroke-surface stroke-2" />)
            : on != null && <circle cx={X(pts[on][0])} cy={Y(pts[on][1])} r={4} className="fill-series-1 stroke-surface stroke-2" />}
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
            {xCol[1](pts[on][0])} · {fmt(pts[on][1])} ppm
          </div>
        )}
      </div>
      <details className="mt-2 text-sm">
        <summary className="cursor-pointer">Data table</summary>
        <table className="tabular-nums">
          <thead><tr><th className="px-2 text-right font-medium text-muted">{xCol[0]}</th><th className="px-2 text-right font-medium text-muted">Flux − 1 (ppm)</th></tr></thead>
          <tbody>{pts.map(([x, y]) => <tr key={x}><td className="px-2 text-right">{xCol[1](x)}</td><td className="px-2 text-right">{fmt(y)}</td></tr>)}</tbody>
        </table>
      </details>
    </>
  );
}

// the transit up close: binned flux (dots) + the box model the judge measured (line)
export default function Chart({ c }) {
  const pts = c.vet.fold, depth = c.vet.depth_ppm, h = c.duration_hours / 2;
  return (
    <Plot
      id="ct"
      pts={pts}
      dots
      yMin={-depth}
      legend={<>
        <span className="inline-flex items-center gap-1.5"><i className="size-2 rounded-full bg-series-1" />Binned flux</span>
        <span className="inline-flex items-center gap-1.5"><i className="h-0.5 w-4 rounded bg-series-2" />Box model, {fmt(depth)} ppm deep</span>
      </>}
      title={`Phase-folded light curve of TIC ${c.tic}`}
      desc={`Flux around mid-transit, folded at ${c.period_days} days: a ${fmt(depth)} ppm dip lasting ${fmt(c.duration_hours, 2)} hours, stacked over ${c.vet.n_transits} transits.`}
      xLabel="Hours from mid-transit"
      xFmt={(t) => fmt(t, Math.abs(t) < 1 && t ? 1 : 0)}
      xCol={["Hours", (x) => `${fmt(x, 2)} h`]}
      over={(X, Y) => {
        const x0 = pts[0][0], x1 = pts[pts.length - 1][0];
        return <path d={`M${X(x0)},${Y(0)}H${X(Math.max(-h, x0))}V${Y(-depth)}H${X(Math.min(h, x1))}V${Y(0)}H${X(x1)}`} className="fill-none stroke-series-2 stroke-2" strokeLinejoin="round" />;
      }}
    />
  );
}

// the whole orbit: shows a second eclipse anywhere, which a planet can't make (it is all but dark)
export function OrbitChart({ c }) {
  const pts = c.vet.orbit, depth = c.vet.depth_ppm, w = c.duration_hours / 24 / c.period_days / 2;
  const band = (X, H, at, text) => (
    <g key={text}>
      <rect x={X(at - w)} width={Math.max(X(at + w) - X(at - w), 2)} y={M.t} height={H - M.t - M.b} className="fill-surface-2" />
      <text x={X(at)} y={M.t + 11} textAnchor="middle" className="fill-muted text-[11px]">{text}</text>
    </g>
  );
  return (
    <Plot
      id="co"
      pts={pts}
      yMin={-depth}
      legend={<>
        <span className="inline-flex items-center gap-1.5"><i className="h-0.5 w-4 rounded bg-series-1" />Binned flux over the whole orbit</span>
        <span className="inline-flex items-center gap-1.5"><i className="h-0 w-4 border-t-2 border-dashed border-series-2" />This dip's depth</span>
      </>}
      title={`Whole orbit of TIC ${c.tic}`}
      desc={`Flux over a whole ${c.period_days}-day orbit. The transit sits at phase 0; a planet shows almost nothing elsewhere, a second star shows a second eclipse, usually near phase 0.5.`}
      xLabel="Orbital phase (0 = this dip, 0.5 = halfway round)"
      xFmt={(t) => fmt(t, 2)}
      xCol={["Phase", (x) => `phase ${fmt(x, 3)}`]}
      under={(X, Y, H) => [band(X, H, 0, "this dip"), band(X, H, 0.5, "halfway")]}
      over={(X, Y) => (
        <>
          <line x1={X(pts[0][0])} x2={X(pts[pts.length - 1][0])} y1={Y(-depth)} y2={Y(-depth)} className="stroke-series-2 stroke-2" strokeDasharray="5 4" />
          <polyline points={pts.map(([x, y]) => `${X(x)},${Y(y)}`).join(" ")} className="fill-none stroke-series-1 stroke-2" strokeLinejoin="round" />
        </>
      )}
    />
  );
}
