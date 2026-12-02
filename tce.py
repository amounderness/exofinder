#!/usr/bin/env python3
"""Mine NASA's SPOC TCE catalogs instead of searching light curves star by star.

    python tce.py fetch               # download every DV tcestats CSV from MAST into ~/.cache/exofinder/tce/
    python tce.py shortlist           # merge, dedupe, drop known signals, cut on SPOC's own DV statistics
    python tce.py run [--workers 5]   # vet.py on the shortlist, strongest first: records to candidates/ (awaiting
                                      # agent review) or checked/, leased on the live desk, committed + pushed in batches
"""
import argparse
import csv
import functools
import json
import os
import pathlib
import re
import shutil
import signal
import subprocess
import sys
import threading
import time
import urllib.parse
import urllib.request
from concurrent.futures import ProcessPoolExecutor, ThreadPoolExecutor, as_completed

import numpy as np

import vet

CACHE = pathlib.Path.home() / ".cache" / "exofinder" / "tce"
INDEX = "https://archive.stsci.edu/tess/bulk_downloads/bulk_downloads_tce.html"
# the live desk; set EXOFINDER_DESK=https://exofinder.colin-a5d.workers.dev/api (same worker) on networks that block
# the new domain (the maintainer's ISP filter does)
DESK = os.environ.get("EXOFINDER_DESK", "https://exofinder.com/api")
HANDLE, MODEL = "colindm", "pipeline: SPOC TCE + vet.py"
BEAT_EVERY = 4 * 60  # desk leases expire after 60 min without a beat
LK_CACHE = pathlib.Path.home() / ".cache" / "lightkurve" / "mastDownload"
CACHE_CAP_GB = 20  # lightkurve keeps every download; 7,000 judged stars once filled 183 GB and the disk
ORBIT = 13.7  # days; TESS's orbit, whose scattered light and momentum dumps make periodic systematics

# Cuts on SPOC DV statistics (Twicken et al. 2018, PASP 130, 064502; same definitions as the Kepler DV TCE table).
# They are coarser than vet.py and only rank what is worth a slow MAST download; vet.py still decides.
MIN_SNR = vet.MIN_SNR  # tce_model_snr: SNR of the fitted transit model, same 7.1 floor as the judge
MIN_TRANSITS = vet.MIN_TRANSITS  # tce_num_transits: transits with valid data in the fit
MAX_ODD_EVEN = vet.MAX_ODD_EVEN_SIGMA  # tce_bin_oedp_stat: odd/even depth difference; confirmed planets p90 = 3.2, EBs p90 = 7.4
MAX_ALBEDO_STAT = 3.0  # tce_albedo_stat: secondary implies albedo > 1 at this significance; planets p90 = 2.6, EBs p90 = 4.1
# not cut: tce_ptemp_stat (confirmed planets have median 3.8, so it does not separate)
MAX_OFFSET_ARCSEC = 10.5  # tce_ditco_msky: difference-image centroid vs the TIC position; centroid.py's half pixel ...
MAX_OFFSET_SIGMA = 3.0  # ... when significant: flags 73% of TOI-labelled neighbour EBs and 1% of confirmed planets
MAX_RADIUS_EARTH = vet.MAX_RADIUS_EARTH  # tce_prad: 2 R_Jup
MAX_DEPTH_PPM = 30000  # tce_depth: ~3%; deeper than any hot Jupiter on a dwarf, EB-dominated
MAX_FAP = 1e-12  # boot_fap: bootstrap false alarm probability
MAX_SIBLING = 0.1  # a same-period TCE at another phase deeper than this fraction: a binary's other eclipse (sibling_ratios)


def cuts(r):
    """{cut name: passed} from SPOC's own DV statistics; a missing statistic passes (vet.py decides later)."""
    n = lambda k: num(r, k)
    off, err = n("tce_ditco_msky"), n("tce_ditco_msky_err")
    return {
        "fit": n("tce_depth") > 0 and n("tce_prad") > 0,  # SPOC's transit fit did not converge (depth/radius 0 or missing)
        "snr": not n("tce_model_snr") < MIN_SNR,
        "transits": not n("tce_num_transits") < MIN_TRANSITS,
        "odd_even": not n("tce_bin_oedp_stat") > MAX_ODD_EVEN,
        "albedo": not n("tce_albedo_stat") > MAX_ALBEDO_STAT,
        "centroid": not (off > MAX_OFFSET_ARCSEC and err > 0 and off / err > MAX_OFFSET_SIGMA),
        "radius": not n("tce_prad") > MAX_RADIUS_EARTH,
        "depth": not n("tce_depth") > MAX_DEPTH_PPM,
        "fap": not n("boot_fap") > MAX_FAP,
        "sibling": not r.get("sibling", 0) > MAX_SIBLING,
    }


def num(row, k):
    try:
        v = float(row[k])
    except (KeyError, ValueError):
        return np.nan
    return v if np.isfinite(v) else np.nan


