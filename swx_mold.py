"""swx_mold - mold-tools helpers for the swx SOLIDWORKS library.

    from swx import *
    from swx_mold import *

Units as in swx: mm, degrees, grams, mm^3 (densities g/cm^3; LB_IN3 converts lb/in^3).
Read modules/mold-tools.md first: workflow, the conventions that were measured (not guessed),
which named mold features work through the API and which are emulated, and the dead ends.
Every helper here was run against SOLIDWORKS 2025 (tests/test_mold.py).
"""
import math
import os
import time

from swx import *          # noqa: F401,F403
from swx import _feat

LB_IN3 = 453.59237 / 16.387064          # 1 lb/in^3 in g/cm^3  (0.27818 lb/in^3 * LB_IN3 = 7.700 g/cm^3)
IN = 25.4                               # mm per inch
IN2 = 645.16                            # mm^2 per in^2
IN3 = 16387.064                         # mm^3 per in^3
LB = 453.59237                          # g per lb

BODY_ADD, BODY_CUT, BODY_COMMON = 15903, 15902, 15901          # swBodyOperationType_e
PARTING_KIND = {"tangent": 0, "normal": 1, "perpendicular": 2}  # creator argument (feature data reads 0/1/4)
SCALE_ABOUT = {"centroid": 0, "origin": 1}                      # swScaleType_e; a coordinate system name -> 2
PATCH = {"none": 0, "contact": 1, "tangent": 2}                 # swShutOffSurfacePatchType_e
DRAFT_CLASSES = ("positive", "negative", "requires_draft", "straddle")
_EPS = 1e-7                                                     # |n.d| below this is "vertical"


# ---------------------------------------------------------------- small maths
def _dot(a, b): return a[0] * b[0] + a[1] * b[1] + a[2] * b[2]
def _len(a): return math.sqrt(_dot(a, a))


def _unit(a):
    L = _len(a)
    if L < 1e-12:
        raise SwxError("zero-length direction")
    return (a[0] / L, a[1] / L, a[2] / L)


def pull_vector(doc, pull):
    """Unit pull direction from: an (x, y, z) tuple; a reference-plane name ('Top Plane' -> its
    normal, (0, 1, 0)); a planar face dict from faces() or IFace2 (its outward normal)."""
    if isinstance(pull, str):
        return _unit(plane_info(doc, pull)[1])
    if isinstance(pull, dict):
        if pull.get("type") != "plane":
            raise SwxError("pull direction face must be planar")
        return _unit(pull["normal"])
    if isinstance(pull, (tuple, list)):
        return _unit(tuple(float(v) for v in pull))
    return _unit(tuple(cast(pull, "IFace2").Normal))


def _select_dir(doc, pull, mark, append=False):
    """Select a plane name / face dict / face object as a direction reference."""
    if isinstance(pull, str):
        select(doc, pull, "PLANE", append=append, mark=mark)
    else:
        select_obj(doc, pull["obj"] if isinstance(pull, dict) else pull, append=append, mark=mark)


def _obj(x):
    return x["obj"] if isinstance(x, dict) else x


def dismiss_whats_wrong():
    """Close the non-modal "What's Wrong" window SOLIDWORKS opens when a feature fails (it does not
    block the API, but it piles up). Returns how many were closed."""
    import win32con
    import win32gui
    import win32process
    p = sw_process()
    hits = []
    if not p:
        return 0

    def each(h, _):
        if win32gui.IsWindowVisible(h) and win32process.GetWindowThreadProcessId(h)[1] == p[0] \
                and win32gui.GetClassName(h) == "#32770" and win32gui.GetWindowText(h) == "What's Wrong":
            hits.append(h)
        return True

    win32gui.EnumWindows(each, None)
    for h in hits:
        win32gui.PostMessage(h, win32con.WM_CLOSE, 0, 0)
    return len(hits)


def _last_is(doc, f):
    """True when feature f is really in the tree. Mold creators return a feature object even when
    the feature fails and is thrown away at once (error code 1, 'What's Wrong')."""
    try:
        name = f.Name
    except Exception:
        return False
    return any(t[0] == name for t in feature_tree(doc)[-6:])


def _mold_feat(doc, f, what, hint=""):
    if f is None:
        dismiss_whats_wrong()
        raise SwxError("%s failed (no feature returned). %s" % (what, hint))
    f = cast(f, "IFeature")
    err = f.GetErrorCode2(0)
    code = err[0] if isinstance(err, tuple) else err
    if not _last_is(doc, f) or code:
        dismiss_whats_wrong()
        raise SwxError("%s failed: SOLIDWORKS created and discarded the feature (error code %s). %s" % (what, code, hint))
    return f


# ---------------------------------------------------------------- import
def import_part(path, save_as_path=None):
    """Import a Parasolid (.x_t/.x_b), STEP (.step/.stp), IGES or ACIS file as a new part document
    (one 'Imported1' feature per body, no link to the source file). Returns IModelDoc2.
    Units become MMGS for the swx helpers (geometry is unchanged). save_as_path saves it as .SLDPRT.
    Raises when the file does not load or has no solid body."""
    path = os.path.abspath(path)
    if not os.path.isfile(path):
        raise SwxError("no such file: %s" % path)
    r = app().LoadFile4(path, "r", None, 0)
    d, err = (r[0], r[1]) if isinstance(r, tuple) else (r, 0)
    if d is None:
        raise SwxError("LoadFile4 failed (swFileLoadError_e=%s) for %s" % (err, path))
    doc = cast(d, "IModelDoc2")
    if doc.GetType() != K.swDocPART:
        raise SwxError("%s imported as document type %s, not a part" % (path, doc.GetType()))
    set_units_mmgs(doc)
    if not bodies(doc):
        raise SwxError("%s imported without a solid body (surfaces only?) - see sheet_bodies(doc)" % path)
    if save_as_path:
        save_as(doc, save_as_path)
    return doc


# ---------------------------------------------------------------- bodies
def sheet_bodies(doc, visible_only=False):
    """Surface (sheet) bodies of a part as typed IBody2 objects; .Name is e.g. 'Parting Line1[2]'."""
    return casts(cast(doc, "IPartDoc").GetBodies2(K.swSheetBody, visible_only) or [], "IBody2")


def body(doc, name):
    """Solid or surface body by its exact name."""
    for b in bodies(doc) + sheet_bodies(doc):
        if b.Name == name:
            return b
    raise SwxError("no body named %r (have %s)" % (name, [b.Name for b in bodies(doc) + sheet_bodies(doc)]))


def body_box(b):
    """Exact extents (lo, hi) in mm of one body along X, Y, Z (IBody2.GetBodyBox is loose by up
    to a few tenths of a mm on curved bodies; this uses GetExtremePoint and falls back to it)."""
    b = cast(b, "IBody2")
    try:
        lo, hi = [0.0] * 3, [0.0] * 3
        for i in range(3):
            for sgn in (1, -1):
                v = [0, 0, 0]
                v[i] = sgn
                r = b.GetExtremePoint(v[0], v[1], v[2], 0, 0, 0)
                if not r[0]:
                    raise ValueError
                (hi if sgn > 0 else lo)[i] = r[1 + i] * 1e3
        return tuple(lo), tuple(hi)
    except Exception:
        bx = b.GetBodyBox()
        return tuple(v * 1e3 for v in bx[0:3]), tuple(v * 1e3 for v in bx[3:6])


def body_props(b, density=1.0):
    """Mass properties of ONE body (solid; a sheet body gives area only): volume_mm3, mass_g for the
    given density in g/cm^3 (LB_IN3 * lb/in^3), area_mm2, com_mm, box (lo, hi) mm, faces."""
    b = cast(b, "IBody2")
    m = b.GetMassProperties(density * 1e3)
    area = sum(cast(f, "IFace2").GetArea() for f in (b.GetFaces() or [])) * 1e6
    lo, hi = body_box(b)
    return {"name": b.Name, "volume_mm3": m[3] * 1e9, "mass_g": m[5] * 1e3, "area_mm2": area,
            "com_mm": tuple(v * 1e3 for v in m[0:3]),
            "box": (lo, hi), "faces": b.GetFaceCount()}


def body_table(doc, density=1.0, sheets=False):
    """body_props of every solid body (and sheet bodies with sheets=True), largest first."""
    bs = bodies(doc) + (sheet_bodies(doc) if sheets else [])
    return sorted((body_props(b, density) for b in bs), key=lambda d: -d["volume_mm3"])


def faces_area(fs):
    """Total area in mm^2 of face dicts / IFace2 objects (divide by IN2 for in^2)."""
    return sum(cast(_obj(f), "IFace2").GetArea() for f in fs) * 1e6


def _select_bodies(doc, bs, mark=0, append=False):
    sm = cast(doc.SelectionManager, "ISelectionMgr")
    if not append:
        clear(doc)
    for b in bs:
        sd = cast(sm.CreateSelectData(), "ISelectData")
        sd.Mark = mark
        if not cast(b, "IBody2").Select2(True, sd):
            raise SwxError("could not select body %r" % cast(b, "IBody2").Name)


def delete_bodies(doc, bs, keep=False):
    """Body-Delete/Keep feature: delete the listed bodies (keep=True: keep them, delete the rest).
    bs: IBody2 objects or names. Verifies the solid+sheet body count afterwards."""
    bs = [body(doc, b) if isinstance(b, str) else cast(b, "IBody2") for b in bs]
    names = {b.Name for b in bs}
    before = [b.Name for b in bodies(doc) + sheet_bodies(doc)]
    _select_bodies(doc, bs)
    f = _feat(doc.FeatureManager.InsertDeleteBody2(keep), "delete/keep bodies")
    after = [b.Name for b in bodies(doc) + sheet_bodies(doc)]
    want = len(names) if keep else len(before) - len(names)
    if len(after) != want:
        raise SwxError("delete/keep bodies: %d bodies left, expected %d (%s)" % (len(after), want, after))
    return f


def keep_bodies(doc, bs):
    return delete_bodies(doc, bs, keep=True)


def combine(doc, op, main, tools):
    """Combine feature on bodies of a multibody part. op: 'subtract' (main minus tools), 'add'
    (main + tools), 'common'. Bodies are IBody2 objects or names. Returns the IFeature; raises
    when SOLIDWORKS refuses (bodies that only touch along an edge give a non-manifold result:
    see mold_void() for the fallback)."""
    code = {"subtract": BODY_CUT, "add": BODY_ADD, "common": BODY_COMMON}[op]
    g = lambda b: body(doc, b) if isinstance(b, str) else cast(b, "IBody2")
    main, tools = g(main), [g(t) for t in tools]
    n0 = len(bodies(doc))
    clear(doc)
    if code == BODY_CUT:
        _select_bodies(doc, [main], mark=1)
        _select_bodies(doc, tools, mark=2, append=True)
    else:
        _select_bodies(doc, [main] + tools, mark=2)
    f = doc.FeatureManager.InsertCombineFeature(code, None, EMPTY)
    f = _mold_feat(doc, f, "combine (%s)" % op, "Bodies must overlap or share a face; edge-only contact is refused.")
    if len(bodies(doc)) >= n0 and code != BODY_CUT:
        raise SwxError("combine (%s) did not reduce the body count (%d -> %d)" % (op, n0, len(bodies(doc))))
    return f


# ---------------------------------------------------------------- draft analysis
def _face_draft_range(f, d):
    """(min, max) of n.d over a face, n = outward normal. Planes exactly; curved faces from the
    display tessellation normals plus the face's vertices (enough to tell sign and extremes to
    about 0.1 deg; the +/-1e-7 band counts as exactly vertical)."""
    f = cast(f, "IFace2")
    s = cast(f.GetSurface(), "ISurface")
    if s.IsPlane():
        v = _dot(tuple(f.Normal), d)
        return v, v
    ns = f.GetTessNorms()
    if not ns:
        raise SwxError("face has no tessellation (rebuild / make the body visible first)")
    vals = [ns[i] * d[0] + ns[i + 1] * d[1] + ns[i + 2] * d[2] for i in range(0, len(ns), 3)]
    return min(vals), max(vals)


