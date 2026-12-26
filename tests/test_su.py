"""Tests of swx_su (surfacing) against closed-form results.  python -u tests/test_su.py [section ...]
Needs SOLIDWORKS; closes all open documents. Every check prints OK/FAIL with the numbers and the
run ends with `N checks, M failed` and a FAILED: [...] line. All geometry is built here (files go
to test_out/su).
Sections: extrude revolve sweep loft boundary fill offset trim knit thicken faces fillet curves
          move diag continuity  (default: all)."""
import sys, math, traceback, os
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from swx import *
import swx_su
from swx_su import *

OUT = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "test_out", "su")
os.makedirs(OUT, exist_ok=True)
res = []
PI = math.pi
SECTIONS = [a for a in sys.argv[1:] if not a.startswith("-")]


def want(s):
    go = not SECTIONS or s in SECTIONS
    if go:
        try:
            print("-- section %s (SOLIDWORKS %.1f GB)" % (s, sw_process()[1]), flush=True)
            if restart_sw(max_gb=4.0):
                print("   restarted SOLIDWORKS", flush=True)
            close_all()
        except Exception as e:
            print("   restart check failed:", e)
    return go


def T(name, fn):
    try:
        with fast_api():
            r = fn()
        print("OK  ", name, "->", repr(r)[:300], flush=True); res.append((name, True)); return r
    except Exception as e:
        print("FAIL", name, "->", repr(e)[:500], flush=True); traceback.print_exc(limit=4); res.append((name, False))
        try:
            dismiss_whats_wrong()
        except Exception:
            pass
        return None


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


def lines(doc, plane, pts, closed=False):
    """Sketch with a chain of lines through sketch points."""
    sk = Sketch(doc, plane)
    sk.polyline(pts, closed=closed)
    return sk.close()


def rect_surface(doc, x0, x1, z0, z1, y=0.0):
    """Planar surface x0..x1, z0..z1 (model) at height y (Top Plane or an offset plane)."""
    pl = "Top Plane"
    if abs(y) > 1e-12:
        p = offset_plane(doc, "Top Plane", abs(y), flip=y < 0)
        pl = p.Name
        if abs(plane_info(doc, pl)[0][1] - y) > 1e-6:
            raise AssertionError("offset plane landed at %r" % (plane_info(doc, pl),))
    sk = Sketch(doc, pl)
    a = sk.to_sketch(x0, y, z0); b = sk.to_sketch(x1, y, z1)
    sk.rect(a[0], a[1], b[0], b[1])
    return planar_surface(doc, sk.close())


def half_cyl(doc, R=20.0, L=30.0):
    """Half cylinder surface: axis = Z through the origin, y >= 0, z from 0 to L."""
    sk = Sketch(doc, "Front Plane")
    sk.arc(0, 0, R, 0, -R, 0)
    b = extrude_surface(doc, sk.close(), L)
    lo, hi = body_box(b)
    if lo[2] < -1e-6:                       # extruded toward -Z on this template: take it as is
        pass
    return b


def block(doc, a=40.0, b=30.0, h=20.0):
    """Solid block x 0..a, z -b..0 (Top Plane sketch 0..b), y 0..h."""
    sk = Sketch(doc, "Top Plane"); sk.rect(0, 0, a, b)
    extrude(doc, sk.close(), h)
    lo, hi = bbox(doc)
    assert abs(hi[1] - h) < 1e-6 and abs(lo[1]) < 1e-6, (lo, hi)
    return doc


def _disc_on_cyl(R, r, n=20000):
    """Area on a cylinder of radius R (axis z) above the disc x^2 + z^2 <= r^2: integral of 2 sqrt(r^2 - x^2) / sqrt(1 - x^2/R^2)."""
    A = 0.0
    for i in range(n):
        t = -math.pi / 2 + (i + 0.5) * math.pi / n          # x = r sin t
        x = r * math.sin(t)
        A += 2 * r * math.cos(t) / math.sqrt(1 - x * x / R / R) * r * math.cos(t) * math.pi / n
    return A


def bilinear_area(P00, P10, P01, P11, n=400):
    """Area of the bilinear (ruled / Coons) patch through four corners, by midpoint quadrature."""
    import itertools
    A = 0.0
    d = lambda a, b: [b[i] - a[i] for i in range(3)]
    for i in range(n):
        u = (i + 0.5) / n
        for j in range(n):
            v = (j + 0.5) / n
            ru = [(1 - v) * (P10[k] - P00[k]) + v * (P11[k] - P01[k]) for k in range(3)]
            rv = [(1 - u) * (P01[k] - P00[k]) + u * (P11[k] - P10[k]) for k in range(3)]
            c = (ru[1] * rv[2] - ru[2] * rv[1], ru[2] * rv[0] - ru[0] * rv[2], ru[0] * rv[1] - ru[1] * rv[0])
            A += math.sqrt(c[0] ** 2 + c[1] ** 2 + c[2] ** 2)
    return A / n / n


start_sw()

# =============================================================== extruded / planar surface, measurement
if want("extrude"):
    def t_ext_cyl():
        doc = new_part()
        b = half_cyl(doc, 20.0, 30.0)
        f = faces(doc, "surface")
        assert len(f) == 1 and f[0]["type"] == "cylinder" and abs(f[0]["radius"] - 20) < 1e-9
        t = surface_table(doc)[0]
        assert t["open_edges"] == 4 and t["faces"] == 1
        eq(surface_area(f[0]), PI * 20 * 30, 1e-6)
        return eq(surface_area(b), PI * 20 * 30, 1e-6)
    T("extrude_surface: half cylinder R20 x 30 = pi R L; surface_area(face) = surface_area(body)", t_ext_cyl)

    def t_ext_mid():
        doc = new_part()
        s = lines(doc, "Front Plane", [(0, 0), (40, 0), (40, 30)])
        b = extrude_surface(doc, s, 50.0, midplane=True)
        lo, hi = body_box(b)
        eq(lo[2], -25, 1e-6); eq(hi[2], 25, 1e-6)
        assert b.GetFaceCount() == 2
        return eq(surface_area(b), 70 * 50, 1e-6)
    T("extrude_surface: open L profile, midplane 50 -> 2 faces, 3500, z -25..25", t_ext_mid)

    def t_ext_cap():
        doc = new_part()
        sk = Sketch(doc, "Top Plane"); sk.rect(0, 0, 20, 10)
        b = extrude_surface(doc, sk.close(), 5.0, cap_ends=True)                 # one direction: far end only
        eq(surface_area(b), 2 * (100 + 50) + 200, 1e-6)
        assert len(open_edges(b)) == 4, len(open_edges(b))
        doc = new_part()
        sk = Sketch(doc, "Top Plane"); sk.rect(0, 0, 20, 10)
        b = extrude_surface(doc, sk.close(), 3.0, depth2=2.0, cap_ends=True)     # two directions: both ends
        assert len(bodies(doc)) == 1 and not sheet_bodies(doc)
        return "solid", eq(vol(doc), 1000.0, 1e-6)
    T("extrude_surface cap_ends: one direction caps the far end (500 mm2, 4 open edges); two directions -> a SOLID 1000", t_ext_cap)

    def t_planar():
        doc = new_part()
        sk = Sketch(doc, "Top Plane"); sk.circle(0, 0, 15)
        b = planar_surface(doc, sk.close())
        assert len(open_edges(b)) == 1
        return eq(surface_area(b), PI * 225, 1e-6)
    T("planar_surface: disc r15 = pi r^2, one open edge", t_planar)

    def t_solid_open():
        doc = new_part()
        b = rect_surface(doc, 0, 40, 0, 30)
        try:
            solid_from_surface(doc, b)
        except SwxError as e:
            return str(e)[:60]
        raise AssertionError("an open surface must not become a solid")
    T("solid_from_surface: refuses an open surface body", t_solid_open)

# =============================================================== revolved
if want("revolve"):
    def t_rev_cone():
        doc = new_part()
        sk = Sketch(doc, "Front Plane"); sk.line(10, 0, 20, 30); sk.centerline(0, 0, 0, 40)
        b = revolve_surface(doc, sk.close())
        f = faces(doc, "surface")
        assert len(f) == 1 and f[0]["type"] == "cone"
        return eq(surface_area(b), PI * 30 * math.hypot(10, 30), 1e-6)
    T("revolve_surface: line -> cone frustum pi (r1 + r2) s", t_rev_cone)

    def t_rev_sphere():
        doc = new_part()
        sk = Sketch(doc, "Front Plane"); sk.arc(0, 0, 25, 0, 0, 25); sk.centerline(0, 0, 0, 40)
        b = revolve_surface(doc, sk.close())
        f = faces(doc, "surface")
        assert f[0]["type"] == "sphere" and abs(f[0]["radius"] - 25) < 1e-9
        return eq(surface_area(b), 2 * PI * 625, 1e-5)
    T("revolve_surface: quarter arc -> hemisphere 2 pi R^2", t_rev_sphere)

    def t_rev_torus():
        doc = new_part()
        sk = Sketch(doc, "Front Plane"); sk.circle(20, 0, 5); sk.centerline(0, -10, 0, 10)
        b = revolve_surface(doc, sk.close(), 180.0)
        f = faces(doc, "surface")
        assert f[0]["type"] == "torus", f[0]["type"]
        eq(surface_area(b), 2 * PI * PI * 20 * 5, 1e-5)
        doc2 = new_part()
        sk = Sketch(doc2, "Front Plane"); sk.circle(20, 0, 5); sk.centerline(0, -10, 0, 10)
        b2 = revolve_surface(doc2, sk.close(), 90.0, angle2_deg=30.0)
        return eq(surface_area(b2), 4 * PI * PI * 100 * 120 / 360.0, 1e-5)
    T("revolve_surface: circle -> half torus 2 pi^2 R r; two directions 90 + 30 deg", t_rev_torus)

    def t_rev_mid():
        doc = new_part()
        sk = Sketch(doc, "Front Plane"); sk.line(15, 0, 15, 20); sk.centerline(0, 0, 0, 40)
        b = revolve_surface(doc, sk.close(), 90.0, midplane=True)
        lo, hi = body_box(b)
        eq(hi[2], 15 * math.sin(math.radians(45)), 1e-6); eq(lo[2], -15 * math.sin(math.radians(45)), 1e-6)
        return eq(surface_area(b), 15 * math.radians(90) * 20, 1e-6)
    T("revolve_surface: midplane 90 deg cylinder patch R theta L, symmetric in z", t_rev_mid)

