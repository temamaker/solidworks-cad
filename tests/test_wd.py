"""Tests of swx_wd (weldments) against closed-form results.  python -u tests/test_wd.py [section ...]
Needs SOLIDWORKS; closes all open documents. Every check prints OK/FAIL with the numbers.
Sections: sketch profiles members orient std trim caps cutlist finders cope  (default: all).
The profile library used here lives in test_out/wd_lib; it is added to the weldment-profile file
locations for the 'profiles' section and removed again (the setting ends as it started)."""
import sys, math, traceback, os
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from swx import *
from swx_wd import *

OUT = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "test_out")
LIB = os.path.join(OUT, "wd_lib")
os.makedirs(OUT, exist_ok=True)
res = []
PI = math.pi
SECTIONS = [a for a in sys.argv[1:] if not a.startswith("-")]


def want(s):
    """Section switch; also restarts SOLIDWORKS between sections when it has grown (it leaks under automation)."""
    go = not SECTIONS or s in SECTIONS
    if go:
        try:
            print("-- section %s (SOLIDWORKS %.1f GB)" % (s, sw_process()[1]), flush=True)
            restart_sw(max_gb=4.0)
        except Exception as e:
            print("   restart check failed:", e)
    return go


def T(name, fn):
    try:
        r = fn(); print("OK  ", name, "->", repr(r)[:300], "[%.1f GB]" % sw_process()[1], flush=True); res.append((name, True)); return r
    except Exception as e:
        print("FAIL", name, "->", repr(e)[:500], flush=True); traceback.print_exc(limit=4); res.append((name, False)); return None


def eq(a, b, tol=1e-6, what=""):
    if abs(a - b) > tol:
        raise AssertionError("%s got %.9g expected %.9g (diff %.3g)" % (what, a, b, a - b))
    return round(a, 6)


def rel(a, b, tol=1e-6, what=""):
    if abs(a - b) > tol * abs(b):
        raise AssertionError("%s got %.9g expected %.9g (rel %.3g)" % (what, a, b, (a - b) / b))
    return round(a, 4)


def vol(doc):
    return mass_props(doc)["volume_mm3"]


def vols(doc):
    return sorted(round(b["volume_mm3"], 3) for b in body_masses(doc, 1.0))


def size(doc):
    b = bbox(doc)
    return tuple(round(b[1][i] - b[0][i], 6) for i in range(3))


sw = connect(); close_all()
ORIG_LOC = profile_locations()
print("weldment profile locations at start:", ORIG_LOC)

# profiles used by all sections (files only; no setting is touched here)
TUBE, A_TUBE = rect_tube_profile(LIB, "TEST", "TUBE", "60x90x10", 60, 90, 10, r_outer=5)       # rectangular tube, R5 outside corners
SQ, A_SQ = rect_tube_profile(LIB, "TEST", "TUBE", "40x40x4", 40, 40, 4)
PIPE, A_PIPE = pipe_profile(LIB, "TEST", "PIPE", "48x4", 48, 4)
ANG, A_ANG, C_ANG = angle_profile(LIB, "TEST", "ANGLE", "50x30x5", 50, 30, 5)
BAR = custom_profile(LIB, "TEST", "BAR", "20x10", lambda sk: sk.rect(-10, -5, 10, 5), points=[(10, 5), (-10, -5)])
A_BAR = 200.0


def new_path(build):
    """New part with one 3D sketch drawn by build(s). Returns (doc, sketch name, result of build)."""
    doc = new_part()
    s = Sketch3D(doc)
    r = build(s)
    return doc, s.close(), r


# =============================================================== 3D sketch
if want("sketch"):
    with fast_api():
        def t_lines():
            doc, name, _ = new_path(lambda s: (s.line((0, 0, 0), (300, 0, 0)), s.line((300, 0, 0), (300, 400, 0)),
                                               s.line((300, 400, 0), (300, 400, -120)), s.line((0, 0, 0), (0, 50, 0), construction=True)))
            segs = sketch3d_segments(doc, name)
            assert [s["name"] for s in segs] == ["Line1", "Line2", "Line3", "Line4"], segs
            eq(sketch_length(doc, name), 820.0, what="length without construction")
            eq(sketch_length(doc, name, construction=True), 870.0)
            assert segs[2]["p2"] == (300.0, 400.0, -120.0), segs[2]
            close(doc); return 820.0
        T("3D lines, names, total length", t_lines)

        def t_arcs():
            def build(s):
                a = s.arc3((100, 0, 0), (100, 0, -200), (200, 0, -100))            # half circle R100 in the XZ plane
                b = s.arc((0, 0, 0), (50, 0, 0), (0, 50, 0))                       # quarter R50 in XY
                c = s.arc((0, 0, 0), (50, 0, 0), (0, 50, 0), short=False)          # the other 270 deg
                d = s.tangent_arc((0, 0, 0), (1, 0, 0), (100, 100, 0))             # leaves along +X, R100, 90 deg
                e = s.tangent_arc((0, 0, 0), (0, 0, 1), (0, 60, 0))                # half circle R30 in the YZ plane
                return s.last_arc
            doc, name, last = new_path(build)
            by = {s["name"]: s for s in sketch3d_segments(doc, name)}
            L = [round(by["Arc%d" % i]["len"], 6) for i in range(1, 6)]
            exp = [PI * 100, PI * 50 / 2, PI * 50 * 1.5, PI * 100 / 2, PI * 30]
            for a, b in zip(L, exp):
                eq(a, b, 1e-6, "arc length")
            eq(last[1], 30.0); eq(last[2], 180.0)
            r = [round(by["Arc%d" % i]["r"], 6) for i in range(1, 6)]
            assert r == [100, 50, 50, 100, 30], r
            close(doc); return L
        T("arc3 / arc (short, long) / tangent_arc lengths", t_arcs)

        def t_path():
            pts = [(0, 0, 0), (0, 300, 0), (400, 300, 0), (400, 300, -250)]
            doc, name, segs = new_path(lambda s: s.path(pts, radius=40))
            assert [Sketch3D.name_of(x) for x in segs] == ["Line1", "Arc1", "Line2", "Arc2", "Line3"], [Sketch3D.name_of(x) for x in segs]
            exp = 300 + 400 + 250 - 4 * 40 + 2 * (PI * 40 / 2)
            eq(sketch_length(doc, name), exp, 1e-6, "filleted path length")
            close(doc); return exp
        T("path() with corner radius", t_path)

        def t_closed_path():
            pts = [(0, 0, 0), (500, 0, 0), (500, 0, -300), (0, 0, -300)]
            doc, name, segs = new_path(lambda s: s.path(pts, radius=60, closed=True))
            exp = 2 * (500 + 300) - 8 * 60 + 2 * PI * 60
            eq(sketch_length(doc, name), exp, 1e-6); assert len(sketch3d_segments(doc, name)) == 8
            close(doc); return exp
        T("closed path() with corner radius", t_closed_path)

        def t_relations():
            doc = new_part()
            s = Sketch3D(doc)
            a, b, c = s.polyline([(0, 0, 0), (310, 5, 3), (300, 190, -8), (305, 210, -260)], merge=True)
            s.relate([s.end(a, 0), ORIGIN], "sgCOINCIDENT")
            s.relate([a], "sgALONGX3D"); s.relate([b], "sgALONGY3D"); s.relate([c], "sgALONGZ3D")
            s.dim([a], "LX"); s.dim([b], "LY"); s.dim([c], "LZ")
            st = s.status()
            name = s.close()
            set_dim(doc, "LX@" + name, 300); set_dim(doc, "LY@" + name, 200); set_dim(doc, "LZ@" + name, 250)
            assert rebuild(doc) == []
            ss = sketch3d_segments(doc, name)
            for got, expd in zip([ss[0]["p2"], ss[1]["p2"]], [(300, 0, 0), (300, 200, 0)]):
                assert math.dist(got, expd) < 1e-6, (got, expd)
            eq(abs(ss[2]["p2"][2]), 250.0); eq(ss[2]["p2"][0], 300.0); eq(ss[2]["p2"][1], 200.0)
            assert st == "full", st
            close(doc); return st, [s_["p2"] for s_ in ss]
        T("3D relations along X/Y/Z + driving dimensions -> fully defined", t_relations)

        def t_rel_more():
            doc = new_part()
            s = Sketch3D(doc)
            a = s.line((0, 0, 0), (200, 0, 0))
            b = s.line((0, 100, 30), (150, 120, 60))
            c = s.line((0, 0, 0), (10, 90, 15))
            s.relate([s.end(a, 0), ORIGIN], "sgCOINCIDENT"); s.relate([a], "sgALONGX3D")
            s.relate([a, b], "sgPARALLEL"); s.relate([a, c], "sgPERPENDICULAR")
            name = s.close()
            ss = {x["name"]: x for x in sketch3d_segments(doc, name)}
            close(doc)
            def d(n): return [ss[n]["p2"][i] - ss[n]["p1"][i] for i in range(3)]
            eq(abs(d("Line2")[0]), ss["Line2"]["len"], 1e-6, "parallel to X")
            eq(d("Line3")[0], 0.0, 1e-6, "perpendicular to X")
            return ss["Line2"]["len"], d("Line3")
        T("3D relations parallel / perpendicular", t_rel_more)

        def t_onplane():
            doc = new_part()
            s = Sketch3D(doc)
            a = s.line((0, 0, 0), (200, 37, 0))
            b = s.line((200, 37, 0), (350, 80, -90))
            s.relate([s.end(a, 1), s.end(b, 0)], "sgMERGEPOINTS")
            s.relate([s.end(a, 0), ORIGIN], "sgCOINCIDENT")
            s.relate([b, ("Front Plane", "PLANE")], "sgCOINCIDENT")           # line b onto the Front plane (z = 0)
            d = s.dim([a, b], "ANG", at=(150, 100, 0))
            name = s.close()
            z_before = sketch3d_segments(doc, name)[1]["p2"][2]
            set_dim(doc, "ANG@" + name, 120.0)
            assert rebuild(doc) == []
            ss = {x["name"]: x for x in sketch3d_segments(doc, name)}
            eq(z_before, 0.0, 1e-6, "line put on the Front plane"); eq(ss["Line2"]["p2"][2], 0.0, 1e-6, "and it stays there")
            v1 = [ss["Line1"]["p1"][i] - ss["Line1"]["p2"][i] for i in range(3)]; v2 = [ss["Line2"]["p2"][i] - ss["Line2"]["p1"][i] for i in range(3)]
            ang = math.degrees(math.acos(sum(x * y for x, y in zip(v1, v2)) / (ss["Line1"]["len"] * ss["Line2"]["len"])))
            close(doc)
            eq(ang, 120.0, 1e-6, "driven angle between the two lines")
            return round(ang, 4)
        T("line on plane + angle dimension between 3D lines", t_onplane)

