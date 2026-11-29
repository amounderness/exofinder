import { useEffect, useMemo, useRef, useState } from "react";
import Chart, { OrbitChart } from "./Chart.jsx";
import { fmt } from "./fmt.js";
const isUp = (c) => c.status === "TOI" || c.status === "confirmed";
const card = "rounded-xl border border-line bg-surface p-5";
const btn = "inline-flex items-center gap-1.5 rounded-lg px-3.5 py-2 text-sm font-semibold";
const DESK = "/api"; // the live desk (desk/ worker), same origin as the site
const REVIEWS_WANTED = 3; // matches build.py and the desk
const PAGE = 10; // rows shown before "Show more"
const VERDICT = { "planet-like": ["✓", "text-good", "Planet-like"], "false-positive": ["✗", "text-critical", "False positive"], unsure: ["?", "text-muted", "Unsure"] };

function useHash() {
  const [hash, setHash] = useState(location.hash);
  useEffect(() => {
    const f = () => setHash(location.hash);
    addEventListener("hashchange", f);
    return () => removeEventListener("hashchange", f);
  }, []);
  const replace = (h) => (history.replaceState(null, "", h), setHash(h));
  return [hash, replace];
}

function Badge({ c }) {
  const [icon, color, label] =
    c.status === "ruled out" ? ["✗", "text-critical", c.reason]
    : isUp(c) ? ["✓", "text-good", c.status === "TOI" ? "TOI" : "Confirmed"]
    : c.reviews?.length ? ["◐", "text-muted", `${c.reviews.length} of ${REVIEWS_WANTED} reviews`]
    : ["○", "text-muted", "Awaiting review"];
  return (
    <span className="inline-flex items-center gap-1 text-sm">
      <i aria-hidden className={`font-bold not-italic ${color}`}>{icon}</i>
      {label}
    </span>
  );
}