# =============================================================== swept
if want("sweep"):
    def t_sweep_cyl():
        doc = new_part()
        sk = Sketch(doc, "Front Plane"); sk.arc(0, 0, 10, 0, -10, 0); prof = sk.close()
        path = lines(doc, "Top Plane", [(0, 0), (0, -40)])            # model (0,0,0) -> (0,0,40)
        b = sweep_surface(doc, prof, path)
        assert faces(doc, "surface")[0]["type"] == "cylinder"
        return eq(surface_area(b), PI * 10 * 40, 1e-6)
    T("sweep_surface: semicircle along a line = pi r L (cylinder)", t_sweep_cyl)

    def t_sweep_torus():
        doc = new_part()
        sk = Sketch(doc, "Front Plane"); sk.circle(30, 0, 4); prof = sk.close()
        sk = Sketch(doc, "Top Plane"); sk.arc(0, 0, 30, 0, 0, 30); path = sk.close()   # quarter circle R30 in XZ
        b = sweep_surface(doc, prof, path)
        return rel(surface_area(b), 4 * PI * PI * 30 * 4 / 4.0, 1e-6)
    T("sweep_surface: circle along a quarter arc = quarter torus pi^2 R r", t_sweep_torus)

    def t_sweep_guide():
        out = []
        for tw in ("follow_path", "keep_normal"):
            doc = new_part()
            prof = lines(doc, "Right Plane", [(0, 0), (0, 10)])               # model (0,0,0)-(0,10,0)
            path = lines(doc, "Front Plane", [(0, 0), (50, 0)])
            guide = lines(doc, "Front Plane", [(0, 10), (50, 20)])
            b = sweep_surface(doc, prof, path, guides=[guide], twist=tw)
            lo, hi = body_box(b)
            eq(hi[1], 20.0, 1e-6)
            out.append(eq(surface_area(b), 750.0, 1e-5))
        return out
    T("sweep_surface with guide curve: line profile follows the guide -> trapezoid 750 (both twist modes)", t_sweep_guide)

    def t_sweep_edge_path():
        doc = new_part()
        base = half_cyl(doc, 20.0, 30.0)
        e = [d for d in edges(doc, "surface") if d["type"] == "circle"]
        e = [d for d in e if abs(d["center"][2]) < 1e-6][0]                    # the arc at z = 0
        p0 = min((e["p1"], e["p2"]), key=lambda p: p[0])                        # (-20, 0, 0)
        pl = "Top Plane"
        sk = Sketch(doc, pl); a = sk.to_sketch(p0[0], 0, 0); b_ = sk.to_sketch(p0[0] - 6, 0, 0)
        sk.line(a[0], a[1], b_[0], b_[1]); prof = sk.close()                    # radial line, 6 long, in the Top plane
        e = [d for d in edges(doc, "surface") if d["type"] == "circle" and abs(d["center"][2]) < 1e-6][0]
        b = sweep_surface(doc, prof, e["obj"])
        return rel(surface_area(b), PI / 2 * (26 ** 2 - 20 ** 2), 1e-6)
    T("sweep_surface along a model EDGE (arc): flat half annulus pi/2 (R2^2 - R1^2)", t_sweep_edge_path)

# =============================================================== lofted
if want("loft"):
    def two_lines(doc, b_pts):
        a = lines(doc, "Front Plane", [(0, 0), (40, 0)])
        pl = offset_plane(doc, "Front Plane", 30.0)
        assert abs(plane_info(doc, pl.Name)[0][2] - 30) < 1e-6, plane_info(doc, pl.Name)
        b = lines(doc, pl.Name, b_pts)
        return a, b

    def t_loft_plane():
        doc = new_part()
        a, b = two_lines(doc, [(0, 10), (40, 10)])
        s = loft_surface(doc, [a, b])
        assert faces(doc, "surface")[0]["type"] == "plane"
        return eq(surface_area(s), 40 * math.hypot(30, 10), 1e-6)
    T("loft_surface: two parallel lines -> planar ruled surface L * slant", t_loft_plane)

    def t_loft_ruled():
        doc = new_part()
        a, b = two_lines(doc, [(0, 0), (40, 20)])
        s = loft_surface(doc, [a, b])
        want_a = bilinear_area((0, 0, 0), (40, 0, 0), (0, 0, 30), (40, 20, 30))
        return rel(surface_area(s), want_a, 1e-5)
    T("loft_surface: two skew lines -> ruled (bilinear) patch, area by quadrature", t_loft_ruled)

    def t_loft_cone():
        doc = new_part()
        sk = Sketch(doc, "Front Plane"); sk.circle(0, 0, 20); a = sk.close()
        pl = offset_plane(doc, "Front Plane", 30.0)
        sk = Sketch(doc, pl.Name); sk.circle(0, 0, 10); b = sk.close()
        s = loft_surface(doc, [a, b])
        return rel(surface_area(s), PI * 30 * math.hypot(30, 10), 1e-6)
    T("loft_surface: two circles -> cone frustum pi (r1 + r2) s", t_loft_cone)

    def t_loft_arcs():
        """Regression: two open semicircular arcs, the second off-centre. Selected by name with the
        default pick point (0, 0, 0) SOLIDWORKS matched the wrong ends and made no loft."""
        doc = new_part()
        sk = Sketch(doc, "Front Plane"); sk.arc(0, 0, 40, 0, -40, 0); a = sk.close()
        pl = offset_plane(doc, "Front Plane", 60.0)
        sk = Sketch(doc, pl.Name); sk.arc(12, 8, 34, 8, -10, 8); b = sk.close()
        s = loft_surface(doc, [a, b])
        f = cast(s.GetFaces()[0], "IFace2")
        for p in ((6.0, 35.0, 30.0), (37.0, 4.0, 30.0), (-25.0, 4.0, 30.0)):     # rulings start-to-start, no twist
            assert math.dist(p, point_on_face(f, p)) < 1e-3, (p, point_on_face(f, p))
        n, m, tot = 400, 60, 0.0                                                # ruled surface by midpoint quadrature
        for i in range(n):
            t = PI * (i + 0.5) / n
            c1, d1 = (40 * math.cos(t), 40 * math.sin(t), 0.0), (-40 * math.sin(t), 40 * math.cos(t), 0.0)
            c2, d2 = (12 + 22 * math.cos(t), 8 + 22 * math.sin(t), 60.0), (-22 * math.sin(t), 22 * math.cos(t), 0.0)
            dv = tuple(q - p for p, q in zip(c1, c2))
            for j in range(m):
                v = (j + 0.5) / m
                du = tuple((1 - v) * p + v * q for p, q in zip(d1, d2))
                cr = (du[1] * dv[2] - du[2] * dv[1], du[2] * dv[0] - du[0] * dv[2], du[0] * dv[1] - du[1] * dv[0])
                tot += math.sqrt(sum(x * x for x in cr)) * (PI / n) / m
        return rel(surface_area(s), tot, 1e-4)
    T("loft_surface: two open arcs, one off-centre, by sketch name -> untwisted ruled surface (pick-point regression)", t_loft_arcs)

    def t_loft_guides():
        doc = new_part()
        a, b = two_lines(doc, [(0, 10), (40, 10)])
        s3 = Sketch3D(doc); s3.line((0, 0, 0), (0, 10, 30)); g1 = s3.close()
        s3 = Sketch3D(doc); s3.line((40, 0, 0), (40, 10, 30)); g2 = s3.close()
        s = loft_surface(doc, [a, b], guides=[g1, g2])
        return eq(surface_area(s), 40 * math.hypot(30, 10), 1e-5)
    T("loft_surface with two guide curves (3D sketch lines): same planar area", t_loft_guides)

    def t_loft_normal():
        doc = new_part()
        a, b = two_lines(doc, [(0, 10), (40, 10)])
        s = loft_surface(doc, [a, b], start="normal", end="normal")
        ar = surface_area(s)
        assert ar > 40 * math.hypot(30, 10) + 1.0, ar
        f = cast(s.GetFaces()[0], "IFace2")
        out = []
        for p in ((20, 0, 0), (20, 10, 30)):                    # on the two profiles
            q = point_on_face(f, p)
            assert math.dist(p, q) < 1e-6, (p, q)
            n = cast(f.GetSurface(), "ISurface").EvaluateAtPoint(q[0] / 1e3, q[1] / 1e3, q[2] / 1e3)[0:3]
            assert abs(n[2]) < 1e-6, n                          # surface leaves along Z: normal has no z part
            out.append(round(abs(n[1]), 6))
        return round(ar, 3), out
    T("loft_surface start/end 'normal to profile': leaves both profiles along the plane normal, S-shaped", t_loft_normal)

