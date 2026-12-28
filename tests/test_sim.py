"""Tests of swx_sim against closed-form cases. Each check states its tolerance.
    python -u tests/test_sim.py            # everything (about 10 minutes)
    python -u tests/test_sim.py bar beam   # only the named groups (bar beam torsion ... mesher smshell gap; freq thermal buckling symm)
Result files go to test_out/sim/results and are deleted at the end."""
import sys, math, traceback, os, time
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from swx import *
from swx_sim import *
import swx_sim
OUT = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "test_out", "sim")
RES = os.path.join(OUT, "results")
os.makedirs(RES, exist_ok=True)
res = []
ONLY = [a for a in sys.argv[1:] if not a.startswith("-")]


def T(name, fn):
    try:
        r = fn(); print("OK  ", name, "->", repr(r)[:300]); res.append((name, True)); return r
    except Exception as e:
        print("FAIL", name, "->", repr(e)[:500]); traceback.print_exc(limit=4); res.append((name, False)); return None


def close_to(got, exp, tol_pct, what=""):
    """assert |got - exp| <= tol_pct % of |exp|; returns 'got (exp, err%)'."""
    err = abs(got - exp) / abs(exp) * 100 if exp else abs(got)
    assert err <= tol_pct, "%s: got %.6g, expected %.6g, error %.3g %% > %s %%" % (what, got, exp, err, tol_pct)
    return "%.6g (exp %.6g, %.2g%%)" % (got, exp, err)


def _refuses(fn):
    try:
        fn()
    except SwxError as e:
        return "refused: " + str(e)[:60]
    raise AssertionError("should have raised SwxError")


def want(group):
    return not ONLY or group in ONLY


def block(name, x, y, z, plane="Front Plane"):
    """New saved part: box x = (x0, x1), y = (y0, y1) sketched on the Front Plane, z = (z0, z1)."""
    doc = new_part()
    sk = Sketch(doc, "Front Plane"); sk.rect(x[0], y[0], x[1], y[1])
    n = sk.close()
    extrude(doc, n, z[1] - z[0])
    b = bbox(doc)
    assert near(b[0], (x[0], y[0], 0), 1e-6) and near(b[1], (x[1], y[1], z[1] - z[0]), 1e-6), b
    save_as(doc, os.path.join(OUT, name + ".SLDPRT"))
    return doc


def PF(doc, axis, value):
    """The planar face perpendicular to axis (0/1/2) at coordinate value."""
    f = find_faces(doc, lambda f: is_plane(f, axis, value))
    assert len(f) == 1, (axis, value, len(f))
    return f[0]


sw = connect(); close_all()
T("sim_load", lambda: (sim_load() is not None, sim_loaded()))

# =========================================================================== bar: uniaxial, exact
if want("bar"):
    # 20 x 10 x 100 bar along Z, rollers on the three 'min' faces -> exactly uniaxial stress
    L, W, H, E, nu, F = 100.0, 20.0, 10.0, 70000.0, 0.33, 3500.0
    A = W * H
    doc = T("bar: part", lambda: block("bar", (0, W), (0, H), (0, L)))
    s = T("bar: new_study", lambda: new_study(doc, "pull", results_dir=RES))
    T("bar: studies()", lambda: (studies(doc), get_study(doc, "pull").name))
    T("bar: material_custom reads back", lambda: (lambda m: (m, close_to(m["E"], E, 1e-6), close_to(m["nu"], nu, 1e-6), close_to(m["yield"], 280, 1e-6), close_to(m["density"], 2700, 1e-6)))(material_custom(s, E, nu, 2700, 280)))
    T("bar: roller x3", lambda: [fix(s, PF(doc, a, 0), "roller") is not None for a in range(3)])
    T("bar: normal_force pulling (-F)", lambda: normal_force(s, PF(doc, 2, L), -F) is not None)
    T("bar: mesh high/curvature", lambda: (lambda m: (m, m["quality"] == "high" and m["mesher"] == "curvature" and abs(m["size"] - 5) < 1e-6 or 1 / 0))(mesh(s, size=5)))
    T("bar: run", lambda: run(s))
    T("bar: SZ = F/A everywhere (0.1 %)", lambda: (lambda r: (close_to(r["min"], F / A, 0.1), close_to(r["max"], F / A, 0.1)))(result_minmax(s, "SZ")))
    T("bar: VON = F/A (0.1 %)", lambda: close_to(probe(s, "VON", (7, 3, 41))["value"], F / A, 0.1))
    T("bar: UZ end = FL/AE (0.1 %)", lambda: close_to(probe(s, "UZ", (W / 2, H / 2, L))["value"], F * L / (A * E), 0.1))
    T("bar: UZ linear at interior point, interp (0.1 %)", lambda: close_to(probe(s, "UZ", (7.3, 3.1, 41.7))["value"], F * 41.7 / (A * E), 0.1))
    T("bar: UX lateral = -nu*sigma/E*x (0.2 %)", lambda: close_to(probe(s, "UX", (W, 2, 50))["value"], -nu * F / A / E * W, 0.2))
    T("bar: EPSZ, EPSX (0.1 %)", lambda: (close_to(probe(s, "EPSZ", (7, 3, 41))["value"], F / A / E, 0.1), close_to(probe(s, "EPSX", (7, 3, 41))["value"], -nu * F / A / E, 0.1)))
    T("bar: P1 = F/A, P3 = 0", lambda: (close_to(probe(s, "P1", (7, 3, 41))["value"], F / A, 0.1), abs(probe(s, "P3", (7, 3, 41))["value"]) < 0.01 or 1 / 0))
    T("bar: nearest-node probe and on=face", lambda: (lambda a, b: (a["distance"], b["node"], close_to(a["value"], F * a["at"][2] / (A * E), 0.1), abs(b["at"][2] - L) < 1e-4 or 1 / 0))(probe(s, "UZ", (7.3, 3.1, 41.7), mode="nearest"), probe(s, "UZ", (7.3, 3.1, 97.0), on=PF(doc, 2, L))))
    T("bar: values_on face", lambda: (lambda v: (len(v), close_to(sum(x[2] for x in v) / len(v), F * L / (A * E), 0.1)))(values_on(s, "UZ", PF(doc, 2, L))))
    T("bar: reactions on z=0 face = (0,0,-F)", lambda: (lambda r: (r["F"], close_to(r["F"][2], -F, 0.01)))(reactions(s, PF(doc, 2, 0))))
    T("bar: equilibrium ok", lambda: (lambda e: (e["force_error"], e["moment_error"], e["ok"] or 1 / 0))(equilibrium(s)))
    T("bar: free_body on loaded face", lambda: (lambda f: (f, close_to(abs(f[2]), F, 0.5)))(free_body(s, PF(doc, 2, L))))
    T("bar: fos_min = yield/sigma (0.2 %)", lambda: close_to(fos_min(s)["min"], 280 / (F / A), 0.2))
    T("bar: fos_at, fos_on", lambda: (close_to(fos_at(s, (7, 3, 41)), 280 / (F / A), 0.1), close_to(fos_on(s, PF(doc, 2, L)), 280 / (F / A), 0.1)))
    T("bar: api_minmax agrees with arrays for every component", lambda: [c for c in list(swx_sim.DISP) + list(swx_sim.STRESS) + list(swx_sim.STRAIN) if c not in ("SEDENS", "ENERGY") and (lambda a, b: abs(a[1] - b["min"]) > 1e-6 * max(1, abs(a[1])) or abs(a[3] - b["max"]) > 1e-6 * max(1, abs(a[3])))(api_minmax(s, c), result_minmax(s, c))] == [] or 1 / 0)
    T("bar: plot png", lambda: (lambda p: os.path.getsize(p) > 20000 or 1 / 0)(plot(s, "UZ", os.path.join(OUT, "bar_uz.png"))))
    # same bar, pressure instead of force (tensile pressure = negative), in a duplicated study
    # second study from scratch: pressure, prescribed displacement, force vector
    s2 = T("bar: study 2 (pressure)", lambda: new_study(doc, "press", results_dir=RES))
    def setup2():
        material_custom(s2, E, nu, 2700, 280)
        [fix(s2, PF(doc, a, 0), "roller") for a in range(3)]
        pressure(s2, PF(doc, 2, L), -F / A)
        mesh(s2, size=5); return run(s2)
    T("bar: pressure -p pulls", setup2)
    T("bar: pressure SZ = +p (0.1 %), equilibrium", lambda: (close_to(probe(s2, "SZ", (7, 3, 41))["value"], F / A, 0.1), equilibrium(s2)["ok"] or 1 / 0))
    s3 = T("bar: study 3 (prescribed displacement)", lambda: new_study(doc, "disp", results_dir=RES))
    def setup3():
        material_custom(s3, E, nu, 2700, 280)
        [fix(s3, PF(doc, a, 0), "roller") for a in range(3)]
        restrain(s3, PF(doc, 2, L), "Front Plane", d3=0.05)          # +0.05 mm along +Z
        mesh(s3, size=5); return run(s3)
    T("bar: restrain d3=+0.05 mm on Front Plane", setup3)
    T("bar: prescribed: UZ = +0.05, SZ = E*d/L (0.1 %), reaction = sigma*A", lambda: (close_to(probe(s3, "UZ", (5, 5, L))["value"], 0.05, 0.01), close_to(probe(s3, "SZ", (7, 3, 41))["value"], E * 0.05 / L, 0.1), close_to(reactions(s3, PF(doc, 2, L))["F"][2], E * 0.05 / L * A, 0.1)))
    s4 = T("bar: study 4 (force vector + flat-face restraint)", lambda: new_study(doc, "vec", results_dir=RES))
    def setup4():
        material_custom(s4, E, nu, 2700, 280)
        fix(s4, PF(doc, 2, 0), "roller"); restrain(s4, PF(doc, 0, 0), kind="flat", d3=0); restrain(s4, PF(doc, 1, 0), "Front Plane", d2=0)
        force(s4, PF(doc, 2, L), (0, 0, F))
        mesh(s4, size=5); return run(s4)
    T("bar: force (0,0,+F), 'flat' and 'reference' restraints as rollers", setup4)
    T("bar: vec: SZ = F/A, UZ, equilibrium (0.1 %)", lambda: (close_to(probe(s4, "SZ", (7, 3, 41))["value"], F / A, 0.1), close_to(probe(s4, "UZ", (W / 2, H / 2, L))["value"], F * L / (A * E), 0.1), equilibrium(s4)["ok"] or 1 / 0))
    T("bar: save, close", lambda: (save(doc), close(doc)))


