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
import socket
import sys
import urllib.parse
import urllib.request
from datetime import datetime, timezone

import numpy as np

# astroquery downloads light curves with read timeout=None, so a stalled MAST connection hangs a worker (or a test run)
# forever; every library here falls back to the socket default, so give it one
socket.setdefaulttimeout(300)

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
# not used: a central (in-transit core) depth for the radius. The box depth reads low on grazing and limb-darkened transits
# (257217518: 12 vs >= 15 R_E), but that one needs 3.4x the depth to cross 2 R_Jup, the only review case a deeper depth
# would tip over is 265353588 (catalogued anyway), and 10-20% deeper puts the most inflated real hot Jupiters over the limit
# an EB at twice the period shows its own orbit out of eclipse (spots, reflection, beaming locked to it); a planet makes
# nothing at 2P. 229676401: 1042 ppm at 2P vs at most 346 at control periods; calibration planets and EBs stay <= 0.73x
MODULATION_NOISE_FACTOR = 2.0
MIN_CYCLES = 20  # of 2P in the data; with fewer, stellar rotation near 2P can't be told from an orbit
# a dip carved out of a smooth stellar wave at P: fit the out-of-transit fold with a few harmonics of P and see how much of
# the dip they already predict. Pulsators/spotted stars in review (150166711, 367529484, 367838785, 391927730, 219812966)
# keep <= 0.46 of their depth with out-of-transit waves 0.9-2.7x the depth; calibration planets and EBs keep >= 0.94
# (noise can fake a small residual only when the wave is noise too: theirs are <= 0.34x)
WAVE_HARMONICS = 4  # 6 extrapolates wildly into the masked transit, 2-3 can't follow a pulsation's shape
MAX_WAVE_FACTOR = 0.5  # out-of-transit wave (peak to peak) at least half the depth...
MIN_DEPTH_LEFT = 0.5  # ...and less than half the dip survives removing it
# a transit keeps its depth from sector to sector; a pulsation drifting against P or a PDC artefact doesn't. Review FPs
# 237208500 (S74 alone, 8.2 sigma, ratio 0.05) and 233529474 (gamma Dor, -1251 ppm in S84 against +455, 5.2 sigma at the TCE
# period). Fails when one sector is >= SECTOR_SIGMA from the rest AND the smaller depth is under SECTOR_RATIO of the larger
# (negative: a brightening where the transit should be). Errors take the per-event depth scatter, so spot crossings and flares
# on active stars count (round 5: binned-noise errors alone failed TOI-2048 b, TOI-7389 b, TOI-3353 b; now -2.1, 2.6, 4.1
# sigma); HD 106315 b (one 958 ppm event among ~300 ppm ones) sits at -4.8 sigma with ratio 0.34. Held-out (round 6): newly
# rejected FPs TOI-1689.01, TOI-692.01, TOI-1488.01 and TOI-1552.01; one real planet, TOI-2015 b (-5.5 sigma, ratio 0.05): its
# large TTVs move transits off a linear ephemeris. ponytail: a TTV planet fails this; fit per-sector times if more turn up
SECTOR_SIGMA = 5.0
SECTOR_RATIO = 0.25
# a box at another phase that brightens as much as the transit dims: the noise, not a transit. Review FPs 233088466
# (sector-edge ramps, 25.6 vs 23.9), 294754396 (flaring M dwarf, 225 vs 16.4) and 435280782 (spots, 11.7 vs 7.7);
# calibration planets' noise <= 0.22x their SNR. Held-out (round 5): newly rejected FPs TOI-1485.01 (giant, SV) and
# TOI-7605.01 (NEB), no real planet (highest: TOI-5398.02, 0.55x)
MAX_NOISE_FACTOR = 1.0
# orbit physics from the star's mass and radius: no known planet orbits closer than a/R* 2.08 (TOI-2431 b; the Roche limit
# of a rocky planet is ~1.5-2); review FPs 367838785, 69023981, 219812966 would orbit at 1.02-1.19 R*, at the photosphere
MIN_A_RSTAR = 1.5
# a transit can't outlast a central crossing at this density by much: eccentricity stretches it at most (1+e)/sqrt(1-e^2),
# 2x at e 0.6. Review FPs 34854440 and 391927730 are 2.3x and 2.2x; 99.8% of archive planets are <= 2x (median 0.9)
MAX_DURATION_FACTOR = 2.0
# not used: limits on the P (reflection) and P/2 (ellipsoidal) terms. The ellipsoidal bound needs a/R*, which a grazing
# transit's duration doesn't give, and WASP-18 b's real 180 ppm sits 12x above its control periods; neither caught a
# calibration EB the other checks missed
# up to 5x: TOI-4635 (an FP binary at 49.1 d) came back as a TCE at exactly a quarter of its period
HARMONICS = (1 / 5, 1 / 4, 1 / 3, 1 / 2, 1, 2, 3, 4, 5)
PERIOD_TOL = 0.002  # true aliases are exact harmonics; near-resonant real planets sit ~0.5-2% off (TOI-270 d/c = 2.010)
AUTHORS = ("SPOC", "TESS-SPOC", "QLP")  # first one with data wins, so everyone is judged on the same light curve
ROOT = pathlib.Path(__file__).parent
CATALOGS = {  # name: (url, TIC column, period column); epochs come from EPOCH_COLS
    "TOI": ("https://exofop.ipac.caltech.edu/tess/download_toi.php?sort=toi&output=csv", "TIC ID", "Period (days)"),
    "CTOI": ("https://exofop.ipac.caltech.edu/tess/download_ctoi.php?sort=ctoi&output=csv", "TIC ID", "Period (days)"),
    "confirmed": (
        "https://exoplanetarchive.ipac.caltech.edu/TAP/sync?query=select+tic_id,pl_orbper,pl_tranmid,ra,dec+from+pscomppars"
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


def harmonic(time, flux, period, t0):
    """Semi-amplitude of a sinusoid at twice the period, fitted with P and P/2 terms so phase curves and ellipsoidal
    variation (WASP-18 b: 150 and 180 ppm) don't leak into it."""
    x = 2 * np.pi * (time - t0) / period
    c = np.linalg.lstsq(np.column_stack([np.ones_like(x)] + [f(h * x) for h in (0.5, 1, 2) for f in (np.cos, np.sin)]), flux - 1, rcond=None)[0]
    return float(np.hypot(c[1], c[2]))


def modulation(time, flux, period, t0, dur):
    """Out-of-transit flux at twice the period (ppm), and the most the same fit reaches at control periods (the red-noise extreme)."""
    phase = ((time - t0) / period) % 1
    w = 1.5 * dur / period
    dev = np.abs(flux - np.median(flux))
    out = (np.minimum(phase, 1 - phase) > w) & (np.abs(phase - 0.5) > w) & (dev < 5 * 1.4826 * np.median(dev))
    if np.ptp(time) < MIN_CYCLES * 2 * period or out.sum() < 100:
        return {}
    t, f = time[out], flux[out]
    ctrl = [r for r in np.linspace(0.75, 1.33, 59) if min(abs(r * k - 1) for k in (0.5, 2 / 3, 1, 1.5, 2)) > 0.03]
    return {"mod_2p_ppm": round(harmonic(t, f, period, t0) * 1e6, 1), "mod_2p_noise_ppm": round(max(harmonic(t, f, period * r, t0) for r in ctrl) * 1e6, 1)}


# judged only when the wave is significant and coherent. Round 5: judging every big wave rejected a real planet on a spotted star
# (TOI-3353 b: wave 3.4x a 600 ppm depth, 0.41 left, but rotation folded at P: its sinusoid at P is 0.37x the control periods'
# and its phase wanders from sector to sector). A pulsation (or a white dwarf's spot) keeps its period and phase for years.
# Held-out (round 6): newly rejected TOI-1488.01 (rapid rotator, retired as SV), no real planet (highest planet ratio 1.19)
WAVE_NOISE_FACTOR = 2.0  # sinusoid at P vs the most any control period reaches: review FPs 2.4-16, calibration planets <= 1.27 (WASP-18 b)
MIN_WAVE_COHERENCE = 0.6  # resultant of per-sector phases: review FPs 0.76-1.0, TOI-3353 b 0.27 (spots wander), 237208500 0.52
# or a coherent wave far bigger than the dip, which no planet's phase curve makes (WASP-18 b: 0.05x); 176874136: 8.3x, the dip
# being the trough of a 2.4 mmag wave the flattening half-follows, so removing the fitted wave even "deepens" it
MAX_WAVE_RATIO = 4.0


def sinusoid(t, f, period, t0):
    """Complex amplitude (cos - i sin coefficients) of the best sinusoid at this period."""
    x = 2 * np.pi * (t - t0) / period
    c = np.linalg.lstsq(np.column_stack([np.ones_like(x), np.cos(x), np.sin(x)]), f, rcond=None)[0]
    return complex(c[1], -c[2])


def wave(time, flux, period, t0, dur, sector=None):
    """The fold outside +-1 duration: peak-to-peak (ppm) of a WAVE_HARMONICS-harmonic fit at P and the fraction of the box depth
    left once that fit, carried across the transit, is removed; and the sinusoid at P (its own period scanned +-REFINE_SPAN,
    so a pulsation slightly off P isn't smeared) against control periods, with its phase coherence over sectors."""
    phase = ((time - t0) / period + 0.5) % 1 - 0.5
    half = dur / period / 2
    intr, fit = np.abs(phase) < half, np.abs(phase) > 2 * half
    dev = np.abs(flux - np.median(flux))
    fit &= dev < 5 * 1.4826 * np.median(dev)
    if intr.sum() < 3 or fit.sum() < 100:
        return {}
    x = 2 * np.pi * phase
    a = np.column_stack([np.ones_like(x)] + [f(h * x) for h in range(1, WAVE_HARMONICS + 1) for f in (np.cos, np.sin)])
    c = np.linalg.lstsq(a[fit], flux[fit], rcond=None)[0]
    model = a @ c
    depth = np.median(flux[fit]) - flux[intr].mean()
    if not depth > 0:
        return {}
    out = {"wave_ppm": round(float(np.ptp(model[fit])) * 1e6, 1), "wave_depth_left": round(float((model[intr] - flux[intr]).mean() / depth), 2)}
    t, f = time[fit], flux[fit]
    n = int(min(401, 8 * REFINE_SPAN * np.ptp(t) / period + 1)) | 1  # a quarter cycle of drift per step
    pw = max(period * (1 + np.linspace(-REFINE_SPAN, REFINE_SPAN, n)), key=lambda p: abs(sinusoid(t, f, p, t0)))
    ctrl = [r for r in np.linspace(0.75, 1.33, 59) if min(abs(r * k - 1) for k in (0.5, 2 / 3, 1, 1.5, 2)) > 0.03]
    noise = max(abs(sinusoid(t, f, period * r, t0)) for r in ctrl)
    out |= {"wave_period_days": round(float(pw), 6), "wave_sine_ppm": round(2 * abs(sinusoid(t, f, pw, t0)) * 1e6, 1),
            "wave_noise_ratio": round(abs(sinusoid(t, f, pw, t0)) / noise, 2) if noise > 0 else None}
    if sector is not None:  # sectors that span 3 cycles
        z = [sinusoid(t[k], f[k], pw, t0) for k in (sector[fit] == s for s in np.unique(sector[fit])) if k.sum() >= 100 and np.ptp(t[k]) >= 3 * pw]
        if len(z) >= 2:
            out["wave_coherence"] = round(abs(sum(z)) / sum(map(abs, z)), 2)
    return out


def sector_depths(time, flux, sector, period, t0, dur):
    """The sector whose depth disagrees most with the rest's: {"worst_sector", "sector_depth_ppm", "rest_depth_ppm", "sector_sigma",
    "sector_ratio"} (ratio = smaller / larger depth); {} with fewer than two sectors that each cover a transit."""
    phase = ((time - t0) / period + 0.5) % 1 - 0.5
    intr = np.abs(phase) < dur / period / 2
    per_dur = max(dur / np.median(np.diff(time)), 1)
    # per-event depths: their spread is the honest error on an active star, where binned noise misses spot-crossing and flare
    # scatter between events (MAD, so a few drifting sectors don't hide themselves)
    ep, inv, n = np.unique(np.round((time[intr] - t0) / period).astype(int), return_inverse=True, return_counts=True)
    full = n >= per_dur / 2
    d_ev = (np.median(flux[~intr]) - np.bincount(inv, flux[intr]) / n)[full]
    ev_sigma = 1.4826 * np.median(np.abs(d_ev - np.median(d_ev))) if full.sum() >= 3 else 0.0
    ev_sector = np.array([sector[intr][inv == i][0] for i in np.flatnonzero(full)])
    rows = []
    for s in np.unique(sector):
        k = (ev_sector == s).sum()
        if not k:
            continue  # no transit even half covered
        d, e = centroid.dip(time[sector == s], flux[sector == s], period, t0, dur)
        if np.isfinite(e) and e > 0:
            rows.append((int(s), d, max(e, ev_sigma / np.sqrt(k))))
    if len(rows) < 2:
        return {}
    s_, d, e = (np.array(c) for c in zip(*rows))
    w = 1 / e**2
    rest = ((w * d).sum() - w * d) / (w.sum() - w)
    z = (d - rest) / np.hypot(e, 1 / np.sqrt(w.sum() - w))
    lo, hi = np.minimum(d, rest), np.maximum(d, rest)
    ratio = np.where(hi > 0, lo / np.where(hi > 0, hi, 1), 1.0)
    bad = (np.abs(z) >= SECTOR_SIGMA) & (ratio < SECTOR_RATIO)
    k = int(np.argmax(np.abs(z) * (1 + bad * 1e6)))  # a failing sector if there is one, else the most discrepant
    return {"worst_sector": int(s_[k]), "sector_depth_ppm": round(float(d[k]) * 1e6, 1), "rest_depth_ppm": round(float(rest[k]) * 1e6, 1),
            "sector_sigma": round(float(z[k]), 1), "sector_ratio": round(float(ratio[k]), 2)}


# a dip that sits on a data gap or sector edge can be the edge itself (scattered light, a PDC ramp): 464013520's two deep
# events sat 0.01 d before a gap and 0.03 d before a sector end with background jumps, its one well-bracketed event (S12) was
# flat. Ask for events with baseline on both sides
MIN_CLEAN_TRANSITS = 2


def clean_events(time, period, t0, dur):
    """{"clean_transits"}: events at least half covered in transit and in each duration-long flank just before and after."""
    rel = (time - t0) / period
    epoch = np.round(rel).astype(int)
    x = (rel - epoch) * period / dur  # in durations from the event's mid-time
    per_dur = max(dur / np.median(np.diff(time)), 1)
    ok = None
    for lo, hi in ((-0.5, 0.5), (-1.5, -0.5), (0.5, 1.5)):
        e, n = np.unique(epoch[(x >= lo) & (x < hi)], return_counts=True)
        got = set(e[n >= per_dur / 2])
        ok = got if ok is None else ok & got
    return {"clean_transits": len(ok)}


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
        "orbit at 2P",
        not (m["mod_2p_ppm"] > MODULATION_NOISE_FACTOR * m["mod_2p_noise_ppm"]),
        f"out-of-transit flux varies by {m['mod_2p_ppm']} ppm at twice the period, {m['mod_2p_noise_ppm']} at control periods "
        f"(fails if > {MODULATION_NOISE_FACTOR}x): an EB with a 2P orbit?",
    )] if "mod_2p_ppm" in m else []) + ([(
        "eccentric secondary",
        not dip,
        f"strongest dip elsewhere: phase {m['dip_phase']}, SNR {ds} (noise reaches {m['dip_noise_snr']}), {m['dip_depth_ppm']} ppm, "
        f"implied albedo {da} (fails if SNR >= {MIN_SNR} and >= {SECONDARY_NOISE_FACTOR}x noise and albedo > {MAX_ALBEDO})",
    ), (
        "red noise",
        m["dip_noise_snr"] < MAX_NOISE_FACTOR * m["snr"],
        f"strongest brightening at another phase SNR {m['dip_noise_snr']} vs the transit's {m['snr']} (fails if >= {MAX_NOISE_FACTOR}x): noise as strong as the signal",
    )] if ds is not None else []) + ([(
        "events at gaps",
        m["clean_transits"] >= MIN_CLEAN_TRANSITS,
        f"{m['clean_transits']} events with data a duration either side (need >= {MIN_CLEAN_TRANSITS}): the rest sit at gaps or sector edges",
    )] if "clean_transits" in m else []) + ([wave_check(m)] if m.get("wave_coherence") is not None and m.get("wave_noise_ratio") is not None else []) + ([(
        "orbit size",
        m["a_rstar"] >= MIN_A_RSTAR,
        f"a/R* {m['a_rstar']} for a {m['mstar']} M_sun, {m['rstar']} R_sun star (need >= {MIN_A_RSTAR}; no known planet is under 2)",
    ), (
        "duration",
        m["duration_factor"] <= MAX_DURATION_FACTOR,
        f"{m['duration_factor']}x the longest central transit at this stellar density (need <= {MAX_DURATION_FACTOR}x, allowing eccentricity)",
    )] if "a_rstar" in m else []) + ([centroid_check(m["centroid"])] if "centroid" in m else [])


