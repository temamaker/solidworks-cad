"""Tests for swx_dw (drawings). Every check compares against a closed form of the known test geometry.

Test part P: profile (0,0) (100,0) (100,30) (60,60) (0,60) on the Front plane, 20 thick (z 0..20),
through hole r10 at (30,30). Slanted edge: 50 long, 36.87 deg to the base.
Test assembly: block A (configurations Default 10 thick / Tall 30 thick) twice, cylinder B once,
sub-assembly S (2 x B) twice; custom properties PartNo / Cost / Description on A, B, S.
Run: python -u tests/test_dw.py [part|asm]
"""
import sys, math, traceback, os, shutil
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from swx import *
from swx_dw import *

OUT = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "test_out", "dw")
os.makedirs(OUT, exist_ok=True)
res = []
WHICH = sys.argv[1] if len(sys.argv) > 1 else "all"


def T(name, fn):
    try:
        r = fn()
        print("OK  ", name, "->", repr(r)[:200]); res.append((name, True)); return r
    except Exception as e:
        print("FAIL", name, "->", repr(e)[:400]); traceback.print_exc(limit=4); res.append((name, False)); return None


def eq(got, exp, tol=1e-6):
    if isinstance(exp, (tuple, list)):
        assert len(got) == len(exp), (got, exp)
        for g, e in zip(got, exp):
            eq(g, e, tol)
    elif isinstance(exp, (int, float)) and not isinstance(exp, bool):
        assert abs(got - exp) <= tol, "got %r, expected %r" % (got, exp)
    else:
        assert got == exp, "got %r, expected %r" % (got, exp)
    return got


sw = connect(); close_all()
PP = os.path.join(OUT, "P.SLDPRT")
A_SL = math.degrees(math.atan2(30, 40))          # 36.8699


def build_part():
    doc = new_part()
    sk = Sketch(doc, "Front Plane"); sk.polyline([(0, 0), (100, 0), (100, 30), (60, 60), (0, 60)])
    extrude(doc, sk.close(), 20)
    sk = Sketch(doc, "Front Plane"); sk.circle(30, 30, 10)
    cut(doc, sk.close(), through_all=True, both=True)
    set_prop(doc, "PartNo", "P-001"); set_prop(doc, "Cost", "4.20")
    save_as(doc, PP); close(doc)
    return PP


def slanted(v):
    return [e for e in view_edges(v) if e["type"] == "line" and abs(e["length"] - 50) < 1e-6][0]


def base(v):
    return [e for e in view_edges(v) if e["type"] == "line" and abs(e["length"] - 100) < 1e-6][0]


