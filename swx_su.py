"""swx_su - surfacing helpers for the swx SOLIDWORKS library.

    from swx import *
    from swx_su import *

Units as in swx: mm, degrees, mm^2, mm^3, grams. Read modules/surfacing.md first: recipes,
selection marks, which surface features are created for real through the API, which are
emulated, and the dead ends. Every helper here was run against SOLIDWORKS 2025
(tests/test_su.py); each creator verifies its result and raises SwxError with the reason.
"""
import math

from swx import *          # noqa: F401,F403
from swx import _feat
from swx_mold import (sheet_bodies, body, body_box, body_props, faces_area, delete_bodies, keep_bodies,   # noqa: F401
                      planar_surface, knit_flags, ruled_surface, cut_with_surface, import_part,
                      dismiss_whats_wrong, _select_bodies, _obj, _last_is, combine)

CONTACT, TANGENT, CURVATURE = 0, 1, 2          # swContactType_e (fill surface edge settings)
_CONT = {"contact": 0, "tangent": 1, "curvature": 2, 0: 0, 1: 1, 2: 2}


# ---------------------------------------------------------------- small maths
def _sub(a, b): return (a[0] - b[0], a[1] - b[1], a[2] - b[2])
def _dot(a, b): return a[0] * b[0] + a[1] * b[1] + a[2] * b[2]
def _cross(a, b): return (a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0])
def _norm(a): return math.sqrt(_dot(a, a))


def _unit(a):
    n = _norm(a)
    if n < 1e-14:
        raise SwxError("zero-length vector")
    return (a[0] / n, a[1] / n, a[2] / n)


# ---------------------------------------------------------------- bookkeeping
def _sheet_names(doc):
    return [b.Name for b in sheet_bodies(doc)]


def _body_of(doc, b):
    return body(doc, b) if isinstance(b, str) else cast(b, "IBody2")


def _ok_feature(doc, f, what, hint=""):
    """Typed IFeature or SwxError: None, discarded or error-carrying features are failures."""
    if isinstance(f, tuple):
        f = f[0]
    if f is None:
        dismiss_whats_wrong()
        raise SwxError("%s failed (SOLIDWORKS returned no feature). %s" % (what, hint))
    f = cast(f, "IFeature")
    err = f.GetErrorCode2(0)
    code, warn = (err[0], err[1]) if isinstance(err, tuple) else (err, False)
    if not _last_is(doc, f) or (code and not warn):
        dismiss_whats_wrong()
        raise SwxError("%s failed: feature created with error code %s. %s" % (what, code, hint))
    return f


def _new_sheet(doc, names0, what, n=1):
    """The surface bodies that appeared since names0 was taken (exactly n unless n is None)."""
    new = [b for b in sheet_bodies(doc) if b.Name not in names0]
    if n is not None and len(new) != n:
        raise SwxError("%s: %d new surface bodies, expected %d (%s)" % (what, len(new), n, [b.Name for b in new]))
    return new


def _sel_ref(doc, ref, mark, append=True):
    """Select a curve-like reference with a mark: sketch name (str), reference-curve feature name,
    edge / face / sketch-segment object or dict from edges()/faces()."""
    if isinstance(ref, str):
        for typ in ("SKETCH", "REFERENCECURVES", "PLANE", "AXIS", "BODYFEATURE", "SURFACEBODY", "SOLIDBODY"):
            if doc.Extension.SelectByID2(ref, typ, 0, 0, 0, append, mark, None, 0):
                return typ
        raise SwxError("could not select %r as sketch / curve / plane / axis / feature / body" % ref)
    o = _obj(ref)
    if isinstance(o, swm.IBody2):
        _select_bodies(doc, [o], mark=mark, append=append)
        return "BODY"
    select_obj(doc, o, append=append, mark=mark)
    return "OBJ"


def _sketch_pick(doc, name, frac=0.03):
    """Model point (mm) a little way in from the START of the first non-construction segment of
    a sketch (2D or 3D), or None when it cannot be worked out. Loft / boundary profiles selected
    by name are matched by the profile END NEAREST THE PICK POINT: a pick at (0, 0, 0) is
    ambiguous for an arc centred on the origin and matches the wrong ends of an off-centre
    profile (the loft then twists or fails - measured on two semicircular arcs)."""
    try:
        f = feature(doc, name)
        if f.GetTypeName2() not in ("ProfileFeature", "3DProfileFeature"):
            return None
        sk = cast(f.GetSpecificFeature2(), "ISketch")
        segs = [s for s in casts(sk.GetSketchSegments() or [], "ISketchSegment") if not s.ConstructionGeometry]
        if not segs:
            return None
        c = cast(segs[0].GetCurve(), "ICurve")
        r = c.GetEndParams()
        nums = [v for v in r if isinstance(v, float)]
        u0, u1 = nums[0], nums[1]
        q = c.Evaluate2(u0 + (u1 - u0) * frac, 0)[:3]
        if not sk.Is3D():
            mu = cast(app().GetMathUtility(), "IMathUtility")
            pt = cast(mu.CreatePoint(dbl_array(q)), "IMathPoint")
            inv = cast(sk.ModelToSketchTransform, "IMathTransform").Inverse()
            q = cast(pt.MultiplyTransform(inv), "IMathPoint").ArrayData
        return (q[0] * 1e3, q[1] * 1e3, q[2] * 1e3)
    except Exception:
        return None


def _sel_profile(doc, ref, mark, append=True):
    """_sel_ref for loft / boundary curves: a SKETCH given by name is selected with a pick point
    near its start (see _sketch_pick), so profiles drawn in the same sense are matched start to
    start whatever their position."""
    if isinstance(ref, str):
        p = _sketch_pick(doc, ref)
        if p is not None and doc.Extension.SelectByID2(ref, "SKETCH", p[0] / 1e3, p[1] / 1e3, p[2] / 1e3,
                                                       append, mark, None, 0):
            return "SKETCH"
    return _sel_ref(doc, ref, mark, append)


# ---------------------------------------------------------------- curves and sketches
def sketch_spline(doc, plane, pts, natural_ends=False, extra_lines=()):
    """2D sketch on a plane name / planar face with ONE spline through pts [(x, y)] in SKETCH mm
    (see Sketch for the plane conventions; a closed spline repeats the first point last).
    extra_lines: [(x1, y1, x2, y2)] straight segments added to the same sketch.
    Returns the sketch feature name."""
    sk = Sketch(doc, plane)
    flat = []
    for p in pts:
        flat += [p[0] / 1e3, p[1] / 1e3, 0.0]
    seg = sk.m.CreateSpline2(dbl_array(flat), natural_ends)
    if seg is None:
        sk.close()
        raise SwxError("spline not created (needs >= 2 distinct points)")
    for l in extra_lines:
        sk.line(*l)
    return sk.close()


class Sketch3D:
    """3D sketch in MODEL mm: lines and splines through points; close() returns the feature name.
        s = Sketch3D(doc); s.spline([(0,0,0), (10,5,2), (20,0,8)]); s.line((20,0,8), (30,0,8)); name = s.close()
    Geometry is added with snapping off: shared endpoints must be numerically identical."""

    def __init__(self, doc):
        self.doc = doc
        clear(doc)
        self.m = doc.SketchManager
        self.m.Insert3DSketch(True)
        self.sk = cast(self.m.ActiveSketch, "ISketch")
        if self.sk is None or not self.sk.Is3D():
            raise SwxError("3D sketch did not open")
        self.m.AddToDB = True
        self.m.DisplayWhenAdded = False
        self.name = None

    def line(self, p, q, construction=False):
        s = self.m.CreateLine(p[0] / 1e3, p[1] / 1e3, p[2] / 1e3, q[0] / 1e3, q[1] / 1e3, q[2] / 1e3)
        if s is None:
            raise SwxError("3D line failed")
        if construction:
            cast(s, "ISketchSegment").ConstructionGeometry = True
        return s

    def spline(self, pts, natural_ends=False):
        flat = [c / 1e3 for p in pts for c in p]
        s = self.m.CreateSpline2(dbl_array(flat), natural_ends)
        if s is None:
            raise SwxError("3D spline failed")
        return s

    def point(self, p):
        s = self.m.CreatePoint(p[0] / 1e3, p[1] / 1e3, p[2] / 1e3)
        if s is None:
            raise SwxError("3D point failed")
        return s

    def convert(self, entities):
        """Convert Entities: model edges (dicts / IEdge) become sketch curves of this 3D sketch."""
        clear(self.doc)
        for e in entities:
            select_obj(self.doc, _obj(e), append=True)
        if not self.m.SketchUseEdge3(False, False):
            raise SwxError("convert entities failed")
        clear(self.doc)

    def close(self):
        self.m.AddToDB = False
        self.m.DisplayWhenAdded = True
        self.m.Insert3DSketch(True)
        if self.name is None:
            self.name = cast(self.doc.Extension.GetLastFeatureAdded(), "IFeature").Name
        clear(self.doc)
        return self.name


def spline_3d(doc, pts, natural_ends=False):
    """3D sketch with one spline through model points [(x, y, z)] mm. Returns the sketch name."""
    s = Sketch3D(doc)
    s.spline(pts, natural_ends)
    return s.close()


