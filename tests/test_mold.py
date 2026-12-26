"""Tests of swx_mold (mold tools) against closed-form results.  python -u tests/test_mold.py [section ...]
Needs SOLIDWORKS; closes all open documents. Every check prints OK/FAIL with the numbers and the
run ends with a FAILED: [...] line. All geometry is built here (files go to test_out/mold).
Sections: draft undercut scale draftfeat split patch core bodies surf void import  (default: all)."""
import sys, math, traceback, os
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from swx import *
from swx_mold import *

OUT = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "test_out", "mold")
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
        r = fn(); print("OK  ", name, "->", repr(r)[:300], flush=True); res.append((name, True)); return r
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


def _elen(e):
    cp = e.GetCurveParams3()
    return cast(e.GetCurve(), "ICurve").GetLength3(cp.UMinValue, cp.UMaxValue)


def box(x0, x1, z0, z1, h, y0=0.0, doc=None, merge=True):
    """Block x0..x1, z0..z1 (model), y0..y0+h, sketched on Top Plane (sketch y = -model z)."""
    doc = doc or new_part()
    if y0:
        pl = offset_plane(doc, "Top Plane", abs(y0), flip=y0 < 0).Name
        if abs(plane_info(doc, pl)[0][1] - y0) > 1e-6:
            delete_feature(doc, pl)
            pl = offset_plane(doc, "Top Plane", abs(y0), flip=not (y0 < 0)).Name
    else:
        pl = "Top Plane"
    sk = Sketch(doc, pl)
    p = [sk.to_sketch(x, y0, z) for x, z in ((x0, z0), (x1, z0), (x1, z1), (x0, z1))]
    sk.polyline(p, closed=True)
    n = sk.close()
    extrude(doc, n, h, merge=merge)
    if bbox(doc)[1][1] < y0 + h - 1e-6 and merge:
        raise AssertionError("box went the wrong way")
    return doc


def pface(doc, axis, value):
    """Planar face with outward normal along +/-axis (0,1,2 ; sign in value's meaning: coordinate)."""
    for f in faces(doc):
        if f["type"] == "plane" and abs(abs(f["normal"][axis]) - 1) < 1e-9 and abs(f["point"][axis] - value) < 1e-6:
            return f
    raise AssertionError("no planar face at axis %d = %s" % (axis, value))


# =============================================================== draft analysis
def demo_part():
    """60 x 40 x 20 block (y 0..20): vertical d10 through hole, horizontal d6 through hole along Z,
    R4 fillet on the top -X edge, +X wall drafted 5 deg (neutral plane = bottom)."""
    doc = box(-30, 30, -20, 20, 20)
    sk = Sketch(doc, "Top Plane"); sk.circle(-15, 0, 5); n = sk.close()
    cut(doc, n, through_all=True, both=True)
    sk = Sketch(doc, "Front Plane"); sk.circle(12, 10, 3); n = sk.close()
    cut(doc, n, through_all=True, both=True)
    e = [e for e in edges(doc) if e["type"] == "line" and abs(e["p1"][0] + 30) < 1e-6 and abs(e["p2"][0] + 30) < 1e-6
         and abs(e["p1"][1] - 20) < 1e-6 and abs(e["p2"][1] - 20) < 1e-6]
    fillet(doc, [e[0]["obj"]], 4)
    r = draft_neutral_plane(doc, "Top Plane", [pface(doc, 0, 30)], 5.0)
    if r["dv"] > 0:                                   # want the wall leaning inwards (positive draft for +Y pull)
        delete_feature(doc, r["feature"].Name)
        r = draft_neutral_plane(doc, "Top Plane", [pface(doc, 0, 30)], 5.0, flip=True)
    return doc, r["dv"]


if want("draft"):
    with fast_api():
        st = {}

        def t_build():
            st["doc"], dv = demo_part()
            eq(dv, -0.5 * 20 * 20 * math.tan(math.radians(5)) * 40 + PI * 9 * 20 * math.tan(math.radians(5)) * 0, 60, "drafted wall wedge (hole crosses it)")
            return dv, len(faces(st["doc"]))
        T("demo part: block + holes + fillet + 5 deg drafted wall", t_build)
        doc = st.get("doc")

        def t_counts():
            c = draft_analysis(doc, "Top Plane", 3.0)
            assert (c["positive"], c["negative"], c["requires_draft"], c["straddle"], c["total"]) == (3, 1, 4, 1, 9), c
            assert c["steep"] == 1, c                              # the 0..90 deg fillet
            return c
        T("draft_analysis 3 deg, pull +Y: top+fillet+5deg wall positive, bottom negative, 4 vertical, side hole straddle", t_counts)

        def t_counts10():
            c = draft_analysis(doc, "Top Plane", 10.0)
            assert (c["positive"], c["negative"], c["requires_draft"], c["straddle"]) == (2, 1, 5, 1), c
            return c
        T("draft_analysis 10 deg: the 5 deg wall now requires draft", t_counts10)

        def t_rev():
            c = draft_analysis(doc, (0, -1, 0), 3.0)
            assert (c["positive"], c["negative"], c["requires_draft"], c["straddle"]) == (1, 3, 4, 1), c
            return c
        T("draft_analysis reversed pull swaps positive and negative", t_rev)

        def t_angles():
            cl = draft_classify(doc, "Top Plane", 3.0)
            w = [c for c in cl if abs(c["amin"] - 5) < 1e-6 and abs(c["amax"] - 5) < 1e-6]
            f = [c for c in cl if c["steep"]]
            assert len(w) == 1 and len(f) == 1 and f[0]["amin"] > -0.01 and f[0]["amax"] > 89.9, (len(w), f)
            return w[0]["amin"], f[0]["amin"], f[0]["amax"]
        T("draft_classify angles: drafted wall exactly 5 deg, fillet 0..90", t_angles)

        def t_sw_unsplit():
            pl = parting_line(doc, "Top Plane", outer_loop(pface(doc, 1, 0)))
            st["pl"] = pl["name"]
            out = []
            for a in (3.0, 10.0, 0.5):
                mine, sw = draft_analysis(doc, "Top Plane", a), draft_analysis_sw(doc, pl["name"], a)
                for k in DRAFT_CLASSES:
                    assert mine[k] == sw[k], (a, k, mine, sw)
                out.append((a, sw))
            return pl["status"], out
        T("own classification == SOLIDWORKS draft analysis (parting-line data) at 3, 10, 0.5 deg, unsplit", t_sw_unsplit)

        def t_split():
            delete_feature(doc, st["pl"])
            n = split_straddle(doc, "Top Plane")
            c = draft_analysis(doc, "Top Plane", 3.0)
            assert n == 1 and c["straddle"] == 0 and c["positive"] == 4 and c["negative"] == 2 and c["requires_draft"] == 4, (n, c)
            pl = parting_line(doc, "Top Plane", outer_loop(pface(doc, 1, 0)))
            sw = draft_analysis_sw(doc, pl["name"], 3.0)
            for k in DRAFT_CLASSES:
                assert c[k] == sw[k], (k, c, sw)
            return n, c, sw
        T("split_straddle: the straddle hole becomes 1 positive + 1 negative face; SOLIDWORKS agrees", t_split)

        def t_sliver():
            """bar along Z whose rounded side runs from -0.08 to 80 deg of draft, plus a real cross hole"""
            d2 = new_part(); R = 10.0
            a0, a1 = math.radians(-0.08), math.radians(80)
            p0, p1 = (R * math.cos(a0), R * math.sin(a0)), (R * math.cos(a1), R * math.sin(a1))
            sk = Sketch(d2, "Front Plane")
            sk.arc(0, 0, p0[0], p0[1], p1[0], p1[1], ccw=True)
            sk.line(p1[0], p1[1], -20, p1[1]); sk.line(-20, p1[1], -20, -8); sk.line(-20, -8, p0[0], -8); sk.line(p0[0], -8, p0[0], p0[1])
            extrude(d2, sk.close(), 30)
            s = [c for c in draft_classify(d2, "Top Plane", 1.0) if c["cls"] == "straddle"]
            assert len(s) == 1 and abs(s[0]["amin"] + 0.08) < 1e-3, [(c["amin"], c["amax"]) for c in s]
            assert split_straddle(d2, "Top Plane") == 0                                    # was: "added no faces"
            pe = parting_edges(d2, "Top Plane", 1.0)                                      # was: refused
            assert len(pe) >= 4, len(pe)
            sk = Sketch(d2, "Front Plane"); sk.circle(-12, 0, 3); cut(d2, sk.close(), through_all=True, both=True)
            n = split_straddle(d2, "Top Plane")
            left = [c for c in draft_classify(d2, "Top Plane", 1.0) if c["cls"] == "straddle"]
            assert n == 1 and len(left) == 1 and left[0]["amin"] > -0.1, (n, len(left))
            close(d2)
            return "sliver kept whole, hole split", len(pe)
        T("split_straddle / parting_edges: a face crossing the vertical by 0.08 deg is no obstacle", t_sliver)
        if doc:
            save_as(doc, os.path.join(OUT, "demo_draft.SLDPRT")); close(doc)