def fetch():
    """Every *_dvr-tcestats.csv linked from MAST's bulk page, skipping cached ones."""
    CACHE.mkdir(parents=True, exist_ok=True)
    with urllib.request.urlopen(INDEX, timeout=60) as r:
        urls = sorted(set(re.findall(r'href="([^"]*_dvr-tcestats\.csv)"', r.read().decode())))
    todo = [u for u in urls if not (CACHE / u.rsplit("/", 1)[1]).exists()]

    def get(u):
        dest = CACHE / u.rsplit("/", 1)[1]
        tmp = dest.with_suffix(".part")
        urllib.request.urlretrieve(urllib.parse.urljoin(INDEX, u), tmp)
        tmp.rename(dest)  # a killed download never looks cached
        return dest.name

    t = time.time()
    with ThreadPoolExecutor(4) as ex:
        for i, name in enumerate(ex.map(get, todo), 1):
            print(f"[{i}/{len(todo)}] {name}", flush=True)
    print(f"{len(urls)} runs on MAST, {len(todo)} downloaded in {time.time() - t:.0f} s")


def span(name):
    """(first, last) sector of a run from its file name, e.g. ...-s0014-s0086_dvr-tcestats.csv."""
    a, b = map(int, re.search(r"-s(\d{4})-s(\d{4})_", name).groups())
    return a, b


def sibling_ratios(rows):
    """Per row: depth of the deepest other TCE on the same star in the same run with the same period but at a different
    phase, relative to this one. That pattern is a binary's other eclipse (primary/secondary); a planet's occultation is
    a few % of its transit. Over all runs, > MAX_SIBLING flags 51% of catalogued-EB TCEs and 0.9% of confirmed planets'
    (requiring the dips not to overlap; the earlier "2 durations apart" missed 391927730 at 22.3 h vs 25.4 h)."""
    out = []
    for a in rows:
        pa, ta, da = num(a, "tce_period"), num(a, "tce_time0bt"), num(a, "tce_duration") / 24
        best = 0.0
        for b in rows if num(a, "tce_depth") > 0 else []:  # a failed fit fails the "fit" cut anyway
            pb, tb, db = num(b, "tce_period"), num(b, "tce_time0bt"), num(b, "tce_duration") / 24
            if b is a or not abs(pa / pb - 1) < vet.PERIOD_TOL:
                continue
            ph = (tb - ta) / pa % 1
            if min(ph, 1 - ph) * pa > (da + db) / 2:  # the two dips don't overlap
                best = max(best, num(b, "tce_depth") / num(a, "tce_depth"))
        out.append(best)
    return out


def signals():
    """One row per physical signal: the same TIC + period across runs keeps the run with the most sectors, then the newest."""
    best = {}
    for f in sorted(CACHE.glob("*_dvr-tcestats.csv")):
        a, b = span(f.name)
        per_star = {}
        with open(f) as fh:
            for row in csv.DictReader(line for line in fh if not line.startswith("#")):
                if num(row, "tce_period") > 0:
                    per_star.setdefault(int(row["ticid"]), []).append(row)
        for tic, rows in per_star.items():
            for row, sib in zip(rows, sibling_ratios(rows)):
                p = num(row, "tce_period")
                row |= {"run": f.name, "rank": (b - a, b), "sibling": sib}
                group = best.setdefault(tic, [])
                same = [i for i, r in enumerate(group) if vet.same_signal(num(r, "tce_period"), p)]
                if not same:
                    group.append(row)
                elif row["rank"] > group[same[0]]["rank"]:
                    group[same[0]] = row
    return [r for group in best.values() for r in group]


def shortlist():
    """Signals that are not known, pass every DV cut and are not at the TESS orbit period, strongest first."""
    known, singles = vet.catalogs()[:2]
    out = []
    for r in signals():
        tic, p = int(r["ticid"]), num(r, "tce_period")
        if tic in singles or any(vet.same_known(kp, ke, p, num(r, "tce_time0bt"), num(r, "tce_duration") / 24) for _, kp, ke in known.get(tic, [])) or not all(cuts(r).values()):
            continue
        if any(abs(p / ORBIT / k - 1) < 0.02 for k in (0.5, 1, 2)):
            continue
        out.append(r)
    return sorted(out, key=lambda r: -num(r, "tce_model_snr"))


def name(r):
    return f"{int(r['ticid'])}-tce-{round(num(r, 'tce_period') * 1000)}.json"


def done(r):
    return any((vet.ROOT / d / name(r)).exists() for d in ("candidates", "checked"))


def desk(path, method="POST", **q):
    """Report to the live desk; never let it stop the work."""
    try:
        req = urllib.request.Request(f"{DESK}/{path}?{urllib.parse.urlencode(q)}", method=method,
                                     headers={"User-Agent": "exofinder-pipeline/1"})  # Cloudflare 403s urllib's default
        with urllib.request.urlopen(req, timeout=10) as r:
            return json.loads(r.read())
    except Exception as e:
        return {"error": str(e)}


JUDGE_LIMIT = 1800  # s; the slowest healthy judgements take ~10 min


def stuck(*_):
    raise vet.Fault(f"no result after {JUDGE_LIMIT} s")