def _edge_range(e):
    """(ICurve, u0, u1) of an edge with the parameter range checked against its end points:
    when the edge runs against its curve SOLIDWORKS reports the range with the sign flipped
    (evaluating UMin..UMax as given then walks a different stretch of the curve)."""
    e = cast(_obj(e), "IEdge")
    c = cast(e.GetCurve(), "ICurve")
    cp = e.GetCurveParams2()
    p1, p2 = cp[0:3], cp[3:6]
    best = None
    for u0, u1 in ((cp[6], cp[7]), (-cp[7], -cp[6])):
        try:
            a, b = c.Evaluate2(u0, 0)[:3], c.Evaluate2(u1, 0)[:3]
        except Exception:
            continue
        err = min(math.dist(a, p1) + math.dist(b, p2), math.dist(a, p2) + math.dist(b, p1))
        if best is None or err < best[0]:
            best = (err, u0, u1)
    if best is None:
        raise SwxError("edge curve cannot be evaluated")
    return c, best[1], best[2]


def edge_points(e, n=50):
    """n+1 points (mm) evenly spaced in parameter along an edge (dict / IEdge), end to end; each
    (x, y, z). Use to sample imported boundaries."""
    c, u0, u1 = _edge_range(e)
    out = []
    for i in range(n + 1):
        p = c.Evaluate2(u0 + (u1 - u0) * i / n, 0)
        out.append((p[0] * 1e3, p[1] * 1e3, p[2] * 1e3))
    return out


def edge_length(e):
    c, u0, u1 = _edge_range(e)
    return c.GetLength3(min(u0, u1), max(u0, u1)) * 1e3


# ---------------------------------------------------------------- sketch-driven surfaces
TWIST = {"follow_path": 0, "keep_normal": 1, "path_and_guide": 2, "two_guides": 3}


def sweep_surface(doc, profile, path, guides=(), twist="follow_path", merge_smooth=True, tangent_propagate=False):
    """Swept Surface. profile: sketch name (open or closed); path: sketch name / edge object /
    reference-curve name; guides: list of the same. twist: 'follow_path' (profile keeps its angle
    to the path), 'keep_normal' (profile plane stays parallel to the start plane),
    'path_and_guide', 'two_guides'. Marks 1 / 4 / 2. Returns the new sheet body (IBody2).
    A guide must touch the profile (numerically identical point, or a pierce relation), and the
    profile's free geometry must be able to follow it: a fully fixed profile with a diverging
    guide fails."""
    names0 = _sheet_names(doc)
    clear(doc)
    _sel_ref(doc, profile, 1, append=False)
    _sel_ref(doc, path, 4)
    for g in guides:
        _sel_ref(doc, g, 2)
    f = doc.FeatureManager.InsertSweepSurface3(tangent_propagate, TWIST[twist], False, False, 0, 0, 0, True, True,
                                               0.0, merge_smooth, False, 0.0, 0)
    _ok_feature(doc, f, "swept surface", "Check the profile touches the path and every guide.")
    return _new_sheet(doc, names0, "swept surface")[0]


def fill_surface(doc, boundaries, constraints=(), resolution=2, optimize=True, merge=False, try_solid=False,
                 reverse=False):
    """Filled Surface (N-sided patch). boundaries: list of items or (item, continuity) with
    item = edge object / dict or sketch name and continuity 'contact' (default), 'tangent' or
    'curvature' (tangent/curvature need a face behind the edge; a sketch is always contact).
    constraints: internal constraint curves (sketch names / edges, mark 4).
    Selection marks: contact 1 (plus 256 = 257 with the edge setting applied), tangent 513,
    curvature 1025. merge=True knits the patch into the neighbouring surface body (the patch is
    then no separate body: the helper returns the merged body). Returns the sheet body that holds
    the patch; with try_solid a solid may result instead (returns None then - see bodies(doc))."""
    names0 = _sheet_names(doc)
    nsolid0 = len(bodies(doc))
    clear(doc)
    for b in boundaries:
        item, cont = (b if isinstance(b, tuple) else (b, "contact"))
        c = _CONT[cont]
        _sel_ref(doc, item, {0: 257, 1: 513, 2: 1025}[c] if not isinstance(item, str) else 1)
    for c in constraints:
        _sel_ref(doc, c, 4)
    opts = (1 if optimize else 0) | (2 if try_solid else 0) | (4 if merge else 0) | (8 if reverse else 0)
    f = doc.FeatureManager.InsertFillSurface2(resolution, opts, EMPTY, EMPTY, EMPTY, EMPTY)
    f = _ok_feature(doc, f, "filled surface", "The boundary must be one closed loop of edges/sketch curves.")
    if try_solid and len(bodies(doc)) > nsolid0:
        return None
    if merge:
        fs = casts(f.GetFaces() or [], "IFace2")
        if not fs:
            raise SwxError("filled surface (merged): feature owns no faces")
        return cast(fs[0].GetBody(), "IBody2")
    return _new_sheet(doc, names0, "filled surface")[0]


def feature_faces(doc, name_or_feature):
    """Faces (dicts as from faces()) a feature created, wherever the bodies went afterwards."""
    f = feature(doc, name_or_feature) if isinstance(name_or_feature, str) else cast(name_or_feature, "IFeature")
    return [face_desc(x) for x in (f.GetFaces() or [])]


# ---------------------------------------------------------------- measurement
def surface_area(x):
    """Area in mm^2 of a face (dict / IFace2), a body (IBody2), or a list of either."""
    if isinstance(x, (list, tuple)):
        return sum(surface_area(i) for i in x)
    o = _obj(x)
    if isinstance(o, swm.IBody2):
        return sum(cast(f, "IFace2").GetArea() for f in (o.GetFaces() or [])) * 1e6
    return cast(o, "IFace2").GetArea() * 1e6


def surface_table(doc):
    """[{name, area_mm2, faces, face_areas, open_edges, box}] for every surface body."""
    out = []
    for b in sheet_bodies(doc):
        fa = [cast(f, "IFace2").GetArea() * 1e6 for f in (b.GetFaces() or [])]
        out.append({"name": b.Name, "area_mm2": sum(fa), "faces": len(fa), "face_areas": fa,
                    "open_edges": len(open_edges(b)), "box": body_box(b)})
    return out


def open_edges(b):
    """Edges of a body (IBody2) that bound only ONE face: the free boundary of a surface body and
    every gap left by a knit. [] means the body is closed (watertight). Each is an edge dict
    (see edges()) with 'body'."""
    b = cast(b, "IBody2")
    out = []
    for e in casts(b.GetEdges() or [], "IEdge"):
        fs = e.GetTwoAdjacentFaces2()
        if fs is None or len([f for f in fs if f is not None]) < 2:
            from swx import _edge_desc
            d = _edge_desc(e)
            d["body"] = b.Name
            out.append(d)
    return out


# ---------------------------------------------------------------- fillets on surfaces
def face_fillet(doc, faces1, faces2, radius, curvature_continuous=False, reverse1=None, reverse2=None,
                trim=True, propagate=True, profile="circular", rho=0.5, help_point=None):
    """Face Fillet between two face sets (face dicts / IFace2) - the fillet that works between two
    SEPARATE surface bodies as well as on one body. radius mm. curvature_continuous=True gives
    the 'Curvature continuous' profile (overrides profile); profile 'circular' | 'conic_rho'.
    trim=True trims both surfaces back to the fillet and knits all three into one body.
    reverse1 / reverse2 = Reverse Face Normal of each set; the fillet lies on the side the two
    normals point to. Leave both None and the helper tries the four combinations and keeps the
    first that builds - then CHECK where the fillet went (result['faces'] boxes) because two
    combinations can build (inside and outside the corner). Returns {'feature', 'faces' (the new
    fillet faces as dicts), 'area_mm2', 'reverse': (r1, r2), 'body'}.
    (IFeatureManager.FeatureFillet3 with type Face, face marks 2 and 4, options 256 = curvature
    continuous, 2048 / 4096 = reverse normal of set 1 / 2, 1024 = do NOT trim and attach. The
    newer CreateDefinition(swFmFillet) route returned no feature for surface bodies in testing.)"""
    f1 = [_obj(f) for f in faces1]
    f2 = [_obj(f) for f in faces2]
    combos = [(reverse1, reverse2)] if reverse1 is not None and reverse2 is not None else \
        [(a, b) for a in ((False, True) if reverse1 is None else (reverse1,))
         for b in ((False, True) if reverse2 is None else (reverse2,))]
    fm = doc.FeatureManager
    last = None
    for r1, r2 in combos:
        clear(doc)
        for f in f1:
            select_obj(doc, f, append=True, mark=2)
        for f in f2:
            select_obj(doc, f, append=True, mark=4)
        opts = 2 | (1 if propagate else 0) | (256 if curvature_continuous else 0) | (2048 if r1 else 0) | \
            (4096 if r2 else 0) | (0 if trim else 1024)
        ptype = 0 if curvature_continuous else {"circular": 0, "conic_rho": 1}[profile]
        f = fm.FeatureFillet3(opts, radius / 1e3, radius / 1e3, rho if ptype == 1 else 0.0, K.swFeatureFilletType_Face,
                              0, ptype, EMPTY, EMPTY, EMPTY, EMPTY, EMPTY, EMPTY, EMPTY)
        if f is None:
            dismiss_whats_wrong()
            last = "no feature for reverse=(%s, %s)" % (r1, r2)
            continue
        f = cast(f, "IFeature")
        err = f.GetErrorCode2(0)
        if (err[0] if isinstance(err, tuple) else err) or not _last_is(doc, f):
            last = "error %r for reverse=(%s, %s)" % (err, r1, r2)
            try:
                delete_feature(doc, f.Name)
            except Exception:
                pass
            dismiss_whats_wrong()
            continue
        ff = [face_desc(x) for x in (f.GetFaces() or [])]
        return {"feature": f, "faces": ff, "area_mm2": sum(x["area"] for x in ff), "reverse": (r1, r2),
                "body": cast(ff[0]["obj"].GetBody(), "IBody2") if ff else None}
    raise SwxError("face fillet R%s failed in every direction tried (%s). The radius may be too large for the "
                   "surfaces, or the face sets do not meet." % (radius, last))


