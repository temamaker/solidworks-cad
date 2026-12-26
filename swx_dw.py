"""swx_dw - drawing helpers for the swx SOLIDWORKS library.

    from swx import *
    from swx_dw import *

Units as in swx: mm, degrees, mm^2. SHEET coordinates are mm from the lower-left corner of the
sheet (paper mm, whatever the sheet scale). Read modules/drawings.md first: it has the workflow,
the conventions that were measured (not guessed) and the API dead ends.
Every helper here was run against SOLIDWORKS 2025 (tests/test_dw.py).

Objects: `dw` is the drawing as returned by new_drawing/open_drawing (typed IModelDoc2);
a view is a typed IView (from model_view, views(dw), view(dw, name) ...).
"""
import math
import os

from swx import *          # noqa: F401,F403
from swx import _feat, _edge_desc      # noqa: F401

PAPER = {"A": (0, 279.4, 215.9), "AV": (1, 215.9, 279.4), "B": (2, 431.8, 279.4), "C": (3, 558.8, 431.8),
         "D": (4, 863.6, 558.8), "E": (5, 1117.6, 863.6), "A4": (6, 297, 210), "A4V": (7, 210, 297),
         "A3": (8, 420, 297), "A2": (9, 594, 420), "A1": (10, 841, 594), "A0": (11, 1189, 841)}   # swDwgPaperSizes_e
VIEW_TYPES = {1: "sheet", 2: "section", 3: "detail", 4: "projected", 5: "auxiliary", 6: "standard", 7: "named",
              8: "relative", 9: "detached", 10: "alternate"}                                      # swDrawingViewTypes_e
STD_VIEWS = {"front": "*Front", "back": "*Back", "left": "*Left", "right": "*Right", "top": "*Top",
             "bottom": "*Bottom", "iso": "*Isometric", "isometric": "*Isometric", "trimetric": "*Trimetric",
             "dimetric": "*Dimetric", "current": "*Current"}
DISPLAY = {"wireframe": 0, "hlv": 1, "hidden_visible": 1, "hlr": 2, "hidden_removed": 2, "shaded_edges": 3, "shaded": 4}


# ---------------------------------------------------------------- small maths (plain tuples)
def _sub(a, b): return tuple(x - y for x, y in zip(a, b))
def _add(a, b): return tuple(x + y for x, y in zip(a, b))
def _mul(a, k): return tuple(x * k for x in a)
def _dot(a, b): return sum(x * y for x, y in zip(a, b))
def _cross(a, b): return (a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0])
def _len(a): return math.sqrt(_dot(a, a))


def _unit(a):
    L = _len(a)
    if L < 1e-12:
        raise SwxError("zero-length vector")
    return _mul(a, 1.0 / L)


def _dd(dw):
    return cast(dw, "IDrawingDoc")


# ---------------------------------------------------------------- documents and sheets
def new_drawing(size="A3", scale=(1, 1), first_angle=False, template=None, sheet_format=None):
    """New drawing with one EMPTY sheet (no title block / sheet format unless sheet_format is a
    .slddrt path). size: "A4".."A0", "A".."E", "A4V", "AV" or (width_mm, height_mm).
    scale=(1, 2) is 1:2. Uses the default drawing template only as the document carrier.
    Automatic view scaling is a user option that silently changes the sheet scale when the first
    view is inserted - model_view() overrides it per view, the option itself is not touched."""
    sw = app()
    template = template or sw.GetUserPreferenceStringValue(K.swDefaultTemplateDrawing)
    if isinstance(size, str):
        code, w, h = PAPER[size.upper()]
    else:
        code, (w, h) = 12, size
    doc = cast(sw.NewDocument(template, code, w / 1e3, h / 1e3), "IModelDoc2")
    if doc is None:
        raise SwxError("NewDocument failed for drawing template %r" % template)
    sh = cast(_dd(doc).GetCurrentSheet(), "ISheet")
    if sheet_format:
        sh.SetProperties2(code, 12, scale[0], scale[1], first_angle, w / 1e3, h / 1e3, True)
        sh.SetTemplateName(sheet_format)
        sh.ReloadTemplate(False)
    else:
        sh.SetProperties2(code, 13, scale[0], scale[1], first_angle, w / 1e3, h / 1e3, True)
        sh.SetTemplateName("")
    doc.Extension.SetUserPreferenceInteger(K.swUnitSystem, 0, K.swUnitSystem_MMGS)
    doc.EditRebuild3()
    return doc


def open_drawing(path, silent=True):
    """Open a .SLDDRW (resolves the referenced models from the drawing's folder). -> IModelDoc2."""
    return open_doc(path, silent=silent)


def sheets(dw):
    """Sheet names in order."""
    return list(_dd(dw).GetSheetNames() or ())


def sheet(dw, name=None):
    """Typed ISheet (current sheet when name is None)."""
    s = _dd(dw).Sheet(name) if name else _dd(dw).GetCurrentSheet()
    if s is None:
        raise SwxError("no sheet %r; sheets: %s" % (name, sheets(dw)))
    return cast(s, "ISheet")


def sheet_info(dw, name=None):
    """{'name', 'size_mm', 'scale' (num, den), 'first_angle', 'format' (sheet-format file or '')}."""
    s = sheet(dw, name)
    p = s.GetProperties2()
    return {"name": s.GetName(), "size_mm": (p[5] * 1e3, p[6] * 1e3), "scale": (p[2], p[3]),
            "first_angle": bool(p[4]), "format": s.GetTemplateName() or "", "paper": int(p[0])}


def set_sheet(dw, name=None, scale=None, size=None, first_angle=None):
    """Change the scale (num, den), size or projection type of a sheet. Views that use the sheet
    scale follow; views with their own scale do not."""
    s = sheet(dw, name)
    p = list(s.GetProperties2())
    if scale:
        p[2], p[3] = scale
    if size:
        if isinstance(size, str):
            p[0], w, h = PAPER[size.upper()]
        else:
            p[0], (w, h) = 12, size
        p[5], p[6] = w / 1e3, h / 1e3
    if first_angle is not None:
        p[4] = first_angle
    s.SetProperties2(int(p[0]), int(p[1]), p[2], p[3], bool(p[4]), p[5], p[6], bool(p[7]))
    dw.EditRebuild3()
    return sheet_info(dw, name)


def add_sheet(dw, name, size="A3", scale=(1, 1), first_angle=False):
    """Add an empty sheet (no format) and make it current."""
    if isinstance(size, str):
        code, w, h = PAPER[size.upper()]
    else:
        code, (w, h) = 12, size
    ok = _dd(dw).NewSheet4(name, code, 13, scale[0], scale[1], first_angle, "", w / 1e3, h / 1e3, "",
                           0, 0, 0, 0, 0, 0)
    if not ok:
        raise SwxError("NewSheet4 failed for %r" % name)
    return sheet(dw, name)


def activate_sheet(dw, name):
    if not _dd(dw).ActivateSheet(name):
        raise SwxError("could not activate sheet %r; sheets: %s" % (name, sheets(dw)))
    return sheet(dw, name)


# ---------------------------------------------------------------- views: listing and properties
def views(dw, sheet_name=None):
    """Typed IView list of the drawing views on a sheet (current sheet by default), in tree order."""
    want = sheet_name or sheet(dw).GetName()
    for group in (_dd(dw).GetViews() or ()):
        group = casts(group, "IView")
        if group and group[0].Name == want:
            return group[1:]
    return []


def view(dw, name):
    """View by its tree name ('Drawing View1', 'Section View A-A' ...) on any sheet."""
    for group in (_dd(dw).GetViews() or ()):
        for v in casts(group, "IView")[1:]:
            if v.Name == name:
                return v
    raise SwxError("no view %r" % name)


def view_info(v):
    """Everything about a view in one dict: name, type, position (sheet mm, the view centre), scale,
    angle (deg, counter-clockwise on the sheet), outline box (sheet mm), model path, configuration,
    orientation name, base view name, projected-dimension flag, display mode."""
    o = v.GetOutline()
    base = v.GetBaseView()
    return {"name": v.Name, "type": VIEW_TYPES.get(v.Type, v.Type), "pos": tuple(x * 1e3 for x in v.Position),
            "scale": v.ScaleDecimal, "use_sheet_scale": bool(v.UseSheetScale), "angle": math.degrees(v.Angle),
            "outline": ((o[0] * 1e3, o[1] * 1e3), (o[2] * 1e3, o[3] * 1e3)),
            "model": v.GetReferencedModelName(), "config": v.ReferencedConfiguration,
            "orientation": v.GetOrientationName(), "base": cast(base, "IView").Name if base is not None else None,
            "projected_dims": bool(v.ProjectedDimensions), "display": v.GetDisplayMode2()}


def set_view(dw, v, pos=None, scale=None, angle=None, display=None, tangent_edges=None, config=None,
             projected_dims=None, lock_position=None):
    """Change view properties. pos=(x, y) sheet mm of the view centre (aligned child views only
    move along their alignment); scale=0.5 or (1, 2) (None keeps; 'sheet' = use sheet scale);
    angle = absolute rotation in degrees, counter-clockwise (dependent views rotate with it only
    through the UI option - check them); display in DISPLAY ('hlr', 'hlv', 'wireframe', 'shaded',
    'shaded_edges'); tangent_edges: 'visible' | 'font' | 'removed'; config = configuration name;
    projected_dims: True = Projected, False = True (the Dimension Type box of the view)."""
    if scale is not None:
        if scale == "sheet":
            v.UseSheetScale = True
        else:
            v.UseSheetScale = False
            v.ScaleDecimal = scale[0] / scale[1] if isinstance(scale, (tuple, list)) else float(scale)
    if angle is not None:
        v.Angle = math.radians(angle)
    if config is not None:
        v.ReferencedConfiguration = config
    if projected_dims is not None and bool(v.ProjectedDimensions) != bool(projected_dims):
        v.ProjectedDimensions = bool(projected_dims)      # NOTE: SOLIDWORKS deletes the view's existing reference dimensions
    if display is not None:
        v.SetDisplayMode4(False, DISPLAY[display], False, True, False)
    if tangent_edges is not None:
        v.SetDisplayTangentEdges2({"visible": 1, "font": 2, "removed": 3}[tangent_edges])   # swDisplayTangentEdges_e
    if pos is not None:
        v.Position = dbl_array([pos[0] / 1e3, pos[1] / 1e3])
    if lock_position is not None:
        v.PositionLocked = bool(lock_position)
    dw.EditRebuild3()
    return view_info(v)


def select_view(dw, v, append=False):
    """Select the view itself (as the UI does by clicking its border)."""
    if not dw.Extension.SelectByID2(v.Name, "DRAWINGVIEW", 0, 0, 0, append, 0, None, 0):
        raise SwxError("could not select view %r" % v.Name)
    return True


def delete_view(dw, v):
    select_view(dw, v)
    dw.Extension.DeleteSelection2(0)


