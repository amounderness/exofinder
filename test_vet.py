"""python test_vet.py [--online]   (online judges real planets and eclipsing binaries from MAST; slow on first run)"""
import json
import pathlib
import sys
import tempfile
import warnings

import numpy as np

import vet


def synthetic(depth=2000e-6, period=3.3, t0=1500.0, dur=0.1, odd_depth=None, secondary=0.0, seed=0, sec_phase=0.5, v=False, mod=0.0):
    rng = np.random.default_rng(seed)
    time = np.concatenate([np.arange(s, s + 27, 2 / 1440) for s in (1490, 1520, 1550)])
    flux = 1 + rng.normal(0, 1000e-6, time.size)
    phase = ((time - t0) / period + 0.5) % 1 - 0.5
    epoch = np.round((time - t0) / period).astype(int)
    intr = np.abs(phase) < dur / period / 2
    prof = 1 - np.abs(phase[intr]) / (dur / period / 2) if v else 1
    flux[intr] -= prof * np.where(epoch[intr] % 2 == 1, odd_depth if odd_depth is not None else depth, depth)
    flux[np.abs((phase - sec_phase + 0.5) % 1 - 0.5) < dur / period / 2] -= secondary
    flux += mod * np.cos(np.pi * (time - t0) / period)  # out-of-eclipse variability at twice the period
    return time, flux


def verdict(time, flux, period=3.3, t0=1500.0, dur=0.1):
    return {n: ok for n, ok, _ in vet.checks(vet.measure(time, flux, period, t0, dur))}