# ---------------------------------------------------------------- picking points
def point_on_face(f, near=None):
    """A point (mm) ON a face: the closest one to `near` (mm), or - near=None - a point in the
    middle of the face found by sampling its UV box (always inside the trimmed face)."""
    f = cast(_obj(f), "IFace2")
    if near is not None:
        r = f.GetClosestPointOn(near[0] / 1e3, near[1] / 1e3, near[2] / 1e3)
        return (r[0] * 1e3, r[1] * 1e3, r[2] * 1e3)
    s = cast(f.GetSurface(), "ISurface")
    u0, u1, v0, v1 = f.GetUVBounds()[:4]
    best = None
    for i in range(1, 8):
        for j in range(1, 8):
            p = s.Evaluate(u0 + (u1 - u0) * i / 8.0, v0 + (v1 - v0) * j / 8.0, 0, 0)
            q = f.GetClosestPointOn(p[0], p[1], p[2])
            d = math.dist(p[:3], q[:3]) + 1e-3 * (abs(i - 4) + abs(j - 4)) / 8.0     # on the face, near the middle
            if best is None or d < best[0]:
                best = (d, q)
    q = best[1]
    return (q[0] * 1e3, q[1] * 1e3, q[2] * 1e3)


def point_on_body(b, near):
    """Closest point (mm) to `near` on any face of a body: (point, face dict)."""
    best = None
    for f in casts(cast(b, "IBody2").GetFaces() or [], "IFace2"):
        p = point_on_face(f, near)
        d = math.dist(p, near)
        if best is None or d < best[0]:
            best = (d, p, f)
    if best is None:
        raise SwxError("body has no faces")
    return best[1], face_desc(best[2])


def _pick_piece(doc, p):
    """Name the trim piece through model point p (mm). Between PreTrimSurface and PostTrimSurface
    SelectByID2("", "SURFACEBODY", x, y, z) is taken by the trim command itself: it returns False
    and the selection count stays 0, but the piece is registered (measured; SelectByRay selects
    the body visibly and PostTrimSurface then returns nothing). So the return value is ignored
    and trim_surface() checks the result geometrically instead."""
    doc.Extension.SelectByID2("", "SURFACEBODY", p[0] / 1e3, p[1] / 1e3, p[2] / 1e3, True, 0, None, 0)


def _dist_to_sheets(doc, p):
    return min(math.dist(point_on_body(b, p)[0], p) for b in sheet_bodies(doc))


# ---------------------------------------------------------------- trim / untrim / extend
def trim_surface(doc, tools, picks, keep=True, mutual=False, knit_result=True, linear_split=False):
    """Trim Surface feature.
    standard (mutual=False): tools = ONE trim tool - sketch name, plane name, or surface body;
      picks = points (mm) ON the pieces of the surfaces being trimmed, to keep (keep=True) or to
      remove (keep=False).
    mutual=True: tools = the TWO surface bodies that trim each other; picks = points on the pieces
      to keep / remove (at least one on each). knit_result knits what is left into one body.
      EMULATED: PreTrimSurface(mutual) + PostTrimSurface returned no feature in every selection
      variant tried on SOLIDWORKS 2025, so the helper makes a copy of the first body (Offset 0),
      trims body 1 with body 2, body 2 with the copy, deletes the copy and knits: same geometry,
      but the tree shows Surface-Offset, two Surface-Trim, Body-Delete and Surface-Knit features
      instead of one mutual trim.
    Points must lie on the surface (use point_on_face / point_on_body to snap a rough point).
    A sketch tool cuts along its projection normal to the sketch plane, through everything.
    Returns {'feature', 'sheets': [body names after], 'area_removed'}. Verifies that area went
    down and that each picked piece really stayed / went. (Tools are selected BEFORE
    PreTrimSurface, pieces after it, PostTrimSurface creates. The piece pick is resolved on
    SCREEN - the surface in front at that pixel wins - so the helper changes the view (standard
    views, zoom to fit) until the right pieces come out; the view is left where it worked.)"""
    a0 = sum(surface_area(b) for b in sheet_bodies(doc))
    clear(doc)
    tools = [tools] if isinstance(tools, str) or not isinstance(tools, (list, tuple)) else list(tools)
    if mutual:
        return _mutual_trim(doc, tools, picks, keep, knit_result)
    if not mutual and len(tools) != 1:
        raise SwxError("standard trim takes exactly one trim tool")
    fm = doc.FeatureManager
    last = "no view tried"
    # The piece pick is a SCREEN pick: SelectByID2 by coordinates takes whatever surface is in front
    # at that pixel in the current view. So try the standard views until the result is the wanted one.
    for view in (None, 7, 5, 1, 4, 6, 2, 3, 8, 9):
        if view is not None:
            doc.ShowNamedView2("", view)
            doc.ViewZoomtofit2()
        clear(doc)
        for t in tools:
            _sel_ref(doc, t, 0)
        if not fm.PreTrimSurface(False, True, bool(linear_split), not keep):
            raise SwxError("PreTrimSurface refused the trim tool selection")
        for p in picks:
            _pick_piece(doc, p)
        f = fm.PostTrimSurface(bool(knit_result))
        if f is None:
            last = "no feature"
            dismiss_whats_wrong()
            continue
        f = _ok_feature(doc, f, "trim surface")
        a1 = sum(surface_area(b) for b in sheet_bodies(doc))
        bad = None
        if not a1 < a0 - 1e-9:
            bad = "nothing removed"
        for p in picks:
            d = _dist_to_sheets(doc, p)
            if keep and d > 1e-3:
                bad = "piece at (%.3f, %.3f, %.3f) to keep is gone" % tuple(p)
            if not keep and d < 1e-6:
                bad = "piece at (%.3f, %.3f, %.3f) to remove is still there" % tuple(p)
        if bad is None:
            break
        last = bad
        delete_feature(doc, f.Name, with_sketch=False)
    else:
        raise SwxError("trim surface failed in every view tried (%s). The tool must cross the surface completely "
                       "and each pick point must lie on a piece that is visible from one of the standard views."
                       % last)
    return {"feature": f, "sheets": _sheet_names(doc), "area_removed": a0 - a1}


def _mutual_trim(doc, tools, picks, keep, knit_result):
    if len(tools) != 2:
        raise SwxError("mutual trim (emulated) takes exactly two surface bodies")
    a, b = [_body_of(doc, t) for t in tools]
    an, bn = a.Name, b.Name
    a0 = sum(surface_area(x) for x in sheet_bodies(doc))
    pa, pb = [], []
    for p in picks:
        da = math.dist(point_on_body(a, p)[0], p)
        db = math.dist(point_on_body(b, p)[0], p)
        (pa if da <= db else pb).append(p)
    if not pa or not pb:
        raise SwxError("mutual trim: give at least one pick point on each body (got %d / %d)" % (len(pa), len(pb)))
    names0 = _sheet_names(doc)
    area_a = surface_area(a)
    offset_surface(doc, body(doc, an).GetFaces(), 0.0)                       # untrimmed copy of body 1
    others0 = [n for n in names0 if n not in (an, bn)]
    trim_surface(doc, body(doc, bn), pa, keep=keep, knit_result=False)       # body 1 (or its copy) by body 2
    # the pick lies on body 1 AND on its coincident copy: whichever was trimmed, the other is still whole
    cand = [x for x in sheet_bodies(doc) if x.Name != bn and x.Name not in others0]
    whole = [x for x in cand if abs(surface_area(x) - area_a) < 1e-6 * area_a]
    if len(whole) != 1:
        raise SwxError("mutual trim: could not tell the untrimmed copy from the trimmed body (%s)"
                       % [(x.Name, surface_area(x)) for x in cand])
    wn = whole[0].Name
    hidden = [x for x in cand if x.Name != wn]
    for x in hidden:                                                         # coincident with the tool: keep it out
        x.HideBody(True)
    try:
        trim_surface(doc, body(doc, wn), pb, keep=keep, knit_result=False)   # body 2 by the whole copy of body 1
    finally:
        for x in sheet_bodies(doc):
            if x.Name in [h.Name for h in hidden]:
                x.HideBody(False)
    delete_bodies(doc, [body(doc, wn)])
    f = None
    if knit_result:
        f = knit(doc, [x for x in sheet_bodies(doc) if x.Name not in others0])["feature"]
    a1 = sum(surface_area(x) for x in sheet_bodies(doc))
    return {"feature": f, "sheets": _sheet_names(doc), "area_removed": a0 - a1, "emulated": True}