# =============================================================== undercut
if want("undercut"):
    with fast_api():
        def t_uc():
            doc, _ = demo_part()
            uc = undercut_check(doc, "Top Plane")
            occ = [c for c in uc if c["cls"] == "occluded"]
            assert len(occ) == 1, [(c["cls"], round(c["area"], 2)) for c in uc]
            rel(occ[0]["area"], 2 * PI * 3 * 40 - 0 * 1, 0.03, "occluded face = the d6 side hole wall (minus the vertical-hole... none)")
            n_side = len(undercut_faces(doc, "Front Plane"))
            close(doc)
            return len(uc), round(occ[0]["area"], 3), "undercuts for pull along Z:", n_side
        T("undercut_check: only the horizontal hole is occluded for a +Y pull", t_uc)

        def t_none():
            doc = box(-10, 10, -10, 10, 5)
            sk = Sketch(doc, "Top Plane"); sk.circle(0, 0, 3); n = sk.close(); cut(doc, n, through_all=True, both=True)
            uc = undercut_check(doc, "Top Plane")
            close(doc)
            assert all(c["cls"] == "none" for c in uc) and len(uc) == 7, [(c["cls"], c["dir"]) for c in uc]
            return [c["dir"] for c in uc]
        T("undercut_check: plate with a vertical hole has none (walls visible from both sides)", t_none)

        def t_full():
            # base plate, stem, cap wider than the stem: the base top has a strip under the cap
            doc = box(-20, 20, -10, 10, 5)
            box(-5, 5, -10, 10, 10, y0=5, doc=doc)
            box(-10, 10, -10, 10, 5, y0=15, doc=doc)
            uc = undercut_check(doc, "Top Plane")
            full = undercut_faces(doc, "Top Plane", full=True)
            part = [c for c in uc if 0 < c["hidden"] < 1]
            close(doc)
            assert len(full) == 4, [(c["cls"], c["dir"], c["hidden"], round(c["area"], 1)) for c in uc]   # 2 stem walls + 2 cap undersides
            eq(sum(c["area"] for c in full), 2 * 200 + 2 * 100, 1e-6, "fully hidden area")
            assert len(part) == 2 and all(c["cls"] == "occluded" for c in part), [(c["cls"], c["hidden"]) for c in uc]
            return len(full), [round(c["hidden"], 2) for c in part]
        T("undercut_check 'hidden': 4 faces fully occluded, the 2 base-top faces only partly (strip under the cap)", t_full)

