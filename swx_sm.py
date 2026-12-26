"""swx_sm - sheet-metal helpers for the swx SOLIDWORKS library.

    from swx import *
    from swx_sm import *

Units as in swx: mm, degrees, grams. Read modules/sheet-metal.md first: it has the workflow, the
length/position conventions that were measured (not guessed) and the API dead ends.
Every helper here was run against SOLIDWORKS 2025 (tests/test_sm.py).
"""
import math
import os

from swx import *          # noqa: F401,F403
from swx import _feat, _edge_desc

# ---------------------------------------------------------------- enums (swconst values, checked with swdoc.py --enum)
POSITIONS = {"material_inside": 1, "material_outside": 2, "bend_outside": 3, "bend_centerline": 4,
             "virtual_sharp": 5, "tangent": 6}
LENGTH_FROM = {"outer": 1, "inner": 2, "tangent": 3}          # swFlangeDimTypes_e
HEM_TYPES = {"open": 0, "closed": 1, "teardrop": 2, "rolled": 3, "double": 4}
# measured: 0 = Material Inside, 1 = Bend Outside (the help's swHemPositionTypes_e values 1/2 are wrong:
# 1 gives Bend Outside and 2 is refused)
HEM_POSITIONS = {"inside": 0, "outside": 1}
RELIEFS = {"rectangular": 1, "tear": 2, "obround": 3, "none": 4, "tear_bend": 5}
BA_TYPES = {1: "bend_table", 2: "k_factor", 3: "bend_allowance", 4: "bend_deduction", 5: "bend_calc_table",
            6: "gauge_table"}


# ---------------------------------------------------------------- small geometry pickers
def edge_near(doc, pt, tol=1e-3):
    """The one edge whose midpoint is `pt` (x, y, z mm) or, failing that, the one STRAIGHT edge
    that passes through `pt`. Raises if none or several match.
    Edge objects die at every rebuild; points survive, so the helpers below accept either.
    Prefer a point that only one edge can contain (not a corner)."""
    es = edges(doc)
    hits = [e for e in es if e.get("mid") and near(e["mid"], pt, tol)]
    if not hits:
        for e in es:
            if e.get("type") != "line":
                continue
            a, b = e["p1"], e["p2"]
            L = math.dist(a, b)
            if L < 1e-9:
                continue
            u = [(b[i] - a[i]) / L for i in range(3)]
            s_ = sum((pt[i] - a[i]) * u[i] for i in range(3))
            if -tol <= s_ <= L + tol and math.dist(pt, [a[i] + u[i] * s_ for i in range(3)]) <= tol:
                hits.append(e)
    if len(hits) != 1:
        raise SwxError("edge_near%r matched %d edges" % (tuple(pt), len(hits)))
    return hits[0]["obj"]


def face_near(doc, point, normal=None, tol=1e-3):
    """The planar face whose box contains `point` (mm) and, if given, whose normal is `normal`."""
    hits = []
    for f in faces(doc):
        if f["type"] != "plane":
            continue
        (a, b) = f["box"]
        if all(a[i] - tol <= point[i] <= b[i] + tol for i in range(3)) and (normal is None or near(f["normal"], normal, 1e-6)):
            hits.append(f)
    if len(hits) != 1:
        raise SwxError("face_near%r matched %d planar faces" % (tuple(point), len(hits)))
    return hits[0]["obj"]


def _mid(doc, e):
    if isinstance(e, (tuple, list)):
        return tuple(e)
    m = _edge_desc(cast(e, "IEdge")).get("mid")
    if m is None:
        raise SwxError("edge has no midpoint (not a line?) - pass a straight edge")
    return m


def _cba(doc, k_factor=None, bend_allowance=None, bend_deduction=None):
    """ICustomBendAllowance for a feature-level override, or None (= use the part's default)."""
    if k_factor is None and bend_allowance is None and bend_deduction is None:
        return None
    c = cast(doc.FeatureManager.CreateCustomBendAllowance(), "ICustomBendAllowance")
    if k_factor is not None:
        c.Type = 2; c.KFactor = k_factor
    elif bend_allowance is not None:
        c.Type = 3; c.BendAllowance = bend_allowance / 1e3
    else:
        c.Type = 4; c.BendDeduction = bend_deduction / 1e3
    return c


# ---------------------------------------------------------------- sheet-metal parameters
def sm_feature(doc):
    """The 'Sheet-Metal' definition feature (thickness, default radius, bend allowance) of the part."""
    for f in features(doc):
        if f.GetTypeName2() == "SheetMetal":
            return f
    raise SwxError("not a sheet-metal part (no Sheet-Metal feature)")


def sm_params(doc):
    """{'thickness', 'radius', 'ba_type', 'k_factor', 'bend_allowance', 'bend_deduction'} of the part (mm)."""
    d = cast(sm_feature(doc).GetDefinition(), "ISheetMetalFeatureData")
    c = cast(d.GetCustomBendAllowance(), "ICustomBendAllowance")
    return {"thickness": d.Thickness * 1e3, "radius": d.BendRadius * 1e3, "ba_type": BA_TYPES.get(c.Type, c.Type),
            "k_factor": c.KFactor, "bend_allowance": c.BendAllowance * 1e3, "bend_deduction": c.BendDeduction * 1e3}


def sm_folder_feature(doc):
    """The top-level 'Sheet-Metal' folder feature (type TemplateSheetMetal) that holds the part's
    DEFAULT sheet-metal parameters since SOLIDWORKS 2013, or None in files without one."""
    try:
        fold = doc.FeatureManager.GetSheetMetalFolder()
        if fold is None:
            return None
        return cast(cast(fold, "ISheetMetalFolder").GetFeature(), "IFeature")
    except Exception:
        return None


