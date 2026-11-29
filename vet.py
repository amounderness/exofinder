#!/usr/bin/env python3
"""Vet a transit candidate against public TESS light curves.

    python vet.py candidate.json [--handle LOGIN] [--out PATH]

Prints a markdown report. Exit 0 = ACCEPTED, 1 = REJECTED, 2 = FAULT (archive/network error, retry).
The submitter's numbers are only a pointer: depth, SNR and every check are re-measured from MAST data.
"""
import argparse
import csv
import functools
import io
import json
import pathlib
import re
import sys
import urllib.parse
import urllib.request
from datetime import datetime, timezone

import numpy as np

import centroid

MIN_SNR = 7.1  # TESS SPOC detection threshold
MIN_TRANSITS = 3
MAX_ODD_EVEN_SIGMA = 4.0  # 3 sigma failed a real 174 ppm planet (TOI-6054); EBs caught by this sat at 4.8-8.7
# at high SNR tiny odd/even systematics are "significant"; EBs differ by a lot, so also require size
MAX_FRACTION = 0.1
# a significant secondary is fine only if a planet could make it: implied geometric albedo <= 1 (Kepler Robovetter's test)
MAX_SECONDARY_SNR = 3.0  # held-out EBs TOI-4420/4116 sit at 3.1 with albedo 1.8/3.4; real planets in the tests stay < 1.3 (WASP-18 b: 42, albedo 0.37)
MAX_ALBEDO = 1.0
# eccentric orbits put the secondary anywhere (141428309: TCE was the secondary, the 12.6% primary sat at phase 0.507).
# The search over all phases must beat both the transit's own detection floor and twice the strongest brightening
# it finds (the red-noise extreme): real planets' best dips elsewhere reach 6.2 sigma with brightenings of 4.3-4.8
SECONDARY_NOISE_FACTOR = 2.0
# not used: a trapezoid V-shape test; on held-out it caught no EB the other checks missed and rejected WASP-145 A b
# (grazing, b ~ 0.86, limb-darkened bottom). A limb-darkened model fit could replace it; test on a fresh sample first.
# ponytail: depth is not corrected for blended light, so this under-flags diluted EBs; add TIC contamination ratio if they slip through
MAX_RADIUS_EARTH = 2 * 11.21  # 2 Jupiter radii; the most inflated known hot Jupiters reach ~2.1
# up to 5x: TOI-4635 (an FP binary at 49.1 d) came back as a TCE at exactly a quarter of its period
HARMONICS = (1 / 5, 1 / 4, 1 / 3, 1 / 2, 1, 2, 3, 4, 5)
PERIOD_TOL = 0.002  # true aliases are exact harmonics; near-resonant real planets sit ~0.5-2% off (TOI-270 d/c = 2.010)
AUTHORS = ("SPOC", "TESS-SPOC", "QLP")  # first one with data wins, so everyone is judged on the same light curve
ROOT = pathlib.Path(__file__).parent
CATALOGS = {
    "TOI": ("https://exofop.ipac.caltech.edu/tess/download_toi.php?sort=toi&output=csv", "TIC ID", "Period (days)"),
    "CTOI": ("https://exofop.ipac.caltech.edu/tess/download_ctoi.php?sort=ctoi&output=csv", "TIC ID", "Period (days)"),
    "confirmed": (
        "https://exoplanetarchive.ipac.caltech.edu/TAP/sync?query=select+tic_id,pl_orbper+from+pscomppars"
        "+where+tic_id+is+not+null&format=csv",
        "tic_id",
        "pl_orbper",
    ),
}


class Fault(Exception):
    """Our side failed (archive down etc.), not the candidate."""


def parse(sub):
    """Validate a submission dict; returns (tic, period_days, t0_btjd, duration_days) or raises ValueError."""
    try:
        tic, p, t0, dur_h = int(sub["tic"]), float(sub["period_days"]), float(sub["t0_btjd"]), float(sub["duration_hours"])
    except (KeyError, TypeError, ValueError) as e:
        raise ValueError(f"need numeric tic, period_days, t0_btjd, duration_hours ({e})")
    if not (0 < tic and 0.2 <= p <= 1000 and 1000 < t0 < 10000 and 0.25 <= dur_h <= 24 * 0.25 * p):
        raise ValueError("out of range: 0.2 <= period_days <= 1000, t0_btjd is BJD-2457000, 0.25h <= duration <= period/4")
    return tic, p, t0, dur_h / 24