def part_tests():
    T("build part", build_part)
    dw = T("new_drawing A3 1:2", lambda: new_drawing("A3", (1, 2)))
    T("sheet_info", lambda: (eq(sheet_info(dw)["size_mm"], (420, 297), 1e-6), eq(sheet_info(dw)["scale"], (1, 2)), eq(sheet_info(dw)["format"], "")))
    v = T("model_view front", lambda: model_view(dw, PP, "front", at=(100, 200)))
    T("view uses sheet scale 1:2, sheet scale untouched", lambda: (eq(view_info(v)["scale"], 0.5), eq(sheet_info(dw)["scale"], (1, 2)), eq(view_info(v)["pos"], (100, 200), 1e-6)))
    T("view_edges: 5 lines + 1 circle", lambda: eq(sorted(e["type"] for e in view_edges(v)), ["circle"] + ["line"] * 5))
    T("edge on paper is half size, true length kept", lambda: (eq(slanted(v)["s_length"], 25, 1e-6), eq(slanted(v)["length"], 50, 1e-6)))
    T("to_sheet of model origin", lambda: eq(to_sheet(v, (0, 0, 0)), (75, 185), 1e-6))
    T("hole circle: full, r10, centre on sheet", lambda: [(eq(c["full"], True), eq(c["radius"], 10, 1e-6), eq(c["s_center"], (90, 200), 1e-6)) for c in view_edges(v) if c["type"] == "circle"])
    T("set_sheet scale 1:1 -> view follows", lambda: (set_sheet(dw, scale=(1, 1)), eq(view_info(v)["scale"], 1.0), eq(slanted(v)["s_length"], 50, 1e-6)))
    T("set_view own scale 1:4 then back to sheet", lambda: (eq(set_view(dw, v, scale=(1, 4))["scale"], 0.25), eq(set_view(dw, v, scale="sheet")["scale"], 1.0)))
    T("set_view pos", lambda: eq(set_view(dw, v, pos=(110, 210))["pos"], (110, 210), 1e-6))
    T("rotate_view 30", lambda: (rotate_view(dw, v, 30), eq(abs(sheet_angle(v, (0, 0, 0), (100, 0, 0))), 30, 1e-6)))
    T("align_edge slanted -> horizontal", lambda: (align_edge(dw, v, slanted(v), None, to=0.0), eq(slanted(v)["s_angle"], 0.0, 1e-6)))
    T("align_edge by points to 180", lambda: (align_edge(dw, v, (0, 0, 0), (100, 0, 0), to=180.0), eq(math.cos(math.radians(sheet_angle(v, (0, 0, 0), (100, 0, 0)))), -1.0, 1e-9)))
    T("rotate back to 0", lambda: eq(rotate_view(dw, v, 0), 0.0, 1e-9))
    T("set_view pos again", lambda: eq(set_view(dw, v, pos=(100, 200))["pos"], (100, 200), 1e-6))

    # ---- projected / iso / aux / relative
    pr = T("projected_view right (third angle)", lambda: projected_view(dw, v, (230, 200)))
    T("  it looks from +X", lambda: (eq(view_info(pr)["type"], "projected"), eq(view_dir(pr)[2], (1, 0, 0), 1e-9)))
    pt = T("projected_view above = top", lambda: projected_view(dw, v, (100, 270)))
    T("  it looks from +Y", lambda: eq(view_dir(pt)[2], (0, 1, 0), 1e-9))
    pi = T("projected_view diagonal = isometric", lambda: projected_view(dw, v, (230, 280), aligned=False))
    T("  viewer on (1,1,1)", lambda: eq(view_dir(pi)[2], (3 ** -0.5,) * 3, 1e-3))
    T("projected vs true angle in the iso view", lambda: (eq(true_angle(slanted(pi), base(pi)) % 180, 180 - A_SL, 1e-6),
                                                          eq(round(projected_angle(pi, slanted(pi), base(pi)), 3) != round(180 - A_SL, 3), True)))
    ax = T("aux_view from slanted edge", lambda: aux_view(dw, v, slanted(v), (200, 120), label="X"))
    T("  looks along the slanted face normal", lambda: (eq(view_info(ax)["type"], "auxiliary"), eq(abs(sum(a * b for a, b in zip(view_dir(ax)[2], (0.6, 0.8, 0)))), 1.0, 1e-9)))

    def rel():
        part = open_doc(PP)
        fs = faces(part)
        sl = [f for f in fs if f["type"] == "plane" and near(f["normal"], (0.6, 0.8, 0))][0]
        top = [f for f in fs if f["type"] == "plane" and near(f["normal"], (0, 0, 1))][0]
        r = relative_view(dw, part, sl["obj"], top["obj"], at=(330, 120), a="front", b="top")
        eq(view_info(r)["type"], "relative"); eq(view_dir(r)[2], (0.6, 0.8, 0), 1e-9); eq(view_dir(r)[1], (0, 0, 1), 1e-9)
        return view_info(r)["name"]
    T("relative_view: slanted face to the front, +Z up", rel)

    def rel2():
        part = open_doc(PP)
        fs = faces(part)
        sl = [f for f in fs if f["type"] == "plane" and near(f["normal"], (0.6, 0.8, 0))][0]
        top = [f for f in fs if f["type"] == "plane" and near(f["normal"], (0, 0, 1))][0]
        right = [f for f in fs if f["type"] == "plane" and near(f["normal"], (1, 0, 0))][0]
        r = relative_view(dw, part, sl, top, at=(330, 60), a="front", b="top")          # face DICTS
        eq(view_dir(r)[2], (0.6, 0.8, 0), 1e-9); delete_view(dw, r)
        n0 = len(views(dw))
        try:
            relative_view(dw, part, sl, right, at=(330, 60))                              # 53.13 deg apart
        except SwxError as e:
            assert "not perpendicular" in str(e), e
        else:
            raise AssertionError("non-perpendicular faces must raise")
        eq(len(views(dw)), n0)
        return "dicts ok, non-perpendicular raises"
    T("relative_view: accepts face dicts; raises on non-perpendicular faces", rel2)

    def nview():
        part = open_doc(PP)
        sl = [f for f in faces(part) if f["type"] == "plane" and near(f["normal"], (0.6, 0.8, 0))][0]
        nv = normal_view(dw, part, sl, at=(330, 60), scale=(1, 2))
        eq(view_dir(nv)[2], (0.6, 0.8, 0), 1e-9)
        e50 = slanted(nv)
        eq(e50["s_length"], 25.0, 1e-6)                                                   # true length x scale 1:2
        names = list(part.GetModelViewNames())
        assert "NormalTo1" in names, names
        delete_view(dw, nv)
        return view_dir(nv)[1] if False else names[-1]
    T("normal_view: slanted face square to the reader (true length 50 at 1:2 = 25 on paper)", nview)

    def nview_oblique():
        # a face oblique to ALL three axes: corner of a 60 mm cube cut by the plane x + y + z = 150
        from swx_wd import cut_by_plane
        path = os.path.join(OUT, "oblique.SLDPRT")
        doc = new_part(); sk = Sketch(doc, "Front Plane"); sk.rect(0, 0, 60, 60); extrude(doc, sk.close(), 60)
        cut_by_plane(doc, bodies(doc)[0], (60, 60, 30), (1, 1, 1))
        save_as(doc, path)
        k = 3 ** -0.5
        f = [x for x in faces(doc) if x["type"] == "plane" and near(x["normal"], (k, k, k), 1e-6)]
        assert len(f) == 1, len(f)
        eq(f[0]["area"], math.sqrt(3) / 4 * (30 * math.sqrt(2)) ** 2, 1e-6)
        activate(dw)
        nv = normal_view(dw, doc, f[0], at=(60, 60), scale=(1, 1))
        eq(view_dir(nv)[2], (k, k, k), 1e-9)
        tri = [e for e in view_edges(nv) if abs(e["length"] - 30 * math.sqrt(2)) < 1e-6]
        assert len(tri) == 3, len(tri)
        for e in tri:
            eq(e["s_length"], 30 * math.sqrt(2), 1e-6)                                    # all three edges in true length
        a = projected_angle(nv, tri[0], tri[1])
        assert min(abs(a - 60), abs(a - 120)) < 1e-6, a                                   # true 60-degree corner
        delete_view(dw, nv); close(doc); activate(dw)
        return a
    T("normal_view: face oblique to all three axes shows its true shape (equilateral triangle, sides 42.43, 60 deg)", nview_oblique)

    def dimtext():
        d = add_dim(dw, v, [slanted(v)], (150, 150))
        assert set(("obj", "name", "value", "text", "precision")) <= set(d), sorted(d)
        eq(d["value"], 50.0, 1e-6); eq(float(d["text"]), 50.0, 1e-6)
        return d["text"], d["name"]
    T("add_dim returns 'text' (no KeyError)", dimtext)
    T("three_view on a new sheet", lambda: (add_sheet(dw, "S2", "A3", (1, 1)), eq(len(three_view(dw, PP)), 3), eq(sorted(tuple(round(c) for c in view_dir(x)[2]) for x in views(dw)), [(0, 0, 1), (0, 1, 0), (1, 0, 0)]))[1])
    T("sheets / activate_sheet", lambda: (eq(sheets(dw), ["Sheet1", "S2"]), activate_sheet(dw, "Sheet1"), eq(sheet(dw).GetName(), "Sheet1"), eq(len(views(dw, "S2")), 3)))

    # ---- dimensions
    T("add_dim linear (slanted edge) = 50", lambda: eq(add_dim(dw, v, [slanted(v)], at=(140, 250))["value"], 50, 1e-6))
    T("add_dim horizontal of slanted = 40", lambda: eq(add_dim(dw, v, [slanted(v)], at=(130, 245), kind="horizontal")["value"], 40, 1e-6))
    T("add_dim vertical of slanted = 30", lambda: eq(add_dim(dw, v, [slanted(v)], at=(165, 215), kind="vertical")["value"], 30, 1e-6))
    T("add_dim angle slanted/base", lambda: eq(min(x := add_dim(dw, v, [slanted(v), base(v)], at=(170, 180))["value"], 180 - x), A_SL, 1e-6))
    T("add_dim diameter of hole = 20", lambda: eq(add_dim(dw, v, [[e for e in view_edges(v) if e["type"] == "circle"][0]], at=(60, 230))["value"], 20, 1e-6))
    T("view_dims reads them all back", lambda: eq(sorted(round(d["value"], 3) for d in view_dims(v))[:4], [20.0, 30.0, round(A_SL, 3), 40.0] if A_SL < 40 else None))

    def prec():
        d = [x for x in view_dims(v) if abs(x["value"] - 50) < 1e-6][0]
        set_dim_precision(dw, d, 3)
        return eq(dim_info(d["obj"])["precision"], 3)
    T("set_dim_precision", prec)

    def iso_dims():
        set_view(dw, pi, projected_dims=False)
        t = add_dim(dw, pi, [slanted(pi)], at=(250, 300))["value"]
        tv = eq(t, 50, 1e-6)
        set_view(dw, pi, projected_dims=True)             # NOTE: toggling the type deletes the view's dimensions
        eq(len(view_dims(pi)), 0)
        p = add_dim(dw, pi, [slanted(pi)], at=(250, 300))["value"]
        eq(p, slanted(pi)["s_length"], 1e-6)
        assert abs(p - 50) > 0.1, p              # 49.67: the edge is only slightly foreshortened in the isometric
        return tv, p
    T("True vs Projected dimension type in a pictorial view (length)", iso_dims)

    def iso_angle():
        a = add_dim(dw, pi, [slanted(pi), base(pi)], at=(260, 285))["value"]
        exp = projected_angle(pi, slanted(pi), base(pi))
        return eq(min(a, 180 - a), min(exp, 180 - exp), 1e-6)
    T("Projected angle dimension = projected_angle()", iso_angle)

    # ---- sketching in a view, dimension to a sketch line, moving sheet sketch into a view
    def sk_in_view():
        s = DrawSketch(dw, v); ln = s.line(s.model((0, -20, 0)), s.model((100, -20, 0))); s.close()
        L = [x for x in sketch_lines(dw, v)][-1]
        eq(L["s1"], to_sheet(v, (0, -20, 0)), 1e-6); eq(L["angle"] % 180, 0, 1e-6)
        d = add_dim(dw, v, [slanted(v), L], at=(175, 190))["value"]
        return eq(min(d, 180 - d), A_SL, 1e-6)
    T("DrawSketch in view + angle between model edge and sketch line", sk_in_view)

    def move_sk():
        s = DrawSketch(dw); a = (20, 60); b = (20 + 80 * math.cos(math.radians(20)), 60 + 80 * math.sin(math.radians(20)))
        s.line(a, b); s.close()
        sl = [x for x in sketch_lines(dw) if x["type"] == 0]
        eq(len(sl), 1); eq(sl[0]["angle"], 20, 1e-6)
        move_sketch_to_view(dw, v, sl)
        eq(len(sketch_lines(dw)), 0)
        L = sketch_lines(dw, v)[-1]
        eq(L["s1"], a, 1e-6); eq(L["s2"], b, 1e-6)
        d = add_dim(dw, v, [base(v), L], at=(160, 110))["value"]
        return eq(min(d, 180 - d), 20, 1e-6)
    T("move_sketch_to_view keeps the line where it was; angle to model edge = 20", move_sk)
    T("lock_focus", lambda: (eq(lock_focus(dw, v), v.Name), eq(bool(v.FocusLocked), True), lock_focus(dw), eq(bool(v.FocusLocked), False)))

    # ---- sections (separate sheet to keep things readable)
    T("sheet S3", lambda: add_sheet(dw, "S3", "A2", (1, 1)).GetName())
    f = T("front view on S3", lambda: model_view(dw, PP, "front", at=(150, 300)))
    sv = T("section_view straight at y=30", lambda: section_view(dw, f, [(-20, 30, 0), (120, 30, 0)], at=(150, 220), label="A", in_model=True))
    T("  section_faces areas 1200 + 400", lambda: eq([round(x["area"], 6) for x in section_faces(sv)], [1200.0, 400.0]))
    T("  perimeters 160 / 80", lambda: eq([round(x["perimeter"], 6) for x in section_faces(sv)], [160.0, 80.0]))
    T("  s_box width of the big face = 60 mm on paper", lambda: eq(section_faces(sv)[0]["s_box"][1][0] - section_faces(sv)[0]["s_box"][0][0], 60, 1e-6))
    T("  hatched_area total and inside a sheet box", lambda: (eq(hatched_area(sv)[0], 1600, 1e-6), eq(hatched_area(sv, ((to_sheet(sv, (39, 0, 0))[0], 0), (1000, 1000)))[0], 1200, 1e-6)))
    T("  measure_in_view: visible face and edge of the parent view", lambda: (eq(measure_in_view(dw, f, [max(view_faces(f), key=lambda x: x["area"])])["area"], 100 * 60 - 600 - math.pi * 100, 0.006),      # IMeasure in a drawing rounds to the document's decimals
                                                                              eq(measure_in_view(dw, f, [slanted(f)])["length"], 50, 1e-6)))
    T("  viewer side / flip", lambda: (eq(abs(view_dir(sv)[2][1]), 1.0, 1e-9), view_dir(sv)[2])[1])
    sf = T("section_view flipped", lambda: section_view(dw, f, [(-20, 50, 0), (120, 50, 0)], at=(150, 380), label="B", in_model=True, flip=True))
    T("  opposite viewing side, area = (60+40*10/30)*20", lambda: (eq(view_dir(sf)[2][1], -view_dir(sv)[2][1], 1e-9), eq(sum(x["area"] for x in section_faces(sf)), (60 + 40 * 10 / 30) * 20, 1e-6)))
    st = T("section_view stepped: y=30 up to x=50, then y=45", lambda: section_view(dw, f, [(-20, 30, 0), (50, 30, 0), (50, 45, 0), (120, 45, 0)], at=(150, 120), label="C", in_model=True))

    def stepped():
        fs = section_faces(st)
        par = [x for x in fs if abs(abs(x["normal"][1]) - 1) < 1e-9]
        jog = [x for x in fs if abs(abs(x["normal"][0]) - 1) < 1e-9]
        eq(sorted(round(x["area"], 6) for x in par), [200.0, 400.0, 600.0])      # x 40..50 and 0..20 at y=30; x 50..80 at y=45
        eq([round(x["area"], 6) for x in jog], [300.0])                           # the jog plane itself (15 x 20), edge-on in the view
        eq([x["edge_on"] for x in jog], [True]); eq(hatched_area(st)[0], 1200, 1e-6)
        return len(fs)
    T("  stepped: one face per piece + the edge-on jog face", stepped)
    al = T("section_view aligned (2 legs)", lambda: section_view(dw, f, [(-20, 30, 0), (50, 30, 0), (110, 60, 0)], at=(330, 120), label="D", in_model=True, aligned_section=True))
    T("  aligned: leg areas 600 and 15*sqrt(5)*20", lambda: eq(hatched_area(al)[0], 600 + 15 * 5 ** 0.5 * 20, 1e-6))
    dv = T("detail_view 3:1", lambda: detail_view(dw, f, (30, 30, 0), 14, at=(330, 300), scale=3, label="E", in_model=True))
    T("  detail type and scale", lambda: (eq(view_info(dv)["type"], "detail"), eq(view_info(dv)["scale"], 3.0), eq(view_info(dv)["base"], f.Name)))


    def detail_half_scale():
        # parent at 1:2 - the radius is PAPER mm in the parent (was applied twice: a 1:2 parent gave a circle twice too big)
        h = model_view(dw, PP, "front", at=(480, 80), scale=(1, 2))
        d2 = detail_view(dw, h, (30, 30, 20), 8, at=(550, 80), scale=2, label="H", in_model=True)   # 8 mm on paper = 16 mm model
        o = view_info(d2)["outline"]
        c = ((o[0][0] + o[1][0]) / 2, (o[0][1] + o[1][1]) / 2)
        eq(to_sheet(d2, (30, 30, 20)), c, 0.5)                    # circle centre = outline centre (Position is NOT the centre)
        eq((o[1][0] - o[0][0]) > 64 and (o[1][0] - o[0][0]) < 64 * 1.9, True)   # 2 x 16 mm x 2:1 = 64 mm plus margin, not 128
        # vertices from a view come translated by the view position: view_vertices gives true model coordinates
        corners = {(0, 0), (100, 0), (100, 30), (60, 60), (0, 60)}
        vh = view_vertices(h)
        eq(len(vh) >= 5, True)
        for x in vh:
            eq((round(x["p"][0], 6), round(x["p"][1], 6)) in corners, True)
            eq(x["s"], to_sheet(h, x["p"]), 1e-9)
        va = [x for x in vh if near(x["p"][:2], (0, 0), 1e-6)][0]; vb = [x for x in vh if near(x["p"][:2], (100, 0), 1e-6)][0]
        eq(add_dim(dw, h, [(h, va), (h, vb)], at=(480, 40))["value"], 100.0, 1e-6)    # point-to-point, (view, item) form
        holes = [e for e in view_edges(d2) if e["type"] == "circle" and e.get("full")]
        eq(len(holes) >= 1, True)
        for e in holes:
            eq(e["center"][:2], (30, 30), 1e-6); eq(e["radius"], 10, 1e-6)
        for x in view_vertices(d2):
            eq(-1e-6 <= x["p"][0] <= 100 + 1e-6 and -1e-6 <= x["p"][1] <= 60 + 1e-6, True)
        delete_view(dw, d2); delete_view(dw, h)
        return o
    T("  detail of a 1:2 view: radius on paper, entity coordinates are model coordinates", detail_half_scale)

    g = T("second front view", lambda: model_view(dw, PP, "front", at=(450, 300)))

    def bos():
        n = broken_out_section(dw, g, [(50, 5, 0), (90, 5, 0), (90, 25, 0), (50, 25, 0)], depth=8, in_model=True)
        eq(n, 1)
        fs = section_faces(g)
        return eq(sorted(round(x["area"], 4) for x in fs), sorted([40 * 8.0, 40 * 8.0, 20 * 8.0, 20 * 8.0, 40 * 20.0]))
    T("broken_out_section: 4 cut walls 8 deep + the 40x20 floor", bos)
    h = T("third front view", lambda: model_view(dw, PP, "front", at=(450, 150)))
    T("crop_view to the hole region", lambda: (crop_view(dw, h, to_sheet(h, (10, 10, 0)), to_sheet(h, (50, 50, 0))), eq([e["type"] for e in view_edges(h)], ["circle"]))[1])
    k = T("fourth front view", lambda: model_view(dw, PP, "front", at=(450, 380)))

    def brk():
        w0 = view_info(k)["outline"]
        r = break_view(dw, k, to_sheet(k, (45, 0, 0))[0], to_sheet(k, (58, 0, 0))[0], vertical_lines=True, gap=3)
        eq(r["broken"], True)
        w1 = view_info(k)["outline"]
        assert (w1[1][0] - w1[0][0]) < (w0[1][0] - w0[0][0]) - 5, (w0, w1)
        d = add_dim(dw, k, [base(k)], at=(450, 340))["value"]
        return eq(d, 100, 1e-6)
    T("break_view: narrower outline, dimension still 100", brk)

    # ---- model items, notes, properties, tables, export
    activate_sheet(dw, "S2")
    T("import_model_items: extrusion depth 20 arrives", lambda: eq(20.0 in [round(d["value"], 6) for d in import_model_items(dw, None, marked_only=False)], True))
    activate_sheet(dw, "Sheet1")
    T("add_note plain", lambda: eq(add_note(dw, "HELLO", (20, 40))["text"], "HELLO"))
    T("note $PRP file name", lambda: eq(add_note(dw, '$PRP:"SW-File Name"', (20, 30))["text"] != '$PRP:"SW-File Name"', True))
    T("set_prop on drawing + $PRP", lambda: (set_prop(dw, "Project", "X-42"), eq(add_note(dw, 'Project $PRP:"Project"', (60, 40))["text"], "Project X-42"))[1])
    T("$PRPSHEET reads the model's property", lambda: eq(add_note(dw, '$PRPSHEET:"PartNo"', (60, 30))["text"], "P-001"))
    T("$PRPVIEW (note in the view)", lambda: eq(add_note(dw, 'Cost $PRPVIEW:"Cost"', (100, 160), v=v)["text"], "Cost 4.20"))
    T("notes(dw) lists text and source", lambda: eq(sorted(n["source"] for n in notes(dw))[0], '$PRP:"SW-File Name"'))
    T("get_props of the model", lambda: eq(get_props(open_doc(PP))["Cost"][1], "4.20"))
    activate(dw)
    gt = T("general_table", lambda: general_table(dw, [["A", "B"], ["1", "2"], ["3", "4"]], at=(300, 60)))
    T("table_rows / table_set", lambda: (eq(table_rows(gt), [["A", "B"], ["1", "2"], ["3", "4"]]), eq(table_set(dw, gt, 2, 1, "44"), "44"), eq(table_rows(gt)[2], ["3", "44"])))
    T("tables(dw) finds it", lambda: eq([t["type"] for t in tables(dw)], [0]))
    def tiff_keep():
        raw = lambda: ([app().GetUserPreferenceIntegerValue(k) for k in (K.swTiffScreenOrPrintCapture, K.swTiffPrintDPI, K.swTiffImageType, K.swTiffCompressionScheme, K.swTiffPrintPaperSize)],
                       [app().GetUserPreferenceDoubleValue(k) for k in (K.swTiffPrintDrawingPaperWidth, K.swTiffPrintDrawingPaperHeight)],
                       app().GetUserPreferenceToggle(K.swTiffPrintScaleToFit))
        b, braw = tiff_settings(), raw()
        size = __import__("PIL.Image").Image.open(export_sheet(dw, os.path.join(OUT, "s1.png"), dpi=100)).size
        a, araw = tiff_settings(), raw()
        assert a == b and araw == braw, (b, a, braw, araw)
        # also from a state with the custom size selected and with a standard size selected
        for sel in (12, 0):
            st = dict(b, paper_size=sel, custom_width=0.123, custom_height=0.077)
            tiff_settings(st)
            export_sheet(dw, os.path.join(OUT, "s1.png"), dpi=50)
            got = tiff_settings()
            assert got == st, (st, got)
        tiff_settings(b)
        assert tiff_settings() == b and raw() == braw, (b, tiff_settings(), braw, raw())
        eq(size, (1654, 1169), 2)
        return b
    T("export png 100 dpi leaves EVERY TIFF option as it was (selector AND custom width/height)", tiff_keep)
    T("export pdf / dxf", lambda: [eq(os.path.getsize(export_sheet(dw, os.path.join(OUT, "s1" + x))) > 1000, True) for x in (".pdf", ".dxf")])
    T("export other sheets", lambda: [os.path.basename(export_sheet(dw, os.path.join(OUT, n + ".png"), dpi=80, sheet_name=n)) for n in ("S2", "S3")])
    T("TIFF export options restored", lambda: eq(sw.GetUserPreferenceIntegerValue(K.swTiffScreenOrPrintCapture), TIFF0))
    T("save / close / open_drawing", lambda: (save_as(dw, os.path.join(OUT, "P.SLDDRW")), close(dw), eq(len(views(open_drawing(os.path.join(OUT, "P.SLDDRW")), "Sheet1")) >= 5, True))[2])
    T("dims survive reopen", lambda: eq(len(view_dims(view(active_doc(), "Drawing View1"))) >= 5, True))
    close_all()