# =========================================================================== beam: cantilever
if want("beam"):
    # cantilever along X, 200 long, 20 high (Y, -10..10), 12 wide (Z, 0..12); E = 200 GPa
    L, Hh, Wd, E, nu, P = 200.0, 20.0, 12.0, 200000.0, 0.3, 100.0
    Iz, Iy, A, G = Wd * Hh ** 3 / 12, Hh * Wd ** 3 / 12, Wd * Hh, E / 2.6
    doc = T("beam: part", lambda: block("beam", (0, L), (-10, 10), (0, Wd)))
    s = T("beam: study", lambda: new_study(doc, "bendY", results_dir=RES))
    def setup():
        material_custom(s, E, nu, 7800, 250)
        fix(s, PF(doc, 0, 0))
        f = force(s, PF(doc, 0, L), (0, -P, 0))
        return mesh(s, size=4), run(s)
    T("beam: fixed + force (0,-P,0), mesh 4, run", setup)
    tipY = -(P * L ** 3 / (3 * E * Iz))
    T("beam: tip UY = PL^3/3EI (1 %: shear and clamp effects)", lambda: close_to(probe(s, "UY", (L, 0, Wd / 2))["value"], tipY, 1.0))
    T("beam: SX top x=50 = M c / I (1 %)", lambda: close_to(probe(s, "SX", (50, 10, Wd / 2))["value"], P * (L - 50) * 10 / Iz, 1.0))
    T("beam: SX bottom x=120 = -M c / I (1 %)", lambda: close_to(probe(s, "SX", (120, -10, Wd / 2))["value"], -P * (L - 120) * 10 / Iz, 1.0))
    T("beam: TXY neutral axis = -1.5 P/A (4 %)", lambda: close_to(probe(s, "TXY", (100, 0, Wd / 2))["value"], -1.5 * P / A, 4.0))
    T("beam: EPSX top (1 %)", lambda: close_to(probe(s, "EPSX", (50, 10, Wd / 2))["value"], P * (L - 50) * 10 / Iz / E, 1.0))
    T("beam: fos_at top x=50 (1 %)", lambda: close_to(fos_at(s, (50, 10, Wd / 2)), 250 / (P * (L - 50) * 10 / Iz), 1.0))
    T("beam: reactions = +P in Y; equilibrium incl. moment", lambda: (lambda r, e: (r["F"], e["moment_error"], close_to(r["F"][1], P, 0.01), e["ok"] or 1 / 0))(reactions(s, PF(doc, 0, 0)), equilibrium(s)))
    T("beam: study_loads", lambda: (lambda l: ([(x["name"], x["kind"]) for x in l], [x["kind"] for x in l] == ["restraint", "force"] or 1 / 0))(study_loads(s)))
    # duplicate + change the load: linear -> results scale
    def dup():
        d = duplicate_study(s, "bendY x2")
        f = [l for l in study_loads(d) if l["kind"] == "force"][0]["obj"]
        set_load_value(d, f, (0, -2 * P, 0))
        run(d)
        return close_to(probe(d, "UY", (L, 0, Wd / 2))["value"], 2 * probe(s, "UY", (L, 0, Wd / 2))["value"], 0.01), equilibrium(d)["ok"] or 1 / 0, studies(doc)
    T("beam: duplicate_study + set_load_value x2 -> displacement x2 (0.01 %)", dup)
    def draft():
        d = duplicate_study(s, "draft", with_mesh=False)
        mi = mesh(d, size=4, quality="draft"); run(d)
        v = probe(d, "UY", (L, 0, Wd / 2))["value"]
        assert mi["quality"] == "draft" and mi["nodes"] < 0.3 * mesh_info(s)["nodes"], mi
        assert abs(v) < 0.97 * abs(tipY), "draft mesh should be clearly too stiff: %s vs %s" % (v, tipY)
        return mi["nodes"], v, tipY
    T("beam: draft quality mesh is too stiff (> 3 % low)", draft)
    def ctrl():
        d = duplicate_study(s, "control", with_mesh=False)
        mesh_control(d, PF(doc, 0, 0), 1.0, ratio=1.4)
        mi = mesh(d, size=6, mesher="standard"); run(d)
        n_on = len(values_on(d, "UY", PF(doc, 0, 0)))
        assert mi["controls"] == 1 and mi["mesher"] == "standard" and n_on > 800, (mi, n_on)
        return mi["nodes"], n_on, close_to(probe(d, "UY", (L, 0, Wd / 2))["value"], tipY, 1.5)
    T("beam: mesh_control 1 mm on the fixed face, standard mesher", ctrl)
    def conv():
        d = duplicate_study(s, "conv", with_mesh=False)
        c = convergence(d, lambda q: probe(q, "SX", (50, 10, Wd / 2))["value"], (10, 6, 3.5))
        assert abs(c[-1]["change_pct"]) < 1.0 and c[0]["nodes"] < c[1]["nodes"] < c[2]["nodes"], c
        return [(x["size"], x["nodes"], round(x["value"], 4), x["change_pct"]) for x in c]
    T("beam: convergence() 10 -> 6 -> 3.5 mm, last change < 1 %", conv)
    # load in Z: physical check of the XZ / YZ shear columns
    s2 = T("beam: study bendZ", lambda: new_study(doc, "bendZ", results_dir=RES))
    def setupz():
        material_custom(s2, E, nu, 7800, 250); fix(s2, PF(doc, 0, 0)); force(s2, PF(doc, 0, L), (0, 0, P))
        mesh(s2, size=4); return run(s2)
    T("beam: force (0,0,+P)", setupz)
    T("beam: tip UZ = +PL^3/3EIy (1 %)", lambda: close_to(probe(s2, "UZ", (L, 0, Wd / 2))["value"], P * L ** 3 / (3 * E * Iy), 1.0))
    def shear_z():
        # the shear flow of a WIDE section is not 1.5 V/A at the centre (Timoshenko: about 0.86-0.94 of it for
        # width/depth 1-2), so check what is exact: the section AVERAGE of TXZ is V/A (9 x 9 midpoint rule)
        pts = [(100.0, -10 + (i + 0.5) * 20 / 9, (j + 0.5) * Wd / 9) for i in range(9) for j in range(9)]
        avg = sum(probe(s2, "TXZ", p)["value"] for p in pts) / len(pts)
        c = probe(s2, "TXZ", (100, 0, Wd / 2))["value"]
        assert 0.80 * 1.5 * P / A < c < 1.0 * 1.5 * P / A, c
        assert abs(probe(s2, "TYZ", (100, 0, Wd / 2))["value"]) < 0.02 and abs(probe(s2, "TXY", (100, 0, Wd / 2))["value"]) < 0.02
        return close_to(avg, P / A, 2.0), c
    T("beam: section average of TXZ = +P/A (2 %), TYZ ~ 0, TXY ~ 0 (physical check of the shear columns)", shear_z)
    T("beam: SX at z = 12 face, x=50: -M c / Iy (tension on the z=0 side) (1 %)", lambda: (close_to(probe(s2, "SX", (50, 0, Wd))["value"], -P * (L - 50) * (Wd / 2) / Iy, 1.0), close_to(probe(s2, "SX", (50, 0, 0))["value"], P * (L - 50) * (Wd / 2) / Iy, 1.0)))
    # remote load beyond the tip
    s3 = T("beam: study remote", lambda: new_study(doc, "remote", results_dir=RES))
    def setupr():
        material_custom(s3, E, nu, 7800, 250); fix(s3, PF(doc, 0, 0))
        remote_load(s3, PF(doc, 0, L), (L + 50, 0, Wd / 2), force_=(0, -P, 0))
        mesh(s3, size=4); return run(s3)
    T("beam: remote_load (0,-P,0) at 50 mm beyond the tip", setupr)
    T("beam: remote: tip UY = -(PL^3/3EI + P a L^2/2EI) (1.5 %), reaction, equilibrium", lambda: (close_to(probe(s3, "UY", (L, 0, Wd / 2))["value"], -(P * L ** 3 / (3 * E * Iz) + P * 50 * L ** 2 / (2 * E * Iz)), 1.5), close_to(reactions(s3)["model_F"][1], P, 0.05), (lambda e: (e["moment_error"], e["ok"] or 1 / 0))(equilibrium(s3))))
    # the same bar fixed at BOTH ends under a uniform pressure on its top face (y = +10)
    s4 = T("beam: study fixed-fixed", lambda: new_study(doc, "fixfix", results_dir=RES))
    q = 0.5; w = q * Wd                                             # N/mm of length
    def setupff():
        material_custom(s4, E, nu, 7800, 250)
        fix(s4, [PF(doc, 0, 0), PF(doc, 0, L)])
        pressure(s4, PF(doc, 1, 10), q)
        return mesh(s4, size=4)["nodes"], run(s4)
    T("beam: fixed-fixed: two fixed faces + pressure on the top face", setupff)
    eb = w * L ** 4 / (384 * E * Iz); tim = eb + w * L ** 2 / (8 * (5 / 6) * G * A)
    T("beam: fixed-fixed: mid-span UY lies between wL^4/384EI and that + shear wL^2/(8kGA)", lambda: (lambda u: (u, eb, tim, eb < u < tim or 1 / 0))(-probe(s4, "UY", (L / 2, -10, Wd / 2))["value"]))
    T("beam: fixed-fixed: SX bottom mid-span = (wL^2/24) c / I (1.5 %)", lambda: close_to(probe(s4, "SX", (L / 2, -10, Wd / 2))["value"], w * L ** 2 / 24 * 10 / Iz, 1.5))
    T("beam: fixed-fixed: reaction Y on EACH fixed face = wL/2 (0.1 %), equilibrium", lambda: (close_to(reactions(s4, PF(doc, 0, 0))["F"][1], w * L / 2, 0.1), close_to(reactions(s4, PF(doc, 0, L))["F"][1], w * L / 2, 0.1), equilibrium(s4)["ok"] or 1 / 0))
    T("beam: save, close", lambda: (save(doc), close(doc)))