def measure(time, flux, period, t0, dur):
    """Box-model metrics of a flattened, normalised light curve at a fixed ephemeris."""
    phase = ((time - t0) / period + 0.5) % 1 - 0.5
    epoch = np.round((time - t0) / period).astype(int)
    half = dur / period / 2
    intr = np.abs(phase) < half
    sec = np.abs(np.abs(phase) - 0.5) < half
    out = (np.abs(phase) > 1.5 * half) & ~sec
    cadence = np.median(np.diff(time))
    per_dur = max(dur / cadence, 1)
    base = np.median(flux[out])

    # noise on the transit timescale, so red noise counts against the signal
    bins = np.floor((time[out] - time[0]) / dur).astype(int)
    counts = np.bincount(bins)
    means = np.bincount(bins, flux[out])[counts > per_dur / 2] / counts[counts > per_dur / 2]
    sigma = 1.4826 * np.median(np.abs(means - np.median(means)))

    def depth_snr(mask):
        n = mask.sum()
        if n == 0 or sigma == 0:
            return 0.0, 0.0, np.inf
        d = base - flux[mask].mean()
        err = sigma / np.sqrt(n / per_dur)
        return d, d / err, err

    depth, snr, _ = depth_snr(intr)
    odd, _, e_odd = depth_snr(intr & (epoch % 2 == 1))
    even, _, e_even = depth_snr(intr & (epoch % 2 == 0))
    e_oe = np.hypot(e_odd, e_even)
    sec_depth, sec_snr, _ = depth_snr(sec)
    ep, inv, n = np.unique(epoch[intr], return_inverse=True, return_counts=True)
    # the scatter of per-event depths also holds sector-to-sector systematics the binned noise misses
    # (TOI-7904.01 4.6 -> 2.2 sigma; TOI-7513.01 = HD 106315 b has one 958 ppm event among ~300 ppm ones)
    full = n >= per_dur / 2
    d_ev, par = (base - np.bincount(inv, flux[intr]) / n)[full], ep[full] % 2
    if len(d_ev) >= 3 and 0 < par.sum() < len(par):
        resid = d_ev - np.where(par, d_ev[par == 1].mean(), d_ev[par == 0].mean())
        e_oe = max(e_oe, np.sqrt(resid @ resid / (len(d_ev) - 2) * (1 / par.sum() + 1 / (len(par) - par.sum()))))
    return {
        "depth_ppm": round(depth * 1e6, 1),
        "snr": round(snr, 2),
        "n_transits": int(full.sum()),
        "odd_even_sigma": round(abs(odd - even) / e_oe, 2) if np.isfinite(e_oe) else None,
        "odd_even_frac": round(abs(odd - even) / depth, 3) if depth > 0 else None,
        "secondary_snr": round(sec_snr, 2),
        "secondary_depth_ppm": round(sec_depth * 1e6, 1),
        # a/Rs ~ P / (pi T) for a central transit, so reflected light can be at most depth * (pi T / P)^2
        "albedo": round(sec_depth / (depth * (np.pi * dur / period) ** 2), 2) if depth > 0 else None,
    } | elsewhere(time, flux, period, t0, dur, base, sigma, per_dur, depth)


def elsewhere(time, flux, period, t0, dur, base, sigma, per_dur, depth):
    """Strongest dip at any phase at least a duration clear of the transit (an eccentric orbit's secondary)."""
    phase = ((time - t0) / period) % 1
    half = dur / period / 2
    grid = np.arange(3 * half, 1 - 3 * half, half / 4)
    if not grid.size or sigma == 0:
        return {}
    order = np.argsort(phase)
    ph, cum = phase[order], np.concatenate([[0], np.cumsum(base - flux[order])])
    lo, hi = np.searchsorted(ph, grid - half), np.searchsorted(ph, grid + half)
    n = hi - lo
    d = np.where(n > per_dur / 2, (cum[hi] - cum[lo]) / np.maximum(n, 1), 0)
    snr = d / (sigma / np.sqrt(np.maximum(n, 1) / per_dur))
    k = np.argmax(snr)
    return {
        "dip_phase": round(float(grid[k]), 3),
        "dip_snr": round(float(snr[k]), 2),
        "dip_depth_ppm": round(float(d[k]) * 1e6, 1),
        "dip_noise_snr": round(float(-snr.min()), 2),  # strongest brightening: how far noise alone reaches
        "dip_albedo": round(float(d[k] / (depth * (np.pi * dur / period) ** 2)), 2) if depth > 0 else None,
    }