# =============================================================== boundary
if want("boundary"):
    def t_bnd_plane():
        doc = new_part()
        a = lines(doc, "Front Plane", [(0, 0), (40, 0)])
        pl = offset_plane(doc, "Front Plane", 30.0)
        b = lines(doc, pl.Name, [(0, 10), (40, 10)])
        s = boundary_surface(doc, [a, b])
        return eq(surface_area(s), 40 * math.hypot(30, 10), 1e-6)
    T("boundary_surface: direction 1 only, two lines -> L * slant", t_bnd_plane)

    def t_bnd_two_dirs():
        doc = new_part()
        a = lines(doc, "Front Plane", [(0, 0), (40, 0)])
        pl = offset_plane(doc, "Front Plane", 30.0)
        b = lines(doc, pl.Name, [(0, 0), (40, 20)])
        s3 = Sketch3D(doc); s3.line((0, 0, 0), (0, 0, 30)); c = s3.close()
        s3 = Sketch3D(doc); s3.line((40, 0, 0), (40, 20, 30)); d = s3.close()
        s = boundary_surface(doc, [a, b], [c, d])
        return rel(surface_area(s), bilinear_area((0, 0, 0), (40, 0, 0), (0, 0, 30), (40, 20, 30)), 1e-4)
    T("boundary_surface: two directions (4 straight sides) -> bilinear patch", t_bnd_two_dirs)

    def two_walls(doc):
        """Two planar surfaces: A in y = 0 (z 0..20), B in y = 10 (z 50..70), x 0..40."""
        rect_surface(doc, 0, 40, 0, 20, 0.0)
        rect_surface(doc, 0, 40, 50, 70, 10.0)

        def ed(z):
            return [e for e in edges(doc, "surface") if e["type"] == "line" and abs(e["p1"][2] - z) < 1e-6
                    and abs(e["p2"][2] - z) < 1e-6][0]
        return ed

    def t_bnd_edges():
        doc = new_part()
        ed = two_walls(doc)
        s = boundary_surface(doc, [ed(20)["obj"], ed(50)["obj"]])
        eq(surface_area(s), 40 * math.hypot(30, 10), 1e-6)
        sk = lines(doc, "Front Plane", [(0, 30), (40, 30)])
        n = len(sheet_bodies(doc)); msg = []
        for a, t in (([sk, ed(50)["obj"]], ["tangent", None]), ([ed(20)["obj"], ed(50)["obj"]], "bulge")):
            try:
                boundary_surface(doc, a, tangency1=t)
            except SwxError as e:
                msg.append(str(e)[:60]); continue
            raise AssertionError("%r must raise" % (t,))
        assert len(sheet_bodies(doc)) == n, "a refused request must not leave a surface"
        return msg
    T("boundary_surface between two model EDGES (contact); tangent to a sketch / unknown condition refused up front", t_bnd_edges)

    def bridge_area(t0, t1, w=40.0, n=20000):
        """w * length of the cubic from (20, 0) to (50, 10) with end tangents (t0, 0) and (t1, 0)."""
        s, q = 0.0, (20.0, 0.0)
        for i in range(1, n + 1):
            t = i / n
            h1 = -2 * t ** 3 + 3 * t ** 2
            p = (20 + 30 * h1 + (t ** 3 - 2 * t * t + t) * t0 + (t ** 3 - t * t) * t1, 10 * h1)
            s += math.dist(p, q); q = p
        return w * s

    def t_bnd_tangent():
        doc = new_part(); ed = two_walls(doc)
        s = boundary_surface(doc, [ed(20)["obj"], ed(50)["obj"]], tangency1="tangent")      # raises above 0.5 deg
        a = surface_area(s)
        top = [f for f in faces(doc, "surface") if abs(f["area"] - 800) < 1e-3]
        pts = [(x, 0.0, 20.0) for x in (5, 20, 35)] + [(x, 10.0, 50.0) for x in (5, 20, 35)]
        kink = swx_su._kink_at(doc, s, pts); assert kink < 0.01, kink
        for p in ((20, 0, 20), (20, 10, 50)):
            eq(math.dist(point_on_face(s.GetFaces()[0], p), p), 0.0, 1e-5)
        eq(point_on_face(s.GetFaces()[0], (20, 5, 35))[1], 5.0, 1e-4)                         # point symmetry
        # the profile is a cubic: one tangent length fixes it, the same length must then predict other factors
        lo, hi = 20.0, 60.0
        for _ in range(40):
            m = (lo + hi) / 2
            lo, hi = (m, hi) if bridge_area(m, m, n=2000) < a else (lo, m)
        doc = new_part(); ed = two_walls(doc)
        b = surface_area(boundary_surface(doc, [ed(20)["obj"], ed(50)["obj"]], tangency1=[("tangent", 2.0), ("tangent", 0.5)]))
        rel(b, bridge_area(2 * lo, 0.5 * lo), 5e-5)
        doc = new_part(); ed = two_walls(doc)
        l = surface_area(loft_surface(doc, [ed(20)["obj"], ed(50)["obj"]], start="tangent", end="tangent"))
        rel(a, l, 1e-6)
        return round(a, 4), "loft %.4f" % l, "lengths 2 / 0.5: %.4f" % b, "kink %.4f deg" % kink
    T("boundary_surface tangent at both edges: G1, equal to the tangent loft, a cubic whose length factors predict the area", t_bnd_tangent)

    def t_bnd_curvature():
        # quarter cylinder R 20 (axis x, centre y 20, z 0), then a bridge to a plane: curvature 1/20 at one end, 0 at the other
        out = {}
        for t in ("tangent", "curvature"):
            doc = new_part()
            sk = Sketch(doc, "Right Plane"); sk.arc(0, 20, 20, 20, 0, 0); extrude_surface(doc, sk.close(), 40.0)
            rect_surface(doc, 0, 40, 40, 60, -10.0)
            e = lambda y, z: [q for q in edges(doc, "surface") if q["type"] == "line" and all(
                abs(q[k][1] - y) < 1e-5 and abs(abs(q[k][2]) - z) < 1e-5 for k in ("p1", "p2"))][0]
            s = boundary_surface(doc, [e(0, 0)["obj"], e(-10, 40)["obj"]], tangency1=[t, t])
            fc = cast(s.GetFaces()[0], "IFace2")
            k = []
            for p in ((20, 0, 0), (20, -10, [q for q in edges(doc, "surface") if abs(q["p1"][1] + 10) < 1e-5][0]["p1"][2])):
                n, k1, k2, d1, d2 = swx_su._face_frame(fc, p)
                k.append(max(abs(k1), abs(k2)))
            out[t] = [round(x, 5) for x in k]
        eq(out["curvature"][0], 0.05, 1e-3)
        assert abs(out["tangent"][0] - 0.05) > 5e-3, "the tangent case must differ, or this proves nothing"
        return out
    T("boundary_surface curvature to a cylinder R 20: curvature 1/20 at the seam (tangent alone gives another value)", t_bnd_curvature)

    def t_bnd_normal():
        doc = new_part()
        a = lines(doc, "Front Plane", [(0, 0), (40, 0)])
        b = lines(doc, offset_plane(doc, "Front Plane", 30.0).Name, [(0, 10), (40, 10)])
        s = boundary_surface(doc, [a, b], tangency1="normal")
        fc = s.GetFaces()[0]
        g = [math.degrees(math.acos(min(1.0, abs(swx_su._face_frame(cast(fc, "IFace2"), p)[0][1])))) for p in ((20, 0, 0), (20, 10, 30))]
        assert max(g) < 0.05, g                                     # leaves both sketch planes at right angles
        return round(surface_area(s), 4), g
    T("boundary_surface 'normal' between two sketches: leaves both planes at a right angle", t_bnd_normal)

    def t_bnd_dir2():
        # side curves: two arcs R 25 that leave wall A and reach wall B along the walls -> contact surface = 40 * their length
        def setup():
            doc = new_part(); ed = two_walls(doc); c = []
            for x in (0.0, 40.0):
                sk = Sketch(doc, offset_plane(doc, "Right Plane", x).Name if x else "Right Plane")
                sk.arc(-20, 25, -35, 5, -20, 0); sk.arc(-50, -15, -35, 5, -50, 10); c.append(sk.close())
            return doc, c, [ed(20)["obj"], ed(50)["obj"]]
        exact = 40 * 2 * 25 * math.asin(15 / 25.0)
        doc, c, e = setup(); s0 = surface_area(boundary_surface(doc, c, e)); rel(s0, exact, 1e-4)
        doc, c, e = setup(); s = boundary_surface(doc, c, e, tangency2="tangent"); s1 = surface_area(s)
        k = swx_su._kink_at(doc, s, [(x, 0.0, 20.0) for x in (8, 20, 32)] + [(x, 10.0, 50.0) for x in (8, 20, 32)])
        assert k < 0.01, k
        rel(s1, exact, 1e-4); assert abs(s1 - s0) > 0.01, "the setting changed nothing"
        try: boundary_surface(doc, c, e, tangency2=("tangent", 2.0))
        except SwxError as x: return round(s0, 3), "exact %.3f" % exact, "tangent %.3f" % s1, "kink %.4f" % k, str(x)[:60]
        raise AssertionError("a tangent length with two directions must be refused")
    T("boundary_surface: two directions, contact and tangent on DIRECTION 2 = exact area, G1; a length is refused", t_bnd_dir2)

    def t_bnd_refused():
        doc = new_part()
        rect_surface(doc, 0, 40, 0, 20, 0.0); rect_surface(doc, 0, 40, 50, 70, 0.0)
        def e(z): return [q for q in edges(doc, "surface") if q["type"] == "line" and abs(q["p1"][2] - z) < 1e-6 and abs(q["p2"][2] - z) < 1e-6][0]["obj"]
        c = []
        for x in (0, 40):
            s3 = Sketch3D(doc); s3.spline([(x, 0, 20), (x, 6, 35), (x, 0, 50)]); c.append(s3.close())
        try:
            boundary_surface(doc, c, [e(20), e(50)], tangency2="tangent")
        except SwxError as x:
            assert len(sheet_bodies(doc)) == 2 and not feature_errors(doc) and not sw_dialogs(), (len(sheet_bodies(doc)), sw_dialogs())
            return str(x)[:120]
        raise AssertionError("side curves at an angle to the wall must be refused")
    T("boundary_surface: impossible tangency -> message box closed, page cancelled, no surface left, SwxError", t_bnd_refused)

    def t_bridge():
        from swx_su import _face_frame, _normal_curvature
        out = {}
        for tan in (None, "tangent", "curvature"):
            doc = new_part()
            ed = two_walls(doc)
            s = loft_surface(doc, [ed(20)["obj"], ed(50)["obj"]], start=tan, end=tan)
            walls = sorted([f for f in faces(doc, "surface") if f["type"] == "plane" and abs(f["area"] - 800) < 1e-6],
                           key=lambda f: f["point"][1])
            new = cast(body(doc, s.Name).GetFaces()[0], "IFace2")
            c1 = continuity_between(walls[0], new, [(10, 0, 20), (20, 0, 20), (30, 0, 20)])
            c2 = continuity_between(walls[1], new, [(10, 10, 50), (20, 10, 50), (30, 10, 50)])
            assert c1["g0_mm"] < 1e-6 and c2["g0_mm"] < 1e-6
            n, k1, k2, d1, d2 = _face_frame(new, (20.0, 0.0, 20.0))
            out[str(tan)] = (round(surface_area(s), 3), round(c1["g1_deg"], 4), round(c2["g1_deg"], 4),
                             round(abs(_normal_curvature(k1, k2, d1, d2, (0, 0, 1))), 5))
        ang = math.degrees(math.atan2(10, 30))
        eq(out["None"][0], 40 * math.hypot(30, 10), 1e-3); eq(out["None"][1], ang, 1e-3); eq(out["None"][2], ang, 1e-3)
        for k in ("tangent", "curvature"):
            assert out[k][1] < 0.01 and out[k][2] < 0.01 and out[k][0] > out["None"][0], out
        assert out["tangent"][3] > 0.01 and out["curvature"][3] < 1e-4, out      # curvature across the start edge
        return out
    T("loft_surface bridge between two faces: none = 18.43 deg kink; 'tangent' = G1 (0 deg); 'curvature' = G2 (cross curvature 0)", t_bridge)