# =========================================================================== shaft: torsion
if want("shaft"):
    D, L, E, nu, Tq = 20.0, 100.0, 210000.0, 0.3, 10.0
    G, J = E / (2 * (1 + nu)), math.pi * D ** 4 / 32
    tau, phi = Tq * 1e3 * (D / 2) / J, Tq * 1e3 * L / (G * J)
    def part():
        doc = new_part(); sk = Sketch(doc, "Front Plane"); sk.circle(0, 0, D / 2); extrude(doc, sk.close(), L)
        save_as(doc, os.path.join(OUT, "shaft.SLDPRT")); return doc
    doc = T("shaft: part", part)
    s = T("shaft: study", lambda: new_study(doc, "torsion", results_dir=RES))
    def setup():
        material_custom(s, E, nu, 7850, 350)
        fix(s, PF(doc, 2, 0))
        cyl = find_faces(doc, lambda f: is_cyl(f, D / 2))[0]
        torque(s, PF(doc, 2, L), Tq, cyl)
        return mesh(s, size=2.5), run(s)
    T("shaft: fixed + torque about the cylindrical face", setup)
    T("shaft: VON at the surface, mid length = sqrt(3) 16T/(pi d^3) (1.5 %)", lambda: close_to(probe(s, "VON", (D / 2, 0, L / 2))["value"], math.sqrt(3) * tau, 1.5))
    T("shaft: |TYZ| at (r,0,L/2) = tau (1.5 %), TXZ ~ 0 there", lambda: (close_to(abs(probe(s, "TYZ", (D / 2, 0, L / 2))["value"]), tau, 1.5), abs(probe(s, "TXZ", (D / 2, 0, L / 2))["value"]) < 0.03 * tau or 1 / 0))
    T("shaft: VON at half radius = half (2 %)", lambda: close_to(probe(s, "VON", (D / 4, 0, L / 2))["value"], math.sqrt(3) * tau / 2, 2.0))
    def tw():
        edge = find_edges(doc, lambda e: e["type"] == "circle" and near(e["center"], (0, 0, L), 1e-6))[0]
        a = twist(s, edge)
        assert abs(a["radius_mean"] - D / 2) < 1e-4 and a["nodes"] > 10, a
        return a, close_to(abs(a["angle_rad"]), phi, 1.0), close_to(abs(a["ut_mean"]), phi * D / 2, 1.0)
    T("shaft: twist() of the free-end edge = TL/GJ (1 %)", tw)
    T("shaft: URES at ONE point of the free-end edge = phi r only to 3 % (the torque load leaves a small net side force that bends the shaft: use twist())", lambda: close_to(probe(s, "URES", (D / 2, 0, L))["value"], phi * D / 2, 3.0))
    T("shaft: twist direction (UY at (+r,0,L); sign depends on the face's axis sense)", lambda: probe(s, "UY", (D / 2, 0, L))["value"])
    T("shaft: equilibrium: reaction moment = T (0.5 %)", lambda: (lambda e: (e["reaction_M"], e["moment_error"], e["moment_error"] < 0.005 and e["ok"] or 1 / 0))(equilibrium(s)))
    T("shaft: P1 = +tau, P3 = -tau at the surface (2 %)", lambda: (close_to(probe(s, "P1", (0, D / 2, L / 2))["value"], tau, 2.0), close_to(probe(s, "P3", (0, D / 2, L / 2))["value"], -tau, 2.0)))
    T("shaft: save, close", lambda: (save(doc), close(doc)))

# =========================================================================== lever: hinge + directional restraint
if want("lever"):
    E, nu, P = 200000.0, 0.3, 340.0
    def part():
        doc = block("lever", (0, 200), (0, 20), (0, 10))
        sk = Sketch(doc, PF(doc, 2, 10)["obj"]); x, y = sk.to_sketch(30, 10, 10); sk.circle(x, y, 5); cut(doc, sk.close(), through_all=True)
        assert abs(mass_props(doc)["volume_mm3"] - (200 * 20 * 10 - math.pi * 25 * 10)) < 1e-3
        save(doc); return doc
    doc = T("lever: part with a hole", part)
    s = T("lever: study", lambda: new_study(doc, "lever", results_dir=RES))
    def setup():
        material_custom(s, E, nu, 7850, 350)
        hole = find_faces(doc, lambda f: is_cyl(f, 5))[0]
        fix(s, hole, "hinge")                                     # fixed hinge at x = 30
        restrain(s, PF(doc, 0, 200), "Front Plane", d2=0)          # end face held in Y only
        force(s, PF(doc, 1, 20), (0, -P, 0))                       # P down, spread over the top face (resultant at x = 100)
        return mesh(s, size=3), run(s)
    T("lever: hinge + reference restraint (Y only) + force", setup)
    T("lever: hinge reaction Y = P*100/170, end reaction Y = P*70/170 (1 %)", lambda: (lambda a, b: (a["F"], b["F"], close_to(a["F"][1], P * 100 / 170, 1.0), close_to(b["F"][1], P * 70 / 170, 1.0)))(reactions(s, find_faces(doc, lambda f: is_cyl(f, 5))[0]), reactions(s, PF(doc, 0, 200))))
    def hinge_motion():
        hole = find_faces(doc, lambda f: is_cyl(f, 5))[0]
        ux, uy, uz = (values_on(s, c, hole) for c in ("UX", "UY", "UZ"))
        rad = max(abs(a[2] * (a[1][0] - 30) / 5 + b[2] * (a[1][1] - 10) / 5) for a, b in zip(ux, uy))
        tan = max(abs(-a[2] * (a[1][1] - 10) / 5 + b[2] * (a[1][0] - 30) / 5) for a, b in zip(ux, uy))
        assert rad < 1e-6 and max(abs(c[2]) for c in uz) < 1e-6 and tan > 1e-4, (rad, tan)
        return rad, tan
    T("lever: hinge face: radial & axial displacement 0, tangential free", hinge_motion)
    T("lever: end face: UY = 0, UX free", lambda: (lambda uy, ux: (max(abs(v[2]) for v in uy) < 1e-7 or 1 / 0, max(abs(v[2]) for v in ux)))(values_on(s, "UY", PF(doc, 0, 200)), values_on(s, "UX", PF(doc, 0, 200))))
    T("lever: equilibrium", lambda: (lambda e: (e["force_error"], e["moment_error"], e["ok"] or 1 / 0))(equilibrium(s)))
    T("lever: save, close", lambda: (save(doc), close(doc)))

# =========================================================================== gravity: hanging bar
if want("gravity"):
    L, a, E, nu, rho, g = 100.0, 10.0, 2000.0, 0.3, 7850.0, 9.81
    doc = T("gravity: part", lambda: block("hang", (0, a), (0, a), (0, L)))
    s = T("gravity: study", lambda: new_study(doc, "hang", results_dir=RES))
    def setup():
        material_custom(s, E, nu, rho, 50)
        fix(s, PF(doc, 2, L), "roller"); fix(s, PF(doc, 0, 0), "symmetry"); fix(s, PF(doc, 1, 0), "symmetry")
        gravity(s, (0, 0, -g))
        return mesh(s, size=4), run(s)
    T("gravity: roller top, symmetry x2, gravity (0,0,-g)", setup)
    w = rho * g * 1e-9                                            # N/mm^3
    T("gravity: SZ at the top = rho g L (1 %)", lambda: close_to(probe(s, "SZ", (5, 5, L))["value"], w * L, 1.0))
    T("gravity: SZ at mid = rho g L/2 (0.5 %)", lambda: close_to(probe(s, "SZ", (4, 6, L / 2))["value"], w * L / 2, 0.5))
    T("gravity: UZ at the bottom = -rho g L^2/2E (0.5 %)", lambda: close_to(probe(s, "UZ", (5, 5, 0))["value"], -w * L ** 2 / (2 * E), 0.5))
    T("gravity: reaction on the top face = weight (0.1 %), equilibrium", lambda: (close_to(reactions(s, PF(doc, 2, L))["F"][2], rho * a * a * L * 1e-9 * g, 0.1), (lambda e: (e["notes"], e["ok"] or 1 / 0))(equilibrium(s))))
    T("gravity: save, close", lambda: (save(doc), close(doc)))