# =============================================================== scale
if want("scale"):
    with fast_api():
        def t_centroid():
            doc = box(0, 10, 0, 20, 30)
            v0 = vol(doc)
            scale_part(doc, 1.03, "centroid")
            lo, hi = bbox(doc)
            rel(vol(doc), v0 * 1.03 ** 3, 1e-9)
            eq((lo[0] + hi[0]) / 2, 5, 1e-6); eq(hi[1] - lo[1], 30.9, 1e-6); eq((lo[1] + hi[1]) / 2, 15, 1e-6)
            close(doc)
            return lo, hi
        T("scale 1.03 about centroid: volume x 1.03^3, centre stays", t_centroid)

        def t_origin():
            doc = box(0, 10, 0, 20, 30)
            scale_part(doc, 0.5, "origin")
            lo, hi = bbox(doc)
            close(doc)
            for a, b in zip(lo + hi, (0, 0, 0, 5, 15, 10)):
                eq(a, b, 1e-6)
            return lo, hi
        T("scale 0.5 about origin: box 0..(5, 15, 10)", t_origin)

        def t_nonuniform():
            doc = box(-5, 5, -10, 10, 30)
            v0 = vol(doc)
            scale_part(doc, (1.1, 1.2, 1.3), "origin")
            lo, hi = bbox(doc)
            close(doc)
            eq(hi[0] - lo[0], 11, 1e-6); eq(hi[1] - lo[1], 36, 1e-6); eq(hi[2] - lo[2], 26, 1e-6)
            return lo, hi
        T("non-uniform scale (1.1, 1.2, 1.3): extents 11 x 36 x 26", t_nonuniform)

        def t_csys():
            doc = box(0, 10, 0, 20, 30)
            v = [x for x in casts(bodies(doc)[0].GetVertices(), "IVertex") if max(abs(a - b) for a, b in zip(x.GetPoint(), (0.010, 0.030, 0.020))) < 1e-9][0]
            select_obj(doc, v, mark=1)
            cs = doc.FeatureManager.InsertCoordinateSystem(False, False, False)
            name = cast(cs, "IFeature").Name
            scale_part(doc, 2.0, name)
            lo, hi = bbox(doc)
            close(doc)
            for a, b in zip(lo + hi, (-10, -30, -20, 10, 30, 20)):
                eq(a, b, 1e-6)
            return name, lo, hi
        T("scale 2 about a coordinate system at the corner (10, 30, 20): that corner stays", t_csys)

        def t_multibody():
            doc = box(0, 10, 0, 10, 10)
            box(20, 30, 0, 10, 10, doc=doc, merge=False)
            assert len(bodies(doc)) == 2
            b = [x for x in bodies(doc) if body_props(x)["com_mm"][0] > 15]
            scale_part(doc, 2.0, "centroid", bodies_=b)
            vs = sorted(body_props(x)["volume_mm3"] for x in bodies(doc))
            close(doc)
            eq(vs[0], 1000, 1e-6); eq(vs[1], 8000, 1e-6)
            return vs
        T("scale one body of a two-body part", t_multibody)

# =============================================================== draft features
if want("draftfeat"):
    with fast_api():
        def t_neutral():
            out = []
            k = math.tan(math.radians(5))
            for flip in (False, True):
                doc = box(-20, 20, -20, 20, 20)
                side = [f for f in faces(doc) if f["type"] == "plane" and abs(f["normal"][1]) < 1e-9]
                r = draft_neutral_plane(doc, "Top Plane", side, 5.0, flip=flip)
                s = 40 - 2 * 20 * k if r["dv"] < 0 else 40 + 2 * 20 * k
                rel(vol(doc), 20 / 3.0 * (1600 + s * s + 40 * s), 1e-9, "frustum")
                c = draft_analysis(doc, "Top Plane", 3.0)
                out.append((flip, round(r["dv"], 3), c["positive"], c["negative"]))
                close(doc)
            assert out[0][1] * out[1][1] < 0, out
            return out
        T("neutral-plane draft 5 deg on 4 walls: frustum volume, flip changes the sign", t_neutral)

        def t_parting():
            k = math.tan(math.radians(2))
            out = []
            for z in (10.0, -10.0):                    # rim on the +Z side works directly, the -Z side needs Other Face
                for flip in (False, True):
                    doc = box(-20, 20, -10, 10, 30)
                    sk = Sketch(doc, "Front Plane"); sk.rect(-5, 10, 5, 18); n = sk.close()
                    cut(doc, n, through_all=True, both=True)
                    v0 = vol(doc)
                    es = [e for e in edges(doc) if abs(e["p1"][2] - z) < 1e-6 and abs(e["p2"][2] - z) < 1e-6
                          and 9 < e["p1"][1] < 19 and abs(e["p1"][0]) < 6]
                    assert len(es) == 4
                    r = draft_parting_line(doc, "Front Plane", es, 2.0, flip=flip)
                    lin, quad = 36 * k * 200, 4 * k * k * 8000 / 3.0
                    want_dv = -(lin + quad) if r["dv"] < 0 else (lin - quad)
                    eq(r["dv"], want_dv, 1e-6, "hole frustum")
                    out.append((z, flip, round(r["dv"], 4), r["other_face"]))
                    close(doc)
            assert out[0][2] * out[1][2] < 0 and out[2][2] * out[3][2] < 0, out
            return out
        T("parting-line draft 2 deg on a 10 x 8 window from either rim: exact volume, flip adds/removes", t_parting)

        def t_closed_form():
            k = math.tan(math.radians(2))
            eq(draft_wall_dv(36, 20, 2, True, "sharp"), 36 * k * 200 + 4 * k * k * 8000 / 3.0, 1e-9)
            r1, r0 = 5 + 12 * k, 5.0                                              # cone frustum about a round rim: exact
            eq(draft_wall_dv(2 * PI * 5, 12, 2), PI * 12 / 3 * (r1 * r1 + r1 * r0 + r0 * r0) - PI * 25 * 12, 1e-9)
            eq(draft_wall_dv(2 * PI * 5, 12, 2, area_grows=False), PI * 25 * 12 - PI * 12 / 3 * ((5 - 12 * k) ** 2 + (5 - 12 * k) * 5 + 25), 1e-9)
            return round(draft_wall_dv(60 + 8 * PI, 3, 2), 4)
        T("draft_wall_dv closed form: rectangle and round rim", t_closed_form)

        def tilted_wall(shape):
            """3 mm wall tilted by 8 deg about X, 60 wide, 20 high, with a slot along Z"""
            t = math.tan(math.radians(8))
            doc = new_part()
            sk = Sketch(doc, "Right Plane")
            sk.polyline([sk.to_sketch(*p) for p in ((0, 0, 3), (0, 20, 3 - 20 * t), (0, 20, -20 * t), (0, 0, 0))], closed=True)
            extrude(doc, sk.close(), 60, midplane=True)
            sk = Sketch(doc, "Front Plane")
            if shape == "rect":
                sk.rect(-15, 5, 15, 13)
            else:
                sk.line(-11, 5, 11, 5); sk.arc(11, 9, 11, 5, 11, 13, ccw=True); sk.line(11, 13, -11, 13); sk.arc(-11, 9, -11, 13, -11, 5, ccw=True)
            cut(doc, sk.close(), through_all=True, both=True)
            return doc

        def t_tilted():
            # regression: SOLIDWORKS drafts the big wall by default here (volume off by 140 cm^3)
            out = []
            for shape, per, corners in (("rect", 76.0, "sharp"), ("slot", 44 + 8 * PI, "round")):
                for front in (True, False):
                    doc = tilted_wall(shape)
                    w = [f for f in faces(doc) if f["type"] == "plane" and abs(f["normal"][2]) > 0.9 and (f["normal"][2] > 0) == front][0]
                    t0 = time.time()
                    with sw_watchdog(150):
                        r = draft_parting_line(doc, "Front Plane", inner_loops(w), 2.0)
                    want_dv = draft_wall_dv(per, 3.0, 2.0, r["dv"] < 0, corners)
                    rel(abs(r["dv"]), want_dv, 1e-4 if shape == "rect" else 3e-3, shape)      # the closed form is for a rim normal to the pull; 8 deg tilt
                    out.append((shape, front, round(r["dv"], 4), round(want_dv, 4), "%.0f s" % (time.time() - t0)))
                    close(doc)
            return out
        T("parting-line draft of a slot in a wall tilted by 8 deg, both rims (wrong face before)", t_tilted)

        def t_filleted_rim():
            doc = tilted_wall("rect")
            w = [f for f in faces(doc) if f["type"] == "plane" and f["normal"][2] > 0.9][0]
            fillet(doc, inner_loops(w), 0.5)
            w = [f for f in faces(doc) if f["type"] == "plane" and f["normal"][2] > 0.9][0]
            try:
                draft_parting_line(doc, "Front Plane", inner_loops(w), 2.0)
            except SwxError as e:
                assert "draft_wall_dv" in str(e), e
                close(doc); return str(e)[:90]
            raise AssertionError("rim with an edge fillet should be refused at once")
        T("parting-line draft: rim with an edge fillet refused at once, closed form named", t_filleted_rim)

        def t_watchdog():
            import subprocess
            p = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
            try:
                with sw_watchdog(1.0, pid=p.pid):
                    p.wait(20)
            except SwxError as e:
                assert p.poll() is not None
                return str(e)[:60]
            finally:
                if p.poll() is None: p.kill()
            raise AssertionError("watchdog did not fire")
        T("sw_watchdog ends the given process and raises (tried on a dummy process)", t_watchdog)

