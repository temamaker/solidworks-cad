"""swx_mbd - Model Based Definition (DimXpert / MBD Dimension, annotation views, 3D Views, PMI export)
helpers for the swx SOLIDWORKS library.

    from swx import *
    from swx_mbd import *

Read modules/mbd.md first. Units as in swx: mm and degrees (the DimXpert API itself returns mm and
degrees, NOT metres - measured, see mbd.md 2). Every helper here was run against SOLIDWORKS 2025
(tests/test_mbd.py). The DimXpert type library (swdimxpert.tlb) is loaded lazily on first use; its
generated wrapper goes to pywin32's own gen_py cache like the sldworks one.

Objects: `doc` is a part as returned by open_doc/new_part (typed IModelDoc2). DimXpert features and
annotations are returned as plain dicts; the COM object is d["obj"] (typed to the most specific
DimXpert interface).
"""
import math
import os

import pythoncom
from win32com.client import VARIANT
from win32com.client import gencache

import swx
from swx import *          # noqa: F401,F403

_dxm = None
_FT = {}        # feature type value -> short name ("Plane", "CompoundHole" ...)
_AT = {}        # annotation type value -> short name ("DistanceBetween", "Position", "Datum" ...)
_ENUM = {}      # enum prefix -> {value: short name}


def dxm():
    """The generated swdimxpert module (interfaces IDimXpertPart ..., `dxm().constants`)."""
    global _dxm
    if _dxm is None:
        la = pythoncom.LoadTypeLib(os.path.join(swx.SW_DIR, "swdimxpert.tlb")).GetLibAttr()
        _dxm = gencache.EnsureModule(la[0], la[1], la[3], la[4])
        C = _dxm.constants
        for k in dir(C):
            if not k.startswith("swDimXpert"):
                continue
            v = getattr(C, k)
            if k.startswith("swDimXpertFeature_"):
                _FT[v] = k[len("swDimXpertFeature_"):]
            elif k.startswith("swDimXpertDimTol_") and not k.startswith("swDimXpertDimTolType_"):
                _AT[v] = k[len("swDimXpertDimTol_"):]
            elif k.startswith("swDimXpertGeoTol_"):
                _AT[v] = k[len("swDimXpertGeoTol_"):]
            elif k == "swDimXpertDatum":
                _AT[v] = "Datum"
            if "_" in k:
                pre, short = k.split("_", 1)
                _ENUM.setdefault(pre, {})[v] = short
    return _dxm


def dxk(name):
    """Value of a swDimXpert... constant, e.g. dxk('swDimXpertAutoDimSchemePartType_Prismatic')."""
    return getattr(dxm().constants, name)


def dxcast(obj, iface):
    """Cast a DimXpert COM object to a typed swdimxpert interface ('IDimXpertFeature' ...).
    Returns None when the object does not implement it (unlike swx.cast, which cannot tell)."""
    if obj is None:
        return None
    cls = getattr(dxm(), iface)
    raw = getattr(obj, "_oleobj_", obj)
    try:
        raw = raw.QueryInterface(cls.CLSID, pythoncom.IID_IDispatch)
    except pythoncom.com_error:
        return None
    return cls(raw)


def _enum(prefix, v):
    dxm()
    return _ENUM.get(prefix, {}).get(v, v)


# annotation type name -> (kind, specific interface)
_SIZE = {"Diameter", "Radius", "Length", "Width", "Depth", "CounterBore", "CounterSinkDiameter", "CounterSinkAngle",
         "ChamferDimension", "ConeAngle", "AngleSize"}
_LOC = {"DistanceBetween", "AngleBetween", "CompositeDistanceBetween", "PatternAngleBetween", "AngleBetweenCircular"}
_DIM_IFACE = {"DistanceBetween": "IDimXpertDistanceBetweenDimTol", "AngleBetween": "IDimXpertAngleBetweenDimTol",
              "CompositeDistanceBetween": "IDimXpertCompositeDistanceBetweenDimTol",
              "AngleBetweenCircular": "IDimXpertAngleBetweenCircularDimTol",
              "Diameter": "IDimXpertDiameterDimTol", "Radius": "IDimXpertRadiusDimTol", "Depth": "IDimXpertDepthDimTol",
              "CounterBore": "IDimXpertCounterBoreDimTol", "CounterSinkDiameter": "IDimXpertCounterSinkDiameterDimTol",
              "CounterSinkAngle": "IDimXpertCounterSinkAngleDimTol", "ChamferDimension": "IDimXpertChamferDimTol"}
_GEO_IFACE = {"Position": "IDimXpertPositionTolerance", "CompositePosition": "IDimXpertCompositePositionTolerance",
              "Symmetry": "IDimXpertSymmetryTolerance", "Concentricity": "IDimXpertConcentricityTolerance",
              "LineProfile": "IDimXpertLineProfileTolerance", "CompositeLineProfile": "IDimXpertCompositeLineProfileTolerance",
              "SurfaceProfile": "IDimXpertSurfaceProfileTolerance",
              "CompositeSurfaceProfile": "IDimXpertCompositeSurfaceProfileTolerance",
              "Angularity": "IDimXpertOrientationTolerance", "Parallelism": "IDimXpertOrientationTolerance",
              "Perpendicularity": "IDimXpertOrientationTolerance", "Flatness": "IDimXpertFlatnessTolerance",
              "Straightness": "IDimXpertStraightnessTolerance", "Tangency": "IDimXpertTangencyTolerance"}
_FEAT_IFACE = {"Plane": "IDimXpertPlaneFeature", "Cylinder": "IDimXpertCylinderFeature", "Cone": "IDimXpertConeFeature",
               "Sphere": "IDimXpertSphereFeature", "Fillet": "IDimXpertFilletFeature", "Chamfer": "IDimXpertChamferFeature",
               "CompoundHole": "IDimXpertCompoundHoleFeature", "CompoundWidth": "IDimXpertCompoundWidthFeature",
               "CompoundNotch": "IDimXpertCompoundNotchFeature", "CompoundClosedSlot3D": "IDimXpertCompoundClosedSlot3DFeature",
               "IntersectPoint": "IDimXpertIntersectPointFeature", "IntersectLine": "IDimXpertIntersectLineFeature",
               "IntersectCircle": "IDimXpertIntersectCircleFeature", "IntersectPlane": "IDimXpertIntersectPlaneFeature",
               "Pattern": "IDimXpertPatternFeature", "Extrude": "IDimXpertExtrudeFeature",
               "BestfitPlane": "IDimXpertBestfitPlaneFeature"}


# ---------------------------------------------------------------- access
def _config(doc, config=None):
    c = doc.GetConfigurationByName(config) if config else doc.GetActiveConfiguration()
    if c is None:
        raise SwxError("no configuration %r" % config)
    return cast(c, "IConfiguration")


def dx_manager(doc, config=None):
    """IDimXpertManager of a configuration (DimXpert schemes are per configuration)."""
    m = _config(doc, config).DimXpertManager(True)
    if m is None:
        raise SwxError("no DimXpertManager (not a part?)")
    return cast(m, "IDimXpertManager")


def dx_part(doc, config=None):
    """Typed IDimXpertPart of a configuration: the root of the DimXpert API."""
    p = dxcast(dx_manager(doc, config).DimXpertPart, "IDimXpertPart")
    if p is None:
        raise SwxError("DimXpertPart not available")
    return p


def dx_scheme(doc, config=None):
    """{'name', 'description', 'comment', 'features', 'annotations'} of the configuration's scheme."""
    m = dx_manager(doc, config)
    p = dxcast(m.DimXpertPart, "IDimXpertPart")
    return {"name": m.SchemaName, "description": m.SchemaDescription, "comment": m.SchemaComment,
            "features": p.GetFeatureCount(), "annotations": p.GetAnnotationCount()}


def _fname(o):
    f = dxcast(o, "IDimXpertFeature")
    return f.Name if f is not None else None


def _aname(o):
    a = dxcast(o, "IDimXpertAnnotation")
    return a.Name if a is not None else None


def _pair(ret):
    """(ok, a, b) tuples from [out] calls -> (a, b); None when the call reports failure."""
    if isinstance(ret, tuple) and len(ret) >= 3:
        return (ret[1], ret[2]) if ret[0] else None
    return None