def draft_classify(doc, pull, angle_deg, bodies_=None):
    """Per-face draft classification for a pull direction (see pull_vector) and reference angle,
    computed from face normals. Draft angle of a point = asin(n . pull): +90 deg faces the pull
    direction, 0 is a wall parallel to it. Returns a list of dicts: obj, cls, amin, amax (deg),
    area. Classes (they reproduce SOLIDWORKS Draft Analysis with 'Face classification' on and
    'Find steep faces' off, and IPartingLineFeatureData.DraftAnalysis - compared in the tests):

      positive        no point has negative draft and the face reaches at least +angle
                      (a fillet running 0..90 deg is positive - SOLIDWORKS only separates such
                      'steep' faces when Find steep faces is ticked; key 'steep' is True for them)
      negative        the mirror image
      requires_draft  the whole face lies inside (-angle, +angle): vertical walls, shallow tapers
      straddle        the face has both positive and negative points (an unsplit full round)
    """
    d = pull_vector(doc, pull)
    sa = math.sin(math.radians(angle_deg))
    out = []
    for b in (bodies_ or bodies(doc)):
        for f in b.GetFaces():
            f = cast(f, "IFace2")
            lo, hi = _face_draft_range(f, d)
            if lo < -_EPS and hi > _EPS:
                cls = "straddle"
            elif hi >= sa - 1e-9 and lo >= -_EPS:
                cls = "positive"
            elif lo <= -sa + 1e-9 and hi <= _EPS:
                cls = "negative"
            else:
                cls = "requires_draft"
            steep = cls in ("positive", "negative") and min(abs(lo), abs(hi)) < sa - 1e-9
            out.append({"obj": f, "cls": cls, "steep": steep, "area": f.GetArea() * 1e6,
                        "amin": math.degrees(math.asin(max(-1.0, min(1.0, lo)))),
                        "amax": math.degrees(math.asin(max(-1.0, min(1.0, hi))))})
    return out


def draft_analysis(doc, pull, angle_deg, bodies_=None):
    """Face counts by class: {'positive': n, 'negative': n, 'requires_draft': n, 'straddle': n,
    'total': n, 'steep': n}. Reversing the pull direction swaps positive and negative. Counts are
    of FACES as they are now: splitting straddle faces (split_straddle / a parting line with
    'split faces') turns each straddle face into one positive and one negative face -
    when a count is asked for after a parting line was made, give both."""
    cl = draft_classify(doc, pull, angle_deg, bodies_)
    out = {k: sum(1 for c in cl if c["cls"] == k) for k in DRAFT_CLASSES}
    out["total"] = len(cl)
    out["steep"] = sum(1 for c in cl if c["steep"])
    return out


def draft_analysis_sw(doc, parting_line, angle_deg):
    """SOLIDWORKS' own draft-analysis face counts, through an existing Parting Line feature (the
    only API route that returns counts: IModelDoc2.MoldDraftAnalysis only colours the model).
    Uses the feature's pull direction. Same keys as draft_analysis()."""
    f = feature(doc, parting_line) if isinstance(parting_line, str) else parting_line
    d = cast(f.GetDefinition(), "IPartingLineFeatureData")
    if not d.AccessSelections(doc, None):
        raise SwxError("could not access the parting line selections")
    try:
        if not d.DraftAnalysis(math.radians(angle_deg)):
            raise SwxError("IPartingLineFeatureData.DraftAnalysis returned False")
        c = [d.GetFacesByTypeCount(i) for i in range(4)]     # 0 positive, 1 negative, 2 no draft, 3 straddle
    finally:
        d.ReleaseSelectionAccess()
    return {"positive": c[0], "negative": c[1], "requires_draft": c[2], "straddle": c[3], "total": sum(c)}