def wave_check(m):
    big = m["wave_ppm"] >= MAX_WAVE_FACTOR * m["depth_ppm"] and m["wave_depth_left"] < MIN_DEPTH_LEFT
    huge = m["wave_ppm"] > MAX_WAVE_RATIO * m["depth_ppm"]
    real = m["wave_noise_ratio"] > WAVE_NOISE_FACTOR and m["wave_coherence"] >= MIN_WAVE_COHERENCE
    return (
        "stellar wave",
        not (real and (big or huge)),
        f"out-of-transit wave at P: sinusoid {m['wave_sine_ppm']} ppm, {m['wave_noise_ratio']}x control periods, phase coherence "
        f"{m['wave_coherence']} over sectors; {m['wave_ppm']} ppm peak to peak, removing it leaves {m['wave_depth_left']} of the "
        f"{m['depth_ppm']} ppm dip (fails if > {WAVE_NOISE_FACTOR}x and >= {MIN_WAVE_COHERENCE} coherent, and either < {MIN_DEPTH_LEFT} "
        f"left or the wave > {MAX_WAVE_RATIO}x the dip): a pulsation's trough?",
    )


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
            lc = stitch(sr.download_all(quality_bitmask="default"))
        except Exception as e:  # an interrupted download leaves a corrupt file in lightkurve's cache: drop it, retry once
            bad = re.search(r"Error in reading Data product (\S+\.fits)", str(e))
            if not bad:
                raise
            pathlib.Path(bad.group(1)).unlink(missing_ok=True)
            lc = stitch(sr.download_all(quality_bitmask="default"))
    except Exception as e:
        raise Fault(f"MAST: {e}")
    return author, [int(s) for s in sorted(set(sr.table["sequence_number"]))], lc