# =============================================================== profiles and library
if want("profiles"):
    def t_files():
        for p in (TUBE, SQ, PIPE, ANG, BAR):
            assert os.path.isfile(p), p
        assert TUBE == os.path.join(LIB, "TEST", "TUBE", "60x90x10.sldlfp")
        eq(A_TUBE, 60 * 90 - (4 - PI) * 25 - 40 * 70)
        return A_TUBE, A_SQ, A_PIPE, A_ANG
    T("profile files saved as <lib>/Standard/Type/Size.sldlfp", t_files)

    def t_loc():
        before = profile_locations()
        a1 = add_profile_location(LIB); a2 = add_profile_location(LIB)
        mid = profile_locations()
        assert a1 is True and a2 is False, (a1, a2)
        assert mid == before + [LIB], mid
        rows = [r for r in std_profiles("TEST")]
        assert {(r["type"], r["size"]) for r in rows} >= {("TUBE", "60x90x10"), ("PIPE", "48x4")}, rows
        try:
            got = std_profile("TEST", "TUBE", "40x40x4")
            assert got[0].lower() == SQ.lower() and got[1] == "", (got, SQ)
        finally:
            r1 = remove_profile_location(LIB); r2 = remove_profile_location(LIB)
        assert r1 is True and r2 is False, (r1, r2)
        assert profile_locations() == before, profile_locations()
        return before, mid
    T("add/remove profile location is idempotent and restores the setting", t_loc)