# =============================================================== filled
if want("fill"):
    def t_fill_sketch():
        doc = new_part()
        sk = Sketch(doc, "Top Plane"); sk.rect(0, 0, 40, 30)
        b = fill_surface(doc, [sk.close()])
        return eq(surface_area(b), 1200.0, 1e-5)
    T("fill_surface: closed rectangle sketch -> 1200", t_fill_sketch)

    def holed(doc):
        sk = Sketch(doc, "Top Plane"); sk.rect(0, 0, 60, 40); sk.circle(30, 20, 8)
        return planar_surface(doc, sk.close())

    def t_fill_hole():
        out = []
        for cont in ("contact", "tangent", "curvature"):
            doc = new_part()
            b = holed(doc)
            eq(surface_area(b), 2400 - PI * 64, 1e-6)
            rim = [e for e in edges(doc, "surface") if e["type"] == "circle"]
            p = fill_surface(doc, [(rim[0]["obj"], cont)])
            out.append(rel(surface_area(p), PI * 64, 1e-5))
            assert len(sheet_bodies(doc)) == 2
        return out
    T("fill_surface: circular hole in a plane, contact / tangent / curvature edge -> pi r^2", t_fill_hole)

    def t_fill_merge():
        doc = new_part()
        b = holed(doc)
        rim = [e for e in edges(doc, "surface") if e["type"] == "circle"]
        m = fill_surface(doc, [(rim[0]["obj"], "tangent")], merge=True)
        assert len(sheet_bodies(doc)) == 1
        return rel(surface_area(m), 2400.0, 1e-6)
    T("fill_surface merge=True: patch knit into the holed surface -> one body, 2400", t_fill_merge)

    def windowed(doc):
        """Half cylinder R20 x 40 with a 12 x 16 window cut through its crown (trim by a sketch)."""
        sk = Sketch(doc, "Front Plane"); sk.arc(0, 0, 20, 0, -20, 0)
        b = extrude_surface(doc, sk.close(), 40.0, midplane=True)
        sk = Sketch(doc, "Top Plane"); sk.rect(-6, -8, 6, 8); tool = sk.close()
        keep = point_on_body(sheet_bodies(doc)[0], (18.0, 8.0, 0.0))[0]
        trim_surface(doc, tool, [keep], keep=True)
        return 20 * 2 * math.asin(6 / 20.0) * 16          # area of the window on the cylinder

    def t_fill_cyl():
        out = {}
        for cont in ("contact", "tangent", "curvature"):
            doc = new_part()
            a_win = windowed(doc)
            body_ = sheet_bodies(doc)[0]
            rel(surface_area(body_), PI * 20 * 40 - a_win, 1e-6)
            rim = [e for e in open_edges(body_) if max(abs(e["p1"][2]), abs(e["p2"][2])) < 8.001
                   and max(abs(e["p1"][0]), abs(e["p2"][0])) < 6.001]
            assert len(rim) == 4, len(rim)
            p = fill_surface(doc, [(e, cont) for e in rim])
            # tangency of the patch to the cylinder along the window edge z = 8 (model), mid point
            cyl = [f for f in faces(doc, "surface") if f["type"] == "cylinder"][0]
            pf = cast(p.GetFaces()[0], "IFace2")
            c = continuity_between(cyl, pf, [(0.0, 20.0, 8.0), (3.0, math.sqrt(400 - 9), 8.0)])
            top = point_on_face(pf, (0.0, 30.0, 0.0))
            out[cont] = (round(surface_area(p), 3), round(c["g1_deg"], 3), round(top[1], 4))
        # contact: a taut patch well below the cylinder crown; tangent / curvature: close to the cylinder
        assert out["contact"][2] < 19.9 and out["contact"][1] > 2.0, out
        for k in ("tangent", "curvature"):
            assert out[k][1] < 0.5, out
            rel(out[k][0], a_win, 5e-3)
            eq(out[k][2], 20.0, 0.1)                 # a fill is not the cylinder: crown within 0.1 mm
        return round(a_win, 3), out
    T("fill_surface on a window in a cylinder: contact is flat-ish, tangent / curvature rebuild the cylinder (G1 < 0.5 deg)", t_fill_cyl)

    def t_fill_constraint():
        doc = new_part()
        sk = Sketch(doc, "Top Plane"); sk.rect(0, 0, 40, 30); bnd = sk.close()          # model z 0..-30
        pl = offset_plane(doc, "Front Plane", 15.0, flip=True)
        assert abs(plane_info(doc, pl.Name)[0][2] + 15) < 1e-6, plane_info(doc, pl.Name)
        sk = Sketch(doc, pl.Name)
        a = sk.to_sketch(5, 0, -15); m = sk.to_sketch(20, 8, -15); c = sk.to_sketch(35, 0, -15)
        sk.arc3(a[0], a[1], c[0], c[1], m[0], m[1]); con = sk.close()
        b = fill_surface(doc, [bnd], constraints=[con])
        p, _ = point_on_body(b, (20.0, 8.0, -15.0))
        d = math.dist(p, (20.0, 8.0, -15.0))
        assert d < 0.02, d
        assert surface_area(b) > 1200 + 20
        return round(surface_area(b), 3), round(d, 5)
    T("fill_surface with a constraint curve: the patch passes through the curve's crown, area > flat", t_fill_constraint)