def set_sm_params(doc, thickness=None, radius=None, k_factor=None, bend_allowance=None, bend_deduction=None):
    """Change the part-level sheet-metal parameters and rebuild. Give at most one of k_factor /
    bend_allowance (mm, arc length of the neutral fibre per bend) / bend_deduction (mm).
    Thickness and radius change the folded geometry; the bend-allowance settings change only the
    flat pattern. Returns sm_params(doc) read back; raises if a value did not take.

    The values are written to the 'Sheet-Metal' FOLDER feature. Writing them to the body's
    'Sheet-Metal1' feature returns True and changes nothing (it follows the folder unless it
    overrides the defaults)."""
    want = {"thickness": thickness, "radius": radius, "k_factor": k_factor, "bend_allowance": bend_allowance,
            "bend_deduction": bend_deduction}
    for f in (sm_folder_feature(doc), sm_feature(doc)):
        if f is None:
            continue
        d = cast(f.GetDefinition(), "ISheetMetalFeatureData")
        if thickness is not None:
            d.Thickness = thickness / 1e3
        if radius is not None:
            d.BendRadius = radius / 1e3
        if k_factor is not None or bend_allowance is not None or bend_deduction is not None:
            c = cast(d.GetCustomBendAllowance(), "ICustomBendAllowance")
            if k_factor is not None:
                c.Type = 2; c.KFactor = k_factor
            elif bend_allowance is not None:
                c.Type = 3; c.BendAllowance = bend_allowance / 1e3
            else:
                c.Type = 4; c.BendDeduction = bend_deduction / 1e3
            d.SetCustomBendAllowance(c)
        f.ModifyDefinition(d, doc, None)
        doc.ForceRebuild3(False)
        got = sm_params(doc)
        if all(v is None or abs(got[k] - v) < 1e-9 for k, v in want.items()):
            return got
    raise SwxError("sheet-metal parameters did not take: wanted %r, part has %r" % (
        {k: v for k, v in want.items() if v is not None}, got))


# ---------------------------------------------------------------- base flange / tab
def base_flange(doc, sketch, thickness, radius, depth=None, flip_thickness=False, reverse=False, midplane=False,
                k_factor=None, bend_allowance=None, bend_deduction=None, relief="tear", relief_ratio=0.5,
                merge=False):
    """Base Flange/Tab from a sketch name.

    * CLOSED profile -> flat blank of that outline, `thickness` thick (depth ignored).
    * OPEN profile (lines only, sharp corners) -> the profile is extruded `depth` mm along the
      sketch normal (reverse=True flips, midplane=True centres it) and every corner becomes a bend
      of inside radius `radius`.
    The side the material is added on depends on the sketch direction: after the call compare
    bbox(doc) with the drawing's OUTSIDE dimensions and rebuild with flip_thickness toggled if it
    is `thickness` too big/small. For a CLOSED profile flip_thickness does nothing: `reverse`
    decides which side of the sketch plane the blank is on (measured: Top Plane sketch ->
    y -t..0 by default, y 0..t with reverse=True).
    merge=True: TAB - the closed sketch is drawn on a face of an existing sheet-metal body and
    the new material joins that body (thickness/radius arguments are ignored, the body's are
    used). With the default merge=False a sketch on an existing wall makes a SECOND sheet-metal
    body (extra Sheet-Metal feature, mass_props reads 0, flat pattern ignores it).
    The bend-allowance arguments set the part default (K-factor 0.5 when none is given)."""
    clear(doc)
    select(doc, sketch, "SKETCH")
    end = 6 if midplane else 0                         # swEndCondMidPlane / swEndCondBlind
    f = doc.FeatureManager.InsertSheetMetalBaseFlange2(
        thickness / 1e3, flip_thickness, radius / 1e3, (depth or 10.0) / 1e3, 0.0, reverse, end, 0, 1,
        _cba(doc, k_factor, bend_allowance, bend_deduction), False, RELIEFS[relief], 0.0001, 0.0001, relief_ratio,
        True, bool(merge), True, True)
    return _feat(f, "base flange of %s" % sketch)