# ---------------------------------------------------------------- knit / mirror / move
def knit(doc, surfaces=None, try_solid=False, merge=True, tol=None, gap_max=None):
    """Knit Surface over sheet bodies (IBody2 / names; None = every surface body).
    try_solid=True makes a solid when the knit result is closed (watertight).
    Gap control: with tol=None SOLIDWORKS chooses the knit tolerance itself (it grew to 0.006 mm
    on an imported surface; read it back from ISurfaceKnitFeatureData.KnitTolerance). Passing tol
    (mm, 0.0001 .. 0.1) switches the gap filter on with that knit tolerance: edges farther apart
    stay open, closer ones are closed. gap_max (mm) is the upper end of the gap range shown.
    ALWAYS look at result['open_edges'] / gap_report() afterwards.
    (InsertSewRefSurface DROPS 'try to form solid' and 'merge entities' unless its gap filter
    argument is on - measured; the helper sets them afterwards through ISurfaceKnitFeatureData
    and checks they read back.)
    Returns {'feature', 'sheets': [names], 'solids': n, 'open_edges': n open edges left on the
    knit result (0 when it became a solid)}. Raises when nothing was joined."""
    bs = sheet_bodies(doc) if surfaces is None else [_body_of(doc, b) for b in surfaces]
    if len(bs) < 2 and not try_solid:
        raise SwxError("knit needs at least two surface bodies")
    n0, s0 = len(sheet_bodies(doc)), len(bodies(doc))
    names0 = _sheet_names(doc)
    _select_bodies(doc, bs, mark=1)
    filt = tol is not None or gap_max is not None
    t = 0.0025 if tol is None else tol
    f = doc.FeatureManager.InsertSewRefSurface(filt, bool(try_solid), bool(merge), t / 1e3,
                                               (gap_max if gap_max is not None else t) / 1e3)
    f = _ok_feature(doc, f, "knit surface", "The surfaces must share edges within the knit tolerance.")
    knit_flags(doc, f, try_solid, merge)
    n1, s1 = len(sheet_bodies(doc)), len(bodies(doc))
    if n1 >= n0 and s1 == s0:
        raise SwxError("knit did not join anything (%d -> %d surface bodies): edges farther apart than the "
                       "tolerance - see open_edges() / gap_report()" % (n0, n1))
    left = [b for b in sheet_bodies(doc) if b.Name not in names0]
    return {"feature": f, "sheets": _sheet_names(doc), "solids": s1,
            "open_edges": sum(len(open_edges(b)) for b in left)}


def mirror_bodies(doc, plane, bodies_=None, knit_surfaces=True, merge_solids=True):
    """Mirror feature on BODIES (surface or solid; None = every surface body) about a plane name
    or planar face. knit_surfaces knits each mirrored surface to its original (they must share
    the edge lying on the plane); merge_solids merges mirrored solids. Returns the IFeature.
    (Marks: bodies 256, plane 2.)"""
    bs = sheet_bodies(doc) if bodies_ is None else [_body_of(doc, b) for b in bodies_]
    a0 = sum(surface_area(b) for b in sheet_bodies(doc))
    v0 = sum(body_props(b)["volume_mm3"] for b in bodies(doc))
    am = sum(surface_area(b) for b in bs if int(b.GetType()) == 1)         # sheet bodies among the mirrored ones
    vm = sum(body_props(b)["volume_mm3"] for b in bs if int(b.GetType()) == 0)
    clear(doc)
    if isinstance(plane, str):
        select(doc, plane, "PLANE", mark=2)
    else:
        select_obj(doc, _obj(plane), mark=2)
    _select_bodies(doc, bs, mark=256, append=True)
    f = _ok_feature(doc, doc.FeatureManager.InsertMirrorFeature2(True, False, bool(merge_solids), bool(knit_surfaces), 0),
                    "mirror bodies")
    a1 = sum(surface_area(b) for b in sheet_bodies(doc))
    v1 = sum(body_props(b)["volume_mm3"] for b in bodies(doc))
    # what one mirrored set adds: its own area / volume; a knit that closes the shape turns area into volume
    if not (a1 - a0 > 0.5 * am or (vm > 0 and v1 - v0 > 1e-6 * vm) or (vm == 0 and v1 > v0)):
        raise SwxError("mirror bodies: nothing was added (area %.3f -> %.3f, volume %.3f -> %.3f)" % (a0, a1, v0, v1))
    return f


# ---------------------------------------------------------------- thicken / solid from surfaces
def thicken(doc, surface, thickness, side="one", merge=True):
    """Thicken a surface body into a solid (boss). side: 'one' | 'two' | 'both' (both = thickness
    on EACH side, total 2 x thickness). Which geometric side 'one' is follows the surface normal:
    check bbox / volume and use 'two' if it went the wrong way. Returns {'feature', 'volume_mm3'
    (added)}. A thickness above the smallest concave radius of the surface fails."""
    b = _body_of(doc, surface)
    v0 = sum(body_props(x)["volume_mm3"] for x in bodies(doc))
    _select_bodies(doc, [b], mark=1)
    f = doc.FeatureManager.FeatureBossThicken(thickness / 1e3, {"one": 0, "two": 1, "both": 2}[side], 0, False,
                                              bool(merge), True, True)
    f = _ok_feature(doc, f, "thicken", "Thickness may exceed the surface's minimum radius of curvature.")
    v1 = sum(body_props(x)["volume_mm3"] for x in bodies(doc))
    if not v1 > v0:
        raise SwxError("thicken added no volume")
    return {"feature": f, "volume_mm3": v1 - v0}


def thicken_cut(doc, surface, thickness, side="one"):
    """Thickened Cut: remove from the solid(s) the slab made by thickening a surface body.
    Returns {'feature', 'volume_mm3' (removed)}."""
    b = _body_of(doc, surface)
    v0 = sum(body_props(x)["volume_mm3"] for x in bodies(doc))
    _select_bodies(doc, [b], mark=1)
    f = doc.FeatureManager.FeatureCutThicken(thickness / 1e3, {"one": 0, "two": 1, "both": 2}[side], 0, False, True, True)
    f = _ok_feature(doc, f, "thickened cut")
    v1 = sum(body_props(x)["volume_mm3"] for x in bodies(doc))
    if not v1 < v0:
        raise SwxError("thickened cut removed nothing (the slab must overlap a solid body)")
    return {"feature": f, "volume_mm3": v0 - v1}


def solid_from_surface(doc, surface=None):
    """Solid from ONE closed (watertight) surface body: Thicken with 'Create solid from enclosed
    volume'. surface None = the only surface body. Raises when the body has open edges (lists
    how many - close them with planar_surface / fill_surface + knit first).
    Returns {'feature', 'volume_mm3', 'body'}."""
    if surface is None:
        sb = sheet_bodies(doc)
        if len(sb) != 1:
            raise SwxError("solid_from_surface: %d surface bodies - knit them first or name one" % len(sb))
        b = sb[0]
    else:
        b = _body_of(doc, surface)
    oe = open_edges(b)
    if oe:
        raise SwxError("surface body %r is not closed: %d open edges, e.g. %s" % (b.Name, len(oe), oe[0]["p1"]))
    n0 = len(bodies(doc))
    names0 = {x.Name for x in bodies(doc)}
    _select_bodies(doc, [b], mark=1)
    f = doc.FeatureManager.FeatureBossThicken(0.001, 0, 0, True, True, True, True)
    f = _ok_feature(doc, f, "solid from closed surface")
    new = [x for x in bodies(doc) if x.Name not in names0]
    if len(bodies(doc)) != n0 + 1 and not new:
        raise SwxError("solid from closed surface: no new solid body")
    nb = new[0] if new else bodies(doc)[-1]
    return {"feature": f, "volume_mm3": body_props(nb)["volume_mm3"], "body": nb}


# ---------------------------------------------------------------- extruded / revolved / lofted / boundary
def extrude_surface(doc, sketch, depth, depth2=None, midplane=False, reverse=False, draft_deg=0.0,
                    draft_outward=False, cap_ends=False):
    """Extruded Surface from a sketch (open or closed profile). depth mm along the sketch normal
    (reverse flips), depth2 a second direction, midplane = total depth centred on the sketch.
    cap_ends (closed profile): with ONE direction only the far end is capped (the sketch-plane end
    stays open - 4 open edges on a rectangle); with two directions both ends are capped and the
    Surface-Extrude feature then yields a SOLID body, which is returned instead.
    Returns the new sheet body."""
    names0 = _sheet_names(doc)
    nsolid0 = len(bodies(doc))
    clear(doc)
    select(doc, sketch, "SKETCH")
    single = depth2 is None
    t1 = K.swEndCondMidPlane if midplane else K.swEndCondBlind
    doc.FeatureManager.FeatureExtruRefSurface3(single, bool(reverse), 0, 0.0, t1, K.swEndCondBlind, depth / 1e3,
                                               0.0 if single else depth2 / 1e3, draft_deg != 0, False,
                                               not draft_outward, False, math.radians(draft_deg), 0.0,
                                               False, False, False, False, bool(cap_ends), bool(cap_ends), False, True)
    new = _new_sheet(doc, names0, "extruded surface", n=None)
    if not new and cap_ends and len(bodies(doc)) == nsolid0 + 1:
        return bodies(doc)[-1]                       # both ends capped: SOLIDWORKS hands back a SOLID body
    if len(new) != 1:
        raise SwxError("extruded surface of %s failed (%d new bodies)" % (sketch, len(new)))
    return new[0]


def revolve_surface(doc, sketch, angle_deg=360.0, axis=None, reverse=False, midplane=False, angle2_deg=None):
    """Revolved Surface. The axis is the sketch's single centerline, or axis= a sketch segment
    object / axis name. angle2_deg adds a second direction; midplane centres angle_deg on the
    sketch plane. Returns the new sheet body."""
    names0 = _sheet_names(doc)
    clear(doc)
    select(doc, sketch, "SKETCH")
    if axis is not None:
        if isinstance(axis, str):
            select(doc, axis, "AXIS", append=True, mark=16)
        else:
            select_obj(doc, axis, append=True, mark=16)
    typ = 1 if midplane else (2 if angle2_deg is not None else 0)
    f = doc.FeatureManager.InsertRevolvedRefSurface(math.radians(angle_deg), bool(reverse),
                                                    math.radians(angle2_deg or 0.0), typ)
    _ok_feature(doc, f, "revolved surface", "The sketch needs one centerline (or pass axis=).")
    return _new_sheet(doc, names0, "revolved surface")[0]