# =============================================================== offset / extend / untrim
if want("offset"):
    def t_offset():
        doc = new_part()
        b = half_cyl(doc, 20.0, 30.0)
        o1 = offset_surface(doc, b.GetFaces(), 5.0)
        a1 = surface_area(o1)
        b = body(doc, b.Name)
        o2 = offset_surface(doc, b.GetFaces(), 5.0, reverse=True)
        a2 = surface_area(o2)
        got = sorted([a1, a2])
        eq(got[0], PI * 15 * 30, 1e-5); eq(got[1], PI * 25 * 30, 1e-5)
        b = body(doc, b.Name)
        o3 = offset_surface(doc, b.GetFaces(), 0.0)
        eq(surface_area(o3), PI * 20 * 30, 1e-6)
        assert len(sheet_bodies(doc)) == 4
        return [round(a1, 3), round(a2, 3)]
    T("offset_surface: half cylinder +5 / reverse -> pi (R -+ 5) L; distance 0 = copy", t_offset)

    def t_offset_sphere():
        doc = new_part()
        sk = Sketch(doc, "Front Plane"); sk.arc(0, 0, 25, 0, 0, 25); sk.centerline(0, 0, 0, 40)
        b = revolve_surface(doc, sk.close())
        o = offset_surface(doc, b.GetFaces(), 3.0)
        a = surface_area(o)
        assert abs(a - 2 * PI * 28 ** 2) < 1e-4 or abs(a - 2 * PI * 22 ** 2) < 1e-4, a
        return round(a, 4)
    T("offset_surface: hemisphere by 3 -> 2 pi (R +- 3)^2", t_offset_sphere)

    def t_offset_solid_face():
        doc = new_part(); block(doc)
        top = [f for f in faces(doc) if f["type"] == "plane" and f["normal"][1] > 0.99][0]
        o = offset_surface(doc, [top], 4.0)
        lo, hi = body_box(o)
        assert abs(hi[1] - 24) < 1e-6 or abs(hi[1] - 16) < 1e-6, hi
        return eq(surface_area(o), 1200.0, 1e-6), round(hi[1], 3)
    T("offset_surface from a face of a SOLID: 1200 mm2 sheet 4 mm off the top", t_offset_solid_face)

    def t_extend():
        doc = new_part()
        b = rect_surface(doc, 0, 40, 0, 30)
        e = [d for d in edges(doc, "surface") if abs(d["p1"][0] - 40) < 1e-6 and abs(d["p2"][0] - 40) < 1e-6][0]
        da = extend_surface(doc, [e["obj"]], 10.0)
        eq(da, 300.0, 1e-6)
        lo, hi = body_box(sheet_bodies(doc)[0])
        eq(hi[0], 50.0, 1e-6)
        doc = new_part()
        b = half_cyl(doc, 20.0, 30.0)
        e = [d for d in edges(doc, "surface") if d["type"] == "circle"][0]
        da2 = extend_surface(doc, [e["obj"]], 10.0)
        eq(da2, PI * 20 * 10, 1e-5)
        doc = new_part()
        b = half_cyl(doc, 20.0, 30.0)
        e = [d for d in edges(doc, "surface") if d["type"] == "line"][0]
        da3 = extend_surface(doc, [e["obj"]], 5.0, linear=False)                 # same surface: 5 mm of arc
        eq(da3, 5.0 * 30, 1e-2)
        assert all(f["type"] == "cylinder" for f in faces(doc, "surface"))
        return round(da, 4), round(da2, 4), round(da3, 4)
    T("extend_surface: plane edge +10 -> +300; cylinder end +10 -> + pi R 10; straight edge 'same surface' +5 of arc", t_extend)

    def t_untrim():
        doc = new_part()
        sk = Sketch(doc, "Top Plane"); sk.rect(0, 0, 60, 40); sk.circle(30, 20, 8)
        b = planar_surface(doc, sk.close())
        f = cast(sheet_bodies(doc)[0].GetFaces()[0], "IFace2")
        r = untrim_surface(doc, f, which="internal")
        eq(r["area_added"], PI * 64, 1e-6)
        assert len(sheet_bodies(doc)) == 1
        return eq(surface_area(sheet_bodies(doc)[0]), 2400.0, 1e-6)
    T("untrim_surface: 'internal' fills the hole of a planar surface -> 2400", t_untrim)

    def t_untrim_ext():
        doc = new_part()
        sk = Sketch(doc, "Front Plane"); sk.arc(0, 0, 20, 0, -20, 0)
        b = extrude_surface(doc, sk.close(), 40.0, midplane=True)
        sk = Sketch(doc, "Top Plane"); sk.circle(0, 0, 10); tool = sk.close()
        keep = point_on_body(sheet_bodies(doc)[0], (0.0, 20.0, 0.0))[0]
        trim_surface(doc, tool, [keep], keep=True)                                # a round patch of the cylinder
        a0 = surface_area(sheet_bodies(doc)[0])
        f = cast(sheet_bodies(doc)[0].GetFaces()[0], "IFace2")
        r = untrim_surface(doc, f, which="all", merge=False)
        new = max(sheet_bodies(doc), key=surface_area)
        lo, hi = body_box(new)
        # natural boundary: a 4-sided patch of the same cylinder that contains the round one
        assert len(sheet_bodies(doc)) == 2
        assert surface_area(new) > a0 * 1.2 and len(open_edges(new)) == 4, (a0, surface_area(new), len(open_edges(new)))
        assert all(f["type"] == "cylinder" for f in faces(doc, "surface"))
        rel(a0, _disc_on_cyl(20.0, 10.0), 1e-3)      # SOLIDWORKS: 324.92, exact 325.04 (projected trim curves are splines)
        return round(a0, 3), round(surface_area(new), 3)
    T("untrim_surface: round patch of a cylinder, merge=False -> separate 4-sided body of the same cylinder; patch area by quadrature", t_untrim_ext)

# =============================================================== trim
if want("trim"):
    def t_trim_sketch():
        doc = new_part()
        b = rect_surface(doc, 0, 100, -50, 0)
        sk = Sketch(doc, "Top Plane"); sk.circle(50, 25, 10); tool = sk.close()
        r = trim_surface(doc, tool, [(5.0, 0.0, -5.0)], keep=True)
        eq(surface_area(sheet_bodies(doc)[0]), 5000 - PI * 100, 1e-6)
        doc = new_part()
        b = rect_surface(doc, 0, 100, -50, 0)
        sk = Sketch(doc, "Top Plane"); sk.circle(50, 25, 10); tool = sk.close()
        r = trim_surface(doc, tool, [(5.0, 0.0, -5.0)], keep=False)
        return eq(surface_area(sheet_bodies(doc)[0]), PI * 100, 1e-6), round(r["area_removed"], 3)
    T("trim_surface (standard, sketch tool): keep outside -> 5000 - pi r^2; remove outside -> pi r^2", t_trim_sketch)

    def t_trim_plane():
        doc = new_part()
        b = rect_surface(doc, -30, 70, -50, 0)
        r = trim_surface(doc, "Right Plane", [(40.0, 0.0, -10.0)], keep=True)
        lo, hi = body_box(sheet_bodies(doc)[0])
        eq(lo[0], 0.0, 1e-6)
        return eq(surface_area(sheet_bodies(doc)[0]), 3500.0, 1e-6)
    T("trim_surface: reference plane as the tool -> 3500, x >= 0", t_trim_plane)

    def crossed(doc):
        a = rect_surface(doc, -50, 50, -25, 25)                              # y = 0
        s = lines(doc, "Top Plane", [(0, -25), (0, 25)])                     # x = 0, z -25..25
        b = extrude_surface(doc, s, 40.0, midplane=True)                     # y -20..20
        return a.Name, b.Name

    def t_trim_body_tool():
        doc = new_part()
        an, bn = crossed(doc)
        r = trim_surface(doc, body(doc, bn), [(30.0, 0.0, 0.0)], keep=True)
        tot = sorted(round(surface_area(x), 4) for x in sheet_bodies(doc))
        assert tot == [2000.0, 2500.0], tot
        return tot
    T("trim_surface: surface body as the tool trims the other one (tool unchanged) -> 2500 + 2000", t_trim_body_tool)

    def t_trim_mutual():
        doc = new_part()
        an, bn = crossed(doc)
        r = trim_surface(doc, [body(doc, an), body(doc, bn)], [(30.0, 0.0, 0.0), (0.0, 10.0, 0.0)], keep=True, mutual=True)
        sb = sheet_bodies(doc)
        assert len(sb) == 1, [x.Name for x in sb]
        assert sb[0].GetFaceCount() == 2 and r["emulated"]
        return eq(surface_area(sb[0]), 2500.0 + 1000.0, 1e-6)
    T("trim_surface mutual (emulated by two standard trims + knit): +x half and +y half -> one L body 3500", t_trim_mutual)

    def t_trim_wrong_pick():
        doc = new_part()
        b = rect_surface(doc, 0, 100, -50, 0)
        sk = Sketch(doc, "Top Plane"); sk.circle(50, 25, 10); tool = sk.close()
        try:
            trim_surface(doc, tool, [(5.0, 30.0, -5.0)], keep=True)            # 30 mm above the surface
        except SwxError as e:
            return str(e)[:70]
        raise AssertionError("a pick point off the surface must raise")
    T("trim_surface: a pick point that is not on the surface raises", t_trim_wrong_pick)