# ---------------------------------------------------------------- edge flange
def edge_flange(doc, edge_list, length, angle_deg=90.0, position="material_inside", length_from="outer",
                gap=None, trim_side_bends=False, flip=False, radius=None, inset=(0.0, 0.0),
                k_factor=None, bend_allowance=None, bend_deduction=None, relief=None, relief_width=None,
                relief_depth=None, relief_ratio=None):
    """Edge Flange on one or several straight edges (one feature).

    relief: None = the part's default auto relief; 'rectangular' | 'obround' | 'tear' = custom
        relief for THIS flange, sized by relief_width / relief_depth (mm) or by relief_ratio
        (set after creation through IEdgeFlangeFeatureData: UseDefaultBendRelief=False,
        AutoReliefType, UseReliefRatio, ReliefWidth, ReliefDepth).
    radius: bend radius of THIS flange (mm; None = part default). It is applied through the
        feature definition (UseDefaultBendRadius=False + BendRadius), which is what takes;
        IOneBendFeatureData.BendRadius of the EdgeBend sub-feature does not. A per-flange bend
        allowance / K-factor goes in k_factor / bend_allowance / bend_deduction.

    edge_list: edge objects or edge MIDPOINTS (x, y, z) in mm. Pick, on the thickness face, the
        edge lying on the side the flange must rise towards (for a lip rising from the inside
        face of a wall, the edge shared with that inside face).
    length / length_from: 'outer' = from the outer virtual sharp (outside dimension), 'inner' =
        inner virtual sharp, 'tangent' = from the bend tangent line. Any angle: the three datums
        differ by t tan(angle/2) and r tan(angle/2) (see the module document for the flat-length
        arithmetic and where each `position` puts the bend).
    position: 'material_inside' keeps the overall outside size of the parent, 'material_outside',
        'bend_outside', 'virtual_sharp', 'tangent'.
    gap: with several edges, the gap between neighbouring flanges where they meet (mm). Between
        lips on walls joined by a bend the ends are mitred at 45 deg and the gap is the distance
        between the two mitre faces; on a flat blank the ends stay square and the gap is the
        diagonal distance between the two flanges' inner corners.
    trim_side_bends: remove the neighbouring bend material at the flange ends.
    inset=(a, b): shorten the flange profile by a / b mm at the start / end of each edge
        (start = the edge's first vertex: check which end got which). SOLIDWORKS adds its
        default bend relief at both sides of a partial flange, so a little more of the parent is
        removed than the flange width.
    radius=None uses the part default.

    How it works: the API wants one profile sketch per edge and takes the flange length from that
    sketch, not from the length argument. The sketch height is the length from the inner virtual
    sharp, computed here for the given angle; for a single full-width edge the length is also set
    through the feature definition. Check the flat length against hand arithmetic
    (module document, 'Edge flange at other angles') for anything unusual.
    """
    mids = [_mid(doc, e) for e in edge_list]
    p = sm_params(doc)
    t, r = p["thickness"], (radius if radius is not None else p["radius"])
    ang = math.radians(angle_deg)
    # the profile sketch height is the flange length from the INNER virtual sharp (measured at 45,
    # 90 and 135 degrees): outer sharp = inner + t tan(angle/2), bend tangent = inner - r tan(angle/2)
    th2 = math.tan(ang / 2.0)
    h = {"outer": length - t * th2, "inner": length, "tangent": length + r * th2}[length_from]
    if h <= 0:
        raise SwxError("flange length %.3f too short for thickness %.3f" % (length, t))
    sks = []
    es = [edge_near(doc, m) for m in mids]      # once: sketch insertion does not invalidate them
    for m, e in zip(mids, es):
        skf = doc.InsertSketchForEdgeFlange(e, ang, flip)
        if skf is None:
            raise SwxError("InsertSketchForEdgeFlange refused the edge at %r" % (m,))
        skf = cast(skf, "IFeature")
        clear(doc); skf.Select2(False, 0); doc.EditSketch()
        sk = cast(doc.SketchManager.ActiveSketch, "ISketch")
        select_obj(doc, e)
        doc.SketchManager.SketchUseEdge3(False, False)
        segs = sk.GetSketchSegments()
        if not segs:
            doc.SketchManager.InsertSketch(True)
            raise SwxError("could not convert the edge at %r into the flange sketch" % (m,))
        ln = cast(segs[0], "ISketchLine")
        a = cast(ln.GetStartPoint2(), "ISketchPoint"); b = cast(ln.GetEndPoint2(), "ISketchPoint")
        ax, ay, bx, by = a.X, a.Y, b.X, b.Y
        L = math.hypot(bx - ax, by - ay)
        ux, uy = (bx - ax) / L, (by - ay) / L
        if inset[0] or inset[1]:
            # a shortened profile: drop the converted edge, draw a closed rectangle instead
            clear(doc); cast(segs[0], "ISketchSegment").Select4(False, None); doc.EditDelete()
            ax, ay = ax + ux * inset[0] / 1e3, ay + uy * inset[0] / 1e3
            bx, by = bx - ux * inset[1] / 1e3, by - uy * inset[1] / 1e3
        sm = doc.SketchManager
        sm.AddToDB = True
        hh = h / 1e3
        if inset[0] or inset[1]:
            sm.CreateLine(ax, ay, 0, bx, by, 0)
        sm.CreateLine(ax, ay, 0, ax, ay + hh, 0)
        sm.CreateLine(ax, ay + hh, 0, bx, by + hh, 0)
        sm.CreateLine(bx, by + hh, 0, bx, by, 0)
        sm.AddToDB = False
        sm.InsertSketch(True)
        sks.append(skf.GetSpecificFeature2())
    opts = 128 | (1 if radius is None else 0) | (32 if trim_side_bends else 0) | (2 if flip else 0)
    f = doc.FeatureManager.InsertSheetMetalEdgeFlange2(
        obj_array(es), obj_array(sks), opts, ang, (radius or 0.0) / 1e3, POSITIONS[position], (h + t) / 1e3,
        RELIEFS["tear"], 0.5, 0.0, 0.0, LENGTH_FROM["outer"], _cba(doc, k_factor, bend_allowance, bend_deduction))
    f = _feat(f, "edge flange")
    if (gap is not None and len(mids) > 1) or (len(mids) == 1 and length_from != "tangent" and not (inset[0] or inset[1])) \
            or relief is not None or radius is not None:
        d = cast(f.GetDefinition(), "IEdgeFlangeFeatureData")
        if radius is not None:
            d.UseDefaultBendRadius = False
            d.BendRadius = radius / 1e3
        if relief is not None:
            d.UseDefaultBendRelief = False
            d.AutoReliefType = RELIEFS[relief]
            if relief_ratio is not None:
                d.UseReliefRatio = True
                d.ReliefRatio = relief_ratio
            elif relief_width is not None or relief_depth is not None:
                d.UseReliefRatio = False
                if relief_width is not None:
                    d.ReliefWidth = relief_width / 1e3
                if relief_depth is not None:
                    d.ReliefDepth = relief_depth / 1e3
        if gap is not None and len(mids) > 1:
            d.GapDistance = gap / 1e3
        if len(mids) == 1 and not (inset[0] or inset[1]) and length_from != "tangent":
            # ('tangent' is not accepted by the feature definition; the sketch height already
            #  gives it for 90 degrees)
            d.OffsetDimType = LENGTH_FROM[length_from]
            d.OffsetDistance = length / 1e3
        if not f.ModifyDefinition(d, doc, None):
            raise SwxError("edge flange was created but its gap/length/relief/radius could not be set")
    return f


# ---------------------------------------------------------------- miter flange
def miter_flange(doc, sketch, edge_list, gap=0.25, position="material_inside", trim_side_bends=False,
                 start_offset=0.0, end_offset=0.0, radius=None, k_factor=None, bend_allowance=None,
                 bend_deduction=None):
    """Miter Flange: sweeps the open profile `sketch` along the edges and mitres the corners.

    sketch: drawn on a plane NORMAL to the first edge at one of its ends (make it with
        offset_plane or a plane through the edge's end vertex), starting ON that edge. A single
        line gives a plain lip; line + line gives a return flange (corners get the bend radius).
    edge_list: the edges to follow (objects or midpoints), first the one the sketch starts on.
        They must form a chain of planar-face edges on ONE flat (e.g. the rim of a blank). Edges
        of faces separated by an existing bend are silently skipped - use edge_flange with
        several edges and `gap` there.
    gap: rip gap between the mitred flanges, mm. start/end_offset: shorten the first/last flange.
    Sketch line length h gives an outside height of h + thickness when it starts on the inner edge.
    """
    mids = [_mid(doc, e) for e in edge_list]
    clear(doc)
    select(doc, sketch, "SKETCH")
    for m in mids:
        select_obj(doc, edge_near(doc, m), append=True, mark=0)
    f = doc.FeatureManager.InsertSheetMetalMiterFlange(
        radius is None, (radius or 0.0) / 1e3, gap / 1e3, True, False, 0.5, 0.0, 0.0, RELIEFS["tear"],
        trim_side_bends, POSITIONS[position], start_offset / 1e3, end_offset / 1e3,
        _cba(doc, k_factor, bend_allowance, bend_deduction))
    return _feat(f, "miter flange of %s" % sketch)