# =========================================================================== two bonded bodies / components
if want("twobody"):
    a, L1, L2, E1, E2, nu, F = 10.0, 60.0, 40.0, 200000.0, 70000.0, 0.3, 2000.0
    A = a * a
    dexp = F / A * (L1 / E1 + L2 / E2)
    def part():
        doc = block("twobody", (0, a), (0, a), (0, L1))
        sk = Sketch(doc, PF(doc, 2, L1)["obj"]); p, q = sk.to_sketch(0, 0, L1), sk.to_sketch(a, a, L1)
        sk.rect(min(p[0], q[0]), min(p[1], q[1]), max(p[0], q[0]), max(p[1], q[1]))
        extrude(doc, sk.close(), L2, merge=False)
        b = bbox(doc)
        assert len(bodies(doc)) == 2 and near(b[1], (a, a, L1 + L2), 1e-6), (len(bodies(doc)), b)
        save(doc); return doc
    doc = T("twobody: multibody part (2 solid bodies)", part)
    s = T("twobody: study", lambda: new_study(doc, "bonded", results_dir=RES))
    T("twobody: solid_bodies", lambda: (lambda b: ([(x["component"], x["name"]) for x in b], len(b) == 2 or 1 / 0))(solid_bodies(s)))
    def setup():
        # which study body is the lower one? decide by the feature name in the body name
        lower = [i for i, b in enumerate(solid_bodies(s)) if "Extrude1" in b["name"]][0]
        material_custom(s, E1, nu, 7850, 300, name="stiff", bodies=[lower])
        material_custom(s, E2, nu, 2700, 200, name="soft", bodies=[1 - lower])
        assert abs(material_props(s, lower)["E"] - E1) < 1e-6 and abs(material_props(s, 1 - lower)["E"] - E2) < 1e-6
        global_contact(s, "bonded")
        for ax in (0, 1):
            fix(s, find_faces(doc, lambda f: is_plane(f, ax, 0)), "roller")       # 2 faces each (one per body)
        fix(s, PF(doc, 2, 0), "roller")
        normal_force(s, PF(doc, 2, L1 + L2), -F)
        return mesh(s, size=3), run(s)
    T("twobody: material per body, global bonded, rollers on 2 faces at once", setup)
    T("twobody: end UZ = F/A (L1/E1 + L2/E2) (0.5 %: the lateral strain mismatch at the joint is not in the formula)", lambda: close_to(probe(s, "UZ", (5, 5, L1 + L2))["value"], dexp, 0.5))
    T("twobody: interface UZ = F L1/(A E1) (0.2 %); SZ = F/A in both bodies (0.5 %)", lambda: (close_to(probe(s, "UZ", (5, 5, L1))["value"], F * L1 / (A * E1), 0.2), close_to(probe(s, "SZ", (5, 5, 30))["value"], F / A, 0.5), close_to(probe(s, "SZ", (5, 5, 80))["value"], F / A, 0.5)))
    T("twobody: EPSZ differs by E1/E2 (0.5 %)", lambda: close_to(probe(s, "EPSZ", (5, 5, 80))["value"] / probe(s, "EPSZ", (5, 5, 30))["value"], E1 / E2, 0.5))
    T("twobody: equilibrium", lambda: equilibrium(s)["ok"] or 1 / 0)
    def lib():
        d = new_study(doc, "library", results_dir=RES)
        m = material_library(d, "AISI 1020")
        m2 = material_library(d, "6061 Alloy", bodies=[1])
        assert 195000 < m["E"] < 210000 and 68000 < material_props(d, 1)["E"] < 70000 and 340 < m["yield"] < 360, (m, m2)
        return m["name"], m["E"], m["yield"], material_props(d, 1)["name"], material_props(d, 1)["E"]
    T("twobody: material_library per body (AISI 1020 / 6061 Alloy)", lib)
    T("twobody: save, close", lambda: (save(doc), close(doc)))
    # the same as an assembly of two parts
    def asm():
        p1 = block("tb_a", (0, a), (0, a), (0, L1)); close(p1)
        p2 = block("tb_b", (0, a), (0, a), (0, L2)); close(p2)
        asm = new_assembly()
        c1 = add_component(asm, os.path.join(OUT, "tb_a.SLDPRT"), fixed=True)
        c2 = add_component(asm, os.path.join(OUT, "tb_b.SLDPRT"), (0, 0, L1), fixed=True)
        save_as(asm, os.path.join(OUT, "tb_asm.SLDASM"))
        assert interferences(asm) == []
        return asm
    asm = T("twobody: assembly of two parts", asm)
    s = T("twobody: assembly study", lambda: new_study(asm, "asm", results_dir=RES))
    def AF(comp, axis, value):
        """planar face of a component at an ASSEMBLY coordinate"""
        c = component(asm, comp); o = comp_to_asm(c, (0, 0, 0))
        f = [f for f in faces(c) if is_plane(f, axis, value - o[axis])]
        assert len(f) == 1, (comp, axis, value, len(f)); return f[0]
    def setup_asm():
        b = solid_bodies(s)
        assert len(b) == 2, b
        material_custom(s, E1, nu, 7850, 300, name="stiff", bodies=["tb_a"])
        m2 = material_custom(s, E2, nu, 2700, 200, name="soft", bodies=["tb_b"])
        assert abs(m2["E"] - E2) < 1e-6, ("material_custom must return the props of the body it set", m2)
        component_contact(s, [component(asm, "tb_a-1"), component(asm, "tb_b-1")], "bonded")
        for ax in (0, 1):
            fix(s, [AF("tb_a-1", ax, 0), AF("tb_b-1", ax, 0)], "roller")
        fix(s, AF("tb_a-1", 2, 0), "roller")
        normal_force(s, AF("tb_b-1", 2, L1 + L2), -F)
        return [(x["component"], x["name"]) for x in b], mesh(s, size=3)["nodes"], run(s)
    T("twobody: asm: material per component, component_contact bonded, faces of components", setup_asm)
    T("twobody: asm: contacts()", lambda: (lambda c: (c, [x["kind"] for x in c] == ["bonded", "bonded"] or 1 / 0))(contacts(s)))
    T("twobody: asm: end UZ (0.5 %), interface UZ (0.3 %), equilibrium", lambda: (close_to(probe(s, "UZ", (5, 5, L1 + L2))["value"], dexp, 0.5), close_to(probe(s, "UZ", (5, 5, L1))["value"], F * L1 / (A * E1), 0.3), equilibrium(s)["ok"] or 1 / 0))
    # every part's body is called 'SolidBody 1(Boss-Extrude1)': yields and read-back must not collide
    T("twobody: asm: material_props by component name", lambda: (lambda m1, m2: (m1["yield"], m2["yield"], abs(m1["yield"] - 300) < 1e-6 and abs(m2["yield"] - 200) < 1e-6 or 1 / 0))(material_props(s, "tb_a"), material_props(s, "tb_b")))
    T("twobody: asm: fos_at refuses to guess between two yields; yield_strength= gives yield / (F/A) (0.5 %)", lambda: (_refuses(lambda: fos_at(s, (5, 5, 30))), close_to(fos_at(s, (5, 5, 30), yield_strength=300), 300 / (F / A), 0.5), close_to(fos_at(s, (5, 5, 80), yield_strength=200), 200 / (F / A), 0.5)))
    def free():
        # no bond at all: the upper part is then unsupported along Z -> the solver must not give the bonded result
        d = new_study(asm, "free", results_dir=RES)
        material_custom(d, E1, nu, 7850, 300)
        global_contact(d, "free")
        for ax in (0, 1):
            fix(d, [AF("tb_a-1", ax, 0), AF("tb_b-1", ax, 0)], "roller")
        fix(d, AF("tb_a-1", 2, 0), "roller")
        normal_force(d, AF("tb_b-1", 2, L1 + L2), -F)
        mesh(d, size=3)
        try:
            run(d)
        except SwxError as e:
            return "run refused: " + str(e)[:80]
        v = abs(probe(d, "SZ", (5, 5, 30))["value"])
        assert v < 0.05 * F / A, "lower part still carries load with a free interface: %s" % v
        return "lower part unloaded", v
    T("twobody: asm: global_contact 'free' really disconnects the parts", free)
    T("twobody: asm: save, close", lambda: (save(asm), close_all()))

# =========================================================================== plate with a hole: stress concentration
if want("plate"):
    Lp, W, t, d, E, nu, p = 200.0, 60.0, 5.0, 20.0, 200000.0, 0.3, 10.0
    k = 1 - d / W
    Kt = 2 + 0.284 * k - 0.6 * k ** 2 + 1.32 * k ** 3            # Heywood/Howland, finite-width plate, net-section based
    smax = Kt * p * W / (W - d)
    def part():
        doc = block("plate", (0, Lp), (-W / 2, W / 2), (0, t))
        sk = Sketch(doc, PF(doc, 2, t)["obj"]); x, y = sk.to_sketch(Lp / 2, 0, t); sk.circle(x, y, d / 2); cut(doc, sk.close(), through_all=True)
        assert abs(mass_props(doc)["volume_mm3"] - (Lp * W - math.pi * d * d / 4) * t) < 1e-3
        save(doc); return doc
    doc = T("plate: part", part)
    s = T("plate: study", lambda: new_study(doc, "tension", results_dir=RES))
    def setup():
        material_custom(s, E, nu, 7850, 300)
        fix(s, PF(doc, 0, 0))
        pressure(s, PF(doc, 0, Lp), -p)
        mesh_control(s, find_faces(doc, lambda f: is_cyl(f, d / 2)), 1.0)
        return mesh(s), run(s)                                   # default global size
    T("plate: fixed, tensile pressure, mesh control 1 mm on the hole, default global size", setup)
    hole = lambda: find_faces(doc, lambda f: is_cyl(f, d / 2))
    T("plate: max SX on the hole face = Kt * sigma_net (4 %)", lambda: (lambda v: (max(v, key=lambda q: q[2])[1], close_to(max(q[2] for q in v), smax, 4.0)))(values_on(s, "SX", hole())))
    T("plate: SX at the hole edge point (L/2, d/2, t/2) (4 %)", lambda: close_to(probe(s, "SX", (Lp / 2, d / 2, t / 2))["value"], smax, 4.0))
    T("plate: mean SX across the width at x = 0.85 L = p (1 %)", lambda: close_to(sum(probe(s, "SX", (0.85 * Lp, -W / 2 + (i + 0.5) * W / 12, t / 2))["value"] for i in range(12)) / 12, p, 1.0))
    T("plate: SX at the hole 'pole' (L/2 + d/2, 0) is small / compressive (< 0.2 p)", lambda: (lambda v: (v, v < 0.2 * p or 1 / 0))(probe(s, "SX", (Lp / 2 + d / 2, 0, t / 2))["value"]))
    T("plate: reaction X = -p W t (0.1 %), equilibrium", lambda: (close_to(reactions(s, PF(doc, 0, 0))["F"][0], -p * W * t, 0.1), equilibrium(s)["ok"] or 1 / 0))
    T("plate: fos_on hole face = yield / max VON there", lambda: (lambda f: (f, 300 / smax * 0.95 < f < 300 / smax * 1.06 or 1 / 0))(fos_on(s, hole())))
    T("plate: plot SX, front view", lambda: plot(s, "SX", os.path.join(OUT, "plate_sx.png"), view="front"))
    T("plate: save, close", lambda: (save(doc), close(doc)))

# =========================================================================== thick cylinder under internal pressure (Lame)
if want("cylinder"):
    ri, ro, Lc, E, nu, p = 20.0, 40.0, 30.0, 200000.0, 0.3, 50.0
    def part():
        doc = new_part(); sk = Sketch(doc, "Front Plane")
        sk.line(ri, 0, ro, 0); sk.arc(0, 0, ro, 0, 0, ro, ccw=True); sk.line(0, ro, 0, ri); sk.arc(0, 0, 0, ri, ri, 0, ccw=False)
        extrude(doc, sk.close(), Lc)
        assert abs(mass_props(doc)["volume_mm3"] - math.pi * (ro * ro - ri * ri) / 4 * Lc) < 1e-2, mass_props(doc)["volume_mm3"]
        save_as(doc, os.path.join(OUT, "cyl.SLDPRT")); return doc
    doc = T("cylinder: quarter ring part", part)
    s = T("cylinder: study", lambda: new_study(doc, "lame", results_dir=RES))
    def setup():
        material_custom(s, E, nu, 7850, 400)
        fix(s, PF(doc, 0, 0), "symmetry"); fix(s, PF(doc, 1, 0), "symmetry"); fix(s, PF(doc, 2, 0), "roller")
        pressure(s, find_faces(doc, lambda f: is_cyl(f, ri)), p)
        return mesh(s, size=2.5), run(s)
    T("cylinder: symmetry x2, roller, pressure on the bore", setup)
    k2 = (ro * ro + ri * ri) / (ro * ro - ri * ri)
    T("cylinder: hoop SY at bore (ri,0) = p (ro^2+ri^2)/(ro^2-ri^2) (1 %)", lambda: close_to(probe(s, "SY", (ri, 0, Lc / 2))["value"], p * k2, 1.0))
    T("cylinder: radial SX at bore = -p (2 %), hoop at OD = 2 p ri^2/(ro^2-ri^2) (1 %)", lambda: (close_to(probe(s, "SX", (ri, 0, Lc / 2))["value"], -p, 2.0), close_to(probe(s, "SY", (ro, 0, Lc / 2))["value"], 2 * p * ri * ri / (ro * ro - ri * ri), 1.0)))
    T("cylinder: probe on the 45 deg point of the bore: P1 = hoop (1 %), P3 = -p (2 %)", lambda: (lambda q: (close_to(probe(s, "P1", q)["value"], p * k2, 1.0), close_to(probe(s, "P3", q)["value"], -p, 2.0)))((ri * math.cos(math.pi / 4), ri * math.sin(math.pi / 4), Lc / 2)))
    T("cylinder: radial displacement of the bore = p ri/E (k2 + nu) (0.5 %)", lambda: close_to(probe(s, "UX", (ri, 0, Lc / 2))["value"], p * ri / E * (k2 + nu), 0.5))
    T("cylinder: reactions on the symmetry faces = p * ri * L each (0.5 %)", lambda: (close_to(reactions(s, PF(doc, 0, 0))["F"][0], -p * ri * Lc, 0.5), close_to(reactions(s, PF(doc, 1, 0))["F"][1], -p * ri * Lc, 0.5)))
    T("cylinder: equilibrium (pressure on a curved face)", lambda: (lambda e: (e["applied_F"], e["force_error"], e["ok"] or 1 / 0))(equilibrium(s, tol=0.01)))
    T("cylinder: fos_min = yield / von Mises at the bore, sqrt(h^2 + p^2 + h p), sigma_z = 0 (1.5 %)", lambda: close_to(fos_min(s)["min"], 400 / math.sqrt((p * k2) ** 2 + p * p + p * k2 * p), 1.5))
    T("cylinder: reactions on the ROLLER face: normal part ~ 0, but in-plane parts are not 0 (nodes of the edges shared with the symmetry faces carry those fixtures' reactions)", lambda: (lambda r: (r, abs(r[2]) < 1e-3 * p * ri * Lc and abs(r[0]) > 1 or 1 / 0))(reactions(s, PF(doc, 2, 0))["F"]))
    T("cylinder: save, close", lambda: (save(doc), close(doc)))