# =============================================================== parting line, shut-off, parting surface, tooling split
if want("split"):
    with fast_api():
        st = {}

        def plate():
            doc = box(-30, 30, -20, 20, 10)
            sk = Sketch(doc, "Top Plane"); sk.circle(-12, 0, 6); sk.rect(5, -6, 20, 6); n = sk.close()
            cut(doc, n, through_all=True, both=True)
            return doc
        VH = PI * 36 + 15 * 12

        def t_pl():
            doc = st["doc"] = plate()
            eq(vol(doc), 24000 - 10 * VH, 1e-6)
            pe = parting_edges(doc, "Top Plane", vertical="positive")      # bottom rims: 4 outer + 1 circle + 4 window
            assert len(pe) == 9, len(pe)
            pl = parting_line(doc, "Top Plane", outer_loop(pface(doc, 1, 0)))
            st["pl"] = pl
            assert pl["edges"] == 4 and pl["status"] in (3, 4), pl
            return len(pe), pl["status"], pl["sheets"]
        T("parting_edges / parting_line on the bottom outer loop of a plate with two openings", t_pl)
        doc = st.get("doc")

        def t_noedges():
            try:
                shut_off(doc, None)
            except SwxError as e:
                return str(e)[:60]
            raise AssertionError("shut_off without edges should raise")
        T("shut_off without edges raises (no auto-detection in the API)", t_noedges)

        def t_so():
            so = shut_off(doc, inner_loops(pface(doc, 1, 0)))
            st["so"] = so
            assert so["loops"] == 2 and so["status"] == 2, so
            eq(so["area_mm2"], VH, 1e-6, "shut-off area = circle + window")
            fo = mold_folders(doc)
            assert len(fo["cavity"]) == 1 and len(fo["core"]) == 1, {k: len(v) for k, v in fo.items()}
            return so["loops"], so["edges"], so["area_mm2"], so["sheets"]
        T("shut_off: 2 loops, complete, area = pi 6^2 + 15 x 12", t_so)

        def t_ps():
            ps = parting_surface(doc, 30.0)
            st["ps"] = ps
            sharp, rnd = 120 * 100 - 2400, 2 * 30 * 100 + PI * 900
            a = ps["area_mm2"]
            assert abs(a - sharp) < 0.5 or abs(a - rnd) < 0.5, (a, sharp, rnd)      # the corner fans are splines: 3e-5 off
            return a, "sharp corners" if abs(a - sharp) < 0.5 else "round corner fans", rnd
        T("parting_surface perpendicular to pull, 30 mm", t_ps)

        def t_loops():
            d2 = box(-30, 30, -20, 20, 10)
            sk = Sketch(d2, "Top Plane"); sk.circle(-12, 0, 6); sk.rect(5, -6, 20, 6); cut(d2, sk.close(), through_all=True, both=True)
            r = loop_area(inner_loops(pface(d2, 1, 0)))
            rel(r["area_mm2"], VH, 1e-7, "circle + window by edge integration"); assert len(r["loops"]) == 2, r
            per = sorted(q["perimeter"] for q in r["loops"]); rel(per[0], 12 * PI, 1e-6); rel(per[1], 54, 1e-9)
            close(d2)
            # a round opening that narrows from r 6 (y = 0) to r 4 (y = 4) and widens to r 5 (y = 10); a d8 pocket 3 deep from the top
            d2 = box(-30, 30, -20, 20, 10)
            sk = Sketch(d2, "Front Plane"); sk.centerline(0, -1, 0, 11)
            sk.polyline([(0, 0), (6, 0), (4, 4), (5, 10), (0, 10)], closed=True); revolve(d2, sk.close(), is_cut=True)
            pl = offset_plane(d2, "Top Plane", 10).Name
            v = vol(d2); sk = Sketch(d2, pl); sk.circle(20, 0, 4); cut(d2, sk.close(), 3); rel(v - vol(d2), PI * 48, 1e-6)
            o = narrowest_openings(bodies(d2), "y", 0.0, 10.0, n=10)
            thr = [q for q in o if q["through"]]
            assert len(thr) == 1 and len(o) == 2, o
            rel(thr[0]["area_mm2"], PI * 16, 1e-5, "narrowest section"); eq(thr[0]["level"], 4, 0.02)
            assert 50 < [q for q in o if not q["through"]][0]["area_mm2"] < 50.5
            close(d2)
            return round(r["area_mm2"], 6), r["error"], thr[0]
        T("loop_area (1e-7) and narrowest_openings: waist of a double cone at y 4, pocket told apart", t_loops)

        def t_ts():
            sk = Sketch(doc, "Top Plane"); sk.rect(-50, -40, 50, 40); n = sk.close()
            ts = tooling_split(doc, n, 25.0, 15.0)
            up, dn = body_props(ts["dir1"]), body_props(ts["dir2"])
            eq(ts["block_volume"], 100 * 80 * 40, 1e-3, "blocks + part = full block")
            eq(dn["volume_mm3"], 100 * 80 * 15, 1e-3, "lower block is a plain slab (shut-off at the bottom rims)")
            eq(up["volume_mm3"], 100 * 80 * 25 - 24000 + 10 * VH, 1e-3, "upper block holds the impression and both plugs")
            eq(up["box"][1][1], 25, 1e-6); eq(dn["box"][0][1], -15, 1e-6)
            assert rebuild(doc) == []
            return ts["name"], up["name"], up["volume_mm3"], dn["name"], dn["volume_mm3"]
        T("tooling_split 100 x 80, 25 up / 15 down: volumes add up", t_ts)

        def t_mass():
            b = [x for x in bodies(doc) if body_props(x)["box"][0][1] < -1][0]
            p = body_props(b, 0.27818 * LB_IN3)
            rel(p["mass_g"], 120000 * 7.7 / 1e3, 1e-5, "mass with 0.27818 lb/in^3")
            return p["mass_g"], p["mass_g"] / LB
        T("body_props mass with a density given in lb/in^3", t_mass)
        if doc:
            save_as(doc, os.path.join(OUT, "demo_split.SLDPRT")); close(doc)

        def t_fail():
            doc = box(-5, 5, -5, 5, 5)
            try:
                parting_surface(doc, 10.0)
            except SwxError as e:
                close(doc)
                return str(e)[:70]
            close(doc)
            raise AssertionError("parting surface without a parting line should raise")
        T("parting_surface without a parting line raises", t_fail)