def stitch(lcs):
    """One normalised light curve with a per-cadence "sector" column (for sector_depths)."""
    for lc in lcs:
        lc["sector"] = np.full(len(lc), lc.meta.get("SECTOR", 0))
    return lcs.stitch().remove_nans()


def window(lc, dur):
    """Detrending window in cadences (odd): 3 transit durations, at least half a day."""
    return int(max(3 * dur, 0.5) / np.median(np.diff(lc.time.value))) | 1


# the pipeline passes SPOC's TCE period as-is, and a period 0.08% off smears the fold: 402777927's TCE (0.228665 d) drifted half
# a phase between sectors, so the dip seemed to live in S18 only; at the refined 0.2284924 d it is in all four, SNR 8 -> 28,
# and the pixels put it on a star 35" away. A narrow BLS scan, anchored to an event within half a duration of t0 and taken
# only if it clearly beats the submitted period, so it can't wander onto another signal or fit noise
REFINE_SPAN = 0.001  # +-0.1% of P
REFINE_MIN_GAIN = 1.2  # BLS SNR ratio over the submitted period
# with few events a period error barely drifts, and the scan just slides each event onto nearby noise: 233088466 (4 events
# at sector edges, P 128 d) went from 23.9 to 35.8 SNR and past the red-noise check
REFINE_MIN_EVENTS = 10