# =========================================================================== shell study on a surface body
if want("shell"):
    Ls, Ws, th, E, nu, P = 200.0, 30.0, 4.0, 200000.0, 0.3, 10.0
    def part():
        doc = new_part(); sk = Sketch(doc, "Top Plane"); sk.rect(0, 0, Ls, Ws); n = sk.close()
        select(doc, n, "SKETCH")
        assert doc.InsertPlanarRefSurface()
        assert len(cast(doc, "IPartDoc").GetBodies2(K.swSheetBody, True)) == 1
        save_as(doc, os.path.join(OUT, "shell.SLDPRT")); return doc
    doc = T("shell: planar surface part", part)
    s = T("shell: new_study(mesh_type='shell')", lambda: new_study(doc, "plate", mesh_type="shell", results_dir=RES))
    def setup():
        from swx import _edge_desc
        d = shell_define(s, th, E, nu, 7800, 250)
        body = casts(cast(doc, "IPartDoc").GetBodies2(K.swSheetBody, True), "IBody2")[0]
        ed = [_edge_desc(e) for e in casts(body.GetEdges(), "IEdge")]
        at = lambda x: [e for e in ed if abs(e["p1"][0] - x) < 1e-6 and abs(e["p2"][0] - x) < 1e-6][0]
        fix(s, at(0)); force(s, at(Ls), (0, -P, 0))
        return d, mesh(s, size=5)["nodes"], run(s), at(0)
    r = T("shell: shell_define, fixed edge, force on an edge, mesh, run", setup)
    I = Ws * th ** 3 / 12
    T("shell: tip UY = PL^3/3EI (3 %: a wide plate is a little stiffer than a beam)", lambda: close_to(result_minmax(s, "UY")["min"], -P * Ls ** 3 / (3 * E * I), 3.0))
    T("shell: nearest-node probe; interpolated probe refuses", lambda: (probe(s, "UY", (Ls, 0, -Ws / 2), mode="nearest")["value"], _refuses(lambda: probe(s, "UY", (Ls, 0, -Ws / 2)))))
    T("shell: reaction on the fixed edge: F = +P (0.1 %), |M| = P L (1 %)", lambda: (lambda q: (q["F"], q["M_origin"], close_to(q["F"][1], P, 0.1), close_to(math.sqrt(sum(c * c for c in q["M_origin"])), math.hypot(P * Ls * 1e-3, P * Ws / 2 * 1e-3), 1.0)))(reactions(s, r[3])))
    T("shell: |SX| on the top face at mid span = M c / I (3 %)", lambda: close_to(abs(probe(s, "SX", (Ls / 2, 0, -Ws / 2), mode="nearest")["value"]), P * (Ls / 2) * (th / 2) / I, 3.0))
    T("shell: save, close", lambda: (save(doc), close(doc)))


# =========================================================================== edges, vertices, per item, cylindrical restraint, unload
if want("misc"):
    a, L, E, nu, F = 10.0, 50.0, 100000.0, 0.25, 800.0
    doc = T("misc: block", lambda: block("misc", (0, a), (0, a), (0, L)))
    top_edges = lambda: find_edges(doc, lambda e: e["type"] == "line" and abs(e["p1"][2] - L) < 1e-6 and abs(e["p2"][2] - L) < 1e-6)
    vert = lambda p: (lambda v: v[0] if len(v) == 1 else 1 / 0)([v for v in casts(bodies(doc)[0].GetVertices(), "IVertex") if near([c * 1e3 for c in v.GetPoint()], p, 1e-6)])
    def edges_total():
        s = new_study(doc, "edges total", results_dir=RES); material_custom(s, E, nu, 5000, 200)
        fix(s, PF(doc, 2, 0)); assert len(top_edges()) == 4
        force(s, top_edges(), (0, 0, F)); mesh(s, size=2.5); run(s)
        return close_to(reactions(s, PF(doc, 2, 0))["F"][2], -F, 0.1), close_to(probe(s, "SZ", (5, 5, L / 2))["value"], F / (a * a), 1.0)
    T("misc: force on 4 EDGES, total: reaction = -F (0.1 %), SZ mid = F/A (1 %)", edges_total)
    def edges_each():
        s = new_study(doc, "edges each", results_dir=RES); material_custom(s, E, nu, 5000, 200)
        fix(s, PF(doc, 2, 0)); force(s, top_edges(), (0, 0, F), per_item=True); mesh(s, size=2.5); run(s)
        return close_to(reactions(s, PF(doc, 2, 0))["F"][2], -4 * F, 0.1), equilibrium(s)["ok"] or 1 / 0
    T("misc: force on 4 edges, per_item: reaction = -4F (0.1 %), equilibrium", edges_each)
    def faces_total():
        s = new_study(doc, "faces", results_dir=RES); material_custom(s, E, nu, 5000, 200)
        fix(s, PF(doc, 2, 0))
        # two side faces of different area cannot be made here (all equal) -> total split in two halves
        force(s, [PF(doc, 0, 0), PF(doc, 0, a)], (0, 0, F)); mesh(s, size=2.5); run(s)
        r1 = reactions(s, PF(doc, 2, 0))["F"][2]
        d = duplicate_study(s, "faces each", with_mesh=True)
        for l in study_loads(d):
            if l["kind"] == "force":
                set_load_value(d, l["obj"], (0, 0, F))
        run(d)
        return close_to(r1, -F, 0.1), close_to(reactions(d, PF(doc, 2, 0))["F"][2], -2 * F, 0.1)
    T("misc: force on 2 FACES total = F; set_load_value on both loads -> 2F (0.1 %)", faces_total)
    def vertex():
        s = new_study(doc, "vertex", results_dir=RES); material_custom(s, E, nu, 5000, 200)
        fix(s, PF(doc, 2, 0), "roller")                               # UZ = 0 on the base
        fix(s, vert((0, 0, 0)))                                       # all three at one corner
        restrain(s, vert((a, 0, 0)), d2=0.0)                          # UY = 0 at a second corner: no spin about Z
        normal_force(s, PF(doc, 2, L), -F); mesh(s, size=2.5); run(s)
        return (close_to(probe(s, "UZ", (5, 5, L))["value"], F * L / (a * a * E), 0.05), close_to(probe(s, "UX", (a, a, L / 2))["value"], -nu * F / (a * a * E) * a, 0.1),
                close_to(probe(s, "SZ", (5, 5, 10))["value"], F / (a * a), 0.05), equilibrium(s)["ok"] or 1 / 0)
    T("misc: fixtures on VERTICES (fixed + reference UY) + roller: free Poisson contraction (0.1 %)", vertex)
    def edge_fix():
        s = new_study(doc, "edge", results_dir=RES); material_custom(s, E, nu, 5000, 200)
        fix(s, PF(doc, 2, 0), "roller")
        e = find_edges(doc, lambda e: e["type"] == "line" and near(e["mid"], (0, a / 2, 0), 1e-6))[0]
        restrain(s, e, d1=0.0)                                         # UX = 0 along the edge x = 0
        restrain(s, vert((0, 0, 0)), d2=0.0)
        normal_force(s, PF(doc, 2, L), -F); mesh(s, size=2.5); run(s)
        return close_to(probe(s, "UZ", (5, 5, L))["value"], F * L / (a * a * E), 0.05), close_to(probe(s, "UX", (a, a / 2, L / 2))["value"], -nu * F / (a * a * E) * a, 0.1)
    T("misc: reference restraint on an EDGE (UX) + vertex (UY) + roller (0.1 %)", edge_fix)
    T("misc: save, close", lambda: (save(doc), close(doc)))

    # 'On cylindrical faces' restraint on the quarter ring of the cylinder group
    ri, ro, Lc, Ec, nuc, p = 20.0, 40.0, 30.0, 200000.0, 0.3, 50.0
    def ring():
        doc = new_part(); sk = Sketch(doc, "Front Plane")
        sk.line(ri, 0, ro, 0); sk.arc(0, 0, ro, 0, 0, ro, ccw=True); sk.line(0, ro, 0, ri); sk.arc(0, 0, 0, ri, ri, 0, ccw=False)
        extrude(doc, sk.close(), Lc); save_as(doc, os.path.join(OUT, "ring.SLDPRT")); return doc
    doc = T("misc: quarter ring", ring)
    def cyl_restraint():
        s = new_study(doc, "press fit", results_dir=RES); material_custom(s, Ec, nuc, 7850, 400)
        fix(s, PF(doc, 0, 0), "symmetry"); fix(s, PF(doc, 1, 0), "symmetry"); fix(s, PF(doc, 2, 0), "roller")
        d = 0.01
        restrain(s, find_faces(doc, lambda f: is_cyl(f, ri)), d1=d, kind="cylindrical")      # bore pushed outward by d
        mesh(s, size=2.5); run(s)
        # Lame with prescribed bore displacement, plane stress, free OD: u(ri) = p ri/E (k2 + nu)
        k2 = (ro * ro + ri * ri) / (ro * ro - ri * ri)
        pe = d * Ec / (ri * (k2 + nuc))
        q = (ri * math.cos(0.5), ri * math.sin(0.5), Lc / 2)
        ur = probe(s, "UX", q)["value"] * math.cos(0.5) + probe(s, "UY", q)["value"] * math.sin(0.5)
        return close_to(ur, d, 0.1), close_to(probe(s, "P3", q)["value"], -pe, 2.0), close_to(probe(s, "P1", q)["value"], pe * k2, 1.5)
    T("misc: restrain kind='cylindrical' radial +0.01 mm on the bore: u_r (0.1 %), P3 = -p_eq (2 %), hoop (1.5 %)", cyl_restraint)
    T("misc: save, close ring", lambda: (save(doc), close(doc)))
    def unload():
        r1 = sim_unload(); a1 = sim_loaded()
        r2 = sim_load(); a2 = sim_loaded()
        assert a1 is False and a2 is True, (r1, a1, r2, a2)
        return r1, a1, r2, a2
    T("misc: sim_unload / sim_load", unload)