# ---------------------------------------------------------------- views: model geometry <-> sheet
def view_matrix(v):
    """(R, t, s): sheet_m = s * (p_model_m . R) + t, R as 3 rows (row-vector convention). Includes
    the view's scale, position and rotation. Row i of R is where model axis i points on the sheet
    (x right, y up, z towards the reader)."""
    a = cast(v.ModelToViewTransform, "IMathTransform").ArrayData
    return (a[0:3], a[3:6], a[6:9]), a[9:12], a[12]


def to_sheet(v, p):
    """Model point (mm, in the coordinates of the view's model document) -> sheet (x, y) mm."""
    R, t, s = view_matrix(v)
    return tuple(s * sum(p[i] * R[i][k] for i in range(3)) + t[k] * 1e3 for k in range(2))


def view_dir(v):
    """Unit vectors of the view in MODEL axes: (right, up, towards_reader). `towards_reader` is the
    direction the viewer is on (the view looks along its negative)."""
    R, t, s = view_matrix(v)
    return tuple(tuple(R[i][k] for i in range(3)) for k in range(3))


def sheet_angle(v, p1, p2):
    """Angle (deg, -180..180, counter-clockwise from sheet +x) of the model segment p1->p2 as it
    is drawn in the view."""
    a, b = to_sheet(v, p1), to_sheet(v, p2)
    return math.degrees(math.atan2(b[1] - a[1], b[0] - a[0]))


def projected_angle(v, e1, e2):
    """Angle in degrees (0..180) between two model directions/segments AS DRAWN in the view - what
    a 'Projected' angular dimension shows. e = (p1, p2) or a view_edges() dict.
    true_angle() gives the 3D angle that a 'True' dimension shows; they differ in pictorial views."""
    def d(e):
        if isinstance(e, dict):
            e = (e["p1"], e["p2"])
        a, b = to_sheet(v, e[0]), to_sheet(v, e[1])
        return (b[0] - a[0], b[1] - a[1])
    a, b = d(e1), d(e2)
    c = (a[0] * b[0] + a[1] * b[1]) / (math.hypot(*a) * math.hypot(*b))
    return math.degrees(math.acos(max(-1.0, min(1.0, c))))


def true_angle(e1, e2):
    """3D angle in degrees (0..180) between two model segments (p1, p2) or view_edges() dicts."""
    def d(e):
        if isinstance(e, dict):
            e = (e["p1"], e["p2"])
        return _sub(e[1], e[0])
    a, b = d(e1), d(e2)
    c = _dot(a, b) / (_len(a) * _len(b))
    return math.degrees(math.acos(max(-1.0, min(1.0, c))))


def _vertex_shift(v):
    """IVertex.GetPoint() of a vertex handed out by IView.GetVisibleEntities2 is NOT the model point:
    it comes translated by the view's Position, p_returned = p_model + (Position.x, Position.y, 0)
    [metres, in the owning part's space]. Measured in every view type (standard, projected,
    auxiliary, detail, section, relative, alternate position; part and assembly views). Edges
    (GetCurveParams2) and silhouette edges are not affected. Returns the shift in mm."""
    pos = v.Position
    return (pos[0] * 1e3, pos[1] * 1e3, 0.0)


def _edge_dict(v, e, comp=None):
    d = _edge_desc(cast(e, "IEdge"))                 # swx: obj, type, p1, p2, mid, length (+center/axis/radius)
    m = (lambda p: comp_to_asm(comp, p)) if comp is not None else (lambda p: p)
    if d.get("type") == "circle":
        d["s_center"] = to_sheet(v, m(d["center"]))
        d["full"] = math.dist(d["p1"], d["p2"]) < 1e-6
    if d.get("mid") is None:
        d["mid"] = tuple((a + b) / 2.0 for a, b in zip(d["p1"], d["p2"]))
    d["s1"], d["s2"], d["s_mid"] = to_sheet(v, m(d["p1"])), to_sheet(v, m(d["p2"])), to_sheet(v, m(d["mid"]))
    d["s_length"] = math.hypot(d["s2"][0] - d["s1"][0], d["s2"][1] - d["s1"][1])
    d["s_angle"] = math.degrees(math.atan2(d["s2"][1] - d["s1"][1], d["s2"][0] - d["s1"][0]))
    return d


def view_components(v):
    """Components that are at least partly visible in an assembly view, as full typed IComponent2
    (.Name2, .GetPathName(), transform via swx.comp_to_asm); [] for a part view.
    (IView.GetVisibleComponents returns stripped objects without a transform - not used here.)"""
    out = []
    for dc in (v.GetVisibleDrawingComponents() or ()):
        c = cast(dc, "IDrawingComponent").Component
        if c is not None:
            out.append(cast(c, "IComponent2"))
    return out


def drawing_components(v):
    """Every component of an assembly view (visible or hidden in it) as {'name' (Name2), 'obj'
    (IDrawingComponent), 'visible'}, walking the view's component tree."""
    out = []

    def walk(dc):
        for ch in (dc.GetChildren() or ()):
            ch = cast(ch, "IDrawingComponent")
            comp = ch.Component
            out.append({"name": cast(comp, "IComponent2").Name2 if comp is not None else ch.Name, "obj": ch,
                        "visible": bool(ch.Visible)})
            walk(ch)
    root = v.RootDrawingComponent
    if root is not None:
        walk(cast(root, "IDrawingComponent"))
    return out


def show_component(dw, v, name, visible=True):
    """Hide/show a component in ONE view (Name2 as in drawing_components, e.g. 'Nozzle-1' or
    'SUB_trigger-1/Plunger-1'; hiding a sub-assembly hides its children). Other views and the
    model are untouched. A hidden component still counts in the BOM."""
    hit = [c for c in drawing_components(v) if c["name"] == name]
    if not hit:
        raise SwxError("no component %r in view %s" % (name, v.Name))
    for c in hit:
        c["obj"].Visible = bool(visible)
    dw.EditRebuild3()
    return [c["name"] for c in drawing_components(v) if not c["visible"]]


def view_edges(v, comp=None, silhouettes=False):
    """Visible model edges of a view (HLR result) as dicts: obj (IEdge, selectable with
    select_in_view), type line/circle/other, p1, p2, mid (MODEL mm, in the coordinates of the part
    that owns the edge), length (true 3D mm), s1, s2, s_mid (SHEET mm), s_length (mm on paper, i.e.
    projected and scaled), s_angle (deg on the sheet), circles also center/axis/radius/s_center and
    full (True = closed circle, e.g. a hole; False = arc).
    Part views: comp=None. Assembly views: comp = one of view_components(v) (p1/p2/mid/center
    are then in that component's own part space; the s_* sheet values are mapped through the
    component's placement, i.e. they are where the edge really is on the paper). Section views list the edges of the CUT body, including the edges
    of the section faces. Stale after any change to the view.
    Slow on big views (several COM calls per edge): wrap the call in `with fast_api():`, pass comp=
    to read one component, and ask for silhouettes only when needed (those that cannot give their
    end points are skipped)."""
    if silhouettes:
        out = []
        for e in (v.GetVisibleEntities2(comp, 4) or ()):
            try:
                out.append(_silhouette_dict(v, e, comp))
            except Exception:
                continue          # some silhouette edges have no start/end point (GetStartPoint throws): skipped
        return out
    es = v.GetVisibleEntities2(comp, 1) or ()
    return [_edge_dict(v, e, comp) for e in es]


def _silhouette_dict(v, e, comp=None):
    """Silhouette 'edges' (the outline of a cylinder seen from the side ...) are ISilhouetteEdge, not
    IEdge: only end points are known. Same keys as view_edges where they make sense, type
    'silhouette'; obj is selectable with select_in_view (dimensions, note/balloon leaders)."""
    e = cast(e, "ISilhouetteEdge")
    p1 = tuple(c * 1e3 for c in cast(e.GetStartPoint(), "IMathPoint").ArrayData)
    p2 = tuple(c * 1e3 for c in cast(e.GetEndPoint(), "IMathPoint").ArrayData)
    m = (lambda p: comp_to_asm(comp, p)) if comp is not None else (lambda p: p)
    d = {"obj": e, "type": "silhouette", "silhouette": True, "p1": p1, "p2": p2,
         "mid": tuple((a + b) / 2.0 for a, b in zip(p1, p2)), "length": math.dist(p1, p2)}
    d["s1"], d["s2"], d["s_mid"] = to_sheet(v, m(p1)), to_sheet(v, m(p2)), to_sheet(v, m(d["mid"]))
    d["s_length"] = math.hypot(d["s2"][0] - d["s1"][0], d["s2"][1] - d["s1"][1])
    d["s_angle"] = math.degrees(math.atan2(d["s2"][1] - d["s1"][1], d["s2"][0] - d["s1"][0]))
    return d


def view_faces(v, comp=None):
    """Visible model faces of a view as swx face dicts (see swx.face_desc) plus 'obj'."""
    out = []
    for f in (v.GetVisibleEntities2(comp, 3) or ()):
        f = cast(f, "IFace2")
        d = face_desc(f)
        d["obj"] = f
        out.append(d)
    return out


def view_vertices(v, comp=None):
    """Visible vertices: [{'obj', 'p' (model mm; component part space with comp), 's' (sheet mm)}].
    With comp, 's' is mapped through the component's placement in the assembly's ACTIVE
    configuration - in an alternate-position view use 'p' to identify the vertex, not 's'."""
    out = []
    sh = _vertex_shift(v)                             # GetPoint() comes translated by the view position
    for x in (v.GetVisibleEntities2(comp, 2) or ()):
        x = cast(x, "IVertex")
        p = _sub(tuple(c * 1e3 for c in x.GetPoint()), sh)
        out.append({"obj": x, "p": p, "s": to_sheet(v, comp_to_asm(comp, p) if comp is not None else p)})
    return out


def select_in_view(dw, v, obj, append=False, mark=0):
    """Select a model edge/face/vertex/component or sketch segment IN a drawing view (the same
    entity can be shown in several views; the view is part of the selection)."""
    sm = cast(dw.SelectionManager, "ISelectionMgr")
    if not append:
        dw.ClearSelection2(True)
    sd = sm.CreateSelectData()
    sd.Mark = mark
    sd.View = v
    if hasattr(obj, "GetStartPoint") and hasattr(obj, "GetFace") and hasattr(obj, "Select2"):   # ISilhouetteEdge
        if not obj.Select2(True, sd):
            raise SwxError("could not select the silhouette edge in view %s" % v.Name)
        return True
    ent = cast(obj, "IEntity") if not hasattr(obj, "Select4") else obj
    try:
        ok = ent.Select4(True, sd)
    except Exception:
        ok = False
    if not ok:
        n = sm.GetSelectedObjectCount2(-1)
        sm.AddSelectionListObject(getattr(obj, "_oleobj_", obj), sd)
        ok = sm.GetSelectedObjectCount2(-1) == n + 1
    if not ok:
        raise SwxError("could not select %r in view %s" % (obj, v.Name))
    return True


