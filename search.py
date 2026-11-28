#!/usr/bin/env python3
"""Reference search: BLS on one star's TESS light curve, then vet.py's judgement on each signal found.

    python search.py TIC [--signals 3] [--write]

A starting point for agents, not the judge. Finds the strongest box-shaped dip, refines its ephemeris
across all sectors, masks it, and repeats. --write saves ACCEPTED signals to candidates/<tic>-<n>.json.
"""
import argparse
import json
import sys

import numpy as np
from astropy.timeseries import BoxLeastSquares

import vet

DURATIONS = np.array([1, 1.5, 2, 3, 4, 6]) / 24
MAX_GAP = 30  # days; the coarse search runs on the longest stretch of near-contiguous sectors


def segment(t):
    """Mask of the longest run of data with no gap over MAX_GAP: a multi-year baseline needs a far finer period grid."""
    breaks = np.concatenate([[0], np.flatnonzero(np.diff(t) > MAX_GAP) + 1, [t.size]])
    i = np.argmax([t[b - 1] - t[a] for a, b in zip(breaks[:-1], breaks[1:])])
    m = np.zeros(t.size, bool)
    m[breaks[i] : breaks[i + 1]] = True
    return m


def find(t, f):
    """Strongest BLS peak: coarse search on the longest segment, then refined on all data."""
    seg = segment(t)
    span = np.ptp(t[seg])
    bls = BoxLeastSquares(t[seg], f[seg])
    periods = bls.autoperiod(DURATIONS, minimum_period=0.5, maximum_period=span / 2, frequency_factor=2)
    r = bls.power(periods, DURATIONS, objective="snr")
    k = np.argmax(r.power)
    p, d = r.period[k], r.duration[k]
    # the segment pins the period to about d/span; scan that window using every sector
    fine = np.linspace(p - p * d / span, p + p * d / span, 3000)
    r = BoxLeastSquares(t, f).power(fine, d, objective="snr")
    k = np.argmax(r.power)
    return float(r.period[k]), float(r.transit_time[k]), float(r.duration[k])


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("tic", type=int)
    ap.add_argument("--signals", type=int, default=3, help="how many signals to peel off")
    ap.add_argument("--write", action="store_true", help="save ACCEPTED signals to candidates/")
    a = ap.parse_args()
    try:
        data = vet.fetch(a.tic)
    except vet.Fault as e:
        print(e)
        return 2
    if data is None:
        print(f"no {'/'.join(vet.AUTHORS)} light curve for TIC {a.tic}")
        return 1
    author, sectors, lc = data
    flat = lc.flatten(window_length=vet.window(lc, DURATIONS.max())).remove_nans().bin(time_bin_size=10 / 1440).remove_nans()
    t, f = flat.time.value, np.asarray(flat.flux.value, float)
    print(f"TIC {a.tic}: {author}, sectors {sectors}, {t.size} 10-min bins over {np.ptp(t):.0f} d")
    accepted = 0
    for n in range(1, a.signals + 1):
        if t.size < 100:
            break
        p, t0, d = find(t, f)
        sub = {"tic": a.tic, "period_days": round(p, 6), "t0_btjd": round(t0, 5), "duration_hours": round(d * 24, 2), "model": "search.py"}
        verdict, lines, _ = vet.vet(sub)
        print(f"\n#{n} P={p:.5f} d  t0={t0:.4f}  dur={d * 24:.1f} h  ->  {verdict}")
        print("\n".join(lines))
        if verdict == "ACCEPTED":
            accepted += 1
            if a.write:
                path = vet.ROOT / "candidates" / f"{a.tic}-{n}.json"
                path.write_text(json.dumps(sub | {"notes": "BLS (search.py), refined across all sectors."}, indent=2) + "\n")
                print(f"wrote {path.relative_to(vet.ROOT)}")
        keep = ~BoxLeastSquares(t, f).transit_mask(t, p, 2 * d, t0)
        t, f = t[keep], f[keep]
    return 0 if accepted else 1


if __name__ == "__main__":
    sys.exit(main())