# =============================================================== stepped opening: no-fill loop + planar patches
if want("patch"):
    with fast_api():
        sp = {}

        def stepped():
            """Stepped plate (underside y=0 for x<=-5, ramp to y=10 at x=5, 4 thick, z -20..20) with a
            12 x 11 window (x -12..-1) across the lower step line."""
            doc = new_part()
            sk = Sketch(doc, "Front Plane")
            pts = [(-30, 0), (-5, 0), (5, 10), (30, 10), (30, 14), (5, 14), (-5, 4), (-30, 4)]
            sk.polyline([sk.to_sketch(x, y, 0) for x, y in pts], closed=True)
            extrude(doc, sk.close(), 40, midplane=True)
            sk = Sketch(doc, "Top Plane")
            a, b = sk.to_sketch(-12, 0, -6), sk.to_sketch(-1, 0, 6)
            sk.rect(a[0], a[1], b[0], b[1])
            cut(doc, sk.close(), through_all=True, both=True)
            return doc

        def rim_and_outline(doc):
            pe = parting_edges(doc, "Top Plane", vertical="positive")
            inside = lambda p: abs(p[0] * 1e3) < 13 and abs(p[2] * 1e3) < 7
            rim = [e for e in pe if inside(e.GetCurveParams3().StartPoint) and inside(e.GetCurveParams3().EndPoint)]
            return rim, [e for e in pe if e not in rim]

        def t_warn():
            doc = sp["doc"] = stepped()
            eq(bbox(doc)[0][2], -20, 1e-6); eq(bbox(doc)[1][1], 14, 1e-6)
            rim, outline = rim_and_outline(doc)
            assert len(rim) == 6 and len(outline) == 8, (len(rim), len(outline))
            parting_line(doc, "Top Plane", outline)
            so = shut_off(doc, rim)
            assert so["nonplanar"] == [0] and so["unfilled"] == [], so
            delete_feature(doc, so["name"])
            return so["area_mm2"], "flagged non-planar"
        T("shut_off flags the window across the step as a non-planar loop (free-form patch)", t_warn)
        doc = sp.get("doc")

        def t_patch():
            rim, _ = rim_and_outline(doc)
            so = shut_off(doc, rim, no_fill=rim[:1])
            assert so["unfilled"] == [0] and so["loops"] == 1, so
            rim, _ = rim_and_outline(doc)
            pp = sp["pp"] = planar_patches(doc, rim, copies=2)
            a = sorted(pp["areas"])
            eq(a[0], 4 * 12 * math.sqrt(2), 1e-6, "inclined piece"); eq(a[1], 7 * 12, 1e-6, "flat piece")
            assert all(len(p) == 2 for p in pp["pieces"])
            return so["area_mm2"], pp["areas"]
        T("shut_off(no_fill=) + planar_patches: flat 84 + inclined 67.88 mm^2", t_patch)

        def t_split():
            parting_surface(doc, 20.0)
            sk = Sketch(doc, "Top Plane"); sk.rect(-40, -30, 40, 30); n = sk.close()
            pp = sp["pp"]
            ts = tooling_split(doc, n, 24.0, 10.0, core_extra=[p[0] for p in pp["pieces"]], cavity_extra=[p[1] for p in pp["pieces"]])
            dn = body_props(ts["dir2"])
            eq(ts["block_volume"], 80 * 60 * 34, 0.5, "blocks + part = full block")
            eq(dn["volume_mm3"], 60 * (35 * 10 + 10 * 15 + 35 * 20), 0.5, "lower block follows the step under the window")
            return dn["volume_mm3"]
        T("tooling_split(core_extra=, cavity_extra=) with the hand-made patches: lower block 72000 mm^3", t_split)
        if doc:
            close(doc)

        def t_round():
            doc = sp["cyl"] = new_part()
            sk = Sketch(doc, "Top Plane"); sk.circle(0, 0, 30); extrude(doc, sk.close(), 20)
            if bbox(doc)[0][1] < -1:
                raise AssertionError("cylinder went down")
            e = [e for e in edges(doc) if e["type"] == "circle" and abs(e["center"][1]) < 1e-6]
            parting_line(doc, "Top Plane", [e[0]])
            ps = sp["ps"] = parting_surface(doc, 10.0)
            lo, hi = body_props(ps["body"])["box"]
            rel(ps["area_mm2"], PI * (1600 - 900), 1e-3, "ring d60 -> d80, not d60 -> d40")
            assert hi[0] > 39.9 and lo[0] < -39.9, (lo, hi)
            return ps["area_mm2"], ps["reverse_offset"]
        T("parting_surface from one circular edge runs outward (auto reverse_offset)", t_round)
        doc = sp.get("cyl")

        def t_taper():
            out = []
            for alt in (False, True):
                psb = [b for b in sheet_bodies(doc) if b.Name.startswith("Parting Surface")][0]
                e = max(casts(psb.GetEdges(), "IEdge"), key=lambda x: _elen(x))
                rb = ruled_surface(doc, [e], 12 / math.cos(math.radians(8)), kind="tapered", direction=pface(doc, 1, 0),
                                   angle_deg=8.0, alternate_face=alt, trim_and_knit=False)
                lo, hi = body_props(rb)["box"]
                eq(lo[1], -12, 1e-3, "tapered 8 deg, slant 12/cos 8 -> 12 mm down (3 deg would give 12.10)")
                out.append(round(max(hi[0], -lo[0]), 2))
            r_out, r_in = 40 + 12 * math.tan(math.radians(8)), 40.0
            assert abs(max(out) - r_out) < 0.02 and abs(min(out) - r_in) < 0.02, out
            close(doc)
            return out
        T("ruled_surface tapered: angle really 8 deg, direction = normal of the reference face, alternate face flips the lean", t_taper)