# ---------------------------------------------------------------- hem
def hem(doc, edge_list, kind="closed", length=10.0, gap=1.0, angle_deg=225.0, radius=1.0, position="inside",
        reverse=False, miter_gap=0.25, k_factor=None, bend_allowance=None, bend_deduction=None):
    """Hem on one or more straight edges.

    kind: 'closed' (length; SOLIDWORKS leaves a 0.1 mm slit, inside radius 0.05), 'open' (length,
        gap; inside radius gap/2), 'teardrop' (angle_deg, radius), 'rolled' (angle_deg, radius).
        'double' is refused by the API (returns no feature): make it as two hems, the second on
        the free edge of the first.
    position: 'inside' = Material Inside (the hem's outer bend is flush with the old edge: the
        overall size does not change), 'outside' = Bend Outside (the bend is added beyond it).
    The hem folds towards the side of the selected edge: on the thickness face pick the edge on
    the side the hem must end up on (reverse=True did nothing in testing). Check with bbox/faces.
    length is measured from the outermost point of the hem bend to the hem's free end
    (flat part = length - gap/2 - thickness for an open hem).
    The hem spans the whole edge (minus a 0.1 mm tear relief where it meets neighbouring
    material). A hem narrower than its edge ("Edit Hem Width") cannot be made by editing the
    hem's sketch through the API (the feature fails) - use hem_partial().
    """
    mids = [_mid(doc, e) for e in edge_list]
    clear(doc)
    for i, m in enumerate(mids):
        select_obj(doc, edge_near(doc, m), append=i > 0, mark=0)
    f = doc.FeatureManager.InsertSheetMetalHem2(
        HEM_TYPES[kind], HEM_POSITIONS[position], reverse, length / 1e3, gap / 1e3,
        math.radians(angle_deg), radius / 1e3, miter_gap / 1e3,
        _cba(doc, k_factor, bend_allowance, bend_deduction), True, RELIEFS["tear"], 0, False, 0.5, 0.0, 0.0)
    return _feat(f, "hem")


def hem_partial(doc, edge, inset, outer_face, kind="open", length=10.0, gap=1.0, **kw):
    """Material-inside hem that is shorter than its edge by inset=(a, b) mm at the two ends -
    what "Edit Hem Width" does in the user interface, which the API cannot do.

    Workaround (exact geometry): cut a notch of depth (gap/2 + thickness) [open hem] or
    (thickness) [closed hem] across the hem's width in the edge, then put a Bend-Outside hem on
    the notch floor: its bend ends flush with the original edge, the un-hemmed ends of the edge
    stay at full height. The hem comes out 0.1 mm short of the notch at each end (tear relief),
    so the notch is made 0.1 mm wider: the hem ends exactly at `inset`.

    edge: the edge (object or midpoint) on the side the hem folds to; outer_face: the planar
    face of the wall on the opposite side (the notch is sketched on it). Returns the hem feature.
    """
    if kind not in ("open", "closed"):
        raise SwxError("hem_partial supports open and closed hems")
    m = _mid(doc, edge)
    t = sm_params(doc)["thickness"]
    ro = (gap / 2.0 if kind == "open" else 0.0) + t
    e = [x for x in edges(doc) if x.get("mid") and near(x["mid"], m)]
    if len(e) != 1:
        raise SwxError("hem_partial: edge at %r not found" % (m,))
    p1, p2 = e[0]["p1"], e[0]["p2"]
    L = math.dist(p1, p2)
    u = [(b - a) / L for a, b in zip(p1, p2)]
    fo = cast(outer_face, "IFace2")
    n = fo.Normal                                   # wall normal (outward)
    w = [u[1] * n[2] - u[2] * n[1], u[2] * n[0] - u[0] * n[2], u[0] * n[1] - u[1] * n[0]]   # in-wall, across the edge
    # which way is "into the wall" from the edge: towards the face's centre
    bx = fo.GetBox()
    c = [(bx[i] + bx[i + 3]) / 2 * 1e3 for i in range(3)]
    if sum((c[i] - m[i]) * w[i] for i in range(3)) < 0:
        w = [-v for v in w]
    rel = 0.1
    a0 = [p1[i] + u[i] * (inset[0] - rel) + w[i] * ro for i in range(3)]
    b0 = [p2[i] - u[i] * (inset[1] - rel) - w[i] * 1.0 for i in range(3)]
    sk = Sketch(doc, fo)
    a, b = sk.to_sketch(*a0), sk.to_sketch(*b0)
    # rectangle from two opposite corners, sides along u and w (the sketch axes may be rotated)
    c1 = sk.to_sketch(*[a0[i] + u[i] * (L - inset[0] - inset[1] + 2 * rel) for i in range(3)])
    c2 = sk.to_sketch(*[b0[i] - u[i] * (L - inset[0] - inset[1] + 2 * rel) for i in range(3)])
    sk.polyline([a, c1, b, c2])
    name = sk.close()
    v0 = mass_props(doc)["volume_mm3"]
    try:
        sm_cut(doc, name, depth=t, normal_cut=False)
    except SwxError:
        sm_cut(doc, name, depth=t, reverse=True, normal_cut=False)
    if v0 - mass_props(doc)["volume_mm3"] < 1e-6:
        raise SwxError("hem_partial: the notch removed nothing")
    floor_mid = tuple(m[i] + w[i] * ro + u[i] * (inset[0] - inset[1]) / 2.0 for i in range(3))
    return hem(doc, [floor_mid], kind=kind, length=length, gap=gap, position="outside", **kw)