# =============================================================== knit, gaps, solid
if want("knit"):
    def t_knit():
        doc = new_part()
        rect_surface(doc, 0, 40, 0, 30); rect_surface(doc, 40, 80, 0, 30)
        g = gap_report(doc, 1.0)
        assert g and g[0]["gap_mm"] < 1e-9, g
        r = knit(doc)
        assert len(sheet_bodies(doc)) == 1
        b = sheet_bodies(doc)[0]
        eq(surface_area(b), 2400.0, 1e-6)
        return r["sheets"], b.GetFaceCount(), r["open_edges"]
    T("knit: two rectangles sharing an edge -> one body 2400; gap_report says gap 0", t_knit)

    def t_knit_gap():
        out = {}
        for tol in (0.01, 0.1):
            doc = new_part()
            rect_surface(doc, 0, 40, 0, 30); rect_surface(doc, 40.05, 80, 0, 30)
            g = gap_report(doc, 1.0)
            eq(g[0]["gap_mm"], 0.05, 1e-6)
            try:
                r = knit(doc, tol=tol)
                out[tol] = (len(sheet_bodies(doc)), r["open_edges"])
            except SwxError:
                out[tol] = "refused"
        assert out[0.01] == "refused", out
        assert out[0.1] != "refused" and out[0.1][0] == 1, out
        return out
    T("knit gap control: a 0.05 mm gap is refused with tol = 0.01 and knit with tol = 0.1; gap_report measures 0.05", t_knit_gap)

    def box_shell(doc):
        sk = Sketch(doc, "Top Plane"); sk.rect(0, 0, 40, 30)
        b = extrude_surface(doc, sk.close(), 20.0)
        assert b.GetFaceCount() == 4 and len(open_edges(b)) == 8
        for y in (0.0, 20.0):
            lo = [e for e in open_edges(body(doc, b.Name)) if abs(e["p1"][1] - y) < 1e-6 and abs(e["p2"][1] - y) < 1e-6]
            planar_surface(doc, lo)
        assert len(sheet_bodies(doc)) == 3

    def t_knit_solid():
        doc = new_part(); box_shell(doc)
        r = knit(doc, try_solid=True)
        n = len(bodies(doc))
        if n == 0:
            raise AssertionError("knit(try_solid=True) left a closed sheet body, open edges %s" % r["open_edges"])
        return eq(vol(doc), 24000.0, 1e-6), r["solids"]
    T("knit try_solid: 4 walls + 2 planar caps -> solid 24000", t_knit_solid)

    def t_knit_then_thicken():
        doc = new_part(); box_shell(doc)
        r = knit(doc)
        assert r["open_edges"] == 0 and len(bodies(doc)) == 0
        s = solid_from_surface(doc)
        return eq(s["volume_mm3"], 24000.0, 1e-6)
    T("knit (no solid) -> 0 open edges -> solid_from_surface 24000", t_knit_then_thicken)

    def t_fill_solid():
        doc = new_part()
        sk = Sketch(doc, "Top Plane"); sk.rect(0, 0, 40, 30)
        b = extrude_surface(doc, sk.close(), 20.0)
        lo = [e for e in open_edges(body(doc, b.Name)) if abs(e["p1"][1]) < 1e-6 and abs(e["p2"][1]) < 1e-6]
        fill_surface(doc, [(e, "contact") for e in lo], merge=True)
        hi = [e for e in open_edges(sheet_bodies(doc)[0]) if abs(e["p1"][1] - 20) < 1e-6]
        r = fill_surface(doc, [(e, "contact") for e in hi], merge=True, try_solid=True)
        assert r is None and len(bodies(doc)) == 1, (r, len(bodies(doc)))
        return eq(vol(doc), 24000.0, 1e-5)
    T("fill_surface merge + try_solid: the last patch closes the box into a solid 24000", t_fill_solid)

# =============================================================== thicken
if want("thicken"):
    def t_thicken_plane():
        doc = new_part()
        b = rect_surface(doc, 0, 50, 0, 40)
        r = thicken(doc, b, 3.0)
        eq(r["volume_mm3"], 6000.0, 1e-6)
        doc = new_part()
        b = rect_surface(doc, 0, 50, 0, 40)
        r2 = thicken(doc, b, 3.0, side="both")
        lo, hi = bbox(doc)
        eq(lo[1], -3.0, 1e-6); eq(hi[1], 3.0, 1e-6)
        return eq(r2["volume_mm3"], 12000.0, 1e-6)
    T("thicken: plane 50 x 40, 3 mm -> 6000; both sides -> 12000, y -3..3", t_thicken_plane)

    def t_thicken_cyl():
        got = []
        for side in ("one", "two"):
            doc = new_part()
            b = half_cyl(doc, 20.0, 30.0)
            got.append(thicken(doc, b, 2.0, side=side)["volume_mm3"])
        got.sort()
        eq(got[0], PI / 2 * (20 ** 2 - 18 ** 2) * 30, 1e-4); eq(got[1], PI / 2 * (22 ** 2 - 20 ** 2) * 30, 1e-4)
        return [round(g, 3) for g in got]
    T("thicken: half cylinder 2 mm, sides one / two -> pi/2 (R^2 - (R -+ 2)^2) L", t_thicken_cyl)

    def t_thicken_cut():
        doc = new_part(); block(doc, 60, 40, 20)
        s = rect_surface(doc, 20, 40, -30, -10, 10.0)
        r = thicken_cut(doc, s, 3.0)
        eq(r["volume_mm3"], 20 * 20 * 3.0, 1e-6)
        return eq(vol(doc), 48000 - 1200.0, 1e-6)
    T("thicken_cut: 20 x 20 sheet inside a block, 3 mm -> removes 1200", t_thicken_cut)

    def t_cut_surface():
        doc = new_part(); block(doc, 60, 40, 20)
        s = rect_surface(doc, -10, 70, -50, 10, 8.0)
        dv = cut_with_surface(doc, s)
        assert abs(dv - 60 * 40 * 8) < 1e-5 or abs(dv - 60 * 40 * 12) < 1e-5, dv
        return round(dv, 4)
    T("cut_with_surface: planar sheet at y = 8 through a block -> removes 19200 or 28800", t_cut_surface)

# =============================================================== delete / replace face
if want("faces"):
    def t_delete():
        doc = new_part(); block(doc)
        top = [f for f in faces(doc) if f["type"] == "plane" and f["normal"][1] > 0.99][0]
        r = delete_face(doc, [top], "delete")
        assert r["solids"] == 0 and r["sheets"] == 1
        eq(r["area_mm2"], 2 * (1200 + 800 + 600) - 1200, 1e-6)
        assert len(open_edges(sheet_bodies(doc)[0])) == 4
        return r["area_mm2"]
    T("delete_face 'delete': block minus its top -> open surface body 4000 mm2, 4 open edges", t_delete)

    def t_delete_patch():
        doc = new_part(); block(doc)
        e = [d for d in edges(doc) if d["type"] == "line" and abs(d["length"] - 40) < 1e-6
             and abs(d["mid"][1] - 20) < 1e-6][0]
        fillet(doc, [e["obj"]], 5.0)
        v1 = vol(doc)
        eq(v1, 24000 - (25 - PI * 25 / 4) * 40, 1e-5)
        cyl = [f for f in faces(doc) if f["type"] == "cylinder"]
        r = delete_face(doc, cyl, "patch")
        assert r["solids"] == 1
        return round(v1, 3), eq(r["volume_mm3"], 24000.0, 1e-6)
    T("delete_face 'patch': removes a fillet, neighbours extend -> block volume back to 24000", t_delete_patch)

    def t_delete_fill():
        doc = new_part(); block(doc)
        e = [d for d in edges(doc) if d["type"] == "line" and abs(d["length"] - 40) < 1e-6
             and abs(d["mid"][1] - 20) < 1e-6][0]
        fillet(doc, [e["obj"]], 5.0)
        cyl = [f for f in faces(doc) if f["type"] == "cylinder"]
        v1 = vol(doc)
        r = delete_face(doc, cyl, "fill")
        assert r["solids"] == 1
        # the patch must follow the two arc ends of the gap, so it rebuilds the round (not a flat chamfer)
        assert not feature_errors(doc)
        return rel(r["volume_mm3"], v1, 1e-3), round(v1, 3)
    T("delete_face 'fill': fillet face deleted and re-filled by one patch -> still a solid, volume within 0.1 % of the filleted block", t_delete_fill)

    def t_replace():
        doc = new_part(); block(doc)
        s = rect_surface(doc, -10, 50, -40, 10, 25.0)
        top = [f for f in faces(doc) if f["type"] == "plane" and f["normal"][1] > 0.99 and abs(f["area"] - 1200) < 1e-6][0]
        dv = replace_face(doc, [top], s)
        eq(dv, 1200 * 5.0, 1e-5)
        lo, hi = bbox(doc)
        return eq(hi[1], 25.0, 1e-6)
    T("replace_face: top of a block replaced by a sheet 5 mm higher -> +6000, top at y = 25", t_replace)

    def t_replace_curved():
        doc = new_part(); block(doc, 40, 30, 20)                               # x 0..40, z -30..0
        sk = Sketch(doc, "Front Plane"); sk.arc3(-5, 22, 45, 22, 20, 28); prof = sk.close()
        s = extrude_surface(doc, prof, 50.0, depth2=20.0)
        top = [f for f in faces(doc) if f["type"] == "plane" and f["normal"][1] > 0.99 and abs(f["area"] - 1200) < 1e-6][0]
        dv = replace_face(doc, [top], s)
        # arc through (-5,22) (20,28) (45,22): chord 50, sagitta 6 -> R = (25^2 + 36) / 12
        R = (625 + 36) / 12.0; yc = 28 - R
        seg = lambda x: 0.5 * (x * math.sqrt(R * R - x * x) + R * R * math.asin(x / R))
        area_under = (seg(20) - seg(-20)) + 40 * (yc - 20)                      # between y = 20 and the arc, x 0..40
        return rel(dv, area_under * 30, 1e-6)
    T("replace_face with a cylindrical sheet: added volume = area under the arc x depth", t_replace_curved)