LOFT_END = {None: 0, "none": 0, "normal": 1, "vector": 2, "faces": 3, "tangent": 3, "curvature": 4}


def loft_surface(doc, profiles, guides=(), centerline=None, closed=False, start=None, end=None,
                 start_vector=None, end_vector=None):
    """Lofted Surface through profiles (sketch names / edge objects, IN ORDER), optional guide
    curves and centerline. start / end constraint: None, 'normal' (normal to profile), 'vector'
    (pass start_vector / end_vector = plane name, axis or linear edge), 'tangent' (tangency to the
    face next to an EDGE profile; alias 'faces') or 'curvature' (curvature to that face; value 4,
    measured - the help lists 4 as not available). Marks: profiles 1, guides 2, centerline 4,
    vectors 8 / 32. This is also the way to get a tangent / curvature-continuous bridge between
    two surfaces; boundary_surface(tangency1='tangent' | 'curvature') is the other.
    Two straight or two circular profiles give the exact ruled surface between them. Sketch
    profiles are matched start-to-start: draw them in the same sense or the loft twists (the
    helper picks each named sketch just inside the start of its first segment, because
    SOLIDWORKS matches the profile ends nearest the pick points).
    Returns the new sheet body."""
    names0 = _sheet_names(doc)
    clear(doc)
    for p in profiles:
        _sel_profile(doc, p, 1)
    for g in guides:
        _sel_ref(doc, g, 2)
    if centerline is not None:
        _sel_ref(doc, centerline, 4)
    if start_vector is not None:
        _sel_ref(doc, start_vector, 8)
    if end_vector is not None:
        _sel_ref(doc, end_vector, 32)
    doc.InsertLoftRefSurface2(bool(closed), True, False, 1.0, LOFT_END[start], LOFT_END[end])
    new = _new_sheet(doc, names0, "lofted surface", n=None)
    if len(new) != 1:
        dismiss_whats_wrong()
        raise SwxError("lofted surface failed (%d new bodies) - profile order / sense, or guides that do not "
                       "touch every profile" % len(new))
    return new[0]


_PAGE_TYPE = {None: None, "none": "None", "normal": "Normal To Profile", "tangent": "Tangency To Face",
              "curvature": "Curvature To Face"}
# control ids of the Boundary-Surface property page (SOLIDWORKS 2025): curve list, tangent type, tangent length, apply to all
_PAGE_DIR = ((2556, 8938, 14719, 14722), (2652, 8939, 4988, 7561))


def _page_controls(pid):
    """{control id: [(hwnd, class)]} of the visible child windows of SOLIDWORKS."""
    import win32gui, win32process
    out = {}

    def child(c, _):
        if win32gui.IsWindowVisible(c):
            out.setdefault(win32gui.GetDlgCtrlID(c), []).append((c, win32gui.GetClassName(c)))
        return True

    def top(h, _):
        if win32process.GetWindowThreadProcessId(h)[1] == pid and win32gui.IsWindowVisible(h):
            try:
                win32gui.EnumChildWindows(h, child, None)
            except Exception:
                pass
        return True
    win32gui.EnumWindows(top, None)
    return out


def _text_of(h, msg_text, msg_count=None):
    """Text of an edit field, or the item texts of a list / combo box."""
    import ctypes
    send = ctypes.windll.user32.SendMessageW
    n = [255] if msg_count is None else range(send(h, msg_count, 0, 0))
    out = []
    for i in n:
        b = ctypes.create_unicode_buffer(512)
        send(h, msg_text, i, b)
        out.append(b.value)
    return out[0] if msg_count is None else out


class _ok_boxes:
    """While active, single-button SOLIDWORKS message boxes are closed (they would block the call that raised
    them for ever). count = how many there were."""
    def __init__(self, pid):
        self.pid, self.count, self._stop = pid, 0, False

    def _run(self):
        import win32con, win32gui, win32process

        def top(h, _):
            if (win32gui.IsWindowVisible(h) and win32gui.GetClassName(h) == "#32770"
                    and win32process.GetWindowThreadProcessId(h)[1] == self.pid):
                b = []
                win32gui.EnumChildWindows(h, lambda c, __: (win32gui.GetClassName(c) == "Button"
                                                            and win32gui.IsWindowVisible(c) and b.append(c)) or True, None)
                if len(b) == 1 and h not in self._seen:
                    self._seen.add(h)
                    self.count += 1
                    win32gui.PostMessage(b[0], win32con.BM_CLICK, 0, 0)
            return True
        while not self._stop:
            try:
                win32gui.EnumWindows(top, None)
            except Exception:
                pass
            time.sleep(0.3)

    def __enter__(self):
        import threading
        self._seen = set()
        self._t = threading.Thread(target=self._run, daemon=True)
        self._t.start()
        return self

    def __exit__(self, *a):
        self._stop = True
        self._t.join(2)
        return False


def boundary_end_conditions(doc, feature_, dir1=(), dir2=()):
    """Set the end conditions of an existing Boundary Surface on its PROPERTY PAGE (window messages to the
    page's own controls: no mouse, no keyboard, no focus needed). The API has no working route.
    dir1 / dir2: one entry per curve of that direction, in order: None (leave), 'none', 'tangent',
    'curvature' (edges with a face behind them), 'normal' (normal to profile: sketch curves), or
    (type, tangent length factor), 1.0 = the page's default. A direction vector is not supported.
    Each setting is read back from the page; anything that did not arrive cancels the page and raises.
    Control ids and English option texts were taken from SOLIDWORKS 2025. SOLIDWORKS must be visible."""
    import win32api, win32con, win32gui
    f = feature(doc, feature_) if isinstance(feature_, str) else feature_
    sw, pid = app(), app().GetProcessID()
    want = []
    for d, es in enumerate((dir1, dir2)):
        for i, e in enumerate(es):
            t, ln = e if isinstance(e, (tuple, list)) else (e, None)
            if t not in _PAGE_TYPE:
                raise SwxError("boundary end condition %r: use None, 'none', 'tangent', 'curvature' or 'normal'" % (t,))
            if t is not None:
                want.append((d, i, t, ln))
    if not want:
        return f

    def ctl(cid, cls, wait=0.0):
        end = time.time() + wait
        while True:
            c = [h for h, k in _page_controls(pid).get(cid, []) if k == cls]
            if c or time.time() > end:
                return c[0] if c else None
            time.sleep(0.2)

    def notify(h, code):
        win32gui.SendMessage(win32gui.GetParent(h), win32con.WM_COMMAND, (code << 16) | win32gui.GetDlgCtrlID(h), h)

    def pick(d, i):
        """Click curve i in the page's list (LB_SETCURSEL alone does not switch the page to it)."""
        lb = ctl(_PAGE_DIR[d][0], "ListBox")
        n = win32gui.SendMessage(lb, win32con.LB_GETCOUNT, 0, 0) if lb else 0
        if i >= n:
            raise SwxError("direction %d of the boundary surface has %d curves, no. %d wanted" % (d + 1, n, i + 1))
        win32gui.SendMessage(lb, win32con.LB_SETTOPINDEX, i, 0)
        hh = win32gui.SendMessage(lb, win32con.LB_GETITEMHEIGHT, 0, 0)
        y = (i - win32gui.SendMessage(lb, win32con.LB_GETTOPINDEX, 0, 0)) * hh + hh // 2
        lp = win32api.MAKELONG(20, y)
        win32gui.PostMessage(lb, win32con.WM_LBUTTONDOWN, 1, lp)
        win32gui.PostMessage(lb, win32con.WM_LBUTTONUP, 0, lp)
        time.sleep(0.6)
        if win32gui.SendMessage(lb, win32con.LB_GETCURSEL, 0, 0) != i:
            raise SwxError("curve %d of direction %d could not be picked on the page" % (i + 1, d + 1))

    def chosen(d):
        cb = ctl(_PAGE_DIR[d][1], "ComboBox")
        it = _text_of(cb, win32con.CB_GETLBTEXT, win32con.CB_GETCOUNT)
        k = win32gui.SendMessage(cb, win32con.CB_GETCURSEL, 0, 0)
        return cb, it, (it[k] if 0 <= k < len(it) else None)

    def length_field(d):
        e = ctl(_PAGE_DIR[d][2], "Edit", 2.0)
        if e is None:
            raise SwxError("the page shows no tangent length for this curve")
        return e

    def told():
        if boxes.count:
            raise SwxError("SOLIDWORKS refused these end conditions with a message box. Usual reason: the curves of "
                           "the other direction do not run along the tangent that is asked for where they end")

    clear(doc)
    f.Select2(False, 0)
    boxes = _ok_boxes(pid)
    with boxes:
        _on_page(sw, f, want, ctl, pick, chosen, length_field, notify, told)
    if any(e[0] == f.Name for e in feature_errors(doc)):
        raise SwxError("boundary surface %s is in error with these end conditions" % f.Name)
    return f