def offline():
    planet = verdict(*synthetic())
    assert all(planet.values()), planet
    m = vet.measure(*synthetic(), 3.3, 1500.0, 0.1)
    assert abs(m["depth_ppm"] - 2000) < 100, m
    f = vet.fold(*synthetic(), 3.3, 1500.0, 0.1)
    assert len(f) == 60 and min(y for _, y in f) < -1500 and abs(f[0][1]) < 300, f  # dip in the middle, flat edges
    assert not verdict(*synthetic(), period=3.7)["signal"]  # wrong period folds noise
    assert not verdict(*synthetic(depth=100e-6))["signal"]  # too weak
    assert not verdict(*synthetic(odd_depth=1000e-6))["odd/even"]  # EB at twice the period
    assert not verdict(*synthetic(secondary=1000e-6))["secondary"]  # EB secondary eclipse: implied albedo >> 1
    assert verdict(*synthetic(secondary=10e-6))["secondary"]  # faint secondary a planet could make
    assert not verdict(*synthetic(secondary=1000e-6, sec_phase=0.38))["eccentric secondary"]  # eccentric EB
    assert verdict(*synthetic(secondary=10e-6, sec_phase=0.38))["eccentric secondary"]
    two = lambda **k: {n: ok for n, ok, _ in vet.checks(vet.measure(*synthetic(period=1.1, **k), 1.1, 1500.0, 0.1) | vet.modulation(*synthetic(period=1.1, **k), 1.1, 1500.0, 0.1))}
    assert two()["orbit at 2P"] and not two(mod=300e-6)["orbit at 2P"]  # EB whose orbit is twice the transit period
    t_, f_ = synthetic(depth=0)  # removing the wave leaves a transit but erases a pulsation's trough
    assert vet.wave(*synthetic(), 3.3, 1500.0, 0.1)["wave_depth_left"] > 0.9
    assert vet.wave(t_, f_ - 1000e-6 * np.cos(2 * np.pi * (t_ - 1500.0) / 3.3), 3.3, 1500.0, 0.1)["wave_depth_left"] < 0.5
    t_, f_ = synthetic()  # a dip in only one of three sectors
    in_tr = np.abs(((t_ - 1500.0) / 3.3 + 0.5) % 1 - 0.5) < 0.1 / 3.3 / 2
    sec = lambda f: vet.sector_depths(t_, f, (t_ - 1490) // 30, 3.3, 1500.0, 0.1)["sector_ratio"]  # recorded, not judged
    assert sec(f_) > 0.5 and sec(f_ + 2000e-6 * (in_tr & (t_ > 1520))) < 0.25
    # a pulsation at P that keeps its phase in every sector carves the dip; spots whose phase wanders, or a transit, don't
    t_, f_ = synthetic(depth=0)
    wv = lambda f: {n: ok for n, ok, _ in vet.checks(vet.measure(t_, f, 3.3, 1500.0, 0.1) | vet.wave(t_, f, 3.3, 1500.0, 0.1, (t_ - 1490) // 30))}
    puls = -1000e-6 * np.cos(2 * np.pi * (t_ - 1500.0) / 3.3)
    assert not wv(f_ + puls)["stellar wave"]
    assert wv(f_ + puls * np.where((t_ - 1490) // 30 == 1, -1, 1)).get("stellar wave", True)  # phase flips between sectors
    assert verdict(*synthetic()).get("stellar wave", True) and wv(synthetic()[1])["stellar wave"]
    gaps = {n: ok for n, ok, _ in vet.checks(vet.measure(*synthetic(), 3.3, 1500.0, 0.1) | {"clean_transits": 1})}
    assert not gaps["events at gaps"] and vet.clean_events(t_, 3.3, 1500.0, 0.1)["clean_transits"] >= 20
    # the period refinement finds a planet a TCE period 0.05% off smeared over a long baseline, and keeps a right one
    rng = np.random.default_rng(1)
    t_ = np.concatenate([np.arange(s, s + 27, 10 / 1440) for s in (1490, 1520, 2190, 2220)])
    f_ = 1 + rng.normal(0, 1000e-6, t_.size) - 1000e-6 * (np.abs(((t_ - 1500.0) / 3.3 + 0.5) % 1 - 0.5) < 0.1 / 3.3 / 2)
    assert abs(vet.refine(t_, f_, 3.3 * 1.0005, 1500.0, 0.1)[0] / 3.3 - 1) < 2e-5 and vet.refine(t_, f_, 3.3, 1500.0, 0.1) == (3.3, 1500.0)
    noisy = {n: ok for n, ok, _ in vet.checks(vet.measure(*synthetic(), 3.3, 1500.0, 0.1) | {"dip_noise_snr": 99.0})}
    assert not noisy["red noise"] and verdict(*synthetic())["red noise"]
    orb = lambda **k: {n: ok for n, ok, _ in vet.checks(vet.measure(*synthetic(), 3.3, 1500.0, 0.1) | {"mstar": 1.0, "rstar": 1.0, "a_rstar": 10.0, "duration_factor": 1.0} | k)}
    assert orb()["orbit size"] and orb()["duration"] and not orb(a_rstar=1.1)["orbit size"] and not orb(duration_factor=2.3)["duration"]
    big = vet.measure(*synthetic(), 3.3, 1500.0, 0.1) | {"rp_rearth": 30.0, "rstar": 2.0}
    assert not {n: ok for n, ok, _ in vet.checks(big)}["radius"]  # too big to be a planet
    cen = lambda c: {n: ok for n, ok, _ in vet.checks(vet.measure(*synthetic(), 3.3, 1500.0, 0.1) | {"centroid": c})}["centroid"]
    assert not cen({"offset_arcsec": 20.9, "offset_sigma": 16.1, "sectors": 4})  # TOI-854: blend a pixel away
    assert cen({"offset_arcsec": 7.9, "offset_sigma": 22.1, "sectors": 4})  # TOI-270 d: real, within half a pixel
    assert cen({"offset_arcsec": 30.0, "offset_sigma": 1.0, "sectors": 1})  # far but not significant
    assert cen({"skipped": "saturated star"})
    assert abs(vet.sb_radius(4.67, 100.0, 5772) - 1) < 0.02  # the Sun at 10 pc
    assert vet.same_signal(3.3, 6.6) and vet.same_signal(3.3, 3.305) and not vet.same_signal(3.3, 4.1)
    assert not vet.same_signal(5.66048, 11.3797)  # TOI-270 c/d: near 2:1 resonance is a real planet, not an alias
    ok = {"tic": 1, "period_days": 3.3, "t0_btjd": 1500, "duration_hours": 2.4}
    assert np.allclose(vet.parse(ok), (1, 3.3, 1500.0, 0.1))
    vet.parse(ok | {"period_days": 1.408, "duration_hours": 0.31})  # WD 1856+534 b: an 18-minute transit is real
    for bad in ({}, ok | {"tic": "x"}, ok | {"period_days": 0.01}, ok | {"duration_hours": 30}, ok | {"t0_btjd": 2460000}):
        try:
            vet.parse(bad)
            raise AssertionError(bad)
        except ValueError:
            pass
    # a record of real judge output must be writable JSON (numpy bools from the checks once broke every record)
    root, vet.ROOT = vet.ROOT, pathlib.Path(tempfile.mkdtemp())
    try:
        t_, f_ = synthetic()
        m = vet.measure(t_, f_, 3.3, 1500.0, 0.1) | {"fold": vet.fold(t_, f_, 3.3, 1500.0, 0.1), "orbit": vet.orbit(t_, f_, 3.3, 1500.0)}
        path = vet.record({"tic": 1, "period_days": 3.3, "t0_btjd": 1500.0, "duration_hours": 2.4}, "ACCEPTED", m, "tester", "1-a.json")
        assert json.loads(path.read_text())["checks"], path
    finally:
        vet.ROOT = root
    # build.py reads vet.known_periods() entries as (name, period, epoch); a shape mismatch broke publish on 2026-12-02
    import build
    with tempfile.TemporaryDirectory() as temp:
        folder = pathlib.Path(temp)
        (folder / "1-a").mkdir()
        raw = folder / "1-a" / "raw.json"
        original = '{"verdict":"planet-like","summary":"unprocessed"}'
        raw.write_text(original)
        valid = {"candidate": "1-a", "handle": "tester", "reviewed": "2026-12-01", "verdict": "planet-like"}
        processed = folder / "1-a" / "tester.json"
        processed.write_text(json.dumps(valid))
        with warnings.catch_warnings(record=True) as caught:
            warnings.simplefilter("always")
            assert build.load_reviews(folder) == {"1-a": [valid]}
            assert len(caught) == 1 and "raw.json" in str(caught[0].message)
        assert raw.read_text() == original
        raw.write_text('{"candidate":"1-a","verdict":"planet-like"}')
        try:
            build.load_reviews(folder)
        except ValueError as exc:
            assert "raw.json" in str(exc)
        else:
            raise AssertionError("partially processed review passed validation")
    known = {1: [("confirmed", 3.0, 1500.0)], 2: [("TOI", 7.0, 1500.0)], 3: [("CTOI", 5.0, 1500.0)]}
    assert build.status({"tic": 1, "period_days": 3.0}, known) == "confirmed"
    assert build.status({"tic": 2, "period_days": 7.0}, known) == "TOI"
    assert build.status({"tic": 3, "period_days": 5.0}, known) == "candidate"  # a CTOI alone does not make a TOI
    assert build.status({"tic": 4, "period_days": 2.0}, known) == "candidate"
    print("offline ok")


# real TESS data, judged with the catalogs hidden: (tic, period_days, t0_btjd, duration_hours)
PLANETS = {
    "WASP-18 b": (100100827, 0.9414525, 3205.353322, 2.05),
    "TOI-270 b": (259377017, 3.36016, 1387.0908, 1.5),
    "TOI-270 c": (259377017, 5.66048, 1389.5033, 1.5),
    "TOI-270 d": (259377017, 11.3797, 1389.6741, 2.0),
    "TOI-480 b": (317548889, 6.86595824422574, 1469.562003, 3.45576104475193),  # saturated star: centroid test must skip, not fail
    # once falsely failed odd/even: few or scattered events, so per-event depth scatter is the honest error (ephemerides BLS-refined)
    "TOI-7904.01": (26584326, 4.959402123, 3316.687715, 1.796558786782788),
    "HD 106315 b": (56815340, 9.584552067, 2554.238470, 3.139282684311792),
    # waves the stellar-wave check must not judge: rotation folded at P (wave 3.4x the depth), a spotted USP host
    "TOI-3353 b": (391903064, 4.665811518678955, 1326.4897028611456, 2.9225199512166746),
    "K2-131 b": (176868951, 0.3693038733149718, 2282.0980145652425, 1.00277809611943),
}
EBS = {  # TOIs dispositioned as eclipsing binaries (TFOPWG: FP)
    "TOI-147": (220435095, 3.42310017313899, 3185.36556, 2.43775826059659),
    "TOI-207": (260271203, 5.64928534420493, 1330.097007, 4.04240463488386),
    "TOI-219": (260609205, 4.46177548270279, 3184.852236, 5.45324943220963),
    "TOI-236": (9727392, 4.534451, 1355.325711, 4.936391),
    "TOI-242": (120585579, 6.340315, 1357.778211, 4.249306),
    "TOI-4420": (362709886, 4.725931727302696, 2363.151122, 2.7740362017715796),
    "TOI-4116": (198616607, 3.6311361860080797, 2718.858498, 2.9208050112642714),
    "TOI-854": (160222069, 5.8508237320200465, 2089.0623, 3.445882560150305),  # blend: only the centroid test catches it
    # pipeline candidates that agent reviews showed to be EBs
    "141428309-tce-54525": (141428309, 54.5247, 2040.82, 8.236),  # TCE is the secondary; primary at phase 0.507
    "120258315-tce-2912": (120258315, 2.91154, 1685.35, 4.501),  # V0542 Lyr: 5.7 R_Jup with Gaia's radius (no TIC radius)
    # no TIC or FLAME radius: Stefan-Boltzmann from Gaia parallax, G and colour
    "273996323-tce-10943": (273996323, 10.9434, 2309.85, 3.666),  # HD 109667, B7IV/V
    "378579330-tce-2640": (378579330, 2.6399, 3610.63, 3.832),  # O9.5V
    "229676401-tce-604": (229676401, 0.603764, 3286.16, 1.115),  # 1040 ppm out-of-eclipse modulation at twice the period
    # pipeline candidates that agent reviews showed to be stellar variability or impossible orbits
    "367838785-tce-316": (367838785, 0.315718, 1683.39, 0.64),  # third harmonic of a 0.947 d A-star wave; a/R* 1.02
    "34854440-tce-409": (34854440, 0.409307, 2447.75, 1.663),  # M dwarf: dip 2.3x longer than any transit at its density
    "391927730-tce-3780": (391927730, 3.7802, 1326.98, 9.53),  # gamma Dor-like wave; 2.2x the longest transit
    "69023981-tce-212": (69023981, 0.212009, 2500.34, 0.484),  # 5.09 h around a 1.66 R_sun A star: a/R* 1.13
    "219812966-tce-694": (219812966, 0.69357, 1683.59, 2.413),  # hybrid pulsator subgiant: a/R* 1.19
    # variability and systematics the round-4 judge passed: noise at another phase as strong as the transit
    "435280782-tce-504": (435280782, 0.504384, 2447.96, 1.058),  # M dwarf spots: no dip in S70/71
    "233088466-tce-127924": (233088466, 127.924, 1772.64, 10.701),  # events on sector edges and orbit gaps
    "294754396-tce-199842": (294754396, 199.842, 1499.46, 4.161),  # flaring spotted M dwarf, two of five epochs empty
    # round 6: a significant, coherent wave at P carries the dip (stellar wave)
    "150166711-tce-486": (150166711, 0.485852, 1411.29, 1.558),  # wave halves between sectors
    "367529484-tce-326": (367529484, 0.32561, 2910.52, 0.992),  # active M dwarf rotation
    "125736426-tce-236": (125736426, 0.235574, 2447.71, 1.0),  # Pleiades M dwarf spots, stable at 0.04% off P
    "387510765-tce-2147": (387510765, 2.14664, 1739.1, 4.968),  # F-star wave at P
    "75315883-tce-1012": (75315883, 1.01179, 2255.82, 3.115),  # A-star g-modes
    "462575057-tce-682": (462575057, 0.68159, 1683.65, 2.581),  # gamma Dor mode at 1/P
    "233529474-tce-933": (233529474, 0.933341, 1684.21, 4.203),  # gamma Dor; at the refined period the wave check takes it
    "441720079-tce-840": (441720079, 0.839772, 1683.89, 2.873),  # 63-87 ppm sinusoid at P every season 2019-2024
    "441811982-tce-2080": (441811982, 2.07963, 2391.62, 7.885),  # 140-331 ppm wave at P, 2-3x the dip
    "176874136-tce-1456": (176874136, 1.45612, 2036.86, 5.547),  # dip is the trough of a wave 8x its depth
    "66419115-tce-310": (66419115, 0.310428, 1354.19, 1.275),  # variable white dwarf: wave, and 42x too long for its density
    "402777927-tce-229": (402777927, 0.228665, 1790.66, 0.696),  # blend; refined P 0.2284923 d, its long dip leaks past +-1 duration
    "464013520-tce-32611": (464013520, 32.6108, 1637.53, 3.545),  # deep events only at a gap edge and a sector end
}
# known gaps: 237208500-tce-1496 (dip only in S74, a PDC artefact). sector depths would catch it but is recorded only:
# on held-out it also rejected TOI-2015 b, whose timing variations move transits off a linear ephemeris
# known gaps (reviews: stellar variability): 120395137-tce-360 (A star, one sector: the wave at P is 2.35x the controls but its
# phase can't be shown to hold, and 0.57 of the dip survives it; the reviewer saw an asymmetric, sawtooth-like dip)
CATALOGUED_EBS = {  # pipeline candidates that agent reviews showed to be listed EBs; the catalog cross-match must reject them
    "371165722-tce-2250": (371165722, 2.25029),
    "132022468-tce-1859": (132022468, 1.85921),
    "265353588-tce-2227": (265353588, 2.22696),
    "141428309-tce-54525": (141428309, 54.5247),  # Gaia DR3 SB1 orbit, K1 16.4 km/s
    "273996323-tce-10943": (273996323, 10.9431),  # HD 109667, TESS OBA-type EB catalog
    "378579330-tce-2640": (378579330, 2.639601),  # VSX EA at 0" whose catalogued period (18.83 d) is wrong
    "120258315-tce-2912": (120258315, 2.91154),  # V0542 Lyr at twice the period
    # Gaia DR3 RV scatter far above any planet's K, no orbit solved
    "257217518-tce-37247": (257217518, 37.2473),  # 6.8 km/s
    "298734952-tce-414": (298734952, 0.413592),  # 10.9 km/s
    "337129672-tce-12277": (337129672, 12.2769),  # 5.1 km/s (TOI-4635, TFOP SB1)
    "6895773-tce-7303": (6895773, 7.30302),  # 13.6 km/s (reviewer: unsure, RUWE 5.2)
    # an RR Lyrae a few pixels away, leaking into SPOC's background estimate
    "98178510-tce-487": (98178510, 0.487413),  # V0753 Sco at 86"
    "77359396-tce-504": (77359396, 0.504257),  # ASAS J044850-3728.4 at 99"
    # any variable class at the target itself, no VSX period
    "66419115-tce-310": (66419115, 0.310428),  # Gaia "WD": a variable white dwarf
    "176874136-tce-1456": (176874136, 1.45612),  # Gaia DSCT|GDOR|SXPHE
}


def online():
    sub = lambda tic, p, t0, d: {"tic": tic, "period_days": p, "t0_btjd": t0, "duration_hours": d}
    verdict, lines, _ = vet.vet(sub(*PLANETS["WASP-18 b"]))
    assert verdict == "REJECTED" and "known signal" in lines[0], lines
    real, real_eb, real_acc, real_cat = vet.known_periods, vet.known_eb, vet.accepted, vet.catalogs
    vet.known_periods, vet.known_eb, vet.catalogs = (lambda: {}), (lambda *a: None), (lambda: ({}, set()))  # pretend none are known
    vet.accepted = lambda skip=None: []  # some are in candidates/ themselves
    try:
        for name, args in PLANETS.items():
            verdict, lines, _ = vet.vet(sub(*args))
            print(name, verdict)
            assert verdict == "ACCEPTED", (name, lines)
        for name, args in EBS.items():
            verdict, lines, _ = vet.vet(sub(*args))
            print(name, verdict, [l for l in lines if "FAIL" in l])
            assert verdict == "REJECTED" and any("FAIL" in l for l in lines), (name, lines)
    finally:
        vet.known_periods, vet.known_eb, vet.accepted, vet.catalogs = real, real_eb, real_acc, real_cat
    assert 52368076 in vet.catalogs()[1]  # TOI-125.04: single transit listed with period ".0"
    # TOIs filed under another TIC id for the same star (TIC duplicates/splits): agent reviews found these slipped through
    for tic, p in [(371790428, 3.168), (147340930, 4.31151)]:  # TOI-2072.01 on TIC 900715901, TOI-3351.01 on 941340744
        assert vet.known_nearby(tic, *vet.star(tic)[3], p), tic
    assert vet.known_nearby(300381700, *vet.star(300381700)[3], 3.14524) is None  # a new signal beside TOI-7387.01 stays
    # aliases of known signals, caught only when the transits line up: TOI-6981.01 listed at 7x, TOI-6045.01 at 3:2
    assert vet.same_known(425.450696267, *[e for _, p, e in vet.catalogs()[0][443823169] if p > 400][:1], 60.779, 2559.05, 0.1)
    assert not vet.same_known(7.0, 1500.0, 2.0, 1501.0, 0.1)  # 7:2 but transits never coincide: a neighbouring planet, kept
    # Kepler objects of interest by position (KOI-531.01, a published blend)
    assert "K00531.01" in vet.known_nearby(158561812, 287.69119, 47.546902, 3.687469832)[1]
    assert 257217518 in vet.catalogs()[1]  # period-less single-transit CTOI (agent review found it slipped through)
    known = vet.known_periods()
    for name, tic, p in (("TOI-1708.01, catalogued period 0.25% off", 241173474, 11.47023), ("TOI-4635 at a quarter of its period", 337129672, 12.2769)):
        assert any(vet.known_match(kp, p) for _, kp, *_ in known.get(tic, [])), name
    for name, (tic, p) in CATALOGUED_EBS.items():
        pos, source = vet.star(tic)[3:5]
        eb = vet.known_eb(tic, *pos, p, source)
        print(name, "catalogued EB:", eb)
        assert eb, name
    print("online ok")


if __name__ == "__main__":
    offline()
    if "--online" in sys.argv:
        online()