# =========================================================================== mesher defaults, run() equilibrium flag, plane names
if want("mesher"):
    E, nu, P = 200000.0, 0.3, 500.0
    def part():
        doc = new_part(); sk = Sketch(doc, "Front Plane"); sk.rect(0, -20, 200, 20); sk.circle(100, 0, 6); sk.circle(40, 0, 1.5)
        extrude(doc, sk.close(), 12); save_as(doc, os.path.join(OUT, "mesher.SLDPRT")); return doc
    doc = T("mesher: plate with two holes", part)
    s = T("mesher: study", lambda: new_study(doc, "defaults", results_dir=RES))
    def defaults():
        std, cur, bl = mesh_defaults(s), mesh_defaults(s, "curvature"), mesh_defaults(s, "blended")
        assert std == mesh_defaults(s, "standard") and abs(std[1] / std[0] - 0.05) < 1e-9, std
        assert abs(cur[0] / std[0] - 2) < 1e-6 and abs(cur[1] / cur[0] - 0.2) < 1e-6, (std, cur)       # measured ratios
        assert abs(bl[0] / std[0] - 2) < 1e-6 and 0.04 * bl[0] < bl[1] <= bl[0], (std, bl)
        return std, cur, bl
    D = T("mesher: mesh_defaults per mesher: curvature max = 2 x std, min = max/5; blended max = 2 x std, min from geometry", defaults)
    def each():
        material_custom(s, E, nu, 7800, 250); fix(s, PF(doc, 0, 0)); force(s, PF(doc, 0, 200), (0, -P, 0))
        out = {}
        for m, key in (("standard", 0), ("curvature", 1), ("blended", 2)):
            mi = mesh(s, mesher=m)
            u = mi["used"]
            assert u["default"] and u["mesher"] == m and mi["mesher"] == m, mi
            a, b = (u["size"], u["tolerance"]) if m == "standard" else (u["max_size"], u["min_size"])
            assert abs(a - D[key][0]) < 1e-9 and abs(b - D[key][1]) < 1e-9, (m, u, D)
            r = run(s)
            assert r["equilibrium"]["ok"], r
            out[m] = (mi["nodes"], round(a, 4), round(b, 4), round(result_minmax(s, "UY")["min"], 5))
        assert len({v[0] for v in out.values()}) == 3, out                 # three different meshes
        uy = [v[3] for v in out.values()]
        assert max(uy) - min(uy) < 0.01 * abs(min(uy)), uy                 # ...and the same result within 1 %
        return out
    T("mesher: mesh(mesher=..., size=None) uses each mesher's own default; run() reports equilibrium; tip UY agrees within 1 %", each)
    def minsize():
        a = mesh(s, mesher="curvature", size=8, min_size=8)
        b = mesh(s, mesher="curvature", size=8, min_size=0.4)
        c = mesh(s, mesher="curvature", size=8)                            # default min = 5 % of size = 0.4
        assert b["nodes"] > 1.5 * a["nodes"] and c["nodes"] == b["nodes"], (a["nodes"], b["nodes"], c["nodes"])
        assert abs(b["min_size"] - 0.4) < 1e-9 and abs(b["used"]["min_size"] - 0.4) < 1e-9 and not b["used"]["default"]
        return a["nodes"], b["nodes"]
    T("mesher: curvature min_size changes the mesh (third argument of CreateMesh)", minsize)
    def flag():
        mesh(s, mesher="standard"); r0 = run(s)
        keep = s.loads[0]["F"]
        s.loads[0]["F"] = (0.0, -2 * P, 0.0)                               # pretend twice the load was applied
        try:
            msg = _refuses(lambda: run(s))
            r = run(s, check=False)
            assert r["equilibrium"]["ok"] is False and "NOT in equilibrium" in r["warning"], r
        finally:
            s.loads[0]["F"] = keep
        g = get_study(doc, "defaults")
        return r0["equilibrium"], msg, r["equilibrium"]["force_error"], run(g)["equilibrium"]
    T("mesher: run() raises when reactions do not balance the recorded loads; check=False flags; existing study -> None", flag)
    T("mesher: study name with '.' is refused clearly", lambda: _refuses(lambda: new_study(doc, "size 2.5", results_dir=RES)))
    def planes():
        for old, new in (("Front Plane", "Face"), ("Top Plane", "Dessus"), ("Right Plane", "Droite")):
            feature(doc, old).Name = new
        s2 = new_study(doc, "localized", results_dir=RES)
        material_custom(s2, E, nu, 7800, 250)
        restrain(s2, PF(doc, 0, 0), "Front Plane", d1=0, d2=0, d3=0)
        force(s2, PF(doc, 0, 200), (0, -P, 0))                              # ref='Front Plane' does not exist by name
        gravity(s2, (0, 0, 0.001))
        mesh(s2, mesher="standard"); r = run(s2)
        return close_to(reactions(s2, PF(doc, 0, 0))["F"][1], P, 0.01), r["equilibrium"]
    T("mesher: ref='Front Plane' on a template with localized plane names (resolved by order)", planes)
    T("mesher: save, close", lambda: (save(doc), close(doc)))


# =========================================================================== sheet-metal part as a shell, shell_stress
if want("smshell"):
    import numpy as np
    t, L, Wd, Fx, Fy = 3.0, 200.0, 30.0, 600.0, 10.0
    def part():
        from swx_sm import base_flange
        doc = new_part(); sk = Sketch(doc, "Top Plane"); sk.rect(0, 0, L, Wd); base_flange(doc, sk.close(), t, 1.0)
        b = bbox(doc); assert near(b[1][0] - b[0][0], L, 1e-6) and near(b[1][1] - b[0][1], t, 1e-6), b
        save_as(doc, os.path.join(OUT, "smshell.SLDPRT")); return doc
    doc = T("smshell: sheet-metal strip (base flange)", part)
    PFx = lambda x: find_faces(doc, lambda f: is_plane(f, 0, x))
    def trap():
        s = new_study(doc, "trap", results_dir=RES)
        assert len(shells(s)) == 1 and len(solid_bodies(s)) == 1 and abs(shells(s)[0]["thickness"] - t) < 1e-9
        sh = shells(s)[0]["obj"]
        lib = os.path.join(swx_sim.SW_DIR, "lang", "english", "sldmaterials", "solidworks materials.sldmat")
        sh.ShellBeginEdit(); ok = sh.SetLibraryMaterial(lib, "Plain Carbon Steel"); e = sh.ShellEndEdit()
        assert ok and not e
        fix(s, PFx(0)); force(s, PFx(L), (Fx, -Fy, 0)); mesh(s, mesher="standard")
        msg = _refuses(lambda: run(s))
        return shell_props(s)[0]["name"], msg
    T("smshell: TRAP - material on the shell only: every run fails (error 24, DOF = 0)", trap)
    s = T("smshell: study", lambda: new_study(doc, "bend", results_dir=RES))
    def setup():
        pr = shell_material_library(s, "Plain Carbon Steel")
        assert pr[0]["name"] == "Plain Carbon Steel" and abs(pr[0]["E"] - 210000) < 1 and abs(pr[0]["thickness"] - t) < 1e-9, pr
        assert material_props(s, 0)["name"] == "Plain Carbon Steel"          # the solid body got it too
        fix(s, PFx(0)); force(s, PFx(L), (Fx, -Fy, 0))
        mi = mesh(s, mesher="standard"); return pr[0]["yield"], mi["used"], run(s)
    T("smshell: shell_material_library (shell + solid body), shell_props, mesh, run", setup)
    zmid = lambda: sum(bbox(doc)[k][2] for k in (0, 1)) / 2
    I = Wd * t ** 3 / 12
    def sx():
        d = shell_stress(s, "SX", (L / 2, 0, zmid()))
        x = d["at"][0]
        bend, memb = Fy * (L - x) * (t / 2) / I, Fx / (Wd * t)
        tab = float(nodal(s, "SX")[swx_sim._index(s)[d["node"]]])
        assert abs(d["top"] - tab) < 1e-6 * abs(tab), (d, tab)              # the result table is the TOP face
        assert abs(d["top"] - (d["membrane"] + d["bending"])) < 1e-9 and abs(d["bottom"] - (d["membrane"] - d["bending"])) < 1e-9
        return d, close_to(abs(d["bending"]), bend, 1.0), close_to(d["membrane"], memb, 0.5), close_to(shell_stress(s, "SX", d["node"])["bottom"], memb - math.copysign(bend, d["bending"]), 1.0)
    T("smshell: shell_stress SX at mid span: bending = M c / I (1 %), membrane = F / A (0.5 %), top = table value", sx)
    def comps():
        out = {}
        for c in ("SX", "SY", "SZ", "TXY", "TXZ", "TYZ", "VON", "P1", "P3"):
            a = shell_stress(s, c)
            tb = nodal(s, c)
            assert set(a) == {"top", "bottom", "membrane", "bending"} and len(a["top"]) == len(tb)
            scale = max(1.0, float(np.abs(tb).max()))
            out[c] = float(np.nanmax(np.abs(a["top"] - tb))) / scale
            assert out[c] < 1e-3, (c, out[c])
        d = shell_stress(s, "VON", (L / 2, 0, zmid()))
        return out, close_to(d["membrane"], Fx / (Wd * t), 0.5), close_to(d["bending"], Fy * (L - d["at"][0]) * (t / 2) / I, 1.0)
    T("smshell: every component of the TOP face equals the result table at all nodes (tensor column order); VON of the membrane / bending tensors", comps)
    T("smshell: reactions on the fixed face = -(applied)", lambda: (lambda r: (r["F"], close_to(r["F"][0], -Fx, 0.01), close_to(r["F"][1], Fy, 0.01)))(reactions(s, PFx(0))))
    T("smshell: save, close", lambda: (save(doc), close(doc)))