def judge(r):
    """vet.py on one shortlisted signal, leased on the desk while it runs. Returns a one-line summary."""
    tic = int(r["ticid"])
    lease = desk("next", "GET", handle=HANDLE, model=MODEL, tic=tic).get("lease")
    stage, stop = ["starting"], threading.Event()

    def beats():  # a long download must not let the lease expire
        while lease and not stop.wait(BEAT_EVERY):
            desk("beat", lease=lease, stage=stage[0])

    threading.Thread(target=beats, daemon=True).start()

    def progress(now):  # each slow step shows on the site as it starts
        stage[0] = now
        lease and desk("beat", lease=lease, stage=now)

    sub = {"tic": tic, "period_days": round(num(r, "tce_period"), 6), "t0_btjd": round(num(r, "tce_time0bt"), 5),
           "duration_hours": round(num(r, "tce_duration"), 3), "model": MODEL,
           "notes": f"SPOC TCE {r['tceid']} (run {r['run'].split('_')[0]}), not a known TOI/CTOI/planet; judged by vet.py."}
    try:
        signal.alarm(JUDGE_LIMIT)  # MAST calls pass timeout=None to requests, so a dead connection hangs forever
        try:
            verdict, lines, m = vet.vet(sub, progress=progress)
        finally:
            signal.alarm(0)
        vet.record(sub, verdict, m, HANDLE, name(r))
        result = "submitted" if verdict == "ACCEPTED" else "ruled_out"
    except Exception as e:
        verdict, m, result = f"FAULT {type(e).__name__}: {str(e)[:80]}", {}, "error"
    stop.set()
    lease and desk("release", lease=lease, result=result)
    if verdict != "ACCEPTED":
        forget(tic)
    return f"TIC {tic} P={sub['period_days']} SNR(SPOC)={num(r, 'tce_model_snr'):.1f} -> {verdict} {m.get('failed', '')}"


def forget(tic):
    """Drop a judged star's downloads (light curves, pixel files); only candidates keep theirs, for reviewers."""
    for d in LK_CACHE.glob(f"*/*{tic:016d}*"):
        shutil.rmtree(d, ignore_errors=True)


def trim():
    """Evict the oldest downloads while the cache is over CACHE_CAP_GB (also catches TESScut cutouts, which have no TIC
    in their names)."""
    dirs = sorted((d.stat().st_mtime, d) for d in LK_CACHE.glob("*/*") if d.is_dir())
    size = {d: sum(f.stat().st_size for f in d.rglob("*") if f.is_file()) for _, d in dirs}
    total = sum(size.values())
    for _, d in dirs:
        if total <= CACHE_CAP_GB * 1e9:
            break
        total -= size[d]
        shutil.rmtree(d, ignore_errors=True)


def publish():
    """Commit and push new records; CI rebuilds the site data from them."""
    git = lambda *a: subprocess.run(["git", "-C", str(vet.ROOT), *a], capture_output=True, text=True)
    git("add", "-A", "--", "candidates", "checked")
    if git("diff", "--cached", "--quiet").returncode == 0:
        return "nothing new"
    n = len(git("diff", "--cached", "--name-only").stdout.split())
    git("commit", "-qm", f"pipeline: {n} signals judged from SPOC TCEs")
    pull, push = git("pull", "-q", "--rebase", "--autostash"), git("push", "-q")
    return f"pushed {n} records" if push.returncode == 0 else f"push failed: {pull.stderr or push.stderr}"


def run(workers, publish_every, limit):
    todo = [r for r in shortlist() if not done(r)][:limit]
    print(f"{len(todo)} shortlisted signals to judge with {workers} workers", flush=True)
    last = time.time()
    with ProcessPoolExecutor(workers, initializer=signal.signal, initargs=(signal.SIGALRM, stuck)) as ex:  # processes: lightkurve/astroquery downloads are not thread-safe
        for i, f in enumerate(as_completed([ex.submit(judge, r) for r in todo]), 1):
            line = f.result()
            print(f"[{i}/{len(todo)}] {line}", flush=True)
            if i % 25 == 0:
                trim()
            if time.time() - last > publish_every:
                print(publish(), flush=True)
                last = time.time()
    print(publish(), flush=True)


def main():
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("fetch")
    sub.add_parser("shortlist")
    r = sub.add_parser("run", help="judge shortlisted signals and publish the records")
    r.add_argument("--workers", type=int, default=5, help="parallel stars (the desk allows 5 leases per handle)")
    r.add_argument("--publish-every", type=int, default=600, help="seconds between commit+push batches")
    r.add_argument("--limit", type=int, default=10**9)
    a = ap.parse_args()
    if a.cmd == "fetch":
        fetch()
    elif a.cmd == "shortlist":
        s = shortlist()
        print(f"{len(s)} signals; strongest:")
        for r in s[:15]:
            print(f"  TIC {r['ticid']:>10} P={num(r, 'tce_period'):9.4f} d  SNR={num(r, 'tce_model_snr'):7.1f}  "
                  f"depth={num(r, 'tce_depth'):8.0f} ppm  Rp={num(r, 'tce_prad'):5.1f} Re  {r['run'].split('_')[0]}")
    else:
        run(a.workers, a.publish_every, a.limit)


if __name__ == "__main__":
    main()