# ---------------------------------------------------------------- features
def dx_features(doc, config=None, with_faces=True):
    """Every DimXpert feature of the scheme:
      name, type ('Plane', 'Cylinder', 'CompoundHole', 'CompoundWidth', 'CompoundNotch', 'CompoundClosedSlot3D',
      'Fillet', 'Chamfer', 'Cone', 'Sphere', 'Pattern', 'IntersectPoint/Line/Circle/Plane', 'BestfitPlane',
      'Extrude' (= pocket / boss) ...), faces (swx face_desc dicts of the model faces the feature owns),
      n_faces, annotations (names of the annotations applied to it), applies_to (for a sub-feature: the
      parent feature it belongs to - e.g. the 'Plane-104' halves of a width, or 'Cylinder-106' of a hole),
      model_feature (name of the SOLIDWORKS feature tree node), suppressed, and per type:
      Cylinder/Cone/Sphere/Fillet/Width: inner (True = hole-like, False = boss-like); Fillet: radius;
      CompoundHole: hole_type ('Simple'/'Counterbore'/'Countersink'/'Compound'), blind, sub_features;
      Pattern: pattern_type, sub_features; CompoundWidth (a MID-PLANE of two opposing planes): planes;
      Slot / Notch: planes, blind; Intersect*: of (the features whose intersection it is), point / vector.
    Lengths in mm."""
    part = dx_part(doc, config)
    out = []
    for o in part.GetFeatures() or ():
        f = dxcast(o, "IDimXpertFeature")
        t = _FT.get(f.Type, f.Type)
        d = {"name": f.Name, "type": t, "n_faces": f.GetFaceCount(), "suppressed": bool(f.IsSuppressed()),
             "annotations": [_aname(a) for a in (f.GetAppliedAnnotations() or ())],
             "applies_to": [_fname(a) for a in (f.GetAppliedFeatures() or ())], "obj": f}
        try:
            mf = f.GetModelFeature()
            d["model_feature"] = cast(mf, "IFeature").Name if mf is not None else None
        except pythoncom.com_error:
            d["model_feature"] = None
        if with_faces:
            d["faces"] = [face_desc(cast(x, "IFace2")) for x in (f.GetFaces() or ())]
        s = dxcast(o, _FEAT_IFACE[t]) if t in _FEAT_IFACE else None
        if s is not None:
            d["obj"] = s
            try:
                _feat_detail(d, t, s)
            except pythoncom.com_error as e:
                d["detail_error"] = repr(e)
        out.append(d)
    return out


def _feat_detail(d, t, s):
    if t in ("Cylinder", "Cone", "Sphere", "Fillet", "CompoundWidth"):
        d["inner"] = bool(s.Inner)
    if t == "Fillet":
        d["radius"] = s.Radius
    if t == "Chamfer":
        d.update(chamfer_type=_enum("swDimXpertChamferType", s.ChamferType), angle=s.Angle, distance1=s.Distance1,
                 distance2=s.Distance2)
    if t == "Sphere":
        r = s.GetNominalSphere(0.0, 0.0, 0.0, 0.0)
        d["sphere"] = tuple(r[1:]) if isinstance(r, tuple) else None            # (R, x, y, z)
    if t == "CompoundHole":
        d["hole_type"] = _enum("swDimXpertCompoundHoleType", s.CompoundHoleType)
        d["blind"] = bool(s.Blind)
        d["sub_features"] = [_fname(x) for x in (s.GetSubFeatures() or ())]
    if t in ("Pattern", "BestfitPlane", "Extrude"):
        d["sub_features"] = [_fname(x) for x in (s.GetSubFeatures() or ())]
    if t == "Pattern":
        d["pattern_type"] = _FT.get(s.PatternType, s.PatternType)          # feature type of the members
    if t in ("CompoundWidth", "CompoundNotch", "CompoundClosedSlot3D"):
        r = _pair(s.GetPlaneFeatures(None, None))
        d["planes"] = [_fname(x) for x in r] if r else []
    if t in ("CompoundNotch", "CompoundClosedSlot3D", "Extrude"):
        d["blind"] = bool(s.Blind)
    if t == "IntersectPoint":
        r = _pair(s.GetFeatures(None, None))
        d["of"] = [_fname(x) for x in r] if r else []
        p = s.GetNominalPoint(0.0, 0.0, 0.0)
        d["point"] = tuple(p[1:]) if isinstance(p, tuple) else None
    if t == "IntersectPlane":
        r = _pair(s.GetFeatures(None, None))
        d["of"] = [_fname(x) for x in r] if r else []
    if t == "IntersectLine":
        r = _pair(s.GetPlaneFeatures(None, None))
        d["of"] = [_fname(x) for x in r] if r else []
    if t == "IntersectCircle":
        a = s.GetIntersectFeature(None)
        b = s.GetPlaneFeature(None)
        d["of"] = [_fname(a[1]) if isinstance(a, tuple) else None, _fname(b[1]) if isinstance(b, tuple) else None]


def dx_feature(doc, name, config=None):
    """One feature dict by exact name."""
    for f in dx_features(doc, config):
        if f["name"] == name:
            return f
    raise SwxError("no DimXpert feature %r" % name)


# ---------------------------------------------------------------- annotations
def _datums(tol):
    out = []
    for which in ("Primary", "Secondary", "Tertiary"):
        ds = getattr(tol, "Get%sDatums" % which)() or ()
        ms = getattr(tol, "Get%sDatumModifiers" % which)() or ()
        ids = []
        for i, x in enumerate(ds):
            dd = dxcast(x, "IDimXpertDatum")
            m = _enum("swDimXpertMCM", ms[i]) if i < len(ms) else None
            ids.append((dd.Identifier if dd is not None else None, m))
        if ids:
            out.append(ids)
    return out


def dx_annotations(doc, config=None, views=True):
    """Every DimXpert annotation of the scheme. Common keys:
      name ('DistanceBetween22@Plane50(0.98)' - the part before '@' is what the DimXpertManager tree shows),
      short (the part before '@'), type ('DistanceBetween', 'Diameter', 'Position', 'Datum' ...),
      kind ('size' / 'location' / 'geometric' / 'datum'), feature (name of the feature it is applied to),
      model_feature, display (type of the display entity: 'dimension', 'gtol', 'datum_tag' ...),
      view (name of the annotation view that owns the display entity; views=False skips the lookup),
      suppressed, dangling (its geometry is gone; see also dangling_annotations()), merged (a duplicate that is
      displayed only once, with an instance count: IAnnotation.Visible = 3).
    Dimensions (size / location): nominal, plus, minus (minus is NEGATIVE for a symmetric tolerance),
      upper, lower (limits), tol_type (as the API reports it - measured: 'PlusMinusNoNominal' for a dimension
      carrying its own symmetric/bilateral tolerance from the document defaults, 'BlockToleranceNoNominal'
      for one that takes the General / Block tolerance; also 'LimitDimension', 'ISOLimitsAndFits' ...),
      general (True when the tolerance comes from the general / block table), display_tol (tolerance type of
      the display dimension: 'symmetric', 'bilateral', 'general' ...; for 'symmetric' minus is set to -plus,
      because the raw API hands back the stale stored lower value), block_decimals, fit. mm / degrees.
    Location dimensions also: origin (name of the ORIGIN feature - the other end of the dimension),
      feature_usage / origin_usage ('Center', 'MaximumSide', 'MinimumSide'), direction (unit vector).
    Geometric tolerances: tolerance (mm), datums [[(letter, modifier)], ...] primary..tertiary,
      modifier, zone, origin (tangency).   Datum: letter, used_by (names of the tolerances referencing it)."""
    part = dx_part(doc, config)
    out = []
    sw = app()
    anns = part.GetAnnotations() or ()
    vmap = [(v["name"], v["obj"]) for v in annotation_views(doc, _members=False)] if (views and anns) else []
    for o in anns:
        a = dxcast(o, "IDimXpertAnnotation")
        t = _AT.get(a.Type, a.Type)
        name = a.Name
        d = {"name": name, "short": name.split("@")[0], "type": t, "feature": _fname(a.Feature),
             "suppressed": bool(a.IsSuppressed()), "obj": a}
        d["kind"] = "datum" if t == "Datum" else "size" if t in _SIZE else "location" if t in _LOC else "geometric"
        try:
            de = a.GetDisplayEntity()
            if de is not None:
                an = cast(de, "IAnnotation")
                d["display"] = ANN_TYPES.get(an.GetType(), an.GetType())
                d["display_obj"] = an
                d["dangling"] = bool(an.IsDangling())
                d["merged"] = an.Visible == 3               # a duplicate shown once with an instance count
                av = an.AnnotationView
                d["view"] = None
                if av is not None and views:
                    for vn, vo in vmap:
                        if sw.IsSame(av, vo) == 1:
                            d["view"] = vn
                            break
        except (pythoncom.com_error, AttributeError):
            pass
        try:
            if t == "Datum":
                dt = dxcast(o, "IDimXpertDatum")
                d["letter"] = dt.Identifier
                d["used_by"] = [_aname(x) for x in (a.GetAppliedAnnotations() or ())]
            elif d["kind"] in ("size", "location"):
                _dim_detail(d, t, o)
            else:
                _geo_detail(d, t, o)
        except pythoncom.com_error as e:
            d["detail_error"] = repr(e)
        out.append(d)
    return out