# ---------------------------------------------------------------- views: creation
def _scale_guard():
    """Context: switch 'automatic scaling of new views' off for the block and restore it."""
    class G:
        def __enter__(self):
            self.old = app().GetUserPreferenceToggle(K.swAutomaticScaling3ViewDrawings)
            app().SetUserPreferenceToggle(K.swAutomaticScaling3ViewDrawings, False)

        def __exit__(self, *exc):
            app().SetUserPreferenceToggle(K.swAutomaticScaling3ViewDrawings, self.old)
            return False
    return G()


def _model_path(model):
    return model if isinstance(model, str) else model.GetPathName()


def model_view(dw, model, orientation="front", at=(100, 100), scale=None, config=None, display=None):
    """Insert a model view. model = path or open document (saved!). orientation = 'front', 'top',
    'right', 'left', 'back', 'bottom', 'iso', 'trimetric', 'dimetric' or the exact name of a named
    view of the model ('*Front', 'MyView'). at = sheet mm of the view centre. scale None = sheet
    scale; a number or (num, den) gives the view its own scale. Automatic view scaling is
    suppressed for the call so the sheet scale never changes behind your back."""
    name = STD_VIEWS.get(orientation.lower(), orientation)
    with _scale_guard():
        v = _dd(dw).CreateDrawViewFromModelView3(_model_path(model), name, at[0] / 1e3, at[1] / 1e3, 0)
    if v is None:
        raise SwxError("CreateDrawViewFromModelView3 failed (%s, %r): is the model saved, does the named view exist?"
                       % (_model_path(model), name))
    v = cast(v, "IView")
    if config or scale is not None or display:
        set_view(dw, v, scale=scale, config=config, display=display)
    return v


def three_view(dw, model, first_angle=None):
    """Standard 3 views (front, top, right for third angle; front, top, left placement for first
    angle - the sheet's projection type decides unless first_angle is given). Returns the views."""
    before = {x.Name for x in views(dw)}
    fa = sheet_info(dw)["first_angle"] if first_angle is None else first_angle
    with _scale_guard():
        ok = (_dd(dw).Create1stAngleViews2 if fa else _dd(dw).Create3rdAngleViews2)(_model_path(model))
    if not ok:
        raise SwxError("standard 3 view failed for %s" % _model_path(model))
    return [x for x in views(dw) if x.Name not in before]


# ---------------------------------------------------------------- export
def export_sheet(dw, path, dpi=200, sheet_name=None):
    """Export the current sheet (or sheet_name) to .png / .pdf / .dxf / .dwg / .tif / .jpg by
    extension. THE way to look at a drawing: export a PNG and Read it. PNG/TIF/JPG are rendered as
    a print capture at `dpi` (SOLIDWORKS' TIFF export options are set for the call and restored);
    plain SaveAs to .png without this is a 1-bit screen grab of about 900 px."""
    path = os.path.abspath(path)
    ext = os.path.splitext(path)[1].lower()
    if sheet_name and sheet_name != sheet(dw).GetName():
        activate_sheet(dw, sheet_name)
    sw = app()
    activate(dw)
    dw.ClearSelection2(True)
    if ext in (".png", ".tif", ".tiff", ".jpg", ".jpeg"):
        from PIL import Image
        si = sheet_info(dw)
        old = tiff_settings()
        tif = os.path.splitext(path)[0] + "__tmp.tif"
        try:
            sw.SetUserPreferenceIntegerValue(K.swTiffScreenOrPrintCapture, 1)       # print capture
            sw.SetUserPreferenceIntegerValue(K.swTiffPrintDPI, int(dpi))
            sw.SetUserPreferenceIntegerValue(K.swTiffImageType, 2)                  # RGB
            sw.SetUserPreferenceIntegerValue(K.swTiffCompressionScheme, 0)
            sw.SetUserPreferenceIntegerValue(K.swTiffPrintPaperSize, 12)            # user defined
            sw.SetUserPreferenceDoubleValue(K.swTiffPrintDrawingPaperWidth, si["size_mm"][0] / 1e3)
            sw.SetUserPreferenceDoubleValue(K.swTiffPrintDrawingPaperHeight, si["size_mm"][1] / 1e3)
            sw.SetUserPreferenceToggle(K.swTiffPrintScaleToFit, True)
            ok, err, warn = dw.Extension.SaveAs3(tif, 0, K.swSaveAsOptions_Silent | K.swSaveAsOptions_Copy,
                                                 None, None, 0, 0)
        finally:
            tiff_settings(old)
        if not ok or not os.path.exists(tif):
            raise SwxError("image export failed: swFileSaveError_e=%s" % err)
        im = Image.open(tif)
        im.load()
        im.convert("RGB").save(path)
        im.close()
        os.remove(tif)
        return path
    data = None
    if ext == ".pdf":
        data = sw.GetExportFileData(1)                                              # swExportPdfData
        if data is not None:
            data = cast(data, "IExportPdfData")
            data.SetSheets(1, None)                                                 # swExportData_ExportCurrentSheet
            data.ViewPdfAfterSaving = False
    ok, err, warn = dw.Extension.SaveAs3(path, 0, K.swSaveAsOptions_Silent | K.swSaveAsOptions_Copy, data, None, 0, 0)
    if not ok:
        raise SwxError("export failed: swFileSaveError_e=%s warning=%s path=%s" % (err, warn, path))
    return path


def tiff_settings(restore=None):
    """Read (restore=None) or write back the TIFF/PNG export options export_sheet() changes:
    {'capture', 'dpi', 'image_type', 'compression', 'paper_size' (selector; 12 = user defined),
     'custom_width', 'custom_height' (metres - the USER-DEFINED size, whatever the selector says),
     'scale_to_fit'}.
    The width/height getters answer with the size of the SELECTED standard paper unless the
    selector is 12, and a write is refused unless it is 12: so the custom size is read and written
    with the selector switched to 12 for a moment, and the selector is put back last. Saving only
    the raw getters loses the custom size (it read back 0.2159 x 0.2794 instead of 0.1 x 0.1)."""
    sw = app()
    gi, si_ = sw.GetUserPreferenceIntegerValue, sw.SetUserPreferenceIntegerValue
    gd, sd = sw.GetUserPreferenceDoubleValue, sw.SetUserPreferenceDoubleValue
    ints = (("capture", K.swTiffScreenOrPrintCapture), ("dpi", K.swTiffPrintDPI), ("image_type", K.swTiffImageType),
            ("compression", K.swTiffCompressionScheme))
    if restore is None:
        d = {k: gi(c) for k, c in ints}
        d["paper_size"] = gi(K.swTiffPrintPaperSize)
        if d["paper_size"] != 12:
            si_(K.swTiffPrintPaperSize, 12)
        d["custom_width"] = gd(K.swTiffPrintDrawingPaperWidth)
        d["custom_height"] = gd(K.swTiffPrintDrawingPaperHeight)
        if d["paper_size"] != 12:
            si_(K.swTiffPrintPaperSize, d["paper_size"])
        d["scale_to_fit"] = bool(sw.GetUserPreferenceToggle(K.swTiffPrintScaleToFit))
        return d
    for k, c in ints:
        si_(c, restore[k])
    si_(K.swTiffPrintPaperSize, 12)
    sd(K.swTiffPrintDrawingPaperWidth, restore["custom_width"])
    sd(K.swTiffPrintDrawingPaperHeight, restore["custom_height"])
    si_(K.swTiffPrintPaperSize, restore["paper_size"])
    sw.SetUserPreferenceToggle(K.swTiffPrintScaleToFit, restore["scale_to_fit"])
    return tiff_settings()


REL_DIRS = {"front": 0, "right": 1, "top": 2, "back": 3, "left": 4, "bottom": 5}     # swRelativeViewCreationDirection_e


def relative_view(dw, model_doc, face_a, face_b, at=(100, 100), a="front", b="right", scale=None):
    """Relative-to-model view: the model is shown so that planar face `face_a` (object from
    faces(model_doc)) faces the reader as `a` ('front' = towards the reader, 'top' = up ...) and
    face_b points to `b`. The two faces must be perpendicular. THE tool for a part that sits
    skew in its own coordinate system (imported bodies): its standard views are all oblique.
    model_doc must be open (the faces are selected in its window); the drawing is re-activated.
    Faces may be objects or faces() dicts. Non-perpendicular or non-planar faces RAISE (SOLIDWORKS
    would silently make a plain front view)."""
    fa, fb = (cast(f["obj"] if isinstance(f, dict) else f, "IFace2") for f in (face_a, face_b))
    for f in (fa, fb):
        if not cast(f.GetSurface(), "ISurface").IsPlane():
            raise SwxError("relative_view needs two PLANAR faces")
    dot = sum(x * y for x, y in zip(fa.Normal, fb.Normal))
    if abs(dot) > 1e-6:
        raise SwxError("relative_view: the faces are not perpendicular (normals at %.4f deg) - use normal_view() for a "
                       "view normal to one face" % math.degrees(math.acos(max(-1.0, min(1.0, dot)))))
    activate(model_doc)
    select_obj(model_doc, fa, mark=1)
    select_obj(model_doc, fb, append=True, mark=2)
    activate(dw)
    with _scale_guard():
        v = _dd(dw).CreateRelativeView(model_doc.GetPathName(), at[0] / 1e3, at[1] / 1e3, REL_DIRS[a], REL_DIRS[b])
    if v is None:
        raise SwxError("CreateRelativeView failed - faces not planar/perpendicular, or the model is not saved")
    v = cast(v, "IView")
    if scale is not None:
        set_view(dw, v, scale=scale)
    return v


def normal_view(dw, model_doc, face, at=(100, 100), up=None, scale=None, name=None):
    """View looking square onto a planar face (its TRUE shape: true lengths, angles and areas) -
    whatever the face's orientation, with no second face or edge needed. The model gets a named
    view (`name`, default 'NormalTo<n>') whose orientation is computed from the face normal, and
    the drawing a model view of it.
      face : planar face object / faces() dict of model_doc (a part).
      up   : model direction that should point UP on the sheet (projected into the face plane);
             default = the model axis closest to lying in the face (Y preferred).
    Returns the IView; view_dir(v)[2] equals the face's outward normal (checked here).
    Use this instead of aux_view about an edge of another auxiliary view, which did not give the
    face-normal view in testing, and instead of relative_view when the model has no planar face
    perpendicular to the wanted one."""
    f = cast(face["obj"] if isinstance(face, dict) else face, "IFace2")
    if not cast(f.GetSurface(), "ISurface").IsPlane():
        raise SwxError("normal_view needs a planar face")
    n = _unit(tuple(f.Normal))
    if up is None:
        up = min(((0.0, 1.0, 0.0), (0.0, 0.0, 1.0), (1.0, 0.0, 0.0)), key=lambda a: (round(abs(_dot(a, n)), 6)))
    u = _sub(up, _mul(n, _dot(up, n)))
    if _len(u) < 1e-9:
        raise SwxError("`up` is parallel to the face normal")
    u = _unit(u)
    r = _cross(u, n)                                        # right = up x towards-reader
    activate(model_doc)
    mu = cast(app().GetMathUtility(), "IMathUtility")
    # row-vector convention (as view_matrix): row i = (right[i], up[i], n[i])
    arr = [r[0], u[0], n[0], r[1], u[1], n[1], r[2], u[2], n[2], 0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0]
    mv = cast(model_doc.ActiveView, "IModelView")
    mv.Orientation3 = mu.CreateTransform(dbl_array(arr))
    model_doc.GraphicsRedraw2()
    if name is None:
        k = 1
        have = set(model_doc.GetModelViewNames() or ())
        while "NormalTo%d" % k in have:
            k += 1
        name = "NormalTo%d" % k
    model_doc.NameView(name)
    activate(dw)
    v = model_view(dw, model_doc, name, at=at, scale=scale)
    d = view_dir(v)[2]
    if _dot(d, n) < 1 - 1e-6:
        delete_view(dw, v)
        raise SwxError("normal_view: the view came out looking along %r, not along the face normal %r" % (d, n))
    return v