def fold(time, flux, period, t0, dur, n=60):
    """Binned light curve around mid-transit, for the site: [[hours, flux - 1 in ppm]] over +-1.5 durations."""
    hours = (((time - t0) / period + 0.5) % 1 - 0.5) * period * 24
    edges = np.linspace(-1, 1, n + 1) * min(1.5 * dur, period / 2) * 24
    idx = np.digitize(hours, edges) - 1
    ok = (idx >= 0) & (idx < n)
    counts = np.bincount(idx[ok], minlength=n)
    sums = np.bincount(idx[ok], flux[ok], minlength=n)
    mids = (edges[:-1] + edges[1:]) / 2
    return [[round(float(h), 3), round(float(s_ / c - 1) * 1e6)] for h, s_, c in zip(mids, sums, counts) if c]


def orbit(time, flux, period, t0, n=200):
    """The whole orbit, folded and binned, for the site: [[phase, flux - 1 in ppm]] over phase -0.25..0.75, so the
    transit (0) and where a second eclipse would sit on a circular orbit (0.5) are both clear of the edges.
    ponytail: fixed 0.005-phase bins smear eclipses much shorter than that (long periods); fine for showing a deep one."""
    phase = ((time - t0) / period + 0.25) % 1 - 0.25
    edges = np.linspace(-0.25, 0.75, n + 1)
    idx = np.clip(np.digitize(phase, edges) - 1, 0, n - 1)
    counts = np.bincount(idx, minlength=n)
    sums = np.bincount(idx, flux, minlength=n)
    mids = (edges[:-1] + edges[1:]) / 2
    return [[round(float(x), 4), round(float(s_ / c - 1) * 1e6)] for x, s_, c in zip(mids, sums, counts) if c]


def checks(m):
    """[(name, passed, detail)] for metrics from measure()."""
    oe, frac = m["odd_even_sigma"], m["odd_even_frac"]
    ag, rp = m.get("albedo"), m.get("rp_rearth")
    big_sec = m["secondary_snr"] >= MAX_SECONDARY_SNR and ag is not None and ag > MAX_ALBEDO
    ds, da = m.get("dip_snr"), m.get("dip_albedo")
    dip = ds is not None and ds >= max(MIN_SNR, SECONDARY_NOISE_FACTOR * m["dip_noise_snr"]) and da is not None and da > MAX_ALBEDO
    return [
        ("signal", m["snr"] >= MIN_SNR and m["depth_ppm"] > 0, f"SNR {m['snr']} (need >= {MIN_SNR}), depth {m['depth_ppm']} ppm"),
        ("transits", m["n_transits"] >= MIN_TRANSITS, f"{m['n_transits']} covered (need >= {MIN_TRANSITS})"),
        (
            "odd/even",
            oe is not None and (oe < MAX_ODD_EVEN_SIGMA or (frac is not None and frac < MAX_FRACTION)),
            f"depths differ by {oe} sigma, {frac} of depth (fails if >= {MAX_ODD_EVEN_SIGMA} sigma and >= {MAX_FRACTION}); EB at 2x period?",
        ),
        (
            "secondary",
            not big_sec,
            f"phase 0.5: SNR {m['secondary_snr']}, {m['secondary_depth_ppm']} ppm, implied albedo {ag} (fails if SNR >= {MAX_SECONDARY_SNR} and albedo > {MAX_ALBEDO})",
        ),
        (
            "radius",
            rp is None or rp <= MAX_RADIUS_EARTH,
            f"{rp} Earth radii for a {m.get('rstar')} R_sun star (need <= {MAX_RADIUS_EARTH:.1f}, 2 R_Jup)" if rp else "stellar radius unknown, not checked",
        ),
    ] + ([(
        "eccentric secondary",
        not dip,
        f"strongest dip elsewhere: phase {m['dip_phase']}, SNR {ds} (noise reaches {m['dip_noise_snr']}), {m['dip_depth_ppm']} ppm, "
        f"implied albedo {da} (fails if SNR >= {MIN_SNR} and >= {SECONDARY_NOISE_FACTOR}x noise and albedo > {MAX_ALBEDO})",
    )] if ds is not None else []) + ([centroid_check(m["centroid"])] if "centroid" in m else [])


