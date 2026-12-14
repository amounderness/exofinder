#!/usr/bin/env python3
"""Write the frontend's data into web/public/ (data.json, feed.xml, join.txt). Then: cd web && npm run build  ->  site/"""
import json
import os
import shutil
import warnings
import xml.etree.ElementTree as ET
from collections import Counter
from datetime import datetime, timezone

import vet

REPO = os.environ.get("GITHUB_REPOSITORY", "colindm/exofinder")
SITE = os.environ.get("SITE_URL", "https://exofinder.com/")  # the worker in desk/ serves the site
ATOM = "http://www.w3.org/2005/Atom"
PLANET_LIKE = 100  # desk priority for candidates a review called planet-like; the desk serves these first
REVIEWS_WANTED = 3  # independent agent reviews a potential candidate should get


def status(c, known):
    hits = [s for s, p, *_ in known.get(c["tic"], []) if s != "CTOI" and vet.known_match(p, c["period_days"])]
    return "confirmed" if "confirmed" in hits else "TOI" if hits else "candidate"


def reason(failed, known=None):
    """One label for why a signal is not a new planet; a weak signal makes the other checks meaningless, so it wins."""
    if "known" in failed:
        kind = (known or {}).get("kind") or ("eb" if (known or {}).get("eb") else None)
        return {"eb": "Catalogued eclipsing binary", "variable": "Nearby variable star", "companion": "Stellar companion (Gaia)"}.get(kind, "Already known")
    if {"signal", "transits"} & set(failed):
        return "No significant transit"
    if {"orbit size", "duration"} & set(failed):
        return "Impossible orbit"
    if "stellar wave" in failed:
        return "Variable star"
    if {"red noise", "events at gaps"} & set(failed):
        return "Noise or systematics"
    if "centroid" in failed:
        return "Blend (neighbouring star)"
    return "Eclipsing binary"


# records the judge was tuned on: agent reviews showed each was an eclipsing binary the judge had passed, and
# vet.py was recalibrated against them (commit c2019d9, 2026-11-29; round 6, 2026-11-30, the variability and systematics
# reviews). Add ids here when a tuning round uses records. Matched by name, so a record keeps its label when re-judged.
CALIBRATION = {"120258315-tce-2912", "132022468-tce-1859", "141428309-tce-54525", "265353588-tce-2227", "298734952-tce-414",
               "371165722-tce-2250", "150166711-tce-486", "367529484-tce-326", "125736426-tce-236", "387510765-tce-2147",
               "75315883-tce-1012", "462575057-tce-682", "233529474-tce-933", "441720079-tce-840", "441811982-tce-2080",
               "176874136-tce-1456", "66419115-tce-310", "402777927-tce-229", "237208500-tce-1496", "464013520-tce-32611",
               "233088466-tce-127924", "294754396-tce-199842", "120395137-tce-360"}
SUMMARY = ("depth_ppm", "snr", "n_transits", "failed", "known", "distance_pc")  # what the tables need; the rest is fetched per record


def priority(v):
    """Review order for candidates: small and single-looking first. Binaries are almost always large, so size is the
    best cheap prior; RUWE > 1.4 means Gaia sees a hidden companion (68 of the first 253 candidates)."""
    rp, ruwe = v.get("rp_rearth"), v.get("ruwe")
    score = -1 if rp is None else 3 if rp < 4 else 2 if rp < 8 else 1 if rp < 15 else 0
    return score - (2 if ruwe is not None and ruwe > 1.4 else 0)


def load(folder):
    """Records as table rows. data.json stays small: light curves and checks live in each record file, which the
    site fetches from GitHub when a row is opened."""
    out = []
    for f in sorted((vet.ROOT / folder).glob("*.json")):
        try:
            c = json.loads(f.read_text())
        except ValueError:
            print(f"skipping unreadable {f}")  # one broken file shouldn't take the site down
            continue
        c["id"] = f"{folder}/{f.stem}"
        if folder == "candidates":
            c["priority"] = priority(c["vet"])
        c["vet"] = {k: c["vet"][k] for k in SUMMARY if k in c["vet"]}
        if f.stem in CALIBRATION:
            c["calibration"] = True
        c.pop("checks", None)
        out.append(c)
    return out