def projected_view(dw, v, at, aligned=True):
    """Projected view of `v`, placed with its centre at `at` (sheet mm). The side decides the view,
    as in the UI: right of the parent = (third angle) right view, above = top view ...; a
    DIAGONAL position gives the isometric-type pictorial view seen from that corner (up-right of a
    front view = the standard isometric). Projection is relative to the parent AS DRAWN, i.e. it
    includes the parent's rotation on the sheet."""
    select_view(dw, v)
    p = _dd(dw).CreateUnfoldedViewAt3(at[0] / 1e3, at[1] / 1e3, 0, not aligned)
    if p is None:
        raise SwxError("CreateUnfoldedViewAt3 failed")
    dw.ClearSelection2(True)
    return cast(p, "IView")


def aux_view(dw, v, edge, at, label="A", arrow=True, flip=False, aligned=True):
    """Auxiliary view of `v` folded about a model edge (object or view_edges() dict) - the view
    looks perpendicular to that edge, in the plane of the parent view. flip=True looks from the
    other side."""
    select_in_view(dw, v, edge["obj"] if isinstance(edge, dict) else edge)
    a = _dd(dw).CreateAuxiliaryViewAt2(at[0] / 1e3, at[1] / 1e3, 0, not aligned, label, arrow, flip)
    if a is None:
        raise SwxError("CreateAuxiliaryViewAt2 failed (select a linear edge of the view)")
    dw.ClearSelection2(True)
    return cast(a, "IView")


def rotate_view(dw, v, angle):
    """Rotate a view on the sheet to the absolute angle (degrees, counter-clockwise)."""
    v.Angle = math.radians(angle)
    dw.EditRebuild3()
    return math.degrees(v.Angle)


def align_edge(dw, v, p1, p2, to=0.0):
    """Rotate the view so that the model segment p1->p2 (model mm; or pass a view_edges() dict as
    p1 and None as p2) is drawn at sheet angle `to` degrees (0 = horizontal pointing right,
    180 = horizontal pointing left, 90 = vertical up). Returns the new view angle. Equivalent to
    Tools > Align Drawing View > Horizontal Edge, but you choose which way the edge points."""
    if isinstance(p1, dict):
        p1, p2 = p1["p1"], p1["p2"]
    cur = sheet_angle(v, p1, p2)
    rotate_view(dw, v, math.degrees(v.Angle) + (to - cur))
    return math.degrees(v.Angle)


# ---------------------------------------------------------------- sketching on the sheet / in a view
class DrawSketch:
    """Sketch entities on the sheet or inside a view, in SHEET mm.

        s = DrawSketch(dw, v)          # v=None: the sheet's own sketch
        a = s.line((50, 60), (120, 60))
        s.close()

    Entities drawn with a view given BELONG to that view (they move/rotate/scale with it and can
    be dimensioned against its model edges, used as section lines, crop or detail profiles).
    s.model(p) converts a model point of the view to sheet mm. Coordinates are converted with the
    view sketch's own transform, so rotated and scaled views are handled."""

    def __init__(self, dw, v=None):
        self.dw, self.v = dw, v
        dd = _dd(dw)
        if v is None:
            dd.ActivateSheet(sheet(dw).GetName())
            self.T = None
        else:
            if not dd.ActivateView(v.Name):
                raise SwxError("could not activate view %r" % v.Name)
            self.T = cast(cast(v.GetSketch(), "ISketch").ModelToSketchTransform, "IMathTransform").ArrayData
        self.sm = dw.SketchManager
        self.old_snap = self.sm.AddToDB
        self.sm.AddToDB = True

    def to_sketch(self, p):
        """sheet mm -> the view sketch's metres."""
        x, y = p[0] / 1e3, p[1] / 1e3
        if self.T is None:
            return x, y
        a = self.T
        s = a[12]
        return (s * (x * a[0] + y * a[3]) + a[9], s * (x * a[1] + y * a[4]) + a[10])

    def model(self, p):
        """model mm (of the view's model) -> sheet mm."""
        return to_sheet(self.v, p)

    def _chk(self, seg, what):
        if seg is None:
            raise SwxError("could not sketch %s" % what)
        return cast(seg, "ISketchSegment")

    def line(self, p1, p2, construction=False):
        a, b = self.to_sketch(p1), self.to_sketch(p2)
        seg = self._chk(self.sm.CreateLine(a[0], a[1], 0, b[0], b[1], 0), "line")
        if construction:
            seg.ConstructionGeometry = True
        return seg

    def polyline(self, pts, closed=False):
        segs = [self.line(pts[i], pts[i + 1]) for i in range(len(pts) - 1)]
        if closed:
            segs.append(self.line(pts[-1], pts[0]))
        return segs

    def rect(self, p1, p2):
        return self.polyline([p1, (p2[0], p1[1]), p2, (p1[0], p2[1])], closed=True)

    def circle(self, c, r):
        a = self.to_sketch(c)
        k = (self.T[12] if self.T else 1.0)
        return self._chk(self.sm.CreateCircleByRadius(a[0], a[1], 0, r / 1e3 * k), "circle")

    def spline(self, pts, closed=True):
        flat = []
        for p in list(pts) + ([pts[0]] if closed else []):
            a = self.to_sketch(p)
            flat += [a[0], a[1], 0.0]
        return self._chk(self.sm.CreateSpline2(dbl_array(flat), False), "spline")

    def close(self):
        self.sm.AddToDB = self.old_snap
        self.dw.ClearSelection2(True)
        _dd(self.dw).ActivateSheet(sheet(self.dw).GetName())


def sketch_lines(dw, v=None):
    """Sketch segments of a view (or of the sheet when v is None):
    [{'obj' (ISketchSegment), 'name', 'type' (0 line, 1 arc, 2 ellipse, 3 spline ...), 'construction',
      's1', 's2' (SHEET mm end points; lines and arcs), 'angle' (deg on the sheet, lines), 'length' mm on paper}]."""
    if v is None:
        v = casts(_first_group(dw), "IView")[0]
    sk = cast(v.GetSketch(), "ISketch")
    inv = cast(cast(sk.ModelToSketchTransform, "IMathTransform").Inverse(), "IMathTransform").ArrayData

    def sheet_pt(pt):
        pt = cast(pt, "ISketchPoint")
        x, y, s = pt.X, pt.Y, inv[12]
        return ((s * (x * inv[0] + y * inv[3]) + inv[9]) * 1e3, (s * (x * inv[1] + y * inv[4]) + inv[10]) * 1e3)

    out = []
    for g in (sk.GetSketchSegments() or ()):
        g = cast(g, "ISketchSegment")
        d = {"obj": g, "name": g.GetName(), "type": g.GetType(), "construction": bool(g.ConstructionGeometry)}
        if d["type"] in (0, 1):
            q = cast(g, "ISketchLine") if d["type"] == 0 else cast(g, "ISketchArc")
            d["s1"], d["s2"] = sheet_pt(q.GetStartPoint2()), sheet_pt(q.GetEndPoint2())
            if d["type"] == 0:
                d["angle"] = math.degrees(math.atan2(d["s2"][1] - d["s1"][1], d["s2"][0] - d["s1"][0]))
                d["length"] = math.hypot(d["s2"][1] - d["s1"][1], d["s2"][0] - d["s1"][0])
        out.append(d)
    return out


def _first_group(dw):
    want = sheet(dw).GetName()
    for group in (_dd(dw).GetViews() or ()):
        g = casts(group, "IView")
        if g and g[0].Name == want:
            return group
    raise SwxError("current sheet not found")


def move_sketch_to_view(dw, v, seg_dicts=None):
    """Move sheet sketch lines INTO a view (what the UI does with cut, click the view, paste; a
    dimension between a model edge and a sketch line needs the line to belong to the view).
    The lines keep their position and angle on the sheet exactly. seg_dicts = entries of
    sketch_lines(dw) (default: every line on the sheet). Returns the new segments.
    Only lines are handled; annotations attached to the old line (a leader note) are left behind."""
    segs = [s for s in (seg_dicts if seg_dicts is not None else sketch_lines(dw)) if s["type"] == 0]
    for s in segs:
        dw.ClearSelection2(True)
        s["obj"].Select4(False, None)
        dw.Extension.DeleteSelection2(0)
    sk = DrawSketch(dw, v)
    new = [sk.line(s["s1"], s["s2"], s["construction"]) for s in segs]
    sk.close()
    return new


# ---------------------------------------------------------------- section / detail / crop / break ...
def section_view(dw, v, pts, at, label="A", flip=False, aligned_section=False, in_model=False, not_aligned=False,
                 depth=None):
    """Section view from a cutting line sketched in view `v`.
    pts: 2 points = straight section; 3+ points = one cutting line with corners: with
    aligned_section=False a STEPPED (offset/jogged) section whose pieces are all projected onto the
    viewing plane (keep the pieces horizontal/vertical to each other); with aligned_section=True
    and 3 points an ALIGNED section (second leg swung into the plane of the first... as the UI's
    Aligned type). Points are sheet mm, or model mm of the view's model with in_model=True.
    Direction (measured, same on first- and third-angle sheets): the reader stands on the LEFT
    of the line's travel p1->p2 and looks to the right, so the arrows point to the RIGHT of
    travel and the material on the right is what is drawn; flip=True reverses it. Left-to-right
    line = arrows down; to get arrows UP either flip or give the points right-to-left. Check with
    view_dir(result)[2] (unit vector, model space, pointing AT the reader). at = sheet mm centre of the new view. depth (mm) = distance
    section. Returns the section IView; measure it with section_faces()."""
    sk = DrawSketch(dw, v)
    P = [sk.model(p) for p in pts] if in_model else list(pts)
    segs = sk.polyline(P)
    dw.ClearSelection2(True)
    for i, s in enumerate(segs):
        if not s.Select4(i > 0, None):
            raise SwxError("could not select the section line")
    opts = (4 if flip else 0) | (2 if aligned_section else 0) | (1 if not_aligned else 0)
    sv = _dd(dw).CreateSectionViewAt5(at[0] / 1e3, at[1] / 1e3, 0, label, opts, None, (depth or 0) / 1e3)
    sk.close()
    if sv is None:
        raise SwxError("CreateSectionViewAt5 failed (cutting line must cross the model; stepped lines must be connected)")
    return cast(sv, "IView")