def _on_page(sw, f, want, ctl, pick, chosen, length_field, notify, told):
    """The page work of boundary_end_conditions: open, set, read back, OK (or Cancel and raise)."""
    import win32con, win32gui
    sw.RunCommand(623, "")                                              # swCommands_EditFeature
    try:
        if ctl(_PAGE_DIR[0][0], "ListBox", 10.0) is None:
            raise SwxError("the Boundary-Surface property page did not open")
        time.sleep(0.5)
        for d, i, t, ln in want:
            pick(d, i)
            cb, it, now = chosen(d)
            if _PAGE_TYPE[t] not in it:
                raise SwxError("%r is not offered for curve %d of direction %d; the page offers %s" % (t, i + 1, d + 1, it))
            win32gui.SendMessage(cb, win32con.CB_SETCURSEL, it.index(_PAGE_TYPE[t]), 0)
            notify(cb, win32con.CBN_SELCHANGE)
            time.sleep(0.6)
            told()
        for d, i, t, ln in want:
            if ln is None:
                continue
            pick(d, i)
            e = length_field(d)
            win32gui.SendMessage(e, win32con.EM_SETSEL, 0, -1)
            for ch in "%g" % ln:
                win32gui.PostMessage(e, win32con.WM_CHAR, ord(ch), 0)
            time.sleep(0.4)
            win32gui.SendMessage(e, win32con.WM_KILLFOCUS, 0, 0)         # this commits the number (Tab does not always)
            time.sleep(0.4)
        for d, i, t, ln in want:
            pick(d, i)
            now = chosen(d)[2]
            if now != _PAGE_TYPE[t]:
                raise SwxError("curve %d of direction %d reads %r on the page, wanted %r" % (i + 1, d + 1, now, _PAGE_TYPE[t]))
            if ln is not None:
                r = _text_of(length_field(d), win32con.WM_GETTEXT)
                try:
                    ok = abs(float(r.replace(",", ".")) - ln) <= 0.0051
                except ValueError:
                    ok = False
                if not ok:
                    raise SwxError("tangent length of curve %d reads %r, wanted %g" % (i + 1, r, ln))
        told()
    except Exception:
        sw.RunCommand(-1, "")                                           # swCommands_PmCancel
        raise
    sw.RunCommand(-2, "")                                               # swCommands_PmOK
    end = time.time() + 30
    while ctl(_PAGE_DIR[0][0], "ListBox") is not None:
        if time.time() > end:
            sw.RunCommand(-1, "")
            told()
            raise SwxError("the property page did not close with OK: SOLIDWORKS cannot build these end conditions")
        time.sleep(0.3)
    told()


def _kink_at(doc, body, pts):
    """Largest angle (deg) between `body` and the best matching neighbour face at model points (mm)."""
    mine = casts(body.GetFaces() or [], "IFace2")
    rest = [fc for b in list(sheet_bodies(doc)) + list(bodies(doc)) if b.Name != body.Name
            for fc in casts(b.GetFaces() or [], "IFace2")]
    worst = 0.0
    for p in pts:
        a = min((point_on_face(fc, p) + (k,) for k, fc in enumerate(mine)), key=lambda q: math.dist(q[:3], p))
        na = _face_frame(mine[a[3]], a[:3])[0]
        g = [math.degrees(math.acos(min(1.0, abs(_dot(na, _face_frame(fc, p)[0]))))) for fc in rest
             if math.dist(point_on_face(fc, p), p) < 1e-3]
        worst = max(worst, min(g) if g else 180.0)
    return worst


def boundary_surface(doc, dir1, dir2=(), tangency1=None, tangency2=None, trim_by_dir2=False, check=True):
    """Boundary Surface. dir1 / dir2: curves in order (sketch names, edge objects, curve names).
    Returns the new sheet body.
    tangency1 / tangency2: end conditions, one value for all curves of the direction or a list with one
    entry per curve: None, 'tangent', 'curvature' (edges with a face behind them), 'normal' (sketch
    curves), or (type, tangent length factor) - a length only when one direction is used. The API ignores them (SetNetBlendCurveData has no effect,
    ModifyDefinition fails even without a change, the getters always read 0), so the surface is built with
    contact and boundary_end_conditions() then sets them on the property page.
    check: at every edge with 'tangent' / 'curvature' the angle to the neighbouring face is measured
    (more than 0.5 deg raises).
    (Marks: curve i (1-based) of direction 1 = 8192 i + 1, of direction 2 = 8192 i + 2;
    SetNetBlendCurveData per curve, SetNetBlendDirectionData per direction, then InsertNetBlend2
    type 2 - which returns None even when the feature is created.)"""
    names0 = _sheet_names(doc)
    fm = doc.FeatureManager
    d1, d2 = list(dir1), list(dir2)

    def tl(t, n):
        t = list(t) if isinstance(t, list) else [t] * n
        if len(t) != n:
            raise SwxError("boundary surface: %d tangency entries for %d curves" % (len(t), n))
        for x in t:
            if (x[0] if isinstance(x, tuple) else x) not in _PAGE_TYPE:
                raise SwxError("boundary surface: end condition %r - use None, 'tangent', 'curvature', 'normal' "
                               "or (type, length factor)" % (x,))
        return t
    t1, t2 = tl(tangency1, len(d1)), tl(tangency2, len(d2))
    if d1 and d2 and any(isinstance(t, tuple) and t[1] is not None for t in t1 + t2):
        raise SwxError("boundary surface with curves in both directions: SOLIDWORKS has no tangent length there (only a "
                       "'tangent influence' in percent, not supported) - give the type alone")
    seams = []
    for c, t in zip(d1 + d2, t1 + t2):
        if (t[0] if isinstance(t, tuple) else t) in ("tangent", "curvature"):
            if isinstance(c, str):
                raise SwxError("boundary surface: %r has no face to be tangent to - pass the EDGE of the "
                               "neighbouring surface" % c)
            pts = edge_points(c, 8)
            seams += pts[1:-1]
    clear(doc)
    for i, c in enumerate(d1):
        _sel_profile(doc, c, 8192 * (i + 1) + 1)
    for i, c in enumerate(d2):
        _sel_profile(doc, c, 8192 * (i + 1) + 2)
    for i in range(len(d1)):
        fm.SetNetBlendCurveData(0, i, 0, 0.0, 1.0, True)
    fm.SetNetBlendDirectionData(0, 32, 0, False, False)
    for i in range(len(d2)):
        fm.SetNetBlendCurveData(1, i, 0, 0.0, 1.0, True)
    if d2:
        fm.SetNetBlendDirectionData(1, 32, 1 if trim_by_dir2 else 0, False, False)
    f = fm.InsertNetBlend2(2, len(d1), len(d2), False, 0.0001, False, True, True, True, False, -1.0, -1.0, False, -1,
                           False, False, -1.0, False, -1.0, True, False)
    new = _new_sheet(doc, names0, "boundary surface", n=None)      # InsertNetBlend2 returns None even on success
    if len(new) != 1 or feature_errors(doc):
        dismiss_whats_wrong()
        raise SwxError("boundary surface failed (%d new bodies). Curves of one direction must not cross; "
                       "direction-2 curves must touch the direction-1 curves." % len(new))
    if any(t not in (None, "none") for t in t1 + t2):
        try:
            boundary_end_conditions(doc, new[0].Name, t1, t2)
        except Exception:
            delete_feature(doc, new[0].Name, with_sketch=False)          # never leave the contact version behind
            raise
        new = _new_sheet(doc, names0, "boundary surface", n=None)
        if len(new) != 1:
            raise SwxError("boundary surface: %d new bodies after setting the end conditions" % len(new))
        g = _kink_at(doc, new[0], seams) if check and seams else 0.0
        if g > 0.5:
            raise SwxError("boundary surface: %.2f deg between the surface and its neighbour where tangency was "
                           "asked (feature %s left in the part; check=False accepts it)" % (g, new[0].Name))
    return new[0]


# ---------------------------------------------------------------- offset / extend / untrim
def offset_surface(doc, faces_, distance, reverse=False):
    """Offset Surface of faces (dicts / IFace2; faces of solids or of surface bodies) by distance
    mm (0 = a copy of the faces: 'Copy Surface'). The side is the face normal; reverse flips -
    check the result (area or box) and flip if it went inward. Returns the new sheet body."""
    names0 = _sheet_names(doc)
    clear(doc)
    for f in faces_:
        select_obj(doc, _obj(f), append=True)
    doc.InsertOffsetSurface(distance / 1e3, bool(reverse))
    new = _new_sheet(doc, names0, "offset surface", n=None)
    if len(new) != 1:
        raise SwxError("offset surface failed (%d new bodies) - distance above the minimum concave radius?" % len(new))
    return new[0]


def extend_surface(doc, edges_or_faces, distance, linear=False):
    """Extend Surface: the selected EDGES of a surface body (or a whole FACE = all its edges) move
    outward by distance mm; linear=False continues the same surface (a cylinder stays a cylinder),
    linear=True extends tangentially straight. The body keeps its name. Returns the area added."""
    a0 = sum(surface_area(b) for b in sheet_bodies(doc))
    clear(doc)
    for e in edges_or_faces:
        select_obj(doc, _obj(e), append=True)
    doc.InsertExtendSurface(bool(linear), 0, distance / 1e3)
    a1 = sum(surface_area(b) for b in sheet_bodies(doc))
    if not a1 > a0 + 1e-9:
        dismiss_whats_wrong()
        raise SwxError("extend surface added nothing")
    return a1 - a0


