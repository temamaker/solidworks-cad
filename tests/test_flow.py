"""Tests of swx_flow (SOLIDWORKS Flow Simulation). Each check states its tolerance.
    python -u tests/test_flow.py
Needs SOLIDWORKS closed (the test starts it with the add-in and closes it again, restoring the add-in's
start-up flag) or already running WITH Flow Simulation loaded (then it is left open).
Disk: some 16 small solves (about 10 MB each); every result folder is deleted as soon as it is read and
test_out/flow is removed at the end. Refuses to solve with less than swx_flow.MIN_FREE_GB free.

  A  laminar pipe built here, project created from the installed template: Hagen-Poiseuille by hand.
  B  the installed validation model '02 - Parallel plates' (stored project): theory u_max = 1.5 u_av,
     dP/dx = 3 mu u_av / h^2 (validations.pdf chapter 3).
  C-J other kinds of project, goals, fans, porous, rotation, result tables: reference beside each check.
Nothing appears on the screen with:  python hidden_desktop.py -t 1500 tests/test_flow.py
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

    # ---- every other kind of project, goal, feature and result table (EFD API layer)
    def box_part(name, boxes):
        """boxes: (z0, length, outer side, inner side or None), separate bodies Boss-Extrude1..n"""
        d = new_part()
        for z0, ln, a, i in boxes:
            s = Sketch(d, offset_plane(d, "Front Plane", z0).Name if z0 else "Front Plane")
            for q in (a, i):
                if q:
                    s.rect(-q / 2, -q / 2, q / 2, q / 2)
            extrude(d, s.close(), ln, merge=False)
        save_as(d, os.path.join(OUT, name))
        return d

    def at(d, axis, pos, area=0, amax=1e9):
        """planar faces normal to an axis (0 x, 1 y, 2 z) at a position (mm)"""
        return [f for f in faces(d) if f["type"] == "plane" and abs(f["point"][axis] - pos) < 1e-4
                and abs(f["normal"][axis]) > .9 and area < f["area"] < amax]

    def run(p, **kw):
        r = solve(p, timeout=200, log=None)
        assert r["ok"], r
        if r["attempts"] > 1:
            print("     (%s: solver started at attempt %d)" % (p.name, r["attempts"]))
        return {k: v["value"] for k, v in goals(p).items()}

    # (F comes first: after the external project C this SOLIDWORKS session would refuse its point goals, see flow.md)
    # F  duct: fan on its curve, porous plug, conjugate heating, tables, picture
    def t_duct():
        import numpy as np
        d = box_part("duct.SLDPRT", [(0, 200, 64, 60), (0, 3, 64, None), (197, 3, 64, None), (100, 20, 60, None)])
        fan = "109P0612H602 (60x60x20)"
        inl, out = at(d, 2, 3, 4000), at(d, 2, 197, 4000)
        p = new_project("fan", fluid="Air")
        add_porous(p, "Isotropic", body="Boss-Extrude4", name="plug")
        add_fan(p, fan, inl, name="FAN")
        add_bc(p, "EnvironmentPressure", out, name="out")
        add_surface_goal(p, "VolumeFlow", inl, name="Q"); add_surface_goal(p, "StaticPressure", inl, name="p1")
        for z in (95, 125):
            add_point_goal(p, "StaticPressure", 0, 0, z / 1e3, name="p%d" % z)
        mesh_level(p, 5)
        g = run(p); Q = abs(g["Q"]); c = fan_curve(fan)
        a = close_to(g["p1"] - 101325, float(np.interp(Q, [x for x, _ in c], [y for _, y in c])), 2, "fan curve")
        b = close_to(g["p95"] - g["p125"], 200 * Q * 1.2045 * .02 / .0036, 4, "porous dp")
        s = surface_parameters(p, ["Pressure"], inl)["local"]["Pressure [Pa]"]["average"]
        assert abs(s - g["p1"]) < .01, (s, g["p1"])
        png = cut_plot(p, "Pressure", "YZ", 0, os.path.join(OUT, "cut.png"))
        from PIL import Image
        n = len(set(Image.open(png).convert("RGB").resize((300, 190)).getdata()))
        assert n > 200, "picture has %d colours" % n
        mid = []                                           # upstream / downstream of the plug: the position must count
        for z in (60, 160):
            im = Image.open(cut_plot(p, "Pressure", "XY", z, os.path.join(OUT, "cut%d.png" % z))).convert("RGB")
            mid.append(im.getpixel((im.width // 2 + 15, im.height // 2 + 25)))
        assert sum(abs(a - b) for a, b in zip(*mid)) > 60, "cut plots at z = 60 and 160 look the same: %s" % mid
        clean_results(p)
        p = new_project("conj", fluid="Air", conduction=True, solid="Aluminum", wall="adiabatic")
        enable_body(p, False, body="Boss-Extrude4")
        add_bc(p, "InletVelocity", inl, name="in", Velocity=1.0); add_bc(p, "EnvironmentPressure", out, name="out")
        add_volume_source(p, body="Boss-Extrude1", name="heat", HeatGenerationRate=10.0)
        add_surface_goal(p, "Temperature", out, calc="bulk", name="Tb"); add_surface_goal(p, "MassFlow", inl, name="m")
        add_equation_goal(p, "Q air", "{m}*1006*({Tb}-293.2)")
        mesh_level(p, 3)
        D, B = project_info(p)["domain"], bbox(d)
        assert all(D[2 * i] * 1e3 <= B[0][i] and D[2 * i + 1] * 1e3 >= B[1][i] for i in range(3)), (D, B)   # conduction: whole model
        assert [f.Name for f in features(d)] and feature(d, "Boss-Extrude1").Name == "Boss-Extrude1"         # not hidden by Flow's
        r = solve(p, timeout=200, log=None, full=True)
        assert r["ok"] and r["stop"] == "maximum travels" and r["travels"] >= 3.99 and calc_options(p)["goals_convergence"], r
        e = close_to(abs(goals(p)["Q air"]["value"]), 10, 1, "energy balance")
        clean_results(p); save(d); close(d)
        return a, b, e, n
    # I  mixture and fully developed inlet: laminar plane-ish duct 4 x 4 mm, 120 long
    def t_mix():
        d = box_part("mix.SLDPRT", [(0, 126, 8, 4), (0, 3, 8, None), (123, 3, 8, None)])
        inl, out = at(d, 2, 3, 15, 1000), at(d, 2, 123, 15, 1000)
        p = new_project("mix", fluid=["Methane", "Nitrogen"], flow="laminar")
        concentrations(p, Methane=0, Nitrogen=1)
        add_bc(p, "InletVelocity", inl, name="IN", Velocity=1.0); add_bc(p, "EnvironmentPressure", out, name="OUT")
        c = concentrations(p, "IN", Methane=0.3, Nitrogen=0.7)
        assert abs(c["Methane"] - 0.3) < 1e-9 and c == concentrations(p, "IN"), c
        r0 = _refuses(lambda: concentrations(p, "IN", Methane=0.3, Nitrogen=0.3))
        add_surface_goal(p, "StaticPressure", inl, name="p"); add_surface_goal(p, "VolumeFlow", inl, name="Q", convergence=False)
        mesh_level(p, 4)
        r = solve(p, timeout=200, log=None); assert r["ok"] and r["stop"] and r["travels"] > 0, r
        flat = goal(p, "p") - 101325
        n = [x for x in result_parameters(p, "fraction") if "ethane" in x]
        m, v = [next(iter(surface_parameters(p, [next(x for x in n if x.startswith(k))], out)["local"].values()))["average"] for k in ("Mass", "Volume")]
        a = close_to(m, .3, 1, "mass fraction at the outlet"), close_to(v, .3 / 16.04 / (.3 / 16.04 + .7 / 28.01), 1, "volume fraction")
        developed_inlet(p, "IN"); solve(p, timeout=200, log=None)
        dev = goal(p, "p") - 101325
        assert 0.6 * flat < dev < 0.97 * flat, (flat, dev)              # no entrance loss any more
        clean_results(p); save(d); close(d)
        return a, flat, dev
    T("I: gas mixture (1 %), fully developed inlet lowers the pressure drop, travels and stop reason", t_mix)
    T("F: fan on its curve (2 %), porous plug (4 %), conjugate energy balance (1 %), table, picture", t_duct)

    # C  external air, 2D cylinder Re 40: C_D 1.5-1.6 (literature), global + equation goal
    def t_ext():
        d = new_part()
        s = Sketch(d, "Front Plane"); s.circle(0, 0, 5); extrude(d, s.close(), 4, midplane=True)
        save_as(d, os.path.join(OUT, "cyl.SLDPRT"))
        u = 40 * 1.8134e-5 / 1.2045 / .01
        p = new_project("ext", analysis="external", fluid="Air", flow="laminar", flow2d="Z", velocity=(u, 0, 0),
                        domain_box=(-.08, .16, -.08, .08, -.001, .001))
        s = read_settings(p)
        assert s["analysis"] == "external" and s["flow2d"] == "Z" and abs(s["velocity"][0] - u) < 1e-9, s
        add_global_goal(p, "XForce", name="Fx")
        add_equation_goal(p, "CD", "{Fx}/(0.5*1.2045*%.8g^2*0.01*0.002)" % u)
        mesh_level(p, 5)
        g = run(p)
        assert abs(g["CD"] - g["Fx"] / (.5 * 1.2045 * u * u * .01 * .002)) < 1e-6 * abs(g["CD"]), g
        clean_results(p); save(d); close(d)
        return close_to(g["CD"], 1.55, 6, "CD")
    T("C: external air, cylinder Re 40, global and equation goal: C_D 1.55 (6 %)", t_ext)

    # J  symmetry side of an external domain: drag of a cube, half model against the whole one. The two automatic meshes
    # differ (level 3 -> 4 alone changes this drag by 12 %), so 8 %; the reversed wake on the plane proves the side is no free stream
    def t_sym():
        d = new_part(); s = Sketch(d, "Front Plane"); s.rect(-10, -10, 10, 10); extrude(d, s.close(), 20, midplane=True)
        save_as(d, os.path.join(OUT, "cube.SLDPRT"))
        r = _refuses(lambda: new_project("no", analysis="external", fluid="Air", flow2d="Z", velocity=(5, 0, 0), symmetry="ymin"))
        F = {}
        for n, y0, kw in (("whole", -.05, {}), ("half", 0, {"symmetry": "ymin"})):
            p = new_project(n, analysis="external", fluid="Air", velocity=(5, 0, 0), domain_box=(-.05, .09, y0, .05, -.05, .05), **kw)
            assert symmetry_sides(p) == (("ymin",) if kw else ()) and abs(read_settings(p)["velocity"][0] - 5) < 1e-9, symmetry_sides(p)
            add_global_goal(p, "XForce", name="Fx"); mesh_level(p, 3); F[n] = run(p)["Fx"]
            w = point_value(p, "X_velocity", .015, .0006, 0); assert w < 0, w; clean_results(p)
        save(d); close(d)
        return r, close_to(2 * F["half"], F["whole"], 8, "2 x half model")
    T("J: symmetry side: drag of half a cube = half (8 %), reversed wake on the plane", t_sym)

    # D  natural convection in a square cavity, Ra 1e4: Nu 2.243 (de Vahl Davis)
    def t_nat():
        L = 21.26
        d = box_part("cav.SLDPRT", [(0, 1, L + 4, None), (1, 4, L + 4, L), (5, 1, L + 4, None)])
        p = new_project("nat", fluid="Air", flow="laminar", flow2d="Z", gravity=True, exclude_cavities=False)
        h, c = at(d, 0, -L / 2), at(d, 0, L / 2)
        add_wall(p, h, name="hot", temperature=298.2); add_wall(p, c, name="cold", temperature=288.2)
        add_surface_goal(p, "HeatTransferRate", h, name="Qh")
        mesh_level(p, 4)
        g = run(p); clean_results(p); save(d); close(d)
        return close_to(abs(g["Qh"]) / (.0258 * 10 * .004), 2.243, 4, "Nu")
    T("D: gravity + wall temperatures: cavity Ra 1e4 Nu 2.243 (4 %)", t_nat)

    # E  heat conduction in solids only: two materials, fixed temperature, source; transient cooling; contact layer
    def t_solid():
        d = box_part("stack.SLDPRT", [(0, 10, 20, None), (10, 10, 20, None), (20, 2, 20, None)])
        p = new_project("lay", fluid="Air", conduction=True, fluid_flow=False, solid="Steel Stainless 302", wall="adiabatic")
        add_solid_material(p, "Alumina (96%)", body="Boss-Extrude2")
        add_volume_source(p, body="Boss-Extrude3", name="src", HeatGenerationRate=5.0)
        add_volume_source(p, body="Boss-Extrude1", name="sink", Temperature=293.2)
        mesh_level(p, 4); run(p)
        q = "Temperature (Solid) [K]"
        t = volume_parameters(p, "Temperature (Solid)", body="Boss-Extrude3")["local"][q]["maximum"]
        a = close_to(t - 293.2, 12500 * (.01 / 24.7 + .001 / 16.3), 4, "layer dT")
        add_contact_resistance(p, at(d, 2, 20)[:1], resistance=1e-3, name="cr"); run(p)
        t2 = volume_parameters(p, "Temperature (Solid)", body="Boss-Extrude3")["local"][q]["maximum"]
        b = close_to(t2 - t, 12.5, 20, "contact dT (coarse mesh)")
        clean_results(p)
        p = new_project("cool", fluid="Air", conduction=True, fluid_flow=False, solid="Copper", transient=200.0, time_step=2.0,
                        solid_temperature=373.2, wall="htc", wall_value=100.0, fluid_temperature=293.2)
        mesh_level(p, 3); run(p)
        t = volume_parameters(p, "Temperature (Solid)", body="Boss-Extrude2")["local"][q]["average"]
        c = close_to(t - 293.2, 80 * math.exp(-100 * .00256 * 200 / (8960 * 385 * 8.8e-6)), 6, "lumped cooling")
        clean_results(p); save(d); close(d)
        return a, b, c
    T("E: solids only: layers (4 %), contact resistance (20 %), transient cooling (6 %)", t_solid)

    # G  rotation: global frame about Z, sliding region: Couette torque between cylinders 10 / 20 mm
    def t_rot():
        d = new_part()
        def ring(z, h, r, i=None):
            s = Sketch(d, offset_plane(d, "Front Plane", z).Name if z else "Front Plane"); s.circle(0, 0, r)
            if i:
                s.circle(0, 0, i)
            extrude(d, s.close(), h, merge=False)
        ring(3, 10, 25, 20); ring(0, 3, 25); ring(13, 3, 25); ring(3, 10, 10); ring(3, 10, 15, 10)
        save_as(d, os.path.join(OUT, "couette.SLDPRT"))
        cyl = lambda r: [f for f in faces(d) if f["type"] == "cylinder" and abs(f["radius"] - r) < 1e-6]
        p = new_project("glob", fluid="Air", flow="laminar", flow2d="Z", rotation="global", omega=1.0, axis="Z",
                        exclude_cavities=False)
        enable_body(p, False, body="Boss-Extrude5")
        add_wall(p, cyl(20), name="stator", stator=True)
        add_surface_goal(p, "ZMoment", cyl(20), name="T")
        mesh_level(p, 4)
        calc_options(p, max_iterations=300, max_travels=1e6, goals_convergence=False, refinement=False)    # spin-up is slow
        g = run(p); clean_results(p)
        a = close_to(abs(g["T"]), 4 * math.pi * 1.8145e-5 * .01 / 7500, 4, "global torque")
        p = new_project("slid", fluid="Air", flow="laminar", flow2d="Z", rotation="sliding", exclude_cavities=False,
                        transient=15.0, time_step=0.1)
        add_rotating_region(p, -1.0, body="Boss-Extrude5", name="Rot")
        add_surface_goal(p, "ZMoment", cyl(20), name="T")
        mesh_level(p, 4)
        g = run(p); clean_results(p); save(d); close(d)
        return a, close_to(abs(g["T"]), 4 * math.pi * 1.8145e-5 * .01 / 7500, 12, "sliding torque")
    T("G: global rotating frame about Z (4 %), sliding region (12 %): Couette torque", t_rot)

    def t_refuse():
        d = box_part("ref.SLDPRT", [(0, 5, 20, None)])
        r = [_refuses(lambda: new_project("x", analysis="external", fluid="Air", conduction=True, wall="htc", wall_value=5.0)),
             _refuses(lambda: new_project("x", fluid="Aer")), _refuses(lambda: new_project("x", axis="Z"))]
        assert project_names() == [], project_names()
        p = new_project("x", fluid="Air", units="SI (m-kg-s)")
        assert read_settings(p)["units"] == "SI (m-kg-s)"
        r.append(_refuses(lambda: add_equation_goal(p, "e", "{nothing}*2")))
        r.append(_refuses(lambda: add_wall(p, faces(d)[:1], htc=5.0)))
        save(d); close(d)
        return r
    T("H: wrong settings are refused and leave no project behind", t_refuse)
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