def section_faces(v):
    """Cut (hatched) faces of a section view / broken-out section: [{'obj' (IFace2), 'area' mm^2,
    'perimeter' mm, 'box' (model mm), 'normal', 's_box' ((xmin, ymin), (xmax, ymax)) sheet mm,
    'hatch' (IFaceHatch), 'edge_on' (True = seen as a line: jog plane of a stepped cut, fold sliver
    of an aligned section - not part of what the reader sees hatched)}], largest first.
    The face objects are temporary (they belong to the view's cut body): they cannot be selected
    or passed to IMeasure, and die at the next selection change - read area/perimeter from here. The areas are TRUE areas of the cut faces = what
    Tools > Measure shows when the hatched region is clicked. One hatched 'region' on paper can be
    several faces (one per piece of a stepped cutting line, or split by edges): add them up,
    choosing by s_box. In a stepped section each face lies in the plane of its own piece of the
    cutting line; all are parallel to the paper, so true = projected area."""
    out = []
    for h in (v.GetFaceHatches() or ()):
        h = cast(h, "IFaceHatch")
        f = cast(h.Face, "IFace2")
        if f is None:
            continue
        d = face_desc(f)
        d["obj"], d["hatch"] = f, h
        per = 0.0
        xs, ys = [], []
        for e in (f.GetEdges() or ()):
            ed = _edge_dict(v, e)
            per += ed["length"]
            for k in ("s1", "s2", "s_mid"):
                xs.append(ed[k][0]); ys.append(ed[k][1])
        d["perimeter"] = per
        d["s_box"] = ((min(xs), min(ys)), (max(xs), max(ys))) if xs else None
        d["edge_on"] = bool(xs) and min(max(xs) - min(xs), max(ys) - min(ys)) < 1e-6
        out.append(d)
    return sorted(out, key=lambda d: -d["area"])


def hatched_area(v, box=None):
    """Sum of the hatched cut faces a reader SEES in a section view (edge-on faces - the jog planes
    of a stepped line, the fold sliver of an aligned section - are left out), optionally only the
    faces lying completely inside the sheet-mm box ((x0, y0), (x1, y1)). Returns (area mm^2,
    perimeter sum mm, faces used). This is the number Tools > Measure gives when the hatched
    region(s) are clicked (Ctrl+click for several)."""
    fs = [f for f in section_faces(v) if not f["edge_on"]]
    if box is not None:
        (x0, y0), (x1, y1) = box
        e = 1e-6
        fs = [f for f in fs if f["s_box"][0][0] >= x0 - e and f["s_box"][1][0] <= x1 + e
              and f["s_box"][0][1] >= y0 - e and f["s_box"][1][1] <= y1 + e]
    return sum(f["area"] for f in fs), sum(f["perimeter"] for f in fs), fs


# ---------------------------------------------------------------- dimensions
def add_dim(dw, v, items, at, kind="auto", precision=None, projected=None):
    """Reference dimension in a view between/on model edges, vertices and sketch segments of that
    view. items: objects or dicts from view_edges/view_vertices/sketch_lines (1 edge = its length
    or diameter; 2 parallel edges = distance; 2 non-parallel lines = angle; 2 vertices = point to
    point). An item may be a (view, item) pair when it is drawn in ANOTHER view - e.g. the same
    vertex in a view and in its alternate-position view. at = text position,
    sheet mm - for an angle it chooses which of the four sectors is dimensioned, exactly as the
    mouse does: put it INSIDE the sector you want. kind: 'auto' | 'horizontal' | 'vertical'.
    projected: True/False sets the VIEW's dimension type (Projected / True) first - it is a
    property of the view, not of one dimension, and CHANGING it deletes the reference dimensions
    already in that view: decide the type before the first dimension (view_info(v)['projected_dims'];
    default Projected in orthographic views, True in isometric/relative pictorial views).
    Returns {'obj' (IDisplayDimension), 'name', 'value' (mm or degrees, full precision), 'text'}.
    SOLIDWORKS refuses most dimensions between entities of two DIFFERENT views (only a view and
    its own alternate position work): for e.g. the angle between a part in two positions take the
    component transforms instead (swx.comp_transform in each configuration; the angle between the
    rotated axes) - see the module document."""
    if projected is not None and bool(v.ProjectedDimensions) != bool(projected):
        v.ProjectedDimensions = bool(projected)           # changing the type DELETES the view's existing dimensions
    _dd(dw).ActivateView(v.Name)
    for i, it in enumerate(items):
        vv = v
        if isinstance(it, tuple) and len(it) == 2:        # (view, item): entity shown in another view (alternate position)
            vv, it = it
        select_in_view(dw, vv, it["obj"] if isinstance(it, dict) else it, append=i > 0)
    fn = {"auto": dw.AddDimension2, "horizontal": dw.AddHorizontalDimension2, "vertical": dw.AddVerticalDimension2}[kind]
    d = fn(at[0] / 1e3, at[1] / 1e3, 0)
    dw.ClearSelection2(True)
    if d is None:
        raise SwxError("dimension was not created for this selection")
    d = cast(d, "IDisplayDimension")
    if precision is not None:
        d.SetPrecision3(precision, -1, -1, -1)
    dw.GraphicsRedraw2()
    return dim_info(d)


def dim_info(d):
    """{'obj', 'name', 'value', 'text', 'angular', 'driven', 'precision'} of an IDisplayDimension.
    value is in mm or degrees at full precision; 'text' is that value rounded to the dimension's
    displayed decimals (mm / degrees - not converted to other document units)."""
    d = cast(d, "IDisplayDimension")
    di = cast(d.GetDimension2(0), "IDimension")
    ang = d.Type2 == 3                                     # swAngularDimension
    val = di.GetSystemValue2("")
    value = math.degrees(val) if ang else val * 1e3
    prec = d.GetPrimaryPrecision2()
    try:
        text = "%.*f" % (max(0, int(prec)), value)          # the number as the drawing shows it (document units assumed mm / deg)
    except Exception:
        text = repr(value)
    return {"obj": d, "name": di.FullName, "value": value, "text": text,
            "angular": ang, "driven": bool(di.DrivenState == 1), "precision": prec}


def view_dims(v):
    """All display dimensions of a view as dim_info dicts."""
    return [dim_info(d) for d in (v.GetDisplayDimensions() or ())]


def set_dim_precision(dw, d, decimals):
    """Number of decimals shown by a dimension (dict from add_dim/view_dims or IDisplayDimension)."""
    obj = d["obj"] if isinstance(d, dict) else d
    r = obj.SetPrecision3(decimals, -1, -1, -1)
    dw.GraphicsRedraw2()
    return r


# ---------------------------------------------------------------- tables: general
def _tbl(t):
    return cast(t["obj"] if isinstance(t, dict) else t, "ITableAnnotation")


def table_rows(t, hidden=False):
    """Whole table as displayed text: list of rows, each a list of strings (row 0 is normally the
    header - a BOM anchored bottom-up has its header LAST: check)."""
    t = _tbl(t)
    nr = t.TotalRowCount if hidden else t.RowCount
    nc = t.TotalColumnCount if hidden else t.ColumnCount
    return [[t.DisplayedText2(r, c, hidden) for c in range(nc)] for r in range(nr)]


def table_dicts(t):
    """Body rows as dicts keyed by the column titles (header row dropped)."""
    t = _tbl(t)
    titles = [t.GetColumnTitle2(c, False) for c in range(t.ColumnCount)]
    rows = table_rows(t)
    return [dict(zip(titles, r)) for r in rows if r != titles]


def table_set(dw, t, row, col, text):
    """Write a cell (0-based; a general table or a user/blank cell of a BOM). The stored text can
    contain links such as $PRP:"SW-File Name" - table_rows shows the evaluated text."""
    _tbl(t).SetText2(row, col, False, str(text))
    dw.EditRebuild3()
    return _tbl(t).DisplayedText2(row, col, False)


def table_text(t, row, col):
    """(displayed text, stored text) of a cell."""
    t = _tbl(t)
    return t.DisplayedText2(row, col, False), t.Text2(row, col, False)


def general_table(dw, rows, at=(20, 280), header=True):
    """Insert a general table on the current sheet filled from a list of row lists; top-left corner
    at `at` (sheet mm). Returns the ITableAnnotation."""
    nr, nc = len(rows), max(len(r) for r in rows)
    t = dw.Extension.InsertGeneralTableAnnotation(False, at[0] / 1e3, at[1] / 1e3, 1, "", nr, nc)
    if t is None:
        raise SwxError("InsertGeneralTableAnnotation failed")
    t = cast(t, "ITableAnnotation")
    for r, row in enumerate(rows):
        for c, val in enumerate(row):
            t.SetText2(r, c, False, str(val))
    dw.EditRebuild3()
    return t


def tables(dw, v=None):
    """Table annotations of the sheet (v=None) or of a view: [{'obj' (ITableAnnotation), 'type'
    (0 general, 2 BOM, 3 revision, 4 weldment cut list, 1 hole table ...), 'title', 'rows', 'cols'}].
    A BOM belongs to the VIEW it was inserted for... but its annotation is listed on the sheet."""
    owner = casts(_first_group(dw), "IView")[0] if v is None else v
    out = []
    for t in (owner.GetTableAnnotations() or ()):
        t = cast(t, "ITableAnnotation")
        out.append({"obj": t, "type": t.Type, "title": t.Title, "rows": t.RowCount, "cols": t.ColumnCount})
    return out


def table_add_row(dw, t, after=None):
    """Append a row (or insert after 0-based row `after`). Returns its index."""
    t = _tbl(t)
    ok = t.InsertRow(4, 0) if after is None else t.InsertRow(3, after)
    if not ok:
        raise SwxError("InsertRow failed")
    dw.EditRebuild3()
    return t.RowCount - 1 if after is None else after + 1


# ---------------------------------------------------------------- bill of materials
BOM_KINDS = {"parts": 1, "parts_only": 1, "top": 2, "top_level": 2, "indented": 3, "flattened": 4}   # swBomType_e
BOM_GROUPING = {"separate": 1, "one": 2, "same_name": 3}       # swPartConfigurationGroupingOption_e