def centroid_check(c):
    if "skipped" in c:
        return ("centroid", True, f"not checked: {c['skipped']}")
    off, sig = c["offset_arcsec"], c["offset_sigma"]
    blend = off > centroid.MAX_OFFSET_ARCSEC and sig >= centroid.MAX_OFFSET_SIGMA
    return (
        "centroid",
        not blend,
        f"dimming source {off}\" from the target ({sig} sigma, {c['sectors']} sectors; fails if > {centroid.MAX_OFFSET_ARCSEC}\" and >= {centroid.MAX_OFFSET_SIGMA} sigma): blend from a neighbouring star?",
    )


def fetch(tic):
    """Download and stitch the TESS light curve vet.py judges with. Returns (author, sectors, LightCurve) or None."""
    import lightkurve as lk

    try:
        for author in AUTHORS:
            sr = lk.search_lightcurve(f"TIC {tic}", mission="TESS", author=author, exptime=120 if author == "SPOC" else None)
            if len(sr):
                break
        else:
            return None
        try:
            lc = sr.download_all(quality_bitmask="default").stitch().remove_nans()
        except Exception as e:  # an interrupted download leaves a corrupt file in lightkurve's cache: drop it, retry once
            bad = re.search(r"Error in reading Data product (\S+\.fits)", str(e))
            if not bad:
                raise
            pathlib.Path(bad.group(1)).unlink(missing_ok=True)
            lc = sr.download_all(quality_bitmask="default").stitch().remove_nans()
    except Exception as e:
        raise Fault(f"MAST: {e}")
    return author, [int(s) for s in sorted(set(sr.table["sequence_number"]))], lc


def window(lc, dur):
    """Detrending window in cadences (odd): 3 transit durations, at least half a day."""
    return int(max(3 * dur, 0.5) / np.median(np.diff(lc.time.value))) | 1


def load(tic, period, t0, dur):
    """fetch() then flatten with the transits masked. Returns (author, sectors, time, flux) or None."""
    data = fetch(tic)
    if data is None:
        return None
    author, sectors, lc = data
    flat = lc.flatten(window_length=window(lc, dur), mask=lc.create_transit_mask(period, t0, 1.5 * dur))
    keep = np.isfinite(flat.flux.value)
    return author, sectors, flat.time.value[keep], np.asarray(flat.flux.value[keep], float)


def star(tic):
    """(radius in R_sun, TESS magnitude, (pmRA, pmDEC) in mas/yr, (ra, dec), Gaia source id) from TIC v8; missing values are None / 0."""
    from astroquery.mast import Catalogs

    try:
        t = Catalogs.query_criteria(catalog="Tic", ID=tic)
    except Exception as e:
        raise Fault(f"TIC: {e}")
    val = lambda k: float(t[k][0]) if len(t) and np.isfinite(t[k][0]) else None
    pos = (val("ra"), val("dec")) if val("ra") is not None else None
    source = str(t["GAIA"][0]) if len(t) and str(t["GAIA"][0]).isdigit() else None  # DR2 id; the same in DR3 for most stars
    return val("rad"), val("Tmag"), (val("pmRA") or 0.0, val("pmDEC") or 0.0), pos, source


# matching a catalogue entry for the *same* period is looser: single-sector TOI periods are often a few 0.1% off
# (TOI-1708.01: QLP 11.44192 d vs SPOC 11.47 d, 0.25%). Harmonics keep PERIOD_TOL, or resonant real planets would match.
KNOWN_TOL = 0.01


def known_match(known_p, period):
    return abs(known_p / period - 1) < KNOWN_TOL or same_signal(known_p, period)


def same_signal(p1, p2):
    return any(abs(p1 / p2 - h) < PERIOD_TOL * h for h in HARMONICS)