def undercut_check(doc, pull, samples=12):
    """Undercut analysis by ray casting. For each face, sample points are tested for visibility
    along +pull and -pull (a ray from just outside the face that hits the body is blocked).
    Returns a list of dicts: obj, cls, area. Classes as in SOLIDWORKS Undercut Analysis:
      none        visible from one side everywhere and never from neither: moulds in a 2-plate tool
      occluded    some sample is hidden from BOTH sides - a true undercut (needs a side core/lifter)
      straddle    visible from +pull at some points and only from -pull at others (unsplit round)
    Faces parallel to the pull (vertical walls) count as visible when either ray is free.
    Rays start 0.02 mm off the face, so a back-draft that closes less than 0.02 mm over the wall
    height is not seen - use draft_analysis for that.
    'dir' tells which side sees the face: '+', '-', '+-', or '' (no sample seen from either side).
    'hidden' is the fraction of the samples hidden from BOTH sides. Class 'occluded' is the
    cautious reading (ANY sample hidden, hidden > 0): it also flags a face that merely has a strip
    under an overhang. The SOLIDWORKS dialog's "Occluded undercut" count means "no point
    of the face can be seen from either side", i.e. the faces that
    are hidden completely: hidden == 1.0 (same as dir == ''); undercut_faces(..., full=True).
    Samples are tessellation vertices (a planar rectangle has only its corners): raise `samples`
    and look at 'hidden' before trusting a partly hidden face."""
    d = pull_vector(doc, pull)
    bs = bodies(doc)
    arr = obj_array([b for b in bs])
    out = []
    for b in bs:
        for f in b.GetFaces():
            f = cast(f, "IFace2")
            tri = f.GetTessTriangles(True) or ()
            nrm = f.GetTessNorms() or ()
            pts = []
            nv = len(tri) // 3                                           # tessellation vertices lie ON the face
            step = max(1, nv // samples)
            for t in range(0, nv, step):
                p = tri[3 * t:3 * t + 3]
                n = _unit(nrm[3 * t:3 * t + 3])
                pts.append([p[i] + n[i] * 2e-5 for i in range(3)])       # 20 micron outside the face (2 micron gives false hits)
            if not pts:
                continue
            base = [v for p in pts for v in p]
            up = doc.Extension.RayIntersections(arr, dbl_array(base), dbl_array(list(d) * len(pts)), 0, 1e-7, 1e-7, True)
            hit_up = _ray_hits(doc, len(pts), up)
            dn = doc.Extension.RayIntersections(arr, dbl_array(base), dbl_array([-v for v in d] * len(pts)), 0, 1e-7, 1e-7, True)
            hit_dn = _ray_hits(doc, len(pts), dn)
            vis_up = [not h for h in hit_up]
            vis_dn = [not h for h in hit_dn]
            if any((not a) and (not c) for a, c in zip(vis_up, vis_dn)):
                cls = "occluded"
            elif any(vis_up) and any((not a) and c for a, c in zip(vis_up, vis_dn)) and not all(vis_dn):
                cls = "straddle"
            else:
                cls = "none"
            side = ("+" if any(vis_up) else "") + ("-" if any(vis_dn) else "")
            both = sum(1 for a, c in zip(vis_up, vis_dn) if (not a) and (not c))
            out.append({"obj": f, "cls": cls, "dir": side, "area": f.GetArea() * 1e6,
                        "hidden": both / float(len(pts))})
    return out


def _ray_hits(doc, n, count):
    """Per-ray hit flags after RayIntersections (count = its return value)."""
    hits = [False] * n
    if not count:
        return hits
    pts = doc.GetRayIntersectionsPoints()
    # 9 doubles per hit: bodyIndex, rayIndex, intersection type, x, y, z, nx, ny, nz
    for i in range(0, len(pts), 9):
        r = int(round(pts[i + 1]))
        if 0 <= r < n:
            hits[r] = True
    return hits


def undercut_faces(doc, pull, samples=12, full=False):
    """Faces that are true undercuts (class 'occluded') for the pull direction. full=True keeps
    only the faces hidden from both sides at EVERY sample (SOLIDWORKS' "Occluded undercut")."""
    return [c for c in undercut_check(doc, pull, samples) if c["cls"] == "occluded" and (c["hidden"] == 1.0 or not full)]


# ---------------------------------------------------------------- scale
def scale_part(doc, factor, about="centroid", bodies_=None):
    """Scale feature (shrink allowance). factor: one number (uniform) or (fx, fy, fz).
    about: 'centroid', 'origin' or the name of a coordinate system. bodies_: bodies to scale in a
    multibody part (default all solid bodies). Verifies total volume = fx*fy*fz * original and
    raises otherwise. Shrink rate s means factor 1 + s (the usual convention: 'shrink 0.03 -> scale
    1.03'); a part 'after moulding' from a cavity is cavity * (1 - s) - see the module document."""
    uniform = not isinstance(factor, (tuple, list))
    fx, fy, fz = (factor, factor, factor) if uniform else factor
    v0 = sum(body_props(b)["volume_mm3"] for b in bodies(doc))
    clear(doc)
    typ = SCALE_ABOUT.get(about, 2)
    if typ == 2:
        select(doc, about, "COORDSYS", mark=0)
    sel = bodies_ or (bodies(doc) if len(bodies(doc)) > 1 else None)      # several bodies: they must be selected (mark 0)
    if sel:
        _select_bodies(doc, sel, mark=0, append=(typ == 2))
    scaled0 = sum(body_props(b)["volume_mm3"] for b in bodies_) if bodies_ else v0
    f = _feat(doc.FeatureManager.InsertScale(typ, uniform, fx, fy, fz), "scale")
    v1 = sum(body_props(b)["volume_mm3"] for b in bodies(doc))
    want = v0 - scaled0 + scaled0 * fx * fy * fz
    if abs(v1 - want) > 1e-6 * abs(want):
        raise SwxError("scale: volume %.6f mm^3, expected %.6f (factor product %.9f)" % (v1, want, fx * fy * fz))
    return f


# ---------------------------------------------------------------- draft features
def draft_neutral_plane(doc, neutral, faces_, angle_deg, flip=False, propagate=0):
    """Neutral-plane draft. neutral: plane name or planar face (dict/IFace2) - faces keep their
    size where they cross it; its normal is the pull direction. faces_: faces to draft.
    propagate: 0 none, 1 along tangent, 2 all faces, 3 inner faces, 4 outer faces.
    flip reverses which way the faces lean: check the volume change (returned as 'dv' in mm^3)."""
    v0 = sum(body_props(b)["volume_mm3"] for b in bodies(doc))
    clear(doc)
    _select_dir(doc, neutral, 1)
    for f in faces_:
        select_obj(doc, _obj(f), append=True, mark=2)
    f = doc.FeatureManager.InsertMultiFaceDraft(math.radians(angle_deg), flip, False, propagate, False, False)
    f = _mold_feat(doc, f, "neutral-plane draft")
    v1 = sum(body_props(b)["volume_mm3"] for b in bodies(doc))
    if abs(v1 - v0) < 1e-9 * abs(v0):
        raise SwxError("neutral-plane draft changed nothing")
    return {"feature": f, "dv": v1 - v0}


def _ekey(e):
    """Geometric key of an edge (end points + length, rounded to 0.1 micron) to find it again
    after a rebuild, when the old edge objects are dead."""
    e = cast(_obj(e), "IEdge")
    cp = e.GetCurveParams3()
    p1 = tuple(round(v, 7) for v in cp.StartPoint)
    p2 = tuple(round(v, 7) for v in cp.EndPoint)
    c = cast(e.GetCurve(), "ICurve")
    L = round(c.GetLength3(cp.UMinValue, cp.UMaxValue), 7)
    return tuple(sorted((p1, p2))) + (L,)


def _refind_edges(doc, keys):
    have = {}
    for b in bodies(doc):
        for e in casts(b.GetEdges(), "IEdge"):
            have[_ekey(e)] = e
    missing = [k for k in keys if k not in have]
    if missing:
        raise SwxError("%d edge(s) not found again after rebuild" % len(missing))
    return [have[k] for k in keys]


def _edge_target(e, d):
    """(index 0/1 of the adjacent face that runs along the pull d, its largest |draft angle| deg, the
    default face's |angle| deg, area of the target mm^2). Index 0 is the face SOLIDWORKS drafts by default."""
    fa = casts(cast(e, "IEdge").GetTwoAdjacentFaces2(), "IFace2")
    ang = []
    for f in fa:
        lo, hi = _face_draft_range(f, d)
        ang.append(math.degrees(math.asin(min(1.0, max(abs(lo), abs(hi))))))
    if len(ang) < 2:
        raise SwxError("parting-line draft: an edge has only one face")
    i = 0 if ang[0] <= ang[1] + 1e-6 else 1
    return i, ang[i], ang[0], fa[i].GetArea() * 1e6


def draft_wall_dv(perimeter, depth, angle_deg, area_grows=True, corners="round", exterior_deg=()):
    """Closed form of the volume (mm^3) between a straight wall and the same wall drafted about its rim:
    perimeter * depth^2 / 2 * tan(angle) +/- c * depth^3 / 3 * tan(angle)^2, for a rim of the given
    perimeter (mm) in a plane normal to the pull and walls running `depth` mm along the pull.
    corners 'round': rim with rounded / tangent corners, c = pi (one full turn). 'sharp': corners given
    by their exterior angles in exterior_deg (default a rectangle, four of 90), c = sum(tan(ext / 2)).
    area_grows: the section gets larger away from the rim (an opening that widens: material removed).
    Use it as the check of a draft feature, or instead of it when SOLIDWORKS refuses or hangs."""
    t = math.tan(math.radians(angle_deg))
    c = math.pi if corners == "round" else sum(math.tan(math.radians(x) / 2) for x in (exterior_deg or (90,) * 4))
    return perimeter * t * depth ** 2 / 2.0 + (1 if area_grows else -1) * c * t * t * depth ** 3 / 3.0


def draft_parting_line(doc, pull, edges_, angle_deg, flip=False, time_limit=150.0):
    """Parting-line draft: the faces next to the selected edges are drafted about those edges
    (the edges stay where they are). pull: plane name or planar face giving the direction of pull.
    edges_: the parting-line edges (dicts from edges() or IEdge). flip reverses the pull direction,
    i.e. whether material is added or removed - returned 'dv' (mm^3) tells which happened; when
    the task does not say, build both and report both.

    Of the two faces at each edge the one that runs along the pull is drafted. SOLIDWORKS takes the
    other one by default when that is listed first, and asked to draft a big wall that stands across
    the pull it makes a wild solid (a slot rim in a wall tilted by 8 deg: 140 cm^3 instead of 12 mm^3). So this
    helper never offers such a wall at the wanted angle: it starts the feature on a safe edge, or on
    the wall AT ITS OWN ANGLE (which moves nothing), and then sets the edges, the 'Other Face' flags,
    the angle and the direction through the feature data. The volume change is compared with an
    estimate from the face areas. Runs inside fast_api(): without it a part with hundreds of edges took
    more than 5 minutes and looked hung. time_limit (s) is checked between attempts; a call that really
    hangs can only be ended from outside (sw_watchdog). Raises SwxError when no adjacent face runs along
    the pull (rim with an edge fillet) - then use draft_wall_dv().
    Returns {'feature', 'dv', 'other_face': [flags per edge], 'estimate'}."""
    with fast_api():               # re-finding edges on a part with hundreds of them takes a minute per call without it
        return _draft_parting_line(doc, pull, edges_, angle_deg, flip, time_limit)


def _draft_parting_line(doc, pull, edges_, angle_deg, flip, time_limit):
    import itertools
    t_end = time.time() + time_limit
    d = pull_vector(doc, pull)
    v0 = sum(body_props(b)["volume_mm3"] for b in bodies(doc))
    keys = [_ekey(e) for e in edges_]
    info, est = [], 0.0
    tan_ = math.tan(math.radians(angle_deg))
    for e in _refind_edges(doc, keys):
        i, a_t, a_def, area = _edge_target(e, d)
        if a_t > 45.0:
            raise SwxError("parting-line draft: neither face at one of the edges runs along the pull (best is %.1f deg "
                           "off; a filleted rim?) - use draft_wall_dv() for the volume" % a_t)
        cp = e.GetCurveParams3()
        ln = cast(e.GetCurve(), "ICurve").GetLength3(cp.UMinValue, cp.UMaxValue) * 1e3
        est += 0.5 * area * area / ln * tan_
        info.append((i, a_def))
    want_flags = [i == 1 for i, _ in info]
    fm = doc.FeatureManager

    def spent():
        if time.time() > t_end:
            raise SwxError("parting-line draft: time limit of %.0f s reached - use draft_wall_dv() for the volume" % time_limit)

    def create(ks, a_deg, rev):
        spent()
        clear(doc)
        _select_dir(doc, pull, 1)
        for e in _refind_edges(doc, ks):
            select_obj(doc, e, append=True, mark=4)
        f = fm.InsertMultiFaceDraft(math.radians(a_deg), rev, True, 0, False, False)
        if f is None:
            dismiss_whats_wrong()
            return None
        return cast(f, "IFeature")

    def change():
        return sum(body_props(b)["volume_mm3"] for b in bodies(doc)) - v0

    def plausible(dv):
        return 0.3 * est < abs(dv) < 3.0 * est

    def seeds():
        """features on an edge where the call is harmless: (feature) one at a time"""
        safe = [k for k, (i, _) in zip(keys, info) if i == 0]
        for k in safe:
            yield create([k], angle_deg, flip)
        # the wall itself, at the angle it already has
        for k, (i, a_def) in zip(keys, info):
            if i == 1 and 1.0 < a_def < 89.0:
                ed = _refind_edges(doc, [k])[0]
                cu = cast(ed.GetCurve(), "ICurve")
                if cu.IsLine():
                    for rev in (flip, not flip):
                        yield create([k], a_def, rev)
                    break
        # any other edge whose default face runs along the pull, small faces first
        oth = []
        for b_ in bodies(doc):
            for e in casts(b_.GetEdges(), "IEdge"):
                k = _ekey(e)
                if k in keys:
                    continue
                try:
                    i, _, a_def, area = _edge_target(e, d)
                except SwxError:
                    continue
                if a_def < 30.0:
                    oth.append((area, k))
        oth.sort(key=lambda t: t[0])
        for _, k in oth[:40]:
            yield create([k], angle_deg, flip)

    f, flags = None, [False] * len(keys)
    if not any(want_flags):
        f = create(keys, angle_deg, flip)
        if f is not None and (feature_errors(doc) or not plausible(change())):
            delete_feature(doc, f.Name)
            f = None
    if f is None:
        n = len(keys)
        combos = [want_flags, [not x for x in want_flags]] + [list(c) for c in itertools.product((True, False), repeat=min(n, 6)) if n <= 6]
        for f in seeds():
            if f is None:
                continue
            done = False
            for combo in combos:
                spent()
                dd = cast(f.GetDefinition(), "IDraftFeatureData2")
                if not dd.AccessSelections(doc, None):
                    raise SwxError("parting-line draft: no access to the feature selections")
                dd.PartingLines = obj_array(_refind_edges(doc, keys))
                dd.Angle = math.radians(angle_deg)
                dd.ReverseDirection = bool(flip)
                for j, fl in enumerate(combo):
                    dd.SetOtherFacesFlagAtIndex(j, fl)
                if f.ModifyDefinition(dd, doc, None) and not feature_errors(doc) and plausible(change()):
                    flags, done = list(combo), True
                    break
                dd.ReleaseSelectionAccess()
                dismiss_whats_wrong()
            if done:
                break
            delete_feature(doc, f.Name)
            f = None
            break                                   # the seed worked: another one changes nothing
        if f is None:
            raise SwxError("parting-line draft: SOLIDWORKS builds it with no edge / Other Face combination - "
                           "use draft_wall_dv() for the volume")
    d_ = cast(f.GetDefinition(), "IDraftFeatureData2")
    if d_.GetPartingLinesCount() != len(keys):
        raise SwxError("parting-line draft has %d edges, expected %d" % (d_.GetPartingLinesCount(), len(keys)))
    err = feature_errors(doc)
    if err:
        raise SwxError("parting-line draft left rebuild errors: %s" % err)
    return {"feature": f, "dv": change(), "other_face": flags, "estimate": est}


class sw_watchdog:
    """with sw_watchdog(120): risky_call()

    A COM call that hangs inside SOLIDWORKS never returns and no Python timeout reaches it. If the
    block is still running after `seconds`, this ENDS THE SOLIDWORKS PROCESS (by PID), the call fails
    and SwxError is raised. Everything unsaved is lost: only in a session you started, after save(),
    then connect() again. pid: another process to end instead (tests)."""
    def __init__(self, seconds, pid=None):
        self.seconds, self.pid, self.fired = seconds, pid, False

    def _kill(self):
        import subprocess
        self.fired = True
        subprocess.run(["taskkill", "/F", "/PID", str(self.pid)], capture_output=True)

    def __enter__(self):
        import threading
        if self.pid is None:
            p = sw_process()
            if p is None:
                raise SwxError("sw_watchdog: SOLIDWORKS is not running")
            self.pid = p[0]
        self._t = threading.Timer(self.seconds, self._kill)
        self._t.daemon = True
        self._t.start()
        return self

    def __exit__(self, et, ev, tb):
        self._t.cancel()
        if self.fired:
            raise SwxError("watchdog: no answer within %s s, SOLIDWORKS (PID %s) was ended - connect() again and re-open "
                           "the saved file" % (self.seconds, self.pid)) from ev
        return False


SLIVER_DEG = 0.25                       # a face that crosses the vertical by less than this is not worth splitting


def _straddles(c):
    """Is this draft_classify() entry a straddle face that really has two sides?"""
    return c["cls"] == "straddle" and min(-c["amin"], c["amax"]) > SLIVER_DEG


def split_straddle(doc, pull_plane, angle_deg=0.0):
    """Split every straddle face along its silhouette for the pull direction (Split Line,
    silhouette type) - what the Parting Line PropertyManager does with 'Split faces' at the
    +/- draft transition. pull_plane: a reference plane NAME or planar face (the split-line tool
    needs a selectable entity). Returns the number of faces split (0: nothing to do).

    Faces that cross the vertical by less than SLIVER_DEG (0.25 deg: a fillet face running from
    -0.08 to 84.9 deg, common after a rebuild of drafted parts) are left whole: their silhouette lies
    on the face's own edge and SOLIDWORKS cannot split there. draft_classify still reports them as
    'straddle' - as SOLIDWORKS does - and parting_edges() counts them with their dominant side."""
    cl = [c for c in draft_classify(doc, pull_plane, angle_deg) if _straddles(c)]
    if not cl:
        return 0
    n0 = sum(b.GetFaceCount() for b in bodies(doc))
    clear(doc)
    for c in cl:
        select_obj(doc, c["obj"], append=True, mark=1)
    _select_dir(doc, pull_plane, 2, append=True)
    doc.InsertSplitLineSil()
    n1 = sum(b.GetFaceCount() for b in bodies(doc))
    left = [c for c in draft_classify(doc, pull_plane, angle_deg) if _straddles(c)] if n1 > n0 else cl
    tried = 0
    while left and tried < len(left):                      # one bad face spoils the joint selection: singly
        n0 = sum(b.GetFaceCount() for b in bodies(doc))
        clear(doc)
        select_obj(doc, left[tried]["obj"], append=True, mark=1)
        _select_dir(doc, pull_plane, 2, append=True)
        doc.InsertSplitLineSil()
        if sum(b.GetFaceCount() for b in bodies(doc)) == n0:
            tried += 1
        left = [c for c in draft_classify(doc, pull_plane, angle_deg) if _straddles(c)]
    if left:
        raise SwxError("%d of %d straddle faces could not be split at the silhouette: %s" % (
            len(left), len(cl), [(round(c["amin"], 2), round(c["amax"], 2), round(c["area"], 2)) for c in left[:6]]))
    return len(cl)


def parting_edges(doc, pull, angle_deg=0.0, vertical="negative"):
    """Candidate parting-line edges: edges between a positive face and a negative face. Faces
    parallel to the pull (requires_draft) are put on the side named by `vertical` ('negative':
    the parting line runs along the TOP of vertical walls as seen along the pull; 'positive':
    along their bottom). Straddle faces must be split first (split_straddle). The result includes
    the rims of through openings on that side - filter them out (they belong to shut-off surfaces),
    e.g. keep the loop with the largest bounding box. Sliver straddles (see split_straddle) count with
    their dominant side. Returns IEdge objects."""
    cls = {}
    for c in draft_classify(doc, pull, angle_deg):
        k = c["cls"]
        if k == "straddle":
            if _straddles(c):
                raise SwxError("straddle faces present - run split_straddle() first")
            k = "positive" if c["amax"] > -c["amin"] else "negative"
        cls[_fid(c["obj"])] = (vertical if k == "requires_draft" else k)
    out = []
    for b in bodies(doc):
        for e in casts(b.GetEdges(), "IEdge"):
            fa = casts(e.GetTwoAdjacentFaces2(), "IFace2")
            if len(fa) == 2 and cls[_fid(fa[0])] != cls[_fid(fa[1])]:
                out.append(e)
    return out


def _fid(f):
    """A key that identifies a face within one query session."""
    f = cast(f, "IFace2")
    b = f.GetBox()
    return (round(f.GetArea(), 12),) + tuple(round(v, 9) for v in b)


def parting_line(doc, pull, edges_, flip=False, need_separable=False):
    """Parting Line feature. pull: plane name or planar face (direction of pull, mark 1);
    edges_: the parting-line edges forming closed loop(s) (mark 4). flip reverses the pull.
    The feature also creates the 'Cavity Surface Bodies' / 'Core Surface Bodies' sheet bodies when
    the part separates. Returns {'feature', 'name', 'status', 'edges', 'sheets'} with status
    3 = complete and separable, 4 = complete but shut-off surfaces are needed, 2 = loop open,
    1 = redundant edges; raises on 1/2 (and on 4 with need_separable=True)."""
    clear(doc)
    _select_dir(doc, pull, 1)
    for e in edges_:
        select_obj(doc, _obj(e), append=True, mark=4)
    f = doc.FeatureManager.InsertMoldPartingLine(flip)
    f = _mold_feat(doc, f, "parting line", "It needs the pull direction (mark 1) AND at least one edge (mark 4).")
    d = cast(f.GetDefinition(), "IPartingLineFeatureData")
    st = d.Status()
    if st in (1, 2) or (need_separable and st != 3):
        raise SwxError("parting line %s has status %s (1 redundant edges, 2 open loop, 4 needs shut-off surfaces)" % (f.Name, st))
    return {"feature": f, "name": f.Name, "status": st, "edges": d.GetPartingLinesCount(),
            "sheets": [b.Name for b in sheet_bodies(doc)]}


# ---------------------------------------------------------------- shut-off surfaces
def inner_loops(face, flat=True):
    """Edges of the inner loops of a face (the rims of openings and the footprints of bosses on
    it): one list per loop, or one flat list with flat=True. face: dict from faces() or IFace2."""
    out = []
    for lp in casts(cast(_obj(face), "IFace2").GetLoops(), "ILoop2"):
        if not lp.IsOuter():
            out.append(casts(lp.GetEdges(), "IEdge"))
    return [e for lp in out for e in lp] if flat else out


def outer_loop(face):
    """Edges of the outer loop of a face (e.g. the rim of a tray's thickness face: its parting line)."""
    for lp in casts(cast(_obj(face), "IFace2").GetLoops(), "ILoop2"):
        if lp.IsOuter():
            return casts(lp.GetEdges(), "IEdge")
    raise SwxError("face has no outer loop")


def shut_off(doc, edges_=None, knit=True, patch="contact", no_fill=None):
    """Shut-Off Surface feature (needs a Parting Line feature first - without one the feature is
    created and discarded). edges_: the rim edges of every opening, all on the same side of the
    part (inner_loops(face) gives them for openings through one face). knit=True knits the
    patches into the cavity and core surface bodies; knit=False leaves one sheet body per patch.
    patch: 'contact' (flat/minimal patch), 'tangent', 'none'.
    Returns {'feature', 'name', 'loops', 'edges', 'status', 'area_mm2'}; status 2 = complete.
    area_mm2 is the total area of the patches (measured as the area the cavity surface body
    gained, or the patch bodies when not knitted).

    no_fill: edges (any one edge per loop is enough) of loops that must get NO patch from this
    feature. Use it for an opening whose rim does not lie in one plane (a hole across a step or a
    corner): the automatic contact patch there is a free-form filled surface - it can bulge far out
    of the part and its area is meaningless. Build those patches with planar_patches() and hand
    them to tooling_split(core_extra=, cavity_extra=). 'nonplanar' in the result lists the loop
    indices whose rim is not planar and that were filled anyway (a warning: look at the area);
    'unfilled' lists the loops left open."""
    before = {b.Name: body_props(b)["area_mm2"] for b in sheet_bodies(doc)}
    if not edges_:
        raise SwxError("shut_off needs the rim edges of the openings: the API does not auto-detect loops "
                       "(use inner_loops(face) on the face the openings break through)")
    clear(doc)
    for e in (edges_ or []):
        select_obj(doc, _obj(e), append=True, mark=0)
    f = doc.FeatureManager.InsertMoldShutOffSurface()
    f = _mold_feat(doc, f, "shut-off surface", "Create the parting line first; pass the rim edges of each opening.")
    d = cast(f.GetDefinition(), "IShutOffSurfaceFeatureData")
    skip = {_ekey(e) for e in (no_fill or [])}
    if not d.AccessSelections(doc, None):
        raise SwxError("could not access shut-off surface selections")
    unfilled, nonplanar = [], []
    for i in range(d.GetLoopCount()):
        les = casts(d.LoopEdges(i) or [], "IEdge")
        if skip and any(_ekey(e) in skip for e in les):
            unfilled.append(i)
        elif patch != "none" and not _edges_coplanar(les):
            nonplanar.append(i)
    if (not knit) or patch != "contact" or unfilled:
        d.Knit = bool(knit)
        d.SetAllPatchTypes(PATCH[patch])
        for i in unfilled:
            d.SetLoopPatchType(i, PATCH["none"])
        if not f.ModifyDefinition(d, doc, None):
            d.ReleaseSelectionAccess()
            raise SwxError("could not modify the shut-off surface (knit=%s, patch=%s)" % (knit, patch))
        d = cast(f.GetDefinition(), "IShutOffSurfaceFeatureData")
    else:
        d.ReleaseSelectionAccess()
    if skip and not unfilled:
        raise SwxError("shut_off: none of the no_fill edges belongs to a loop of the feature")
    loops, st = d.GetLoopCount(), d.Status()
    after = {b.Name: body_props(b) for b in sheet_bodies(doc)}
    mine = [p for n, p in after.items() if n.startswith(f.Name)]
    if d.Knit:
        # each of the two knitted bodies = one mould side + all patches; the part's own faces sum to its area
        part_area = sum(body_props(b)["area_mm2"] for b in bodies(doc))
        area = (sum(p["area_mm2"] for p in mine) - part_area) / 2.0 if len(mine) == 2 else None
    else:
        area = sum(p["area_mm2"] for p in mine if p["name"] not in before) / (2.0 if _patches_doubled(mine, loops) else 1.0)
    return {"feature": f, "name": f.Name, "loops": loops, "edges": d.GetEdgeCount(), "status": st,
            "area_mm2": area, "sheets": [p["name"] for p in mine], "unfilled": unfilled, "nonplanar": nonplanar}


def _edge_points(e, n=5):
    """A few points (metres) along an edge, end points included."""
    e = cast(_obj(e), "IEdge")
    cp = e.GetCurveParams3()
    c = cast(e.GetCurve(), "ICurve")
    out = []
    for k in range(n):
        u = cp.UMinValue + (cp.UMaxValue - cp.UMinValue) * k / (n - 1.0)
        out.append(tuple(c.Evaluate2(u, 0)[0:3]))
    return out


def _edges_coplanar(es, tol=1e-7):
    """True when all the edges lie in one plane (to tol metres)."""
    pts = [p for e in es for p in _edge_points(e)]
    p0 = pts[0]
    best, nrm = 0.0, None
    for a in pts:
        for b in pts:
            u = (a[0] - p0[0], a[1] - p0[1], a[2] - p0[2])
            v = (b[0] - p0[0], b[1] - p0[1], b[2] - p0[2])
            c = (u[1] * v[2] - u[2] * v[1], u[2] * v[0] - u[0] * v[2], u[0] * v[1] - u[1] * v[0])
            if _len(c) > best:
                best, nrm = _len(c), c
    if nrm is None or best < 1e-14:
        return True
    nrm = _unit(nrm)
    return all(abs(_dot((p[0] - p0[0], p[1] - p0[1], p[2] - p0[2]), nrm)) < tol for p in pts)


def planar_patches(doc, rim_edges, on_faces=None, copies=1):
    """Piecewise-planar patch for ONE opening whose rim runs over several planar faces (a window
    across a step line, a hole over a ramp edge): one planar surface per face, each continuing the
    face it closes, the pieces meeting along the straight line where the faces meet. This is what
    a toolmaker's shut-off looks like there; the Shut-Off feature's own contact patch on such a
    rim is a free-form surface (see shut_off(no_fill=...)).

    rim_edges: the edges of the rim loop (dicts / IEdge), all of them.
    on_faces: the faces the opening interrupts (dicts / IFace2). Default: for every rim edge the
    LARGER of its two faces (the wall of the opening is normally the smaller one) - pass the faces
    when that is not so.
    copies: how many surface bodies to make of every piece (2 when the pieces go to both
    tooling_split(core_extra=..., cavity_extra=...)).
    Each piece is built from a 3D sketch: the rim edges on that face converted, plus one straight
    closing line between the two free ends (so every face must hold ONE connected run of the rim).
    Returns {'pieces': [[body per copy] per face], 'areas': [mm^2 per face], 'area_mm2': total}."""
    es = [cast(_obj(e), "IEdge") for e in rim_edges]
    want = None if on_faces is None else {_fid(_obj(f)) for f in on_faces}
    groups = {}
    for e in es:
        fa = casts(e.GetTwoAdjacentFaces2(), "IFace2")
        if want is None:
            f = max(fa, key=lambda x: x.GetArea())
        else:
            hit = [x for x in fa if _fid(x) in want]
            if len(hit) != 1:
                raise SwxError("planar_patches: a rim edge touches %d of the on_faces (need exactly 1)" % len(hit))
            f = hit[0]
        if not cast(f.GetSurface(), "ISurface").IsPlane():
            raise SwxError("planar_patches: the face a rim edge lies on is not planar")
        groups.setdefault(_fid(f), []).append(_ekey(e))
    sm = doc.SketchManager
    pieces, areas = [], []
    for keys in groups.values():
        ges = _refind_edges(doc, keys)
        cnt = {}
        for e in ges:
            for v in (e.GetStartVertex(), e.GetEndVertex()):
                if v is None:
                    continue
                k = tuple(round(x, 9) for x in cast(v, "IVertex").GetPoint())
                cnt[k] = cnt.get(k, 0) + 1
        ends = [k for k, c in cnt.items() if c == 1]
        if len(ends) not in (0, 2):
            raise SwxError("planar_patches: the rim edges on one face form %d runs, expected one" % (len(ends) // 2))
        names0 = {t[0] for t in feature_tree(doc)}
        clear(doc)
        sm.Insert3DSketch(True)
        for e in ges:
            select_obj(doc, e, append=True, mark=0)
        ok = sm.SketchUseEdge3(False, False)
        if ok and ends:
            sm.AddToDB = True
            try:
                ok = sm.CreateLine(ends[0][0], ends[0][1], ends[0][2], ends[1][0], ends[1][1], ends[1][2]) is not None
            finally:
                sm.AddToDB = False
        sm.Insert3DSketch(True)
        clear(doc)
        new = [t[0] for t in feature_tree(doc) if t[0] not in names0 and t[1] == "3DProfileFeature"]
        if not ok or len(new) != 1:
            raise SwxError("planar_patches: could not build the 3D sketch of a patch piece")
        bs = [planar_surface(doc, new[0]) for _ in range(copies)]
        pieces.append(bs)
        areas.append(body_props(bs[0])["area_mm2"])
    return {"pieces": pieces, "areas": areas, "area_mm2": sum(areas)}


def _patches_doubled(mine, loops):
    """Not knitted: SOLIDWORKS keeps one patch copy for the cavity side and one for the core side."""
    return loops and len(mine) >= 2 * loops


# ---------------------------------------------------------------- parting surface
def parting_surface(doc, distance, kind="perpendicular", angle_deg=0.0, reverse_offset=None,
                    reverse_alignment=False, smooth=False, smooth_distance=0.0, knit=True):
    """Parting Surface feature radiating `distance` mm from the existing Parting Line.
    kind: 'perpendicular' to pull (the usual choice), 'tangent' to surface, 'normal' to surface.
    Make distance large enough to pass the mould block outline on every side (through the block
    corners too: from a rounded end the surface is a fan). Returns {'feature','name','body',
    'area_mm2','reverse_offset'}. Note: the creator takes 0/1/2 for tangent/normal/perpendicular
    although the help enum says perpendicular = 4 (4 is what IPartingSurfaceFeatureData.PartingType
    reads back).

    Which way the surface runs from the parting line depends on the sense of the edges: on some
    parts the default goes INTO the part (measured: a single circular parting edge gave a ring from
    d60 inward to d40 instead of outward to d80). reverse_offset=None (default) checks this and
    rebuilds the feature with the other sense when the surface does not leave the bounding box
    of the solid; pass True / False to force one sense (no check). The surface from a circular
    edge is a spline approximation: its area is low by about 0.03 % (2198.56 for an exact 2199.11)."""
    names0 = {b.Name for b in sheet_bodies(doc)}

    def make(rev):
        clear(doc)
        f = doc.FeatureManager.InsertMoldPartingSurface(PARTING_KIND[kind], reverse_alignment, rev,
                                                         distance / 1e3, math.radians(angle_deg), 2 if smooth else 1,
                                                         smooth_distance / 1e3, knit)
        f = _mold_feat(doc, f, "parting surface", "A Parting Line feature must exist; try a smaller distance if the fan self-intersects.")
        new = [b for b in sheet_bodies(doc) if b.Name not in names0]
        if not new:
            raise SwxError("parting surface made no surface body")
        return f, new

    def outside(new):
        lo, hi = [1e99] * 3, [-1e99] * 3
        for b in bodies(doc):
            blo, bhi = body_box(b)
            lo = [min(lo[i], blo[i]) for i in range(3)]
            hi = [max(hi[i], bhi[i]) for i in range(3)]
        tol = max(1e-3, 0.02 * distance)
        for b in new:
            slo, shi = body_box(b)
            if any(slo[i] < lo[i] - tol or shi[i] > hi[i] + tol for i in range(3)):
                return True
        return False

    rev = bool(reverse_offset)
    f, new = make(rev)
    if reverse_offset is None and bodies(doc) and not outside(new):
        delete_feature(doc, f.Name)
        rev = True
        f, new = make(rev)
        if not outside(new):
            raise SwxError("parting surface stays inside the part's bounding box with either offset sense")
    return {"feature": f, "name": f.Name, "body": new[0], "area_mm2": sum(body_props(b)["area_mm2"] for b in new),
            "reverse_offset": rev}


def mold_folders(doc):
    """{'cavity': [bodies], 'core': [bodies], 'parting': [bodies]} from the mould surface-body
    folders the Parting Line / Shut-Off / Parting Surface features fill."""
    out = {"cavity": [], "core": [], "parting": []}
    for f in features(doc):
        if f.GetTypeName2() == "MoldSrfBodyFolder":
            key = f.Name.split()[0].lower()
            bf = cast(f.GetSpecificFeature2(), "IBodyFolder")
            if key in out and bf is not None:
                out[key] = casts(bf.GetBodies() or [], "IBody2")
    return out


# ---------------------------------------------------------------- tooling split
def tooling_split(doc, sketch, depth1, depth2, interlock=False, interlock_angle_deg=0.0,
                  core_extra=None, cavity_extra=None, parting_extra=None):
    """Tooling Split feature: mould block from a closed sketch (name) on a plane perpendicular to
    the pull, cut into two solid bodies by the cavity / core / parting surface bodies.
    depth1 mm goes along the sketch plane's normal (+Y for a sketch on Top Plane), depth2 against
    it, both measured from the SKETCH PLANE (not from the parting surface).
    Needs: Parting Line (with its two surface bodies), Parting Surface reaching past the sketch
    outline, Shut-Off Surfaces when the part has through openings.
    Returns {'feature', 'name', 'dir1': body on the depth1 side, 'dir2': the other, 'part': the
    moulded part body}. Which one is 'cavity' is a naming matter (SOLIDWORKS calls the block on
    the positive pull side the cavity): pick by position. Verifies part + two blocks = full block.
    Selection marks (not in the help, found by trial): sketch 0, core surface 1, cavity surface 2,
    parting surface 4 - the helper selects them from the mould folders.
    core_extra / cavity_extra / parting_extra: further surface bodies (IBody2 / names) for the
    three selection boxes - hand-made shut-off patches (planar_patches(copies=2): one copy to
    each of core and cavity), an interlock or a hand-made parting surface. One body cannot be in
    two boxes."""
    fo = mold_folders(doc)
    if not (fo["cavity"] and fo["core"] and (fo["parting"] or parting_extra)):
        raise SwxError("tooling split needs cavity, core and parting surface bodies (have %s)" %
                       {k: [b.Name for b in v] for k, v in fo.items()})
    names0 = {b.Name for b in bodies(doc)}
    part0 = bodies(doc)
    vpart = sum(body_props(b)["volume_mm3"] for b in part0)
    clear(doc)
    select(doc, sketch, "SKETCH", mark=0)
    g = lambda lst: [body(doc, b) if isinstance(b, str) else cast(b, "IBody2") for b in (lst or [])]
    _select_bodies(doc, fo["core"] + g(core_extra), mark=1, append=True)
    _select_bodies(doc, fo["cavity"] + g(cavity_extra), mark=2, append=True)
    _select_bodies(doc, fo["parting"] + g(parting_extra), mark=4, append=True)
    f = doc.FeatureManager.InsertMoldCoreCavitySolids(depth1 / 1e3, depth2 / 1e3, interlock, math.radians(interlock_angle_deg))
    f = _mold_feat(doc, f, "tooling split", "Check: sketch closed and inside the parting surface outline; shut-off surfaces present for openings.")
    new = [b for b in bodies(doc) if b.Name not in names0]
    if len(new) != 2:
        raise SwxError("tooling split made %d new bodies, expected 2 (%s)" % (len(new), [b.Name for b in new]))
    n = pull_vector(doc, _sketch_normal(doc, sketch))
    new.sort(key=lambda b: -_dot(body_props(b)["com_mm"], n))
    vol = [body_props(b)["volume_mm3"] for b in new]
    return {"feature": f, "name": f.Name, "dir1": new[0], "dir2": new[1], "volumes": vol,
            "part_volume": vpart, "block_volume": vol[0] + vol[1] + vpart}


def _sketch_normal(doc, sketch):
    sk = cast(feature(doc, sketch).GetSpecificFeature2(), "ISketch")
    t = cast(cast(sk.ModelToSketchTransform, "IMathTransform").Inverse(), "IMathTransform").ArrayData
    return (t[6], t[7], t[8])


# ---------------------------------------------------------------- core (side core / lifter) - emulated
def side_core(doc, sketch, target, depth_along=None, depth_away=0.0, draft_deg=0.0, draft_outward=True,
              reverse=False):
    """Core feature equivalent (Insert > Molds > Core has no creator in the API - ICoreFeatureData
    is read-only access to an existing one). The bounding sketch is extruded from its plane,
    optionally drafted, and the target tooling body is divided into  target - prism  and
    target ^ prism  (the core).

    sketch: closed bounding sketch (name).  target: tooling body (IBody2 or name).
    depth_along: mm along the extraction direction, None = through all (to the end of the target).
    depth_away: mm the other way (0 = start at the sketch plane).
    The extraction direction is the sketch plane's normal; reverse=True flips it.
    draft_deg / draft_outward: taper of the prism; outward = the section GROWS with distance from
    the sketch plane (verified from the prism's end-face area).
    Returns {'core': body, 'rest': body, 'core_volume', 'rest_volume'}; verifies
    core + rest = target volume. The two results replace the target body (as imported bodies)."""
    tb = body(doc, target) if isinstance(target, str) else cast(target, "IBody2")
    tname = tb.Name
    vt = body_props(tb)["volume_mm3"]
    n = _unit(_sketch_normal(doc, sketch))
    if reverse:
        n = tuple(-v for v in n)
    # extent of the target along the extraction direction, from the sketch plane
    sk = cast(feature(doc, sketch).GetSpecificFeature2(), "ISketch")
    t = cast(cast(sk.ModelToSketchTransform, "IMathTransform").Inverse(), "IMathTransform").ArrayData
    org = (t[9] * 1e3, t[10] * 1e3, t[11] * 1e3)
    lo, hi = body_props(tb)["box"]
    corners = [(x, y, z) for x in (lo[0], hi[0]) for y in (lo[1], hi[1]) for z in (lo[2], hi[2])]
    reach = max(_dot((c[0] - org[0], c[1] - org[1], c[2] - org[2]), n) for c in corners)
    through = depth_along is None
    d1 = (reach + 1.0) if through else depth_along
    if d1 <= 0:
        raise SwxError("side core: the target body is not on the extraction side of the sketch plane (reverse=?)")
    names0 = {b.Name for b in bodies(doc)}
    prism = None
    for outward_flag in ((draft_outward, not draft_outward) if draft_deg else (draft_outward,)):
        clear(doc)
        select(doc, sketch, "SKETCH")
        f = doc.FeatureManager.FeatureExtrusion3(
            depth_away <= 0, False, reverse, K.swEndCondBlind, K.swEndCondBlind, d1 / 1e3, max(depth_away, 0) / 1e3,
            draft_deg != 0, draft_deg != 0, not outward_flag, not outward_flag, math.radians(draft_deg), math.radians(draft_deg),
            False, False, False, False, False, True, True, K.swStartSketchPlane, 0.0, False)
        f = _feat(f, "side-core prism extrude of %s" % sketch)
        new = [b for b in bodies(doc) if b.Name not in names0]
        if len(new) != 1:
            raise SwxError("side-core prism: expected one new body, got %d" % len(new))
        prism = new[0]
        if not draft_deg:
            break
        # check the taper really is outward/inward: end face at the far end against the one on the sketch plane
        far = near = 0.0
        for fc in prism.GetFaces():
            fc = cast(fc, "IFace2")
            if cast(fc.GetSurface(), "ISurface").IsPlane():
                c = _dot(tuple(fc.Normal), n)
                if c > 1 - 1e-9:
                    far += fc.GetArea()
                elif c < -1 + 1e-9:
                    near += fc.GetArea()
        if not (far and near):
            raise SwxError("side core: prism end faces not found")
        if (far > near) == bool(draft_outward):
            break
        delete_feature(doc, f.Name, with_sketch=False)
        prism = None
    if prism is None:
        raise SwxError("side core: could not get the requested draft direction")
    mod = cast(app().GetModeler(), "IModeler")
    tb = body(doc, tname)
    tcopy1, tcopy2 = cast(tb.Copy(), "IBody2"), cast(tb.Copy(), "IBody2")
    pc1, pc2 = cast(prism.Copy(), "IBody2"), cast(prism.Copy(), "IBody2")
    core, e1 = _op(tcopy1, BODY_COMMON, pc1)
    rest, e2 = _op(tcopy2, BODY_CUT, pc2)
    if e1 or e2 or not core or not rest:
        raise SwxError("side core Boolean failed (errors %s, %s; pieces %d, %d)" % (e1, e2, len(core), len(rest)))
    vc = sum(body_props(b)["volume_mm3"] for b in core)
    vr = sum(body_props(b)["volume_mm3"] for b in rest)
    if abs(vc + vr - vt) > 1e-6 * vt:
        raise SwxError("side core: core %.4f + rest %.4f != target %.4f mm^3" % (vc, vr, vt))
    delete_bodies(doc, [body(doc, tname), body(doc, prism.Name)])
    pd = cast(doc, "IPartDoc")
    made = []
    for group in (core, rest):
        names1 = {b.Name for b in bodies(doc)}
        for b in group:
            if pd.CreateFeatureFromBody3(b, False, 1) is None:
                raise SwxError("side core: could not turn a result body into a feature")
        made.append([b for b in bodies(doc) if b.Name not in names1])
    return {"core": made[0][0] if len(made[0]) == 1 else made[0], "rest": made[1][0] if len(made[1]) == 1 else made[1],
            "core_volume": vc, "rest_volume": vr}


def _section_area(b, org, n, dist):
    """Area (mm^2) of the cross-section of temp/real body b by the plane at `dist` mm from org along n,
    measured as the volume of a 2-micron slab / thickness."""
    mod = cast(app().GetModeler(), "IModeler")
    lo, hi = body_props(b)["box"]
    size = 4 * max(hi[i] - lo[i] for i in range(3)) + 10
    t = 2e-3
    c = [(org[i] + n[i] * (dist - t / 2)) / 1e3 for i in range(3)]
    slab = cast(mod.CreateBodyFromBox3(dbl_array(c + list(n) + [size / 1e3, size / 1e3, t / 1e3])), "IBody2")
    res, err = _op(cast(cast(b, "IBody2").Copy(), "IBody2"), BODY_COMMON, slab)
    return sum(body_props(x)["volume_mm3"] for x in res) / t


# ---------------------------------------------------------------- temporary-body Booleans
def _op(a, code, b):
    """a (op) b on temporary bodies. Returns ([result bodies], error code or 0)."""
    r = a.Operations2(code, b, 0)
    res, err = r if isinstance(r, tuple) else (r, 0)
    return casts(res or [], "IBody2"), (err or 0)


def temp_box(lo, hi):
    """Temporary box body from two corners in mm."""
    mod = cast(app().GetModeler(), "IModeler")
    return cast(mod.CreateBodyFromBox3(dbl_array([(lo[0] + hi[0]) / 2e3, (lo[1] + hi[1]) / 2e3, lo[2] / 1e3, 0, 0, 1,
                                                  (hi[0] - lo[0]) / 1e3, (hi[1] - lo[1]) / 1e3, (hi[2] - lo[2]) / 1e3])), "IBody2")


def component_bodies(asm, region=None):
    """{component name: [temporary copies of its solid bodies, in ASSEMBLY coordinates]} for every
    unsuppressed part component, those inside sub-assemblies included ("sub-1/part-1"); lightweight
    components are resolved first. The component transform is applied: a part file is not in assembly
    coordinates. region (lo, hi) mm: only components whose box reaches into it (fast on big moulds)."""
    cast(asm, "IAssemblyDoc").ResolveAllLightWeightComponents(False)
    out, off = {}, []
    for c in components(asm, top_only=False):
        n = c.Name2
        if c.GetSuppression2() == 0:
            off.append(n + "/")
            continue
        if any(n.startswith(x) for x in off) or c.GetPathName().lower().endswith(".sldasm"):
            continue
        if region is not None:
            g = c.GetBox(False, False)
            if g and any(g[i] * 1e3 >= region[1][i] or g[3 + i] * 1e3 <= region[0][i] for i in range(3)):
                continue
        lst = []
        for b in bodies(c):
            t = cast(b.Copy(), "IBody2")
            if not t.ApplyTransform(c.Transform2):
                raise SwxError("could not transform a body of %s" % n)
            lst.append(t)
        if lst or "/" not in n:
            out[n] = lst
    return out


def _gbox(b):
    """Loose bounding box (lo, hi) mm of a body: quick, only for 'can these two meet?'"""
    g = cast(b, "IBody2").GetBodyBox()
    return [v * 1e3 for v in g[:3]], [v * 1e3 for v in g[3:]]


def _apart(a, b, tol=1e-6):
    return any(a[0][i] >= b[1][i] - tol or b[0][i] >= a[1][i] - tol for i in range(3))


def _box_minus(lo, hi, tools, t_end=None):
    """Box lo..hi minus the (body, box) tools -> list of bodies, or None when some subtraction ends
    non-manifold in every order tried. A tool that fails is put back and tried again after the others."""
    near_ = [t for t in tools if not _apart(t[1], (lo, hi))]
    size = lambda t: -math.prod(t[1][1][i] - t[1][0][i] for i in range(3))
    for order in (near_, sorted(near_, key=size), near_[::-1]):
        cur, todo = [(temp_box(lo, hi), (list(lo), list(hi)))], list(order)
        while todo:
            left = []
            for t in todo:
                if t_end is not None and time.time() > t_end:
                    raise SwxError("time limit reached - pass a smaller region around the cavity or a larger time_limit")
                nxt, bad = [], False
                for b, bx in cur:
                    if _apart(bx, t[1]):
                        nxt.append((b, bx))
                        continue
                    r, e = _op(cast(b.Copy(), "IBody2"), BODY_CUT, cast(t[0].Copy(), "IBody2"))
                    if e:
                        bad = True
                        break
                    nxt += [(x, _gbox(x)) for x in r]
                if bad:
                    left.append(t)
                else:
                    cur = nxt
            if len(left) == len(todo):
                break
            todo = left
        if not todo:
            return [b for b, _ in cur]
    return None


def mold_void(asm, region=None, splits=("x", "y", "z"), time_limit=900.0, max_depth=4):
    """The empty space inside a closed mould assembly = what the plastic fills (plus pin clearances,
    vents, anything else left open). Works on temporary bodies: region box minus every component.

    region: (lo, hi) mm in assembly coordinates; default the bounding box of all components. ON A FULL
    MOULD (dozens of components) PASS ONE: the box of the cavity / core inserts, taken about 1 mm INSIDE
    their outer faces. Only components that reach into it are used, and the region walls then lie in solid
    steel instead of on insert faces - coincident faces are what makes the subtraction fail.
    Mould components touch along edges and tangent faces, and the plain subtraction then stops with a
    non-manifold error (547). A component that fails is tried again after the others; failing that, the
    region is cut in halves (up to max_depth times) along x, y or z and every part solved by itself -
    the pieces are joined again across the cut planes. time_limit in s.
    Returns a list of GROUPS, largest first; a group is one connected void:
        {'volume_mm3', 'box' (lo, hi), 'bodies': [temp IBody2], 'pieces': n, 'open'}
    The moulded part is normally the largest group that does not touch the region boundary; open
    channels to the outside (sprue, pin holes) and chamfer gaps are groups that do touch it
    ('open': True). Verify: sum of group volumes = region volume - sum(component volumes inside it)
    + overlaps between components (returned by void_check)."""
    import itertools
    t_end = time.time() + time_limit
    comps = component_bodies(asm, region)
    tools = [(b, _gbox(b)) for lst in comps.values() for b in lst]
    if region is None:
        region = (tuple(min(t[1][0][i] for t in tools) for i in range(3)), tuple(max(t[1][1][i] for t in tools) for i in range(3)))
    lo, hi = tuple(region[0]), tuple(region[1])
    cuts = []

    def solve(blo, bhi, depth):
        r = _box_minus(blo, bhi, tools, t_end)
        if r is not None:
            return r
        if depth >= max_depth:
            raise SwxError("mold_void: the subtraction ends non-manifold in every order, also in %d-fold halves (near %s..%s) - "
                           "pass a region around the cavity, 1 mm inside the insert faces" % (
                               2 ** depth, [round(v, 1) for v in blo], [round(v, 1) for v in bhi]))

        def halves(ax):
            i = "xyz".index(ax)
            mid = (blo[i] + bhi[i]) / 2.0
            a_hi, b_lo = list(bhi), list(blo)
            a_hi[i] = b_lo[i] = mid
            return i, mid, (tuple(blo), tuple(a_hi)), (tuple(b_lo), tuple(bhi))
        for ax in splits:
            i, mid, h1, h2 = halves(ax)
            pa = _box_minus(h1[0], h1[1], tools, t_end)
            pb = _box_minus(h2[0], h2[1], tools, t_end) if pa is not None else None
            if pb is not None:
                cuts.append((i, mid))
                return pa + pb
        i, mid, h1, h2 = halves(max(splits, key=lambda ax: bhi["xyz".index(ax)] - blo["xyz".index(ax)]))
        cuts.append((i, mid))
        return solve(h1[0], h1[1], depth + 1) + solve(h2[0], h2[1], depth + 1)

    pieces = solve(lo, hi, 0)
    # connect pieces across the cut planes
    info = [body_props(b) for b in pieces]
    parent = list(range(len(pieces)))

    def find(i):
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    for ax, mid in sorted(set(cuts)):
        below = [k for k, p in enumerate(info) if abs(p["box"][1][ax] - mid) < 1e-4]
        above = [k for k, p in enumerate(info) if abs(p["box"][0][ax] - mid) < 1e-4]
        for a, b in itertools.product(below, above):
            ba, bb = info[a]["box"], info[b]["box"]
            if find(a) == find(b) or any(ba[0][i] > bb[1][i] + 1e-4 or bb[0][i] > ba[1][i] + 1e-4 for i in range(3)):
                continue
            if _touch_on_plane(pieces[a], pieces[b], ax, 1e-6):
                parent[find(a)] = find(b)
    groups = {}
    for k in range(len(pieces)):
        groups.setdefault(find(k), []).append(k)
    out = []
    for ks in groups.values():
        glo = [min(info[k]["box"][0][i] for k in ks) for i in range(3)]
        ghi = [max(info[k]["box"][1][i] for k in ks) for i in range(3)]
        opn = any(glo[i] - lo[i] < 1e-4 or hi[i] - ghi[i] < 1e-4 for i in range(3))
        out.append({"volume_mm3": sum(info[k]["volume_mm3"] for k in ks), "box": (tuple(glo), tuple(ghi)),
                    "bodies": [pieces[k] for k in ks], "pieces": len(ks), "open": opn})
    out.sort(key=lambda g: -g["volume_mm3"])
    return out


def slab_volumes(bs, lo, hi, axis="y", cuts=8, min_slab=0.01):
    """Solid and free volume of the box lo..hi (mm), slab by slab along an axis: the way to the mass of a
    core or cavity insert when parting line / shut-off / tooling split refuse (free volume = box minus
    part = the steel around the part inside that box).

    bs: temporary or document bodies that do not overlap each other. cuts: number of equal slabs, or a
    list of coordinates between them (put cuts at levels where faces of the part lie). A slab whose
    subtraction ends non-manifold is halved until it works (min_slab mm).
    -> {'solid', 'free', 'slabs': [{'lo','hi','solid','free','pieces': [(volume, box)]}]}. 'pieces' are the
    separate free regions of a slab: material that belongs to the OTHER mould half (inside of a cup,
    pockets) shows up as its own piece - select by box and sum yourself."""
    i = "xyz".index(axis)
    tools = [(cast(cast(b, "IBody2").Copy(), "IBody2"),) for b in bs]
    tools = [(t[0], _gbox(t[0])) for t in tools]
    if isinstance(cuts, int):
        xs = [lo[i] + (hi[i] - lo[i]) * k / cuts for k in range(cuts + 1)]
    else:
        xs = [lo[i]] + sorted(x for x in cuts if lo[i] < x < hi[i]) + [hi[i]]
    todo, rows = list(zip(xs[:-1], xs[1:])), []
    while todo:
        a, b = todo.pop(0)
        slo, shi = list(lo), list(hi)
        slo[i], shi[i] = a, b
        r = _box_minus(slo, shi, tools)
        if r is None:
            if b - a < 2 * min_slab:
                raise SwxError("slab_volumes: slab %s %.4f..%.4f fails non-manifold - move the box walls off the part's faces" % (axis, a, b))
            todo[:0] = [(a, (a + b) / 2), ((a + b) / 2, b)]
            continue
        pc = [(q["volume_mm3"], q["box"]) for q in (body_props(x) for x in r)]
        free = sum(v for v, _ in pc)
        rows.append({"lo": a, "hi": b, "solid": math.prod(shi[k] - slo[k] for k in range(3)) - free, "free": free, "pieces": pc})
    return {"solid": sum(r["solid"] for r in rows), "free": sum(r["free"] for r in rows), "slabs": rows}


# ---------------------------------------------------------------- areas of loops without a surface
def _polyline(e, step):
    e = cast(e, "IEdge")
    cu = cast(e.GetCurve(), "ICurve")
    cp = list(e.GetCurveParams2())
    p = cu.GetTessPts(1e-9, step / 1e3, dbl_array(cp[0:3]), dbl_array(cp[3:6]))
    return [(p[k] * 1e3, p[k + 1] * 1e3, p[k + 2] * 1e3) for k in range(0, len(p), 3)]


def _chain(segs, tol=1e-3):
    """Order edge polylines end to end into closed loops -> [[(index, reversed)]]"""
    todo, out = [k for k, q in enumerate(segs) if len(q) > 1], []
    while todo:
        k = todo.pop(0)
        cur, first, last = [(k, False)], segs[k][0], segs[k][-1]
        while math.dist(first, last) > tol:
            best = min(((math.dist(last, segs[j][-1] if r else segs[j][0]), j, r) for j in todo for r in (False, True)), default=(9e9, 0, False))
            if best[0] > tol:
                raise SwxError("loop not closed: gap of %.4g mm" % best[0])
            todo.remove(best[1])
            cur.append(best[1:])
            last = segs[best[1]][0 if best[2] else -1]
        out.append(cur)
    return out


def loop_area(edges_, normal=(0.0, 1.0, 0.0), step=0.1):
    """Area (mm^2) enclosed by closed loop(s) of edges, seen along `normal` (projected on the plane
    normal to it), by integration along the edges: works where planar_surface refuses the loop and
    for rims that are not quite planar. Every edge is sampled about every `step` mm and at half of that,
    and extrapolated to infinitely fine sampling.
    -> {'area_mm2', 'error' (size of the last correction), 'loops': [{'area_mm2','perimeter','center'}]}"""
    n = _unit(normal)
    es = [cast(_obj(e), "IEdge") for e in edges_]
    coarse, fine = [_polyline(e, step) for e in es], [_polyline(e, step / 2.0) for e in es]

    def integral(p, o):
        A, L, c = 0.0, 0.0, [0.0, 0.0, 0.0]
        for a, b in zip(p, p[1:]):
            u, v = [a[k] - o[k] for k in range(3)], [b[k] - o[k] for k in range(3)]
            x = 0.5 * _dot((u[1] * v[2] - u[2] * v[1], u[2] * v[0] - u[0] * v[2], u[0] * v[1] - u[1] * v[0]), n)
            A += x
            L += math.dist(a, b)
            c = [c[k] + x * (u[k] + v[k]) / 3.0 for k in range(3)]
        return A, L, c
    loops, err = [], 0.0
    for lp in _chain(fine):
        o = fine[lp[0][0]][0]
        A = L = 0.0
        c = [0.0, 0.0, 0.0]
        for k, rev in lp:
            (a1, l1, _), (a2, l2, c2) = integral(coarse[k], o), integral(fine[k], o)
            q = ((len(coarse[k]) - 1.0) / (len(fine[k]) - 1.0)) ** 2                # sampling error goes with 1 / count^2
            da, dl = ((a2 - a1) * q / (1 - q), (l2 - l1) * q / (1 - q)) if q < 0.9 else (0.0, 0.0)
            A += (a2 + da) * (-1 if rev else 1)
            L += l2 + dl
            err += abs(da)
            c = [c[j] + c2[j] * (-1 if rev else 1) for j in range(3)]
        loops.append({"area_mm2": abs(A), "perimeter": L, "center": tuple(o[j] + (c[j] / A if A else 0.0) for j in range(3))})
    return {"area_mm2": sum(q["area_mm2"] for q in loops), "error": err, "loops": loops}


def section_loops(bs, axis, level, step=0.1, side=1):
    """Loops of the cross-section of solid bodies at a coordinate (mm) along 'x' / 'y' / 'z':
    [{'outer', 'area_mm2', 'perimeter', 'center'}]. The inner loops are the openings (and pockets) at
    that level. At a level where the section jumps, side=1 looks at the material above, -1 below."""
    i = "xyz".index(axis)
    n = [0.0, 0.0, 0.0]
    n[i] = 1.0
    h = 0.01
    out = []
    for b in bs:
        lo, hi = body_box(b)
        slo, shi = [v - 1.0 for v in lo], [v + 1.0 for v in hi]
        slo[i], shi[i] = (level, level + h) if side > 0 else (level - h, level)
        got, _ = clip_bodies([b], slo, shi)                     # keep the list alive: its faces die with it
        for t in got:
            for f in casts(t.GetFaces(), "IFace2"):
                nn = f.Normal
                if nn and abs(abs(nn[i]) - 1) < 1e-9 and nn[i] * side < 0 and abs(f.GetBox()[i] * 1e3 - level) < h / 4:
                    for lp in casts(f.GetLoops(), "ILoop2"):
                        q = loop_area(casts(lp.GetEdges(), "IEdge"), n, step)["loops"][0]
                        out.append(dict(q, outer=bool(lp.IsOuter())))
    return out


def narrowest_openings(bs, axis, lo, hi, n=20, refine=3, step=0.1):
    """Every opening of a wall between two levels (mm along axis), measured where it is NARROWEST - the
    place where a shut-off patch goes. Sections at n + 1 levels, refined around the smallest.
    -> [{'area_mm2', 'level', 'center', 'through'}], through = seen at every level (False: a pocket,
    or an opening that joins the outside part of the way)."""
    found = []

    def scan(levels):
        for k, y in enumerate(levels):
            for q in section_loops(bs, axis, y, step, side=-1 if y >= hi - 1e-9 else 1):
                if q["outer"]:
                    continue
                hit = next((g for g in found if math.dist(g["center"][:], q["center"][:]) < max(1.0, 0.25 * math.sqrt(q["area_mm2"]))
                            + abs(g["level"] - y)), None)
                if hit is None:
                    hit = {"area_mm2": 9e99, "level": y, "center": q["center"], "seen": set()}
                    found.append(hit)
                hit["seen"].add(round(y, 9))
                if q["area_mm2"] < hit["area_mm2"] - 1e-9:
                    hit.update(area_mm2=q["area_mm2"], level=y, center=q["center"])
    first = [lo + (hi - lo) * k / n for k in range(n + 1)]
    scan(first)
    d = (hi - lo) / n
    for g in found:
        g["through"] = all(round(y, 9) in g["seen"] for y in first)
    for _ in range(refine):
        d /= 4.0
        for y0 in sorted(set(g["level"] for g in found)):
            scan([y for y in (y0 - 2 * d, y0 - d, y0 + d, y0 + 2 * d) if lo <= y <= hi])
    for g in found:
        del g["seen"]
    return sorted(found, key=lambda g: -g["area_mm2"])


def _touch_on_plane(a, b, ax, shift_m):
    """Do two bodies on opposite sides of a plane normal to axis ax share area on it? Tested by
    pushing a copy of `a` one micron across the plane (shift_m metres) and intersecting with b."""
    math_ = cast(app().GetMathUtility(), "IMathUtility")
    shift = [0.0, 0.0, 0.0]
    shift[ax] = shift_m
    xf = math_.CreateTransform(dbl_array([1, 0, 0, 0, 1, 0, 0, 0, 1] + shift + [1, 0, 0, 0]))
    ca = cast(cast(a, "IBody2").Copy(), "IBody2")
    ca.ApplyTransform(xf)
    res, err = _op(ca, BODY_COMMON, cast(cast(b, "IBody2").Copy(), "IBody2"))
    return err != 0 or sum(body_props(x)["volume_mm3"] for x in res) > 1e-9


def void_check(asm, groups, region=None):
    """Volume bookkeeping for mold_void (pass the same region): {'region', 'components', 'overlaps', 'voids', 'residual'}
    in mm^3, residual = region - components + overlaps - voids (should be ~0; a few mm^3 can hide
    in slivers thinner than the modeller tolerance)."""
    import itertools
    comps = component_bodies(asm, region)
    tools = [b for lst in comps.values() for b in lst]
    if region is None:
        lo, hi = [1e99] * 3, [-1e99] * 3
        for t in tools:
            bx = t.GetBodyBox()
            for i in range(3):
                lo[i] = min(lo[i], bx[i] * 1e3)
                hi[i] = max(hi[i], bx[3 + i] * 1e3)
        region = (lo, hi)
    lo, hi = region
    vr = (hi[0] - lo[0]) * (hi[1] - lo[1]) * (hi[2] - lo[2])
    vc = 0.0
    tools = [t for t in tools if not _apart(_gbox(t), (lo, hi))]
    for t in tools:
        r, e = _op(temp_box(lo, hi), BODY_COMMON, cast(t.Copy(), "IBody2"))
        vc += sum(body_props(x)["volume_mm3"] for x in r)
    ov = 0.0
    boxes = [_gbox(t) for t in tools]
    for (a, ga), (b, gb) in itertools.combinations(list(zip(tools, boxes)), 2):
        if _apart(ga, gb):
            continue
        r, e = _op(cast(a.Copy(), "IBody2"), BODY_COMMON, cast(b.Copy(), "IBody2"))
        if r:
            r, e = _op(temp_box(lo, hi), BODY_COMMON, r[0]) if len(r) == 1 else (clip_bodies(r, lo, hi)[0], 0)
        ov += sum(body_props(x)["volume_mm3"] for x in r)
    vv = sum(g["volume_mm3"] for g in groups)
    return {"region": vr, "components": vc, "overlaps": ov, "voids": vv, "residual": vr - vc + ov - vv}


def clip_bodies(bs, lo, hi):
    """Parts of temporary bodies inside the box lo..hi (mm): ([bodies], volume mm^3). Use it to cut
    flash / runners off a void group (keep the returned list referenced as long as you use faces or
    edges of its bodies: they raise "object disconnected" when the body is gone): clip to the box that holds the PART and take the flash as
    group volume - clipped volume (a film a few microns thick clipped on its own can come back
    empty)."""
    out = []
    for b in bs:
        r, e = _op(temp_box(lo, hi), BODY_COMMON, cast(cast(b, "IBody2").Copy(), "IBody2"))
        if e:
            raise SwxError("clip_bodies: Boolean error %s" % e)
        out += r
    return out, sum(body_props(x)["volume_mm3"] for x in out)


def part_from_bodies(bs, path=None):
    """New part document holding the given temporary bodies as imported solid bodies (one feature
    each). Returns the document. Use it to save a moulded part obtained from mold_void()."""
    doc = new_part()
    pd = cast(doc, "IPartDoc")
    for b in bs:
        if pd.CreateFeatureFromBody3(cast(cast(b, "IBody2").Copy(), "IBody2"), False, 1) is None:
            raise SwxError("could not create a feature from a temporary body")
    if len(bodies(doc)) != len(bs):
        raise SwxError("part_from_bodies: %d bodies in the part, expected %d" % (len(bodies(doc)), len(bs)))
    if path:
        save_as(doc, path)
    return doc


def molded_part_mass(volume_mm3, density, shrink=0.0, convention="cavity*(1-s)"):
    """Mass in g of a part moulded in a cavity of the given volume. density g/cm^3.
    convention: 'cavity*(1-s)' (linear scale 1 - s), 'cavity/(1+s)' (inverse of the 1 + s mould
    scale) or 'none'. Both readings differ by s^2 (3.6e-5 at 0.6 %): compute both when a result
    is needed to 4 significant figures."""
    k = {"cavity*(1-s)": (1.0 - shrink), "cavity/(1+s)": 1.0 / (1.0 + shrink), "none": 1.0}[convention]
    return volume_mm3 * k ** 3 * density / 1e3


# ---------------------------------------------------------------- assembly cavity feature
def cavity(asm, mold_comp, design_comps, scale_percent=0.0, about="centroid"):
    """Cavity feature (Insert > Molds > Cavity): edits `mold_comp` (IComponent2) in the context of
    the assembly and subtracts the design components from it, each enlarged by scale_percent
    (cavity = part * (1 + scale/100)) about its 'centroid' / 'origin'. Returns the volume removed
    from the mould part in mm^3 and leaves the assembly out of edit-in-context mode."""
    a = cast(asm, "IAssemblyDoc")
    if not asm.GetPathName():
        raise SwxError("cavity: save the assembly first (EditPart2 refuses an unsaved assembly)")
    v0 = sum(body_props(b)["volume_mm3"] for b in bodies(mold_comp))
    clear(asm)
    cast(mold_comp, "IComponent2").Select2(False, 0)
    r = a.EditPart2(True, False, 0)
    r = r[0] if isinstance(r, tuple) else r
    if r not in (0, 1):
        raise SwxError("cavity: EditPart2 on the mould component returned %s (%s)" % (r, {
            -1: "failure", -2: "assembly must be saved", -3: "component must be selected",
            -4: "component must be resolved", -5: "no write access to the component"}.get(r, "?")))
    try:
        clear(asm)
        for c in design_comps:
            cast(c, "IComponent2").Select2(True, 0)
        a.InsertCavity4(scale_percent, scale_percent, scale_percent, True, {"centroid": 0, "origin": 1}.get(about, 0), -1)
    finally:
        a.EditAssembly()
    asm.EditRebuild3()
    v1 = sum(body_props(b)["volume_mm3"] for b in bodies(mold_comp))
    if abs(v1 - v0) < 1e-9:
        dismiss_whats_wrong()
        raise SwxError("cavity feature removed nothing - is the design component inside the mould part?")
    return v0 - v1


def join_bodies_volume(asm, names=None):
    """Volume (mm^3) and temp body list of the union of assembly components (all, or those whose
    Name2 is in names) - the Join feature's result without creating a part."""
    comps = component_bodies(asm)
    bs = [b for n, lst in comps.items() if names is None or n in names for b in lst]
    cur = [cast(bs[0].Copy(), "IBody2")]
    for b in bs[1:]:
        merged = False
        for i, c in enumerate(cur):
            r, e = _op(cast(c.Copy(), "IBody2"), BODY_ADD, cast(b.Copy(), "IBody2"))
            if not e and len(r) == 1:
                cur[i] = r[0]
                merged = True
                break
        if not merged:
            cur.append(cast(b.Copy(), "IBody2"))
    return sum(body_props(x)["volume_mm3"] for x in cur), cur


# ---------------------------------------------------------------- surfaces
def planar_surface(doc, edges_):
    """Planar Surface from a closed loop of coplanar edges (dicts / IEdge) or a closed sketch name.
    Returns the new sheet body (IBody2); its area: body_props(b)['area_mm2']."""
    names0 = {b.Name for b in sheet_bodies(doc)}
    clear(doc)
    if isinstance(edges_, str):
        select(doc, edges_, "SKETCH", mark=1)
    else:
        for e in edges_:
            select_obj(doc, _obj(e), append=True, mark=1)
    if not doc.InsertPlanarRefSurface():
        raise SwxError("planar surface failed - the selection must be one closed planar loop")
    new = [b for b in sheet_bodies(doc) if b.Name not in names0]
    if len(new) != 1:
        raise SwxError("planar surface: %d new surface bodies" % len(new))
    return new[0]


def knit_flags(doc, f, try_solid, merge):
    """InsertSewRefSurface drops 'try to form solid' and 'merge entities' when its gap-filter
    argument is False (the feature data reads both back False and a closed knit stays a surface
    body). Set them on the feature and rebuild it; raises when they do not stick."""
    f = cast(f, "IFeature")
    d = cast(f.GetDefinition(), "ISurfaceKnitFeatureData")
    if d is None or (bool(d.UseTryToFormSolid) == bool(try_solid) and bool(d.UseMergeEntities) == bool(merge)):
        return
    d.AccessSelections(doc, None)
    d.UseTryToFormSolid = bool(try_solid)
    d.UseMergeEntities = bool(merge)
    if not f.ModifyDefinition(d, doc, None):
        d.ReleaseSelectionAccess()
        raise SwxError("knit: could not set try-to-form-solid / merge-entities on %s" % f.Name)
    d = cast(f.GetDefinition(), "ISurfaceKnitFeatureData")
    if bool(d.UseTryToFormSolid) != bool(try_solid):
        raise SwxError("knit: try-to-form-solid reads back %s" % d.UseTryToFormSolid)


def knit(doc, surfaces, try_solid=False, merge=True, tol=0.0025):
    """Knit Surface feature over sheet bodies (IBody2 / names). try_solid=True makes a solid when
    the result is closed. Returns {'feature', 'sheets': [names], 'solids': n}."""
    bs = [body(doc, b) if isinstance(b, str) else cast(b, "IBody2") for b in surfaces]
    n0 = len(sheet_bodies(doc))
    s0 = len(bodies(doc))
    _select_bodies(doc, bs, mark=1)
    f = doc.FeatureManager.InsertSewRefSurface(False, try_solid, merge, tol / 1e3, 0.0)
    f = _mold_feat(doc, f, "knit surface", "The surfaces must share edges within the tolerance.")
    knit_flags(doc, f, try_solid, merge)
    n1, s1 = len(sheet_bodies(doc)), len(bodies(doc))
    if n1 >= n0 and s1 == s0:
        raise SwxError("knit did not join anything (%d -> %d surface bodies)" % (n0, n1))
    return {"feature": f, "sheets": [b.Name for b in sheet_bodies(doc)], "solids": s1}


def ruled_surface(doc, edges_, distance, kind="perpendicular", direction=None, angle_deg=0.0, flip=False,
                  alternate_face=False, trim_and_knit=True):
    """Ruled Surface from edges. kind: 'perpendicular' to vector / 'tapered' to vector (direction =
    plane name or planar face, required), 'normal' or 'tangent' to the surface, 'sweep'.
    distance mm, measured ALONG THE RULING (for a tapered surface that must reach a plane h mm
    away along the vector, pass h / cos(angle)). Returns the new sheet body.
    Interlock surfaces around a parting line are 'tapered' with the pull direction and the
    interlock angle. (Creator type values are 0..4, one less than swRuledSurfaceType_e; edges take
    mark 4, or 6 for the alternate face; the vector mark 1.)

    Measured on SOLIDWORKS 2025 for 'tapered':
    - the creator ignores its Angle argument (the surface comes out at the dialog's last value,
      3 deg by default); the helper sets the angle through IRuledSurfaceFeatureData and reads it back;
    - the creator's two flip arguments change nothing. The surface runs along the direction
      reference's own sense: a plane NAME gives its +normal; to go the other way pass a planar
      FACE whose outward normal points there (e.g. the part's underside for 'down');
    - alternate_face switches between leaning inward and outward (getting narrower / wider with
      the distance). Which is which depends on the edge: check body_props(result)['box'] and
      rebuild with the other value if the surface leans the wrong way."""
    typ = {"tangent": 0, "normal": 1, "tapered": 2, "perpendicular": 3, "sweep": 4}[kind]
    names0 = {b.Name for b in sheet_bodies(doc)}
    clear(doc)
    if direction is not None:
        _select_dir(doc, direction, 1)
    for e in edges_:
        select_obj(doc, _obj(e), append=True, mark=6 if alternate_face else 4)
    f = doc.FeatureManager.InsertRuledSurfaceFromEdge2(typ, distance / 1e3, flip, flip, trim_and_knit,
                                                        math.radians(angle_deg), False, 0.0, 0.0, 0.0, False)
    new = [b for b in sheet_bodies(doc) if b.Name not in names0]
    if f is None or not new:
        dismiss_whats_wrong()
        raise SwxError("ruled surface failed (kind %s) - check the direction reference and flip" % kind)
    if kind == "tapered":
        f = cast(f, "IFeature")
        d = cast(f.GetDefinition(), "IRuledSurfaceFeatureData")
        if abs(d.Angle - math.radians(angle_deg)) > 1e-9:
            if not d.AccessSelections(doc, None):
                raise SwxError("ruled surface: no access to the feature data to set the taper angle")
            d.Angle = math.radians(angle_deg)
            if not f.ModifyDefinition(d, doc, None) or feature_errors(doc):
                d.ReleaseSelectionAccess()
                dismiss_whats_wrong()
                raise SwxError("ruled surface: could not set the taper angle to %s deg" % angle_deg)
            got = cast(f.GetDefinition(), "IRuledSurfaceFeatureData").Angle
            if abs(got - math.radians(angle_deg)) > 1e-9:
                raise SwxError("ruled surface: taper angle reads back %.4f deg, wanted %s" % (math.degrees(got), angle_deg))
            new = [b for b in sheet_bodies(doc) if b.Name not in names0]
    return new[0]


def cut_with_surface(doc, surface, flip=False):
    """Cut the solid with a surface body or plane name (Insert > Cut > With Surface). flip chooses
    the side removed. Returns volume removed in mm^3 (raises when nothing was cut)."""
    v0 = sum(body_props(b)["volume_mm3"] for b in bodies(doc))
    clear(doc)
    if isinstance(surface, str) and surface.endswith("Plane") or (isinstance(surface, str) and surface.startswith("Plane")):
        select(doc, surface, "PLANE")
    else:
        _select_bodies(doc, [body(doc, surface) if isinstance(surface, str) else surface])
    r = doc.FeatureManager.InsertCutSurface(flip, -1, False, True, EMPTY, 0)
    f = r[0] if isinstance(r, tuple) else r
    if f is None:
        raise SwxError("cut with surface failed (%r)" % (r,))
    v1 = sum(body_props(b)["volume_mm3"] for b in bodies(doc))
    if abs(v1 - v0) < 1e-9 * v0:
        raise SwxError("cut with surface removed nothing (the surface must pass right through the body)")
    return v0 - v1
