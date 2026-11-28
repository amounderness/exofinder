"""Pixel-level blend test: which star on the sky is actually dimming?

During a transit the flux-weighted centroid of the aperture moves. Kepler's centroid-motion test
(Bryson et al. 2013) turns that shift into the sky position of the dimming source:
    source = c_out - dc * (1 - d) / d          (dc = c_in - c_out, d = fractional depth in the same aperture)
On the target, the transit is real; on a neighbour, it is a blend. Measured per sector, combined on the sky.
"""
import astropy.units as u
import numpy as np
from astropy.coordinates import SkyCoord

MAX_SECTORS = 4  # target pixel files are ~30-50 MB a sector; a few sectors pin the source down
PIXEL_ARCSEC = 21.0
SYSTEMATIC_ARCSEC = 2.0  # per-sector floor (WCS, pixel response): real planets otherwise show "30 sigma" offsets of 1-8"
# floor on the centroid shift itself: it gets divided by the depth, so for shallow transits tiny systematics become
# arcseconds (HD 106315 b, 312 ppm, came out 23.6" at 5 sigma without it)
SHIFT_FLOOR_PX = 1e-4
MAX_OFFSET_ARCSEC = 10.5  # half a pixel; calibration planets sat at 0.5-7.9", the resolved blend TOI-854 at 20.9"
MAX_OFFSET_SIGMA = 3.0
SATURATED_TMAG = 7.5  # brighter stars bleed charge along columns, so centroids say nothing (TOI-480 b: Tmag 6.8, 22")


def dip(time, y, period, t0, dur):
    """(out-of-transit mean - in-transit mean, its error) for a detrended series, noise binned on the transit timescale."""
    phase = ((time - t0) / period + 0.5) % 1 - 0.5
    half = dur / period / 2
    intr, out = np.abs(phase) < half, np.abs(phase) > 1.5 * half
    if intr.sum() < 3 or out.sum() < 10:
        return 0.0, np.inf
    per_dur = max(dur / np.median(np.diff(time)), 1)
    bins = np.floor((time[out] - time[0]) / dur).astype(int)
    counts = np.bincount(bins)
    full = counts > per_dur / 2
    if full.sum() < 5:
        return 0.0, np.inf
    means = np.bincount(bins, y[out])[full] / counts[full]
    sigma = 1.4826 * np.median(np.abs(means - np.median(means)))
    return float(np.median(y[out]) - y[intr].mean()), float(sigma / np.sqrt(intr.sum() / per_dur))


def detrend(lk, time, y, period, t0, dur, window, ratio=False):
    """Divide out slow trends (masking transits); for centroids return the residual in pixels instead of a ratio."""
    lc = lk.LightCurve(time=time, flux=y)
    flat = lc.flatten(window_length=window, mask=lc.create_transit_mask(period, t0, 1.5 * dur)).flux.value
    return flat if ratio else (flat - 1) * np.nanmedian(y)


def sector_offset(lk, tpf, period, t0, dur, pm):
    """Source position relative to the target for one sector: (east, north, sigma) in arcsec, or None."""
    flux = np.asarray(tpf.flux.value, float)
    aper = tpf.pipeline_mask if tpf.pipeline_mask is not None and tpf.pipeline_mask.any() else None
    if aper is None:  # TESScut cutout: no pipeline aperture, not background-subtracted
        flux = flux - np.nanmedian(flux.reshape(len(flux), -1), axis=1)[:, None, None]
        aper = tpf.create_threshold_mask(threshold=3, reference_pixel="center")
    if aper.sum() < 2:  # a one-pixel aperture has no centroid to move
        return None
    yy, xx = np.mgrid[: flux.shape[1], : flux.shape[2]]
    f = np.where(aper, flux, 0)
    tot = f.sum(axis=(1, 2))
    cx, cy = (f * xx).sum(axis=(1, 2)) / tot, (f * yy).sum(axis=(1, 2)) / tot
    t = tpf.time.value
    ok = np.isfinite(t) & np.isfinite(tot) & np.isfinite(cx) & np.isfinite(cy) & (tot > 0)
    t, tot, cx, cy = t[ok], tot[ok], cx[ok], cy[ok]
    if t.size < 100:
        return None
    window = int(max(3 * dur, 0.5) / np.median(np.diff(t))) | 1
    d, ed = dip(t, detrend(lk, t, tot, period, t0, dur, window, ratio=True), period, t0, dur)
    if not d > 3 * ed:  # transit not detected in this aperture and sector
        return None
    intr = np.abs(((t - t0) / period + 0.5) % 1 - 0.5) < dur / period / 2
    src = []
    for c in (cx, cy):
        dc, edc = dip(t, detrend(lk, t, c, period, t0, dur, window), period, t0, dur)  # = c_out - c_in
        pos = np.median(c[~intr]) + dc * (1 - d) / d
        src.append((pos, np.hypot(np.hypot(edc, SHIFT_FLOOR_PX) * (1 - d) / d, dc * ed / d**2)))
    # header positions are J2000; a nearby star can move several arcsec by the time TESS looks (TOI-270: 6")
    years = (np.median(t) + 2457000 - 2451545.0) / 365.25
    target = SkyCoord(tpf.ra, tpf.dec, unit="deg").spherical_offsets_by(pm[0] * years * u.mas, pm[1] * years * u.mas)
    east, north = target.spherical_offsets_to(tpf.wcs.pixel_to_world(src[0][0], src[1][0]))
    return east.arcsec, north.arcsec, np.hypot(max(src[0][1], src[1][1]) * PIXEL_ARCSEC, SYSTEMATIC_ARCSEC)


def offset(tic, period, t0, dur, author, pm=(0.0, 0.0)):
    """pm = TIC proper motion (pmRA, pmDEC) in mas/yr. Combined source offset from the target: {"offset_arcsec", "offset_sigma", "sectors"}, or None if unmeasurable."""
    import lightkurve as lk

    if author == "SPOC":
        sr = lk.search_targetpixelfile(f"TIC {tic}", mission="TESS", author="SPOC", exptime=120)
        tpfs = sr[-MAX_SECTORS:].download_all(quality_bitmask="default") if len(sr) else []
    else:
        sr = lk.search_tesscut(f"TIC {tic}")
        tpfs = sr[-MAX_SECTORS:].download_all(cutout_size=11) if len(sr) else []
    rows = []
    for tpf in tpfs or []:
        r = sector_offset(lk, tpf, period, t0, dur, pm)
        if r and np.isfinite(r).all() and r[2] > 0:
            rows.append(r)
    if not rows:
        return None
    e, n, s = np.array(rows).T
    w = 1 / s**2
    me, mn, sig = (w * e).sum() / w.sum(), (w * n).sum() / w.sum(), 1 / np.sqrt(w.sum())
    return {"offset_arcsec": round(float(np.hypot(me, mn)), 1), "offset_sigma": round(float(np.hypot(me, mn) / sig), 1), "sectors": len(rows)}