# =============================================================== fillets
if want("fillet"):
    def lshape(doc):
        s = lines(doc, "Front Plane", [(0, 0), (40, 0), (40, 30)])
        return extrude_surface(doc, s, 50.0)

    def corner_edge(doc):
        return [e for e in edges(doc, "surface") if e["type"] == "line" and abs(e["length"] - 50) < 1e-6
                and abs(e["mid"][0] - 40) < 1e-6 and abs(e["mid"][1]) < 1e-6][0]

    def t_sfillet():
        doc = new_part(); lshape(doc)
        c0 = edge_continuity(corner_edge(doc))
        eq(c0["g1_deg"], 90.0, 1e-6); assert c0["class"] == "G0"
        r = surface_fillet(doc, [corner_edge(doc)["obj"]], 5.0)
        eq(r["area_mm2"], PI / 2 * 5 * 50, 1e-6)
        b = sheet_bodies(doc)[0]
        eq(surface_area(b), (35 + 25) * 50 + PI / 2 * 5 * 50, 1e-6)
        inner = [e for e in edges(doc, "surface") if e not in open_edges(b)]
        cs = []
        for e in casts(b.GetEdges(), "IEdge"):
            if len([f for f in e.GetTwoAdjacentFaces2() if f is not None]) == 2:
                cs.append(edge_continuity(e))
        assert len(cs) == 2 and all(c["class"] == "G1" for c in cs), cs
        for c in cs:
            eq(c["g1_deg"], 0.0, 1e-6); eq(c["g2"], 1 / 5.0, 1e-6)
        return round(r["area_mm2"], 4), [c["class"] for c in cs], round(cs[0]["g2"], 5)
    T("surface_fillet R5 on a knit L surface: area pi/2 R L; edge_continuity G0 before, G1 with curvature jump 1/R after", t_sfillet)

    def t_sfillet_cc():
        doc = new_part(); lshape(doc)
        r = surface_fillet(doc, [corner_edge(doc)["obj"]], 5.0, curvature_continuous=True)
        b = sheet_bodies(doc)[0]
        cs = []
        for e in casts(b.GetEdges(), "IEdge"):
            if len([f for f in e.GetTwoAdjacentFaces2() if f is not None]) == 2:
                cs.append(edge_continuity(e))
        assert len(cs) == 2 and all(c["class"] == "G2" for c in cs), cs
        assert all(c["g1_deg"] < 1e-3 and c["g2"] < 1e-3 for c in cs), cs
        a = r["area_mm2"]
        assert abs(a - PI / 2 * 5 * 50) > 1.0 and 300 < a < 500, a        # not a circular arc section
        return round(a, 4), [(round(c["g1_deg"], 6), round(c["g2"], 6)) for c in cs]
    T("surface_fillet curvature continuous: both fillet edges G2 (curvature jump 0), area differs from the circular one", t_sfillet_cc)

    def two_sheets(doc):
        a = lines(doc, "Front Plane", [(0, 0), (40, 0)]); extrude_surface(doc, a, 50.0)
        b = lines(doc, "Front Plane", [(40, 0), (40, 30)]); extrude_surface(doc, b, 50.0)
        sb = sheet_bodies(doc)
        assert len(sb) == 2
        return sb

    def t_ffillet():
        doc = new_part(); sb = two_sheets(doc)
        r = face_fillet(doc, sb[0].GetFaces(), sb[1].GetFaces(), 5.0)
        eq(r["area_mm2"], PI / 2 * 5 * 50, 1e-6)
        assert len(sheet_bodies(doc)) == 1
        b = sheet_bodies(doc)[0]
        eq(surface_area(b), (35 + 25) * 50 + PI / 2 * 5 * 50, 1e-6)
        fc = r["faces"][0]
        assert fc["type"] == "cylinder" and abs(fc["origin"][0] - 35) < 1e-6 and abs(fc["origin"][1] - 5) < 1e-6, fc
        return round(r["area_mm2"], 4), r["reverse"]
    T("face_fillet between two SEPARATE surface bodies R5: pi/2 R L, trimmed and knit into one body, axis inside the corner", t_ffillet)

    def t_ffillet_cc():
        doc = new_part(); sb = two_sheets(doc)
        r = face_fillet(doc, sb[0].GetFaces(), sb[1].GetFaces(), 5.0, curvature_continuous=True)
        b = sheet_bodies(doc)[0]
        cs = []
        for e in casts(b.GetEdges(), "IEdge"):
            if len([f for f in e.GetTwoAdjacentFaces2() if f is not None]) == 2:
                cs.append(edge_continuity(e))
        assert len(cs) == 2 and all(c["class"] == "G2" for c in cs), cs
        doc2 = new_part(); lshape(doc2)
        r2 = surface_fillet(doc2, [corner_edge(doc2)["obj"]], 5.0, curvature_continuous=True)
        return round(r["area_mm2"], 4), round(r2["area_mm2"], 4), r["reverse"]
    T("face_fillet curvature continuous between two bodies: G2 at both edges", t_ffillet_cc)

    def t_ffillet_notrim():
        doc = new_part(); sb = two_sheets(doc)
        r = face_fillet(doc, sb[0].GetFaces(), sb[1].GetFaces(), 5.0, trim=False)
        assert len(sheet_bodies(doc)) == 3, len(sheet_bodies(doc))
        ar = sorted(round(surface_area(x), 4) for x in sheet_bodies(doc))
        assert 1500.0 in ar and 2000.0 in ar, ar                     # the two sheets are untouched
        assert r["faces"][0]["type"] == "cylinder" and abs(r["faces"][0]["radius"] - 5) < 1e-9
        assert r["area_mm2"] >= PI / 2 * 5 * 50 - 1e-6, r["area_mm2"]     # the loose fillet may run past the ends
        return ar
    T("face_fillet trim=False: R5 fillet stays a separate third body, the two sheets untouched", t_ffillet_notrim)

# =============================================================== curves
if want("curves"):
    def t_split():
        doc = new_part()
        b = rect_surface(doc, 0, 60, -40, 0)
        sk = Sketch(doc, "Top Plane"); sk.circle(30, 20, 8); s = sk.close()
        n = split_line(doc, s, sheet_bodies(doc)[0].GetFaces())
        fa = sorted(f["area"] for f in faces(doc, "surface"))
        eq(fa[0], PI * 64, 1e-6); eq(fa[1], 2400 - PI * 64, 1e-6)
        return n, [round(a, 3) for a in fa]
    T("split_line: circle projected on a planar surface -> 2 faces, pi r^2 and the rest", t_split)

    def t_split_cyl():
        doc = new_part()
        sk = Sketch(doc, "Front Plane"); sk.arc(0, 0, 20, 0, -20, 0)
        b = extrude_surface(doc, sk.close(), 40.0, midplane=True)
        sk = Sketch(doc, "Top Plane"); sk.rect(-6, -8, 6, 8); s = sk.close()
        n = split_line(doc, s, sheet_bodies(doc)[0].GetFaces())
        fa = sorted(f["area"] for f in faces(doc, "surface"))
        return n, rel(fa[0], 20 * 2 * math.asin(0.3) * 16, 1e-6)
    T("split_line on a cylinder: 12 x 16 rectangle -> face area R * 2 asin(6/R) * 16", t_split_cyl)

    def t_projected():
        doc = new_part()
        sk = Sketch(doc, "Front Plane"); sk.arc(0, 0, 20, 0, -20, 0)
        b = extrude_surface(doc, sk.close(), 40.0, midplane=True)
        s = lines(doc, "Top Plane", [(-10, -15), (10, -15)])                 # model z = 15
        f = projected_curve(doc, s, sheet_bodies(doc)[0].GetFaces())
        L = curve_length(doc, f.Name)
        return f.Name, eq(L, 20 * 2 * math.asin(0.5), 1e-6)
    T("projected_curve: line projected on a cylinder -> arc of length R * 2 asin(10/R)", t_projected)

    def t_curve_pts():
        doc = new_part()
        f = curve_through_points(doc, [(0, 0, 0), (10, 0, 0), (25, 0, 0), (40, 0, 0)])
        L = curve_length(doc, f.Name)
        eq(L, 40.0, 1e-6)
        prof = lines(doc, "Right Plane", [(0, 0), (0, 10)])
        b = sweep_surface(doc, prof, f.Name)
        return f.Name, eq(surface_area(b), 400.0, 1e-5)
    T("curve_through_points: collinear points -> length 40; usable as a sweep path (area 400)", t_curve_pts)

    def t_spline3d():
        doc = new_part()
        R = 20.0
        pts = [(R * math.cos(t), R * math.sin(t), 5.0 * t) for t in [i * math.pi / 12 for i in range(13)]]
        s = spline_3d(doc, pts)
        L = curve_length(doc, s)
        want_l = math.pi * math.hypot(R, 5.0)                                  # half turn of a helix
        rel(L, want_l, 2e-4)
        s2 = Sketch3D(doc); s2.line((0, 0, 0), (3, 4, 12)); n2 = s2.close()
        eq(curve_length(doc, n2), 13.0, 1e-9)
        return s, round(L, 4), round(want_l, 4)
    T("spline_3d through 13 points of a helix: length within 0.02 % of pi sqrt(R^2 + c^2); Sketch3D line 3-4-12 = 13", t_spline3d)

    def t_sketch_spline():
        doc = new_part()
        pts = [(30 * math.cos(t), 30 * math.sin(t)) for t in [i * math.pi / 16 for i in range(17)]]
        s = sketch_spline(doc, "Front Plane", pts)
        rel(curve_length(doc, s), PI * 30, 1e-4)
        b = extrude_surface(doc, s, 10.0)
        return rel(surface_area(b), PI * 30 * 10, 1e-4)
    T("sketch_spline through 17 points of a semicircle: length and extruded area within 0.01 % of the circle", t_sketch_spline)

    def t_composite():
        doc = new_part()
        a = lines(doc, "Front Plane", [(0, 0), (30, 0)])
        b = lines(doc, "Top Plane", [(30, 0), (30, -40)])                      # model (30,0,0) -> (30,0,40)
        f = composite_curve(doc, [a, b])
        return f.Name, eq(curve_length(doc, f.Name), 70.0, 1e-6)
    T("composite_curve: two sketches end to end -> one curve of length 70", t_composite)