# =============================================================== core (emulated)
if want("core"):
    with fast_api():
        def t_core():
            k = math.tan(math.radians(2))
            out = []
            for outward, sign in ((True, 1), (False, -1)):
                for rev, lim in ((False, 15.0), (True, 15.0)):
                    doc = box(-25, 25, -15, 15, 40)
                    sk = Sketch(doc, "Front Plane"); sk.rect(-5, 16, 5, 24); n = sk.close()
                    r = side_core(doc, n, bodies(doc)[0], draft_deg=2.0, draft_outward=outward, reverse=rev)
                    want_v = 80 * lim + sign * 36 * k * lim ** 2 / 2 + 4 * k * k * lim ** 3 / 3
                    eq(r["core_volume"], want_v, 1e-5, "drafted prism inside the block")
                    eq(r["core_volume"] + r["rest_volume"], 50 * 30 * 40, 1e-4)
                    bx = body_props(r["core"])["box"]
                    assert (bx[0][2] < -14.9) == rev and len(bodies(doc)) == 2, (bx, len(bodies(doc)))
                    out.append((outward, rev, round(r["core_volume"], 4)))
                    close(doc)
            return out
        T("side_core through all, 2 deg draft outward / inward, both extraction directions: exact volumes", t_core)

        def t_blind():
            doc = box(-25, 25, -15, 15, 40)
            sk = Sketch(doc, "Front Plane"); sk.circle(0, 20, 4); n = sk.close()
            r = side_core(doc, n, bodies(doc)[0], depth_along=10.0, depth_away=5.0)
            close(doc)
            eq(r["core_volume"], PI * 16 * 15, 1e-5)
            return r["core_volume"]
        T("side_core blind 10 mm along + 5 mm away, no draft", t_blind)

# =============================================================== bodies, combine, delete/keep
if want("bodies"):
    with fast_api():
        def two():
            doc = box(0, 20, 0, 10, 10)
            box(10, 30, 0, 10, 10, doc=doc, merge=False)
            assert len(bodies(doc)) == 2
            return doc

        def t_combine():
            out = []
            for op, want_v, nb in (("add", 3000, 1), ("common", 1000, 1), ("subtract", 1000, 1)):
                doc = two()
                a = [b for b in bodies(doc) if body_props(b)["box"][0][0] < 1][0]
                b = [x for x in bodies(doc) if x.Name != a.Name][0]
                combine(doc, op, a, [b])
                assert len(bodies(doc)) == nb, len(bodies(doc))
                eq(vol(doc), want_v, 1e-6, op)
                if op == "subtract":
                    eq(bbox(doc)[1][0], 10, 1e-6)
                out.append((op, vol(doc)))
                close(doc)
            return out
        T("combine add / common / subtract on two overlapping blocks", t_combine)

        def t_delete():
            doc = two()
            a = [b for b in bodies(doc) if body_props(b)["box"][0][0] < 1][0]
            delete_bodies(doc, [a])
            lo, hi = bbox(doc)
            assert len(bodies(doc)) == 1 and abs(lo[0] - 10) < 1e-6
            close(doc)
            doc = two()
            a = [b for b in bodies(doc) if body_props(b)["box"][0][0] < 1][0]
            keep_bodies(doc, [a.Name])
            lo2, hi2 = bbox(doc)
            assert len(bodies(doc)) == 1 and abs(hi2[0] - 20) < 1e-6
            close(doc)
            return lo[0], hi2[0]
        T("delete_bodies / keep_bodies", t_delete)

        def t_props():
            doc = two()
            t = body_table(doc, 2.7)
            close(doc)
            assert len(t) == 2
            eq(t[0]["mass_g"], 2000 * 2.7 / 1e3, 1e-9); eq(t[0]["area_mm2"], 2 * (200 + 200 + 100), 1e-6)
            eq(LB_IN3 * 0.0368498, 1.02, 2e-6); eq(LB_IN3 * 0.281793, 7.8, 2e-5)
            return t[0]["mass_g"], t[0]["box"], LB_IN3
        T("body_table / body_props / LB_IN3", t_props)

