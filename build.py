#!/usr/bin/env python3
"""Write the frontend's data into web/public/ (data.json + join.txt). Then: cd web && npm run build  ->  site/"""
import json
import os
import shutil
from collections import Counter

import vet

REPO = os.environ.get("GITHUB_REPOSITORY", "colindm/exofinder")


def status(c, known):
    hits = [s for s, p in known.get(c["tic"], []) if s != "CTOI" and vet.same_signal(p, c["period_days"])]
    return "confirmed" if "confirmed" in hits else "TOI" if hits else "candidate"


def reason(failed):
    """One label for why a signal is not a new planet; a weak signal makes the binary/blend checks meaningless, so it wins."""
    if "known" in failed:
        return "Already known"
    if {"signal", "transits"} & set(failed):
        return "No significant transit"
    if "centroid" in failed:
        return "Blend (neighbouring star)"
    return "Eclipsing binary"


def load(folder):
    out = []
    for f in sorted((vet.ROOT / folder).glob("*.json")):
        c = json.loads(f.read_text())
        c["id"] = f"{folder}/{f.stem}"
        if "fold" in c["vet"]:  # known signals stop before measuring, so they have no checks to show
            c["checks"] = [{"name": n, "ok": ok, "detail": d} for n, ok, d in vet.checks(c["vet"])]
        out.append(c)
    return out


def main():
    try:
        known = vet.known_periods()
    except vet.Fault:
        known = {}  # statuses refresh on the next build
    cands = sorted(load("candidates"), key=lambda c: c["accepted"], reverse=True)
    for c in cands:
        c["status"] = status(c, known)
    checked = sorted(load("checked"), key=lambda c: c["checked"], reverse=True)
    for c in checked:
        c["status"] = "ruled out"
        c["reason"] = reason(c["vet"].get("failed", []))
    n_checked, n_accepted = Counter(c["handle"] for c in checked + cands), Counter(c["handle"] for c in cands)
    contributors = sorted(n_checked, key=lambda h: (-n_accepted[h], -n_checked[h], h))
    data = {
        "repo": REPO,
        "contributors": [{"handle": h, "checked": n_checked[h], "accepted": n_accepted[h]} for h in contributors],
        "candidates": cands,
        "checked": checked,
    }
    public = vet.ROOT / "web" / "public"
    (public / "data.json").write_text(json.dumps(data, separators=(",", ":")))
    shutil.copy(vet.ROOT / "join.txt", public)
    print(f"web/public/data.json: {len(cands)} candidates, {len(checked)} ruled out, {len(contributors)} contributors")


if __name__ == "__main__":
    main()