# ---------------------------------------------------------------- cuts
def sm_cut(doc, sketch, depth=None, reverse=False, normal_cut=True, flip_side=False, both=False):
    """Cut-extrude in a sheet-metal part. depth=None cuts through all (both=True: both
    directions); a depth equal to the thickness is the usual 'link to thickness' cut.
    normal_cut=True keeps the cut walls normal to the sheet (matters when the sketch plane is not
    parallel to the wall). To cut across a bend: unfold(), sm_cut(), fold()."""
    clear(doc)
    select(doc, sketch, "SKETCH")
    through = depth is None
    t1 = K.swEndCondThroughAll if through else K.swEndCondBlind
    f = doc.FeatureManager.FeatureCut4(
        not both, flip_side, reverse, t1, t1 if both else K.swEndCondBlind, (depth or 0.0) / 1e3, 0.0,
        False, False, False, False, 0.0, 0.0, False, False, False, False, normal_cut, False, True, True, True, False,
        K.swStartSketchPlane, 0.0, False, normal_cut)
    return _feat(f, "sheet-metal cut of %s" % sketch)


# ---------------------------------------------------------------- flat pattern
def flat_pattern_feature(doc):
    """The Flat-Pattern feature (first one; multi-body parts have one per body)."""
    for f in features(doc):
        if f.GetTypeName2() == "FlatPattern":
            return f
    raise SwxError("no Flat-Pattern feature - not a sheet-metal part")


def is_flat(doc):
    return not bool(flat_pattern_feature(doc).IsSuppressed2(K.swThisConfiguration, None)[0])


def flatten(doc, on=True):
    """Flatten (on=True: unsuppress the Flat-Pattern feature) or fold back (on=False).
    Raises if the flat pattern fails to build - a body that cannot be flattened (self-overlap,
    non-developable face) shows up here."""
    f = flat_pattern_feature(doc)
    clear(doc)
    f.Select2(False, 0)
    ok = doc.EditUnsuppress2() if on else doc.EditSuppress2()
    clear(doc)
    if is_flat(doc) != on:
        raise SwxError("flat pattern could not be %s (EditUnsuppress2/EditSuppress2 returned %r)"
                       % ("unsuppressed" if on else "suppressed", ok))
    errs = feature_errors(doc)
    if errs:
        raise SwxError("rebuild errors after flatten(%s): %r" % (on, errs))
    return True


def flat_info(doc, keep_flat=False):
    """Flatten, measure, fold back (unless keep_flat). Returns
      {'bbox': ((x0,y0,z0),(x1,y1,z1)), 'size': (dx, dy, dz) axis-aligned extents of the flat body,
       'area': area of one flat face (mm^2) = volume / thickness, 'volume', 'perimeter_outer' ...}
    plus 'bend_lines': [((x,y,z),(x,y,z)), ...] model-space end points of every bend line.
    The flat lies in the plane of the fixed face (normally the base flange's face), so two of
    the three extents are the blank size and the third is the thickness. The axis-aligned box is
    the minimal blank only when the part's edges are parallel to the model axes: compare with
    cut_list_props(doc)['Bounding Box Length'/'Width'] (SOLIDWORKS' own minimal box, 2 decimals)."""
    was = is_flat(doc)
    if not was:
        flatten(doc, True)
    try:
        bb = bbox(doc)
        mp = mass_props(doc)
        t = sm_params(doc)["thickness"]
        out = {"bbox": bb, "size": tuple(bb[1][i] - bb[0][i] for i in range(3)),
               "volume": mp["volume_mm3"], "area": mp["volume_mm3"] / t, "bend_lines": bend_lines(doc)}
    finally:
        if not was and not keep_flat:
            flatten(doc, False)
    return out


def bend_lines(doc):
    """End points (model mm) of the bend lines of the flat pattern, from its Bend-Lines sketch.
    Valid in the flattened state (call inside flat_info or after flatten(doc))."""
    fp = flat_pattern_feature(doc)
    out = []
    sub = fp.GetFirstSubFeature()
    while sub is not None:
        sub = cast(sub, "IFeature")
        if sub.GetTypeName2() == "ProfileFeature" and sub.Name.lower().startswith("bend-lines"):
            sk = cast(sub.GetSpecificFeature2(), "ISketch")
            xf = cast(sk.ModelToSketchTransform.Inverse(), "IMathTransform")
            mu = cast(app().GetMathUtility(), "IMathUtility")
            for s in sk.GetSketchSegments() or []:
                ln = cast(s, "ISketchLine")
                pts = []
                for p in (ln.GetStartPoint2(), ln.GetEndPoint2()):
                    p = cast(p, "ISketchPoint")
                    mp = cast(cast(mu.CreatePoint(dbl_array([p.X, p.Y, p.Z])), "IMathPoint").MultiplyTransform(xf), "IMathPoint")
                    pts.append(tuple(v * 1e3 for v in mp.ArrayData))
                out.append(tuple(pts))
        sub = sub.GetNextSubFeature()
    return out


# ---------------------------------------------------------------- cut list
def cut_list_props(doc, refresh=True):
    """Cut-list properties of the sheet-metal body as SOLIDWORKS reports them:
    {'Bounding Box Length', 'Bounding Box Width', 'Bounding Box Area', 'Bounding Box Area-Blank',
     'Sheet Metal Thickness', 'Cutting Length-Outer', 'Cutting Length-Inner', 'Cut Outs', 'Bends',
     'Bend Allowance', 'Bend Radius', 'Mass', 'MATERIAL', ...}; numbers are floats (mm, mm^2, g),
    rounded by SOLIDWORKS to the document's decimal places (2 by default).
    'Bounding Box Area' = Length x Width of the minimal rectangle around the flat pattern;
    'Bounding Box Area-Blank' = the flat pattern's own face area (cut-outs removed).
    Several bodies: returns the first cut-list folder; use cut_list_all(doc)."""
    return cut_list_all(doc, refresh)[0][1]