# =========================================================================== solid + surface body across a 1 mm gap: bonded set, clearance
if want("gap"):
    P = 100.0
    def part():
        doc = new_part()
        sk = Sketch(doc, "Front Plane"); sk.rect(-30, -6, 30, 0); extrude(doc, sk.close(), 60, midplane=True)     # plate y = -6..0
        pl = offset_plane(doc, "Top Plane", 1.0)
        sk = Sketch(doc, pl if isinstance(pl, str) else pl.Name); sk.circle(0, 0, 12); n = sk.close()
        select(doc, n, "SKETCH")                                                                                   # tube y = 1..51, a surface
        doc.FeatureManager.FeatureExtruRefSurface3(True, False, 0, 0.0, 0, 0, 0.05, 0.0, False, False, False, False, 0.0, 0.0,
                                                   False, False, False, False, False, False, False, False)
        ys = sorted(round(e["p1"][1], 6) for e in edges(doc, "surface"))
        assert len(bodies(doc, "surface")) == 1 and ys == [1.0, 51.0] and len(edges(doc)) == 12, ys
        assert len(find_edges(doc, lambda e: e["type"] == "circle", kind="all")) == 2 and edges(doc, "surface")[0]["body"]
        save_as(doc, os.path.join(OUT, "gap.SLDPRT")); return doc
    doc = T("gap: plate + surface tube 1 mm above it; edges(doc, 'surface')", part)
    def setup(name, how):
        s = new_study(doc, name, results_dir=RES)
        assert len(shells(s)) == 1 and len(solid_bodies(s)) == 1
        shell_define(s, 2.0, 200000, 0.3, 7800, 250)
        _refuses(lambda: material_props(s, 0))                              # mixed study: the solid is NOT touched by shell_define
        material_custom(s, 200000, 0.3, 7800, 250)
        E = edges(doc, "surface")
        top = [e for e in E if abs(e["p1"][1] - 51) < 1e-6]; bot = [e for e in E if abs(e["p1"][1] - 1) < 1e-6]
        fix(s, top)
        if how == "set":
            contact_set(s, bot, PF(doc, 1, 0), "bonded")
        if how == "clearance":
            g0 = global_clearance(s); g1 = global_clearance(s, 1.5)
            assert g0["include"] and g0["gap"] < 0.1 and abs(g1["gap"] - 1.5) < 1e-9, (g0, g1)
        force(s, PF(doc, 1, -6), (30, -P, 0))
        mesh(s, mesher="standard")
        return s, top
    def unbonded():
        s, top = setup("gap none", None)
        return _refuses(lambda: run(s))
    T("gap: default global interaction does NOT bond across the gap -> rigid-body motion, run() raises", unbonded)
    def bonded(name, how):
        s, top = setup(name, how)
        r = run(s); q = reactions(s, top)                                   # a closed circular edge of a surface body
        assert r["equilibrium"]["ok"] and q["nodes"] > 20, (r, q)
        return (close_to(q["F"][1], P, 0.01), close_to(q["F"][0], -30, 0.01), close_to(q["M_origin"][2], -30 * 0.006, 1.0), result_minmax(s, "URES")["max"])
    a = T("gap: contact_set(bonded, shell edge -> face): reaction on the fixed surface edge = load (0.01 %), moment", lambda: bonded("gap set", "set"))
    b = T("gap: global_clearance(1.5 mm): same reactions", lambda: bonded("gap clearance", "clearance"))
    T("gap: both ways give the same displacement (0.1 %)", lambda: close_to(a[3], b[3], 0.1))
    T("gap: save, close", lambda: (save(doc), close(doc)))


# ================================================================ frequency, thermal, buckling, symmetry
# Every reference number is a closed form computed here.
IN_, LBF_, PSI_, LBIN3_ = 25.4, 4.4482216152605, 6.894757293168e-3, 27679.9047
_mean = lambda v: sum(x[2] for x in v) / len(v)

if want("freq"):
    def f13():                                              # bar 50 x 0.9 x 0.9 in fixed at one end
        doc = block("v_freq13", (0, 22.86), (0, 22.86), (0, 1270.0))
        s = new_study(doc, "f", results_dir=RES, kind="frequency")
        assert s.kind == "frequency"
        material_custom(s, 3e7 * PSI_, 0.3, 0.2835 * LBIN3_)
        fix(s, PF(doc, 2, 0)); frequency_options(s, modes=6)
        mesh(s, mesher="standard"); r = run(s)
        f = frequencies(s); mp = mass_participation(s); ms = mode_shape(s, 1)
        assert len(f) == 6 and not f[0]["rigid"] and abs(f[0]["rad_s"] - 2 * math.pi * f[0]["hz"]) < 1e-3 * f[0]["rad_s"], f
        assert mp[-1]["mode"] == "sum" and 0.5 < mp[-1]["x"] < 1.0 and mp[-1]["z"] < 0.01, mp[-1]
        assert abs(ms["max_at"][2] - 1270.0) < 1.0 and ms["main_axis"] in ("X", "Y"), ms
        c = 0.02286 / math.sqrt(12) * math.sqrt(3e7 * PSI_ * 1e6 / (0.2835 * LBIN3_)) / (2 * math.pi * 1.27 ** 2)      # Euler-Bernoulli
        out = [close_to(f[i]["hz"], lam ** 2 * c, 1.0, "mode %d" % (i + 1)) for i, lam in ((0, 1.87510), (2, 4.69409), (4, 7.85476))]
        save(doc); close(doc); return out
    T("freq: cantilever bar, modes 1/3/5 against beam theory (1 %), mass participation, mode shape", f13)
    def f14():                                              # free ring, planar face constrained normal -> 3 rigid body modes
        doc = new_part(); sk = Sketch(doc, "Front Plane"); sk.circle(0, 0, 508.0); sk.circle(0, 0, 457.2)
        extrude(doc, sk.close(), 50.8); save_as(doc, os.path.join(OUT, "v_freq14.SLDPRT"))
        s = new_study(doc, "f", results_dir=RES, kind="frequency"); material_library(s, "Alloy Steel")
        fix(s, PF(doc, 2, 0), "roller"); frequency_options(s, modes=6)
        mesh(s, mesher="standard"); run(s); f = frequencies(s)
        assert [m["rigid"] for m in f] == [True, True, True, False, False, False], f
        m = material_props(s, 0); R_, h_ = 0.4826, 0.0508                            # mean radius, radial thickness (m)
        c = h_ / math.sqrt(12) * math.sqrt(m["E"] * 1e6 / m["density"]) / (2 * math.pi * R_ ** 2)
        out = [close_to(f[i]["hz"], n * (n * n - 1) / math.sqrt(n * n + 1) * c, 2.0, "in-plane ring mode n = %d" % n) for i, n in ((3, 2), (5, 3))]
        save(doc); close(doc); return out
    T("freq: ring with 3 rigid-body modes (0 Hz), modes 4 / 6 against thin-ring theory (2 %)", f14)
    restart_sw(max_gb=3) and sim_load()

if want("thermal"):
    def t10():                                              # rod 10 x 1 x 1 m, 1000 C at one end, radiation to 10 C at the other
        doc = block("v_thermal10", (0, 1000.0), (0, 1000.0), (0, 10000.0))
        s = new_study(doc, "t", results_dir=RES, kind="thermal"); material_custom(s, conductivity=45.0)
        temperature(s, PF(doc, 2, 0), 1000.0); radiation(s, PF(doc, 2, 10000.0), 1.0, 10.0, 1.0)
        mesh(s, mesher="standard", size=400.0); run(s)
        hin = heat_power_through(s, PF(doc, 2, 0)); hout = heat_power_through(s, PF(doc, 2, 10000.0))
        lo, hi = 10.0, 1000.0                                # k (1000 - T) / L = sigma (T^4 - T_amb^4), by bisection
        for _ in range(60):
            Te = (lo + hi) / 2
            lo, hi = (lo, Te) if 5.670e-8 * ((Te + 273.15) ** 4 - 283.15 ** 4) > 45.0 * (1000.0 - Te) / 10.0 else (Te, hi)
        Q = 45.0 * (1000.0 - Te) / 10.0
        out = (close_to(_mean(values_on(s, "TEMP", PF(doc, 2, 10000.0))), Te, 0.5, "T radiating end"), close_to(hin["net"], Q, 0.5, "heat in"),
               close_to(-hout["net"], Q, 0.5, "heat out"), close_to(_mean(values_on(s, "HFLUXZ", PF(doc, 2, 0))), Q, 0.5, "flux W/m2"))
        save(doc); close(doc); return out
    T("thermal: conduction + radiation: end temperature and heat power in = out against the heat balance (0.5 %)", t10)
    def t8():                                               # fin 1 x 1 x 8 in, root 100 F, convection to 0 F, insulated tip
        doc = block("v_thermal8", (0, 25.4), (0, 25.4), (0, 203.2))
        s = new_study(doc, "t", results_dir=RES, kind="thermal")
        k = 0.000579 * 1055.05585262 / (0.0254 * 5 / 9); h = 1.929e-6 * 1055.05585262 / (0.0254 ** 2 * 5 / 9)
        material_custom(s, conductivity=k); FtoC = lambda f: (f - 32) * 5 / 9
        temperature(s, PF(doc, 2, 0), FtoC(100.0))
        convection(s, [PF(doc, 0, 0), PF(doc, 0, 25.4), PF(doc, 1, 0), PF(doc, 1, 25.4)], h, FtoC(0.0))
        mesh(s, mesher="standard", size=10.16); run(s)
        tip = _mean(values_on(s, "TEMP", PF(doc, 2, 203.2))) * 9 / 5 + 32
        m = math.sqrt(h * 4 * 0.0254 / (k * 0.0254 ** 2))
        out = close_to(tip, 100 / math.cosh(m * 0.2032), 0.2, "vs 1/cosh(mL)")
        save(doc); close(doc); return out
    T("thermal: fin tip temperature = 100 F / cosh(mL) (0.2 %)", t8)
    def t7():                                               # slab 62.8 cm, 50 C, both faces suddenly 550 C, t = 5 s
        doc = block("v_thermal7", (0, 628.0), (0, 10.0), (0, 10.0))
        s = new_study(doc, "t", results_dir=RES, kind="thermal")
        material_custom(s, conductivity=46.4, density=23.2, specific_heat=1000.0)
        thermal_options(s, transient=True, total_time=5.0, time_step=0.05)
        temperature(s, bodies(doc)[0], 50.0, initial=True); temperature(s, [PF(doc, 0, 0), PF(doc, 0, 628.0)], 550.0)
        mesh(s, mesher="standard", size=10.0); r = run(s); n = steps(s)
        assert n == 100 and abs(times(s)[-1] - 5.0) < 1e-9, (n, times(s)[-3:])
        T5 = probe(s, "TEMP", (157.0, 5.0, 5.0), step=n)["value"]; T1 = probe(s, "TEMP", (157.0, 5.0, 5.0), step=20)["value"]
        assert 50.0 <= T1 < T5, (T1, T5)
        a_ = 46.4 / (23.2 * 1000.0)                          # diffusivity; Fourier series of a slab 0.628 m thick
        th = 550.0 - 500.0 * sum(4 / (math.pi * k) * math.sin(k * math.pi * 0.157 / 0.628) * math.exp(-a_ * (k * math.pi / 0.628) ** 2 * 5.0) for k in range(1, 60, 2))
        out = close_to(T5, th, 1.0, "T(x = 15.7 cm, 5 s) vs the Fourier series")
        save(doc); close(doc); return out
    T("thermal: transient slab, T at x = 15.7 cm after 5 s against the Fourier series (1 %), 100 steps", t7)
    def t17():                                              # free thermal expansion, dT = 100 F, alpha = 6.5e-6 /F
        doc = block("v_static17", (0, 25.4), (0, 25.4), (0, 50.8))
        s = new_study(doc, "ts", results_dir=RES); material_custom(s, 3e7 * PSI_, 0.25, 7850, alpha=6.5e-6 * 1.8)
        for ax in (0, 1, 2):
            fix(s, PF(doc, ax, 0), "roller")
        thermal_load(s, zero_strain=0.0); temperature(s, bodies(doc)[0], 100 / 1.8)
        mesh(s, mesher="standard"); run(s)
        out = (close_to(probe(s, "UZ", (12.7, 12.7, 50.8))["value"] / IN_, 6.5e-6 * 100 * 2, 0.1), close_to(probe(s, "UZ", (12.7, 12.7, 25.4))["value"] / IN_, 6.5e-6 * 100 * 1, 0.1),
               result_minmax(s, "VON")["max"] < 1e-3)
        assert out[2]
        save(doc); close(doc); return out
    T("thermal: thermal expansion of a free block, UZ = alpha dT L (0.1 %), no stress", t17)
    restart_sw(max_gb=3) and sim_load()