# =============================================================== structural members
if want("members"):
    with fast_api():
        def t_straight():
            doc, name, _ = new_path(lambda s: s.line((0, 0, 0), (0, 0, 750)))
            f = structural_member(doc, TUBE, group(["Line1"]), sketch=name)
            eq(vol(doc), A_TUBE * 750, 1e-3)
            set_material(doc, "1060 Alloy")
            m = mass_props(doc)["mass_g"]; rel(m, A_TUBE * 750 * 0.0027)
            assert len(bodies(doc)) == 1 and member_bodies(doc, f)[0].Name == f.Name      # one body: no [n] suffix
            nm = f.Name; close(doc); return nm, m
        T("straight member: volume = area x length, mass with material", t_straight)

        RECT = [(0, 0, 0), (800, 0, 0), (800, 0, 500), (0, 0, 500)]

        def frame(corner, prof=TUBE, **kw):
            doc, name, _ = new_path(lambda s: s.polyline(RECT, closed=True))
            f = structural_member(doc, prof, group(["Line1", "Line2", "Line3", "Line4"], corner=corner, **kw), sketch=name)
            return doc, f

        def t_miter():
            doc, f = frame("miter")
            rel(vol(doc), A_TUBE * 2600, 1e-5)       # mitre faces cut the R5 corners in ellipses: SOLIDWORKS integrates to ~3e-6
            v = vols(doc); assert len(v) == 4
            rel(v[0], A_TUBE * 500, 1e-5); rel(v[3], A_TUBE * 800, 1e-5)
            assert member_groups(doc, f)[0]["corner"] == "miter"
            s = size(doc); r = (s, v)
            close(doc); return r
        T("mitred rectangle: volume = area x perimeter, each member = area x its line", t_miter)

        def t_butt(corner, gap=0.0):
            # open L: Line1 along +X (600), Line2 along +Y (400), square tube 40
            doc, name, _ = new_path(lambda s: (s.line((0, 0, 0), (600, 0, 0)), s.line((600, 0, 0), (600, 400, 0))))
            f = structural_member(doc, SQ, group(["Line1", "Line2"], corner=corner, gap=gap), sketch=name)
            L = {}
            for b in body_masses(doc, 1.0):
                dx = b["box"][1][0] - b["box"][0][0]; dy = b["box"][1][1] - b["box"][0][1]
                L["Line1" if dx > dy else "Line2"] = round(b["volume_mm3"] / A_SQ, 6)
            close(doc); return L
        b1 = T("butt1 on an open L (first segment, second segment lengths)", lambda: t_butt("butt1"))
        b2 = T("butt2 on an open L", lambda: t_butt("butt2"))

        def t_butt_conv():
            # one member runs through (+ half width 20), the other stops at its face (- 20)
            # square tube 40, wall 4. butt1: the FIRST segment runs through to the outside (+20), the second
            # stops on its face (-20). butt2: the SECOND runs through, but only as far as the first one's
            # far face... measured: first -20, second +20.
            assert b1 == {"Line1": 620.0, "Line2": 380.0}, b1
            assert b2 == {"Line1": 580.0, "Line2": 420.0}, b2
            return b1, b2
        T("butt1 / butt2 convention: which segment runs through", t_butt_conv)

        def t_butt_gap():
            g = t_butt("butt1", gap=4.0)
            thr = max(b1, key=b1.get); cut_ = min(b1, key=b1.get)
            eq(g[thr], b1[thr], 1e-6, "through member unchanged"); eq(g[cut_], b1[cut_] - 4.0, 1e-6, "butting member pulled back by the gap")
            return g
        T("gap within group (butt): the butting member is shortened by the gap", t_butt_gap)

        def t_none():
            doc, f = frame("none", prof=BAR)
            v = vols(doc)
            eq(v[0], A_BAR * 500, 1e-3); eq(v[3], A_BAR * 800, 1e-3)       # untrimmed, overlapping at the corners
            close(doc); return v
        T("corner 'none': members keep the full line length (they overlap)", t_none)

        def t_gap():
            doc, f = frame("miter", prof=BAR, gap=6.0)
            v = vol(doc)
            lost = (A_BAR * 2600 - v) / A_BAR / 8          # length lost per member end
            close(doc)
            eq(lost, 3.0 * math.sqrt(2), 1e-3, "mitre gap g is measured square to the mitre plane: each end loses (g/2)/sin(45)")
            return lost
        T("gap within group (mitre, 90 deg corner): each member end shortened by (gap/2)/sin(half angle)", t_gap)

        def t_arc_member():
            R = 200.0
            def build(s):
                s.line((0, 0, 0), (300, 0, 0)); s.tangent_arc((300, 0, 0), (1, 0, 0), (300, 0, -2 * R)); s.line((300, 0, -2 * R), (0, 0, -2 * R))
            doc, name, _ = new_path(build)
            f = structural_member(doc, TUBE, group(["Line1", "Arc1", "Line2"], corner="butt1"), sketch=name)
            v = vols(doc)
            assert len(v) == 3
            eq(v[0], A_TUBE * 300, 1e-2); rel(v[2], A_TUBE * PI * R, 1e-7)
            close(doc); return v
        T("arc member (symmetric profile): volume = area x arc length; tangent joints cut square", t_arc_member)

        def t_merge_arcs():
            R = 200.0
            def build(s):
                s.line((0, 0, 0), (300, 0, 0)); s.tangent_arc((300, 0, 0), (1, 0, 0), (300, 0, -2 * R)); s.line((300, 0, -2 * R), (0, 0, -2 * R))
            doc, name, _ = new_path(build)
            f = structural_member(doc, PIPE, group(["Line1", "Arc1", "Line2"], merge_arcs=True), sketch=name)
            n = len(bodies(doc)); v = vol(doc)
            rel(v, A_PIPE * (600 + PI * R), 1e-7)
            close(doc); assert n == 1, n; return n, v
        T("merge_arcs: bent pipe is one body, volume = area x path length", t_merge_arcs)

        def t_two_groups():
            # T joint: a post standing on the middle of a beam, in one feature: later group is trimmed by the earlier
            def build(s):
                s.line((0, 0, 0), (600, 0, 0)); s.line((300, 0, 0), (300, 400, 0))
            doc, name, _ = new_path(build)
            f = structural_member(doc, SQ, [group(["Line1"]), group(["Line2"])], sketch=name)
            v = vols(doc)
            eq(v[1], A_SQ * 600, 1e-3); eq(v[0], A_SQ * (400 - 20), 1e-3, "post trimmed to the beam's outer face")
            close(doc)
            doc, name, _ = new_path(build)
            f = structural_member(doc, SQ, [group(["Line1"]), group(["Line2"], gap_other=5.0)], sketch=name)
            v2 = vols(doc)
            eq(v2[0], A_SQ * (400 - 20 - 5), 1e-3, "gap to other groups")
            close(doc); return v, v2
        T("two groups in one feature: later group trimmed by earlier; gap_other", t_two_groups)

        def t_parallel_group():
            def build(s):
                s.line((0, 0, 0), (0, 300, 0)); s.line((200, 0, 0), (200, 300, 0)); s.line((400, 0, 50), (400, 250, 50))
            doc, name, _ = new_path(build)
            f = structural_member(doc, PIPE, group(["Line1", "Line2", "Line3"], corner="none"), sketch=name)
            v = vols(doc); eq(sum(v), A_PIPE * 850, 1e-3)
            close(doc); return v
        T("one group of parallel disjoint lines", t_parallel_group)