def cut_list_all(doc, refresh=True):
    """[(cut-list folder name, {property: value})] for every cut-list item."""
    if refresh:
        doc.ForceRebuild3(False)
    if refresh or not any(f.GetTypeName2() == "CutListFolder" for f in features(doc)):
        # after Convert to Sheet Metal (and in some provided parts) the cut-list items do not exist
        # until the top 'Cut list' (SolidBodyFolder) feature is updated
        for f in features(doc):
            if f.GetTypeName2() == "SolidBodyFolder":
                try:
                    cast(f.GetSpecificFeature2(), "IBodyFolder").UpdateCutList()
                except Exception:
                    pass
    out = []
    for f in features(doc):
        if f.GetTypeName2() != "CutListFolder":
            continue
        if refresh:
            try:
                cast(f.GetSpecificFeature2(), "IBodyFolder").UpdateCutList()
            except Exception:
                pass
        pm = cast(f.CustomPropertyManager, "ICustomPropertyManager")
        d = {}
        for n in pm.GetNames() or []:
            r = pm.Get6(n, False, "", "", False, False)
            v = r[2]
            try:
                v = float(v)
            except (TypeError, ValueError):
                pass
            d[n] = v
        out.append((f.Name, d))
    if not out:
        raise SwxError("no cut-list folder (not a sheet-metal/weldment part)")
    return out


# ---------------------------------------------------------------- sketched bend / jog
BEND_POS = {"centerline": 0, "material_inside": 1, "material_outside": 2, "bend_outside": 3}


def _face(doc, f):
    return face_near(doc, f) if isinstance(f, (tuple, list)) else f


def bend_features(doc):
    """Names of all bend features (BaseBend, EdgeBend, SketchBend, HemBend, SharpBend ...) in tree order."""
    return [f.Name for f in features(doc) if f.GetTypeName2() in ("OneBend", "SketchBend")]


def sketched_bend(doc, face, line, fixed_point, angle_deg=90.0, position="centerline", flip=False, radius=None,
                  k_factor=None, bend_allowance=None, bend_deduction=None):
    """Sketched Bend: fold a flat wall along a line drawn on it.

    face: planar face object (or a point on it) to sketch on; line: ((x,y,z),(x,y,z)) model mm,
    lying on that face and crossing the wall completely; fixed_point: a point of the face on
    the side that stays put. The other side swings TOWARDS the face's outward normal
    (flip=True: away from it) by angle_deg.
    position: where the bend sits relative to the line - 'centerline' (line = middle of the bend
    region), 'material_inside' (the bent wall's outer face ends up on the line: the overall size
    to the line is kept), 'material_outside', 'bend_outside'.
    The flat length is conserved (unlike an edge flange, nothing is added)."""
    face = _face(doc, face)
    sk = Sketch(doc, face)
    a, b = sk.to_sketch(*line[0]), sk.to_sketch(*line[1])
    sk.line(a[0], a[1], b[0], b[1])
    if not doc.Extension.SelectByID2("", "FACE", fixed_point[0] / 1e3, fixed_point[1] / 1e3, fixed_point[2] / 1e3,
                                     False, 0, None, 0):
        sk.close()
        raise SwxError("sketched_bend: fixed_point %r is not on a face" % (fixed_point,))
    f = doc.FeatureManager.InsertSheetMetal3dBend(math.radians(angle_deg), radius is None, (radius or 0.0) / 1e3,
                                                  flip, BEND_POS[position],
                                                  _cba(doc, k_factor, bend_allowance, bend_deduction))
    if f is None:
        sk.close()
    return _feat(f, "sketched bend")


def bend_allowance_of(doc, angle_deg=90.0, radius=None):
    """Developed length (mm) of one bend's neutral fibre under the part's current settings.
    K-factor: angle * (r + K t). Bend-allowance type: the stored value. Bend deduction:
    2 (r + t) tan(angle/2) - BD."""
    p = sm_params(doc)
    r = p["radius"] if radius is None else radius
    th = math.radians(angle_deg)
    if p["ba_type"] == "k_factor":
        return th * (r + p["k_factor"] * p["thickness"])
    if p["ba_type"] == "bend_allowance":
        return p["bend_allowance"]
    if p["ba_type"] == "bend_deduction":
        return 2 * (r + p["thickness"]) * math.tan(th / 2) - p["bend_deduction"]
    raise SwxError("bend allowance type %r is table-driven; measure the flat pattern instead" % (p["ba_type"],))


def jog(doc, face, line, fixed_point, offset, angle_deg=90.0, flip=False, radius=None):
    """Jog (a Z-step): two opposite bends that shift the far part of a wall parallel to itself.

    IModelDoc2.InsertSheetMetalJog does nothing through the API in SOLIDWORKS 2025 (every
    selection/enum combination was tried), so this builds the identical geometry from two
    sketched bends. It appears in the tree as two 'Sketched Bend' features, not as 'Jog'.

    face / line / fixed_point: as sketched_bend; the line is the CENTRE of the first bend.
    offset: distance (mm) between the fixed wall's plane and the shifted wall's plane, measured
        between the faces on the same side (the face you sketched on and its continuation).
        The step goes towards the face's outward normal (flip=True: the other way).
    angle_deg: jog angle (90 = square step). The material is conserved (flat length unchanged,
    like a jog without 'Fix projected length'); the shifted wall therefore ends short of where
    it was. Returns the two features.
    """
    p = sm_params(doc)
    t = p["thickness"]
    r = p["radius"] if radius is None else radius
    th = math.radians(angle_deg)
    rho = r + t / 2.0
    s = (offset - 2 * rho * (1 - math.cos(th))) / math.sin(th)        # straight web between the two bends
    if s < -1e-9:
        raise SwxError("jog offset %.3f is smaller than the two bends alone give (%.3f)"
                       % (offset, 2 * rho * (1 - math.cos(th))))
    d = max(s, 0.0) + bend_allowance_of(doc, angle_deg, radius)       # flat distance between the bend centre lines
    face = _face(doc, face)
    n = cast(face, "IFace2").Normal
    a, b = line
    L = math.dist(a, b)
    u = [(b[i] - a[i]) / L for i in range(3)]
    m = [u[1] * n[2] - u[2] * n[1], u[2] * n[0] - u[0] * n[2], u[0] * n[1] - u[1] * n[0]]   # in-face, normal to the line
    if sum((fixed_point[i] - a[i]) * m[i] for i in range(3)) > 0:
        m = [-v for v in m]                                            # m points to the moving side
    far = (tuple(a[i] + m[i] * d for i in range(3)), tuple(b[i] + m[i] * d for i in range(3)))
    point_on_face = tuple(fixed_point)
    # far bend first (back down), then the near one (up): both lines can be drawn on the flat wall
    f2 = sketched_bend(doc, face, far, point_on_face, angle_deg, "centerline", flip=not flip, radius=radius)
    f1 = sketched_bend(doc, face_near(doc, point_on_face, tuple(round(v, 9) for v in n)), line, point_on_face,
                       angle_deg, "centerline", flip=flip, radius=radius)
    return f1, f2