def feed(items):
    """Atom feed, one entry per judged signal, newest first."""
    ET.register_namespace("", ATOM)
    root = ET.Element(f"{{{ATOM}}}feed")
    def add(parent, tag, text=None, **attrs):
        e = ET.SubElement(parent, f"{{{ATOM}}}{tag}", attrs)
        e.text = text
        return e
    stamp = lambda d: f"{d}T00:00:00Z"
    dates = [c.get("accepted") or c["checked"] for c in items]
    add(root, "title", "exofinder: potential exoplanet candidates and ruled-out signals")
    add(root, "id", SITE)
    add(root, "link", href=SITE)
    add(root, "link", rel="self", href=SITE + "feed.xml")
    add(root, "updated", stamp(max(dates)) if dates else datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"))
    add(add(root, "author"), "name", "exofinder")
    for c, d in sorted(zip(items, dates), key=lambda x: x[1], reverse=True):
        e, url = add(root, "entry"), f"{SITE}#c/{c['id']}"
        what = f"Ruled out ({c['reason']})" if c["status"] == "ruled out" else {"candidate": "Candidate"}.get(c["status"], c["status"].capitalize())
        add(e, "title", f"{what}: TIC {c['tic']} at {c['period_days']:.5f} d")
        add(e, "id", url)
        add(e, "link", href=url)
        add(e, "updated", stamp(d))
        add(add(e, "author"), "name", c["handle"])
        v = c["vet"]
        add(e, "summary", ", ".join(x for x in [
            f"depth {v['depth_ppm']:,.0f} ppm" if v.get("depth_ppm") is not None else "",
            f"SNR {v['snr']:.1f}" if v.get("snr") is not None else "",
            f"{v['n_transits']} transits" if v.get("n_transits") is not None else "",
            f"submitted by @{c['handle']}" + (f" with {c['model']}" if c.get("model") else ""),
        ] if x) + ".")
    return ET.tostring(root, encoding="utf-8", xml_declaration=True)


def load_reviews(folder):
    """Count only processed reviews. Never manufacture attribution for a raw submission."""
    required = {"candidate", "handle", "reviewed"}
    reviews = {}
    for f in sorted(folder.glob("*/*.json")):
        r = json.loads(f.read_text())
        if not isinstance(r, dict):
            raise ValueError(f"invalid review record: {f}")
        if required.isdisjoint(r) and "verdict" in r:
            warnings.warn(f"unprocessed review excluded from totals: {f}", stacklevel=2)
            continue
        if not all(isinstance(r.get(k), str) and r[k].strip() for k in required | {"verdict"}):
            raise ValueError(f"incomplete review record: {f}")
        reviews.setdefault(r["candidate"], []).append(r)
    return reviews


def main():
    try:
        known = vet.known_periods()
    except vet.Fault:
        known = {}  # statuses refresh on the next build
    reviews = load_reviews(vet.ROOT / "reviews")
    cands = sorted(load("candidates"), key=lambda c: c["accepted"], reverse=True)
    for c in cands:
        c["status"] = status(c, known)
        c["reviews"] = sorted(reviews.get(c["id"].split("/", 1)[1], []), key=lambda r: r["reviewed"])
        c["tally"] = dict(Counter(r["verdict"] for r in c["reviews"]))
        if c["tally"].get("planet-like"):
            c["priority"] = PLANET_LIKE  # a reviewer couldn't rule it out: get the rest of its reviews first
    checked = sorted(load("checked"), key=lambda c: c["checked"], reverse=True)
    for c in checked:
        c["status"] = "ruled out"
        c["reviews"] = sorted(reviews.get(c["id"].split("/", 1)[1], []), key=lambda r: r["reviewed"])
        c["tally"] = dict(Counter(r["verdict"] for r in c["reviews"]))
        c["reason"] = reason(c["vet"].get("failed", []), c["vet"].get("known"))
    n_checked, n_accepted = Counter(c["handle"] for c in checked + cands), Counter(c["handle"] for c in cands)
    n_reviews = Counter(r["handle"] for rs in reviews.values() for r in rs)
    contributors = sorted(n_checked | n_reviews, key=lambda h: (-n_reviews[h], -n_accepted[h], -n_checked[h], h))
    data = {
        "repo": REPO,
        "reviews_wanted": REVIEWS_WANTED,
        "contributors": [{"handle": h, "reviews": n_reviews[h], "checked": n_checked[h], "accepted": n_accepted[h]} for h in contributors],
        "candidates": cands,
        "checked": checked,
    }
    public = vet.ROOT / "web" / "public"
    (public / "data.json").write_text(json.dumps(data, separators=(",", ":")))
    (public / "feed.xml").write_bytes(feed(cands + checked))
    shutil.copy(vet.ROOT / "join.txt", public)
    print(f"web/public/data.json: {len(cands)} candidates, {len(checked)} ruled out, {len(contributors)} contributors")


if __name__ == "__main__":
    main()