# =============================================================== orientation: pierce point, rotation, mirror, alignment
if want("orient"):
    with fast_api():
        def one(prof=ANG, line=((0, 0, 0), (0, 0, 400)), **kw):
            pierce = kw.pop("pierce", None)
            doc, name, _ = new_path(lambda s: (s.line(*line), s.line((0, 0, 0), (100, 100, 0), construction=True)))
            f = structural_member(doc, prof, group(["Line1"], **kw), sketch=name, pierce=pierce)
            return doc, f

        def com_xy(doc):
            c = mass_props(doc)["com_mm"]; return (round(c[0], 4), round(c[1], 4), round(c[2], 4))

        def t_default():
            doc, f = one()
            c = com_xy(doc); bx = bbox(doc); pts = profile_points(doc, f)
            close(doc); return c, bx, pts
        d0 = T("angle profile on a +Z line: default placement (centroid, box, profile points)", t_default)

        def t_rot():
            doc, f = one(angle=90.0)
            c = com_xy(doc); close(doc)
            # rotation by +90: (x, y) -> (-y, x) or (y, -x); record which
            c0 = d0[0]
            ccw = abs(c[0] + c0[1]) < 1e-3 and abs(c[1] - c0[0]) < 1e-3
            cw = abs(c[0] - c0[1]) < 1e-3 and abs(c[1] + c0[0]) < 1e-3
            assert ccw or cw, (c, c0)
            return c, "ccw about +Z" if ccw else "cw about +Z"
        T("angle=90 rotates the profile about the path", t_rot)

        def t_mirror():
            out = {}
            for ax in ("horizontal", "vertical"):
                doc, f = one(mirror=ax)
                out[ax] = com_xy(doc); close(doc)
            c0 = d0[0]
            assert out["horizontal"] != out["vertical"]
            for ax, c in out.items():
                flipped_x = abs(c[0] + c0[0]) < 1e-3 and abs(c[1] - c0[1]) < 1e-3
                flipped_y = abs(c[0] - c0[0]) < 1e-3 and abs(c[1] + c0[1]) < 1e-3
                assert flipped_x or flipped_y, (ax, c, c0)
                out[ax] = (c, "flips model x" if flipped_x else "flips model y")
            return out
        T("mirror horizontal / vertical", t_mirror)

        def t_pierce():
            doc, f = one(pierce=(50, 0))
            c = com_xy(doc); close(doc)
            c0 = d0[0]
            shift = (round(c[0] - c0[0], 4), round(c[1] - c0[1], 4))
            eq(math.hypot(*shift), 50.0, 1e-3, "member shifts by the pierce point offset")
            return shift
        T("pierce point (50, 0) of the angle: member shifts 50 mm", t_pierce)

        def t_align():
            out = {}
            for ax in ("horizontal", "vertical"):
                doc, f = one(prof=BAR, align="Line2", align_axis=ax)
                s = size(doc); out[ax] = s; close(doc)
            # BAR 20 (horizontal) x 10 (vertical); Line2 runs along (1,1,0): the aligned axis lies along it
            for ax, s in out.items():
                eq(s[0], s[1], 1e-6, "box is symmetric in x/y when an axis lies on the diagonal")
            eq(out["horizontal"][0], (20 + 10) / math.sqrt(2), 1e-6)
            return out
        T("align horizontal/vertical axis with a sketch line", t_align)

        def t_align_dir():
            doc, f = one(prof=BAR, align="Line2", align_axis="vertical", line=((0, 0, 0), (0, 0, 400)))
            # vertical (10 mm side direction = profile y) along (1,1,0): faces 20 wide are normal to (1,1,0)
            fs = [x for x in faces(doc) if x["type"] == "plane" and abs(x["area"] - 20 * 400) < 1e-3]
            n = fs[0]["normal"]; close(doc)
            eq(abs(n[0]), 1 / math.sqrt(2), 1e-6); eq(abs(n[1]), 1 / math.sqrt(2), 1e-6)
            assert n[0] * n[1] > 0, n
            return n
        T("align_axis='vertical': profile y axis runs along the reference line", t_align_dir)

        def t_align_edge():
            # second member aligned with a MODEL EDGE: the 50 mm edge of a member that lies along (1,1,0)
            def build(s):
                s.line((0, 0, 0), (300, 300, 0)); s.line((500, 0, 0), (500, 0, 400))
            doc, name, _ = new_path(build)
            structural_member(doc, BAR, group(["Line1"]), sketch=name)
            e = [x for x in edges(doc) if x["type"] == "line" and abs(x["length"] - math.hypot(300, 300)) < 1e-6][0]["obj"]
            structural_member(doc, BAR, group(["Line2"], align=e, align_axis="horizontal"), sketch=name)
            b = max(body_masses(doc, 1.0), key=lambda b: b["box"][1][2])
            sx = b["box"][1][0] - b["box"][0][0]; sy = b["box"][1][1] - b["box"][0][1]
            close(doc)
            eq(sx, 30 / math.sqrt(2), 1e-6); eq(sy, 30 / math.sqrt(2), 1e-6)
            return sx, sy
        T("align with a model edge", t_align_edge)

# =============================================================== standard library
if want("std"):
    with fast_api():
        def t_list():
            rows = std_profiles(roots=ORIG_LOC)
            if not rows:
                return "skipped (no weldment profile library installed)"
            stds = sorted({r["standard"] for r in rows})
            assert "iso" in [s.lower() for s in stds] and "ansi inch" in [s.lower() for s in stds], stds
            iso = [(r["type"], r["size"], r["config"]) for r in rows if r["standard"].lower() == "iso"]
            return stds, iso[:8]
        T("std_profiles lists the installed library", t_list)

        def t_use(std, typ):
            rows = [r for r in std_profiles(std, roots=ORIG_LOC) if r["type"].lower() == typ]
            if not rows:
                return "skipped (no %s/%s in the installed library)" % (std, typ)
            r = rows[0]
            if r["size"] is None:
                cfgs = profile_configs(r["path"]); path, cfg = std_profile(std, typ, cfgs[0], roots=ORIG_LOC)
            else:
                cfgs = [x["size"] for x in rows]; path, cfg = r["path"], ""
            doc, name, _ = new_path(lambda s: s.line((0, 0, 0), (0, 0, 500)))
            f = structural_member(doc, path, group(["Line1"]), sketch=name, config=cfg)
            ends = [x for x in faces(doc) if x["type"] == "plane" and abs(abs(x["normal"][2]) - 1) < 1e-9]
            a = ends[0]["area"]; v = vol(doc)
            rel(v, a * 500, 1e-9, "volume = end-face area x length")
            nm = f.Name; s = size(doc); close(doc)
            return nm, cfgs[:4], s, round(a, 3)
        T("iso square tube from the library", lambda: t_use("iso", "square tube"))
        T("ansi inch pipe from the library", lambda: t_use("ansi inch", "pipe"))