TIFF0 = sw.GetUserPreferenceIntegerValue(K.swTiffScreenOrPrintCapture)
AUTO0 = sw.GetUserPreferenceToggle(K.swAutomaticScaling3ViewDrawings)


def build_asm():
    pa, pb, ps, ptop = (os.path.join(OUT, n) for n in ("dA.SLDPRT", "dB.SLDPRT", "dS.SLDASM", "dTop.SLDASM"))
    d = new_part(); sk = Sketch(d, "Top Plane"); sk.rect(0, 0, 40, 20); extrude(d, sk.close(), 10)
    add_config(d, "Tall"); set_dim(d, "D1@Boss-Extrude1", 30); rebuild(d); show_config(d, "Default")
    for k, val in (("PartNo", "200-A"), ("Cost", "2.50"), ("Description", "Block A")):
        set_prop(d, k, val)
    save_as(d, pa); close(d)
    d = new_part(); sk = Sketch(d, "Top Plane"); sk.circle(0, 0, 10); extrude(d, sk.close(), 30)
    for k, val in (("PartNo", "100-B"), ("Cost", "1.20"), ("Description", "Cylinder B")):
        set_prop(d, k, val)
    save_as(d, pb); close(d)
    a = new_assembly()
    add_component(a, pb, (0, 0, 0), fixed=True); add_component(a, pb, (30, 0, 0), fixed=True)
    for k, val in (("PartNo", "300-S"), ("Cost", "5.00"), ("Description", "Sub S")):
        set_prop(a, k, val)
    save_as(a, ps); close(a)
    a = new_assembly()
    add_component(a, pa, (0, 0, 0), fixed=True)
    add_component(a, pa, (60, 0, 0), config="Tall", fixed=True)
    add_component(a, pb, (20, 0, 60), fixed=True)
    add_component(a, ps, (120, 0, 0), fixed=True)
    add_component(a, ps, (120, 0, 60), fixed=True)
    add_config(a, "Alt"); show_config(a, "Default")
    save_as(a, ptop); close_all()
    return ptop


