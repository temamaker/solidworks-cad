"""Tests of swx_sm (sheet metal) against closed-form results. python -u tests/test_sm.py
Needs SOLIDWORKS; closes all open documents. Every check prints OK/FAIL with the numbers."""
import sys, math, traceback, os
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from swx import *
from swx_sm import *

OUT = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "test_out")
os.makedirs(OUT, exist_ok=True)
res = []
PI = math.pi


def T(name, fn):
    try:
        r = fn(); print("OK  ", name, "->", repr(r)[:300], flush=True); res.append((name, True)); return r
    except Exception as e:
        print("FAIL", name, "->", repr(e)[:500], flush=True); traceback.print_exc(limit=4); res.append((name, False)); return None


def eq(a, b, tol=1e-6, what=""):
    if abs(a - b) > tol:
        raise AssertionError("%s got %.9g expected %.9g (diff %.3g)" % (what, a, b, a - b))
    return round(a, 6)


def size(doc):
    b = bbox(doc)
    return tuple(b[1][i] - b[0][i] for i in range(3))


def vol(doc):
    return mass_props(doc)["volume_mm3"]


def plate(L=100.0, W=60.0, t=1.2, r=1.0, **kw):
    """Flat blank in the XY plane, 0..L x 0..W. Returns (doc, z_top, z_bottom)."""
    doc = new_part()
    sk = Sketch(doc, "Front Plane"); sk.rect(0, 0, L, W)
    base_flange(doc, sk.close(), t, r, **kw)
    b = bbox(doc)
    return doc, b[1][2], b[0][2]


def strip(L1=100.0, L2=50.0, t=1.2, r=1.0, w=40.0, **kw):
    """L-shaped strip from an open two-line profile (sketch dims L1, L2), width w."""
    doc = new_part()
    sk = Sketch(doc, "Front Plane"); sk.line(0, 0, L1, 0); sk.line(L1, 0, L1, L2)
    base_flange(doc, sk.close(), t, r, depth=w, **kw)
    return doc


