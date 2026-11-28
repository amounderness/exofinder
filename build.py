#!/usr/bin/env python3
"""Write the frontend's data into web/public/ (data.json + join.txt). Then: cd web && npm run build  ->  site/"""
import json
import os
import shutil
from collections import Counter

import vet

POINTS = 10  # per accepted candidate
PROMOTED = 50  # bonus once it shows up as a TOI or confirmed planet (it was unknown when accepted)
REPO = os.environ.get("GITHUB_REPOSITORY", "colindm/exofinder")


def status(c, known):
    hits = [s for s, p in known.get(c["tic"], []) if s != "CTOI" and vet.same_signal(p, c["period_days"])]
    return "confirmed" if "confirmed" in hits else "TOI" if hits else "candidate"


def main():
    try:
        known = vet.known_periods()
    except vet.Fault:
        known = {}  # bonuses show up on the next build
    cands = []
    for f, c in vet.accepted():
        c |= {"id": f.stem, "status": status(c, known), "checks": [{"name": n, "ok": ok, "detail": d} for n, ok, d in vet.checks(c["vet"])]}
        cands.append(c)
    cands.sort(key=lambda c: c["accepted"], reverse=True)
    points, count, promoted = Counter(), Counter(), Counter()
    for c in cands:
        up = c["status"] != "candidate"
        points[c["handle"]] += POINTS + PROMOTED * up
        count[c["handle"]] += 1
        promoted[c["handle"]] += up
    data = {
        "repo": REPO,
        "rules": {"points": POINTS, "promoted": PROMOTED, "min_snr": vet.MIN_SNR, "min_transits": vet.MIN_TRANSITS},
        "leaderboard": [{"handle": h, "points": p, "accepted": count[h], "promoted": promoted[h]} for h, p in points.most_common()],
        "candidates": cands,
    }
    public = vet.ROOT / "web" / "public"
    (public / "data.json").write_text(json.dumps(data, separators=(",", ":")))
    shutil.copy(vet.ROOT / "join.txt", public)
    print(f"web/public/data.json: {len(cands)} candidates, {len(points)} contributors")


if __name__ == "__main__":
    main()