def bom_template(name="bom-standard"):
    """Full path of an installed BOM template (bom-standard, bom-all, bom-material, bom-stock ...)."""
    if os.path.isabs(name) and os.path.exists(name):
        return name
    bases = [SW_DIR, app().GetExecutablePath(), os.path.dirname(app().GetExecutablePath())]
    for base in bases:
        for lang in ("english", app().GetCurrentLanguage()):
            p = os.path.join(base, "lang", lang, name + ".sldbomtbt")
            if os.path.exists(p):
                return p
    for folder in (app().GetUserPreferenceStringValue(K.swFileLocationsBOMTemplates) or "").split(";"):
        p = os.path.join(folder, name + ".sldbomtbt")
        if folder and os.path.exists(p):
            return p
    raise SwxError("BOM template %r not found under %s\\lang" % (name, SW_DIR))


def insert_bom(dw, v, kind="top", config=None, at=(300, 280), template="bom-standard", grouping="one",
               one_item_number=True, start=1, increment=1, follow_assembly_order=None, keep_item_numbers=False,
               numbering="detailed"):
    """Insert a bill of materials for assembly view `v`; top-left corner at `at` (sheet mm).
    kind: 'top' (top-level only) | 'parts' (parts only) | 'indented'.
    config: configuration to list (None = the view's). For 'top' several can be given as a list
    (one QTY column each).
    grouping - Part Configuration Grouping: 'one' = Display all configurations of the same part as
    one item, 'separate' = ...as separate items, 'same_name' = configurations with the same name as
    one item. one_item_number = the 'Display as one item number' box.
    start / increment = Item Numbers. keep_item_numbers=False is 'allow item numbers to change when
    reordering rows' (the default behaviour: after a sort the items are renumbered top to bottom);
    True = 'Do not change item numbers'. follow_assembly_order True/False sets that box (None =
    leave the template's default; a later bom_sort switches it off anyway).
    numbering (indented only): 'detailed' (1.1, 1.2) | 'flat' | 'none'.
    Returns the table (ITableAnnotation); read it with table_rows / bom_rows."""
    k = BOM_KINDS[kind]
    cfgs = [config] if isinstance(config, str) else list(config or [v.ReferencedConfiguration])
    num = {"none": 0, "detailed": 1, "flat": 2}[numbering] if k == 3 else 0
    t = v.InsertBomTable6(False, at[0] / 1e3, at[1] / 1e3, 1, k, "" if k == 2 else cfgs[0], bom_template(template),
                          False, num, False, False, bool(one_item_number))
    if t is None:
        raise SwxError("InsertBomTable6 failed (assembly view? valid configuration %r?)" % cfgs)
    bt = cast(t, "IBomTableAnnotation")
    t = cast(t, "ITableAnnotation")
    bf = cast(bt.BomFeature, "IBomFeature")
    if k == 2:
        n = bf.GetConfigurationCount(False)
        r = bf.GetConfigurations(False, VARIANT(pythoncom.VT_BYREF | pythoncom.VT_VARIANT, None))
        names = list(r[0] if isinstance(r, tuple) and not isinstance(r[0], str) else r) if n else []
        if names:
            vis = [nm in cfgs for nm in names]
            bf.SetConfigurations(False, VARIANT(pythoncom.VT_ARRAY | pythoncom.VT_BOOL, vis),
                                 VARIANT(pythoncom.VT_ARRAY | pythoncom.VT_BSTR, names))
    bf.PartConfigurationGrouping = BOM_GROUPING[grouping]
    bf.DisplayAsOneItem = bool(one_item_number)
    bf.SequenceStartNumber = int(start)
    bf.KeepCurrentItemNumbers = bool(keep_item_numbers)
    if follow_assembly_order is not None:
        bf.FollowAssemblyOrder2 = bool(follow_assembly_order)
    c = bom_column(t, "item")
    if c is not None and (increment != 1 or start != 1 or follow_assembly_order is not None):
        fo = bf.FollowAssemblyOrder2 if follow_assembly_order is None else follow_assembly_order
        t.SetColumnType3(c, 202, False, VARIANT(pythoncom.VT_ARRAY | pythoncom.VT_VARIANT,
                                                 [int(start), int(increment), bool(fo), bool(keep_item_numbers)]))
    dw.EditRebuild3()
    return t


def bom_feature(t):
    """IBomFeature of a BOM table: .PartConfigurationGrouping, .DisplayAsOneItem, .TableType,
    .SequenceStartNumber, .KeepCurrentItemNumbers, .FollowAssemblyOrder2, .Configuration ..."""
    return cast(cast(_tbl(t), "IBomTableAnnotation").BomFeature, "IBomFeature")


def bom_options(t):
    bf = bom_feature(t)
    return {"kind": {v: k for k, v in BOM_KINDS.items() if k in ("parts", "top", "indented", "flattened")}.get(bf.TableType),
            "grouping": {v: k for k, v in BOM_GROUPING.items()}.get(bf.PartConfigurationGrouping),
            "one_item_number": bool(bf.DisplayAsOneItem), "start": bf.SequenceStartNumber,
            "keep_item_numbers": bool(bf.KeepCurrentItemNumbers), "follow_assembly_order": bool(bf.FollowAssemblyOrder2),
            "config": bf.Configuration, "name": bf.Name}


def bom_columns(t):
    """[{'index', 'title', 'type' ('item' | 'part_number' | 'quantity' | 'property' | 'equation' | 'user' | code),
    'property' (custom property name for property columns)}]."""
    t = _tbl(t)
    bt = cast(t, "IBomTableAnnotation")
    names = {202: "item", 201: "part_number", 203: "quantity", 204: "property", 206: "equation", 0: "user",
             205: "unit", 207: "component_reference", 208: "toolbox", 209: "cut_list"}
    out = []
    for c in range(t.ColumnCount):
        r = t.GetColumnType3(c, False, VARIANT(pythoncom.VT_BYREF | pythoncom.VT_VARIANT, None))
        ty = r[0] if isinstance(r, tuple) else r
        d = {"index": c, "title": t.GetColumnTitle2(c, False), "type": names.get(ty, ty)}
        if ty == 204:
            d["property"] = bt.GetColumnCustomProperty(c)
        out.append(d)
    return out


def bom_column(t, what):
    """Index of a column by type ('item', 'quantity', 'part_number'), title, or custom property
    name (case-insensitive); None if absent."""
    w = what.lower()
    for c in bom_columns(t):
        if c["type"] == w or c["title"].lower() == w or str(c.get("property", "")).lower() == w:
            return c["index"]
    return None


def bom_set_column(dw, t, index, prop=None, title=None, kind=None):
    """Turn an existing column into a custom-property column (prop='PartNo' - the property is read
    from each component's file, configuration-specific first) and/or retitle it. kind: 'item' |
    'part_number' | 'quantity' to make it a standard column instead."""
    t = _tbl(t)
    if prop is not None:
        st = t.SetColumnType3(index, 204, False, prop)
        if st != 0:
            raise SwxError("SetColumnType3 -> swColumnTypeStatus_e %s for property %r" % (st, prop))
        t.SetColumnTitle2(index, title or prop, False)
    elif kind is not None:
        code = {"item": 202, "part_number": 201, "quantity": 203}[kind]
        arg = False if code == 201 else VARIANT(pythoncom.VT_EMPTY, None)
        st = t.SetColumnType3(index, code, False, arg)
        if st != 0:
            raise SwxError("SetColumnType3 -> %s" % st)
        if title:
            t.SetColumnTitle2(index, title, False)
    elif title is not None:
        t.SetColumnTitle2(index, title, False)
    dw.EditRebuild3()
    return bom_columns(t)[index]


def bom_add_column(dw, t, title, prop=None, equation=None, after=None):
    """Add a column at the right (or after 0-based column `after`).
    prop='Cost'  -> custom-property column.
    equation     -> equation column, evaluated per row. Syntax (as the table's equation editor
    writes it): `Cost` in BACKTICKS = a custom property of the row's component, 'QTY.' in single
    quotes = another column by its title, {2} prefix = decimals. Example - cost times quantity:
        bom_add_column(dw, t, "Total Cost", equation="={2}`Cost`*'QTY.'")
    The leading "=" is required (added if missing): without it the text is shown literally.
    A custom property written in single quotes evaluates to 0 - backticks only.
    Neither -> an empty user column to fill with table_set. Returns the column index."""
    t = _tbl(t)
    ok = t.InsertColumn2(4, 0, title, 1) if after is None else t.InsertColumn2(3, after, title, 1)
    if not ok:
        raise SwxError("InsertColumn2 failed")
    idx = t.ColumnCount - 1 if after is None else after + 1
    if prop is not None:
        st = t.SetColumnType3(idx, 204, False, prop)
    elif equation is not None:
        st = t.SetColumnType3(idx, 206, False, equation if equation.startswith("=") else "=" + equation)
    else:
        st = 0
    if st != 0:
        raise SwxError("SetColumnType3 -> swColumnTypeStatus_e %s" % st)
    t.SetColumnTitle2(idx, title, False)
    dw.EditRebuild3()
    return idx


def bom_sort(dw, t, column, ascending=True, method="literal", keep_item_numbers=None, then=()):
    """Sort the BOM by a column (index, title, type or property name - see bom_column).
    method: 'literal' (text order: "112..." < "2222..." < "789...") | 'numeric'.
    keep_item_numbers: None = honour the BOM's own setting (bom_options(t)['keep_item_numbers']);
    False = item numbers are reassigned 1, 2, 3 ... in the new order ('allow item numbers to change
    when reordering'); True = every component keeps its number. then = more (column, ascending)
    pairs for secondary / tertiary keys. Returns table_rows(t)."""
    t = _tbl(t)
    bt = cast(t, "IBomTableAnnotation")
    sd = cast(bt.GetBomTableSortData(), "IBomTableSortData")
    keys = [(column, ascending)] + list(then)
    for i in range(3):
        if i < len(keys):
            col = keys[i][0] if isinstance(keys[i][0], int) else bom_column(t, keys[i][0])
            if col is None:
                raise SwxError("no BOM column %r" % (keys[i][0],))
            sd.SetColumnIndex(i, col)
            sd.SetAscending(i, bool(keys[i][1]))
        else:
            sd.SetColumnIndex(i, -1)
    sd.SortMethod = {"literal": 0, "numeric": 1}[method]
    if keep_item_numbers is None:
        keep_item_numbers = bool(bom_feature(t).KeepCurrentItemNumbers)
    sd.DoNotChangeItemNumber = bool(keep_item_numbers)
    sd.SaveCurrentSortParameters = True
    if not bt.Sort(sd):
        raise SwxError("BOM sort failed")
    dw.EditRebuild3()
    return table_rows(t)