# ---------------------------------------------------------------- unfold / fold
def _fold_select(doc, fixed_face, bends):
    clear(doc)
    select_obj(doc, _face(doc, fixed_face), mark=1)
    names = bends if bends is not None else bend_features(doc)
    if not names:
        raise SwxError("no bend features to unfold/fold")
    for nme in names:
        if not feature(doc, nme).Select2(True, 4):
            raise SwxError("could not select bend %r" % nme)
    return names


def unfold(doc, fixed_face, bends=None):
    """Unfold feature: flatten the listed bends (names from bend_features(doc); None = all)
    about fixed_face (planar face object, or a point on it) so that a cut can cross a bend:
        unfold(doc, p) ; sm_cut(...) ; fold(doc, p)
    The fixed face must not belong to a wall that one of the bends moves. Returns the feature."""
    n0 = [f.Name for f in features(doc)]
    _fold_select(doc, fixed_face, bends)
    doc.InsertSheetMetalUnfold()
    clear(doc)
    new = [f for f in features(doc) if f.GetTypeName2() == "UnFold" and f.Name not in n0]
    if not new:
        raise SwxError("unfold failed - check the fixed face and the bend names")
    return new[-1]


def fold(doc, fixed_face, bends=None):
    """Fold feature: bend back what unfold() flattened (same arguments; face objects from
    before the unfold are dead - pass a point or a fresh face)."""
    n0 = [f.Name for f in features(doc)]
    _fold_select(doc, fixed_face, bends)
    doc.InsertSheetMetalFold()
    clear(doc)
    new = [f for f in features(doc) if f.GetTypeName2() == "Fold" and f.Name not in n0]
    if not new:
        raise SwxError("fold failed - check the fixed face and the bend names")
    return new[-1]


# ---------------------------------------------------------------- closed corner
def closed_corner(doc, extend_faces, match_faces, kind="butt", gap=0.1, overlap_ratio=1.0, open_bend_region=False):
    """Closed Corner between two flanges that meet at an open corner.

    extend_faces: the narrow planar END faces (thickness faces) of the flange(s) to extend,
    match_faces: the end face(s) of the neighbouring flange they must meet (objects or points;
    same count, paired in order). kind: 'butt' | 'overlap' | 'underlap'; gap mm;
    overlap_ratio 0..1 (overlap/underlap only). Check the result with the volume change
    (it must grow) and interferences are impossible by construction (gap > 0)."""
    ext = [_face(doc, f) for f in extend_faces]
    mat = [_face(doc, f) for f in match_faces]
    n0 = [f.Name for f in features(doc)]
    clear(doc)
    for i, f in enumerate(ext):
        select_obj(doc, f, append=i > 0, mark=1)
    for f in mat:
        select_obj(doc, f, append=True, mark=1073741824)
    doc.InsertSheetMetalClosedCorner()
    clear(doc)
    new = [f for f in features(doc) if f.GetTypeName2() == "CornerFeat" and f.Name not in n0]
    if not new:
        raise SwxError("closed corner failed - pick the flanges' end (thickness) faces")
    f = new[-1]
    d = cast(f.GetDefinition(), "IClosedCornerFeatureData")
    d.AccessSelections(doc, None)
    d.CornerType = {"butt": 1, "overlap": 2, "underlap": 3}[kind]
    d.GapDistance = gap / 1e3
    d.OverlapUnderlapRatio = overlap_ratio
    d.OpenBendRegion = open_bend_region
    if not f.ModifyDefinition(d, doc, None):
        d.ReleaseSelectionAccess()
        raise SwxError("closed corner created but its type/gap could not be set")
    return f


# ---------------------------------------------------------------- solid -> sheet metal
def convert_to_sheet_metal(doc, fixed_face, bend_edges, thickness, radius, gap=1.0, reverse_thickness=False,
                           rip_edges=(), keep_body=False, relief="tear", relief_ratio=0.5, overlap="open_butt",
                           overlap_ratio=0.5):
    """Convert to Sheet Metal: shell a solid into a sheet of `thickness`, with a bend of inside
    `radius` at each of bend_edges and rips (gap mm) where the remaining faces must open.
    fixed_face: planar face (object or point); bend_edges / rip_edges: objects or points.
    Edges not listed that must split are ripped automatically.
    relief / relief_ratio: auto relief ('rectangular' | 'tear' | 'obround').
    overlap: how ALL rips are made - 'open_butt' (default), 'overlap', 'underlap' - with
    overlap_ratio. It changes the FLAT pattern (and its bounding box), not just the corner:
    overlap='overlap' with relief='obround' and open butt can give different flats. Compute the
    variants when the drawing does not say, and report which one was used. On a plain open box (four bends, corner rips
    only) 'overlap' equals 'open_butt' and 'underlap' builds a different body but leaves a rebuild
    warning on the feature - check rebuild(doc). The API call returns False even
    when it works, so success is judged by the Convert-Solid feature appearing."""
    clear(doc)
    select_obj(doc, _face(doc, fixed_face), mark=0)
    for e in bend_edges:
        select_obj(doc, edge_near(doc, e) if isinstance(e, (tuple, list)) else e, append=True, mark=1)
    for e in rip_edges:
        select_obj(doc, edge_near(doc, e) if isinstance(e, (tuple, list)) else e, append=True, mark=2)
    n0 = [f.Name for f in features(doc)]
    doc.FeatureManager.InsertConvertToSheetMetal2(thickness / 1e3, reverse_thickness, False, radius / 1e3, gap / 1e3,
                                                  RELIEFS[relief], relief_ratio,
                                                  {"open_butt": 1, "overlap": 2, "underlap": 3}[overlap], overlap_ratio, keep_body)
    clear(doc)
    new = [f for f in features(doc) if f.GetTypeName2() == "SolidToSheetMetal" and f.Name not in n0]
    if not new:
        raise SwxError("convert to sheet metal failed - check the fixed face and bend edges")
    return new[-1]