# =============================================================== move / copy / mirror
if want("move"):
    def t_move():
        doc = new_part()
        b = rect_surface(doc, 0, 40, -30, 0)
        move_copy_bodies(doc, [b], translate=(100.0, 5.0, 0.0), copy=True)
        sb = sheet_bodies(doc)
        assert len(sb) == 2
        boxes = sorted(body_box(x)[0][0] for x in sb)
        eq(boxes[0], 0.0, 1e-6); eq(boxes[1], 100.0, 1e-6)
        eq(sum(surface_area(x) for x in sb), 2400.0, 1e-6)
        far = max(sb, key=lambda x: body_box(x)[0][0])
        move_copy_bodies(doc, [far], translate=(0.0, 0.0, 50.0))
        far = max(sheet_bodies(doc), key=lambda x: body_box(x)[0][0])
        lo, hi = body_box(far)
        eq(lo[2], 20.0, 1e-6); eq(lo[1], 5.0, 1e-6)
        return len(sheet_bodies(doc)), lo
    T("move_copy_bodies: copy +100 x, then move the copy +50 z (no new body)", t_move)

    def t_rotate():
        doc = new_part()
        b = rect_surface(doc, 10, 50, -30, 0)
        move_copy_bodies(doc, [b], rotate_deg=(0.0, 0.0, 90.0))
        lo, hi = body_box(sheet_bodies(doc)[0])
        eq(lo[1], 10.0, 1e-6); eq(hi[1], 50.0, 1e-6); eq(abs(lo[0] - hi[0]), 0.0, 1e-6)
        doc = new_part()
        b = rect_surface(doc, 10, 50, -30, 0)
        move_copy_bodies(doc, [b], rotate_deg=(90.0, 0.0, 0.0), about=(0.0, 5.0, 0.0))   # about X through y = 5
        lo2, hi2 = body_box(sheet_bodies(doc)[0])
        eq(lo2[2], -5.0, 1e-6); eq(hi2[2], -5.0, 1e-6); eq(lo2[1], 5.0, 1e-6); eq(hi2[1], 35.0, 1e-6)
        return lo, hi, lo2, hi2
    T("move_copy_bodies: rotate 90 deg about Z -> sheet in x = 0, y 10..50; 90 deg about X through (0, 5, 0) -> z = -5, y 5..35", t_rotate)

    def t_mirror():
        doc = new_part()
        sk = Sketch(doc, "Front Plane"); sk.arc(0, 0, 20, 0, -20, 0)
        b = extrude_surface(doc, sk.close(), 30.0)
        z = body_box(b)
        mirror_bodies(doc, "Front Plane")
        sb = sheet_bodies(doc)
        assert len(sb) == 1, [x.Name for x in sb]
        lo, hi = body_box(sb[0])
        eq(hi[2] - lo[2], 60.0, 1e-6)
        eq(surface_area(sb[0]), 2 * PI * 20 * 30, 1e-6)
        doc = new_part()
        b = rect_surface(doc, 10, 40, -30, 0)
        mirror_bodies(doc, "Right Plane", knit_surfaces=False)
        assert len(sheet_bodies(doc)) == 2
        # ONE small body of several, and an open half shell that closes to a solid: both raised although the mirror was made
        doc = new_part()
        rect_surface(doc, 10, 210, -200, 0); small = rect_surface(doc, 300, 310, 0, 10)
        mirror_bodies(doc, "Right Plane", bodies_=[small], knit_surfaces=False)
        eq(sum(surface_area(x) for x in sheet_bodies(doc)), 40000 + 200, 1e-5)
        return round(surface_area(sb[0]), 3)
    T("mirror_bodies: half cylinder mirrored about its end plane and knit -> one body, 2 pi R L; apart -> 2 bodies", t_mirror)

# =============================================================== diagnostics / import
if want("diag"):
    def t_check():
        doc = new_part()
        rect_surface(doc, 0, 40, -30, 0)
        block(doc, 10, 10, 10)
        c = check_bodies(doc)
        assert len(c) == 2 and all(x["faults"] == 0 for x in c), c
        s = [x for x in c if x["kind"] == "surface"][0]; so = [x for x in c if x["kind"] == "solid"][0]
        assert s["open_edges"] == 4 and so["open_edges"] == 0
        return c
    T("check_bodies: clean sheet + clean solid -> 0 faults; open edges 4 / 0", t_check)

    def t_import():
        doc = new_part()
        sk = Sketch(doc, "Front Plane"); sk.arc(0, 0, 20, 0, -20, 0)
        b = extrude_surface(doc, sk.close(), 30.0)
        rect_surface(doc, -20, 20, -30, 0)
        out = []
        for ext in (".x_t", ".step", ".igs"):
            p = os.path.join(OUT, "sheets" + ext)
            if os.path.exists(p):
                os.remove(p)
            clear(doc)                                   # an export writes only the SELECTED bodies when some are
            save_as(doc, p, copy=True)
            d2 = import_surfaces(p)
            sb = sheet_bodies(d2)
            a = sum(surface_area(x) for x in sb)
            tol = 1e-6 if ext == ".x_t" else 1e-4        # STEP / IGES bring the cylinder back 1.9e-5 smaller (measured)
            rel(a, PI * 20 * 30 + 1200, tol)
            c = check_bodies(d2)
            assert all(x["faults"] == 0 for x in c), c
            if ext == ".igs":                            # heal-all with gap closing collapses the open IGES half
                try:                                     # cylinder into a zero-volume solid: must raise
                    import_diagnosis(d2)
                    raise AssertionError("expected the zero-volume-solid guard to raise on the IGES import")
                except SwxError:
                    close(d2)
                    d2 = import_surfaces(p)
                r = import_diagnosis(d2, close_gaps=False)
            else:
                r = import_diagnosis(d2)
            a2 = sum(surface_area(x) for x in sheet_bodies(d2))
            rel(a2, PI * 20 * 30 + 1200, tol)
            out.append((ext, len(sb), len(bodies(d2)), r["code"]))
            close(d2)
        return out
    T("import_surfaces: sheet bodies through Parasolid (1e-6) / STEP / IGES (1e-4) keep their area; import_diagnosis clean (IGES: gap closing raises, fix-faces only is clean)", t_import)

    def t_gap():
        doc = new_part()
        rect_surface(doc, 0, 40, -30, 0); rect_surface(doc, 40.3, 80, -30, 0)
        g = gap_report(doc, 1.0)
        assert len(g) == 1
        eq(g[0]["gap_mm"], 0.3, 1e-6)
        assert gap_report(doc, 0.1) == []
        return g[0]["gap_mm"]
    T("gap_report: two sheets 0.3 mm apart -> one gap of 0.3 (none when max_gap = 0.1)", t_gap)

# =============================================================== continuity
if want("continuity"):
    def t_cont_tangent():
        doc = new_part()
        sk = Sketch(doc, "Front Plane")
        sk.line(-30, 20, 0, 20); sk.arc(0, 0, 20, 0, 0, 20)                  # line tangent to a quarter arc R20
        b = extrude_surface(doc, sk.close(), 25.0)
        assert b.GetFaceCount() == 2
        cs = [edge_continuity(e) for e in casts(b.GetEdges(), "IEdge")
              if len([f for f in e.GetTwoAdjacentFaces2() if f is not None]) == 2]
        assert len(cs) == 1
        c = cs[0]
        eq(c["g1_deg"], 0.0, 1e-6); eq(c["g2"], 1 / 20.0, 1e-9)
        assert c["class"] == "G1"
        return c["class"], round(c["g2"], 6)
    T("edge_continuity: plane tangent to a cylinder R20 -> G1, curvature jump 1/20", t_cont_tangent)

    def t_cont_kink():
        doc = new_part()
        s = lines(doc, "Front Plane", [(0, 0), (40, 0), (60, 20)])
        b = extrude_surface(doc, s, 25.0)
        cs = [edge_continuity(e) for e in casts(b.GetEdges(), "IEdge")
              if len([f for f in e.GetTwoAdjacentFaces2() if f is not None]) == 2]
        eq(cs[0]["g1_deg"], 45.0, 1e-6)
        try:
            edge_continuity(open_edges(b)[0])
            raise AssertionError("open edge must raise")
        except SwxError:
            pass
        return cs[0]["class"], round(cs[0]["g1_deg"], 4)
    T("edge_continuity: two planes at 45 deg -> G0 with g1 = 45; an open edge raises", t_cont_kink)

    def t_cont_same():
        doc = new_part()
        sk = Sketch(doc, "Front Plane"); sk.arc(0, 0, 20, 0, 0, 20); sk.arc(0, 0, 0, 20, -20, 0)
        b = extrude_surface(doc, sk.close(), 25.0)
        cs = [edge_continuity(e) for e in casts(b.GetEdges(), "IEdge")
              if len([f for f in e.GetTwoAdjacentFaces2() if f is not None]) == 2]
        if not cs:                                                            # SOLIDWORKS merged the two arcs into one face
            return "merged into one face"
        assert cs[0]["class"] == "G2", cs[0]
        return cs[0]["class"], round(cs[0]["g2"], 9)
    T("edge_continuity: two arcs of the same circle -> G2 (or one merged face)", t_cont_same)

close_all()
print()
bad = [n for n, ok in res if not ok]
print("%d checks, %d failed" % (len(res), len(bad)))
print("FAILED:", bad)