# =============================================================== trim / extend
if want("trim"):
    with fast_api():
        def tee(post_top=(300, 400, 0), beam=SQ, post=SQ):
            """Beam along X (0..600) and a post from the beam's axis up to post_top, as TWO features: they overlap."""
            doc, name, _ = new_path(lambda s: (s.line((0, 0, 0), (600, 0, 0)), s.line((300, 0, 0), post_top)))
            structural_member(doc, beam, group(["Line1"]), sketch=name)
            structural_member(doc, post, group(["Line2"]), sketch=name)
            return doc

        def post_body(doc):
            return max(body_masses(doc, 1.0), key=lambda b: b["box"][1][1])

        def t_untrimmed():
            doc = tee(); v = post_body(doc)["volume_mm3"]; close(doc)
            eq(v, A_SQ * 400, 1e-3); return v
        T("separate features do not trim each other", t_untrimmed)

        def t_face(gap=0.0):
            doc = tee()
            top = face_at(doc, (100, 20, 0), normal=(0, 1, 0))
            f = trim_extend(doc, post_body(doc)["obj"], top, gap=gap)
            b = post_body(doc); v = b["volume_mm3"]; nm = (f.Name, b["name"]); close(doc)
            eq(v, A_SQ * (380 - gap), 1e-3, "post cut by the plane of the beam's top face"); return nm, v
        T("trim to a planar face", t_face)
        T("trim to a planar face with weld gap 5", lambda: t_face(5.0))

        def t_face_inclined():
            top_pt = (300 + 150, 400, 80)
            doc = tee(post_top=top_pt)
            top = face_at(doc, (100, 20, 0), normal=(0, 1, 0))
            trim_extend(doc, post_body(doc)["obj"], top)
            v = post_body(doc)["volume_mm3"]; close(doc)
            L = math.dist((300, 0, 0), top_pt)
            rel(v, A_SQ * L * (400 - 20) / 400, 1e-7, "oblique planar cut: area x axial length"); return v
        T("inclined member trimmed to a planar face: volume = area x axial length", t_face_inclined)

        def t_through():
            # post drawn THROUGH the beam (y -200..400): the face trim keeps the piece below as an off-cut body
            doc = tee(post_top=(300, 400, 0))
            close(doc)
            doc, name, _ = new_path(lambda s: (s.line((0, 0, 0), (600, 0, 0)), s.line((300, -200, 0), (300, 400, 0))))
            structural_member(doc, SQ, group(["Line1"]), sketch=name)
            structural_member(doc, SQ, group(["Line2"]), sketch=name)
            trim_extend(doc, body_on_segment(doc, (300, -200, 0), (300, 400, 0), frac=0.9), face_at(doc, (100, 20, 0), normal=(0, 1, 0)), gap=2.0)
            n1 = len(bodies(doc))
            off = [b["obj"] for b in body_masses(doc, 1.0) if b["box"][1][1] < 22.1 and b["box"][0][1] < -100]
            assert n1 == 3 and len(off) == 1, (n1, len(off))
            delete_bodies(doc, off)
            v = vols(doc); cl = cut_list(doc); close(doc)
            assert len(v) == 2, v
            eq(v[0], A_SQ * 378, 1e-3, "kept piece: 22..400"); eq(v[1], A_SQ * 600, 1e-3)
            assert sorted(it["length"] for it in cl) == [378.0, 600.0], cl
            return n1, v
        T("trim of a member that runs through the boundary leaves an off-cut; delete_bodies removes it", t_through)

        def t_body(coped):
            doc = tee()
            beam = min(body_masses(doc, 1.0), key=lambda b: b["box"][1][1])["obj"]
            trim_extend(doc, post_body(doc)["obj"], beam, coped=coped)
            v = post_body(doc)["volume_mm3"]; close(doc)
            eq(v, A_SQ * 380, 1e-3); return v
        T("trim to a body (simple cut)", lambda: t_body(False))
        T("trim to a body (coped cut) - same on flat faces", lambda: t_body(True))

        def cope_cf(R=24.0, h=20.0, w=4.0, L=400.0, n=200000):
            # hollow square post (half side h, wall w) standing on a round pipe radius R: the cut follows y = sqrt(R^2 - z^2)
            tot = 0.0
            for i in range(n):
                z = -h + (i + 0.5) * 2 * h / n
                width = 2 * h if abs(z) > h - w else 2 * w
                tot += math.sqrt(R * R - z * z) * width * (2 * h / n)
            return A_SQ * L - tot

        def t_curved(coped):
            doc = tee(beam=PIPE)
            pipe = min(body_masses(doc, 1.0), key=lambda b: b["box"][1][1])["obj"]
            trim_extend(doc, post_body(doc)["obj"], pipe, coped=coped)
            v = post_body(doc)["volume_mm3"]
            both = vol(doc); parts = sum(vols(doc)); close(doc)
            return v, both, parts
        cs = T("trim to a curved body (pipe), simple", lambda: t_curved(False))
        cc = T("trim to a curved body (pipe), coped", lambda: t_curved(True))

        def t_curved_check():
            # MEASURED DEAD END: through the API a curved boundary body always gives a FLAT end just clear of
            # the pipe (0.29 mm above the crown of a d48 pipe), whatever the coped-cut option says
            eq(cc[0], cs[0], 1e-6, "coped flag has no effect through the API")
            assert A_SQ * (400 - 24.5) < cs[0] < A_SQ * (400 - 24), cs
            return cc[0], cope_cf(), cs[0]
        T("curved boundary body through the API: flat cut at the crown (coped option ignored)", t_curved_check)

        def t_cope_workaround():
            doc = tee(beam=PIPE)
            post = post_body(doc)["obj"]
            sk = Sketch(doc, "Right Plane"); x, y = sk.to_sketch(0, 0, 0); sk.circle(x, y, 24.0); name = sk.close()
            cut_scoped(doc, name, post)
            bs = body_masses(doc, 1.0); v = max(bs, key=lambda b: b["box"][1][1])["volume_mm3"]
            pipe_v = min(bs, key=lambda b: b["box"][1][1])["volume_mm3"]
            both = vol(doc); close(doc)
            rel(v, cope_cf(), 1e-5, "true cope"); eq(pipe_v, A_PIPE * 600, 1e-2, "pipe untouched by the scoped cut")
            return v, cope_cf()
        T("true cope = scoped cut of the pipe's outside circle (cut_scoped)", t_cope_workaround)

        def ell():
            doc, name, _ = new_path(lambda s: (s.line((0, 0, 0), (600, 0, 0)), s.line((600, 0, 0), (600, 400, 0))))
            structural_member(doc, SQ, group(["Line1", "Line2"], corner="none"), sketch=name)
            return doc

        def two(doc):
            bs = body_masses(doc, 1.0)
            hor = max(bs, key=lambda b: b["box"][1][0] - b["box"][0][0]); ver = max(bs, key=lambda b: b["box"][1][1] - b["box"][0][1])
            return hor, ver

        def t_corner(kind):
            doc = ell(); hor, ver = two(doc)
            trim_extend(doc, hor["obj"], ver["obj"], kind=kind)
            hor, ver = two(doc)
            r = (round(hor["volume_mm3"] / A_SQ, 4), round(ver["volume_mm3"] / A_SQ, 4)); close(doc); return r
        km = T("Trim/Extend corner type 'miter' on two untreated members (lengths trimmed, boundary)", lambda: t_corner("miter"))
        k1 = T("Trim/Extend corner type 'butt1'", lambda: t_corner("butt1"))
        k2 = T("Trim/Extend corner type 'butt2'", lambda: t_corner("butt2"))

        def t_corner_check():
            assert km == (600.0, 400.0), km
            assert k1 == (580.0, 420.0), k1          # butt1: the body to trim stops on the boundary member, which runs through
            assert k2 == (620.0, 380.0), k2          # butt2: the body to trim runs through
            return km, k1, k2
        T("Trim/Extend corners reproduce the group corner treatments", t_corner_check)

        def t_miter_twice():
            L = 300.0
            doc, name, _ = new_path(lambda s: (s.line((0, 0, 0), (L, 0, 0)), s.line((0, 0, 0), (0, L, 0)), s.line((0, 0, 0), (0, 0, L))))
            for ln in ("Line1", "Line2", "Line3"):
                structural_member(doc, SQ, group([ln], corner="none"), sketch=name)
            def along(i):
                return max(body_masses(doc, 1.0), key=lambda b: b["box"][1][i])["obj"]
            trim_extend(doc, along(0), along(1), kind="miter")
            try:
                trim_extend(doc, along(0), along(2), kind="miter")
            except SwxError as e:
                close(doc); return "refused, as documented: " + str(e)[:60]
            close(doc); raise AssertionError("a second mitre on a mitred end worked - update the module doc")
        T("DEAD END: Trim/Extend cannot mitre an end that is already mitred", t_miter_twice)

        def t_plane_cut():
            doc, name, _ = new_path(lambda s: (s.line((0, 0, 0), (0, 0, 300)), s.line((100, 0, 0), (100, 0, 300))))
            structural_member(doc, SQ, group(["Line1", "Line2"], corner="none"), sketch=name)
            b = body_on_segment(doc, (0, 0, 0), (0, 0, 300))
            f = cut_by_plane(doc, b, (0, 0, 200), (0.3, 0, 1))            # oblique plane through the axis at z = 200
            again = cut_by_plane(doc, body_on_segment(doc, (0, 0, 0), (0, 0, 300)), (0, 0, 200), (0.3, 0, 1))
            v = vols(doc); close(doc)
            eq(v[0], A_SQ * 200, 1e-3, "cut body: area x axial length"); eq(v[1], A_SQ * 300, 1e-3, "other body untouched")
            assert again is None and f is not None
            return v
        T("cut_by_plane: one body, oblique plane, others untouched, no-op when nothing to cut", t_plane_cut)

        def t_miter3():
            # three square tubes along +X, +Y, +Z from one corner: two mitred in a group, the third drawn 60 mm
            # past the corner, then corner_miter() makes the missing plane cuts
            L = 300.0
            doc, name, _ = new_path(lambda s: (s.line((0, 0, 0), (L, 0, 0)), s.line((0, 0, 0), (0, L, 0)), s.line((0, 0, -60), (0, 0, L))))
            structural_member(doc, SQ, group(["Line1", "Line2"], corner="miter"), sketch=name)
            structural_member(doc, SQ, group(["Line3"], corner="none"), sketch=name)
            made = corner_miter(doc, (0, 0, 0), [(L, 0, 0), (0, L, 0), (0, 0, L)])
            v = vols(doc); errs = rebuild(doc); tot = vol(doc)
            snapshot(doc, os.path.join(OUT, "wd_miter3.png")); close(doc)
            exp = A_SQ * L - 4.0 / 3 * (20 ** 3 - 16 ** 3)      # each member keeps x >= max(y, z): area x L - integral of max(y, z)
            assert errs == [] and len(v) == 3 and len(made) == 4, (errs, v, len(made))
            for x in v:
                rel(x, exp, 1e-7, "three-member mitre")
            eq(tot, 3 * exp, 1e-2, "no overlap")
            return v, exp
        T("three-member mitre: group mitre + corner_miter() plane cuts", t_miter3)