def insert_bends(doc, fixed_face, radius, k_factor=0.5, auto_relief=True, relief_ratio=0.5):
    """Insert Bends: turn a constant-thickness (thin-walled, e.g. shelled or thin-extruded) solid
    with sharp or filleted corners into sheet metal. fixed_face: planar face (object or point).
    Sharp corners get an inside bend radius `radius`; the thickness is taken from the solid.
    Creates Sheet-Metal, Flatten-Bends and Process-Bends features; insert cuts that must show
    in the flat before Process-Bends (rollback)."""
    clear(doc)
    select_obj(doc, _face(doc, fixed_face))
    ok = cast(doc, "IPartDoc").InsertBends2(radius / 1e3, "", k_factor, -1, auto_relief, relief_ratio, True)
    clear(doc)
    if not ok:
        raise SwxError("insert bends failed - the body must have uniform thickness and the face must be planar")
    return sm_feature(doc)


# ---------------------------------------------------------------- gauge table
def gauge_tables():
    """Paths of the sample sheet-metal gauge tables shipped with SOLIDWORKS (Excel must be installed)."""
    import glob, os
    return sorted(glob.glob(os.path.join(SW_DIR, "lang", "english", "Sheet Metal Gauge Tables", "*.xls*")))


def base_flange_gauge(doc, sketch, table_path, gauge, radius=None, depth=10.0, flip_thickness=False, reverse=False):
    """Base flange whose thickness, allowed radii and bend allowance come from a gauge table.
    gauge: a thickness name from the table (e.g. 'Gauge 14'); radius: one of the table's radii
    for that gauge in mm (None = the first). Raises with the valid names/radii if they do not
    match. Read the result back with sm_params(doc) and cut_list_props(doc)['Sheet Metal Gauge']."""
    fm = doc.FeatureManager
    d = cast(fm.CreateDefinition(K.swFmBaseFlange), "IBaseFlangeFeatureData")
    d.D1OffsetDistance = depth / 1e3
    d.D1OffsetType = 1
    d.OffsetDirections = 1
    d.ReverseDirection = reverse
    d.ReverseThickness = flip_thickness
    d.UseGaugeTable = True
    d.GaugeTablePath = table_path
    names = d.GetTableThicknesses()
    if not names:
        raise SwxError("gauge table %r could not be read (is Excel installed?)" % table_path)
    if gauge not in names:
        raise SwxError("gauge %r not in table; available: %r" % (gauge, names))
    radii = [x * 1e3 for x in d.GetTableRadii(gauge)]
    d.ThicknessTableName = gauge
    if radius is None:
        radius = radii[0]
    hit = [x for x in radii if abs(x - radius) < 1e-6]
    if not hit:
        raise SwxError("radius %r not in table for %s; available (mm): %r" % (radius, gauge, radii))
    d.TableRadius = hit[0] / 1e3
    d.OverrideRadius = False
    d.OverrideThickness = False
    d.OverrideKFactor = False
    clear(doc)
    select(doc, sketch, "SKETCH")
    return _feat(fm.CreateFeature(d), "gauge-table base flange of %s" % sketch)


# ---------------------------------------------------------------- forming tools
def forming_tools(root=None):
    """Paths of the forming tools (.sldftp) of the design library, {relative name: path}."""
    import glob
    if root is None:
        cands = sorted(glob.glob(os.path.join(os.environ.get("ProgramData", r"C:\ProgramData"), "SOLIDWORKS", "*",
                                              "design library", "forming tools")))
        if not cands:
            return {}
        root = cands[-1]
    return {os.path.relpath(p, root): p for p in sorted(glob.glob(os.path.join(root, "**", "*.sldftp"), recursive=True))}


def form_tool(doc, sldftp_path, face, point, angle_deg=0.0, config="", link=False):
    """Insert ONE forming-tool instance (louver, lance, emboss, rib ... - a .sldftp of the design
    library or a provided one) on a planar face of the sheet-metal body.
      face  : the face object, or None to take the face under `point`.
      point : (x, y, z) mm ON the face where the tool's origin goes. The face is picked there with
              a ray along its normal (IModelDocExtension.SelectByRay) - the pick point is what
              positions the tool. (Selecting a sketch of points instead made nothing through the
              API.)
      angle_deg : rotation of the tool about the face normal. 90 vs 270 put an unsymmetric tool
              (a louver) the other way round and move the centre of mass: build ONE instance,
              look at it / read mass_props, then choose. The `Flip` argument of the API had no
              effect in testing - which side the form rises to follows the face picked (the
              tool's stopping face lands on it): pick the opposite face to form the other way.
    Returns the feature. Afterwards the tool sits exactly at `point` only approximately (pick
    accuracy): its placement sketch (the feature's sub-sketch) has the position point - dimension
    or move it there for exact positions; check whether the drawing measures the position from
    the bend-tangent edge of the face or from the outer mold line."""
    if not os.path.isfile(sldftp_path):
        raise SwxError("no forming tool file %r" % sldftp_path)
    f = face if face is not None else face_near(doc, point)
    f = cast(f["obj"] if isinstance(f, dict) else f, "IFace2")
    n = f.Normal
    clear(doc)
    off = 0.05                                                   # start the ray 50 mm outside the face, shoot inwards
    ok = doc.Extension.SelectByRay(point[0] / 1e3 + n[0] * off, point[1] / 1e3 + n[1] * off, point[2] / 1e3 + n[2] * off,
                                   -n[0], -n[1], -n[2], 0.0005, 2, False, 0, 0)
    if not ok:
        raise SwxError("could not pick the face at %r for the forming tool" % (tuple(point),))
    n0 = {x.Name for x in features(doc)}
    r = doc.FeatureManager.InsertFormToolFeature(sldftp_path, False, math.radians(angle_deg), config, True, True, True, True, bool(link))
    clear(doc)
    new = [x for x in features(doc) if x.Name not in n0 and x.GetTypeName2() not in ("ProfileFeature", "RefPlane")]
    if r is None and not new:
        raise SwxError("forming tool was not inserted (face must be a planar face of the sheet-metal body)")
    return cast(r, "IFeature") if r is not None else new[-1]