def vizier(**q):
    """Rows (dicts) from a VizieR table; the CfA mirror, since CDS's own endpoint has been returning 404s."""
    url = "https://vizier.cfa.harvard.edu/viz-bin/asu-tsv?" + urllib.parse.urlencode({k.replace("_", "-").replace("--", "."): v for k, v in q.items()})
    try:
        with urllib.request.urlopen(url, timeout=120) as r:
            lines = [l for l in r.read().decode().splitlines() if l.strip() and not l.startswith("#")]
    except Exception as e:
        raise Fault(f"VizieR: {e}")
    head = [h.strip() for h in lines[0].split("\t")] if lines else []
    return [dict(zip(head, (v.strip() for v in l.split("\t")))) for l in lines[3:]]  # after header, units, dashes


@functools.lru_cache
def eb_catalogs():
    """{tic: [(catalog, period)]} from published TESS eclipsing-binary catalogs.
    ponytail: they contain a few planets (TESS EB catalog: 95 of 4582 entries are confirmed hot Jupiters, e.g. WASP-18 b),
    so a match means "catalogued as an EB", not proof; known planets are rejected as known before this check is reached."""
    out = {}
    for name, source, col in (("TESS EB catalog", "J/ApJS/258/16", "Per"),  # Prsa+ 2022, 2-min targets
                              ("TESS OBA-type EB catalog", "J/A+A/652/A120/eb-cat", "eclPer")):  # IJspeert+ 2021, hot stars
        for r in vizier(_source=source, _out__max="unlimited", _out=f"TIC,{col}"):
            if r.get("TIC") and r.get(col):
                out.setdefault(int(r["TIC"]), []).append((name, float(r[col])))
    return out


GAIA_ORBITS = ("tbosb1", "tbosb1c", "tbosb2", "tbosb2c", "tboes")  # Gaia DR3 orbits with an RV amplitude (I/357)
# a planet can't orbit stably within ~1/3-3x a stellar companion's period (Holman & Wiegert 1999: S-type a < 0.46 a_bin,
# P-type a > ~2 a_bin; transiting circumbinary planets sit at 5.6-10x), so such an orbit means the dips are the binary
UNSTABLE_RATIO = (1 / 3, 3)
# RV amplitude of 13 Jupiter masses around a 0.5 M_sun star at 1 yr, km/s (K ~ P^-1/3); EBs 265353588/141428309 have 21/16
MAX_PLANET_K = 0.0284 * 13 * 0.5 ** (-2 / 3)


@functools.lru_cache
def gaia(source):
    """(radius in R_sun or None, [(period, K1)] spectroscopic orbits) for a Gaia DR3 source id."""
    rows = vizier(_source="I/355/gaiadr3", Source=source, _out="Source,RA_ICRS,DE_ICRS,NSS")
    if not rows:
        return None, []
    r = rows[0]
    par = [p for p in vizier(_source="I/355/paramp", _c=f"{r['RA_ICRS']} {r['DE_ICRS']}", _c__rs=1, _out="Source,Rad,Rad-Flame") if p["Source"] == source]
    rad = next((float(v) for v in (par[0]["Rad-Flame"], par[0]["Rad"]) if v), None) if par else None
    orbits = []
    if int(r["NSS"] or 0) & 2:  # bit 2: a spectroscopic solution exists
        for table in GAIA_ORBITS:
            orbits += [(float(o["Per"]), float(o["K1"])) for o in vizier(_source=f"I/357/{table}", Source=source, _out="Per,K1") if o["Per"] and o["K1"]]
    return rad, orbits


VSX_SAME_STAR_ARCSEC = 5  # a VSX eclipsing binary this close is the target itself, whatever period VSX gives
EB_TYPE = re.compile(r"E[ABW]?($|[:/|+])")  # VSX eclipsing types; not EP (a planetary transit) or ELL (ellipsoidal)