def _dim_detail(d, t, o):
    dt = dxcast(o, "IDimXpertDimensionTolerance")
    if dt is None:
        return
    d["nominal"] = dt.GetNominalValue()
    pm = _pair(dt.GetPlusAndMinusTolerance(0.0, 0.0))
    d["plus"], d["minus"] = pm if pm else (None, None)
    ul = _pair(dt.GetUpperAndLowerLimit(0.0, 0.0))
    d["upper"], d["lower"] = ul if ul else (None, None)
    d["tol_type"] = _enum("swDimXpertDimTolType", dt.DimensionType)
    d["general"] = str(d["tol_type"]).startswith("BlockTolerance")     # tolerance taken from the general/block table
    d["block_decimals"] = dt.BlockToleranceDecimalPlaces
    d["fit"] = dt.LimitsAndFitsCode
    try:                                    # the display dimension knows symmetric from bilateral; DimXpert does not
        dd = cast(d["display_obj"].GetSpecificAnnotation(), "IDisplayDimension")
        tk = TOL_KIND.get(cast(cast(dd.GetDimension2(0), "IDimension").Tolerance, "IDimensionTolerance").Type)
        d["display_tol"] = tk
        if tk == "symmetric" and d["plus"] is not None:
            d["minus"] = -abs(d["plus"])
            d["lower"] = d["nominal"] - abs(d["plus"])
    except (KeyError, AttributeError, pythoncom.com_error):
        d["display_tol"] = None
    s = dxcast(o, _DIM_IFACE[t]) if t in _DIM_IFACE else None
    if s is None:
        return
    d["obj"] = s
    if t in ("DistanceBetween", "CompositeDistanceBetween"):
        r = s.GetFeature(None, 0)
        if isinstance(r, tuple) and r[0]:
            d["feature"], d["feature_usage"] = _fname(r[1]), _enum("swDimXpertDistanceFosUsage", r[2])
        r = s.GetOriginFeature(None, 0)
        if isinstance(r, tuple) and r[0]:
            d["origin"], d["origin_usage"] = _fname(r[1]), _enum("swDimXpertDistanceFosUsage", r[2])
        v = s.GetDirectionVector(0.0, 0.0, 0.0)
        d["direction"] = tuple(v[1:]) if isinstance(v, tuple) else None
    elif t in ("AngleBetween", "AngleBetweenCircular"):
        d["origin"] = _fname(s.OriginFeature)
        d["supplement"] = bool(s.Supplement)
    elif t in ("CounterBore", "CounterSinkDiameter", "CounterSinkAngle", "Depth"):
        d["reference"] = _fname(s.ReferenceFeature)


def _geo_detail(d, t, o):
    tol = dxcast(o, "IDimXpertTolerance")
    if tol is None:
        return
    d["tolerance"] = tol.Tolerance
    d["datums"] = _datums(tol)
    try:        # the feature control frame as displayed: [(tol1, tol2, datum1, datum2, datum3), ...] per frame row
        g = cast(d["display_obj"].GetSpecificAnnotation(), "IGtol")
        rows = [tuple(g.GetFrameValues(i) or ()) for i in (1, 2)]
        d["frame"] = [r for r in rows if any(r)]
        d["frame_symbols"] = [x for x in (g.GetFrameSymbols3(1) or ()) if x]
        if not d["datums"] and d["frame"]:
            # IDimXpertTolerance.Get*Datums come back empty on this install (count 0 although the frame
            # shows A|B|C - measured), so the datum letters are taken from the frame text
            d["datums"] = [[(x, None)] for x in d["frame"][0][2:5] if x]
    except (KeyError, AttributeError, TypeError, pythoncom.com_error):
        pass
    s = dxcast(o, _GEO_IFACE[t]) if t in _GEO_IFACE else None
    if s is None:
        return
    d["obj"] = s
    zpre = {"Position": "swDimXpertPositionZoneType", "CompositePosition": "swDimXpertPositionZoneType",
            "Straightness": "swDimXpertStraightnessZoneType"}.get(t, "swDimXpertOrientationZoneType")
    for k, attr, pre in (("modifier", "Modifier", "swDimXpertMCM"), ("zone", "ZoneType", zpre)):
        try:
            v = getattr(s, attr)
            d[k] = _enum(pre, v)
        except (AttributeError, pythoncom.com_error):
            pass
    if t == "Tangency":
        d["origin"] = _fname(s.OriginFeature)
    if t in ("SurfaceProfile", "LineProfile"):
        d["outer_tolerance"] = s.OuterToleranceValue


def dx_annotation(doc, name, config=None):
    """One annotation dict by tree name: exact full name, or the part before '@'
    ('DistanceBetween22' finds 'DistanceBetween22@Plane50(0.98)')."""
    hits = [a for a in dx_annotations(doc, config) if a["name"] == name or a["short"] == name]
    if len(hits) != 1:
        raise SwxError("%d DimXpert annotations named %r" % (len(hits), name))
    return hits[0]


ANN_TYPES = {1: "thread", 2: "datum_tag", 3: "datum_target", 4: "dimension", 5: "gtol", 6: "note", 7: "surface_finish",
             8: "weld", 9: "custom_symbol", 10: "dowel", 11: "leader", 12: "block", 13: "centermark", 14: "table",
             15: "centerline", 16: "datum_origin", 17: "weld_bead", 18: "revision_cloud"}   # swAnnotationType_e


# ---------------------------------------------------------------- document settings (Document Properties > DimXpert)
_SET_DBL = ["LengthUnitTol1Value", "LengthUnitTol2Value", "LengthUnitTol3Value", "AngularUnitTolValue",
            "LocationDistanceTolUpperValue", "LocationDistanceTolLowerValue", "LocationAngleTolUpperValue",
            "LocationAngleTolLowerValue", "SizeDiameterTolUpperValue", "SizeDiameterTolLowerValue",
            "SizeCounterboreDiameterTolUpperValue", "SizeCounterboreDiameterTolLowerValue",
            "SizeCountersinkDiameterTolUpperValue", "SizeCountersinkDiameterTolLowerValue",
            "SizeCountersinkAngleTolUpperValue", "SizeCountersinkAngleTolLowerValue", "SizeDepthTolUpperValue",
            "SizeDepthTolLowerValue", "SizeFilletRadiusTolUpperValue", "SizeFilletRadiusTolLowerValue",
            "SizeLengthSlotTolUpperValue", "SizeLengthSlotTolLowerValue", "SizeWidthSlotTolUpperValue",
            "SizeWidthSlotTolLowerValue", "ChainInnerTolUpperValue", "ChainInnerTolLowerValue",
            "ChainPatternLocTolUpperValue", "ChainPatternLocTolLowerValue", "ChamferDistanceTolUpperValue",
            "ChamferDistanceTolLowerValue", "ChamferAngleTolUpperValue", "ChamferAngleTolLowerValue",
            "GeometricPrimaryTolValue", "GeometricSecondPlaneFeatureTolValue", "GeometricSecondFeatureSizeTolValue",
            "GeometricThirdPlaneFeatureTolValue", "GeometricThirdFeatureSizeTolValue", "GeometricPositionTolValue",
            "GeometricPositionCompositeTolValue", "GeometricSurfaceProfileTolValue",
            "GeometricSurfaceProfileCompositeTolValue", "GeometricRunoutTolValue"]
_SET_INT = ["GeneralToleranceClass", "LengthUnitTol1Decimals", "LengthUnitTol2Decimals", "LengthUnitTol3Decimals",
            "LocationDistanceTolType", "LocationAngleTolType", "SizeDiameterTolType", "SizeCounterboreDiameterTolType",
            "SizeCountersinkDiameterTolType", "SizeCountersinkAngleTolType", "SizeDepthTolType",
            "SizeFilletRadiusTolType", "SizeLengthSlotTolType", "SizeWidthSlotTolType", "ChainInnerTolType",
            "ChainPatternLocTolType", "ChamferDistanceTolType", "ChamferAngleTolType"]
_SET_TOG = ["BlockTolerance", "LocationInclinedPlane", "GeometricApplyMMC", "GeometricCreateBasicDimension",
            "GeometricPositionAtMMC", "GeometricPositionComposite", "GeometricSurfaceProfileComposite",
            "ChainHoleDimensionChain", "ChainPocketDimensionChain", "DisplayEliminateDuplicates",
            "DisplayShowInstanceCount"]
TOL_TYPES = {0: "Bilateral", 1: "Symmetric", 2: "GeneralOrBlock"}                      # swDimXpertTolType_e
GENERAL_CLASS = {0: "Fine", 1: "Medium", 2: "Coarse", 3: "VeryCoarse", 4: "Custom1", 5: "Custom2"}


def _k(name):
    try:
        return getattr(K, name)
    except AttributeError:
        return None