def bom_rows(t, config=None):
    """Body rows of a BOM with their components - the non-balloon way to tie a row to geometry:
    [{'row' (table row index), 'item', 'part_number', 'cells' {title: text}, 'components'
    [Name2 ...], 'paths' [model file ...], 'count'}]. config = assembly configuration the BOM
    lists (default: the BOM's)."""
    t = _tbl(t)
    bt = cast(t, "IBomTableAnnotation")
    cfg = config or bom_feature(t).Configuration
    if not cfg:
        r = bom_feature(t).GetConfigurations(True, VARIANT(pythoncom.VT_BYREF | pythoncom.VT_VARIANT, None))
        names = r[0] if isinstance(r, tuple) and not isinstance(r[0], str) else r
        cfg = names[0] if names else ""
    titles = [t.GetColumnTitle2(c, False) for c in range(t.ColumnCount)]
    out = []
    for r in range(t.RowCount):
        cells = [t.DisplayedText2(r, c, False) for c in range(t.ColumnCount)]
        if cells == titles:
            continue
        n = bt.GetComponentsCount2(r, cfg, "", "")
        cnt, item, pn = (n if isinstance(n, tuple) else (n, "", ""))
        comps = casts(bt.GetComponents2(r, cfg) or (), "IComponent2")
        out.append({"row": r, "item": item, "part_number": pn, "cells": dict(zip(titles, cells)),
                    "components": [c.Name2 for c in comps], "paths": sorted({c.GetPathName() for c in comps}),
                    "count": cnt})
    return out


def bom_item_of(t, component, config=None):
    """Item number of a component: `component` = Name2 ('Nozzle-1', 'SUB_trigger-1/Plunger-1'),
    an IComponent2, or a model file name ('Nozzle.SLDPRT'). A component inside a sub-assembly that
    a top-level BOM lists as one row belongs to the sub-assembly's row. None if not listed."""
    name = component if isinstance(component, str) else component.Name2
    rows = bom_rows(t, config)
    for r in rows:
        if name in r["components"] or any(os.path.basename(p).lower() == name.lower() for p in r["paths"]):
            return r["item"]
    top = name.split("/")[0]
    for r in rows:
        if top in r["components"]:
            return r["item"]
    return None


def bom_total(dw, t, column, label="Total", label_col=None):
    """Add a row at the bottom whose cell in `column` (index / title) is the SUM of that column's
    body cells (a live table equation). Returns (row index, displayed total text, python float sum
    of the cells as a cross-check)."""
    t = _tbl(t)
    col = column if isinstance(column, int) else bom_column(t, column)
    body = [r for r in range(t.RowCount) if not all(t.DisplayedText2(r, c, False) == t.GetColumnTitle2(c, False)
                                                    for c in range(t.ColumnCount))]
    vals = []
    for r in body:
        try:
            vals.append(float(t.DisplayedText2(r, col, False).replace(",", ".")))
        except ValueError:
            pass
    row = table_add_row(dw, t)
    letter = chr(ord("A") + col)
    eq = "={2}SUM(%s%d:%s%d)" % (letter, body[0] + 1, letter, body[-1] + 1)     # A1-style, header row = row 1
    st = t.SetCellEquation(row, col, False, eq)
    if st != 0:                                   # equation refused: write the number itself
        t.SetText2(row, col, False, "%.2f" % sum(vals))
    if label:
        lc = (col - 1) if label_col is None else label_col
        try:
            t.SetText2(row, lc, False, label)
        except Exception:
            pass
    dw.EditRebuild3()
    return row, t.DisplayedText2(row, col, False), sum(vals)


# ---------------------------------------------------------------- balloons
def add_balloon(dw, v, entity, at):
    """BOM balloon on a model edge/face/vertex of an assembly view (object or view_* dict); text at
    `at` sheet mm. Returns {'obj' (INote), 'text' (the item number), 'component'}."""
    select_in_view(dw, v, entity["obj"] if isinstance(entity, dict) else entity)
    bo = cast(dw.Extension.CreateBalloonOptions(), "IBalloonOptions")
    bo.Style = 1                       # circular
    bo.Size = 2
    bo.UpperTextContent = 1            # item number
    try:
        bo.ItemOrder = 1               # do not change item numbers
    except Exception:
        pass
    n = dw.Extension.InsertBOMBalloon2(bo)
    dw.ClearSelection2(True)
    if n is None:
        raise SwxError("InsertBOMBalloon2 failed")
    n = cast(n, "INote")
    cast(n.GetAnnotation(), "IAnnotation").SetPosition2(at[0] / 1e3, at[1] / 1e3, 0)
    dw.EditRebuild3()
    return _balloon(n)


def _balloon(n):
    n = cast(n, "INote")
    a = cast(n.GetAnnotation(), "IAnnotation")
    comp = None
    for e in (a.GetAttachedEntities3() or ()):
        try:
            c = cast(e, "IEntity").GetComponent()
            if c is not None:
                comp = cast(c, "IComponent2").Name2
        except Exception:
            pass
    pos = a.GetPosition()
    return {"obj": n, "text": n.GetBomBalloonText(True), "component": comp,
            "pos": (pos[0] * 1e3, pos[1] * 1e3)}


def auto_balloon(dw, v, layout="square", ignore_multiple=True, renumber=False):
    """Auto-balloon view `v` (needs a BOM for item numbers that mean something). Returns the
    balloons as add_balloon dicts: text = item number, component = what the leader touches.
    renumber=False keeps the BOM as it is ("Do not change item numbers"). The UI default - and
    renumber=True - is "Order sequentially": it RE-ORDERS AND RENUMBERS THE BOM to follow the
    balloons around the view, destroying a sort. 'assembly' = follow assembly order."""
    select_view(dw, v)
    o = cast(_dd(dw).CreateAutoBalloonOptions(), "IAutoBalloonOptions")
    o.Layout = {"square": 1, "circle": 2, "top": 3, "bottom": 4, "right": 5, "left": 6}[layout]
    o.IgnoreMultiple = bool(ignore_multiple)
    o.Style, o.Size, o.UpperTextContent = 1, 2, 1
    o.InsertMagneticLine = False
    o.ItemOrder = {False: 1, "assembly": 2, True: 4}[renumber]      # swBalloonItemNumbersOrder_e
    notes = _dd(dw).AutoBalloon5(o)
    dw.ClearSelection2(True)
    if not notes:
        raise SwxError("AutoBalloon5 created nothing")
    return [_balloon(n) for n in notes]


def balloons(v):
    """Existing BOM balloons of a view (add_balloon dicts)."""
    out = []
    for n in (v.GetNotes() or ()):
        n = cast(n, "INote")
        if n.IsBomBalloon():
            out.append(_balloon(n))
    return out


# ---------------------------------------------------------------- detail / crop / break / broken-out / alternate
def detail_view(dw, v, center, radius, at, scale=2, label="B", in_model=False):
    """Detail view of a circle (centre, radius in sheet mm - or centre in model mm with
    in_model=True; the radius is always mm ON PAPER) drawn in view `v`. scale = detail scale
    (2 = 2:1, absolute, not relative to the parent). Returns the detail IView."""
    sk = DrawSketch(dw, v)
    c = sk.model(center) if in_model else center
    circ = sk.circle(c, radius)                        # DrawSketch.circle takes paper mm and converts to the view sketch itself
    dw.ClearSelection2(True)
    circ.Select4(False, None)
    num, den = (scale, 1) if not isinstance(scale, (tuple, list)) else scale
    d = _dd(dw).CreateDetailViewAt4(at[0] / 1e3, at[1] / 1e3, 0, 0, float(num), float(den), label, 1, True, False, False, 5)
    sk.close()
    if d is None:
        raise SwxError("CreateDetailViewAt4 failed")
    return cast(d, "IView")


def crop_view(dw, v, p1, p2):
    """Crop a view to the sheet-mm rectangle p1..p2 (a closed profile sketched in the view).
    Model edges outside disappear from the picture AND from view_edges(v)."""
    sk = DrawSketch(dw, v)
    segs = sk.rect(p1, p2)
    dw.ClearSelection2(True)
    for i, s in enumerate(segs):
        s.Select4(i > 0, None)
    r = v.Crop2(False, False, 5)
    sk.close()
    if r != 1:
        raise SwxError("Crop2 -> swCropViewErrors_e %s" % r)
    dw.EditRebuild3()
    return view_info(v)


def break_view(dw, v, pos1, pos2, vertical_lines=True, style="zigzag", gap=None):
    """Broken view: remove the strip between two break lines. vertical_lines=True: the lines are
    vertical, at sheet x = pos1 and pos2 (mm) - a long horizontal part gets shorter;
    False: horizontal lines at sheet y = pos1, pos2. gap = paper gap in mm.
    Dimensions across the break still show the TRUE length; view_edges()['s_length'] is computed
    from the unbroken transform and does not see the break."""
    R, t, s = view_matrix(v)
    o = v.Position
    if vertical_lines:
        a, b = (pos1 / 1e3 - o[0]) / s, (pos2 / 1e3 - o[0]) / s
    else:
        a, b = (pos1 / 1e3 - o[1]) / s, (pos2 / 1e3 - o[1]) / s
    st = {"straight": 1, "zigzag": 2, "curve": 3, "small_zigzag": 4, "jagged": 5}[style]
    bl = v.InsertBreak(2 if vertical_lines else 1, a, b, st)       # swBreakLineOrientation_e: 1 horizontal, 2 vertical
    if bl is None:
        raise SwxError("InsertBreak failed")
    if gap is not None:
        v.BreakLineGap = gap / 1e3
    select_view(dw, v)
    _dd(dw).BreakView()
    dw.ClearSelection2(True)
    dw.EditRebuild3()
    return {"broken": bool(v.IsBroken()), "outline": view_info(v)["outline"], "lines": v.GetBreakLineCount2(0)}


def broken_out_section(dw, v, pts, depth, in_model=False):
    """Broken-out section in view `v`: material is removed inside the closed profile through
    `pts` (sheet mm, or model mm with in_model=True) down to `depth` mm measured from the
    front-most point of the model towards the back of the view. The cut faces become hatched:
    read them with section_faces(v)."""
    sk = DrawSketch(dw, v)
    P = [sk.model(p) for p in pts] if in_model else list(pts)
    seg = sk.spline(P, closed=True) if len(P) < 3 else None
    if seg is None:
        segs = sk.polyline(P, closed=True)
    else:
        segs = [seg]
    dw.ClearSelection2(True)
    for i, s in enumerate(segs):
        s.Select4(i > 0, None)
    n0 = v.GetBreakOutSectionCount()
    ok = _dd(dw).CreateBreakOutSection(depth / 1e3)
    sk.close()
    dw.EditRebuild3()
    if not ok and v.GetBreakOutSectionCount() == n0:
        raise SwxError("CreateBreakOutSection failed")
    return v.GetBreakOutSectionCount()


def alternate_position(dw, v, config):
    """Alternate position view: superimpose assembly configuration `config` (must exist; an
    unknown name is CREATED as a copy of the current one) in phantom lines on view `v`.
    Returns the alternate IView (type 'alternate')."""
    select_view(dw, v)
    a = v.InsertAlternateView(config)
    dw.ClearSelection2(True)
    if a is None:
        raise SwxError("InsertAlternateView failed (assembly view and existing configuration needed)")
    dw.EditRebuild3()
    return cast(a, "IView")