def known_eb(tic, ra, dec, period, source=None):
    """(source, period) if this signal is a catalogued eclipsing binary or Gaia sees a stellar companion where a planet would be, else None."""
    for name, p in eb_catalogs().get(tic, []):
        if same_signal(p, period):
            return name, p
    for r in vizier(_source="B/vsx/vsx", _c=f"{ra} {dec}", _c__rs=15, _out="Name,Type,Period,_r"):  # 15": within a TESS pixel
        if not EB_TYPE.match(r.get("Type", "")):
            continue
        if r.get("Period") and same_signal(float(r["Period"]), period):
            return f"VSX {r['Name']} ({r['Type']})", float(r["Period"])
        # the star itself is a catalogued EB: VSX periods from sparse surveys are often wrong (378579330: 18.83 d vs 2.64 d)
        if r.get("_r") and float(r["_r"]) < VSX_SAME_STAR_ARCSEC:
            label = f"VSX {r['Name']} ({r['Type']}, catalogued period {float(r['Period']):g} d)" if r.get("Period") else f"VSX {r['Name']} ({r['Type']})"
            return label, float(r["Period"] or 0) or period
    for p, k in gaia(source)[1] if source else []:
        if k > MAX_PLANET_K * (p / 365.25) ** (-1 / 3) and UNSTABLE_RATIO[0] < period / p < UNSTABLE_RATIO[1]:
            return f"Gaia DR3 orbit with K1 {k:.1f} km/s (a star, not a planet; no stable planet orbit at this period)", p
    return None


@functools.lru_cache  # once per process: the pipeline judges thousands of signals; catalogs change daily at most
def catalogs():
    """({tic: [(source, period)]}, {tics with a period-less TOI/CTOI}) from the TOI, CTOI and confirmed-planet lists.
    Period-less rows are single-transit candidates: the signal on that star is already known (257217518)."""
    known, singles = {}, set()
    for name, (url, tic_col, p_col) in CATALOGS.items():
        try:
            with urllib.request.urlopen(url, timeout=120) as r:
                rows = list(csv.DictReader(io.TextIOWrapper(r, "utf-8")))
        except Exception as e:
            raise Fault(f"{name} catalog: {e}")
        for row in rows:
            try:
                tic = int(row[tic_col].replace("TIC", ""))
            except ValueError:
                continue
            try:
                known.setdefault(tic, []).append((name, float(row[p_col])))
            except ValueError:
                if name != "confirmed":
                    singles.add(tic)
    return known, singles


def known_periods():
    return catalogs()[0]


def accepted(skip=None):
    """Already-accepted candidates in this repo."""
    files = sorted((ROOT / "candidates").glob("*.json"))
    return [(f, json.loads(f.read_text())) for f in files if skip is None or f.resolve() != pathlib.Path(skip).resolve()]


def vet(sub, path=None, progress=lambda stage: None):
    """Returns (verdict, report_lines, metrics); metrics["failed"] names what failed. Raises Fault on our-side errors.
    progress(stage) is called as each slow step starts, for the live desk."""
    try:
        tic, period, t0, dur = parse(sub)
    except ValueError as e:
        return "REJECTED", [f"- bad submission: {e}"], {"failed": ["bad submission"]}
    for f, c in accepted(skip=path):
        if c["tic"] == tic and same_signal(c["period_days"], period):
            return "REJECTED", [f"- already claimed in `{f.name}` by @{c.get('handle')}"], {"failed": ["claimed"]}
    if tic in catalogs()[1]:
        return "REJECTED", ["- known signal: a single-transit TOI/CTOI on this star"], {"failed": ["known"], "known": {"source": "TOI/CTOI single-transit", "period_days": None}}
    hits = [(abs(np.log(p / period)), source, p) for source, p in known_periods().get(tic, []) if known_match(p, period)]
    if hits:
        _, source, p = min(hits)
        return "REJECTED", [f"- known signal: {source} period {p} d"], {"failed": ["known"], "known": {"source": source, "period_days": p}}
    progress("checking catalogs")
    rs, tmag, pm, pos, source = star(tic)
    where = {"ra": round(pos[0], 6), "dec": round(pos[1], 6)} if pos else {}  # for the site's sky image
    eb = pos and known_eb(tic, *pos, period, source)
    if eb:
        return "REJECTED", [f"- known eclipsing binary: {eb[0]}, period {eb[1]} d"], {"failed": ["known"], "known": {"source": eb[0], "period_days": eb[1], "eb": True}} | where
    progress("downloading light curve")
    data = load(tic, period, t0, dur)
    if data is None:
        return "REJECTED", [f"- no {'/'.join(AUTHORS)} light curve on MAST for TIC {tic}"], {"failed": ["no data"]}
    progress("measuring")
    author, sectors, time, flux = data
    m = measure(time, flux, period, t0, dur) | {"author": author, "sectors": sectors} | where
    m["fold"] = fold(time, flux, period, t0, dur)
    m["orbit"] = orbit(time, flux, period, t0)
    if not rs and source:  # 120258315 (V0542 Lyr): no TIC radius, Gaia's 4.06 R_sun makes the companion 5.7 R_Jup
        rs = gaia(source)[0]
    if rs and m["depth_ppm"] > 0:
        m |= {"rstar": round(rs, 2), "rp_rearth": round(np.sqrt(m["depth_ppm"] * 1e-6) * rs * 109.1, 1)}
    results = checks(m)
    if all(ok for _, ok, _ in results):  # pixel files are big; only fetch them for a candidate that otherwise passes
        if tmag is not None and tmag < centroid.SATURATED_TMAG:
            m["centroid"] = {"skipped": f"saturated star (Tmag {tmag:.1f})"}
        else:
            try:
                progress("downloading pixels for the blend check")
                m["centroid"] = centroid.offset(tic, period, t0, dur, author, pm) or {"skipped": "transit not measurable in the pixels"}
            except Exception as e:
                raise Fault(f"pixel data: {e}")
        results = checks(m)
    lines = [f"- data: {author}, sectors {m['sectors']}"] + [f"- {'PASS' if ok else 'FAIL'} {n}: {d}" for n, ok, d in results]
    m["failed"] = [n for n, ok, _ in results if not ok]
    return ("REJECTED" if m["failed"] else "ACCEPTED"), lines, m