def refine(time, flux, period, t0, dur):
    """(period, t0) from a narrow BLS fine-scan of a flattened light curve, or the submitted ones if it doesn't clearly win."""
    from astropy.timeseries import BoxLeastSquares

    if len(np.unique(np.round((time[np.abs(((time - t0) / period + 0.5) % 1 - 0.5) < dur / period / 2] - t0) / period))) < REFINE_MIN_EVENTS:
        return period, t0
    n = int(min(2001, max(3, 6 * REFINE_SPAN * np.ptp(time) / dur))) | 1  # steps of a third of a duration's drift
    grid = period * (1 + np.linspace(-REFINE_SPAN, REFINE_SPAN, n))
    try:
        r = BoxLeastSquares(time, flux).power(grid, dur, objective="snr")
    except Exception:  # too little data to fold: judge as submitted
        return period, t0
    tc = r.transit_time + np.round((t0 - r.transit_time) / r.period) * r.period  # the refined event nearest t0
    ok = np.isfinite(r.power) & (np.abs(tc - t0) < dur / 2)
    base = r.power[n // 2] if ok[n // 2] else 0.0
    if not ok.any() or not np.nanmax(np.where(ok, r.power, -np.inf)) > REFINE_MIN_GAIN * max(base, 0):
        return period, t0
    k = int(np.argmax(np.where(ok, r.power, -np.inf)))
    return float(r.period[k]), float(tc[k])


def load(tic, period, t0, dur):
    """fetch(), refine() the ephemeris, then flatten with the transits masked. Returns (author, sectors, time, flux, slow, sector,
    period, t0) or None; slow is flattened only on 8x the period, keeping variability locked to a 2P orbit (229676401: a 1-day
    window made a false 6-sigma odd/even by half-following it)."""
    data = fetch(tic)
    if data is None:
        return None
    author, sectors, lc = data
    w = window(lc, dur)
    flat = lc.flatten(window_length=w, mask=lc.create_transit_mask(period, t0, 1.5 * dur))
    keep = np.isfinite(flat.flux.value)
    period, t0 = refine(flat.time.value[keep], np.asarray(flat.flux.value[keep], float), period, t0, dur)
    mask = lc.create_transit_mask(period, t0, 1.5 * dur)
    flat = lc.flatten(window_length=w, mask=mask)
    slow = lc.flatten(window_length=max(w, int(8 * period / np.median(np.diff(lc.time.value))) | 1), mask=mask) if \
        np.ptp(lc.time.value) >= MIN_CYCLES * 2 * period else flat
    keep = np.isfinite(flat.flux.value) & np.isfinite(slow.flux.value)
    return author, sectors, flat.time.value[keep], np.asarray(flat.flux.value[keep], float), np.asarray(slow.flux.value[keep], float), \
        np.asarray(lc["sector"].value, int)[keep], period, t0


def star(tic):
    """(radius in R_sun, TESS magnitude, (pmRA, pmDEC) in mas/yr, (ra, dec), Gaia source id, mass in M_sun, log g in cgs,
    distance in pc) from TIC v8;
    missing values are None / 0."""
    from astroquery.mast import Catalogs

    try:
        t = Catalogs.query_criteria(catalog="Tic", ID=tic)
    except Exception as e:
        raise Fault(f"TIC: {e}")
    val = lambda k: float(t[k][0]) if len(t) and np.isfinite(t[k][0]) else None
    pos = (val("ra"), val("dec")) if val("ra") is not None else None
    source = str(t["GAIA"][0]) if len(t) and str(t["GAIA"][0]).isdigit() else None  # DR2 id; the same in DR3 for most stars
    return val("rad"), val("Tmag"), (val("pmRA") or 0.0, val("pmDEC") or 0.0), pos, source, val("mass"), val("logg"), val("d")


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


# Gaia's own RV-variability cut (Katz+ 2023): chi2 p-value <= 0.01 and renormalised gof > 4; only published for G_RVS <= 12,
# where e_RV = std(epoch RVs) * sqrt(pi / 2N), so the epoch scatter is e_RV * sqrt(2N / pi). A star whose scatter exceeds the
# biggest planet's K is being pulled by a star: 257217518 6.8, 337129672 5.1, 6895773 13.6 km/s. Real planets: WASP-18 1.5
# (p = 0, but under its 4.3 limit), and hot fast rotators (KELT-9/20, HAT-P-70, MASCARA-1/4, WASP-33: broad lines, big
# errors) all have p >= 0.03, so no Teff or vbroad guard is needed
MAX_RV_PVALUE, MIN_RV_GOF = 0.01, 4
# bolometric correction in G (Andrae+ 2018 polynomial to 8000 K; hotter from Pecaut & Mamajek BC_V) and dwarf Teff vs BP-RP
# (Pecaut & Mamajek), for a Stefan-Boltzmann radius when neither TIC nor FLAME has one (hot stars: 273996323, B7, ~3.3 R_sun)
# ponytail: colour Teff ignores reddening (cooler, so a bigger radius); 378579330, a reddened O star, is far over either way
BC_TEFF, BC_G = (3300, 3500, 4000, 4500, 5000, 5772, 6500, 7000, 8000, 10000, 15000, 20000, 30000, 40000), \
    (-1.21, -0.96, -0.50, -0.21, -0.05, 0.06, 0.08, 0.08, 0.02, -0.35, -1.2, -1.95, -2.95, -3.6)
BPRP, BPRP_TEFF = (-0.33, -0.2, -0.1, 0.0, 0.15, 0.3, 0.45, 0.6, 0.82, 1.0, 1.4, 1.84, 2.5, 3.2), \
    (31000, 18500, 13500, 9700, 8600, 7600, 6900, 6400, 5770, 5200, 4450, 3850, 3400, 3050)


def sb_radius(g, plx, teff, ag=0.0):
    """R_sun from apparent G, parallax (mas), Teff and G extinction: L from the absolute magnitude, R = sqrt(L) / (Teff/5772)^2."""
    mbol = g + 5 * np.log10(plx / 100) - ag + np.interp(teff, BC_TEFF, BC_G)
    return float(10 ** (-0.2 * (mbol - 4.74)) * (5772 / teff) ** 2)


@functools.lru_cache
def gaia(source):
    """Gaia DR3 facts for a source id: {"rstar" R_sun or None, "mstar" M_sun (FLAME) or None, "orbits" [(period, K1)], "rv_scatter" km/s (None unless
    significantly variable), "rv_epochs", "ruwe", "ipd_multi_peak" %}; {} if Gaia has no such source."""
    rows = vizier(_source="I/355/gaiadr3", Source=source, _out="Source,RA_ICRS,DE_ICRS,NSS,Plx,RPlx,Gmag,BP-RP,Teff,AG,RUWE,IPDfmp,e_RV,o_RV,RVgof,RVchi2")
    if not rows:
        return {}
    r = rows[0]
    num = lambda k: float(r[k]) if r.get(k) else None
    par = [p for p in vizier(_source="I/355/paramp", _c=f"{r['RA_ICRS']} {r['DE_ICRS']}", _c__rs=1, _out="Source,Rad,Rad-Flame,Mass-Flame") if p["Source"] == source]
    rad = next((float(v) for v in (par[0]["Rad-Flame"], par[0]["Rad"]) if v), None) if par else None
    teff = num("Teff") or (num("BP-RP") is not None and float(np.interp(num("BP-RP"), BPRP, BPRP_TEFF)))
    if rad is None and teff and (num("RPlx") or 0) > 5 and num("Gmag") is not None:
        rad = sb_radius(num("Gmag"), num("Plx"), teff, num("AG") or 0.0)
    orbits = []
    if int(r["NSS"] or 0) & 2:  # bit 2: a spectroscopic solution exists
        for table in GAIA_ORBITS:
            orbits += [(float(o["Per"]), float(o["K1"])) for o in vizier(_source=f"I/357/{table}", Source=source, _out="Per,K1") if o["Per"] and o["K1"]]
    variable = r.get("RVchi2") and num("RVchi2") <= MAX_RV_PVALUE and (num("RVgof") or 0) > MIN_RV_GOF
    n = int(r["o_RV"] or 0)
    return {"rstar": rad, "mstar": float(par[0]["Mass-Flame"]) if par and par[0]["Mass-Flame"] else None, "orbits": orbits, "rv_scatter": round(num("e_RV") * (2 * n / np.pi) ** 0.5, 2) if variable else None,
            "rv_epochs": n, "ruwe": num("RUWE"), "ipd_multi_peak": num("IPDfmp")}


VSX_SAME_STAR_ARCSEC = 5  # a VSX eclipsing binary this close is the target itself, whatever period VSX gives
EB_TYPE = re.compile(r"E[ABW]?($|[:/|+])")  # VSX eclipsing types; not EP (a planetary transit) or ELL (ellipsoidal)
# a variable star several pixels away still leaks into the aperture or SPOC's background estimate (subtracted, so its
# light curve comes out upside down): RR Lyrae 86" and 99" away made review FPs 98178510 and 77359396. 150" spans the
# SPOC 2-min stamp; VSX includes Gaia DR3's RR Lyrae and eclipsing binaries
NEAR_VARIABLE_ARCSEC = 150
VARIABLE_TYPE = re.compile(r"E[ABW]?($|[:/|+])|ELL|RR|DSCT|HADS|GDOR|SXPHE|D?CEP|CW|BCEP|SPB")  # eclipsing and pulsating
# any variable class at the target itself counts when VSX gives no period or this one (66419115: Gaia "WD", a variable white
# dwarf; 176874136: Gaia DSCT|GDOR|SXPHE), except a planet (EP) and, with no period, spots and flares: most active planet hosts
# carry Gaia's ROT/BY/RS label (K2-131: ROT), which says nothing about this period
ACTIVE_TYPE = re.compile(r"ROT|BY|RS|UV|YSO|INS|ACV|VAR|MISC|[LS]($|[:|])")  # spots, flares, young stars, unclassified


def known_eb(tic, ra, dec, period, source=None):
    """(source, period, kind) if this signal is a catalogued eclipsing binary (kind "eb"), a nearby variable star at this
    period ("variable"), or Gaia sees a stellar companion where a planet would be ("companion"); else None."""
    for name, p in eb_catalogs().get(tic, []):
        if same_signal(p, period):
            return name, p, "eb"
    for r in sorted(vizier(_source="B/vsx/vsx", _c=f"{ra} {dec}", _c__rs=NEAR_VARIABLE_ARCSEC, _out="Name,Type,Period,_r"), key=lambda r: float(r["_r"] or 0)):
        same_star = float(r["_r"] or 99) < VSX_SAME_STAR_ARCSEC and r.get("Type") and "EP" not in r["Type"].split("|")[0].split("+")
        if same_star and (same_signal(float(r["Period"]), period) if r.get("Period") else not ACTIVE_TYPE.match(r["Type"])):
            return f"VSX {r['Name']} ({r['Type']}, {float(r['_r']):.0f}\" away: the star itself varies)", float(r["Period"] or 0) or period, \
                "eb" if EB_TYPE.match(r["Type"]) else "variable"
        if not VARIABLE_TYPE.match(r.get("Type", "")):
            continue
        if r.get("Period") and same_signal(float(r["Period"]), period):
            kind = "eb" if EB_TYPE.match(r["Type"]) and float(r["_r"] or 0) < VSX_SAME_STAR_ARCSEC else "variable"
            return f"VSX {r['Name']} ({r['Type']}, {float(r['_r']):.0f}\" away)", float(r["Period"]), kind
        # the star itself is a catalogued EB: VSX periods from sparse surveys are often wrong (378579330: 18.83 d vs 2.64 d)
        if EB_TYPE.match(r["Type"]) and r.get("_r") and float(r["_r"]) < VSX_SAME_STAR_ARCSEC:
            label = f"VSX {r['Name']} ({r['Type']}, catalogued period {float(r['Period']):g} d)" if r.get("Period") else f"VSX {r['Name']} ({r['Type']})"
            return label, float(r["Period"] or 0) or period, "eb"
    g = gaia(source) if source else {}
    k_max = MAX_PLANET_K * (period / 365.25) ** (-1 / 3)
    for p, k in g.get("orbits", []):
        if k > MAX_PLANET_K * (p / 365.25) ** (-1 / 3) and UNSTABLE_RATIO[0] < period / p < UNSTABLE_RATIO[1]:
            return f"Gaia DR3 orbit with K1 {k:.1f} km/s (a star, not a planet; no stable planet orbit at this period)", p, "companion"
    # with no orbit solved, the epoch scatter itself: a sine of semi-amplitude K has scatter K / sqrt(2), so this leaves a margin
    if not g.get("orbits") and (g.get("rv_scatter") or 0) > k_max:
        return f"Gaia DR3 RV scatter {g['rv_scatter']} km/s over {g['rv_epochs']} epochs (a planet at this period gives K <= {k_max:.1f})", period, "companion"
    return None


# epoch column and its offset to BTJD (BJD - 2457000) per catalog
EPOCH_COLS = {"TOI": ("Epoch (BJD)", 2457000), "CTOI": ("Transit Epoch (BJD)", 2457000), "confirmed": ("pl_tranmid", 2457000)}
# Kepler objects of interest, false positives included: no TIC ids, so they are matched by position (KOI-531, KOI-554)
KOI_URL = ("https://exoplanetarchive.ipac.caltech.edu/TAP/sync?query=select+kepoi_name,ra,dec,koi_period,koi_time0bk,"
           "koi_disposition+from+cumulative&format=csv")


def sky(v):
    """Degrees from a catalog RA/Dec cell, decimal or sexagesimal ('10:01:24.03'); RA in hours when sexagesimal."""
    if ":" not in v:
        return float(v)
    parts = [float(x) for x in v.split(":")]
    sign = -1 if v.strip().startswith("-") else 1
    return sign * (abs(parts[0]) + parts[1] / 60 + parts[2] / 3600)


@functools.lru_cache(maxsize=1)  # once per process: the pipeline judges thousands of signals; catalogs change daily at most
def catalogs():
    """({tic: [(source, period, epoch_btjd or None)]}, {tics with a period-less TOI/CTOI}, [(ra, dec, tic, source, period,
    epoch)]) from the TOI, CTOI and confirmed-planet lists, plus Kepler KOIs (positions only, tic 0). Period-less rows are single-transit candidates: the signal on that star is already known
    (257217518). The positions catch TOIs filed under another TIC id for the same star (TIC duplicates and splits)."""
    known, singles, places = {}, set(), []
    for name, (url, tic_col, p_col) in CATALOGS.items():
        for attempt in range(3):  # ExoFOP is often slow for minutes at a time
            try:
                with urllib.request.urlopen(url, timeout=300) as r:
                    rows = list(csv.DictReader(io.TextIOWrapper(r, "utf-8")))
                break
            except Exception as e:
                if attempt == 2:
                    raise Fault(f"{name} catalog: {e}")
        for row in rows:
            try:
                tic = int(row[tic_col].replace("TIC", ""))
            except ValueError:
                continue
            try:
                period = float(row[p_col])
            except ValueError:
                period = 0.0
            if period > 0:
                col, off = EPOCH_COLS[name]
                try:
                    epoch = float(row.get(col) or "") - off
                except ValueError:
                    epoch = None
                known.setdefault(tic, []).append((name, period, epoch))
                try:
                    ra, dec = sky(row.get("RA") or row.get("ra") or ""), sky(row.get("Dec") or row.get("dec") or "")
                    places.append((ra * 15 if ":" in (row.get("RA") or "") else ra, dec, tic, name, period, epoch))
                except ValueError:
                    pass
            elif name != "confirmed":  # blank or ".0": a single-transit TOI/CTOI (TOI-125.04 was listed as ".0")
                singles.add(tic)
    try:
        with urllib.request.urlopen(KOI_URL, timeout=300) as r:
            for row in csv.DictReader(io.TextIOWrapper(r, "utf-8")):
                try:  # BKJD = BJD - 2454833
                    places.append((float(row["ra"]), float(row["dec"]), 0, f"KOI {row['kepoi_name']} ({row['koi_disposition'].lower()})",
                                   float(row["koi_period"]), float(row["koi_time0bk"]) + 2454833 - 2457000))
                except ValueError:
                    pass
    except Exception as e:
        raise Fault(f"KOI catalog: {e}")
    return known, singles, places


TWIN_ARCSEC = 5  # a TOI this close is the same star under another TIC id, or a companion TESS can't separate (TOI-1992/3351: 3.2")


def known_nearby(tic, ra, dec, period, t0=None, dur=None):
    """A known signal at this period filed under a different TIC id (or a KOI) within TWIN_ARCSEC (371790428 = TOI-2072 on
    TIC 900715901; 158561812 = KOI-531)."""
    cosd = np.cos(np.radians(dec))
    hits = [(abs(np.log(p / period)), f"{source} on TIC {t} ({sep:.1f}\" away)" if t else f"{source} ({sep:.1f}\" away)", p)
            for r, d, t, source, p, e in catalogs()[2]
            if t != tic and abs(d - dec) * 3600 < TWIN_ARCSEC
            and (sep := np.hypot((r - ra) * cosd, d - dec) * 3600) < TWIN_ARCSEC and same_known(p, e, period, t0, dur)]
    return min(hits) if hits else None


# period ratios at which a known signal can be this one seen with gaps: n:1 and 1:n up to 12 (TOI-6981.01 listed at 7x) and
# n:2, n:3 (TOI-6045.01 at 3:2). Real neighbouring planets sit at such ratios too, so these also need the transits to line up.
ALIASES = sorted({n / m for n in range(1, 13) for m in (1, 2, 3)} | {1 / n for n in range(1, 13)})


def same_known(known_p, known_t0, period, t0=None, dur=None):
    """Is this the known signal? Same period or simple harmonic (known_match), or a small-integer period ratio whose
    transits coincide: the known epoch falls on one of ours, or ours on one of the known."""
    if known_match(known_p, period):
        return True
    if known_t0 is None or t0 is None:
        return False
    ratio = known_p / period
    fits = [r for r in ALIASES if abs(ratio / r - 1) < PERIOD_TOL]
    if not fits:
        return False
    def lands(t, p, ref):  # does time t fall on a transit of ephemeris (p, ref)? allow the period error to grow with cycles
        cycles = (t - ref) / p
        return abs(cycles - round(cycles)) * p < (dur or 0.1) + abs(cycles) * p * 2e-4
    return lands(known_t0, period, t0) or lands(t0, known_p, known_t0)


def known_periods():
    return catalogs()[0]


def accepted(skip=None):
    """Already-accepted candidates in this repo."""
    files = sorted((ROOT / "candidates").glob("*.json"))
    return [(f, json.loads(f.read_text())) for f in files if skip is None or f.resolve() != pathlib.Path(skip).resolve()]


LOGG_SUN = 4.438
WD_RSTAR = 0.1  # R_sun; no main-sequence star is this small (the smallest M dwarfs are ~0.1)
WD_MASS = 0.6  # M_sun, typical white dwarf, when Gentile Fusillo+ 2021 has no entry


def white_dwarf_mass(source):
    """M_sun from Gentile Fusillo+ 2021's Gaia white dwarf catalogue (pure-H fit), else WD_MASS."""
    rows = vizier(_source="J/MNRAS/508/3877/maincat", GaiaEDR3=source, _out="GaiaEDR3,MassH") if source else []
    return next((float(r["MassH"]) for r in rows if r.get("MassH")), WD_MASS)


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
    hits = [(abs(np.log(p / period)), source, p) for source, p, e in known_periods().get(tic, []) if same_known(p, e, period, t0, dur)]
    if hits:
        _, source, p = min(hits)
        return "REJECTED", [f"- known signal: {source} period {p} d"], {"failed": ["known"], "known": {"source": source, "period_days": p}}
    progress("checking catalogs")
    rs, tmag, pm, pos, source, ms, logg, dist = star(tic)
    where = {"ra": round(pos[0], 6), "dec": round(pos[1], 6)} if pos else {}  # for the site's sky image
    where |= {"distance_pc": round(dist, 1)} if dist else {}
    twin = pos and known_nearby(tic, *pos, period, t0, dur)
    if twin:
        return "REJECTED", [f"- known signal: {twin[1]}, period {twin[2]} d"], {"failed": ["known"], "known": {"source": twin[1], "period_days": twin[2]}} | where
    eb = pos and known_eb(tic, *pos, period, source)
    if eb:
        return "REJECTED", [f"- known eclipsing binary: {eb[0]}, period {eb[1]} d"], {"failed": ["known"], "known": {"source": eb[0], "period_days": eb[1], "eb": eb[2] == "eb", "kind": eb[2]}} | where
    progress("downloading light curve")
    data = load(tic, period, t0, dur)
    if data is None:
        return "REJECTED", [f"- no {'/'.join(AUTHORS)} light curve on MAST for TIC {tic}"], {"failed": ["no data"]}
    progress("measuring")
    author, sectors, time, flux, slow, sector, p_ref, t0_ref = data
    refined = {"refined_period_days": round(p_ref, 7), "refined_t0_btjd": round(t0_ref, 5)} if (p_ref, t0_ref) != (period, t0) else {}
    period, t0 = p_ref, t0_ref  # every measurement below, and the pixels, use the refined ephemeris
    m = measure(time, flux, period, t0, dur) | modulation(time, slow, period, t0, dur) | wave(time, slow, period, t0, dur, sector) | \
        sector_depths(time, flux, sector, period, t0, dur) | clean_events(time, period, t0, dur) | {"author": author, "sectors": sectors} | where | refined
    m["fold"] = fold(time, flux, period, t0, dur)
    m["orbit"] = orbit(time, flux, period, t0)
    g = gaia(source) if source else {}
    if not rs:  # 120258315 (V0542 Lyr): no TIC radius, Gaia's 4.06 R_sun makes the companion 5.7 R_Jup
        rs = g.get("rstar")
    # recorded, not judged: unresolved companions (186712671: RUWE 3.4, 86% multi-peak) don't say which star is eclipsed
    m |= {k: g[k] for k in ("ruwe", "ipd_multi_peak") if g.get(k) is not None}
    if rs and m["depth_ppm"] > 0:
        m |= {"rstar": round(rs, 2), "rp_rearth": round(np.sqrt(m["depth_ppm"] * 1e-6) * rs * 109.1, 1)}
        ms = ms or g.get("mstar") or (logg and 10 ** (logg - LOGG_SUN) * rs**2)
        if rs < WD_RSTAR:  # 66419115: no TIC mass, so the orbit checks were skipped for a white dwarf (Gaia radius 0.016 R_sun)
            m["white_dwarf"] = True
            ms = ms or white_dwarf_mass(source)
        if ms:  # Kepler's third law; the longest transit is a central one on a circular orbit
            a = (ms * (period / 365.25) ** 2) ** (1 / 3) * 215.03 / rs
            t_max = period / np.pi * np.arcsin(min(1.0, (1 + np.sqrt(m["depth_ppm"] * 1e-6)) / a))
            m |= {"mstar": round(ms, 2), "a_rstar": round(a, 2), "duration_factor": round(dur / t_max, 2)}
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