def untrim_surface(doc, face_or_edges, which="all", merge=True, percent=0.0, connect_endpoints=False):
    """Untrim Surface. Pass ONE face (dict / IFace2) with which = 'all' | 'internal' (fill the
    holes only) | 'external' (restore the outer boundary only), or a list of EDGES to untrim just
    those (connect_endpoints=True joins their ends with a straight edge instead of extending).
    percent extends the natural boundary further (0..100). merge=True changes the body in place,
    False makes a new surface body. Returns {'feature', 'area_added'}."""
    a0 = sum(surface_area(b) for b in sheet_bodies(doc))
    clear(doc)
    items = face_or_edges if isinstance(face_or_edges, (list, tuple)) else [face_or_edges]
    for it in items:
        select_obj(doc, _obj(it), append=True)
    ft = {"all": 0, "internal": 1, "external": 2}[which]
    f = doc.FeatureManager.InsertUntrimSurface2(ft, 1 if connect_endpoints else 2, percent, bool(merge), False)
    f = _ok_feature(doc, f, "untrim surface")
    a1 = sum(surface_area(b) for b in sheet_bodies(doc))
    return {"feature": f, "area_added": a1 - a0}


# ---------------------------------------------------------------- delete / replace face, edge fillets
def delete_face(doc, faces_, mode="delete"):
    """Delete Face feature on faces (dicts / IFace2) of a solid or surface body.
    mode 'delete': just remove them (a solid becomes a surface body);
    'patch': remove and heal by extending the neighbours (removes fillets, holes, bosses);
    'fill': remove and close the hole with one new patch ('fill_tangent': tangent to neighbours).
    Returns {'solids', 'sheets', 'volume_mm3', 'area_mm2'} after the feature."""
    opt = {"delete": 0, "patch": 1, "fill": 2, "fill_tangent": 3}[mode]
    n0 = len(feature_tree(doc))
    clear(doc)
    for f in faces_:
        select_obj(doc, _obj(f), append=True)
    ok = doc.Extension.InsertDeleteFace(opt)
    if not ok or len(feature_tree(doc)) == n0:
        dismiss_whats_wrong()
        raise SwxError("delete face (%s) failed - with 'patch' the neighbours must be able to extend and close "
                       "the gap" % mode)
    if feature_errors(doc):
        raise SwxError("delete face (%s) left errors: %s" % (mode, feature_errors(doc)))
    return {"solids": len(bodies(doc)), "sheets": len(sheet_bodies(doc)),
            "volume_mm3": sum(body_props(b)["volume_mm3"] for b in bodies(doc)),
            "area_mm2": sum(surface_area(b) for b in sheet_bodies(doc))}


def replace_face(doc, target_faces, replacement):
    """Replace Face: faces of a SOLID (dicts / IFace2) are replaced by a surface body (or its
    faces); neighbours extend or trim to the new surface, which must be at least as large as
    needed. Returns the volume change in mm^3 (marks: targets 1, replacement 2)."""
    v0 = sum(body_props(b)["volume_mm3"] for b in bodies(doc))
    n0 = len(feature_tree(doc))
    clear(doc)
    for f in target_faces:
        select_obj(doc, _obj(f), append=True, mark=1)
    rep = replacement if isinstance(replacement, (list, tuple)) else [replacement]
    for r in rep:
        o = _obj(r) if not isinstance(r, str) else body(doc, r)
        if isinstance(o, swm.IBody2):
            for f in o.GetFaces():
                select_obj(doc, f, append=True, mark=2)
        else:
            select_obj(doc, o, append=True, mark=2)
    doc.InsertFeatureReplaceFace()
    if len(feature_tree(doc)) == n0 or feature_errors(doc):
        dismiss_whats_wrong()
        raise SwxError("replace face failed - the replacement surface must cover the extended neighbours")
    return sum(body_props(b)["volume_mm3"] for b in bodies(doc)) - v0


def surface_fillet(doc, edges_, radius, curvature_continuous=False, propagate=True):
    """Constant-radius fillet on EDGES of a (knit) surface body or solid - an edge between two
    faces of the same body; for two separate surface bodies use face_fillet().
    curvature_continuous=True uses the curvature-continuous profile. Returns {'feature', 'faces',
    'area_mm2'} for the new fillet faces."""
    clear(doc)
    for e in edges_:
        select_obj(doc, _obj(e), append=True, mark=1)
    f = doc.FeatureManager.FeatureFillet3(194 | (1 if propagate else 0) | (256 if curvature_continuous else 0),
                                          radius / 1e3, 0.0, 0.0, K.swFeatureFilletType_Simple, 0, 0,
                                          EMPTY, EMPTY, EMPTY, EMPTY, EMPTY, EMPTY, EMPTY)
    f = _ok_feature(doc, f, "surface fillet R%s" % radius)
    ff = [face_desc(x) for x in (f.GetFaces() or [])]
    return {"feature": f, "faces": ff, "area_mm2": sum(x["area"] for x in ff)}


# ---------------------------------------------------------------- curves
def split_line(doc, sketch, faces_, single_direction=False, flip=False):
    """Split Line (projection): project a sketch onto faces (dicts / IFace2) and split them.
    Returns the number of faces added over all bodies (marks: sketch 4, faces 1)."""
    n0 = sum(b.GetFaceCount() for b in bodies(doc, "all"))
    clear(doc)
    select(doc, sketch, "SKETCH", mark=4)
    for f in faces_:
        select_obj(doc, _obj(f), append=True, mark=1)
    doc.InsertSplitLineProject(bool(single_direction), bool(flip))
    n1 = sum(b.GetFaceCount() for b in bodies(doc, "all"))
    if n1 <= n0:
        dismiss_whats_wrong()
        raise SwxError("split line did not split any face (the projection must cross or lie inside the faces)")
    return n1 - n0


def projected_curve(doc, sketch, faces_, reverse=False):
    """Projected Curve (sketch on faces): a reference curve lying on the faces, usable as a sweep
    path / guide, loft guide or trim boundary. Returns the curve feature (use f.Name)."""
    clear(doc)
    select(doc, sketch, "SKETCH", mark=1)
    for f in faces_:
        select_obj(doc, _obj(f), append=True, mark=2)
    f = doc.InsertProjectedSketch2(1 if reverse else 0)
    return _ok_feature(doc, f, "projected curve", "Try reverse=True: the projection runs along the sketch normal.")


def curve_through_points(doc, pts):
    """Curve Through XYZ Points (model mm): a reference-curve feature (spline through the points).
    Returns the feature; select it by name as a path / guide / profile."""
    if len(pts) < 2:
        raise SwxError("curve through points needs at least 2 points")
    n0 = len(feature_tree(doc))
    doc.InsertCurveFileBegin()
    for p in pts:
        if not doc.InsertCurveFilePoint(p[0] / 1e3, p[1] / 1e3, p[2] / 1e3):
            raise SwxError("curve point %r refused" % (p,))
    if not doc.InsertCurveFileEnd() or len(feature_tree(doc)) == n0:
        raise SwxError("curve through points failed")
    return cast(doc.Extension.GetLastFeatureAdded(), "IFeature")


def composite_curve(doc, items):
    """Composite Curve joining edges / sketches / curves end to end (mark 1). Returns the feature."""
    n0 = len(feature_tree(doc))
    clear(doc)
    for it in items:
        _sel_ref(doc, it, 1)
    if not doc.InsertCompositeCurve() or len(feature_tree(doc)) == n0:
        raise SwxError("composite curve failed - the pieces must join end to end")
    return cast(doc.Extension.GetLastFeatureAdded(), "IFeature")


def curve_length(doc, name):
    """Length in mm of a sketch (sum of its non-construction segments) or of a reference curve."""
    f = feature(doc, name)
    if f.GetTypeName2() in ("ProfileFeature", "3DProfileFeature"):
        sk = cast(f.GetSpecificFeature2(), "ISketch")
        return sum(s.GetLength() for s in casts(sk.GetSketchSegments(), "ISketchSegment")
                   if not s.ConstructionGeometry) * 1e3
    rc = cast(f.GetSpecificFeature2(), "IReferenceCurve")
    tot = 0.0
    for e in casts(rc.GetSegments() or [], "IEdge"):
        tot += edge_length(e)
    return tot


# ---------------------------------------------------------------- move / copy
def move_copy_bodies(doc, bodies_, translate=None, rotate_deg=None, about=(0.0, 0.0, 0.0), copy=False, copies=1):
    """Move/Copy Bodies feature on surface or solid bodies (IBody2 / names). Either
    translate=(dx, dy, dz) mm or rotate_deg=(rx, ry, rz) about the point `about` (mm) - one feature
    does one or the other. copy=True leaves the originals and adds `copies` copies.
    Returns the IFeature. (InsertMoveCopyBody2 takes its three angles in the order Z, Y, X -
    measured; the help names them X, Y, Z. The helper takes (rx, ry, rz), right-handed.)"""
    if (translate is None) == (rotate_deg is None):
        raise SwxError("move_copy_bodies: give translate OR rotate_deg")
    bs = [_body_of(doc, b) for b in bodies_]
    n0 = len(bodies(doc, "all"))
    _select_bodies(doc, bs, mark=1)
    t = translate or (0.0, 0.0, 0.0)
    r = rotate_deg or (0.0, 0.0, 0.0)
    f = doc.FeatureManager.InsertMoveCopyBody2(t[0] / 1e3, t[1] / 1e3, t[2] / 1e3, 0.0,
                                               about[0] / 1e3, about[1] / 1e3, about[2] / 1e3,
                                               math.radians(r[2]), math.radians(r[1]), math.radians(r[0]),
                                               bool(copy), copies if copy else 0)
    f = _ok_feature(doc, f, "move/copy bodies")
    n1 = len(bodies(doc, "all"))
    if copy and n1 != n0 + copies * len(bs):
        raise SwxError("move/copy: %d bodies after, expected %d" % (n1, n0 + copies * len(bs)))
    return f