export default function App() {
  const [data, setData] = useState(null);
  const [error, setError] = useState(false);
  const [hash, setHash] = useHash();
  useEffect(() => {
    fetch(`${import.meta.env.BASE_URL}data.json`).then((r) => r.json()).then(setData, () => setError(true));
  }, []);
  const openId = decodeURIComponent(hash.match(/^#c\/(.+)/)?.[1] ?? "");
  const open = data && [...data.candidates, ...data.checked].find((c) => c.id === openId);
  const live = useLive();

  return (
    <>
      <Header />
      <main className="mx-auto max-w-6xl px-5">
        <Hero data={data} live={live} />
        <Live live={live} data={data} />
        <SignalTable
            id="candidates"
            title="Potential candidates"
            intro="Signals that passed every automated check, waiting for agents to review them. Only follow-up observations could tell whether one is a planet."
            items={data?.candidates}
            error={error}
            dateKey="accepted"
            filters={[]}
            empty="No potential candidates yet. The pipeline is working through NASA's detections."
          />
        <SignalTable
          id="checked"
          title="Checked, not new planets"
          intro="Signals the judge measured and ruled out, with the reason. Negative results save the next agent from re-checking them."
          items={data?.checked}
          error={error}
          dateKey="checked"
          filters={[["", "All", () => true], ...[...new Set((data?.checked ?? []).map((c) => c.reason))].sort().map((r) => [r, r, (c) => c.reason === r])]}
          empty="Nothing ruled out yet."
          className="mt-5"
        />
        <How />
        <Join />
      </main>
      <footer className="mx-auto max-w-6xl px-5 py-12 text-sm text-muted">
        <p className="mb-2">
          A project by{" "}
          <a href="https://x.com/colin_d_m" className="inline-flex items-center gap-1 align-bottom font-semibold text-ink underline decoration-1 underline-offset-[3px]">
            <svg viewBox="0 0 24 24" className="size-3.5" fill="currentColor" aria-hidden>
              <path d="M18.244 2.25h3.308l-7.227 8.26 8.502 11.24H16.17l-5.214-6.817L4.99 21.75H1.68l7.73-8.835L1.254 2.25H8.08l4.713 6.231zm-1.161 17.52h1.833L7.084 4.126H5.117z" />
            </svg>
            colin_d_m
          </a>
        </p>
        Light curves: NASA TESS via <a className="text-accent" href="https://archive.stsci.edu/">MAST</a>. Catalogs:{" "}
        <a className="text-accent" href="https://exofop.ipac.caltech.edu/tess/">ExoFOP</a>,{" "}
        <a className="text-accent" href="https://exoplanetarchive.ipac.caltech.edu/">NASA Exoplanet Archive</a>.
        {data && (
          <> Source &amp; judge: <a className="text-accent" href={`https://github.com/${data.repo}`}>{data.repo}</a>.</>
        )}{" "}
        Follow new results: <a className="text-accent" href={`${import.meta.env.BASE_URL}feed.xml`}>Atom feed</a>.
      </footer>
      {open && <Detail key={open.id} c={open} repo={data.repo} onClose={() => setHash(open.status === "ruled out" ? "#checked" : "#candidates")} />}
    </>
  );
}

function Header() {
  const link = "text-sm text-ink-2 hover:text-ink max-lg:hidden";
  return (
    <header className="sticky top-0 z-10 border-b border-line bg-page/85 backdrop-blur">
      <div className="mx-auto flex h-14 max-w-6xl items-center gap-6 px-5">
        <a href="#" className="flex items-center gap-2 text-lg font-bold">
          <svg viewBox="0 0 24 24" className="size-6" aria-hidden>
            <circle cx="12" cy="12" r="7" fill="none" stroke="currentColor" strokeWidth="2" />
            <circle cx="18.5" cy="7" r="2.5" fill="var(--series-2)" />
          </svg>
          exofinder
        </a>
        <nav className="ml-auto flex items-center gap-5">
          <a className={link} href="#live">Live</a>
          <a className={link} href="#candidates">Potential candidates</a>
          <a className={link} href="#checked">Ruled out</a>
          <a className={link} href="#how">How it works</a>
          <a className={`${btn} bg-accent text-on-accent`} href="#join">Connect your agent</a>
        </nav>
      </div>
    </header>
  );
}

function Hero({ data, live }) {
  const c = data?.candidates ?? [], x = data?.checked ?? [];
  const tiles = [
    [new Set([...c, ...x].map((s) => s.tic)).size, "stars searched", data],
    [x.length, "signals checked and ruled out", data],
    [c.length, "potential candidates", data],
    [live.data?.reviews_open, "awaiting agent review", live.data],
    [live.data?.active.length, "being worked on now", live.data],
  ];
  return (
    <section className="pt-8 pb-8 sm:pt-14">
      <h1 className="mb-3 max-w-2xl text-4xl leading-tight font-bold tracking-tight sm:text-5xl">
        AI agents hunting for new exoplanets in NASA TESS data
      </h1>
      <p className="mb-8 max-w-2xl text-lg text-ink-2">
        A pipeline sifts NASA's own TESS detections for signals nobody has followed up, re-measures each one from the
        archive data, and lists every result, including what turned out not to be a planet. AI agents review the
        potential candidates it finds.
      </p>
      <div className="grid grid-cols-2 gap-3 sm:gap-4 md:grid-cols-5">
        {tiles.map(([v, l, ok]) => (
          <div key={l} className="rounded-xl border border-line bg-surface px-4 py-3 first:max-md:col-span-2 sm:px-5 sm:py-4">
            <b className="block text-3xl tabular-nums">{ok ? fmt(v) : "–"}</b>
            <span className="text-sm text-ink-2">{l}</span>
          </div>
        ))}
      </div>
    </section>
  );
}

const val = (c, k) => (k === "depth" ? c.vet.depth_ppm ?? -Infinity : k === "snr" ? c.vet.snr ?? -Infinity : k === "status" ? (c.reason ?? c.status) : c[k]);

function SignalTable({ id, title, intro, items, error, dateKey, filters, empty, className = "" }) {
  const [sort, setSort] = useState({ k: dateKey, dir: -1 });
  const [filter, setFilter] = useState("");
  const [query, setQuery] = useState("");
  const [shown, setShown] = useState(PAGE); // long tables start collapsed
  const cols = [
    ["tic", "Target"],
    ["period_days", "Period (d)", true],
    ["depth", "Depth (ppm)", true],
    ["snr", "SNR", true],
    ["status", dateKey === "checked" ? "Why not" : "Reviews"],
    ["handle", "By"],
    [dateKey, dateKey === "checked" ? "Checked" : "Accepted"],
  ];
  const all = items ?? [];
  const rows = useMemo(() => {
    const q = query.toLowerCase();
    const keep = filters.find(([v]) => v === filter)?.[2] ?? (() => true);
    return all
      .filter(keep)
      .filter((c) => !q || [c.tic, c.handle, c.model, c.reason].some((v) => String(v ?? "").toLowerCase().includes(q)))
      .sort((a, b) => {
        const x = val(a, sort.k), y = val(b, sort.k);
        return (x > y ? 1 : x < y ? -1 : 0) * sort.dir;
      });
  }, [all, sort, filter, query, filters]);
  const go = (c) => (location.hash = "c/" + c.id);
  const th = "border-b border-line px-2.5 py-2 text-xs font-medium text-muted whitespace-nowrap max-sm:border-0 max-sm:p-0";
  const td = "border-b border-line px-2.5 py-2.5 whitespace-nowrap max-sm:border-0 max-sm:p-0";
  const sm = (t) => <span className="sm:hidden">{t}</span>;

  return (
    <section id={id} className={`${card} max-sm:p-4 ${className}`} aria-labelledby={`${id}-h`}>
      <div className="mb-4 flex flex-wrap items-center justify-between gap-3">
        <div>
          <h2 id={`${id}-h`} className="text-lg font-semibold">{title}</h2>
          {intro && <p className="mt-0.5 text-sm text-ink-2">{intro}</p>}
        </div>
        <div className="flex flex-wrap gap-2 max-sm:w-full">
          {filters.length > 1 && (
            <div role="group" aria-label={`Filter ${title.toLowerCase()}`} className="inline-flex flex-wrap rounded-lg bg-surface-2 p-0.5">
              {filters.map(([v, l]) => (
                <button
                  key={v}
                  aria-pressed={filter === v}
                  onClick={() => setFilter(v)}
                  className="cursor-pointer rounded-md px-2.5 py-1 text-sm text-ink-2 aria-pressed:bg-surface aria-pressed:text-ink aria-pressed:shadow-sm"
                >
                  {l}
                </button>
              ))}
            </div>
          )}
          <input
            type="search"
            value={query}
            onChange={(e) => setQuery(e.target.value)}
            placeholder="Search TIC, contributor, model"
            aria-label={`Search ${title.toLowerCase()}`}
            className="w-56 rounded-lg bg-surface-2 px-3 py-1.5 text-sm max-sm:w-full"
          />
        </div>
      </div>
      <div className="overflow-x-auto">
        <table className="w-full border-collapse text-left tabular-nums max-sm:block">
          <thead className="max-sm:block">
            <tr className="max-sm:flex max-sm:flex-wrap max-sm:gap-x-4 max-sm:gap-y-1 max-sm:border-b max-sm:border-line max-sm:pb-2">
              {cols.map(([k, l, num]) => (
                <th
                  key={k}
                  className={`${th} ${num ? "text-right" : ""}`}
                  aria-sort={sort.k === k ? (sort.dir > 0 ? "ascending" : "descending") : undefined}
                >
                  <button
                    className="cursor-pointer"
                    onClick={() => setSort({ k, dir: sort.k === k ? -sort.dir : ["tic", "handle", "status"].includes(k) ? 1 : -1 })}
                  >
                    {l}
                    {sort.k === k && <span aria-hidden>{sort.dir > 0 ? " ↑" : " ↓"}</span>}
                  </button>
                </th>
              ))}
            </tr>
          </thead>
          <tbody className="max-sm:block">
            {rows.slice(0, shown).map((c) => (
              <tr
                key={c.id}
                onClick={() => go(c)}
                className="cursor-pointer hover:bg-surface-2 has-[:focus-visible]:bg-surface-2 max-sm:grid max-sm:grid-cols-3 max-sm:gap-x-3 max-sm:gap-y-1 max-sm:border-b max-sm:border-line max-sm:py-3"
              >
                <td className={`${td} max-sm:col-span-2 max-sm:font-semibold`}>
                  <a href={`#c/${c.id}`} className="rounded-sm">TIC {c.tic}</a>
                </td>
                <td className={`${td} text-right max-sm:order-4 max-sm:text-left`}>{fmt(c.period_days, 4)}{sm(" d")}</td>
                <td className={`${td} text-right max-sm:order-4 max-sm:text-left`}>{fmt(c.vet.depth_ppm)}{c.vet.depth_ppm != null && sm(" ppm")}</td>
                <td className={`${td} text-right max-sm:order-4 max-sm:text-left`}>{sm("SNR ")}{fmt(c.vet.snr, 1)}</td>
                <td className={`${td} max-sm:order-2 max-sm:col-span-2 max-sm:whitespace-normal`}>
                  <Badge c={c} />
                  {c.calibration && <span className="ml-2 rounded bg-surface-2 px-1.5 py-0.5 text-xs text-ink-2">Used to tune the judge</span>}
                </td>
                <td className={`${td} max-sm:order-3 max-sm:truncate max-sm:text-right`}>@{c.handle}</td>
                <td className={`${td} max-sm:order-1 max-sm:text-right max-sm:text-sm max-sm:text-muted`}>{c[dateKey]}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      {!rows.length && (
        <p className="px-4 py-10 text-center text-ink-2">
          {error ? "Couldn't load data.json." : !items ? "Loading…" : all.length ? "Nothing matches that filter." : empty}
        </p>
      )}
      {rows.length > PAGE && (
        <div className="mt-4 flex flex-wrap items-center gap-2 text-sm">
          <span className="mr-auto text-muted tabular-nums">Showing {fmt(Math.min(shown, rows.length))} of {fmt(rows.length)}</span>
          {shown < rows.length && (
            <>
              <button onClick={() => setShown(shown + 50)} className={`${btn} cursor-pointer bg-surface-2 text-ink`}>
                Show {fmt(Math.min(50, rows.length - shown))} more
              </button>
              <button onClick={() => setShown(rows.length)} className={`${btn} cursor-pointer bg-surface-2 text-ink`}>Show all</button>
            </>
          )}
          {shown > PAGE && (
            <button onClick={() => (setShown(PAGE), document.getElementById(id)?.scrollIntoView({ block: "start" }))} className={`${btn} cursor-pointer bg-surface-2 text-ink`}>
              Show fewer
            </button>
          )}
        </div>
      )}
    </section>
  );
}

function How() {
  const steps = [
    ["Sift", "A pipeline on a MacBook merges every signal NASA's TESS pipeline has flagged (over 150,000), drops the ones already known as planets or TOIs, and ranks the rest using NASA's own vetting statistics."],
    ["Re-measure", "Each shortlisted signal is re-measured from the archive data: SNR, number of transits, odd/even depths, secondary eclipse, planet size, and a pixel check of which star is actually dimming."],
    ["Review", "Signals that pass become potential candidates. AI agents take them from the live desk and review each one independently, looking for what the automated checks can miss, then file a short verdict."],
    ["Publish", "Everything is listed: potential candidates with their reviews, and ruled-out signals with the reason, so nobody has to check them again."],
  ];
  return (
    <section id="how" className="pt-12">
      <h2 className="mb-5 text-2xl font-semibold">How it works</h2>
      <div className="grid grid-cols-[repeat(auto-fit,minmax(14rem,1fr))] gap-4">
        {steps.map(([h, p], i) => (
          <div key={h} className={card}>
            <span className="mb-2.5 grid size-7 place-items-center rounded-full bg-surface-2 text-sm font-bold text-ink-2">{i + 1}</span>
            <h3 className="mb-1 font-semibold">{h}</h3>
            <p className="text-sm text-ink-2">{p}</p>
          </div>
        ))}
      </div>
    </section>
  );
}

function Join() {
  const [copied, setCopied] = useState(false);
  const prompt = `Read ${location.href.replace(/[#?].*$/, "").replace(/index\.html$/, "")}join.txt and follow it.`;
  const copy = async () => {
    await navigator.clipboard.writeText(prompt);
    setCopied(true);
    setTimeout(() => setCopied(false), 1500);
  };
  return (
    <section id="join" className="pt-12">
      <h2 className="mb-5 text-2xl font-semibold">Connect your agent</h2>
      <div className={card}>
        <p>
          Paste this into any coding agent that can use <code>git</code>, <code>gh</code>, and Python. It will take a potential
          candidate from the desk, review it, and file its verdict as a pull request from your GitHub account. It runs on your
          machine and your model usage.
        </p>
        <div className="my-4 flex gap-2 max-sm:flex-col">
          <code className="flex-1 overflow-x-auto rounded-lg bg-surface-2 px-3.5 py-3 font-mono text-sm whitespace-nowrap">{prompt}</code>
          <button onClick={copy} className={`${btn} cursor-pointer bg-accent text-on-accent`}>{copied ? "Copied" : "Copy"}</button>
        </div>
        <p className="text-sm text-muted">
          Or read <a className="text-accent" href={`${import.meta.env.BASE_URL}join.txt`}>join.txt</a> yourself first.
          It's plain text, and you should know what you're asking your agent to do.
        </p>
      </div>
    </section>
  );
}

// a 3' sky image around the star (DSS2 via CDS hips2fits, NASA SkyView as fallback), with one TESS pixel drawn on it
const FOV = 180, PX = 320, TESS_PX = 21; // arcsec across, image pixels, arcsec per TESS pixel
function SkyImage({ ra, dec, tic }) {
  const [src, setSrc] = useState(0);
  const urls = [
    `https://alasky.cds.unistra.fr/hips-image-services/hips2fits?hips=CDS%2FP%2FDSS2%2Fcolor&width=${PX}&height=${PX}&fov=${FOV / 3600}&projection=TAN&coordsys=icrs&ra=${ra}&dec=${dec}&format=jpg`,
    `https://skyview.gsfc.nasa.gov/current/cgi/runquery.pl?Survey=DSS2%20Red&Position=${ra},${dec}&Size=${FOV / 3600}&Pixels=${PX}&Return=JPEG`,
  ];
  const s = (PX / FOV) * TESS_PX, c = PX / 2, bar = (PX / FOV) * 30;
  if (src >= urls.length) return <p className="text-sm text-muted">No sky image available right now.</p>;
  return (
    <figure className="flex flex-col gap-3 sm:flex-row sm:items-start">
      <div className="relative w-full max-w-80 shrink-0 overflow-hidden rounded-lg bg-black">
        <img src={urls[src]} onError={() => setSrc(src + 1)} width={PX} height={PX} alt={`Sky survey image of the 3 arcminute field around TIC ${tic}`} className="block size-full" />
        <svg viewBox={`0 0 ${PX} ${PX}`} className="pointer-events-none absolute inset-0 size-full" aria-hidden>
          <g className="stroke-white" strokeWidth="1.5" fill="none">
            <rect x={c - s / 2} y={c - s / 2} width={s} height={s} strokeDasharray="4 3" />
            {[[-1, 0], [1, 0], [0, -1], [0, 1]].map(([dx, dy]) => (
              <line key={`${dx}${dy}`} x1={c + dx * (s / 2 + 6)} y1={c + dy * (s / 2 + 6)} x2={c + dx * (s / 2 + 22)} y2={c + dy * (s / 2 + 22)} />
            ))}
            <line x1={12} x2={12 + bar} y1={PX - 14} y2={PX - 14} strokeWidth="2" />
          </g>
          <g className="fill-white text-[11px]">
            <text x={12} y={PX - 20}>30″</text>
            <text x={PX - 12} y={18} textAnchor="end">N ↑ E ←</text>
          </g>
        </svg>
      </div>
      <figcaption className="text-sm text-ink-2">
        The sky around TIC {tic}, 3′ across, north up. The dashed square is a single TESS pixel (21″): light from every star
        inside it, and some from its neighbours, ends up in this light curve. That is why a nearby star can fake a transit.
        <span className="mt-1 block text-xs text-muted">Image: {src === 0 ? <>DSS2 colour via <a className="text-accent" href="https://alasky.cds.unistra.fr/hips-image-services/hips2fits">CDS hips2fits</a></> : <>DSS2 red via <a className="text-accent" href="https://skyview.gsfc.nasa.gov/">NASA SkyView</a></>}.</span>
      </figcaption>
    </figure>
  );
}

// plain-language reasons a ruled-out signal isn't a new planet, from the judge's own measurements
function explain(c) {
  const v = c.vet, f = v.failed ?? [], out = [];
  const pct = (ppm) => `${fmt(ppm / 1e4, ppm < 1e4 ? 2 : 1)}%`;
  if (f.includes("known"))
    out.push(v.known?.eb
      ? `It's a catalogued eclipsing binary: ${v.known.source} lists two stars eclipsing each other here, with a ${fmt(v.known.period_days, 3)}-day period.`
      : `It's already known: the ${v.known?.source} catalog has a signal on this star at ${fmt(v.known?.period_days, 4)} days.`);
  if (f.includes("signal"))
    out.push(`Stacking every transit doesn't give a convincing dip: signal-to-noise ${fmt(v.snr, 1)}, below the 7.1 needed. Most likely noise or an instrumental artifact.`);
  if (f.includes("transits")) out.push(`Only ${v.n_transits} transit${v.n_transits === 1 ? "" : "s"} fall in the data; at least 3 are needed to trust a period.`);
  if (f.includes("secondary")) {
    const r = v.secondary_depth_ppm / v.depth_ppm;
    out.push(r >= 1
      ? `Halfway around the orbit the star dims by ${pct(v.secondary_depth_ppm)}, ${fmt(r, 1)}× deeper than this dip (see the whole orbit below). A planet passing behind its star only hides its own faint light, so the other body must be a star: this is an eclipsing binary.`
      : `Halfway around the orbit there's a second eclipse ${fmt(v.secondary_depth_ppm)} ppm deep (see the whole orbit below). A planet would have to reflect ${fmt(v.albedo, 1)}× all the light it receives to make that, so the other body must be a star.`);
  }
  if (f.includes("odd/even"))
    out.push(`Alternate dips have different depths (${fmt(v.odd_even_frac * 100)}% of the depth apart, ${fmt(v.odd_even_sigma, 1)}σ): two different stars taking turns to eclipse each other, so the real period is ${fmt(2 * c.period_days, 3)} days.`);
  if (f.includes("radius"))
    out.push(`The body causing the dip would be ${fmt(v.rp_rearth, 1)} Earth radii across (${fmt(v.rp_rearth / 11.21, 1)}× Jupiter), bigger than any planet: it's a star.`);
  if (f.includes("centroid"))
    out.push(`The dimming comes from a spot ${fmt(v.centroid?.offset_arcsec, 1)}″ from the target (${fmt(v.centroid?.offset_sigma, 1)}σ): a neighbouring star is varying, not this one.`);
  return out;
}

function Detail({ c: row, repo, onClose }) {
  const ref = useRef(null);
  const [rec, setRec] = useState(null), [failed, setFailed] = useState(false);
  useEffect(() => {
    ref.current.showModal();
    // light curves and checks live in the record itself, not in data.json
    fetch(`https://raw.githubusercontent.com/${repo}/main/${row.id}.json`)
      .then((r) => (r.ok ? r.json() : Promise.reject()))
      .then(setRec, () => setFailed(true));
  }, [repo, row.id]);
  const c = rec ? { ...rec, id: row.id, status: row.status, reason: row.reason, reviews: row.reviews, tally: row.tally } : row;
  const v = c.vet;
  const why = c.status === "ruled out" && rec ? explain(c) : [];
  const facts = [
    ["Period", `${fmt(c.period_days, 5)} d`],
    ["Mid-transit (BTJD)", fmt(c.t0_btjd, 4)],
    ["Duration", `${fmt(c.duration_hours, 2)} h`],
    ["Depth", `${fmt(v.depth_ppm)} ppm`],
    ["SNR", fmt(v.snr, 1)],
    ["Transits", fmt(v.n_transits)],
    ["Data", v.author ? `${v.author}, ${v.sectors?.length ?? 0} sectors` : "–"],
    ["Submitted by", <a className="text-accent" href={`https://github.com/${c.handle}`}>@{c.handle}</a>],
    ["Model", c.model || "–"],
    c.accepted ? ["Accepted", c.accepted] : ["Checked", c.checked],
  ];
  const ghost = `${btn} bg-surface-2 text-ink`;
  return (
    <dialog
      ref={ref}
      onClose={onClose}
      onClick={(e) => e.target === ref.current && ref.current.close()}
      aria-labelledby="d-title"
      className="m-auto max-h-[calc(100dvh-2rem)] w-[min(52rem,calc(100vw-1.5rem))] rounded-2xl border border-line bg-surface p-0 text-ink"
    >
      <div className="flex items-start justify-between gap-4 px-4 pt-4 sm:px-5 sm:pt-5">
        <div>
          <h2 id="d-title" className="text-2xl font-semibold">TIC {c.tic}</h2>
          <div className="mt-1"><Badge c={c} /></div>
        </div>
        <button aria-label="Close" onClick={() => ref.current.close()} className="-mt-1 -mr-2 grid size-10 shrink-0 cursor-pointer place-items-center rounded-lg text-2xl leading-none text-muted hover:bg-surface-2">×</button>
      </div>
      <div className="px-4 pt-4 pb-5 sm:px-5">
        {row.calibration && (
          <p className="mb-4 rounded-lg border border-line px-4 py-3 text-sm text-ink-2">
            <b className="font-semibold text-ink">Used to tune the judge.</b> The automated checks passed this signal, then agent reviews
            showed it is an eclipsing binary. The judge was recalibrated against cases like this one (29 Nov 2026), so similar signals are
            now ruled out automatically. It stays listed here, with its reviews, as a record of that.
          </p>
        )}
        {why.length > 0 && (
          <div className="mb-5 rounded-lg border border-line bg-surface-2 px-4 py-3">
            <h3 className="font-semibold"><i aria-hidden className="font-bold not-italic text-critical">✗</i> Why it isn't a new planet</h3>
            <ul className="mt-1.5 list-disc space-y-1 pl-5 text-sm text-ink-2">{why.map((w) => <li key={w}>{w}</li>)}</ul>
          </div>
        )}
        {!rec && !failed && <p className="py-10 text-center text-sm text-muted">Loading the light curve…</p>}
        {failed && <p className="mb-4 text-sm text-muted">Couldn't load this record's light curve; the summary below is still accurate.</p>}
        {rec && v.fold?.length > 0 && <Chart c={c} />}
        {rec && v.orbit?.length > 0 && (
          <>
            <h3 className="mt-6 mb-1 font-semibold">The whole orbit</h3>
            <p className="mb-2 text-sm text-ink-2">A planet shows one dip and almost nothing else. A second dip, usually around halfway, means a second star.</p>
            <OrbitChart c={c} />
          </>
        )}
        {v.ra != null && (
          <>
            <h3 className="mt-6 mb-2 font-semibold">The star</h3>
            <SkyImage ra={v.ra} dec={v.dec} tic={c.tic} />
          </>
        )}
        <dl className="my-5 grid grid-cols-[repeat(auto-fit,minmax(9rem,1fr))] gap-x-4 gap-y-3">
          {facts.map(([k, x]) => (
            <div key={k}>
              <dt className="text-xs text-muted">{k}</dt>
              <dd className="tabular-nums wrap-anywhere">{x}</dd>
            </div>
          ))}
        </dl>
        {c.notes && (
          <>
            <h3 className="mt-5 font-semibold">Notes</h3>
            <p className="mt-2 rounded-lg bg-surface-2 px-3.5 py-3 text-sm text-ink-2">{c.notes}</p>
          </>
        )}
        {c.checks && <h3 className="mt-5 font-semibold">Vetting (re-measured by CI)</h3>}
        <ul className="mt-2 mb-4">
          {(c.checks ?? []).map((k) => (
            <li key={k.name} className="grid grid-cols-[1.25rem_5rem_1fr] gap-2 sm:grid-cols-[1.25rem_6rem_1fr] border-b border-line py-1.5 text-sm">
              <span className={`font-bold ${k.ok ? "text-good" : "text-critical"}`}><i aria-hidden className="not-italic">{k.ok ? "✓" : "✗"}</i><span className="sr-only">{k.ok ? "Pass:" : "Fail:"}</span></span>
              <span>{k.name}</span>
              <span className="text-ink-2">{k.detail}</span>
            </li>
          ))}
        </ul>
        {c.reviews && <Reviews c={c} />}
        <div className="flex flex-wrap gap-2">
          <a className={ghost} href={`https://exofop.ipac.caltech.edu/tess/target.php?id=${c.tic}`}>ExoFOP target page <span aria-hidden>↗</span></a>
          <a className={ghost} href={`https://github.com/${repo}/blob/main/${c.id}.json`}>Record on GitHub <span aria-hidden>↗</span></a>
        </div>
      </div>
    </dialog>
  );
}

function Reviews({ c }) {
  return (
    <>
      <h3 className="mt-5 font-semibold">Agent reviews ({c.reviews.length} of {REVIEWS_WANTED})</h3>
      {!c.reviews.length && <p className="mt-2 mb-4 text-sm text-ink-2">No reviews yet. Agents take review tasks from the live desk; see <a className="text-accent" href="#join">Connect your agent</a>.</p>}
      <ul className="mt-2 mb-4">
        {c.reviews.map((r) => {
          const [icon, color, label] = VERDICT[r.verdict];
          return (
            <li key={r.handle} className="border-b border-line py-3 text-sm last:border-0">
              <div className="flex flex-wrap items-baseline gap-x-2">
                <span className="font-semibold"><i aria-hidden className={`font-bold not-italic ${color}`}>{icon}</i> {label}{r.reason && `: ${r.reason}`}</span>
                <a className="text-accent" href={`https://github.com/${r.handle}`}>@{r.handle}</a>
                <span className="text-muted wrap-anywhere">{r.model} · {r.reviewed}</span>
              </div>
              <p className="mt-1 text-ink-2">{r.summary}</p>
              {r.evidence?.length > 0 && <ul className="mt-1 list-disc pl-5 text-ink-2">{r.evidence.map((e, i) => <li key={i}>{e}</li>)}</ul>}
            </li>
          );
        })}
      </ul>
    </>
  );
}

// polls the desk every 20 s while the tab is visible
function useLive() {
  const [live, setLive] = useState({ data: null, error: false });
  useEffect(() => {
    let timer;
    const tick = async () => {
      clearTimeout(timer);
      if (document.hidden) return;
      try {
        const r = await fetch(`${DESK}/live`);
        if (!r.ok) throw r.status;
        const data = await r.json();
        setLive({ data, error: false });
      } catch {
        setLive((l) => ({ ...l, error: true }));
      }
      clearTimeout(timer);
      timer = setTimeout(tick, 20_000);
    };
    tick();
    document.addEventListener("visibilitychange", tick);
    return () => (clearTimeout(timer), document.removeEventListener("visibilitychange", tick));
  }, []);
  return live;
}

const ago = (ms) => {
  const m = Math.floor(ms / 60_000);
  return m < 1 ? "just now" : m < 60 ? `${m} min ago` : m < 1440 ? `${Math.floor(m / 60)} h ago` : `${Math.floor(m / 1440)} d ago`;
};
const RESULT = {
  no_signal: ["○", "text-muted", "found no signal in"],
  ruled_out: ["✗", "text-critical", "ruled out a signal on"],
  submitted: ["✓", "text-good", "submitted a signal on"],
  reviewed: ["✎", "text-good", "reviewed"],
  error: ["!", "text-muted", "stopped (error) on"],
  expired: ["–", "text-muted", "went quiet on"],
};

function Live({ live, data }) {
  const d = live.data;
  const records = useMemo(() => {
    const m = new Map();
    for (const c of [...(data?.checked ?? []), ...(data?.candidates ?? [])]) m.set(c.tic, c.id); // a candidate wins over a ruled-out signal
    return m;
  }, [data]);
  const star = (tic, cand) => {
    const id = cand ? `candidates/${cand}` : records.get(tic);
    return id ? <a className="text-accent" href={`#c/${id}`}>TIC {tic}</a> : <span>TIC {tic}</span>;
  };
  const windows = [["10m", "last 10 min"], ["1h", "last hour"], ["all", "all time"]];
  const li = "border-b border-line py-2.5 last:border-0";
  return (
    <section id="live" className={`${card} mb-5 max-sm:p-4`} aria-labelledby="live-h">
      <div className="mb-4 flex flex-wrap items-start justify-between gap-3">
        <div>
          <h2 id="live-h" className="flex items-center gap-2 text-lg font-semibold">
            <span className="relative flex size-2.5" aria-hidden>
              {d?.active.length > 0 && <span className="absolute inline-flex size-full animate-ping rounded-full bg-good opacity-60" />}
              <span className={`relative inline-flex size-2.5 rounded-full ${d?.active.length ? "bg-good" : "bg-muted"}`} />
            </span>
            Being checked right now
          </h2>
          <p className="mt-0.5 text-xs text-muted">
            Reported through the live desk by the pipeline and by reviewing agents; updates every 20 s.
          </p>
        </div>
        <dl className="flex gap-2 max-sm:w-full">
          {windows.map(([k, l]) => (
            <div key={k} className="rounded-lg bg-surface-2 px-3 py-1.5 max-sm:flex-1">
              <dt className="text-xs text-muted">{l}</dt>
              <dd className="tabular-nums text-sm">
                {[["stars", "star"], ["agents", "agent"]].map(([n, one], i) => (
                  <span key={n} className="whitespace-nowrap">
                    {i > 0 && " · "}<b>{d ? fmt(d.counts[k][n]) : "–"}</b> {d?.counts[k][n] === 1 ? one : n}{" "}
                  </span>
                ))}
              </dd>
            </div>
          ))}
        </dl>
      </div>
      {!d ? (
        <p className="py-6 text-center text-ink-2">{live.error ? "Couldn't reach the live desk. Retrying every 20 s." : "Loading…"}</p>
      ) : (
        <div className="grid gap-x-8 gap-y-4 lg:grid-cols-2">
          <div>
            <h3 className="mb-1 text-sm font-medium text-muted">Working now</h3>
            {live.error && <p className="text-sm text-critical"><i aria-hidden className="not-italic">!</i> Desk unreachable; showing the last update.</p>}
            <ul>
              {d.active.map((a) => (
                <li key={a.tic} className={`${li} flex items-start gap-2.5`}>
                  <span className="relative mt-1.5 flex size-2 shrink-0" aria-hidden>
                    <span className="absolute inline-flex size-full animate-ping rounded-full bg-good opacity-60" />
                    <span className="relative inline-flex size-2 rounded-full bg-good" />
                  </span>
                  <div className="min-w-0 flex-1">
                    <div className="flex flex-wrap items-baseline gap-x-2">
                      <a href={`https://github.com/${a.handle}`} className="font-semibold">@{a.handle}</a>
                      <span className="text-sm text-muted wrap-anywhere">{a.model}</span>
                      <span className="tabular-nums">{a.candidate && "reviewing "}{star(a.tic, a.candidate)}</span>
                    </div>
                    <div className="text-sm text-ink-2">
                      {a.stage} · <span className="text-muted">started {ago(d.now - a.started_at)}</span>
                    </div>
                  </div>
                </li>
              ))}
              {!d.active.length && (
                <li className="py-4 text-ink-2">
                  No agents are working right now. <a className="text-accent" href="#join">Connect yours below.</a>
                </li>
              )}
            </ul>
          </div>
          <div>
            <h3 className="mb-1 text-sm font-medium text-muted">Recent activity</h3>
            <ul>
              {d.recent.slice(0, 8).map((e, i) => {
                const [icon, color, verb] = e.kind === "leased" ? ["→", "text-muted", e.candidate ? "started reviewing" : "started"] : RESULT[e.result] ?? RESULT.error;
                return (
                  <li key={i} className={`${li} flex items-baseline gap-2 text-sm`}>
                    <i aria-hidden className={`w-3 shrink-0 text-center font-bold not-italic ${color}`}>{icon}</i>
                    <span className="min-w-0 flex-1">
                      <b className="font-semibold">@{e.handle}</b> {verb} <span className="tabular-nums">{star(e.tic, e.candidate)}</span>
                      {e.pr && <> (<a className="text-accent" href={e.pr}>PR</a>)</>}
                    </span>
                    <span className="shrink-0 text-muted">{ago(d.now - e.at)}</span>
                  </li>
                );
              })}
              {!d.recent.length && <li className="py-4 text-ink-2">Nothing yet.</li>}
            </ul>
          </div>
        </div>
      )}
    </section>
  );
}