def dx_settings(doc):
    """Document Properties > DimXpert of a part as a flat dict (keys = the swPartDimXpert... constant
    names without the prefix). Lengths in mm, angles (keys containing 'Angle' / 'Angular') in degrees.
    The ones that answer 'what is the default tolerance of ...':
      BlockTolerance (True = Block Tolerance method, False = General Tolerance method),
      GeneralToleranceClass ('Fine'/'Medium'/'Coarse'/'VeryCoarse'/'Custom1'/'Custom2', ISO 2768-1 table),
      LengthUnitTol1..3Value/Decimals + AngularUnitTolValue (the block tolerance by number of decimals),
      LocationDistanceTolType ('Symmetric'/'Bilateral'/'GeneralOrBlock') + ...TolUpperValue/LowerValue
        = default tolerance of a Location Dimension;  LocationAngleTol... likewise for angles,
      SizeDiameterTol..., SizeCounterboreDiameterTol..., SizeDepthTol..., SizeWidthSlotTol... etc.
        = default tolerance of the Size Dimension of that feature type,
      GeometricSurfaceProfileTolValue = default (general) surface profile tolerance, GeometricPositionTolValue,
      GeometricPrimaryTolValue (form tolerance of the primary datum) ...
    Also 'units' ('mm', 'in' ...) and 'decimals' of the document so values can be shown as the model shows them."""
    ext = doc.Extension
    out = {}
    for n in _SET_DBL:
        k = _k("swPartDimXpert" + n)
        if k is None:
            continue
        v = ext.GetUserPreferenceDouble(k, 0)
        out[n] = math.degrees(v) if ("Angle" in n or "Angular" in n) else v * 1e3
    for n in _SET_INT:
        k = _k("swPartDimXpert" + n)
        if k is None:
            continue
        v = ext.GetUserPreferenceInteger(k, 0)
        out[n] = TOL_TYPES.get(v, v) if n.endswith("TolType") else GENERAL_CLASS.get(v, v) if n.endswith("Class") else v
    for n in _SET_TOG:
        k = _k("swPartDimXpert" + n)
        if k is not None:
            out[n] = bool(ext.GetUserPreferenceToggle(k, 0))
    k = _k("swDimXpertGeneralToleranceCustomTable")
    if k is not None:
        out["GeneralToleranceCustomTable"] = ext.GetUserPreferenceString(k, 0)
    out["units"] = {0: "mm", 1: "cm", 2: "m", 3: "in", 4: "ft", 5: "ft-in"}.get(
        ext.GetUserPreferenceInteger(K.swUnitsLinear, 0), "?")
    out["decimals"] = ext.GetUserPreferenceInteger(K.swUnitsLinearDecimalPlaces, 0)
    return out


def dx_set(doc, **kw):
    """Change DimXpert document settings by the names dx_settings() returns, same units (mm, degrees;
    TolType as 'Symmetric'/'Bilateral'/'GeneralOrBlock' or int). Per document - not a system option.
    dx_set(doc, LocationDistanceTolType='Symmetric', LocationDistanceTolUpperValue=0.3)"""
    ext = doc.Extension
    for n, v in kw.items():
        k = _k("swPartDimXpert" + n)
        if k is None:
            raise SwxError("unknown DimXpert setting %r" % n)
        if n in _SET_DBL:
            sv = math.radians(v) if ("Angle" in n or "Angular" in n) else v / 1e3
            tk = _k("swPartDimXpert" + n.replace("UpperValue", "Type")) if n.endswith("TolUpperValue") else None
            lk = _k("swPartDimXpert" + n.replace("UpperValue", "LowerValue")) if tk is not None else None
            if tk is not None and lk is not None and ext.GetUserPreferenceInteger(tk, 0) == 1:
                # Symmetric: the lower value is locked, yet DimXpert still reads it - keep the pair in step
                ext.SetUserPreferenceInteger(tk, 0, 0)
                ok = ext.SetUserPreferenceDouble(k, 0, sv)
                ext.SetUserPreferenceDouble(lk, 0, -abs(sv))
                ext.SetUserPreferenceInteger(tk, 0, 1)
            else:
                ok = ext.SetUserPreferenceDouble(k, 0, sv)
        elif n in _SET_INT:
            if isinstance(v, str):
                rev = {b: a for a, b in (TOL_TYPES if n.endswith("TolType") else GENERAL_CLASS).items()}
                v = rev[v]
            ok = ext.SetUserPreferenceInteger(k, 0, int(v))
        else:
            ok = ext.SetUserPreferenceToggle(k, 0, bool(v))
        if not ok and not n.endswith("LowerValue"):
            raise SwxError("could not set %s" % n)
        # a ...LowerValue is refused (False) while its tolerance type is Symmetric: only the upper
        # value is used then, and the stored lower value keeps its old number (measured)
    return dx_settings(doc)


# ---------------------------------------------------------------- creating DimXpert (see mbd.md 4 for what works)
SELECTOR = {"default": -1, "plane": 0, "cylinder": 1, "sphere": 2, "surface": 3, "cone": 4, "hole": 5, "slot": 6,
            "width": 7, "boss": 8, "tab": 9, "fillet": 10, "chamfer": 11, "conical_hole": 12, "pocket": 13,
            "notch": 14, "extrude": 15, "split_plane": 16, "split_cylinder": 17, "cbore": 18, "csink": 19,
            "compound_hole": 20, "hole_pattern": 21, "pattern": 22, "mixed_pattern": 23}    # swDimXpertFeatureSelectorOption_e
GTOL = {"straightness": 0, "flatness": 1, "circularity": 2, "cylindricity": 3, "surface_profile": 4, "line_profile": 5,
        "angularity": 6, "perpendicularity": 7, "parallelism": 8, "position": 9, "symmetry": 10, "concentricity": 11,
        "circular_runout": 12, "total_runout": 13}                                           # swDimXpertGtolType_e


def _i4(seq):
    return VARIANT(pythoncom.VT_ARRAY | pythoncom.VT_I4, [int(v) for v in seq])


def _obj(x):
    return x["obj"] if isinstance(x, dict) else x


def _sel(doc, objs, marks=None):
    clear(doc)
    for i, o in enumerate(objs):
        if not select_obj(doc, _obj(o), append=i > 0, mark=(marks[i] if marks else 0)):
            raise SwxError("could not select object %d for DimXpert" % i)


def _dimopt(part, selector="default", position=None):
    opt = dxcast(part.GetDimOption(), "IDimXpertDimensionOption")
    sel = selector if isinstance(selector, (list, tuple)) else [selector]
    opt.FeatureSelectorOptions = _i4([SELECTOR[s] if isinstance(s, str) else s for s in sel])
    if position is not None:
        opt.DimensionPositionOption = {"normal": 0, "x": 1, "y": 2, "z": 3}.get(position, position)
    return opt


def _created(doc, config, before, call):
    """Run a DimXpert Insert* call. They return False even on success (measured), so success is
    judged by what appeared: returns the list of NEW annotation dicts; raises if nothing was created."""
    call()
    new = [a for a in dx_annotations(doc, config) if a["name"] not in before]
    if not new:
        raise SwxError("DimXpert created nothing (wrong selection for this tool, or the feature already "
                       "carries that dimension)")
    return new


def _names(doc, config):
    part = dx_part(doc, config)
    return part, {dxcast(a, "IDimXpertAnnotation").Name for a in (part.GetAnnotations() or ())}


def dx_size_dim(doc, face, selector="default", config=None):
    """Size Dimension tool on one face (or list of faces): diameter of a hole / boss / cylinder, radius
    of a fillet or partial cylinder, slot length + width, counterbore callout ... selector picks how the
    face is recognised ('default', 'hole', 'cylinder', 'boss', 'slot', 'cbore', 'fillet', 'chamfer' ...).
    The tolerance comes from dx_settings (Size...Tol...). Returns the new annotation dicts.
    NEVER call it twice on a feature that already has its size dimension, and do not set
    IDimXpertDimensionOption.TextPosition: both hung SOLIDWORKS 2025 (mbd.md 6).
    A WIDTH (two opposing planes, mid-plane) is not created through this call - mbd.md 4."""
    part, before = _names(doc, config)
    _sel(doc, face if isinstance(face, (list, tuple)) else [face])
    opt = _dimopt(part, selector)
    return _created(doc, config, before, lambda: part.InsertSizeDimension(opt))


def dx_location_dim(doc, origin, feature, direction="normal", config=None):
    """Location Dimension tool: linear (or angular, for non-parallel planes) dimension from the ORIGIN
    feature to the TOLERANCE feature. Pass one face of each (plane face, hole / boss face ...): the faces
    are recognised with the default feature selector (a hole face -> its axis). direction: 'normal'
    (along the normal of the origin feature) or 'x' / 'y' / 'z'. The tolerance comes from dx_settings
    (LocationDistanceTol... / LocationAngleTol...). Returns the new annotation dicts."""
    part, before = _names(doc, config)
    _sel(doc, [origin, feature])
    opt = _dimopt(part, "default", direction)
    return _created(doc, config, before, lambda: part.InsertLocationDimension(opt))


def dx_datum(doc, face, selector="default", length_mm=None, config=None):
    """Datum tool on a face: creates the DimXpert feature and the next free datum letter.
    Returns the new annotation dicts (type 'Datum', key 'letter')."""
    part, before = _names(doc, config)
    _sel(doc, [face])
    opt = _dimopt(part, selector)
    if length_mm is not None:
        opt.DatumLength = length_mm / 1e3
    return _created(doc, config, before, lambda: part.InsertDatum(opt))