# =============================================================== end caps and gussets
if want("caps"):
    with fast_api():
        def tube():
            doc, name, _ = new_path(lambda s: s.line((0, 0, 0), (0, 0, 300)))
            structural_member(doc, SQ, group(["Line1"]), sketch=name)
            return doc

        def end_face(doc, z=300.0):
            return face_at(doc, (18, 0, z), normal=(0, 0, 1 if z > 0 else -1))

        def t_cap(direction, **kw):
            doc = tube()
            f = end_cap(doc, end_face(doc), 5.0, direction=direction, **kw)
            bs = sorted(body_masses(doc, 1.0), key=lambda b: b["volume_mm3"])
            bx = bbox(doc); r = (round(bs[0]["volume_mm3"], 3), round(bs[1]["volume_mm3"] / A_SQ, 4), round(bx[1][2] - bx[0][2], 4), len(bs))
            close(doc); return r
        co = T("end cap outward, default offset (0.5 x wall)", lambda: t_cap("outward"))
        ci = T("end cap inward", lambda: t_cap("inward"))
        cf = T("end cap outward, offset 3 mm given", lambda: t_cap("outward", offset=3.0))

        def t_cap_check():
            # cap = square plate 5 thick; edge set back from the tube's outer edge by ratio x wall (0.5 x 4 = 2) or by the offset
            eq(co[0], 36 * 36 * 5, 1e-3); eq(co[1], 300.0, 1e-4); eq(co[2], 305.0, 1e-4)
            eq(ci[0], 36 * 36 * 5, 1e-3); eq(ci[1], 295.0, 1e-4, "inward: tube shortened by the cap thickness"); eq(ci[2], 300.0, 1e-4)
            eq(cf[0], 34 * 34 * 5, 1e-3)
            return co, ci, cf
        T("end cap sizes: plate = (side - 2 x offset)^2 x thickness; inward keeps the overall length", t_cap_check)

        def t_cap_chamfer():
            doc = tube()
            end_cap(doc, end_face(doc), 5.0, chamfer=4.0)
            v = min(b["volume_mm3"] for b in body_masses(doc, 1.0)); close(doc)
            eq(v, (36 * 36 - 4 * 4 * 4 / 2) * 5, 1e-3, "four 4 mm corner chamfers"); return v
        T("end cap with chamfered corners", t_cap_chamfer)

        def corner_doc():
            doc, name, _ = new_path(lambda s: (s.line((0, 0, 0), (400, 0, 0)), s.line((0, 0, 0), (0, 300, 0))))
            structural_member(doc, SQ, group(["Line1", "Line2"], corner="miter"), sketch=name)
            # inside corner faces: top of the horizontal member (y = 20, normal +Y), right of the vertical (x = 20, normal +X)
            return doc, face_at(doc, (200, 20, 0), normal=(0, 1, 0)), face_at(doc, (20, 150, 0), normal=(1, 0, 0))

        def t_gusset(**kw):
            doc, f1, f2 = corner_doc()
            n0 = len(bodies(doc))
            g = gusset(doc, f1, f2, 6.0, **kw)
            bs = body_masses(doc, 1.0); gb = min(bs, key=lambda b: b["volume_mm3"])
            r = (round(gb["volume_mm3"], 3), tuple(round(v, 3) for v in gb["box"][0]), tuple(round(v, 3) for v in gb["box"][1]), len(bs) - n0)
            snapshot(doc, os.path.join(OUT, "wd_gusset.png")); close(doc); return r
        g3 = T("triangular gusset d1=50 d2=30 t=6", lambda: t_gusset(d1=50, d2=30))
        g5 = T("polygonal gusset d1=60 d2=60 d3=20 angle 45 t=6", lambda: t_gusset(d1=60, d2=60, d3=20, angle=45))

        def t_gusset_check():
            eq(g3[0], 50 * 30 / 2 * 6, 1e-3, "triangle")
            assert g3[3] == 1
            ext = (round(g3[2][0] - g3[1][0], 3), round(g3[2][1] - g3[1][1], 3), round(g3[2][2] - g3[1][2], 3))
            assert sorted(ext[:2]) == [30.0, 50.0] and ext[2] == 6.0, ext
            eq(g3[1][2], -3.0, 1e-6, "centred on the middle of the common edge, thickness both sides")
            eq(g5[0], (60 * 60 - 40 * 40 / 2) * 6, 1e-3, "pentagon: 60x60 minus the 40x40 corner triangle")
            return ext, g5[0]
        T("gusset volumes and placement", t_gusset_check)