# =============================================================== surfaces
if want("surf"):
    with fast_api():
        def t_planar():
            doc = box(-10, 10, -10, 10, 5)
            sk = Sketch(doc, "Top Plane"); sk.circle(0, 0, 3); n = sk.close(); cut(doc, n, through_all=True, both=True)
            top = pface(doc, 1, 5)
            b = planar_surface(doc, inner_loops(top))
            a = body_props(b)["area_mm2"]
            eq(a, PI * 9, 1e-6)
            eq(faces_area([top]), 400 - PI * 9, 1e-6)
            close(doc)
            return a
        T("planar_surface on a hole rim, faces_area", t_planar)

        def t_knit():
            doc = new_part()
            sk = Sketch(doc, "Top Plane"); sk.rect(0, 0, 10, 10); n1 = sk.close()
            sk = Sketch(doc, "Top Plane"); sk.rect(10, 0, 20, 10); n2 = sk.close()
            b1 = planar_surface(doc, n1); b2 = planar_surface(doc, n2)
            assert len(sheet_bodies(doc)) == 2
            k = knit(doc, [b1.Name, b2.Name])
            sb = sheet_bodies(doc)
            a = sum(body_props(b)["area_mm2"] for b in sb)
            close(doc)
            assert len(sb) == 1, len(sb)
            eq(a, 200, 1e-6)
            return len(sb), a
        T("knit two planar surfaces sharing an edge -> one surface body of 200 mm^2", t_knit)

        def t_knit_solid():
            # regression: InsertSewRefSurface dropped 'try to form solid' (closed knit stayed a surface body)
            doc = box(-5, 5, -5, 5, 10)
            for i in range(6):
                planar_surface(doc, outer_loop(faces(doc)[i]["obj"]))
            delete_bodies(doc, bodies(doc))
            assert len(sheet_bodies(doc)) == 6 and not bodies(doc)
            k = knit(doc, sheet_bodies(doc), try_solid=True)
            n, v = len(bodies(doc)), (vol(doc) if bodies(doc) else 0.0)
            close(doc)
            assert n == 1 and k["solids"] == 1, (n, k["solids"])
            return eq(v, 1000.0, 1e-6)
        T("knit try_solid=True: six planar sheets of a box -> one solid of 1000 mm^3", t_knit_solid)

        def t_ruled():
            doc = box(-10, 10, -10, 10, 5)
            e = [e for e in edges(doc) if e["type"] == "line" and abs(e["p1"][1] - 5) < 1e-6 and abs(e["p2"][1] - 5) < 1e-6]
            b = ruled_surface(doc, [e[0]], 7.0, kind="perpendicular", direction="Top Plane")
            a = body_props(b)["area_mm2"]
            close(doc)
            eq(a, 20 * 7, 1e-6)
            return a
        T("ruled_surface perpendicular to the Top Plane normal from one 20 mm edge, 7 mm", t_ruled)

        def t_cut():
            doc = box(-10, 10, -10, 10, 5)
            dv = cut_with_surface(doc, "Front Plane")
            v = vol(doc)
            close(doc)
            eq(dv, 1000, 1e-6); eq(v, 1000, 1e-6)
            return dv
        T("cut_with_surface by the Front Plane halves the block", t_cut)