if want("buckling"):
    def b3():                                               # column 50 x 1 x 1 in, fixed-free, 1 lb
        doc = block("v_buckling3", (0, 25.4), (0, 25.4), (0, 1270.0))
        s = new_study(doc, "b", results_dir=RES, kind="buckling"); material_custom(s, 3e7 * PSI_, 0.0, 7850)
        fix(s, PF(doc, 2, 0)); force(s, PF(doc, 2, 1270.0), (0, 0, -1 * LBF_)); frequency_options(s, modes=2)
        mesh(s, mesher="standard"); run(s); bf = buckling_factors(s)
        out = close_to(bf[0], math.pi ** 2 * 3e7 * (1 / 12) / (4 * 50 ** 2), 0.5, "vs Euler")
        save(doc); close(doc); return out
    T("buckling: fixed-free column, load factor = Euler (0.5 %)", b3)

if want("symm"):
    def s1():                                               # simply supported plate 40 x 40 x 1 in, quarter model, shell
        doc = new_part(); sk = Sketch(doc, "Top Plane"); sk.rect(-508.0, -508.0, 0, 0); n = sk.close()
        select(doc, n, "SKETCH"); doc.InsertPlanarRefSurface()
        save_as(doc, os.path.join(OUT, "v_static1.SLDPRT"))
        E = edges(doc, "surface"); assert len(E) == 4, len(E)
        zs = sorted({round(c, 3) for e in E for c in (e["p1"][2], e["p2"][2])}); zo = [z for z in zs if abs(z) > 1][0]     # outer z (+-508)
        on = lambda ax, v: [e for e in E if abs(e["p1"][ax] - v) < 1e-6 and abs(e["p2"][ax] - v) < 1e-6]
        s = new_study(doc, "q", mesh_type="shell", results_dir=RES); shell_define(s, 25.4, 3e7 * PSI_, 0.3, 7850)
        restrain(s, on(0, -508.0) + on(2, zo), "Front Plane", d2=0.0)                    # simply supported outer edges
        restrain(s, on(0, 0.0), "Front Plane", d1=0.0, rot=(None, 0.0, 0.0))            # symmetry plane X = 0
        restrain(s, on(2, 0.0), "Front Plane", d3=0.0, rot=(0.0, 0.0, None))            # symmetry plane Z = 0
        pressure(s, faces(doc, "surface"), 1 * PSI_)
        mesh(s, mesher="standard", size=20.32); r = run(s, check=False)
        R = reactions(s)["model_F"]
        D_ = 3e7 * 1.0 ** 3 / (12 * (1 - 0.3 ** 2))                                     # Navier series, thin plate, q = 1 psi, a = 40 in
        w = 16 * 40.0 ** 4 / (math.pi ** 6 * D_) * sum(math.sin(m * math.pi / 2) * math.sin(n * math.pi / 2) / (m * n * (m * m + n * n) ** 2) for m in range(1, 40, 2) for n in range(1, 40, 2))
        out = (close_to(abs(probe(s, "UY", (0, 0, 0), mode="nearest")["value"]) / IN_, w, 1.0, "centre deflection vs plate theory"),
               close_to(abs(R[1]), 1 * PSI_ * 508 * 508, 0.1, "reaction = QUARTER of the load"))
        save(doc); close(doc); return out
    T("symm: quarter plate (shell, symmetry = translation + 2 rotations held), centre deflection against plate theory (1 %)", s1)
    def conn():                                             # spring connector and elastic support against F / k
        doc = new_part()
        sk = Sketch(doc, "Front Plane"); sk.rect(-20, -20, 20, 20); extrude(doc, sk.close(), 10)
        sk = Sketch(doc, "Front Plane"); sk.rect(30, -20, 70, 20); extrude(doc, sk.close(), 10, merge=False)
        save_as(doc, os.path.join(OUT, "v_conn.SLDPRT")); assert len(bodies(doc)) == 2
        s = new_study(doc, "spring", results_dir=RES); material_library(s, "Alloy Steel"); global_contact(s, "free")
        spring(s, PF(doc, 0, 20.0), PF(doc, 0, 30.0), k_normal=1e6, k_shear=1e6)
        fix(s, PF(doc, 0, -20.0))
        for f in find_faces(doc, lambda f: (is_plane(f, 1, -20.0) or is_plane(f, 2, 0.0)) and f["box"][0][0] > 25):
            fix(s, f, "roller")
        force(s, PF(doc, 0, 70.0), (100, 0, 0)); mesh(s, size=5); run(s)
        a = close_to(probe(s, "UX", (50, 0, 5))["value"], 0.1, 1.0, "spring: 100 N / 1e6 N/m")
        s = new_study(doc, "elastic", results_dir=RES); material_library(s, "Alloy Steel"); global_contact(s, "free")
        left = find_faces(doc, lambda f: f["type"] == "plane" and f["box"][1][0] < 25)
        elastic_support(s, [f for f in left if is_plane(f, 2, 0.0)], k_normal=1e9)
        for f in [f for f in left if is_plane(f, 0, -20.0) or is_plane(f, 1, -20.0)]:
            fix(s, f, "roller")
        fix(s, PF(doc, 0, 70.0)); force(s, [f for f in left if is_plane(f, 2, 10.0)], (0, 0, -160)); mesh(s, size=5); run(s)
        b = close_to(probe(s, "UZ", (10, 10, 0))["value"], -160 / (1e9 * 0.04 * 0.04) * 1e3, 1.0, "elastic support: p / k")
        save(doc); close(doc); return a, b
    T("symm: spring connector (total stiffness) and elastic support (distributed stiffness) give F / k (1 %)", conn)

# =========================================================================== beams: fixtures, loads
if want("beams"):
    def _bar(doc, plane, at, b, h, length):
        sk = Sketch(doc, plane); x, y = sk.to_sketch(*at); sk.rect(x - b / 2, y - h / 2, x + b / 2, y + h / 2)
        return extrude(doc, sk.close(), length, merge=False)

    def _tip(s, comp, p):
        import numpy as np
        _, xyz = nodes(s)
        return float(nodal(s, comp)[((xyz - np.array(p)) ** 2).sum(axis=1).argmin()])

    def bcant():                                            # b20 x h30 x 1000, E 2e5: uniform, end force, moment
        L, b, h, E = 1000.0, 20.0, 30.0, 2e5
        I, sh = b * h ** 3 / 12, 1 / (E / 2.6 * b * h)
        doc = new_part(); _bar(doc, "Right Plane", (0, 0, 0), b, h, L)
        save_as(doc, os.path.join(OUT, "beams_c.SLDPRT"))
        n = bodies(doc)[0].Name
        k1, k2 = [beam_end_block(doc, find_faces(doc, lambda f: is_plane(f, 0, x) and f["area"] < 601)[0]) for x in (0, L)]
        assert len(bodies(doc)) == 3

        def go(name, load):
            s = new_study(doc, name, results_dir=RES, solver=1)
            to_beam(s, n); beam_joints(s); beam_end_fix(s, k1); beam_end_stiff(s, k2)
            beam_define(s, E=E, nu=0.3, density=7850, yield_strength=250, shear=1)
            load(s); mesh(s, size=20, mesher="standard"); r = run(s)
            return s, r
        s, r = go("u", lambda s: beam_load(s, n, (0, -100, 0)))
        a = close_to(_tip(s, "UY", (L, 0, 0)), -(100 * L ** 3 / (8 * E * I) + 50 * L * sh), 1.0, "uniform load"); assert r["equilibrium"]["ok"], r
        s, r = go("e", lambda s: remote_load(s, beam_end_face(s, k2), (L, 0, 0), force_=(0, -100, 0), moment=(0, 0, 20)))
        c = close_to(_tip(s, "UY", (L, 0, 0)), -(100 * L ** 3 / (3 * E * I) + 100 * L * sh) + 20e3 * L ** 2 / (2 * E * I), 1.0, "end force + moment")
        s, r = go("m", lambda s: beam_load(s, n, moment=(0, 0, 50)))
        d = close_to(_tip(s, "UY", (L, 0, 0)), 50e3 * L ** 2 / (3 * E * I), 1.0, "moment spread over the length")
        s, r = go("g", lambda s: gravity(s, (0, -9.81, 0)))
        assert r["equilibrium"] is None and "warning" not in r, r
        g = close_to(reactions(s)["model_F"][1], 7850 * b * h * L * 1e-9 * 9.81, 0.5, "weight")
        save(doc); close(doc); return a, c, d, g
    T("beams: cantilever fixed through a block: uniform load, end force + moment, spread moment (1 %), weight", bcant)

    def bframe():                                           # fixed portal 1000 x 1000, 20 x 20, 1000 N on the beam
        L = 1000.0
        doc = new_part()
        for at, pl in (((0, 0, 0), "Top Plane"), ((L, 0, 0), "Top Plane"), ((0, L, 0), "Right Plane")):
            _bar(doc, pl, at, 20, 20, L)
        save_as(doc, os.path.join(OUT, "beams_f.SLDPRT"))
        bx = {b.Name: b.GetBodyBox() for b in bodies(doc)}
        top = [q for q, v in bx.items() if v[1] > 0.5][0]
        ks = [beam_end_block(doc, find_faces(doc, lambda f: is_plane(f, 1, 0) and f["box"][0][0] < x < f["box"][1][0])[0]) for x in (0, L)]
        s = new_study(doc, "f", results_dir=RES, solver=1)
        to_beam(s, list(bx)); beam_joints(s)
        for k in ks:
            beam_end_fix(s, k)
        beam_define(s, E=2e5, nu=0.3, density=7850, yield_strength=250, shear=1)
        beam_load(s, top, (0, -1000, 0)); mesh(s, size=20, mesher="standard"); r = run(s)
        R = [reactions(s, beam_end_face(s, k))["F"] for k in ks]
        out = (close_to(abs(R[0][0]), 1000 / 12, 1.0, "thrust w L^2 / (4 h (k + 2))"), close_to(R[1][1], 500, 0.1, "vertical"),
               
               # beam_forces returns ONE of the beams, not always the same: its larger END moment is the corner's (column base: half of it)
               close_to(max(abs(x) for c in ("moment1", "moment2") for m in [beam_forces(s, top, c)] for x in (m[0][1], m[-1][2])), 1000 / 18, 1.0, "corner moment"))
        assert r["equilibrium"]["ok"], r
        save(doc); close(doc); return out
    T("beams: fixed portal frame: thrust and corner moment of the frame formula (1 %)", bframe)

print("\nFAILED:", [n for n, ok in res if not ok])
print("cleanup: removed %d result files" % cleanup_results(RES))