sw = connect(); close_all()
cm = fast_api(); cm.__enter__()
try:
    # ------------------------------------------------------------------ 1. base flange, one 90 deg bend
    t, r, w = 1.2, 1.0, 40.0
    doc = T("strip: base_flange open profile", lambda: strip(t=t, r=r, w=w))
    s = size(doc)
    O1, O2 = s[0], s[1]                                   # outside leg lengths

    def flat_len(K=None, BA=None, BD=None, t=t, r=r, O1=None, O2=None):
        if BD is not None:
            return O1 + O2 - BD
        ba = BA if BA is not None else PI / 2 * (r + K * t)
        return O1 + O2 - 2 * (r + t) + ba

    def folded_volume(O1, O2, t, r, w):
        return t * w * ((O1 - r - t) + (O2 - r - t) + PI / 2 * (r + t / 2))

    T("strip: outside dims are sketch + 0 or + t", lambda: (s, [eq(min(abs(O1 - 100), abs(O1 - 101.2)), 0, 1e-6), eq(min(abs(O2 - 50), abs(O2 - 51.2)), 0, 1e-6)]))
    T("strip: flip_thickness changes the side", lambda: (lambda d2: (size(d2), close(d2), eq(abs(size_a[0] - O1), t, 1e-6))[0])(
        (lambda d2: (globals().__setitem__("size_a", size(d2)), d2)[1])(strip(t=t, r=r, w=w, flip_thickness=True))))
    activate(doc)
    T("strip: folded volume = t*w*(flats + neutral arc at r+t/2)", lambda: eq(vol(doc), folded_volume(O1, O2, t, r, w), 1e-6))
    T("strip: sm_params default", lambda: (lambda p: (p, eq(p["thickness"], t), eq(p["radius"], r), eq(p["k_factor"], 0.5))[0])(sm_params(doc)))
    T("strip: flat length K=0.5", lambda: eq(max(flat_info(doc)["size"]), flat_len(K=0.5, O1=O1, O2=O2), 1e-6))
    T("strip: flatten/unflatten state", lambda: (flatten(doc, True), is_flat(doc), flatten(doc, False), is_flat(doc)))
    v_fold = vol(doc)
    for Kf in (0.3, 0.44):
        T("strip: set K=%.2f -> flat length" % Kf, lambda: (set_sm_params(doc, k_factor=Kf)["k_factor"],
                                                           eq(max(flat_info(doc)["size"]), flat_len(K=Kf, O1=O1, O2=O2), 1e-6)))
        T("strip: folded volume independent of K", lambda: eq(vol(doc), v_fold, 1e-6))
    T("strip: flat volume = flat length * w * t (K=0.44)", lambda: eq(flat_info(doc)["volume"], flat_len(K=0.44, O1=O1, O2=O2) * w * t, 1e-5))
    T("strip: bend line sits (O1-r-t)+BA/2 from the end", lambda: (lambda fi: (fi["bend_lines"], eq(
        min(abs(abs(fi["bend_lines"][0][0][i] - fi["bbox"][0][i]) - ((O1 - r - t) + PI / 4 * (r + 0.44 * t))) for i in range(3)), 0, 1e-6))[1])(flat_info(doc)))
    T("strip: bend allowance 3.0 mm -> flat", lambda: (set_sm_params(doc, bend_allowance=3.0)["ba_type"],
                                                      eq(max(flat_info(doc)["size"]), flat_len(BA=3.0, O1=O1, O2=O2), 1e-6)))
    T("strip: bend deduction 2.0 mm -> flat", lambda: (set_sm_params(doc, bend_deduction=2.0)["ba_type"],
                                                      eq(max(flat_info(doc)["size"]), flat_len(BD=2.0, O1=O1, O2=O2), 1e-6)))
    T("strip: bend_allowance_of under BD", lambda: eq(bend_allowance_of(doc), 2 * (r + t) - 2.0, 1e-9))
    T("strip: back to K=0.5", lambda: set_sm_params(doc, k_factor=0.5)["ba_type"])

    def cl():
        c = cut_list_props(doc)
        eq(c["Bends"], 1); eq(c["Bounding Box Length"], flat_len(K=0.5, O1=O1, O2=O2), 0.006); eq(c["Bounding Box Width"], w, 0.006)
        eq(c["Bounding Box Area"], flat_len(K=0.5, O1=O1, O2=O2) * w, 0.6); eq(c["Sheet Metal Thickness"], t)
        eq(c["Cutting Length-Outer"], 2 * (flat_len(K=0.5, O1=O1, O2=O2) + w), 0.02); eq(c["Cut Outs"], 0)
        return {k: c[k] for k in ("Bounding Box Length", "Bounding Box Width", "Bounding Box Area", "Bounding Box Area-Blank", "Bends", "Cutting Length-Outer", "Cutting Length-Inner")}
    T("strip: cut-list properties", cl)

    def change_tr():
        p = set_sm_params(doc, thickness=2.0, radius=3.0)
        s2 = size(doc)
        o1, o2 = s2[0], s2[1]
        eq(vol(doc), folded_volume(o1, o2, 2.0, 3.0, w), 1e-6, "volume")
        eq(max(flat_info(doc)["size"]), o1 + o2 - 2 * 5.0 + PI / 2 * (3.0 + 0.5 * 2.0), 1e-6, "flat")
        return p, s2
    T("strip: change thickness 2.0 and radius 3.0", change_tr)
    T("strip: rebuild clean", lambda: eq(len(rebuild(doc)), 0))

    # unfold - cut across the bend - fold
    def cut_across():
        set_sm_params(doc, thickness=1.2, radius=1.0)
        a0 = flat_info(doc)["area"]
        b = bbox(doc)
        # the long leg lies along X; its outer/inner face is horizontal. fixed point on the long leg's top face
        fl = [f for f in faces(doc) if f["type"] == "plane" and abs(f["normal"][1]) > 0.99 and f["area"] > 3000]
        top = max(fl, key=lambda f: f["point"][1])
        ytop = top["point"][1]
        xbend = top["box"][1][0] if abs(top["box"][1][0] - b[1][0]) < 5 else top["box"][0][0]     # end of the flat next to the bend
        fixed = ((top["box"][0][0] + top["box"][1][0]) / 2, ytop, (b[0][2] + b[1][2]) / 2)
        unfold(doc, fixed)
        f2 = face_near(doc, fixed)
        sk = Sketch(doc, f2)
        zc = (b[0][2] + b[1][2]) / 2
        p, q = sk.to_sketch(xbend - 5, ytop, zc - 5), sk.to_sketch(xbend + 5, ytop, zc + 5)
        sk.rect(p[0], p[1], q[0], q[1])
        n = sk.close()
        try:
            sm_cut(doc, n, depth=1.2)
        except SwxError:
            sm_cut(doc, n, depth=1.2, reverse=True)
        fold(doc, fixed)
        eq(len(rebuild(doc)), 0)
        a1 = flat_info(doc)["area"]
        eq(a0 - a1, 100.0, 1e-6, "flat area removed")
        eq(cut_list_props(doc)["Cut Outs"], 1)
        return a0, a1, [f.Name for f in features(doc) if f.GetTypeName2() in ("UnFold", "Fold")]
    T("strip: unfold, 10x10 cut across the bend, fold", cut_across)
    T("strip: save", lambda: os.path.basename(save_as(doc, os.path.join(OUT, "sm_strip.SLDPRT"))))
    snapshot(doc, os.path.join(OUT, "sm_strip.png"))
    close(doc)

    # ------------------------------------------------------------------ 2. edge flange conventions
    t, r = 1.2, 1.0

    def ef_case(position, length_from, L=20.0):
        doc, zt, zb = plate(t=t, r=r)
        v0 = vol(doc)
        edge_flange(doc, [(100, 30, zt)], L, position=position, length_from=length_from)
        s = size(doc)
        bb = bbox(doc)
        height = bb[1][2] - zb                                # flange tip above the plate's far face
        x_over = bb[1][0] - 100.0
        exp_h = {"outer": L, "inner": L + t, "tangent": L + t + r}[length_from]
        exp_x = {"material_inside": 0.0, "material_outside": t, "bend_outside": t + r}[position]
        eq(height, exp_h, 1e-6, "height"); eq(x_over, exp_x, 1e-6, "x overhang")
        # volume: plate shortened/extended to the bend start, + bend + flange flat
        x_tan = 100.0 + exp_x - t - r                         # where the plate's flat ends
        v = 60 * t * (x_tan + PI / 2 * (r + t / 2) + (exp_h - t - r))
        eq(vol(doc), v, 1e-6, "volume")
        eq(max(flat_info(doc)["size"]), x_tan + PI / 2 * (r + 0.5 * t) + (exp_h - t - r), 1e-6, "flat")
        close(doc)
        return round(height, 6), round(x_over, 6)
    for pos in ("material_inside", "material_outside", "bend_outside"):
        for lf in ("outer", "inner", "tangent"):
            T("edge_flange %s / %s" % (pos, lf), lambda: ef_case(pos, lf))

    def ef_angle():
        doc, zt, zb = plate(t=t, r=r)
        edge_flange(doc, [(100, 30, zt)], 20.0, angle_deg=60.0, position="material_inside", length_from="outer")
        errs = rebuild(doc)
        fl = flat_info(doc)["size"]
        # tilted flange face normal makes 60 deg with the plate normal
        tilt = [f for f in faces(doc) if f["type"] == "plane" and f["area"] > 500 and 0.1 < abs(f["normal"][0]) < 0.99]
        ang = math.degrees(math.acos(abs(tilt[0]["normal"][2])))
        eq(ang, 60.0, 1e-6, "flange angle"); eq(len(errs), 0)
        d = cast(feature(doc, "Edge-Flange1").GetDefinition(), "IEdgeFlangeFeatureData")
        eq(d.OffsetDistance * 1e3, 20.0, 1e-9, "length stored")
        close(doc)
        return ang, fl
    T("edge_flange single edge at 60 deg", ef_angle)

    def ef_inset():
        doc, zt, zb = plate(t=t, r=r)
        v0 = vol(doc)
        edge_flange(doc, [(100, 30, zt)], 15.0, inset=(5, 5))
        dv = vol(doc) - v0
        fl = [f for f in faces(doc) if f["type"] == "plane" and near(f["normal"], (1, 0, 0), 1e-6) and f["area"] > 100]
        eq(fl[0]["area"], 50 * (15 - t - r), 1e-6, "flange flat 50 wide")
        eq(fl[0]["box"][0][1], 5, 1e-6); eq(fl[0]["box"][1][1], 55, 1e-6); eq(fl[0]["box"][1][2] - zb, 15, 1e-6, "height")
        # added: bend + flat; removed: the (t+r) strip under the flange plus two bend reliefs
        added = 50 * t * (PI / 2 * (r + t / 2) + (15 - t - r))
        if not (added - 60 * t * (t + r) - 1e-6 <= dv <= added - 50 * t * (t + r) + 1e-6):
            raise AssertionError("volume change %.4f outside [%.4f, %.4f]" % (dv, added - 60 * t * (t + r), added - 50 * t * (t + r)))
        eq(len(rebuild(doc)), 0)
        close(doc)
        return dv
    T("edge_flange inset (partial width)", ef_inset)

    def ef_multi():
        doc, zt, zb = plate(t=t, r=r)
        f = edge_flange(doc, [(100, 30, zt), (50, 60, zt), (50, 0, zt)], 15.0, gap=0.5, trim_side_bends=True)
        d = cast(f.GetDefinition(), "IEdgeFlangeFeatureData")
        eq(d.GapDistance * 1e3, 0.5, 1e-9); eq(d.GetEdgeCount(), 3)
        s = size(doc)
        eq(s[0], 100, 1e-6); eq(s[1], 60, 1e-6); eq(s[2], 15, 1e-6)
        eq(len(rebuild(doc)), 0); eq(len(bodies(doc)), 1)
        c = cut_list_props(doc); eq(c["Bends"], 3)
        # on a flat blank the flange ends stay square; the gap is the diagonal distance between their inner corners
        fx = [f_ for f_ in faces(doc) if f_["type"] == "plane" and near(f_["normal"], (1, 0, 0), 1e-6) and f_["box"][0][1] > 50 and 10 < f_["area"] < 20]
        dist = (100 - t - fx[0]["box"][0][0]) * math.sqrt(2)
        eq(dist, 0.5, 1e-6, "corner gap")
        save_as(doc, os.path.join(OUT, "sm_multi_flange.SLDPRT")); snapshot(doc, os.path.join(OUT, "sm_multi_flange.png"))
        close(doc)
        return s, dist, c["Bends"]
    T("edge_flange 3 edges, gap 0.5, trim side bends", ef_multi)

    # ------------------------------------------------------------------ 3. miter flange
    def mf():
        doc, zt, zb = plate(t=t, r=r)
        sk = Sketch(doc, "Right Plane")                       # plane normal to the first edge (y = 0 edge runs along X) at x = 0
        a, b = sk.to_sketch(0, 0, zt), sk.to_sketch(0, 0, zt + (15 - t))
        sk.line(a[0], a[1], b[0], b[1])
        n = sk.close()
        f = miter_flange(doc, n, [(50, 0, zt), (100, 30, zt), (50, 60, zt)], gap=0.5, trim_side_bends=True)
        s = size(doc)
        eq(s[0], 100, 1e-6); eq(s[1], 60, 1e-6); eq(s[2], 15, 1e-6)
        eq(len(rebuild(doc)), 0); eq(cut_list_props(doc)["Bends"], 3)
        fl = flat_info(doc)["size"]
        close(doc)
        return s, fl
    T("miter_flange around 3 edges of a blank", mf)

    # ------------------------------------------------------------------ 4. hems
    def hem_case(kind, position, g=1.0, L=10.0):
        doc, zt, zb = plate(t=t, r=r)
        v0 = vol(doc)
        hem(doc, [(100, 30, zt)], kind=kind, length=L, gap=g, position=position)
        bb = bbox(doc)
        ri = g / 2 if kind == "open" else 0.05                # inside radius of the hem bend (closed: 0.1 slit)
        ro = ri + t
        x_over = bb[1][0] - 100.0
        eq(x_over, 0.0 if position == "inside" else ro, 1e-6, "x overhang")
        eq(bb[1][2] - bb[0][2], 2 * ro, 1e-6, "stack height")
        dv = vol(doc) - v0
        exp = 60 * t * (PI * (ri + t / 2) + (L - ro)) - (60 * t * ro if position == "inside" else 0.0)
        eq(dv, exp, 1e-5, "volume change")
        eq(len(rebuild(doc)), 0)
        fl = max(flat_info(doc)["size"])
        close(doc)
        return round(x_over, 6), round(dv, 4), round(fl, 4)
    for kind in ("open", "closed"):
        for pos in ("inside", "outside"):
            T("hem %s / %s" % (kind, pos), lambda: hem_case(kind, pos))

    def hem_other(kind):
        doc, zt, zb = plate(t=t, r=r)
        v0 = vol(doc)
        hem(doc, [(100, 30, zt)], kind=kind, length=10, gap=1.0, angle_deg=225.0, radius=2.0)
        dv = vol(doc) - v0
        if dv <= 0:
            raise AssertionError("no material added")
        eq(len(rebuild(doc)), 0)
        s = size(doc)
        close(doc)
        return round(dv, 3), s
    for kind in ("teardrop", "rolled"):
        T("hem %s builds" % kind, lambda: hem_other(kind))

    def hem_part():
        doc, zt, zb = plate(t=t, r=r)
        v0 = vol(doc)
        g, L, ins = 1.0, 10.0, (5.0, 8.0)
        end_face = face_near(doc, (50, 30, zb), (0, 0, -1) if zb < zt - 0.5 else (0, 0, 1))
        hem_partial(doc, (100, 30, zt), ins, end_face, kind="open", length=L, gap=g)
        bb = bbox(doc)
        eq(bb[1][0], 100.0, 1e-6, "overall length kept")
        ro = g / 2 + t
        wd = 60 - ins[0] - ins[1]
        dv = vol(doc) - v0
        exp = wd * t * (PI * (g / 2 + t / 2) + (L - ro)) - (wd + 0.2) * t * ro
        eq(dv, exp, 1e-5, "volume change")
        hf = [f for f in faces(doc) if f["type"] == "plane" and abs(f["normal"][2]) > 0.99 and abs(f["area"] - wd * (L - ro)) < 1e-6]
        ys = sorted((hf[0]["box"][0][1], hf[0]["box"][1][1]))
        eq(ys[0], ins[0], 1e-6, "hem start") if abs(ys[0] - ins[0]) < 1 else eq(ys[0], ins[1], 1e-6, "hem start")
        eq(len(rebuild(doc)), 0)
        save_as(doc, os.path.join(OUT, "sm_hem_partial.SLDPRT")); snapshot(doc, os.path.join(OUT, "sm_hem_partial.png"))
        close(doc)
        return round(dv, 4), ys
    T("hem_partial (hem narrower than the edge)", hem_part)

    # ------------------------------------------------------------------ 5. sketched bend, jog
    def sb(position):
        doc, zt, zb = plate(t=t, r=r)
        up = (0, 0, 1)
        top = face_near(doc, (50, 30, zt), up)
        sketched_bend(doc, top, ((70, 0, zt), (70, 60, zt)), (30, 30, zt), 90.0, position=position)
        bb = bbox(doc)
        BA = PI / 2 * (r + 0.5 * t)
        # x where the fixed flat ends, by position
        x_tan = {"centerline": 70 - BA / 2, "material_inside": 70 - t - r, "material_outside": 70 - r, "bend_outside": 70.0}[position]
        leg = 100 - x_tan - BA                                 # flat length conserved
        eq(bb[1][0], x_tan + r + t, 1e-6, "x max")
        eq(bb[1][2] - zb, t + r + leg, 1e-6, "height")
        eq(max(flat_info(doc)["size"]), 100.0, 1e-6, "flat length conserved")
        eq(len(rebuild(doc)), 0)
        close(doc)
        return round(bb[1][0], 6), round(bb[1][2] - zb, 6)
    for pos in ("centerline", "material_inside", "material_outside", "bend_outside"):
        T("sketched_bend %s" % pos, lambda: sb(pos))

    def jg(angle, off):
        doc, zt, zb = plate(t=t, r=r)
        v0 = vol(doc)
        top = face_near(doc, (50, 30, zt), (0, 0, 1))
        jog(doc, top, ((60, 0, zt), (60, 60, zt)), (30, 30, zt), off, angle_deg=angle)
        eq(len(rebuild(doc)), 0)
        bb = bbox(doc)
        eq(bb[1][2] - bb[0][2], off + t, 1e-6, "overall height = offset + t")
        hi = [f for f in faces(doc) if f["type"] == "plane" and near(f["normal"], (0, 0, 1), 1e-6) and abs(f["point"][2] - (zt + off)) < 1e-6]
        if not hi:
            raise AssertionError("no shifted face at z = top + offset")
        eq(max(flat_info(doc)["size"]), 100.0, 1e-6, "flat length conserved")
        th = math.radians(angle); rho = r + t / 2
        s_ = (off - 2 * rho * (1 - math.cos(th))) / math.sin(th)
        eq(vol(doc), 60 * t * (100 - 2 * th * (r + 0.5 * t) - s_ + 2 * th * rho + s_), 1e-5, "volume")
        eq(cut_list_props(doc)["Bends"], 2)
        save_as(doc, os.path.join(OUT, "sm_jog_%d.SLDPRT" % angle)); snapshot(doc, os.path.join(OUT, "sm_jog_%d.png" % angle), view="top")
        close(doc)
        return size(doc) if False else (round(bb[1][0], 5), round(bb[1][2] - bb[0][2], 5))
    T("jog 90 deg, offset 10 (two sketched bends)", lambda: jg(90.0, 10.0))
    T("jog 45 deg, offset 6", lambda: jg(45.0, 6.0))

    # ------------------------------------------------------------------ 6. closed corner
    def cc(kind):
        doc, zt, zb = plate(t=t, r=r)
        edge_flange(doc, [(100, 30, zt)], 20.0)
        edge_flange(doc, [(50, 60, zt)], 20.0)
        v0 = vol(doc)
        zmid = zb + 10
        closed_corner(doc, [(100 - t - r, 60 - t / 2, zmid)], [(100 - t / 2, 60, zmid)], kind=kind, gap=0.2)
        v1 = vol(doc)
        d = cast([f for f in features(doc) if f.GetTypeName2() == "CornerFeat"][0].GetDefinition(), "IClosedCornerFeatureData")
        eq(d.GapDistance * 1e3, 0.2, 1e-9); eq(d.CornerType, {"butt": 1, "overlap": 2, "underlap": 3}[kind])
        eq(len(rebuild(doc)), 0)
        # end face of the extended flange (normal +x, about t x 17.8)
        fx = [f for f in faces(doc) if f["type"] == "plane" and near(f["normal"], (1, 0, 0), 1e-6) and 15 < f["area"] < 25 and f["box"][0][1] > 55]
        xs = sorted(round((f["box"][0][0] + f["box"][1][0]) / 2, 4) for f in fx)
        if kind == "butt":            # both flanges end on the corner diagonal, 0.2 apart
            eq((100 - t - xs[0]) * math.sqrt(2), 0.2, 1e-3, "butt gap")
        elif kind == "overlap":       # extended flange runs past the other one, flush with its outer face
            eq(xs[-1], 100.0, 1e-3, "overlap reaches the outer face")
            if v1 <= v0:
                raise AssertionError("overlap added nothing")
        else:                          # underlap: extended flange stops 0.2 short of the other's inner face
            eq(100 - t - xs[0], 0.2, 1e-3, "underlap gap")
        fl = flat_info(doc)["size"]
        if kind == "overlap":
            save_as(doc, os.path.join(OUT, "sm_closed_corner.SLDPRT")); snapshot(doc, os.path.join(OUT, "sm_closed_corner.png"))
        close(doc)
        return round(v1 - v0, 4), xs
    for kind in ("butt", "overlap", "underlap"):
        T("closed_corner %s, gap 0.2" % kind, lambda: cc(kind))

    # ------------------------------------------------------------------ 7. convert / insert bends / gauge table
    def conv():
        doc = new_part()
        sk = Sketch(doc, "Top Plane"); sk.rect(0, 0, 60, 40)
        extrude(doc, sk.close(), 30)
        b = bbox(doc); y0 = b[0][1]; z0, z1 = b[0][2], b[1][2]; zc = (z0 + z1) / 2
        convert_to_sheet_metal(doc, (30, y0, zc), [(30, y0, z0), (30, y0, z1), (0, y0, zc), (60, y0, zc)], thickness=1.5, radius=1.0, gap=2.0)
        p = sm_params(doc); eq(p["thickness"], 1.5); eq(p["radius"], 1.0)
        BD = 2 * 2.5 - PI / 2 * (1 + 0.75)
        fs = sorted(flat_info(doc)["size"])
        eq(fs[2], 60 + 2 * 30 - 2 * BD, 1e-6, "flat length"); eq(fs[1], 40 + 2 * 30 - 2 * BD, 1e-6, "flat width")
        eq(cut_list_props(doc)["Bends"], 4); eq(len(rebuild(doc)), 0)
        close(doc)
        return fs
    T("convert_to_sheet_metal (open box from a block)", conv)

    def ib():
        doc = new_part()
        tt = 2.0
        sk = Sketch(doc, "Front Plane")
        sk.polyline([(0, 0), (50, 0), (50, 30), (50 - tt, 30), (50 - tt, tt), (0, tt)])
        extrude(doc, sk.close(), 40)
        insert_bends(doc, (20, 0, 20), radius=1.0, k_factor=0.44)
        p = sm_params(doc); eq(p["thickness"], 2.0); eq(p["k_factor"], 0.44)
        fs = sorted(flat_info(doc)["size"])
        eq(fs[2], 50 + 30 - 2 * 3.0 + PI / 2 * (1 + 0.44 * 2), 1e-6, "flat length")
        eq(vol(doc), 2.0 * 40 * ((50 - 3) + (30 - 3) + PI / 2 * 2.0), 1e-6, "folded volume")
        close(doc)
        return fs
    T("insert_bends on a thin L extrusion", ib)

    def gt():
        tabs = gauge_tables()
        tab = [x for x in tabs if "aluminum - metric" in x.lower()]
        if not tab:
            return "skipped (sample gauge tables not installed)"
        tab = tab[0]
        doc = new_part()
        sk = Sketch(doc, "Front Plane"); sk.line(0, 0, 100, 0); sk.line(100, 0, 100, 50)
        base_flange_gauge(doc, sk.close(), tab, "Gauge 14", depth=40)
        p = sm_params(doc)
        c = cut_list_props(doc)
        eq(p["thickness"], 2.0, 1e-9)
        if "14" not in str(c["Sheet Metal Gauge"]):
            raise AssertionError("gauge not recorded: %r" % (c["Sheet Metal Gauge"],))
        close(doc)
        return len(tabs), p["thickness"], p["radius"], c["Sheet Metal Gauge"]
    T("base_flange_gauge (sample aluminium metric table)", gt)

    # ------------------------------------------------------------------ 8. normal cut, per-feature bend allowance
    def nc():
        doc, zt, zb = plate(t=t, r=r)
        top = face_near(doc, (50, 30, zt), (0, 0, 1))
        sk = Sketch(doc, top); a = sk.to_sketch(50, 30, zt); sk.circle(a[0], a[1], 5)
        n = sk.close()
        v0 = vol(doc)
        try:
            sm_cut(doc, n)
        except SwxError:
            sm_cut(doc, n, reverse=True)
        eq(v0 - vol(doc), PI * 25 * t, 1e-6); eq(cut_list_props(doc)["Cut Outs"], 1)
        eq(cut_list_props(doc)["Cutting Length-Inner"], 2 * PI * 5, 0.006)
        close(doc)
        return True
    T("sm_cut through hole + cut-list inner length", nc)

    def cba():
        doc, zt, zb = plate(t=t, r=r)
        edge_flange(doc, [(100, 30, zt)], 20.0, k_factor=0.3)
        eq(max(flat_info(doc)["size"]), (100 - t - r) + PI / 2 * (r + 0.3 * t) + (20 - t - r), 1e-6, "flat with feature K")
        eq(sm_params(doc)["k_factor"], 0.5)
        close(doc)
        return True
    T("edge_flange with its own K-factor 0.3", cba)

    def closed_side():
        out = []
        for kw in ({}, {"flip_thickness": True}, {"reverse": True}):
            doc, zt, zb = plate(t=2.0, r=1.0, **kw); out.append((round(zb, 6), round(zt, 6))); close(doc)
        assert out[0] == out[1], "flip_thickness moved a closed-profile blank: %r" % (out,)
        assert out[2] == (-out[0][1], -out[0][0]), "reverse did not mirror the blank: %r" % (out,)
        return out
    T("base_flange closed profile: reverse (not flip_thickness) picks the side", closed_side)

    def tab_hem():
        # tab (merge=True) on a wall + Material-Inside hem on it = partial-width BEND-OUTSIDE hem
        tt, rr, g, lip, w = 2.0, 2.5, 2.0, 9.0, 40.0
        doc, zt, zb = plate(L=100.0, W=60.0, t=tt, r=rr, k_factor=0.5)
        ro = g / 2 + tt
        v0 = vol(doc)
        sk = Sketch(doc, face_near(doc, (50, 30, zt), (0, 0, 1)))
        pts = [sk.to_sketch(x, y, zt) for x, y in ((50 - w / 2, 55), (50 + w / 2, 55), (50 + w / 2, 60 + ro), (50 - w / 2, 60 + ro))]
        sk.polyline(pts)
        base_flange(doc, sk.close(), tt, rr, merge=True)
        assert len(bodies(doc)) == 1, "tab made a second body"
        eq(vol(doc) - v0, w * ro * tt, 1e-6, "tab volume")
        hem(doc, [(50, 60 + ro, zt)], "open", length=lip + ro, gap=g, position="inside", k_factor=0.4)
        eq(vol(doc) - v0, w * tt * (lip + PI * (g / 2 + tt / 2)), 0.2, "hem volume")
        eq(size(doc)[1], 60 + ro, 1e-6, "height")
        ba = PI * (g / 2 + 0.4 * tt)
        eq(sorted(flat_info(doc)["size"])[1], 60 + ba + lip, 1e-6, "flat across the hem")
        lipf = [f for f in faces(doc) if f["type"] == "plane" and abs(f["normal"][2]) > 0.99 and f["box"][0][2] > zt + 0.5]
        eq(min(f["box"][0][0] for f in lipf), 50 - w / 2, 1e-6, "lip start"); eq(max(f["box"][1][0] for f in lipf), 50 + w / 2, 1e-6, "lip end")
        eq(max(f["box"][1][1] for f in lipf) - min(f["box"][0][1] for f in lipf), lip, 1e-6, "straight lip")
        close(doc)
        return True
    T("tab merge=True + inside hem = partial-width bend-outside hem", tab_hem)

    # ------------------------------------------------------------------ 12. edge flange at 45 / 135 degrees, per-flange radius and relief
    def flange_flat(angle, pos, lf, inset=(0, 0), t=2.0, r=3.0, Kf=0.4, A=100.0, Lf=30.0, **kw):
        doc, zt, zb = plate(L=A, W=60.0, t=t, r=r, k_factor=Kf)
        edge_flange(doc, [(A, 30.0, zt)], Lf, angle_deg=angle, position=pos, length_from=lf, inset=inset, **kw)
        flat = max(flat_info(doc)["size"]); err = rebuild(doc); v = vol(doc); close(doc)
        assert err == [], err
        return flat, v

    def hand(angle, pos, lf, t=2.0, r=3.0, Kf=0.4, A=100.0, Lf=30.0):
        th = math.radians(angle); T2 = math.tan(th / 2)
        start = {"material_inside": A - (r + t) * T2 - t / math.tan(th), "material_outside": A - r * T2, "bend_outside": A}[pos]
        leg = {"outer": Lf - (r + t) * T2, "inner": Lf - r * T2, "tangent": Lf}[lf]
        return start + th * (r + Kf * t) + leg

    def angles():
        out = {}
        for angle in (45.0, 135.0):
            for pos in ("material_inside", "material_outside", "bend_outside"):
                for lf in ("outer", "inner", "tangent"):
                    for inset in ((0, 0), (10, 10)):
                        if inset != (0, 0) and (lf == "inner" or pos == "material_outside"):
                            continue
                        got = flange_flat(angle, pos, lf, inset)[0]
                        out[(angle, pos, lf, inset)] = round(got - hand(angle, pos, lf), 6)
        bad_ = {k: v for k, v in out.items() if abs(v) > 1e-4}
        assert not bad_, bad_
        return len(out), max(abs(v) for v in out.values())
    T("edge flange at 45 / 135 degrees: flat length = parent flat + theta (r + K t) + leg for every position x length datum (full width and inset)", angles)

    def flange_opts():
        f0, v0 = flange_flat(90.0, "material_inside", "outer")
        f1, v1 = flange_flat(90.0, "material_inside", "outer", radius=1.0)
        eq(f0, 100 - 5 + PI / 2 * (3 + 0.8) + 30 - 5, 1e-6, "default radius 3")
        eq(f1, 100 - 3 + PI / 2 * (1 + 0.8) + 30 - 3, 1e-6, "per-flange radius 1")
        _, vd = flange_flat(90.0, "material_inside", "outer", inset=(10, 10))
        _, vr = flange_flat(90.0, "material_inside", "outer", inset=(10, 10), relief="rectangular", relief_width=4.0, relief_depth=6.0)
        _, vo = flange_flat(90.0, "material_inside", "outer", inset=(10, 10), relief="obround", relief_width=4.0, relief_depth=6.0)
        assert vr < vd - 50 and vo < vr - 5, (vd, vr, vo)       # custom reliefs remove more than the default tear; obround more than rectangular
        return f0, f1, round(vd - vr, 3), round(vr - vo, 3)
    T("edge flange: per-flange bend radius changes the flat by hand arithmetic; custom relief (rectangular / obround 4 x 6)", flange_opts)

    # ------------------------------------------------------------------ 13. convert: rip overlap types; forming tool
    def conv_overlap():
        out = {}
        for relief, ov in (("tear", "open_butt"), ("obround", "open_butt"), ("obround", "overlap"), ("obround", "underlap")):
            doc = new_part()
            sk = Sketch(doc, "Top Plane"); sk.rect(0, 0, 60, 40)
            extrude(doc, sk.close(), 30)
            b = bbox(doc); y0 = b[0][1]; z0, z1 = b[0][2], b[1][2]; zc = (z0 + z1) / 2
            convert_to_sheet_metal(doc, (30, y0, zc), [(30, y0, z0), (30, y0, z1), (0, y0, zc), (60, y0, zc)], thickness=1.5, radius=1.0, gap=2.0,
                                   relief=relief, overlap=ov)
            eq(cut_list_props(doc)["Bends"], 4)                 # right after the conversion (cut list is updated by the helper)
            out[(relief, ov)] = (round(vol(doc), 3), len(rebuild(doc))); close(doc)
        v = {k: x[0] for k, x in out.items()}
        assert v[("tear", "open_butt")] - v[("obround", "open_butt")] > 1, out          # the relief type reaches the feature
        assert abs(v[("obround", "overlap")] - v[("obround", "open_butt")]) < 1e-6, out  # this box has no rip between two flanges that could overlap
        assert v[("obround", "open_butt")] - v[("obround", "underlap")] > 100, out       # the overlap type reaches the feature
        return out
    T("convert_to_sheet_metal: relief and overlap arguments reach the feature; cut_list_props works right after it", conv_overlap)

    def ftool():
        tools = forming_tools()
        louver = [p for k, p in tools.items() if os.path.basename(k).lower() == "louver.sldftp"]
        if not louver:
            return "skipped (design library with the louver forming tool not installed)"
        out = {}
        for ang in (90.0, 270.0):
            doc, zt, zb = plate(L=120.0, W=80.0, t=1.0, r=1.0)
            v0 = vol(doc); c0 = mass_props(doc)["com_mm"]
            f = form_tool(doc, louver[0], None, (60.0, 40.0, zt), ang)
            assert f is not None and rebuild(doc) == []
            m = mass_props(doc); b = bbox(doc)
            out[ang] = (f.GetTypeName2(), round(m["volume_mm3"] - v0, 3), tuple(round(m["com_mm"][i] - c0[i], 4) for i in range(3)), round(b[1][2] - b[0][2], 3))
            close(doc)
        a, b_ = out[90.0], out[270.0]
        assert a[3] > 1.5 and b_[3] > 1.5, out                  # the louver stands out of the 1 mm sheet
        assert max(abs(a[2][i] - b_[2][i]) for i in range(3)) > 1e-3, out      # 90 vs 270: the centre of mass moves
        return out
    T("form_tool: design-library louver placed on a face at a point; rotation 90 vs 270 moves the centre of mass", ftool)
finally:
    cm.__exit__(None, None, None)

close_all()
bad = [n for n, ok in res if not ok]
print("\n%d/%d passed" % (len(res) - len(bad), len(res)))
if bad:
    print("FAILED:", bad)
sys.exit(1 if bad else 0)