# =============================================================== cut list, masses, materials
if want("cutlist"):
    with fast_api():
        def t_cutlist():
            doc, name, _ = new_path(lambda s: s.polyline([(0, 0, 0), (800, 0, 0), (800, 0, 500), (0, 0, 500)], closed=True))
            structural_member(doc, SQ, group(["Line1", "Line2", "Line3", "Line4"], corner="miter"), sketch=name)
            set_material(doc, "1060 Alloy")
            cl = cut_list(doc)
            tot = cut_list_totals(doc, update=False)
            bm = body_masses(doc); pm = mass_props(doc)["mass_g"]
            rel(sum(b["mass_g"] for b in bm), pm, 1e-9, "body masses add up to the part mass")
            r = [(it["name"], it["qty"], it["length"], it["props"].get("ANGLE1"), it["props"].get("ANGLE2"), it["props"].get("DESCRIPTION"),
                  it["props"].get("MATERIAL"), it["total_length"]) for it in cl]
            save_as(doc, os.path.join(OUT, "wd_cutlist.SLDPRT")); close(doc)
            assert len(cl) == 2 and all(it["qty"] == 2 for it in cl), r
            Ls = sorted(it["length"] for it in cl)
            assert Ls == [540.0, 840.0], Ls          # LENGTH of a mitred member = its LONG side (centreline + 2 x half width)
            assert all(it["props"]["ANGLE1"] == 45.0 and it["props"]["ANGLE2"] == 45.0 for it in cl), r
            eq(sum(tot.values()), 2 * 540 + 2 * 840)
            return r, tot
        T("cut list: items, quantities, LENGTH, ANGLE1/2, total length; body masses", t_cutlist)

        def t_cutlist_butt():
            doc, name, _ = new_path(lambda s: (s.line((0, 0, 0), (600, 0, 0)), s.line((600, 0, 0), (600, 400, 0))))
            structural_member(doc, SQ, group(["Line1", "Line2"], corner="butt1"), sketch=name)
            cl = cut_list(doc); close(doc)
            r = sorted((it["length"], it["qty"], it["props"].get("ANGLE1"), it["props"].get("ANGLE2")) for it in cl)
            assert r == [(380.0, 1, 0.0, 0.0), (620.0, 1, 0.0, 0.0)], r
            return r
        T("cut list of a butt joint: LENGTH = cut length of each member, angles 0", t_cutlist_butt)

        def t_part_material():
            doc, name, _ = new_path(lambda s: (s.line((0, 0, 0), (0, 0, 500)), s.line((100, 0, 0), (100, 0, 500))))
            structural_member(doc, SQ, group(["Line1", "Line2"], corner="none"), sketch=name)
            set_material(doc, "1060 Alloy")
            m0 = mass_props(doc)["mass_g"]
            bm = body_masses(doc)
            steel = body_info(bodies(doc)[0], 7.8)["mass_g"]          # what one member would weigh in another material
            close(doc)
            rel(m0, 2 * A_SQ * 500 * 0.0027, 1e-9)
            for b in bm:
                rel(b["mass_g"], A_SQ * 500 * 0.0027, 1e-9)
            rel(steel, A_SQ * 500 * 0.0078, 1e-9)
            return m0, steel
        T("part material applies to all bodies; per-body mass at any density", t_part_material)

# =============================================================== finding bodies and faces by position
if want("finders"):
    with fast_api():
        def t_finders():
            doc, name, _ = new_path(lambda s: (s.line((0, 0, 0), (0, 0, 500)), s.line((100, 0, 0), (100, 0, 300))))
            structural_member(doc, SQ, group(["Line1", "Line2"], corner="none"), sketch=name)
            a = body_at(doc, (20, 0, 250))                 # a point on the +X outer face of the first tube
            b = body_on_segment(doc, (100, 0, 0), (100, 0, 300))
            va, vb = body_info(a, 1.0)["volume_mm3"], body_info(b, 1.0)["volume_mm3"]
            f = face_at(doc, (118, 0, 300), normal=(0, 0, 1))
            ar = f.GetArea() * 1e6
            try:
                body_at(doc, (50, 0, 250)); raise AssertionError("body_at should raise in empty space")
            except SwxError:
                pass
            close(doc)
            eq(va, A_SQ * 500, 1e-3); eq(vb, A_SQ * 300, 1e-3); eq(ar, A_SQ, 1e-6, "annular end face")
            return va, vb, ar
        T("body_at / body_on_segment / face_at", t_finders)

        def t_miter_planes():
            n = miter_planes((0, 0, 0), [(5, 0, 0), (0, 2, 0)])
            assert n == [[(-1.0, 1.0, 0.0)], [(1.0, -1.0, 0.0)]], n
            return n
        T("miter_planes: bisector normals", t_miter_planes)