# ---------------------------------------------------------------- import, diagnostics, healing
def import_surfaces(path, save_as_path=None):
    """Import a Parasolid / STEP / IGES / ACIS file that may hold SURFACES only (import_part of
    swx_mold insists on a solid). Returns IModelDoc2; look at bodies(doc, 'all')."""
    import os
    path = os.path.abspath(path)
    if not os.path.isfile(path):
        raise SwxError("no such file: %s" % path)
    r = app().LoadFile4(path, "r", None, 0)
    d = r[0] if isinstance(r, tuple) else r
    if d is None:
        raise SwxError("LoadFile4 failed for %s (%r)" % (path, r))
    doc = cast(d, "IModelDoc2")
    set_units_mmgs(doc)
    if not bodies(doc, "all"):
        raise SwxError("%s imported without any body" % path)
    if save_as_path:
        save_as(doc, save_as_path)
    return doc


def check_bodies(doc):
    """Geometry check of every body (IBody2.Check3, what Tools > Check / Import Diagnostics
    flag as faulty faces): [{'body', 'kind' ('solid'|'surface'), 'faults', 'codes', 'open_edges',
    'gaps' (IBody2.Diagnose gap count, None when it is not available)}]."""
    out = []
    for kind in ("solid", "surface"):
        for b in bodies(doc, kind):
            fe = b.Check3
            n, codes = 0, []
            if fe is not None:
                fe = cast(fe, "IFaultEntity")
                n = fe.Count
                codes = [fe.ErrorCode(i) for i in range(n)]
            try:
                dg = cast(b.Diagnose(), "IDiagnoseResult")
                gaps = dg.GetGapsCount() if dg is not None else None
            except Exception:
                gaps = None
            out.append({"body": b.Name, "kind": kind, "faults": n, "codes": codes,
                        "open_edges": len(open_edges(b)), "gaps": gaps})
    return out


def import_diagnosis(doc, close_gaps=True, fix_faces=True, remove_faces=False):
    """Import Diagnostics 'Attempt to Heal All' on the imported features of a part
    (IPartDoc.ImportDiagnosis). Returns {'code' (>= 0 ok, -1 error), 'before', 'after'} with
    check_bodies() before and after. It only acts on IMPORTED features with nothing built on them.
    Bodies are re-created (names change: 'file.step<1>[1]' -> 'Surface-Imported1').
    HAZARD (measured): with close_gaps=True an OPEN surface from IGES (a half cylinder) was
    'closed' into a solid of zero volume with its faces doubled. The helper raises when a solid
    of no volume appears - re-import and call with close_gaps=False (fix faces only)."""
    before = check_bodies(doc)
    code = cast(doc, "IPartDoc").ImportDiagnosis(bool(close_gaps), bool(remove_faces), bool(fix_faces), 0)
    bad = [x.Name for x in bodies(doc) if abs(body_props(x)["volume_mm3"]) < 1e-6]
    if bad:
        raise SwxError("import diagnosis turned an open surface into a zero-volume solid (%s). Re-import and "
                       "use import_diagnosis(doc, close_gaps=False)." % bad)
    return {"code": code, "before": before, "after": check_bodies(doc)}


def gap_report(doc, max_gap=1.0, samples=7):
    """Gaps between open edges: for every pair of open edges (same or different surface bodies)
    whose sampled points all lie within max_gap mm of the other edge, the largest distance.
    [{'a': (body, mid), 'b': (body, mid), 'gap_mm'}] sorted by gap, widest first. gap 0 between two
    bodies = they can knit; a gap between the knit tolerance and max_gap is a real gap to heal
    (knit with tol=, fill_surface, or extend + trim)."""
    es = []
    for b in sheet_bodies(doc):
        for d in open_edges(b):
            e = cast(d["obj"], "IEdge")
            d["pts"] = edge_points(e, samples - 1)
            es.append(d)
    out = []
    for i in range(len(es)):
        for j in range(i + 1, len(es)):
            a, b = es[i], es[j]
            if a["body"] == b["body"] and a["obj"] is b["obj"]:
                continue
            worst = 0.0
            for src, dst in ((a, b), (b, a)):
                e = cast(dst["obj"], "IEdge")
                for p in src["pts"]:
                    q = e.GetClosestPointOn(p[0] / 1e3, p[1] / 1e3, p[2] / 1e3)
                    worst = max(worst, math.dist(p, (q[0] * 1e3, q[1] * 1e3, q[2] * 1e3)))
                    if worst > max_gap:
                        break
                if worst > max_gap:
                    break
            if worst <= max_gap:
                out.append({"a": (a["body"], a["mid"]), "b": (b["body"], b["mid"]), "gap_mm": worst})
    return sorted(out, key=lambda d: -d["gap_mm"])


# ---------------------------------------------------------------- continuity (the computable zebra check)
def _face_frame(f, p):
    """(outward-sense normal, k1, k2, dir1, dir2) of face f at model point p (mm); curvatures 1/mm."""
    s = cast(f.GetSurface(), "ISurface")
    r = s.EvaluateAtPoint(p[0] / 1e3, p[1] / 1e3, p[2] / 1e3)
    n = tuple(r[0:3])
    d1, d2 = tuple(r[3:6]), tuple(r[6:9])
    k1, k2 = r[9] / 1e3, r[10] / 1e3
    if f.FaceInSurfaceSense():
        n = (-n[0], -n[1], -n[2])
        k1, k2 = -k1, -k2
    return n, k1, k2, d1, d2


def _normal_curvature(k1, k2, d1, d2, t):
    c1, c2 = _dot(t, d1), _dot(t, d2)
    s = c1 * c1 + c2 * c2
    if s < 1e-14:
        return 0.0
    return (k1 * c1 * c1 + k2 * c2 * c2) / s


def edge_continuity(e, samples=9):
    """Continuity of the two faces that meet at an edge (dict / IEdge), sampled along it:
      'g0_mm'      largest distance between the faces at the edge (0 for a shared edge),
      'g1_deg'     largest angle between the two face normals (0 = tangent, what zebra stripes
                   show as stripes that meet),
      'g2'         largest |difference| of the normal curvature ACROSS the edge on the two sides,
                   in 1/mm (0 = curvature continuous: stripes meet without a kink),
      'k_across'   [(k_face1, k_face2)] the two cross-edge curvatures at each sample (1/mm),
      'class'      'G2' | 'G1' | 'G0' with tolerances 0.1 deg and 2 % of the larger curvature
                   (absolute 1e-4 1/mm).
    A circular fillet against a plane is G1 with g2 = 1/R; a curvature-continuous fillet is G2.
    Raises for an open edge (one face). Interior samples only - the end points of an edge can sit
    on degenerate corners."""
    e = cast(_obj(e), "IEdge")
    fs = [cast(f, "IFace2") for f in (e.GetTwoAdjacentFaces2() or []) if f is not None]
    if len(fs) != 2:
        raise SwxError("edge_continuity: the edge has %d faces (open edge?)" % len(fs))
    c, u0, u1 = _edge_range(e)
    g1 = g2 = 0.0
    ks = []
    for i in range(1, samples + 1):
        u = u0 + (u1 - u0) * i / (samples + 1.0)
        r = c.Evaluate2(u, 1)
        p = (r[0] * 1e3, r[1] * 1e3, r[2] * 1e3)
        tan = _unit(tuple(r[3:6]))
        fr = [_face_frame(f, p) for f in fs]
        na, nb = fr[0][0], fr[1][0]
        cosang = max(-1.0, min(1.0, abs(_dot(na, nb))))
        g1 = max(g1, math.degrees(math.acos(cosang)))
        kk = []
        for (n, k1, k2, d1, d2) in fr:
            t = _cross(n, tan)                    # in the face's tangent plane, across the edge
            kk.append(_normal_curvature(k1, k2, d1, d2, _unit(t)))
        if _dot(na, nb) < 0:                      # faces of two bodies may have opposite senses
            kk[1] = -kk[1]
        ks.append((kk[0], kk[1]))
        g2 = max(g2, abs(kk[0] - kk[1]))
    kmax = max(max(abs(a), abs(b)) for a, b in ks) if ks else 0.0
    cls = "G0" if g1 > 0.1 else ("G2" if g2 <= max(1e-4, 0.02 * kmax) else "G1")
    return {"g0_mm": 0.0, "g1_deg": g1, "g2": g2, "k_across": ks, "class": cls}


def continuity_between(face_a, face_b, pts):
    """Same check for two faces of DIFFERENT bodies (not knit) at given model points (mm) near
    their common boundary: {'g0_mm' (largest distance between the closest points on the two
    faces), 'g1_deg' (largest normal angle)}. Use before knitting to see what a boundary /
    fill 'tangent' setting achieved."""
    fa, fb = cast(_obj(face_a), "IFace2"), cast(_obj(face_b), "IFace2")
    g0 = g1 = 0.0
    for p in pts:
        a = point_on_face(fa, p)
        b = point_on_face(fb, a)
        g0 = max(g0, math.dist(a, b))
        na, nb = _face_frame(fa, a)[0], _face_frame(fb, b)[0]
        g1 = max(g1, math.degrees(math.acos(max(-1.0, min(1.0, abs(_dot(na, nb)))))))
    return {"g0_mm": g0, "g1_deg": g1}
