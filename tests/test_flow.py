"""Tests of swx_flow (SOLIDWORKS Flow Simulation). Each check states its tolerance.
    python -u tests/test_flow.py
Needs SOLIDWORKS closed (the test starts it with the add-in and closes it again, restoring the add-in's
start-up flag) or already running WITH Flow Simulation loaded (then it is left open).
Disk: three small solves (about 10 MB each); every result folder is deleted as soon as it is read and
test_out/flow is removed at the end. Refuses to solve with less than swx_flow.MIN_FREE_GB free.

  A  laminar pipe built here, project created from the installed template: Hagen-Poiseuille by hand.
  B  the installed validation model '02 - Parallel plates' (stored project): theory u_max = 1.5 u_av,
     dP/dx = 3 mu u_av / h^2 (validations.pdf chapter 3).
"""
import sys, math, traceback, os, shutil, time
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from swx import *
from swx_flow import *
OUT = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "test_out", "flow")
shutil.rmtree(OUT, ignore_errors=True)
os.makedirs(OUT, exist_ok=True)
res = []


def T(name, fn):
    try:
        r = fn(); print("OK  ", name, "->", repr(r)[:300]); res.append((name, True)); return r
    except Exception as e:
        print("FAIL", name, "->", repr(e)[:500]); traceback.print_exc(limit=4); res.append((name, False)); return None


def close_to(got, exp, tol_pct, what=""):
    err = abs(got - exp) / abs(exp) * 100 if exp else abs(got)
    assert err <= tol_pct, "%s: got %.6g, expected %.6g, error %.3g %% > %s %%" % (what, got, exp, err, tol_pct)
    return "%.6g (exp %.6g, %.2g%%)" % (got, exp, err)


def _refuses(fn):
    try:
        fn()
    except SwxError as e:
        return "refused: " + str(e)[:60]
    raise AssertionError("should have raised SwxError")


def cleanup():
    for title, path, _ in open_docs():
        if not path or os.path.normcase(path).startswith(os.path.normcase(OUT)):
            try:
                app().ActivateDoc3(title, False, 0, 0); close(cast(app().ActiveDoc, "IModelDoc2"))
            except Exception as e:
                print("close:", title, e)


# ---- enums need no SOLIDWORKS
T("enums: parameter / BC / goal / marker numbers", lambda: (
    PT("Velocity") == 19 and PT("StaticPressure") == 24 and PT("InitialMeshLevel") == 7 and BC("InletVelocity") == 2
    and BC("StaticPressure") == 10 and BC("IdealWall") == 14 and GP("StaticPressure") == 3 and GP("XForce") == 10
    and MK("Pressure") == 0 and MK("Velocity") == 5 and MK("Temperature") == 3 or 1 / 0))
T("enums: unknown name is refused", lambda: _refuses(lambda: PT("NoSuchThing")))