def dx_gtol(doc, kind, face, config=None):
    """Geometric Tolerance on a face (kind: 'flatness', 'position', 'perpendicularity', 'surface_profile' ...).
    IDimXpertPart.InsertGtol creates the feature control frame with the document's default value and no
    datum references; fill it with dx_set_frame(annotation, "0.2", ("A", "B")).
    Returns the new annotation dicts."""
    part, before = _names(doc, config)
    _sel(doc, [face])
    return _created(doc, config, before, lambda: part.InsertGtol(GTOL[kind] if isinstance(kind, str) else kind))


def dx_pattern(doc, faces, kind="collection", find_all=False, config=None):
    """Pattern Feature tool: 'linked' (one face of a SOLIDWORKS pattern/hole-wizard feature -> all its
    instances), 'manual' or 'collection' (the faces given; find_all=True adds every similar feature on
    the same face). Returns the names of the new DimXpert features (the Pattern and its members)."""
    part = dx_part(doc, config)
    before = {dxcast(f, "IDimXpertFeature").Name for f in (part.GetFeatures() or ())}
    faces = faces if isinstance(faces, (list, tuple)) else [faces]
    _sel(doc, faces, marks=[51 + i for i in range(len(faces))])
    opt = _dimopt(part, "default")
    part.InsertPattern(opt, {"linked": 0, "manual": 1, "collection": 2}[kind], bool(find_all))
    new = [dxcast(f, "IDimXpertFeature").Name for f in (part.GetFeatures() or ())]
    new = [n for n in new if n not in before]
    if not new:
        raise SwxError("DimXpert pattern was not created")
    return new


def dx_auto_scheme(doc, part_type="prismatic", tolerance="plus_minus", pattern="linear", datums=(), features=None,
                   polar_hole_count=None, filters=None, config=None):
    """Auto Dimension Scheme. part_type 'prismatic' / 'turned'; tolerance 'plus_minus' / 'geometric';
    pattern 'linear' / 'polar' (how hole patterns are dimensioned in a plus-minus scheme);
    datums = up to three faces (primary, secondary, tertiary) - REQUIRED in practice: without them
    SOLIDWORKS has no origin and creates nothing; features = faces to limit the scope to (None = all
    features). filters = bitmask of swDimXpertFeatureFilters_e (None = keep the default: everything).
    Returns {'features': n, 'annotations': n} of the scheme afterwards."""
    part = dx_part(doc, config)
    opt = dxcast(part.GetAutoDimSchemeOption(), "IDimXpertAutoDimSchemeOption")
    opt.PartType = {"prismatic": 0, "turned": 1}[part_type]
    opt.ToleranceType = {"plus_minus": 0, "geometric": 1}[tolerance]
    opt.PatternType = {"linear": 0, "polar": 1}[pattern]
    if polar_hole_count is not None:
        opt.PolarPatternHoleCount = int(polar_hole_count)
    if filters is not None:
        opt.FeatureFilters = int(filters)
    opt.ScopeAllFeature = features is None
    objs = list(datums) + list(features or ())
    if objs:                                            # selection marks: datums 0, scope faces 51, 52, ...
        _sel(doc, objs, [0] * len(datums) + [51 + i for i in range(len(features or ()))])
    else:
        clear(doc)
    n0 = part.GetAnnotationCount()
    r = part.AutoDimensionScheme(opt)                   # False even when the scheme was made: count annotations
    n1 = part.GetAnnotationCount()
    if n1 <= n0:
        raise SwxError("Auto Dimension Scheme created nothing (returned %r); give datum faces" % (r,))
    return {"features": part.GetFeatureCount(), "annotations": n1}


def dx_delete_all(doc, config=None):
    """Delete All Tolerances: removes every DimXpert annotation AND feature of the scheme."""
    part = dx_part(doc, config)
    part.DeleteAllTolerances()
    return max(0, part.GetAnnotationCount())          # the count reads -1 on an emptied scheme


def dx_show_status(doc, on=True, config=None):
    """Show Tolerance Status on/off (the green / yellow / red face colouring). The status itself is no API value:
    read it from the colours - dx_status_colors(doc), or look at a snapshot."""
    part = dx_part(doc, config)
    part.ShowToleranceStatus = bool(on)
    return bool(part.ShowToleranceStatus)


def dx_status_colors(doc, path, view="iso", size=(1400, 1000)):
    """Tolerance status read from the face colours: snapshot of one view with the status shown -> {'green', 'yellow',
    'red': share of the coloured pixels, 'path'}. green = fully, yellow = under, red = over constrained; faces that
    keep the model colour belong to no DimXpert feature. Only the faces that this view shows count, and a model that
    is green / yellow / red itself disturbs it: LOOK at the picture for which face it is. Colours: installed defaults."""
    from PIL import Image
    import colorsys
    was = bool(dx_part(doc).ShowToleranceStatus)
    dx_show_status(doc, True)
    try:
        snapshot(doc, path, view, size=size)
    finally:
        dx_show_status(doc, was)
    n = {"green": 0, "yellow": 0, "red": 0}
    im = Image.open(path).convert("RGB")
    im.thumbnail((500, 500), Image.NEAREST)
    for r, g, b in im.getdata():
        h, s, v = colorsys.rgb_to_hsv(r / 255.0, g / 255.0, b / 255.0)
        if s > 0.5 and v > 0.2:
            h *= 360
            k = "red" if h < 20 or h > 340 else "yellow" if 40 < h < 75 else "green" if 80 < h < 160 else None
            if k:
                n[k] += 1
    t = sum(n.values())
    out = {k: round(v / t, 3) if t else 0.0 for k, v in n.items()}
    out["path"] = path
    return out


def dx_set_frame(annotation, tolerance, datums=()):
    """Fill the control frame of a geometric tolerance (dict of dx_gtol / dx_annotations): tolerance as TEXT in document
    units ('0.2'), datums = up to three letters. Needed when dx_gtol left the frame empty. Returns the frame read back
    as (tol1, tol2, datum1, datum2, datum3)."""
    g = cast(annotation["display_obj"].GetSpecificAnnotation(), "IGtol")
    d = [str(x) for x in datums] + [""] * (3 - len(datums))
    if not g.SetFrameValues2(1, str(tolerance), "", *d):
        raise SwxError("SetFrameValues2 refused %r %r" % (tolerance, datums))
    return tuple(g.GetFrameValues(1) or ())


def dangling_annotations(doc):
    """Annotations that have lost their geometry (dangling): [{'name', 'type', 'dimxpert', 'view'}]. They can be missing
    from dx_annotations(), so they are looked for among all annotations of the document (Extension.GetAnnotations)."""
    out = []
    for x in doc.Extension.GetAnnotations() or ():
        a = cast(x, "IAnnotation")
        if a.IsDangling():
            t = a.GetType()
            out.append({"name": a.GetName(), "type": ANN_TYPES.get(t, t), "obj": a, "view": view_of(doc, a),
                        "dimxpert": a.GetDimXpertName() if a.IsDimXpert() else None})
    return out


def dx_copy_scheme(doc, source_path, config=None):
    """Import (copy) the DimXpert scheme of another FILE into a configuration of this open part
    (IDimXpertPart.ImportScheme = DimXpertManager > Import Scheme). The source must have the same
    geometry (a copy / derived version of the part). For copying between CONFIGURATIONS of one part
    use the UI command 'Copy Scheme' (mbd.md 4): no API. Returns dx_scheme() afterwards."""
    cfg = config or active_config(doc)
    part = dx_part(doc, cfg)
    with ok_boxes() as b:                               # its message box would block the call for ever
        ok = part.ImportScheme(source_path, cfg)
    s = dx_scheme(doc, cfg)
    if not ok and not s["annotations"]:
        raise SwxError("ImportScheme failed for %s%s" % (source_path, " (SOLIDWORKS showed a message box)" if b.count else ""))
    return s


# ---------------------------------------------------------------- annotation views
_STD_AV = ["Unassigned Items", "Notes Area", "*Front", "*Back", "*Left", "*Right", "*Top", "*Bottom", "*Isometric",
           "*Trimetric", "*Dimetric", "Flat pattern"]


def _av_objects(doc):
    return [cast(a, "IAnnotationView") for a in (doc.Extension.AnnotationViews or ())]


def _av_by_name(doc, name):
    """IAnnotationView selected by its tree name (SelectByID2 type 'ANNVIEW'); None when no such view."""
    clear(doc)
    if not doc.Extension.SelectByID2(name, "ANNVIEW", 0, 0, 0, False, 0, None, 0):
        return None
    sm = cast(doc.SelectionManager, "ISelectionMgr")
    o = sm.GetSelectedObject6(1, -1) if sm.GetSelectedObjectCount2(-1) else None
    clear(doc)
    return o


