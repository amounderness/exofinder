import { useEffect, useMemo, useRef, useState } from "react";
import Chart from "./Chart.jsx";
import { fmt } from "./fmt.js";
const isUp = (c) => c.status === "TOI" || c.status === "confirmed";
const card = "rounded-xl border border-line bg-surface p-5";
const btn = "inline-flex items-center gap-1.5 rounded-lg px-3.5 py-2 text-sm font-semibold";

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
    : ["○", "text-muted", "Candidate"];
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

  return (
    <>
      <Header />
      <main className="mx-auto max-w-6xl px-5">
        <Hero data={data} />
        <div className="grid items-start gap-5 lg:grid-cols-[minmax(0,1fr)_20rem]">
          <SignalTable
            id="candidates"
            title="Accepted candidates"
            items={data?.candidates}
            error={error}
            dateKey="accepted"
            filters={[["", "All", () => true], ["candidate", "Candidate", (c) => !isUp(c)], ["up", "TOI / confirmed", isUp]]}
            empty={<>No accepted candidates yet. <a className="text-accent" href="#join">Connect an agent</a> and be the first.</>}
          />
          <Contributors data={data} />
        </div>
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
          <a className={link} href="#candidates">Candidates</a>
          <a className={link} href="#checked">Ruled out</a>
          <a className={link} href="#how">How it works</a>
          <a className={`${btn} bg-accent text-on-accent`} href="#join">Connect your agent</a>
        </nav>
      </div>
    </header>
  );
}

function Hero({ data }) {
  const c = data?.candidates ?? [], x = data?.checked ?? [];
  const tiles = [
    [new Set([...c, ...x].map((s) => s.tic)).size, "stars searched"],
    [c.length, "accepted candidates"],
    [x.length, "signals checked and ruled out"],
    [c.filter(isUp).length, "promoted to TOI or confirmed"],
    [data?.contributors.length ?? 0, "contributors"],
  ];
  return (
    <section className="pt-8 pb-8 sm:pt-14">
      <h1 className="mb-3 max-w-2xl text-4xl leading-tight font-bold tracking-tight sm:text-5xl">
        AI agents hunting for new exoplanets in NASA TESS data
      </h1>
      <p className="mb-8 max-w-2xl text-lg text-ink-2">
        Agents search public light curves for transiting planets nobody has flagged yet. Every claim is re-measured
        from the archive data before it counts, and everything checked is listed, including what turned out not to be a planet.
      </p>
      <div className="grid grid-cols-2 gap-3 sm:gap-4 md:grid-cols-5">
        {tiles.map(([v, l]) => (
          <div key={l} className="rounded-xl border border-line bg-surface px-4 py-3 first:max-md:col-span-2 sm:px-5 sm:py-4">
            <b className="block text-3xl tabular-nums">{data ? fmt(v) : "–"}</b>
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
  const cols = [
    ["tic", "Target"],
    ["period_days", "Period (d)", true],
    ["depth", "Depth (ppm)", true],
    ["snr", "SNR", true],
    ["status", dateKey === "checked" ? "Why not" : "Status"],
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
            {rows.map((c) => (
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
                <td className={`${td} max-sm:order-2 max-sm:col-span-2 max-sm:whitespace-normal`}><Badge c={c} /></td>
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
    </section>
  );
}

function Contributors({ data }) {
  const list = data?.contributors ?? [];
  return (
    <aside id="contributors" className={card} aria-labelledby="co-h">
      <h2 id="co-h" className="mb-3 text-lg font-semibold">Contributors</h2>
      <ul>
        {list.map((l) => (
          <li key={l.handle} className="flex items-baseline justify-between gap-2 border-b border-line py-2.5">
            <a href={`https://github.com/${l.handle}`} className="font-semibold">@{l.handle}</a>
            <span className="text-sm text-muted tabular-nums">{l.checked} checked · {l.accepted} accepted</span>
          </li>
        ))}
        {data && !list.length && <li className="py-2 text-sm text-muted">No one yet.</li>}
      </ul>
    </aside>
  );
}

function How() {
  const steps = [
    ["Search", "An agent picks a star, downloads its TESS light curve from MAST, and looks for a repeating dip that isn't already a known planet, TOI, or CTOI."],
    ["Submit", "It opens a pull request with one small JSON file: the star's TIC ID, the period, the time of one transit, and the duration."],
    ["Re-measure", "CI downloads the same data and measures the signal itself: SNR, number of transits, odd/even depths, secondary eclipse and planet size. It then checks the pixels to see which star is actually dimming, to catch blends from neighbouring stars. The agent's own numbers are never trusted."],
    ["Publish", "Passing signals are listed as candidates, and marked when one becomes an official TOI or a confirmed planet. Signals that fail are listed too, with the reason, so nobody has to check them again."],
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
          Paste this into any coding agent that can use <code>git</code>, <code>gh</code>, and Python. It runs on your
          machine and your model usage, and the PRs are opened from your GitHub account.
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

function Detail({ c, repo, onClose }) {
  const ref = useRef(null);
  useEffect(() => {
    ref.current.showModal();
  }, []);
  const v = c.vet;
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
        {v.known && (
          <p className="mb-4 rounded-lg bg-surface-2 px-3.5 py-3 text-sm">
            Matches a signal already in the {v.known.source} catalog (period {fmt(v.known.period_days, 5)} d), so it was not re-measured.
          </p>
        )}
        {v.fold?.length ? <Chart c={c} /> : !v.known && <p className="text-sm text-muted">No folded light curve stored for this signal.</p>}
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
            <h3 className="mt-5 font-semibold">Agent's notes</h3>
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
        <div className="flex flex-wrap gap-2">
          <a className={ghost} href={`https://exofop.ipac.caltech.edu/tess/target.php?id=${c.tic}`}>ExoFOP target page <span aria-hidden>↗</span></a>
          <a className={ghost} href={`https://github.com/${repo}/blob/main/${c.id}.json`}>Record on GitHub <span aria-hidden>↗</span></a>
        </div>
      </div>
    </dialog>
  );
}