def lock_focus(dw, v=None):
    """Lock view focus on `v` (what double-clicking a view / 'Lock View Focus' does): everything
    sketched or inserted afterwards belongs to that view wherever the pointer is. v=None unlocks
    and returns to the sheet. DrawSketch(dw, v) does this for you."""
    dd = _dd(dw)
    for x in views(dw):
        if x.FocusLocked:
            x.FocusLocked = False
    if v is None:
        dd.ActivateSheet(sheet(dw).GetName())
        return None
    dd.ActivateView(v.Name)
    v.FocusLocked = True
    return v.Name


# ---------------------------------------------------------------- notes and properties
def add_note(dw, text, at, v=None, height=None, angle=0.0, attach=None):
    """Note at sheet mm `at` (upper-left corner of the text). With v the note belongs to that view.
    Property links are evaluated by SOLIDWORKS:
      $PRP:"name"        property of THIS drawing document ("SW-File Name", "SW-Sheet Scale", custom ones)
      $PRPSHEET:"name"   property of the model shown in the sheet's property view (the first view
                         unless Sheet Properties says otherwise) - what title blocks use
      $PRPVIEW:"name"    property of the model in the view the note belongs to (needs v)
      $PRPMODEL:"name"   property of the component the note's LEADER is attached to: pass
                         attach = an edge/face/vertex of that component in view v (object or
                         view_edges dict). Without an attached leader it evaluates to "".
    Returns {'obj' (INote), 'text' (evaluated), 'source' (as typed)}."""
    dd = _dd(dw)
    if attach is not None:
        dd.ActivateView(v.Name)
        select_in_view(dw, v, attach["obj"] if isinstance(attach, dict) else attach)
        n = dw.InsertNote(text)                    # note with a leader on the selected entity
        if n is None:
            raise SwxError("InsertNote failed")
        n = cast(n, "INote")
        cast(n.GetAnnotation(), "IAnnotation").SetPosition2(at[0] / 1e3, at[1] / 1e3, 0)
        dw.ClearSelection2(True)
        dd.ActivateSheet(sheet(dw).GetName())
        dw.EditRebuild3()
        return {"obj": n, "text": n.GetText(), "source": n.PropertyLinkedText}
    if v is None:
        dd.ActivateSheet(sheet(dw).GetName())
    else:
        dd.ActivateView(v.Name)
    dw.ClearSelection2(True)
    n = dd.CreateText2(text, at[0] / 1e3, at[1] / 1e3, 0, (height or 3.5) / 1e3, math.radians(angle))
    if n is None:
        raise SwxError("CreateText2 failed")
    n = cast(n, "INote")
    if v is not None:
        dd.ActivateSheet(sheet(dw).GetName())
    dw.EditRebuild3()
    return {"obj": n, "text": n.GetText(), "source": n.PropertyLinkedText}


def notes(dw, v=None, with_format=False):
    """Notes of a view, or of the sheet itself when v is None: [{'obj', 'text' (evaluated), 'source'
    (with $PRP links), 'pos' sheet mm, 'balloon'}]. The title-block notes of the sheet
    FORMAT are included in the sheet's list (measured on a C-size format: 72 notes, e.g. source
    '$PRP:"SW-File Name"' -> text 'q1'); with_format=True additionally walks the format in
    edit-format mode and adds any note not already listed."""
    owner = casts(_first_group(dw), "IView")[0] if v is None else v
    out = []
    for n in (owner.GetNotes() or ()):
        n = cast(n, "INote")
        a = cast(n.GetAnnotation(), "IAnnotation")
        p = a.GetPosition()
        out.append({"obj": n, "text": n.GetText(), "source": n.PropertyLinkedText, "pos": (p[0] * 1e3, p[1] * 1e3),
                    "balloon": bool(n.IsBomBalloon())})
    if with_format and v is None:
        _dd(dw).EditTemplate()
        try:
            a = dw.GetFirstAnnotation2()
            seen = {id(x) for x in out}
            texts = {(x["source"], round(x["pos"][0], 3), round(x["pos"][1], 3)) for x in out}
            while a is not None:
                a = cast(a, "IAnnotation")
                if a.GetType() == 6:
                    n = cast(a.GetSpecificAnnotation(), "INote")
                    p = a.GetPosition()
                    key = (n.PropertyLinkedText, round(p[0] * 1e3, 3), round(p[1] * 1e3, 3))
                    if key not in texts:
                        out.append({"obj": n, "text": n.GetText(), "source": n.PropertyLinkedText,
                                    "pos": (p[0] * 1e3, p[1] * 1e3), "balloon": False, "format": True})
                a = a.GetNext3()
        finally:
            _dd(dw).EditSheet()
    return out


def get_props(doc, config=""):
    """Custom properties of any document (drawing, part, assembly): {name: (expression, evaluated)}.
    config="" = the Custom tab; a configuration name = that configuration's tab. A BOM or a
    $PRPSHEET link takes the configuration-specific value first, then the Custom tab."""
    m = cast(doc.Extension.CustomPropertyManager(config), "ICustomPropertyManager")
    out = {}
    for n in (m.GetNames() or ()):
        r = m.Get6(n, False, "", "", False, False)
        out[n] = (r[1], r[2])
    return out


def set_prop(doc, name, value, config=""):
    """Add or overwrite a custom property (text; a number is stored as text too, which is what
    BOM equations and notes read)."""
    m = cast(doc.Extension.CustomPropertyManager(config), "ICustomPropertyManager")
    r = m.Add3(name, 30, str(value), 1)            # swCustomInfoText, swCustomPropertyReplaceValue
    if r not in (0, 2):
        raise SwxError("Add3 -> swCustomInfoAddResult_e %s" % r)
    return get_props(doc, config)[name]


# ---------------------------------------------------------------- model items
def import_model_items(dw, v=None, dims=True, marked_only=True, notes_too=False, all_views=False, hole_callouts=False):
    """Insert > Model Items: bring the model's own (driving) dimensions into view `v` (or all
    views). marked_only = only dimensions 'marked for drawing' (the UI default). Returns the
    inserted dimensions as dim_info dicts (name like 'D1@Sketch1@part.SLDPRT' - these are the
    MODEL's dimensions: changing one in the drawing changes the part)."""
    types = 0
    if dims:
        types |= 32768 if marked_only else (32768 | 524288)
    if notes_too:
        types |= 64
    if hole_callouts:
        types |= 1048576
    if v is not None:
        select_view(dw, v)
    res = _dd(dw).InsertModelAnnotations3(0, types, bool(all_views or v is None), True, False, False)
    dw.ClearSelection2(True)
    dw.EditRebuild3()
    out = []
    for a in (res or ()):
        a = cast(a, "IAnnotation")
        if a.GetType() == 4:                        # swDisplayDimension
            out.append(dim_info(a.GetSpecificAnnotation()))
    return out


# ---------------------------------------------------------------- measuring in a view
def measure_in_view(dw, v, items):
    """Tools > Measure on entities selected in a view (model edges/faces/vertices: objects or
    view_* dicts). Returns swx.measure's dict: length, total_length, area, total_area, distance,
    angle_deg ... (-1 = n/a). Values are TRUE model values (mm, mm^2, deg) whatever the view
    scale, projection or break; for what the paper shows use s_length / projected_angle."""
    for i, it in enumerate(items):
        select_in_view(dw, v, it["obj"] if isinstance(it, dict) else it, append=i > 0)
    m = cast(dw.Extension.CreateMeasure(), "IMeasure")
    m.ArcOption = 0
    if not m.Calculate(None):
        raise SwxError("measure failed for this selection")

    def g(x, k):
        return x * k if x not in (None, -1) else -1
    r = {"distance": g(m.Distance, 1e3), "normal_distance": g(m.NormalDistance, 1e3), "length": g(m.Length, 1e3),
         "total_length": g(m.TotalLength, 1e3), "area": g(m.Area, 1e6), "total_area": g(m.TotalArea, 1e6),
         "perimeter": g(m.Perimeter, 1e3), "angle_deg": g(m.Angle, 180 / math.pi)}
    dw.ClearSelection2(True)
    return r


def component_at(dw, v, pt):
    """Name2 of the component drawn at sheet point `pt` (mm) in assembly view `v` - the front-most
    solid a ray through that point of the paper hits (what a balloon placed there points at);
    None where the paper is empty. Pure geometry (IModelDoc2.RayIntersections per component), no
    screen picking, so it works with SOLIDWORKS minimised. Hidden-in-view components are skipped.
    Not valid inside a broken/section view region where the picture differs from the model."""
    R, t, s = view_matrix(v)
    q = ((pt[0] / 1e3 - t[0]) / s, (pt[1] / 1e3 - t[1]) / s)
    right, up, n = view_dir(v)
    far = 100.0                                                             # metres towards the reader
    start = tuple(q[0] * right[i] + q[1] * up[i] + far * n[i] for i in range(3))
    best = None
    for c in view_components(v):
        # cheap pre-filter (one call per component): the component's box, projected to the sheet,
        # must contain the point - on a 339-component assembly this leaves a handful for the ray test
        try:
            bx = c.GetBox(False, False)
        except Exception:
            bx = None
        if bx:
            xs, ys = [], []
            for i in (0, 3):
                for j in (1, 4):
                    for k in (2, 5):
                        sx, sy = to_sheet(v, (bx[i] * 1e3, bx[j] * 1e3, bx[k] * 1e3))
                        xs.append(sx); ys.append(sy)
            if not (min(xs) - 1e-6 <= pt[0] <= max(xs) + 1e-6 and min(ys) - 1e-6 <= pt[1] <= max(ys) + 1e-6):
                continue
        md = c.GetModelDoc2()
        if md is None:
            continue
        md = cast(md, "IModelDoc2")
        if md.GetType() != 1:                                               # parts only; sub-assemblies via their parts
            continue
        r = c.GetBodies3(0, VARIANT(pythoncom.VT_BYREF | pythoncom.VT_VARIANT, None))
        bl = r[0] if isinstance(r, tuple) and r and isinstance(r[0], (tuple, list)) else r
        if not bl:
            continue
        inv = cast(cast(c.Transform2, "IMathTransform").Inverse(), "IMathTransform").ArrayData
        k = inv[12]
        ls = tuple(k * sum(start[i] * inv[3 * i + j] for i in range(3)) + inv[9 + j] for j in range(3))
        ld = tuple(-sum(n[i] * inv[3 * i + j] for i in range(3)) for j in range(3))
        arr = VARIANT(pythoncom.VT_ARRAY | pythoncom.VT_DISPATCH, [getattr(b, "_oleobj_", b) for b in bl])
        nhit = md.RayIntersections(arr, dbl_array(ls), dbl_array(ld), 1, 0.0, 0.0)
        if not nhit:
            continue
        pts = md.GetRayIntersectionsPoints()
        for i in range(nhit):
            hit = pts[9 * i + 3: 9 * i + 6]
            dist = sum((hit[j] - ls[j]) * ld[j] for j in range(3))
            if dist > 0 and (best is None or dist < best[0]):
                best = (dist, c.Name2)
    return best[1] if best else None