def plain(o):
    """json.dumps fallback: numpy scalars (checks compare numpy floats, giving numpy bools) as Python values."""
    if isinstance(o, np.generic):
        return o.item()
    raise TypeError(f"not JSON serializable: {type(o).__name__}")


def record(sub, verdict, m, handle, name):
    """Save a judged signal: candidates/<name> if ACCEPTED, checked/<name> if it was measured and ruled out.
    Malformed, duplicate or data-less submissions teach nothing and are not kept. Returns the path or None."""
    if verdict != "ACCEPTED" and m.get("failed", [None])[0] in (None, "bad submission", "claimed", "no data"):
        return None
    keep = {k: sub[k] for k in ("tic", "period_days", "t0_btjd", "duration_hours", "model", "notes") if k in sub}
    path = ROOT / ("candidates" if verdict == "ACCEPTED" else "checked") / name
    path.parent.mkdir(exist_ok=True)
    rec = keep | {"handle": handle, "accepted" if verdict == "ACCEPTED" else "checked": datetime.now(timezone.utc).date().isoformat(), "vet": m}
    if "fold" in m:  # the checks as judged, with their thresholds at the time, so a record explains itself
        rec["checks"] = [{"name": n, "ok": ok, "detail": d} for n, ok, d in checks(m)]
    path.write_text(json.dumps(rec, indent=2, default=plain) + "\n")
    return path


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("candidate")
    ap.add_argument("--handle", help="GitHub login to credit (CI sets this from the PR author)")
    ap.add_argument("--record", metavar="NAME", help="save the result as candidates/NAME (accepted) or checked/NAME (ruled out)")
    a = ap.parse_args()
    try:
        sub = json.loads(pathlib.Path(a.candidate).read_text())
        if not isinstance(sub, dict):
            raise ValueError("not a JSON object")
    except ValueError as e:
        print(f"**REJECTED**\n\n- unreadable JSON: {e}")
        return 1
    try:
        verdict, lines, m = vet(sub, a.candidate)
    except Fault as e:
        print(f"**FAULT** (our side, will be retried)\n\n- {e}")
        return 2
    except Exception as e:  # a crash is our bug, not the candidate's fault
        print(f"**FAULT** (vet.py crashed, maintainers notified via the failed run)\n\n- {type(e).__name__}: {e}")
        return 2
    print(f"**{verdict}** TIC {sub.get('tic')} P={sub.get('period_days')} d\n\n" + "\n".join(lines))
    if a.record:
        record(sub, verdict, m, a.handle, a.record)
    return 0 if verdict == "ACCEPTED" else 1


if __name__ == "__main__":
    sys.exit(main())