def annotation_views(doc, names=(), _members=True):
    """Annotation views of a part/assembly: [{'name', 'obj' (IAnnotationView), 'count', 'annotations'
    [{'name', 'type', 'text' (notes), 'dimxpert' (DimXpert name or None), 'obj'}], 'unassigned' (the
    'Unassigned Items' view), 'flat_to_screen' (2D view such as 'Notes Area'), 'shown', 'active',
    'rotation' (3x3, model -> view)}].
    An IAnnotationView has no name property and (except Notes Area) is not a feature, so names are found
    by probing: the standard names ('*Front' ... 'Notes Area', 'Unassigned Items'), 'Annotation View N' /
    '*FrontN' style names up to 12, and any extra `names` you pass (renamed views). A view nobody matched
    is listed as 'view#<index>'. Membership is IAnnotation.AnnotationView of each annotation - the
    authoritative owner - not what the view happens to display."""
    sw = app()
    avs = _av_objects(doc)
    found = {}
    cands = list(names) + _STD_AV + ["Notes Area%d" % i for i in range(1, 7)] + \
        ["Annotation View %d" % i for i in range(1, 13)] + \
        ["Annotation View%d" % i for i in range(1, 13)] + \
        ["%s%d" % (b, i) for b in ("*Front", "*Back", "*Left", "*Right", "*Top", "*Bottom") for i in range(1, 4)]
    for nm in cands:
        if len(found) == len(avs):
            break
        o = _av_by_name(doc, nm)
        if o is None:
            continue
        for i, a in enumerate(avs):
            if i not in found and sw.IsSame(o, a) == 1:
                found[i] = nm
    act = doc.Extension.GetActiveAnnotationView()
    out = [{"name": found.get(i, "view#%d" % i), "obj": a, "count": a.AnnotationCount,
            "unassigned": bool(a.UnassignedView), "flat_to_screen": bool(a.Always2D), "shown": bool(a.IsShown()),
            "active": act is not None and sw.IsSame(act, a) == 1, "rotation": _rot(a), "annotations": []}
           for i, a in enumerate(avs)]
    for an in (model_annotations(doc) if _members else ()):
        av = an["obj"].AnnotationView
        if av is None:
            continue
        for i, a in enumerate(avs):
            if sw.IsSame(av, a) == 1:
                out[i]["annotations"].append(an)
                break
    return out


def _rot(a):
    try:
        r = a.GetViewRotation()
        return (tuple(r[0:3]), tuple(r[3:6]), tuple(r[6:9])) if r else None
    except pythoncom.com_error:
        return None


def annotation_view(doc, name):
    """One annotation_views() entry by name."""
    for v in annotation_views(doc, names=(name,)):
        if v["name"] == name:
            return v
    raise SwxError("no annotation view %r" % name)


def view_of(doc, annotation, names=()):
    """Name of the annotation view that owns an annotation (INote / IAnnotation / dict from
    model_notes or dx_annotations)."""
    o = _obj(annotation)
    an = o if hasattr(o, "AnnotationView") else cast(o.GetAnnotation(), "IAnnotation")
    av = an.AnnotationView
    if av is None:
        return None
    sw = app()
    for v in annotation_views(doc, names):
        if sw.IsSame(av, v["obj"]) == 1:
            return v["name"]
    return None


def activate_annotation_view(doc, name, reorient=False):
    """Activate an annotation view (new annotations go into the ACTIVE view when it fits their
    orientation); reorient=True also turns the model to it."""
    v = annotation_view(doc, name)
    ok = v["obj"].ActivateAndReorient() if reorient else v["obj"].Activate()
    return bool(ok)


def insert_annotation_view(doc, direction="front", face=None, flip=False):
    """Insert > Annotation View: direction 'front'/'back'/'left'/'right'/'top'/'bottom' or a planar
    face / plane given as `face` (then direction is ignored). Returns the annotation_views() entry of
    the new view."""
    before = len(_av_objects(doc))
    std = {"front": 1, "back": 2, "left": 3, "right": 4, "top": 5, "bottom": 6}        # swStandardViews_e
    clear(doc)
    code = 0 if face is not None else std[direction]
    av = doc.Extension.InsertAnnotationView(code, _obj(face) if face is not None else None, bool(flip), None, 0)
    vs = annotation_views(doc)
    if av is None or len(vs) <= before:
        raise SwxError("annotation view was not inserted (a view with that orientation may already exist)")
    sw = app()
    return [v for v in vs if sw.IsSame(v["obj"], av) == 1][0]


def move_to_annotation_view(doc, annotations, name):
    """Assign annotations (dicts or IAnnotation / INote objects) to another annotation view
    (IAnnotationView.MoveAnnotations = right-click > Select Annotation View). Returns the view names
    that now own them."""
    v = annotation_view(doc, name)
    objs = []
    for a in (annotations if isinstance(annotations, (list, tuple)) else [annotations]):
        o = _obj(a)
        objs.append(o if hasattr(o, "AnnotationView") else cast(o.GetAnnotation(), "IAnnotation"))
    ok = v["obj"].MoveAnnotations(obj_array(objs))
    doc.GraphicsRedraw2()
    got = [view_of(doc, o, names=(name,)) for o in objs]
    if not ok and any(g != name for g in got):
        raise SwxError("MoveAnnotations refused (an annotation can only go to a view parallel to it, "
                       "to Notes Area for notes, or to Unassigned Items): %r" % (got,))
    return got


# ---------------------------------------------------------------- annotations, notes, reference dimensions
def model_annotations(doc):
    """Every annotation of a part/assembly document (IModelDoc2.GetFirstAnnotation2 chain):
    [{'name', 'type' ('note', 'dimension', 'gtol', 'datum_tag' ...), 'text' (notes: evaluated),
    'dimxpert' (DimXpert annotation name or None), 'obj' (IAnnotation)}]."""
    out = []
    an = doc.GetFirstAnnotation2()
    seen = 0
    while an is not None and seen < 20000:
        an = cast(an, "IAnnotation")
        t = an.GetType()
        d = {"name": an.GetName(), "type": ANN_TYPES.get(t, t), "obj": an, "text": None, "dimxpert": None}
        try:
            if an.IsDimXpert():
                d["dimxpert"] = an.GetDimXpertName()
        except (pythoncom.com_error, AttributeError):
            pass
        if t == 6:
            d["text"] = cast(an.GetSpecificAnnotation(), "INote").GetText()
        out.append(d)
        an = an.GetNext3()
        seen += 1
    return out


def model_notes(doc, names=()):
    """Notes of a part/assembly: [{'name', 'text' (evaluated: property links resolved, symbols as
    <GTOL-SPROF> tags), 'source' (as stored: $PRP links and <PARA ...> paragraph tags), 'view' (owning
    annotation view name), 'style' (note style / favorite name), 'flag_notes' [ids of paragraphs that are
    flag notes], 'numbered' (has numbered paragraphs), 'pos' mm, 'obj' (INote)}]."""
    import re
    out = []
    owner = {}
    for v in annotation_views(doc, names):
        for a in v["annotations"]:
            owner[a["name"]] = v["name"]
    for a in model_annotations(doc):
        if a["type"] != "note":
            continue
        n = cast(a["obj"].GetSpecificAnnotation(), "INote")
        src = n.PropertyLinkedText
        p = a["obj"].GetPosition()
        out.append({"name": a["name"], "text": n.GetText(), "source": src, "view": owner.get(a["name"]),
                    "style": a["obj"].GetStyleName(),
                    "flag_notes": [int(x) for x in re.findall(r"flagNote=true flagNoteId=(-?\d+)", src or "")],
                    "numbered": "number=on" in (src or ""),
                    "pos": tuple(c * 1e3 for c in p) if p else None, "obj": n})
    return out


def add_model_note(doc, text, at=(0.0, 0.0, 0.0), view=None, names=()):
    """Free-standing note in a part/assembly at model mm `at`. view = annotation view name to put it in
    ('Notes Area' for general notes): the view is activated first and the note is moved there if
    SOLIDWORKS placed it elsewhere. Symbols as <LIB-NAME> (e.g. '<GTOL-SPROF>'), property links as
    $PRP:"name". Returns the model_notes()-style dict."""
    if view:
        if not any(v["name"] == view for v in annotation_views(doc, names=(view,) + tuple(names), _members=False)):
            raise SwxError("no annotation view %r. A Notes Area cannot be created through the API (UI: Annotations "
                           "> Notes folder RMB > Insert Notes Area); parts from older templates have none" % view)
        activate_annotation_view(doc, view)
    clear(doc)
    n = doc.InsertNote(text)
    if n is None:
        raise SwxError("InsertNote failed")
    n = cast(n, "INote")
    an = cast(n.GetAnnotation(), "IAnnotation")
    an.SetPosition2(at[0] / 1e3, at[1] / 1e3, at[2] / 1e3)
    clear(doc)
    if view and view_of(doc, an, names) != view:
        move_to_annotation_view(doc, [an], view)
    doc.GraphicsRedraw2()
    return {"name": an.GetName(), "text": n.GetText(), "source": n.PropertyLinkedText,
            "view": view_of(doc, an, names), "obj": n}