# =============================================================== coped ends, shifted profile origin, multi-face trim
if want("cope"):
    with fast_api():
        ROD = custom_profile(LIB, "TEST", "ROD", "d48", lambda sk: sk.circle(0, 0, 24))
        A_ROD = PI * 24 * 24

        def t_integrator():
            # solid bar r landing square on a cylinder of the same radius: removed = half a Steinmetz solid = 8 r^3 / 3
            v, c = coped_volume((0, 0, 0), (0, 400, 0), ("bar", 48), start=[((0, 0, 0), (1, 0, 0), 24.0)])
            rel(v, A_ROD * 400 - 8 * 24 ** 3 / 3, 2e-5, "bar on equal cylinder")
            # plane cut: a pipe cut square 30 mm from its start loses area x 30
            v2, _ = coped_volume((0, 0, 0), (0, 400, 0), ("pipe", 48, 4), planes=[((0, 1, 0), (0, 30, 0))])
            rel(v2, A_PIPE * 370, 2e-5, "plane cut")
            # 45 deg mitre of a tube: mean length unchanged
            v3, _ = coped_volume((0, 0, 0), (300, 0, 0), ("tube", 40, 40, 4), planes=[((1, -1, 0), (0, 0, 0)), ((-1, 0, 0), (300, 0, 0))], square_ends=False)
            rel(v3, A_SQ * 300, 2e-5, "mitre keeps the centre-line length")
            return v, v2, v3, c
        T("coped_volume: closed forms (Steinmetz 8r^3/3, plane cut, mitre)", t_integrator)

        def joint(prof, top=(300, 400, 0)):
            doc, name, _ = new_path(lambda s: (s.line((0, 0, 0), (600, 0, 0)), s.line((300, 0, 0), top)))
            structural_member(doc, prof, group(["Line1"]), sketch=name)
            structural_member(doc, prof, group(["Line2"]), sketch=name)
            return doc

        def post_v(doc):
            return max(body_masses(doc, 1.0), key=lambda b: b["box"][1][1])

        def t_cope_sq():
            # square tube landing square on a d48 pipe: closed form (the saddle integral of each rectangle)
            g = lambda w: w * ((w / 2) * math.sqrt(24 ** 2 - (w / 2) ** 2) + 24 ** 2 * math.asin((w / 2) / 24))
            cf = A_SQ * 400 - (g(40) - g(32))
            doc, name, _ = new_path(lambda s: (s.line((0, 0, 0), (600, 0, 0)), s.line((300, 0, 0), (300, 400, 0))))
            structural_member(doc, PIPE, group(["Line1"]), sketch=name)
            structural_member(doc, SQ, group(["Line2"]), sketch=name)
            n0 = len(bodies(doc))
            f = cope(doc, post_v(doc)["obj"], (0, 0, 0), (600, 0, 0), 24.0)
            v = post_v(doc)["volume_mm3"]; bs = vols(doc); err = rebuild(doc); n1 = len(bodies(doc)); fname = f.Name; close(doc)
            assert err == [] and n1 == n0 == 2, (err, n0, n1)
            rel(v, cf, 1e-6, "coped square tube, closed form")
            eq([b for b in bs if abs(b - v) > 1][0], A_PIPE * 600, 1e-2, "boundary member untouched")
            ref, _ = coped_volume((300, 0, 0), (300, 400, 0), ("tube", 40, 40, 4, (1, 0, 0)), start=[((0, 0, 0), (600, 0, 0), 24.0)], n=300)
            rel(ref, cf, 2e-5, "integrator agrees with the closed form")
            return fname, v, cf, ref
        T("cope(): square tube on a pipe = closed form (1e-6) = coped_volume (2e-5); boundary untouched", t_cope_sq)

        def t_cope_bar():
            # round bar on a pipe of the SAME radius (tangent cylinders): removed = half a Steinmetz solid = 8 r^3 / 3
            doc = joint(ROD)
            cope(doc, post_v(doc)["obj"], (0, 0, 0), (600, 0, 0), 24.0)
            v = post_v(doc)["volume_mm3"]; nb = len(bodies(doc)); close(doc)
            assert nb == 2, nb
            rel(v, A_ROD * 400 - 8 * 24 ** 3 / 3, 1e-6, "coped bar, closed form")
            return v, A_ROD * 400 - 8 * 24 ** 3 / 3
        T("cope(): round bar T-joint, equal radii = area x L - 8 r^3 / 3 (1e-6)", t_cope_bar)

        def t_cope_pipe():
            doc = joint(PIPE)
            cope(doc, post_v(doc)["obj"], (0, 0, 0), (600, 0, 0), 24.0)
            v = post_v(doc)["volume_mm3"]; close(doc)
            ref, _ = coped_volume((300, 0, 0), (300, 400, 0), ("pipe", 48, 4), start=[((0, 0, 0), (600, 0, 0), 24.0)], n=300)
            flat = A_PIPE * (400 - 24)
            rel(v, ref, 2e-5, "coped pipe vs integrator")
            assert v > flat * 1.005, (v, flat)                 # the flat cut the API's own trim gives is clearly lighter
            return v, ref, flat, "flat/coped = %.5f" % (flat / v)
        T("cope(): pipe-to-pipe T-joint = integrator (2e-5); a flat cut at the crown is lighter", t_cope_pipe)

        def t_cope_oblique():
            top = (300 + 400 * math.cos(math.radians(60)), 400 * math.sin(math.radians(60)), 0)
            doc = joint(PIPE, top)
            cope(doc, post_v(doc)["obj"], (0, 0, 0), (600, 0, 0), 24.0)
            v = post_v(doc)["volume_mm3"]; nb = len(bodies(doc)); close(doc)
            ref, _ = coped_volume((300, 0, 0), top, ("pipe", 48, 4), start=[((0, 0, 0), (600, 0, 0), 24.0)], n=300)
            assert nb == 2, nb
            # SOLIDWORKS mass properties read obliquely cut pipes about 1e-4 LIGHT (measured -1.1e-4 here; the
            # same artefact as on mitred pipes): the integrator is the exact value
            rel(v, ref, 2e-4, "oblique coped pipe vs integrator")
            assert v < ref, (v, ref)
            return v, ref, "SW/exact - 1 = %.2e" % (v / ref - 1)
        T("cope(): pipe landing at 60 deg = integrator within 2e-4 (SOLIDWORKS reads ~1e-4 light on oblique pipe cuts)", t_cope_oblique)

        def t_origin():
            prof = profile_with_origin(ANG, (50, 0), LIB, "TEST", "ANGLE", "50x30x5_at_50_0")
            out = []
            for pr, pierce in ((ANG, (50, 0)), (prof, None)):
                doc, name, _ = new_path(lambda s: (s.line((0, 0, 0), (0, 0, 400)),))
                structural_member(doc, pr, group(["Line1"]), sketch=name, pierce=pierce)
                out.append((bbox(doc), vol(doc))); close(doc)
            (b1, v1), (b2, v2) = out
            assert near(b1[0], b2[0], 1e-6) and near(b1[1], b2[1], 1e-6), (b1, b2)
            eq(v1, v2, 1e-6); eq(v2, A_ANG * 400, 1e-3)
            return b2
        T("profile_with_origin: same member as pierce=(50, 0) without a Locate Profile step", t_origin)

        def t_pierce_reopen():
            # reported: COM exception at fd.Groups on a one-group member of an EXISTING (saved, re-opened) part
            doc, name, _ = new_path(lambda s: s.line((0, 0, 0), (0, 0, 400)))
            f = structural_member(doc, ANG, group(["Line1"]), sketch=name)
            path = os.path.join(OUT, "wd_pierce_reopen.SLDPRT")
            save_as(doc, path); b0 = bbox(doc); close(doc)
            doc = open_doc(path)
            m = [x for x in features(doc) if x.GetTypeName2() == "WeldMemberFeat"][0]
            set_pierce_point(doc, m, (50, 0))
            b1 = bbox(doc); close(doc)
            sh = [round(b1[0][i] - b0[0][i], 4) for i in range(3)]
            eq(math.hypot(*sh), 50.0, 1e-3, "shift after re-open")
            return sh
        T("set_pierce_point on a saved and re-opened one-group member", t_pierce_reopen)

        def t_two_faces():
            # brace from the corner of a beam (X) and a column (Y): its lower end needs TWO planes
            doc, name, _ = new_path(lambda s: (s.line((0, 0, 0), (600, 0, 0)), s.line((0, 0, 0), (0, 400, 0)), s.line((0, 0, 0), (300, 300, 0))))
            for ln in ("Line1", "Line2", "Line3"):
                structural_member(doc, SQ, group([ln]), sketch=name)
            brace = body_on_segment(doc, (0, 0, 0), (300, 300, 0), frac=0.9)
            f1 = face_at(doc, (300, 20, 0), normal=(0, 1, 0), first=True)       # top of the beam
            f2 = face_at(doc, (20, 300, 0), normal=(1, 0, 0), first=True)       # inner side of the column
            n0 = len([x for x in features(doc) if x.GetTypeName2() == "WeldCornerFeat"])
            trim_extend(doc, brace, [f1, f2])
            n1 = len([x for x in features(doc) if x.GetTypeName2() == "WeldCornerFeat"])
            bs = body_masses(doc, 1.0)
            big = max((b for b in bs if b["box"][1][0] > 250 and b["box"][1][1] > 250 and b["box"][0][0] > -1 and b["box"][1][0] < 400), key=lambda b: b["volume_mm3"])
            v = big["volume_mm3"]; close(doc)
            # the profile on this diagonal comes out rotated 45 deg about its path (box z = +/-28.3, a diamond):
            # ALWAYS check body boxes - the reference uses that orientation
            w = 1 / math.sqrt(2)
            ref, _ = coped_volume((0, 0, 0), (300, 300, 0), ("tube", 40, 40, 4, (w * w, -w * w, w)), planes=[((0, 1, 0), (0, 20, 0)), ((1, 0, 0), (20, 0, 0))], n=300)
            flat, _ = coped_volume((0, 0, 0), (300, 300, 0), ("tube", 40, 40, 4, (0, 0, 1)), planes=[((0, 1, 0), (0, 20, 0)), ((1, 0, 0), (20, 0, 0))], n=300)
            assert n1 - n0 == 2, (n0, n1)
            assert abs(big["box"][0][0] - 20) < 1e-6 and abs(big["box"][0][1] - 20) < 1e-6 and abs(big["box"][1][2] - 20 * math.sqrt(2)) < 1e-3, big["box"]
            rel(v, ref, 1e-4, "brace cut by both planes")
            return v, ref, "unrotated profile would give %.1f" % flat, len(bs)
        T("trim_extend with two faces of one end: one feature per face, both planes applied", t_two_faces)

print()
bad = [n for n, ok in res if not ok]
print("%d checks, %d failed" % (len(res), len(bad)))
for n in bad:
    print("  FAILED:", n)
print("weldment profile locations at end:", profile_locations(), "(unchanged)" if profile_locations() == ORIG_LOC else "(CHANGED!)")