# =============================================================== assembly: void, cavity, join
if want("void"):
    with fast_api():
        st = {}

        def t_parts():
            # A: upper block y 0..20 with a 30 x 20 x 10 pocket open at the bottom and a notch on the top edge
            a = box(-30, 30, -20, 20, 20)
            sk = Sketch(a, "Top Plane"); sk.rect(-15, -10, 15, 10); n = sk.close()
            cut(a, n, 10, reverse=True)
            if abs(vol(a) - (48000 - 6000)) > 1e-6:
                raise AssertionError("pocket volume %s" % vol(a))
            pa = save_as(a, os.path.join(OUT, "void_A.SLDPRT")); close(a)
            # B: lower plate y -10..0 with a 30 x 20 x 4 boss going up into the pocket
            b = box(-30, 30, -20, 20, 10, y0=-10.0)
            box(-15, 15, -10, 10, 4, doc=b)
            eq(vol(b), 24000 + 2400, 1e-6)
            pb = save_as(b, os.path.join(OUT, "void_B.SLDPRT")); close(b)
            # C: design part 20 x 10 x 5 at y 5..10, for the cavity feature
            c = box(-10, 10, -5, 5, 5, y0=5.0)
            pc = save_as(c, os.path.join(OUT, "void_C.SLDPRT")); close(c)
            d = box(-30, 30, -20, 20, 20)
            pd_ = save_as(d, os.path.join(OUT, "void_D.SLDPRT")); close(d)
            st.update(pa=pa, pb=pb, pc=pc, pd=pd_)
            return pa, pb
        T("build mould parts", t_parts)

        def t_void():
            asm = new_assembly()
            add_component(asm, st["pa"], fixed=True); add_component(asm, st["pb"], fixed=True)
            save_as(asm, os.path.join(OUT, "void_asm.SLDASM"))
            g = mold_void(asm)
            chk = void_check(asm, g)
            closed = [x for x in g if not x["open"]]
            assert len(g) == 1 and len(closed) == 1, [(x["volume_mm3"], x["open"]) for x in g]
            eq(g[0]["volume_mm3"], 30 * 20 * 6, 1e-5, "void = pocket - boss")
            eq(g[0]["box"][0][1], 4, 1e-6); eq(g[0]["box"][1][1], 10, 1e-6)
            eq(chk["residual"], 0, 1e-4)
            part, v = clip_bodies(g[0]["bodies"], (-15, 0, -10), (0, 10, 10))
            eq(v, 1800, 1e-5, "clip keeps half")
            m = molded_part_mass(3600, 0.0368498 * LB_IN3, 0.006)
            eq(m, 3600 * 0.994 ** 3 * 1.02 / 1e3, 1e-5)
            m2 = molded_part_mass(3600, 1.02, 0.006, "cavity/(1+s)")
            eq(m2, 3600 / 1.006 ** 3 * 1.02 / 1e3, 1e-9)
            vj, bj = join_bodies_volume(asm)
            eq(vj, 42000 + 26400, 1e-4); assert len(bj) == 1, len(bj)
            doc = part_from_bodies(g[0]["bodies"], os.path.join(OUT, "void_part.SLDPRT"))
            scale_part(doc, 0.994, "centroid")
            set_density(doc, 1.02)
            mm = mass_props(doc)["mass_g"]
            eq(mm, m, 1e-5)
            close(doc); close(asm)
            return g[0]["volume_mm3"], chk, m, m2, vj
        T("mold_void: closed void 3600 mm^3, bookkeeping, clip, shrink mass, join, part_from_bodies + scale", t_void)

        def t_void_big():
            """The same mould as a sub-assembly inside a stack of 40 blocks; region = 1 mm inside the inserts."""
            asm = new_assembly()
            # a second copy of the cavity plate must not be placed: only the sub-assembly holds the inserts
            add_component(asm, os.path.join(OUT, "void_asm.SLDASM"), origin=(200, 0, 0), fixed=True)
            for i in range(40):
                add_component(asm, st["pd"], origin=(200 + 60 * (i % 8), 20 + 20 * (i // 8), 0), fixed=True)      # touching blocks above
            save_as(asm, os.path.join(OUT, "void_big.SLDASM"))
            from swx import bbox as bb_
            sub = [c for c in components(asm, top_only=False) if "/" in c.Name2 and "void_A" in c.Name2][0]
            g = [v * 1e3 for v in sub.GetBox(False, False)]
            allc = component_bodies(asm); names = [n for n in allc if "/" in n]
            assert len(names) == 2 and len(allc) == 42, (names, len(allc))
            lo = (g[0] + 1, g[1] - 9, g[2] + 1); hi = (g[3] - 1, g[4] - 1, g[5] - 1)
            t0 = time.time(); r = mold_void(asm, region=(lo, hi)); dt = time.time() - t0
            chk = void_check(asm, r, region=(lo, hi))
            assert len(r) == 1 and not r[0]["open"], [(x["volume_mm3"], x["open"]) for x in r]
            eq(r[0]["volume_mm3"], 3600, 1e-5, "void in the sub-assembly"); eq(chk["residual"], 0, 1e-4)
            t0 = time.time(); full = mold_void(asm); dt2 = time.time() - t0
            hit = [x for x in full if abs(x["volume_mm3"] - 3600) < 1e-3 and not x["open"]]
            assert len(hit) == 1, [(round(x["volume_mm3"], 2), x["open"]) for x in full]
            close(asm)
            return "region: %.1f s, whole assembly of 42 parts: %.1f s" % (dt, dt2)
        def t_void_split():
            """Regression of the split path: subtraction refused for regions over 20 mm -> halves, joined again"""
            import swx_mold as sm
            asm = open_doc(os.path.join(OUT, "void_asm.SLDASM")); real = sm._box_minus
            try:
                sm._box_minus = lambda lo, hi, tools, t_end=None: None if max(hi[i] - lo[i] for i in range(3)) > 40 else real(lo, hi, tools, t_end)
                g = mold_void(asm)
            finally:
                sm._box_minus = real
            assert len(g) == 1 and g[0]["pieces"] >= 2 and not g[0]["open"], [(x["volume_mm3"], x["pieces"]) for x in g]
            eq(g[0]["volume_mm3"], 3600, 1e-5)
            try:
                mold_void(asm, time_limit=-1)
            except SwxError as e:
                close(asm); return g[0]["pieces"], str(e)[:40]
            raise AssertionError("time limit not honoured")
        T("mold_void: repeated halving joins the pieces again; time limit raises", t_void_split)
        T("mold_void: sub-assembly components, region 1 mm inside the inserts, 42-part stack", t_void_big)

        def t_void_nonmanifold():
            """Four 10 mm cubes in a checkerboard: the space left has two diagonal edges in common -> error 547"""
            import swx_mold as sm
            cubes = [temp_box((x, 0, z), (x + 10, 10, z + 10)) for x, z in ((0, 0), (10, 10))]
            tl = [(b, sm._gbox(b)) for b in cubes]
            whole = sm._box_minus((0, 0, 0), (20, 10, 20), tl)
            r = slab_volumes(cubes, (0, 0, 0), (20, 10, 20), axis="x", cuts=1)
            eq(r["free"], 2000, 1e-6); eq(r["solid"], 2000, 1e-6)
            # force the split path: a subtraction that is refused for every slab thicker than 3 mm
            real = sm._box_minus
            try:
                sm._box_minus = lambda lo, hi, tools, t_end=None: None if hi[0] - lo[0] > 3 else real(lo, hi, tools, t_end)
                q = slab_volumes(cubes, (0, 0, 0), (20, 10, 20), axis="x", cuts=1)
            finally:
                sm._box_minus = real
            eq(q["free"], 2000, 1e-6); assert len(q["slabs"]) == 8, len(q["slabs"])
            return "direct subtraction %s; slabs %d, free %.6g" % ("refused (non-manifold)" if whole is None else "works", len(r["slabs"]), r["free"])
        T("slab_volumes: checkerboard with a common edge, free volume 2000 (exact)", t_void_nonmanifold)

        def t_slabs():
            """Insert around a cup (outer d40 x 30, inside d32 x 26 from below): core = block below y=0 + the inside"""
            doc = new_part()
            sk = Sketch(doc, "Top Plane"); sk.circle(0, 0, 20); extrude(doc, sk.close(), 30)
            sk = Sketch(doc, "Top Plane"); sk.circle(0, 0, 16); cut(doc, sk.close(), 26, reverse=True) if bbox(doc)[1][1] < 1 else cut(doc, sk.close(), 26, reverse=bbox(doc)[1][1] > 1)
            cup = PI * 400 * 30 - PI * 256 * 26
            eq(vol(doc), cup, 1e-4)
            r = slab_volumes(bodies(doc), (-30, 0, -30), (30, 40, 30), axis="y", cuts=[26, 30])
            eq(r["solid"], cup, 1e-3); eq(r["free"], 60 * 60 * 40 - cup, 1e-3)
            inner = sum(v for q in r["slabs"] for v, b in q["pieces"] if b[1][0] < 17)
            eq(inner, PI * 256 * 26, 1e-3, "inside of the cup as its own piece")
            close(doc)
            return [(q["lo"], q["hi"], round(q["free"], 3)) for q in r["slabs"]], round(inner, 3)
        T("slab_volumes: steel around a cup and the core plug inside it (closed form)", t_slabs)

        def t_cavity():
            out = []
            for pct in (0.0, 2.0):
                asm = new_assembly()
                # the cavity feature is written into the mould PART file: give each run its own copy
                import shutil
                pd_ = os.path.join(OUT, "void_D%d.SLDPRT" % int(pct)); shutil.copyfile(st["pd"], pd_)
                d = add_component(asm, pd_, fixed=True); c = add_component(asm, st["pc"], fixed=True)
                save_as(asm, os.path.join(OUT, "cavity_asm%d.SLDASM" % int(pct)))
                removed = cavity(asm, d, [c], scale_percent=pct)
                eq(removed, 1000 * (1 + pct / 100) ** 3, 1e-4, "cavity = part x (1 + pct/100)^3")
                out.append((pct, round(removed, 4)))
                close_all()
            return out
        T("cavity feature (InsertCavity4) with 0 % and 2 % scale", t_cavity)

# =============================================================== import
if want("import"):
    def t_import():
        doc = box(0, 12.7, 0, 25.4, 50.8)
        px = save_as(doc, os.path.join(OUT, "imp.x_t"), copy=True)
        ps = save_as(doc, os.path.join(OUT, "imp.step"), copy=True)
        close(doc)
        out = []
        for p in (px, ps):
            d = import_part(p)
            v = vol(d); n = len(bodies(d)); t = [x[1] for x in feature_tree(d)][-1]
            close(d)
            eq(v, 12.7 * 25.4 * 50.8, 1e-5); assert n == 1
            out.append((os.path.basename(p), round(v, 4), t))
        try:
            import_part(os.path.join(OUT, "missing.x_t"))
            raise AssertionError("missing file should raise")
        except SwxError:
            pass
        return out
    T("import_part: Parasolid and STEP round trip", t_import)

close_all()
print()
bad = [n for n, ok in res if not ok]
print("%d checks, %d failed" % (len(res), len(bad)))
print("FAILED:", bad)