FLAG = flow_startup()
MINE = sw_process() is None
print("start-up flag before:", FLAG, "| SOLIDWORKS running:", not MINE, "| free GB: %.2f" % free_gb())
F = T("flow_start: add-in loaded and licensed (not demo)", lambda: flow_start())
D, U, L = 0.010, 0.01, 0.200            # pipe bore, mean velocity, length (m): Re = 100
try:
    if F is None:
        raise SystemExit("Flow Simulation not available")

    # ------------------------------------------------------------ A: own pipe, created project
    def t_pipe():
        doc = new_part()
        s = Sketch(doc, "Front Plane"); s.circle(0, 0, 7); s.circle(0, 0, 5); extrude(doc, s.close(), L * 1e3)
        s = Sketch(doc, "Front Plane"); s.circle(0, 0, 7); extrude(doc, s.close(), 2, reverse=True, merge=False)
        pl = offset_plane(doc, "Front Plane", L * 1e3)
        s = Sketch(doc, pl.Name); s.circle(0, 0, 7); extrude(doc, s.close(), 2, merge=False)
        assert len(bodies(doc)) == 3, "tube + two lid bodies"
        save_as(doc, os.path.join(OUT, "pipe.SLDPRT"))
        return bbox(doc)
    T("A: pipe (bore 10, length 200 mm) with two lids as separate bodies", t_pipe)
    doc = active_doc()

    T("A: no project yet", lambda: (project_names() == [] and _refuses(project)) or 1 / 0)

    def t_new():
        pr = new_project("hp")
        i = project_info(pr)
        assert i["type"] == "internal" and i["fluids"] == ["Water"] and not i["heat_in_solids"], i
        d = i["domain"]
        assert abs(d[0] + 0.005) < 2e-4 and abs(d[1] - 0.005) < 2e-4 and abs(d[4]) < 5e-4 and abs(d[5] - L) < 5e-4, d
        return i["domain"], i["mesh_level"]
    T("A: new_project from the Internal Water template; domain reset to the fluid volume", t_new)
    pr = project()

    def t_features():
        fs = faces(doc)
        inl = [f for f in fs if f["type"] == "plane" and abs(f["point"][2]) < 1e-6 and f["area"] > 150][0]
        out = [f for f in fs if f["type"] == "plane" and abs(f["point"][2] - L * 1e3) < 1e-6 and f["area"] > 150][0]
        add_bc(pr, "InletVelocity", inl, name="IN", Velocity=U)
        add_bc(pr, "StaticPressure", out, name="OUT", StaticPressure=101325.0)
        add_surface_goal(pr, "StaticPressure", inl, "av", name="p_in")
        add_surface_goal(pr, "Velocity", out, "max", name="v_max")
        add_surface_goal(pr, "VolumeFlow", out, name="Q_out")
        f = {x["name"]: x for x in features(pr)}
        assert f["IN"]["bc"] == "InletVelocity" and abs(f["IN"]["params"]["Velocity"] - U) < 1e-12, f["IN"]
        assert f["OUT"]["bc"] == "StaticPressure" and f["p_in"]["goal"] == "StaticPressureGoal" and f["p_in"]["calc"] == "av"
        assert f["v_max"]["calc"] == "max" and len(f["IN"]["refs"]) == 1
        return sorted(f)
    T("A: 2 boundary conditions + 3 surface goals created and read back", t_features)

    def t_source():
        bore = max((f for f in faces(doc) if f["type"] == "cylinder" and abs(f["radius"] - 5) < 1e-6), key=lambda f: f["area"])
        add_surface_source(pr, bore, name="q_flux", SpecificSurfaceHeatGenerationRate=1000.0)
        a = {x["name"]: x for x in features(pr)}["q_flux"]["params"]
        assert a["SurfaceSourceType"] == 1 and abs(a["SpecificSurfaceHeatGenerationRate"] - 1000) < 1e-9, a
        bore = max((f for f in faces(doc) if f["type"] == "cylinder" and abs(f["radius"] - 5) < 1e-6), key=lambda f: f["area"])
        add_surface_source(pr, bore, name="q_rate", HeatGenerationRate=5.0)
        b = {x["name"]: x for x in features(pr)}["q_rate"]["params"]
        assert b["SurfaceSourceType"] == 0 and abs(b["HeatGenerationRate"] - 5) < 1e-9, b
        _refuses(lambda: add_surface_source(pr, bore, HeatGenerationRate=5.0, SpecificSurfaceHeatGenerationRate=1.0))
        assert delete_flow_feature(pr, "q_flux") and delete_flow_feature(pr, "q_rate")
        assert len(features(pr)) == 5
        return a["SurfaceSourceType"], b["SurfaceSourceType"]
    T("A: surface heat source - the source type follows the value given (flux = 1, rate = 0)", t_source)

    def t_settings():
        assert mesh_level(pr, 4) == 4
        c = calc_options(pr, max_iterations=400)
        assert c["max_iterations"] == (True, 400), c
        ic = initial_conditions(pr)
        assert abs(ic["Temperature"] - 293.2) < 1e-9 and abs(ic["EnvironmentPressure"] - 101325) < 1e-6, ic
        return c
    T("A: mesh level 4, iteration limit, initial conditions", t_settings)

    info = T("A: solve (mesh + run) finishes, cells > 5000", lambda: (lambda r: r if r["ok"] and r["cells"] > 5000 else 1 / 0)(solve(pr, timeout=600)))
    MU = RHO = None

    def t_props():
        global MU, RHO
        MU = point_value(pr, "Laminar_Viscosity", 0, 0, 0.15); RHO = point_value(pr, "Density", 0, 0, 0.15)
        return close_to(MU, 1.0005e-3, 0.5, "water viscosity at 293.2 K"), close_to(RHO, 997.56, 0.1, "density")
    T("A: fluid properties read at a point (water 293.2 K)", t_props)

    def t_dpdx():
        pa, pb = point_value(pr, "Pressure", 0, 0, 0.10), point_value(pr, "Pressure", 0, 0, 0.18)
        return close_to((pa - pb) / 0.08, 32 * MU * U / D ** 2, 4.0, "dP/dx Hagen-Poiseuille (Pa/m)")
    T("A: developed pressure gradient = 32 mu u / D^2 within 4 % at mesh level 4", t_dpdx)

    def t_goals():
        g = goals(pr)
        assert set(g) == {"p_in", "v_max", "Q_out"}, list(g)
        dp_hp = 32 * MU * U / D ** 2 * L
        dp = g["p_in"]["value"] - 101325.0
        assert dp_hp < dp < 1.35 * dp_hp, "inlet pressure %.4f Pa: developed %.4f plus entrance loss" % (dp, dp_hp)
        q = close_to(abs(g["Q_out"]["value"]), U * math.pi * D ** 2 / 4, 1.0, "volume flow")
        v = close_to(g["v_max"]["value"], 2 * U, 8.0, "centreline velocity = 2 u_av")
        assert g["p_in"]["converged"] and g["p_in"]["delta"] <= g["p_in"]["criteria"] and len(g["p_in"]["history"]) > 5
        assert iterations(pr)[-1] == info["iterations"]
        return dp, q, v
    T("A: goals - inlet pressure, volume flow (1 %), max velocity (8 %), convergence data", t_goals)

    def t_field():
        lo, hi, a, b = field_minmax(pr, "Pressure")
        assert abs(lo - 101325.0) < 1e-3 and hi > 101325.5 and b[2] < 0.01, (lo, hi, b)
        vz = [v for s, v in line_values(pr, "Z_velocity", (0, 0, 0.02), (0, 0, 0.19), 6)]
        assert all(y >= x - 1e-6 for x, y in zip(vz, vz[1:])), vz      # the core accelerates until developed
        return lo, hi, vz[-1]
    T("A: field min / max with location, values along a line", t_field)

    def t_edit():
        set_feature(pr, "IN", Velocity=2 * U)
        assert abs({x["name"]: x for x in features(pr)}["IN"]["params"]["Velocity"] - 2 * U) < 1e-12
        mesh_level(pr, 3)
        r = solve(pr, timeout=600)
        pa, pb = point_value(pr, "Pressure", 0, 0, 0.14), point_value(pr, "Pressure", 0, 0, 0.19)
        return r["cells"], close_to((pa - pb) / 0.05, 32 * MU * 2 * U / D ** 2, 12.0, "dP/dx at 2U, level 3")
    T("A: edit the inlet velocity (x2), re-mesh at level 3, re-solve: gradient doubles (12 % at level 3)", t_edit)

    def t_clone():
        c = clone_project(pr, "hp2")
        assert project_names() == ["hp", "hp2"] and c.name == "hp2" and len(features(c)) == 5
        clean_results(c)
        back = project("hp")
        assert delete_project("hp2") and project_names() == ["hp"]
        return back.name
    T("A: clone a project, activate the original again, delete the clone", t_clone)

    def t_clean():
        p2 = project("hp")
        mb = clean_results(p2)
        assert folder_mb(p2.folder) < 0.3 and mb > 0.5, (folder_mb(p2.folder), mb)   # .fbd/.geom stay locked while open
        _refuses(lambda: point_value(p2, "Pressure", 0, 0, 0.1))
        return "%.1f MB freed" % mb
    T("A: clean_results removes the results; reading afterwards is refused", t_clean)
    save(doc)
    cleanup()

    # ------------------------------------------------------------ B: stored validation project
    PLATES = os.path.join(FLOW_DIR, "Validation Examples", "02 - Parallel plates", "plates.sldprt")
    if not os.path.exists(PLATES):
        print("SKIP B: the Flow Simulation validation examples are not installed")
    else:
        def t_open():
            dst = os.path.join(OUT, "plates.sldprt")
            shutil.copy(PLATES, dst); os.chmod(dst, 0o666)
            flow_open(dst)
            assert "water" in project_names(), project_names()
            p = project("water")
            f = {x["name"]: x for x in features(p)}
            assert abs(f["Inlet Velocity1"]["params"]["Velocity"] - 0.01) < 1e-12 and f["Static Pressure1"]["bc"] == "StaticPressure"
            return project_names()[:4], project_info(p)["mesh_level"]
        T("B: open the installed '02 - Parallel plates' model, activate project 'water'", t_open)
        pb = project("water")
        T("B: solve the stored project as stored", lambda: (lambda r: r if r["ok"] else 1 / 0)(solve(pb, timeout=600)))

        def t_plates():
            vmax = goal(pb, "SG Maximum Velocity1")
            mu = point_value(pb, "Laminar_Viscosity", 0.15, 0.005, 0)
            p1, p2 = point_value(pb, "Pressure", 0.12, 0.005, 0), point_value(pb, "Pressure", 0.19, 0.005, 0)
            return (close_to(vmax, 0.015, 3.0, "u_max = 1.5 u_av"),
                    close_to((p1 - p2) / 0.07, 3 * mu * 0.01 / 0.005 ** 2, 3.0, "dP/dx = 3 mu u / h^2"))
        T("B: parallel plates - u_max and dP/dx against theory (3 %)", t_plates)
        T("B: results cleaned (< 0.3 MB of locked definition files left)", lambda: (clean_results(pb), folder_mb(pb.folder) < 0.3 or 1 / 0))
        cleanup()
finally:
    try:
        cleanup()
    except Exception as e:
        print("cleanup:", e)
    if MINE:
        def t_quit():
            quit_sw(discard_unsaved=True)
            for _ in range(30):
                if sw_process() is None:
                    break
                time.sleep(2)
            flow_startup(FLAG)
            assert flow_startup() == FLAG
            return FLAG
        T("SOLIDWORKS closed, add-in start-up flag restored", t_quit)
    shutil.rmtree(OUT, ignore_errors=True)
    T("no result folders left", lambda: (not os.path.isdir(OUT)) or 1 / 0)

bad = [n for n, ok in res if not ok]
print("%d checks, %d failed" % (len(res), len(bad)))
print("FAILED:", bad)