def asm_tests():
    ptop = T("build assembly", build_asm)
    dw = T("new_drawing A2", lambda: new_drawing("A2", (1, 1)))
    v = T("model_view top of assembly", lambda: model_view(dw, ptop, "top", at=(150, 300)))
    T("view_components", lambda: eq(sorted(c.Name2 for c in view_components(v)), ["dA-1", "dA-2", "dB-1", "dS-1/dB-1", "dS-1/dB-2", "dS-2/dB-1", "dS-2/dB-2"]))
    T("component edges map to the sheet through comp_to_asm", lambda: eq(to_sheet(v, comp_to_asm(component_named(v, "dA-2"), (0, 0, 0))), to_sheet(v, (60, 0, 0)), 1e-9))
    T("view_edges(v, comp): sheet coordinates include the component placement", lambda: eq(sorted(round(e["s_mid"][0] - to_sheet(v, (60, 0, 0))[0], 6) for e in view_edges(v, component_named(v, "dA-2"))), [0.0, 20.0, 20.0, 40.0]))

    def side_on():
        # a cylinder seen from the side has NO visible edges, only silhouette edges (ISilhouetteEdge), and
        # view_components() can miss it; vertices of a component come translated by the view position
        vf = model_view(dw, ptop, "front", at=(480, 60))
        asm = open_doc(ptop); activate(dw)
        cb = component(asm, "dB-1")
        sil = view_edges(vf, cb, silhouettes=True)
        eq(sorted(round(e["s1"][0] - to_sheet(vf, (20, 0, 60))[0], 6) for e in sil), [-10.0, 10.0])
        eq([round(e["length"], 6) for e in sil], [30.0, 30.0])
        n = add_note(dw, '$PRPMODEL:"PartNo"', at=(520, 20), v=vf, attach=sil[0])
        eq(n["text"], "100-B")
        ca = component(asm, "dA-2")
        vv = view_vertices(vf, ca)
        eq(len(vv) >= 2, True)
        for x in vv:
            eq(all(-1e-6 <= x["p"][k] <= (40, 30, 20)[k] + 1e-6 for k in range(3)), True)
            eq(x["s"], to_sheet(vf, comp_to_asm(ca, x["p"])), 1e-9)
        delete_view(dw, vf)
        return len(sil), len(vv)
    T("silhouette edges of a side-on cylinder, note leader on one, component vertices", side_on)
    T("component_at (ray through the paper)", lambda: (eq(component_at(dw, v, to_sheet(v, (70, 5, -10))), "dA-2"), eq(component_at(dw, v, to_sheet(v, (20, 0, 60))), "dB-1"),
                                                       eq(component_at(dw, v, to_sheet(v, (150, 0, 0))), "dS-1/dB-2"), eq(component_at(dw, v, to_sheet(v, (95, 0, 30))), None)))
    T("show_component hide / show in one view", lambda: (eq(show_component(dw, v, "dB-1", False), ["dB-1"]), eq("dB-1" in [c.Name2 for c in view_components(v)], False),
                                                         eq(show_component(dw, v, "dB-1", True), []), eq("dB-1" in [c.Name2 for c in view_components(v)], True)))
    b = T("insert_bom top-level, grouped", lambda: insert_bom(dw, v, kind="top", config="Default", at=(300, 400), grouping="one"))
    T("  rows: A x2 (both configurations), B x1, S x2", lambda: eq(sorted((r["PART NUMBER"], r["QTY."]) for r in table_dicts(b)), [("dA", "2"), ("dB", "1"), ("dS", "2")]))
    T("  bom_options", lambda: (eq(bom_options(b)["kind"], "top"), eq(bom_options(b)["grouping"], "one"), eq(bom_options(b)["keep_item_numbers"], False)))
    T("bom_set_column -> PartNo property", lambda: (bom_set_column(dw, b, 1, prop="PartNo"), eq(sorted(r["PartNo"] for r in table_dicts(b)), ["100-B", "200-A", "300-S"]))[1])
    T("bom_columns", lambda: eq([c["type"] for c in bom_columns(b)], ["item", "property", "property", "quantity"]))
    T("bom_sort literal ascending, items renumbered", lambda: eq([r[:2] for r in bom_sort(dw, b, "PartNo", ascending=True)[1:]], [["1", "100-B"], ["2", "200-A"], ["3", "300-S"]]))
    T("  sort survives a rebuild", lambda: (dw.ForceRebuild3(False), eq([r[1] for r in table_rows(b)[1:]], ["100-B", "200-A", "300-S"]))[1])
    T("bom_sort descending keeping item numbers", lambda: eq([r[:2] for r in bom_sort(dw, b, "PartNo", ascending=False, keep_item_numbers=True)[1:]], [["3", "300-S"], ["2", "200-A"], ["1", "100-B"]]))
    T("bom_sort ascending again", lambda: eq([r[:2] for r in bom_sort(dw, b, "PartNo", ascending=True, keep_item_numbers=False)[1:]], [["1", "100-B"], ["2", "200-A"], ["3", "300-S"]]))
    T("bom_rows components (non-balloon mapping)", lambda: eq([(r["item"], r["components"]) for r in bom_rows(b)], [("1", ["dB-1"]), ("2", ["dA-1", "dA-2"]), ("3", ["dS-1", "dS-2"])]))
    T("bom_item_of: instance, child of a sub-assembly, file name", lambda: eq([bom_item_of(b, "dA-2"), bom_item_of(b, "dS-2/dB-1"), bom_item_of(b, "dB.SLDPRT")], ["2", "3", "1"]))
    T("bom_add_column Cost (property)", lambda: (bom_add_column(dw, b, "Cost", prop="Cost"), eq([r["Cost"] for r in table_dicts(b)], ["1.20", "2.50", "5.00"]))[1])
    T("bom_add_column equation Cost x Qty", lambda: (bom_add_column(dw, b, "Total", equation="{2}`Cost`*'QTY.'"), eq([r["Total"] for r in table_dicts(b)], ["1.20", "5.00", "10.00"]))[1])
    T("bom_total = 16.20", lambda: eq(bom_total(dw, b, "Total")[1:], ("16.20", 16.2)))

    def ball():
        bl = auto_balloon(dw, v, ignore_multiple=False)
        for x in bl:
            eq(x["text"], bom_item_of(b, x["component"]))
        eq([r[1] for r in table_rows(b)[1:4]], ["100-B", "200-A", "300-S"])          # BOM order untouched
        return sorted((x["text"], x["component"]) for x in bl)
    T("auto_balloon: every balloon = item of its component, BOM not reordered", ball)

    def one_balloon():
        c = component_named(v, "dA-2")
        e = view_edges(v, c)[0]
        x = add_balloon(dw, v, e, at=(60, 380))
        return eq((x["text"], x["component"]), ("2", "dA-2"))
    T("add_balloon on an edge of dA-2 -> item 2", one_balloon)
    T("balloons(v) lists them", lambda: eq(len(balloons(v)) >= 6, True))

    T("$PRPMODEL note attached to an edge of dA-2", lambda: eq(add_note(dw, '$PRPMODEL:"PartNo" / $PRPMODEL:"Cost"', (60, 395), v=v, attach=view_edges(v, component_named(v, "dA-2"))[0])["text"], "200-A / 2.50"))
    v2 = T("second view (iso)", lambda: model_view(dw, ptop, "iso", at=(150, 120), scale=(1, 2)))
    b2 = T("insert_bom separate configurations, start 10 step 5", lambda: insert_bom(dw, v2, kind="top", config="Default", at=(300, 250), grouping="separate", start=10, increment=5))
    T("  A listed per configuration; items 10, 15, 20, 25", lambda: (eq(sorted(r["QTY."] for r in table_dicts(b2)), ["1", "1", "1", "2"]), eq(sorted(int(r["ITEM NO."]) for r in table_dicts(b2)), [10, 15, 20, 25])))
    v3 = T("third view", lambda: model_view(dw, ptop, "front", at=(450, 120), scale=(1, 2)))
    b3 = T("insert_bom parts only", lambda: insert_bom(dw, v3, kind="parts", config="Default", at=(300, 170)))
    T("  B counted through the sub-assemblies: 1 + 2*2 = 5", lambda: eq(sorted((r["PART NUMBER"], r["QTY."]) for r in table_dicts(b3)), [("dA", "2"), ("dB", "5")]))
    v4 = T("fourth view", lambda: model_view(dw, ptop, "right", at=(500, 300), scale=(1, 2)))
    b4 = T("insert_bom indented", lambda: insert_bom(dw, v4, kind="indented", config="Default", at=(300, 100)))
    T("  indented shows the children with detailed numbering", lambda: eq(sum(1 for r in table_dicts(b4) if "." in r["ITEM NO."]) >= 1, True))
    T("follow_assembly_order flag", lambda: (setattr(bom_feature(b4), "FollowAssemblyOrder2", True), eq(bom_options(b4)["follow_assembly_order"], True))[1])
    T("alternate_position", lambda: eq(view_info(alternate_position(dw, v4, "Alt"))["type"], "alternate"))
    T("tables(dw) lists 4 BOMs", lambda: eq(sorted(t["type"] for t in tables(dw)), [2, 2, 2, 2]))
    T("export", lambda: os.path.basename(export_sheet(dw, os.path.join(OUT, "asm.png"), dpi=80)))
    T("automatic view scaling option restored", lambda: eq(sw.GetUserPreferenceToggle(K.swAutomaticScaling3ViewDrawings), AUTO0))
    T("save", lambda: os.path.basename(save_as(dw, os.path.join(OUT, "dTop.SLDDRW"))))
    close_all()


def component_named(v, name):
    return [c for c in view_components(v) if c.Name2 == name][0]


if WHICH in ("all", "part"):
    part_tests()
if WHICH in ("all", "asm"):
    asm_tests()
bad = [n for n, ok in res if not ok]
print("\n%d checks, %d failed" % (len(res), len(bad)))
print("FAILED:", bad)