def load_note_style(doc, path, at=(0.0, 0.0, 0.0)):
    """Load a note style / favorite file (.sldnotestl; also .sldgtolstl, .sldsfstl, .sldweldstl) into the
    document AS A NEW ANNOTATION carrying the style's text (IModelDocExtension.InsertAnnotationFavorite -
    the API twin of Note PropertyManager > Style > Load Style followed by placing the note).
    IAnnotation.LoadStyle + SetStyleName on an existing note only apply the formatting, never the text
    (measured; the help says the same: a style applied to existing text does not change the text).
    Returns the model_notes()-style dict of the new note; read 'text' for what the style says."""
    if not os.path.exists(path):
        raise SwxError("no such style file: %s" % path)
    clear(doc)
    before = {a["name"] for a in model_annotations(doc)}
    an = doc.Extension.InsertAnnotationFavorite(path, at[0] / 1e3, at[1] / 1e3, at[2] / 1e3)
    if an is None:
        new = [a for a in model_annotations(doc) if a["name"] not in before]
        if not new:
            raise SwxError("InsertAnnotationFavorite failed for %s (a document that already holds a style of "
                           "that name refuses it - measured)" % path)
        an = new[0]["obj"]
    an = cast(an, "IAnnotation")
    doc.GraphicsRedraw2()
    d = {"name": an.GetName(), "type": ANN_TYPES.get(an.GetType(), an.GetType()), "style": an.GetStyleName(),
         "obj": an, "text": None, "source": None}
    if an.GetType() == 6:
        n = cast(an.GetSpecificAnnotation(), "INote")
        d.update(text=n.GetText(), source=n.PropertyLinkedText, obj=n)
    d["view"] = view_of(doc, an)
    return d


def save_note_style(note, name, folder):
    """Save a note (dict or INote) WITH its text as a style file: adds the style `name` to the document
    and writes <folder>\\<name>.sldnotestl. (IAnnotation.SaveStyle takes a path PREFIX, not a file
    name: 'C:\\x\\a.sldnotestl' would write 'a.sldnotestl<name>.sldnotestl' - measured.) Returns the path."""
    o = _obj(note)
    an = o if hasattr(o, "AnnotationView") else cast(o.GetAnnotation(), "IAnnotation")
    an.AddOrUpdateStyle(name, False)
    an.SetStyleName(name)
    path = os.path.join(folder, name + ".sldnotestl")
    if os.path.exists(path):
        os.remove(path)
    an.SaveStyle(name, folder.rstrip("\\/") + "\\")
    if not os.path.exists(path):
        raise SwxError("style file was not written: %s" % path)
    return path


TOL_KIND = {0: "none", 1: "basic", 2: "bilateral", 3: "limit", 4: "symmetric", 5: "min", 6: "max", 7: "fit",
            8: "fit_with_tolerance", 9: "fit_tolerance_only", 10: "block", 11: "general"}        # swTolType_e


def ref_dims(doc, names=()):
    """Display dimensions of the document that are NOT DimXpert (model dimensions shown in the model and
    reference dimensions): [{'name' ('RD1@Annotations'), 'value' (mm or degrees), 'driven' (True =
    reference dimension), 'tol' ('none', 'symmetric', 'bilateral', 'limit', 'basic', 'fit' ...), 'plus',
    'minus' (mm; minus negative), 'upper', 'lower' (the limits = value + plus / value + minus),
    'hole_fit', 'shaft_fit' (fit classes, '' when none), 'view' (owning annotation view; pass renamed
    view names in `names`), 'obj' (IDisplayDimension)}]. What the dimension runs between is not
    exposed for a reference dimension: identify it by its value against the geometry."""
    out = []
    sw = app()
    vmap = [(v["name"], v["obj"]) for v in annotation_views(doc, names, _members=False)]
    for a in model_annotations(doc):
        if a["type"] != "dimension" or a["dimxpert"]:
            continue
        av = a["obj"].AnnotationView
        view = next((vn for vn, vo in vmap if av is not None and sw.IsSame(av, vo) == 1), None)
        dd = cast(a["obj"].GetSpecificAnnotation(), "IDisplayDimension")
        dim = dd.GetDimension2(0)
        if dim is None:
            continue
        dim = cast(dim, "IDimension")
        ang = dd.Type2 in (3, 9)                                # swAngularDimension / swAngularRunningDimension...
        v = dim.GetSystemValue3(1, None)
        v = v[0] if isinstance(v, (tuple, list)) else v
        t = cast(dim.Tolerance, "IDimensionTolerance")
        tt = t.Type
        sc = (lambda x: math.degrees(x)) if ang else (lambda x: x * 1e3)
        mn, mx = (dim.GetToleranceValues() or (0.0, 0.0))[:2]
        d = {"name": dim.FullName, "value": sc(v), "driven": dim.DrivenState == 1,
             "tol": TOL_KIND.get(tt, tt), "plus": sc(mx) if tt not in (0, 1) else 0.0,
             "minus": sc(mn) if tt not in (0, 1) else 0.0, "view": view, "obj": dd,
             "hole_fit": "", "shaft_fit": ""}
        if tt in (7, 8, 9):
            # Fit: the deviations of the HOLE class come from IDimension.GetToleranceValues only after a
            # rebuild; hole_fit / shaft_fit are the classes ('H7', 'g6'), '' when not set
            d["hole_fit"], d["shaft_fit"] = t.GetHoleFitValue() or "", t.GetShaftFitValue() or ""
        d["upper"], d["lower"] = d["value"] + d["plus"], d["value"] + d["minus"]
        out.append(d)
    return out


def add_ref_dim(doc, objs, at):
    """Reference (driven) dimension between/on model entities (faces, edges, vertices - objects or swx
    dicts), text at model mm `at`: Smart Dimension outside a sketch. This is the fallback PMI when
    DimXpert cannot create a dimension - it carries no DimXpert feature and no tolerance status.
    Returns its ref_dims() entry."""
    before = {d["name"] for d in ref_dims(doc)}
    _sel(doc, objs)
    r = doc.AddDimension2(at[0] / 1e3, at[1] / 1e3, at[2] / 1e3)
    clear(doc)
    new = [d for d in ref_dims(doc) if d["name"] not in before]
    if r is None or not new:
        raise SwxError("reference dimension was not created")
    return new[0]


def set_dim_tolerance(dim, kind="symmetric", plus=0.0, minus=None, hole_fit="", shaft_fit=""):
    """Tolerance of a display dimension (a ref_dims() dict or IDisplayDimension): kind 'none',
    'symmetric' (plus only), 'bilateral' (plus, minus as signed mm), 'limit', 'basic', or 'fit' /
    'fit_with_tolerance' / 'fit_tolerance_only' with hole_fit='H7' and/or shaft_fit='g6' (ISO 286 classes;
    '' = none). mm. For a fit the deviations are looked up by SOLIDWORKS: rebuild(doc), then read
    ref_dims(doc) 'plus' / 'minus' / 'upper' / 'lower'."""
    dd = _obj(dim)
    d = cast(dd.GetDimension2(0), "IDimension")
    t = cast(d.Tolerance, "IDimensionTolerance")
    rev = {v: k for k, v in TOL_KIND.items()}
    t.Type = rev[kind]
    if kind.startswith("fit"):
        if not (hole_fit or shaft_fit):
            raise SwxError("a fit tolerance needs hole_fit and/or shaft_fit")
        if not t.SetFitValues(hole_fit or "", shaft_fit or ""):
            raise SwxError("SetFitValues(%r, %r) refused" % (hole_fit, shaft_fit))
    elif kind not in ("none", "basic"):
        mn = -abs(plus) if minus is None else minus
        if not d.SetToleranceValues(mn / 1e3, plus / 1e3):      # IDimensionTolerance.SetValues2 returns False here
            raise SwxError("SetToleranceValues refused")
    return TOL_KIND.get(t.Type, t.Type)


# ---------------------------------------------------------------- 3D Views and publishing (SOLIDWORKS MBD licence)
def views_3d(doc):
    """3D Views of the document (needs SOLIDWORKS MBD): [{'name', 'config', 'display_state',
    'annotation_views' [names not available: count only], 'obj' (IView3D)}]; [] when there are none or
    MBD is not available."""
    ext = doc.Extension
    try:
        n = ext.Get3DViewCount()
    except (pythoncom.com_error, AttributeError):
        return []
    if not n:
        return []
    out = []
    for v in ext.Get3DViews() or ():
        v = cast(v, "IView3D")
        try:
            avs = v.AnnotationViews2
            nav = len(avs) if avs else 0
        except (pythoncom.com_error, AttributeError):
            nav = None
        out.append({"name": v.Name, "config": v.ConfigurationName, "display_state": v.DisplayState,
                    "n_annotation_views": nav, "obj": v})
    return out


def capture_3d_view(doc, name=None):
    """Capture 3D View of the current state (active configuration, display state, orientation, zoom,
    SHOWN annotation views). Raises when SOLIDWORKS MBD is not licensed / loaded. Returns the dict."""
    v = doc.Extension.Capture3DView()
    if v is None:
        raise SwxError("Capture3DView returned nothing: SOLIDWORKS MBD add-in not available")
    v = cast(v, "IView3D")
    if name:
        v.Name = name
        doc.Extension.Refresh3DViews()
    return {"name": v.Name, "config": v.ConfigurationName, "display_state": v.DisplayState, "obj": v}


def activate_3d_view(doc, name):
    for v in views_3d(doc):
        if v["name"] == name:
            v["obj"].Activate(True)
            return True
    raise SwxError("no 3D View %r" % name)


def pdf_themes():
    """Installed 3D PDF templates: {name: path of theme.xml} (<install>\\data\\themes plus nothing else;
    custom ones live in the folders of System Options > File Locations > 3D PDF Themes)."""
    root = os.path.join(swx.SW_DIR, "data", "themes")
    out = {}
    if os.path.isdir(root):
        for d in sorted(os.listdir(root)):
            p = os.path.join(root, d, "theme.xml")
            if os.path.exists(p):
                out[d] = p
    return out


def theme_info(path):
    """Read a 3D PDF template (theme.xml) without the editor: [{'page', 'paper', 'orientation',
    'viewports' [(name, type)], 'tables' n, 'text_fields' n}] per sheet. Types: PRIMARY_VIEWPORT,
    INDEPENDENT_VIEWPORT, PROJECTED_VIEWPORT."""
    import re
    t = open(path, encoding="utf-8", errors="replace").read()
    pages = []
    parts = re.split(r"(?=<theme\b)", t)
    for p in parts:
        m = re.match(r"<theme\b([^>]*)>", p)
        if not m:
            continue
        at = dict(re.findall(r'(\w+)="([^"]*)"', m.group(1)))
        vps = []
        for k in re.finditer(r"<(?:Model_AREA|model_area)\b([^>]*)>", p):
            a = dict(re.findall(r'(\w+)="([^"]*)"', k.group(1)))
            if (a.get("Name"), a.get("Type")) not in vps:
                vps.append((a.get("Name"), a.get("Type")))
        pages.append({"page": at.get("PageHeaderName"), "paper": at.get("paperName"),
                      "orientation": at.get("paperOrientation"), "viewports": vps,
                      "tables": len(re.findall(r"<Generic_Table\b|<Table_Node\b", p)),
                      "text_fields": len(re.findall(r"<text_area\b", p))})
    return pages


def publish_3d_pdf(doc, path, theme=None, views=("front", "top", "iso"), views_3d_names=(), step242=False):
    """Publish to 3D PDF (IModelDocExtension.PublishTo3DPDF; SOLIDWORKS MBD licence). theme = name from
    pdf_themes() or a theme.xml path (default: the first installed template); views = standard views for
    the primary viewport carousel; views_3d_names = captured 3D Views to add. Returns the path; raises
    with the swPublishTo3DPDFError_e code otherwise."""
    ext = doc.Extension
    data = ext.GetMBD3DPdfData()
    if data is None:
        raise SwxError("GetMBD3DPdfData returned nothing: SOLIDWORKS MBD add-in not available")
    data = cast(data, "IMBD3DPdfData")
    th = pdf_themes()
    theme = th.get(theme, theme) if theme else (list(th.values())[0] if th else None)
    data.FilePath = path
    if theme:
        data.ThemeName = theme
    std = {"front": 1, "back": 2, "left": 3, "right": 4, "top": 5, "bottom": 6, "iso": 7, "trimetric": 8, "dimetric": 9}
    if views:
        data.SetStandardViews(_i4([std[v] for v in views]))
    if views_3d_names:
        data.SetMoreViews(VARIANT(pythoncom.VT_ARRAY | pythoncom.VT_BSTR, list(views_3d_names)))
    data.CreateAttachSTEP242 = bool(step242)
    data.ViewPdfAfterSaving = False
    if os.path.exists(path):
        os.remove(path)
    r = ext.PublishTo3DPDF(data)
    if r != 0 or not os.path.exists(path):
        raise SwxError("PublishTo3DPDF -> swPublishTo3DPDFError_e %s" % r)
    return path


def publish_step242(doc, path):
    """Publish STEP 242 with PMI (IModelDocExtension.PublishSTEP242File2; SOLIDWORKS MBD licence).
    Check the result with step_pmi_count(path). Returns the path."""
    ext = doc.Extension
    data = ext.GetMBDSTEP242Data()
    if data is None:
        raise SwxError("GetMBDSTEP242Data returned nothing: SOLIDWORKS MBD add-in not available")
    data = cast(data, "IMBDSTEP242Data")
    data.PublishFileName = path
    if os.path.exists(path):
        os.remove(path)
    r = ext.PublishSTEP242File2(data)
    if not os.path.exists(path):
        raise SwxError("PublishSTEP242File2 -> swStep242Error_e %s" % r)
    return path


def step_pmi_count(path):
    """Count PMI entities in a STEP file: {'schema' (e.g. AP242...), 'dimensions' (DIMENSIONAL_SIZE +
    DIMENSIONAL_LOCATION), 'tolerances' (geometric tolerance entities), 'datums' (DATUM entities),
    'annotations' (graphical ANNOTATION_OCCURRENCE entities)}."""
    import re
    t = open(path, encoding="utf-8", errors="replace").read()
    m = re.search(r"FILE_SCHEMA\s*\(\s*\(\s*'([^']*)'", t)
    c = lambda rx: len(re.findall(rx, t))
    return {"schema": m.group(1) if m else None,
            "dimensions": c(r"=\s*\(?\s*DIMENSIONAL_(SIZE|LOCATION)\b"),
            "tolerances": c(r"\b(FLATNESS|POSITION|PERPENDICULARITY|PARALLELISM|ANGULARITY|SURFACE_PROFILE|"
                            r"LINE_PROFILE|CYLINDRICITY|ROUNDNESS|STRAIGHTNESS|SYMMETRY|COAXIALITY|"
                            r"CONCENTRICITY|CIRCULAR_RUNOUT|TOTAL_RUNOUT)_TOLERANCE\b"),
            "datums": c(r"=\s*DATUM\s*\("),
            "annotations": c(r"ANNOTATION_OCCURRENCE\b|ANNOTATION_PLANE\b")}


def publish_edrawings(doc, path):
    """Save the model as an eDrawings file (.eprt / .easm) - annotation views and DimXpert annotations
    travel with it. Plain SaveAs: needs no MBD licence. Returns the path."""
    if os.path.exists(path):
        os.remove(path)
    save_as(doc, path, copy=True)
    if not os.path.exists(path):
        raise SwxError("eDrawings export failed: %s" % path)
    return path


# ---------------------------------------------------------------- installed user help (concepts)
def sw_help(topic=None, grep=None, book="sldworks"):
    """Read the installed SOLIDWORKS USER help (<install>\\lang\\english\\<book>.chm; 'sldworks' = the main
    help, 'otmbdov' / 'otadvmbd' = the MBD tutorials). First use decompiles the book into the temp folder
    (about 20 s, 12 000 topics); nothing is written under the install.
      sw_help("c_discrete_dimxpert_feature_types")  -> plain text of that topic (the .htm may be omitted)
      sw_help(grep="linked pattern")                -> [topic file names whose text matches the regex]
      sw_help()                                     -> the folder with the decompiled .htm files
    Take MBD concepts from these topics (mbd.md 6 names them), not from memory."""
    import html
    import re
    import shutil
    import subprocess
    import tempfile
    import time
    root = os.path.join(tempfile.gettempdir(), "swx_help", book)
    if not (os.path.isdir(root) and any(n.endswith(".htm") for n in os.listdir(root))):
        src = os.path.join(swx.SW_DIR, "lang", "english", book + ".chm")
        if not os.path.exists(src):
            raise SwxError("no help file %s" % src)
        os.makedirs(root, exist_ok=True)
        tmp = tempfile.mkdtemp(prefix="swchm")          # hh.exe cannot handle spaces in the source path
        shutil.copy(src, os.path.join(tmp, book + ".chm"))
        subprocess.run([os.path.join(os.environ["WINDIR"], "hh.exe"), "-decompile", root, os.path.join(tmp, book + ".chm")])
        n0 = -1
        for _ in range(60):                             # hh.exe may return before it has finished writing
            n1 = len(os.listdir(root))
            if n1 and n1 == n0:
                break
            n0 = n1
            time.sleep(1.0)
        shutil.rmtree(tmp, ignore_errors=True)
        if not any(n.endswith(".htm") for n in os.listdir(root)):
            raise SwxError("could not decompile %s" % src)

    def text(path):
        t = open(path, encoding="utf-8", errors="replace").read()
        t = re.sub(r"(?is)<(script|style).*?</\1>", "", t)
        t = re.sub(r"(?i)<(br|/p|/li|/tr|/td|/h\d)[^>]*>", "\n", t)
        t = html.unescape(re.sub(r"<[^>]+>", "", t))
        return re.sub(r"[ \t]+", " ", re.sub(r"\n\s*\n+", "\n", t)).strip()

    if grep:
        rx = re.compile(grep, re.I)
        return sorted(n for n in os.listdir(root) if n.endswith(".htm") and rx.search(text(os.path.join(root, n))))
    if topic is None:
        return root
    name = topic if topic.lower().endswith(".htm") else topic + ".htm"
    hit = [n for n in os.listdir(root) if n.lower() == name.lower()]
    if not hit:
        raise SwxError("no help topic %s in %s (try sw_help(grep=...))" % (name, root))
    return text(os.path.join(root, hit[0]))
