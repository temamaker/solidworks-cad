"""swx_wd - weldment helpers for the swx SOLIDWORKS library.

    from swx import *
    from swx_wd import *

Units as in swx: mm, degrees, grams, mm^3. Read modules/weldments.md first: it has the workflow,
the conventions that were measured (not guessed) and the API dead ends.
Every helper here was run against SOLIDWORKS 2025 (tests/test_wd.py).
"""
import math
import os

from swx import *          # noqa: F401,F403
from swx import _feat

CORNERS = {"none": 0, "miter": 1, "mitre": 1, "butt1": 2, "butt2": 3}        # swSolidworksWeldmentEndCondOptions_e
TRIM_KINDS = {"trim": 4, "miter": 1, "mitre": 1, "butt1": 2, "butt2": 3}
AXES = {"horizontal": 1, "vertical": 2}                                       # swMirrorProfileOrAlignmentAxis_e
LIB_KEY = "swFileLocationsWeldmentProfiles"


# ---------------------------------------------------------------- small vector maths (plain tuples, mm)
def _sub(a, b): return tuple(a[i] - b[i] for i in range(3))
def _add(a, b): return tuple(a[i] + b[i] for i in range(3))
def _mul(a, k): return tuple(a[i] * k for i in range(3))
def _dot(a, b): return sum(a[i] * b[i] for i in range(3))
def _cross(a, b): return (a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0])
def _len(a): return math.sqrt(_dot(a, a))


def _unit(a):
    L = _len(a)
    if L < 1e-12:
        raise SwxError("zero-length vector")
    return _mul(a, 1.0 / L)


def _m(p):
    return (p[0] / 1e3, p[1] / 1e3, p[2] / 1e3)


# ---------------------------------------------------------------- 3D sketch
class Sketch3D:
    """A 3D sketch drawn in MODEL coordinates (mm): Sketch3D(doc) starts a new one,
    Sketch3D(doc, "3DSketch1") re-opens an existing one. Call close() when done.

        s = Sketch3D(doc)
        a = s.line((0, 0, 0), (500, 0, 0))
        s.path([(0, 0, 0), (0, 300, 0), (400, 300, 0)], radius=50)   # lines joined by tangent arcs
        name = s.close()                                             # "3DSketch1"

    Geometry is added with snapping off (AddToDB): what you type is what you get, and endpoints
    that must meet must be numerically identical. Segments sharing an endpoint are NOT merged by
    this; structural members do not need merged points (they use coordinates), relations and
    dimensions do - pass merge=True to polyline()/path() for sketches you will drive.
    Every creator returns the ISketchSegment; its name (s.name_of(seg) -> 'Line3') is what
    structural_member() takes."""

    def __init__(self, doc, name=None):
        self.doc = doc
        self.m = doc.SketchManager
        clear(doc)
        # AddToDB alone does not stop a 3D sketch from adding automatic relations (an arc that
        # starts on another arc's centre point dragged that arc away in testing): switch them off
        self._auto = app().GetUserPreferenceToggle(K.swSketchAutomaticRelations)
        app().SetUserPreferenceToggle(K.swSketchAutomaticRelations, False)
        if name is None:
            self.m.Insert3DSketch(True)
            self.name = None
        else:
            select(doc, name, "SKETCH")
            doc.EditSketch()
            self.name = name
        self.sk = cast(self.m.ActiveSketch, "ISketch")
        if self.sk is None or not self.sk.Is3D():
            raise SwxError("3D sketch did not open")
        self.m.AddToDB = True
        self.m.DisplayWhenAdded = False

    def _chk(self, s, what):
        if s is None:
            raise SwxError("3D sketch: %s failed" % what)
        return cast(s, "ISketchSegment")

    def line(self, p1, p2, construction=False):
        s = self._chk(self.m.CreateLine(*_m(p1), *_m(p2)), "line %r-%r" % (p1, p2))
        if construction:
            s.ConstructionGeometry = True
        return s

    def point(self, p):
        q = self.m.CreatePoint(*_m(p))
        if q is None:
            raise SwxError("3D sketch: point failed")
        return cast(q, "ISketchPoint")

    def arc3(self, p1, p2, mid):
        """Arc from p1 to p2 through mid (any three non-collinear points; the plane follows)."""
        return self._chk(self.m.Create3PointArc(*_m(p1), *_m(p2), *_m(mid)), "arc3")

    def arc(self, center, p1, p2, short=True):
        """Arc about `center` from p1 to p2: the shorter of the two arcs unless short=False.
        For exactly 180 degrees the plane is ambiguous: use arc3() with a point on the arc."""
        a, b = _sub(p1, center), _sub(p2, center)
        r = _len(a)
        if abs(_len(b) - r) > 1e-6 * max(r, 1):
            raise SwxError("arc: p1 and p2 are not at the same distance from the centre")
        bis = _add(a, b)
        if _len(bis) < 1e-9 * r:
            raise SwxError("arc: 180 degree arc is ambiguous - use arc3()")
        d = _mul(_unit(bis), r if short else -r)
        return self.arc3(p1, p2, _add(center, d))

    def tangent_arc(self, p_start, direction, p_end):
        """Arc that leaves p_start along `direction` (the tangent there, e.g. the direction of the
        line that ends at p_start) and ends at p_end. Returns the segment; .last_arc = (centre, radius)."""
        t = _unit(direction)
        c = _sub(p_end, p_start)
        n = _sub(c, _mul(t, _dot(c, t)))             # in-plane normal to the tangent, towards p_end
        if _len(n) < 1e-9:
            raise SwxError("tangent_arc: end point lies on the tangent line")
        nu = _unit(n)
        r = _dot(c, c) / (2 * _dot(c, nu))
        centre = _add(p_start, _mul(nu, r))
        # mid point of the arc: rotate (p_start - centre) by half the swept angle in the plane (t, nu)
        a = _sub(p_start, centre)
        b = _sub(p_end, centre)
        sweep = math.atan2(_dot(b, t), _dot(b, _mul(nu, -1)))      # angle from a (= -nu*r) towards t
        if sweep <= 0:
            sweep += 2 * math.pi
        h = sweep / 2
        mid = _add(centre, _add(_mul(_mul(nu, -1), r * math.cos(h)), _mul(t, r * math.sin(h))))
        self.last_arc = (centre, r, math.degrees(sweep))
        return self.arc3(p_start, p_end, mid)

    def polyline(self, pts, closed=False, merge=False):
        pts = list(pts)
        if closed:
            pts.append(pts[0])
        segs = [self.line(a, b) for a, b in zip(pts, pts[1:])]
        if merge:
            pairs = list(zip(segs, segs[1:])) + ([(segs[-1], segs[0])] if closed else [])
            for a, b in pairs:
                self.relate([self.end(a, 1), self.end(b, 0)], "sgMERGEPOINTS")
        return segs

    def path(self, pts, radius=0.0, closed=False):
        """Polyline through pts with every interior corner rounded by a tangent arc of `radius`
        (a bent tube). Returns the segments in path order (line, arc, line, ...). radius=0 -> polyline."""
        pts = [tuple(map(float, p)) for p in pts]
        if not radius:
            return self.polyline(pts, closed)
        n = len(pts)
        idx = range(n) if closed else range(1, n - 1)
        cut = {}
        for i in idx:
            p, a, b = pts[i], pts[i - 1], pts[(i + 1) % n]
            u, v = _unit(_sub(a, p)), _unit(_sub(b, p))
            ang = math.acos(max(-1.0, min(1.0, _dot(u, v))))
            d = radius / math.tan(ang / 2)
            cut[i] = (_add(p, _mul(u, d)), _add(p, _mul(v, d)), u)
        segs = []
        m_ = n if closed else n - 1
        for i in range(m_):
            j = (i + 1) % n
            a = cut[i][1] if i in cut else pts[i]
            b = cut[j][0] if j in cut else pts[j]
            if math.dist(a, b) > 1e-9:
                segs.append(self.line(a, b))
            if j in cut:
                segs.append(self.tangent_arc(cut[j][0], _mul(cut[j][2], -1), cut[j][1]))
        return segs

    # -- points of segments, relations, dimensions
    @staticmethod
    def end(seg, which):
        """Start (0) / end (1) ISketchPoint of a line or arc; which=2 -> arc centre."""
        if cast(seg, "ISketchSegment").GetType() == K.swSketchLINE:
            l = cast(seg, "ISketchLine")
            return cast(l.GetStartPoint2() if which == 0 else l.GetEndPoint2(), "ISketchPoint")
        a = cast(seg, "ISketchArc")
        return cast((a.GetStartPoint2, a.GetEndPoint2, a.GetCenterPoint2)[which](), "ISketchPoint")

    @staticmethod
    def name_of(seg):
        return cast(seg, "ISketchSegment").GetName()

    def _sel(self, items):
        clear(self.doc)
        for i, o in enumerate(items):
            if isinstance(o, tuple):
                select(self.doc, o[0], o[1], append=i > 0)
            else:
                select_obj(self.doc, o, append=i > 0)

    def relate(self, items, rel):
        """Add a relation between segments / points / (name, type) tuples such as
        ("Front Plane", "PLANE") or swx.ORIGIN. 3D-sketch relations that were tested:
        'sgALONGX3D' 'sgALONGY3D' 'sgALONGZ3D' (line along a model axis), 'sgCOINCIDENT' (point on
        point / point on origin / line on plane), 'sgMERGEPOINTS', 'sgPARALLEL', 'sgPERPENDICULAR'.
        'sgSAMELENGTH' between two 3D lines was accepted but did NOT change the geometry in testing:
        use a length dimension on each line instead. Others ('sgTANGENT', 'sgFIXED', ...) are untested."""
        self._sel(items)
        self.doc.SketchAddConstraints(rel)
        clear(self.doc)

    def dim(self, items, name=None, at=(0, 0, 0)):
        """Driving dimension on 1-2 items (line -> length, two points -> true 3D distance,
        two lines -> angle, arc -> radius, point + plane tuple -> distance to plane).
        Takes the current value; drive it later with set_dim('name@3DSketch1', value)."""
        self._sel(items)
        dd = self.doc.AddDimension2(*_m(at))
        if dd is None:
            raise SwxError("3D-sketch dimension not created (bad selection or over-defining)")
        d = cast(cast(dd, "IDisplayDimension").GetDimension2(0), "IDimension")
        if name:
            d.Name = name
        clear(self.doc)
        return d

    def status(self):
        c = self.sk.GetConstrainedStatus()
        return {1: "unknown", 2: "under", 3: "full", 4: "over", 5: "nosolution", 6: "invalid"}.get(c, c)

    def close(self):
        self.m.AddToDB = False
        self.m.DisplayWhenAdded = True
        self.m.Insert3DSketch(True)
        app().SetUserPreferenceToggle(K.swSketchAutomaticRelations, self._auto)
        if self.name is None:
            self.name = cast(self.doc.Extension.GetLastFeatureAdded(), "IFeature").Name
        clear(self.doc)
        return self.name


def sketch3d_segments(doc, name):
    """Segments of a 3D sketch (sketch coordinates = model coordinates), mm:
    [{name, type 'line'|'arc'|'circle', p1, p2, len, construction, obj (+ c, r, angle_deg for arcs)}].
    `obj` is the ISketchSegment for structural_member(). ORDER IS NOT CREATION ORDER (SOLIDWORKS
    lists arcs before lines): pick segments by name ('Line3', 'Arc1' - numbered per type in creation
    order) or by their end points, never by index."""
    sk = cast(feature(doc, name).GetSpecificFeature2(), "ISketch")
    out = []

    def P(q):
        q = cast(q, "ISketchPoint")
        return (q.X * 1e3, q.Y * 1e3, q.Z * 1e3)

    for s in casts(sk.GetSketchSegments() or [], "ISketchSegment"):
        t = s.GetType()
        d = {"name": s.GetName(), "len": s.GetLength() * 1e3, "construction": bool(s.ConstructionGeometry), "obj": s}
        if t == K.swSketchLINE:
            l = cast(s, "ISketchLine")
            d.update(type="line", p1=P(l.GetStartPoint2()), p2=P(l.GetEndPoint2()))
        elif t == K.swSketchARC:
            a = cast(s, "ISketchArc")
            d.update(type="circle" if a.IsCircle() else "arc", c=P(a.GetCenterPoint2()), r=a.GetRadius() * 1e3,
                     p1=P(a.GetStartPoint2()), p2=P(a.GetEndPoint2()))
            d["angle_deg"] = math.degrees(d["len"] / d["r"])
        else:
            d.update(type="other:%s" % t)
        out.append(d)
    return out


def sketch_length(doc, name, construction=False):
    """Total length (mm) of the segments of a sketch - what Tools > Measure shows with all of them
    selected. Construction geometry is left out unless construction=True."""
    return sum(s["len"] for s in sketch3d_segments(doc, name) if construction or not s["construction"])


# ---------------------------------------------------------------- weldment profiles (library features)
def profile_locations():
    """Folders listed under Options > File Locations > Weldment Profiles (a persistent USER setting)."""
    v = app().GetUserPreferenceStringValue(getattr(K, LIB_KEY)) or ""
    return [p for p in v.split(";") if p.strip()]


def add_profile_location(folder):
    """Append `folder` (the library ROOT: it holds <Standard>\\<Type>\\<Size>.sldlfp) to the weldment
    profile file locations if it is not there yet. Existing entries are kept, order unchanged.
    Returns True when it was added, False when it was already listed. Undo with
    remove_profile_location(folder). The setting persists across sessions."""
    folder = os.path.abspath(folder)
    cur = profile_locations()
    if any(os.path.normcase(os.path.abspath(p)).rstrip("\\") == os.path.normcase(folder).rstrip("\\") for p in cur):
        return False
    app().SetUserPreferenceStringValue(getattr(K, LIB_KEY), ";".join(cur + [folder]))
    if not any(os.path.normcase(p).rstrip("\\") == os.path.normcase(folder).rstrip("\\") for p in profile_locations()):
        raise SwxError("weldment profile location was not accepted: %r" % folder)
    return True


def remove_profile_location(folder):
    """Remove `folder` from the weldment profile file locations (other entries untouched).
    Returns True when something was removed. Refuses to leave the list empty."""
    folder = os.path.normcase(os.path.abspath(folder)).rstrip("\\")
    cur = profile_locations()
    keep = [p for p in cur if os.path.normcase(os.path.abspath(p)).rstrip("\\") != folder]
    if len(keep) == len(cur):
        return False
    if not keep:
        raise SwxError("refusing to leave the weldment profile locations empty")
    app().SetUserPreferenceStringValue(getattr(K, LIB_KEY), ";".join(keep))
    return True


def save_profile(doc, sketch, lib_root, standard, type_, size, close_doc=True):
    """Save the 2D sketch `sketch` of part `doc` as a weldment profile (library feature part)
    <lib_root>\\<standard>\\<type_>\\<size>.sldlfp and return the path. The sketch must be selected
    when the file is saved - that is what marks it as the library feature; this does it.
    The sketch origin is the default pierce point; every sketch point / vertex is a possible one."""
    d = os.path.join(os.path.abspath(lib_root), standard, type_)
    os.makedirs(d, exist_ok=True)
    path = os.path.join(d, size + ".sldlfp")
    if os.path.exists(path):
        os.remove(path)
    clear(doc)
    if not select(doc, sketch, "SKETCH"):
        raise SwxError("no sketch %r to save as a profile" % sketch)
    ok = doc.Extension.SaveAs3(path, 0, 1, None, None, 0, 0)
    ok = ok[0] if isinstance(ok, tuple) else ok
    if not ok or not os.path.exists(path):
        raise SwxError("profile was not saved: %r" % path)
    if close_doc:
        close(doc)
    return path


def _new_profile(draw, lib_root, standard, type_, size, points):
    doc = new_part()
    sk = Sketch(doc, "Front Plane")
    draw(sk)
    for p in points:
        sk.m.CreatePoint(p[0] / 1e3, p[1] / 1e3, 0)
    name = sk.close()
    return save_profile(doc, name, lib_root, standard, type_, size)


def _rounded_rect(sk, w, h, r):
    a, b = w / 2, h / 2
    if r <= 0:
        sk.rect(-a, -b, a, b)
        return
    sk.line(-a + r, b, a - r, b); sk.line(a, b - r, a, -b + r)
    sk.line(a - r, -b, -a + r, -b); sk.line(-a, -b + r, -a, b - r)
    sk.arc(a - r, b - r, a, b - r, a - r, b); sk.arc(-a + r, b - r, -a + r, b, -a, b - r)
    sk.arc(-a + r, -b + r, -a, -b + r, -a + r, -b); sk.arc(a - r, -b + r, a - r, -b, a, -b + r)


def rounded_rect_area(w, h, r):
    return w * h - (4 - math.pi) * r * r


def rect_tube_profile(lib_root, standard, type_, size, width, height, wall, r_outer=0.0, r_inner=0.0, points=None):
    """Rectangular/square tube centred on the sketch origin: `width` along the profile's horizontal
    (sketch x), `height` along its vertical (sketch y), uniform `wall`, corner radii outside/inside
    (0 = sharp). Pierce points are added at the origin (centre), the midpoints of the four outer
    sides and the four outer virtual corners unless `points` gives another list of (x, y).
    Returns (path, area_mm2)."""
    a, b = width / 2, height / 2
    if points is None:
        points = [(0, b), (0, -b), (a, 0), (-a, 0), (a, b), (-a, b), (-a, -b), (a, -b)]

    def draw(sk):
        _rounded_rect(sk, width, height, r_outer)
        _rounded_rect(sk, width - 2 * wall, height - 2 * wall, r_inner)

    path = _new_profile(draw, lib_root, standard, type_, size, points)
    return path, rounded_rect_area(width, height, r_outer) - rounded_rect_area(width - 2 * wall, height - 2 * wall, r_inner)


def pipe_profile(lib_root, standard, type_, size, od, wall):
    """Round pipe centred on the origin. Returns (path, area_mm2)."""
    def draw(sk):
        sk.circle(0, 0, od / 2)
        sk.circle(0, 0, od / 2 - wall)

    return _new_profile(draw, lib_root, standard, type_, size, []), math.pi * (od * od - (od - 2 * wall) ** 2) / 4


def angle_profile(lib_root, standard, type_, size, leg_h, leg_v, thickness):
    """L angle with sharp corners, outer corner at the sketch origin, legs along +x (leg_h) and +y
    (leg_v). An unsymmetric profile: use it to see what mirror/rotation/alignment do.
    Returns (path, area_mm2, centroid (x, y))."""
    t = thickness

    def draw(sk):
        sk.polyline([(0, 0), (leg_h, 0), (leg_h, t), (t, t), (t, leg_v), (0, leg_v)])

    a1, a2 = leg_h * t, (leg_v - t) * t
    cx = (a1 * leg_h / 2 + a2 * t / 2) / (a1 + a2)
    cy = (a1 * t / 2 + a2 * (t + (leg_v - t) / 2)) / (a1 + a2)
    return _new_profile(draw, lib_root, standard, type_, size, [(leg_h, 0), (0, leg_v)]), a1 + a2, (cx, cy)


def custom_profile(lib_root, standard, type_, size, draw, points=()):
    """Any profile: draw(sk) receives a swx.Sketch on the Front Plane (sketch x = profile horizontal,
    y = profile vertical, origin = default pierce point); `points` = extra pierce points (x, y)."""
    return _new_profile(draw, lib_root, standard, type_, size, points)


def profile_with_origin(src, origin, lib_root, standard, type_, size):
    """Copy of the weldment profile `src` (.sldlfp path) whose sketch ORIGIN is the point `origin`
    = (x, y) mm of the source profile sketch: the path then pierces the profile there without any
    'Locate Profile' step. The workaround for set_pierce_point / structural_member(pierce=) when
    SOLIDWORKS refuses to modify the member (COM error at fd.Groups on some existing parts): use
    this profile and no pierce argument. To put the profile on the other side of the path rotate
    the group (group(..., angle=180)) or mirror it. Lines, arcs and circles are copied
    (construction geometry and sketch points too); returns the new profile's path."""
    doc, err, warn = app().OpenDoc6(src, K.swDocPART, K.swOpenDocOptions_Silent | K.swOpenDocOptions_ReadOnly, "", 0, 0)
    if doc is None:
        raise SwxError("could not open profile %r: swFileLoadError_e=%s" % (src, err))
    doc = cast(doc, "IModelDoc2")
    try:
        f = next(x for x in features(doc) if x.GetTypeName2() == "ProfileFeature")
        sk = cast(f.GetSpecificFeature2(), "ISketch")
        ox, oy = origin
        segs = []
        for g in casts(sk.GetSketchSegments() or [], "ISketchSegment"):
            t, con = g.GetType(), bool(g.ConstructionGeometry)
            if t == K.swSketchLINE:
                l = cast(g, "ISketchLine")
                a, b = cast(l.GetStartPoint2(), "ISketchPoint"), cast(l.GetEndPoint2(), "ISketchPoint")
                segs.append(("line", con, a.X * 1e3 - ox, a.Y * 1e3 - oy, b.X * 1e3 - ox, b.Y * 1e3 - oy))
            elif t == K.swSketchARC:
                a = cast(g, "ISketchArc")
                c, q1, q2 = (cast(x, "ISketchPoint") for x in (a.GetCenterPoint2(), a.GetStartPoint2(), a.GetEndPoint2()))
                if a.IsCircle():
                    segs.append(("circle", con, c.X * 1e3 - ox, c.Y * 1e3 - oy, a.GetRadius() * 1e3))
                else:
                    segs.append(("arc", con, c.X * 1e3 - ox, c.Y * 1e3 - oy, q1.X * 1e3 - ox, q1.Y * 1e3 - oy,
                                 q2.X * 1e3 - ox, q2.Y * 1e3 - oy, a.GetRotationDir() > 0))
            else:
                raise SwxError("profile_with_origin copies lines, arcs and circles only (segment type %s found)" % t)
        pts = [(q.X * 1e3 - ox, q.Y * 1e3 - oy) for q in casts(sk.GetSketchPoints2() or [], "ISketchPoint")]
    finally:
        close(doc)

    def draw(k):
        for g in segs:
            if g[0] == "line":
                o = k.line(*g[2:6])
            elif g[0] == "circle":
                o = k.circle(*g[2:5])
            else:
                o = k.arc(*g[2:8], ccw=g[8])
            if g[1]:
                o.ConstructionGeometry = True

    # every vertex of the source stays a possible pierce point; the old origin becomes one too
    return _new_profile(draw, lib_root, standard, type_, size, [q for q in pts if math.hypot(*q) > 1e-9] + [(-ox, -oy)])


def std_profiles(standard=None, roots=None):
    """Profiles found under the weldment profile file locations (or `roots`):
    [{standard, type, size, path, config}] . Two layouts exist and both are returned:
      <root>\\<standard>\\<type>\\<size>.sldlfp           -> config ''   (older libraries, custom ones)
      <root>\\<standard>\\<type>.sldlfp + configurations  -> one row per file, size None, config None:
           the sizes are CONFIGURATIONS of that file - list them with profile_configs(path) and pass
           one as structural_member(..., config=...)."""
    out = []
    for root in (roots or profile_locations()):
        if not os.path.isdir(root):
            continue
        for std in sorted(os.listdir(root)):
            if standard and std.lower() != standard.lower():
                continue
            d = os.path.join(root, std)
            if not os.path.isdir(d):
                continue
            for t in sorted(os.listdir(d)):
                p = os.path.join(d, t)
                if os.path.isdir(p):
                    for s in sorted(os.listdir(p)):
                        if s.lower().endswith(".sldlfp"):
                            out.append({"standard": std, "type": t, "size": s[:-7], "path": os.path.join(p, s), "config": ""})
                elif t.lower().endswith(".sldlfp"):
                    out.append({"standard": std, "type": t[:-7], "size": None, "path": p, "config": None})
    return out


def profile_configs(path):
    """Configuration names (= sizes) of a configured profile file, without opening it."""
    r = app().GetConfigurationNames(path)
    return list(r or [])


def std_profile(standard, type_, size=None, roots=None):
    """(path, config) of a library profile, e.g. std_profile('iso', 'square tube', '40 x 40 x 4').
    Pass both to structural_member(doc, path, groups, config=config)."""
    rows = [r for r in std_profiles(standard, roots) if r["type"].lower() == type_.lower()]
    for r in rows:
        if r["size"] is not None and (size is None or r["size"].lower() == size.lower()):
            return r["path"], ""
    for r in rows:
        if r["size"] is None:
            cfgs = profile_configs(r["path"])
            if size is None:
                return r["path"], cfgs[0]
            for c in cfgs:
                if c.lower() == size.lower():
                    return r["path"], c
            raise SwxError("profile %s/%s has no size %r; sizes: %s" % (standard, type_, size, cfgs))
    raise SwxError("no profile %s/%s in %s" % (standard, type_, roots or profile_locations()))


# ---------------------------------------------------------------- structural members
def weldment(doc):
    """Insert the Weldment feature (once per part; makes new features default to separate bodies
    and creates the cut list). Returns the feature; does nothing if the part already has one."""
    for f in features(doc):
        if f.GetTypeName2() == "WeldmentFeature":
            return f
    return _feat(doc.FeatureManager.InsertWeldmentFeature(), "weldment feature")


def _segs(doc, sketch, items):
    """Sketch segment objects from names ('Line3'), dicts of sketch3d_segments or raw objects."""
    by = None
    out = []
    for it in items:
        if isinstance(it, str):
            if by is None:
                by = {s["name"]: s["obj"] for s in sketch3d_segments(doc, sketch)}
            if it not in by:
                raise SwxError("no segment %r in %s (has %s)" % (it, sketch, sorted(by)))
            out.append(by[it])
        elif isinstance(it, dict):
            out.append(it["obj"])
        else:
            out.append(it)
    return out


def group(segments, corner="miter", angle=0.0, align=None, align_axis="horizontal", mirror=None,
          gap=0.0, gap_other=0.0, merge_miter=False, merge_arcs=False):
    """One structural-member group (a plain dict; structural_member() turns it into the API object).
    segments  : segment names of the path sketch ('Line1', 'Arc2', ...) or segment objects. A group
                is either a CONTIGUOUS chain (end to end; closed loops allowed) or a set of
                PARALLEL disjoint lines. Lines that meet at a point where a third segment of the same
                group also ends are refused - put the third one in another group.
    corner    : treatment at the corners INSIDE the group: 'miter' | 'butt1' | 'butt2' | 'none'.
                Tangent line-arc junctions are simply cut square whatever is chosen.
    angle     : rotation of the profile about the path, degrees.
    align     : segment name/object or edge the profile's horizontal (or vertical, see align_axis)
                axis is aligned with, instead of the default orientation; `angle` is added to it.
    mirror    : None | 'horizontal' | 'vertical' - mirror the profile about that axis of its sketch.
    gap       : gap between the segments of this group at their corners; gap_other: gap between
                this group's ends and the members of other groups of the same feature.
    merge_miter / merge_arcs: merge mitred bodies / tangent arc bodies into one body."""
    return dict(segments=list(segments), corner=corner, angle=angle, align=align, align_axis=align_axis,
                mirror=mirror, gap=gap, gap_other=gap_other, merge_miter=merge_miter, merge_arcs=merge_arcs)


def structural_member(doc, profile, groups, sketch=None, config="", coped=False, protrusion=False, pierce=None):
    """Insert one Structural Member feature and return it (IFeature; name like 'WLDM-EX1 (1)').

    profile : path of the .sldlfp (see rect_tube_profile / std_profile). It does not have to be in
              the file locations for the API, only for the user interface.
    groups  : list of group(...) dicts (or one). Groups of one feature trim each other: a LATER
              group is cut back to the outside of the members of EARLIER groups it meets.
    sketch  : name of the path sketch when segments are given by name.
    config  : configuration (size) of a configured library profile, '' otherwise.
    coped   : cut between groups follows the other member's shape (coped) instead of a plane.
    pierce  : (x, y) mm of the profile-sketch point to put on the path (must be a vertex / sketch
              point of the profile), applied to all groups; None = profile sketch origin.
    The Weldment feature is added automatically. Members are separate bodies named
    '<feature>[n]'; list them with member_bodies(doc, feature)."""
    if isinstance(groups, dict):
        groups = [groups]
    weldment(doc)
    fm = doc.FeatureManager
    objs = []
    for g in groups:
        o = cast(fm.CreateStructuralMemberGroup(), "IStructuralMemberGroup")
        o.Segments = obj_array(_segs(doc, sketch, g["segments"]))
        c = CORNERS[g["corner"]]
        o.ApplyCornerTreatment = c != 0
        if c:
            o.CornerTreatmentType = c
            if c == 1 and g.get("merge_miter"):
                o.MiterMergeCondition = True
        if g.get("merge_arcs"):
            o.MergeArcSegmentBodies = True
        if g.get("align") is not None:
            al = g["align"]
            if isinstance(al, (str, dict)):
                al = _segs(doc, sketch, [al])[0]
            o.AlignmentVector = al
            o.AlignAxis = AXES[g.get("align_axis", "horizontal")]
        if g.get("angle"):
            o.Angle = math.radians(g["angle"])
        if g.get("mirror"):
            o.MirrorProfile = True
            o.MirrorProfileAxis = AXES[g["mirror"]]
        if g.get("gap"):
            o.GapWithinGroup = g["gap"] / 1e3
        if g.get("gap_other"):
            o.GapForOtherGroups = g["gap_other"] / 1e3
        objs.append(o)
    clear(doc)
    f = fm.InsertStructuralWeldment5(profile, 2 if coped else 1, bool(protrusion), obj_array(objs), config or "")
    f = _feat(f, "structural member (profile %r; check the group rules in group())" % os.path.basename(profile))
    if pierce is not None:
        set_pierce_point(doc, f, pierce)
    return f


def member_profile_sketch(doc, member):
    """The profile sketch (IFeature) that a structural member feature owns (its sub-feature)."""
    f = feature(doc, member) if isinstance(member, str) else member
    s = f.GetFirstSubFeature()
    while s is not None:
        s = cast(s, "IFeature")
        if s.GetTypeName2() == "ProfileFeature":
            return s
        s = s.GetNextSubFeature()
    raise SwxError("no profile sketch under %r" % f.Name)


def profile_points(doc, member):
    """Candidate pierce points of a member's profile: [(x, y)] mm in profile-sketch coordinates."""
    sk = cast(member_profile_sketch(doc, member).GetSpecificFeature2(), "ISketch")
    return [(round(p.X * 1e3, 6), round(p.Y * 1e3, 6)) for p in casts(sk.GetSketchPoints2() or [], "ISketchPoint")]


def set_pierce_point(doc, member, xy, groups=None, tol=1e-3):
    """Locate the profile by another of its points ('Locate Profile'): xy = (x, y) mm in the profile
    sketch; the nearest sketch point within tol is used. groups = indices to change (default all).
    Moving the pierce point to (x, y) shifts the member by (-x, -y) in the profile's own axes."""
    f = feature(doc, member) if isinstance(member, str) else member
    sk = cast(member_profile_sketch(doc, f).GetSpecificFeature2(), "ISketch")
    pts = casts(sk.GetSketchPoints2() or [], "ISketchPoint")
    best = min(pts, key=lambda p: math.hypot(p.X * 1e3 - xy[0], p.Y * 1e3 - xy[1])) if pts else None
    if best is None or math.hypot(best.X * 1e3 - xy[0], best.Y * 1e3 - xy[1]) > tol:
        raise SwxError("profile has no sketch point at %r; it has %s" % (xy, profile_points(doc, f)))
    fd = cast(f.GetDefinition(), "IStructuralMemberFeatureData")
    fd.AccessSelections(doc, None)
    try:
        gs = casts(fd.Groups, "IStructuralMemberGroup")
        for i, g in enumerate(gs):
            if groups is None or i in groups:
                g.LocateProfilePoint = best
        fd.Groups = obj_array(gs)
        ok = f.ModifyDefinition(fd, doc, None)
    except Exception:
        fd.ReleaseSelectionAccess()
        raise
    if not ok:
        fd.ReleaseSelectionAccess()
        raise SwxError("pierce point change was refused")
    return f


def member_groups(doc, member):
    """Read back the groups of a structural member: [{segments:[names], corner, angle, mirror, gap, gap_other, align_axis}]."""
    f = feature(doc, member) if isinstance(member, str) else member
    fd = cast(f.GetDefinition(), "IStructuralMemberFeatureData")
    fd.AccessSelections(doc, None)
    out = []
    try:
        inv = {v: k for k, v in CORNERS.items() if k != "mitre"}
        for g in casts(fd.Groups, "IStructuralMemberGroup"):
            out.append({"segments": [s.GetName() for s in casts(g.Segments or [], "ISketchSegment")],
                        "corner": inv.get(g.CornerTreatmentType, g.CornerTreatmentType) if g.ApplyCornerTreatment else "none",
                        "angle": math.degrees(g.Angle), "mirror": ({1: "horizontal", 2: "vertical"}[g.MirrorProfileAxis] if g.MirrorProfile else None),
                        "gap": g.GapWithinGroup * 1e3, "gap_other": g.GapForOtherGroups * 1e3,
                        "aligned": g.AlignmentVector is not None, "align_axis": {1: "horizontal", 2: "vertical"}.get(g.AlignAxis)})
    finally:
        fd.ReleaseSelectionAccess()
    return out


# ---------------------------------------------------------------- bodies
def body_info(b, density_g_cm3=None):
    """{name, volume_mm3, com_mm, box ((x0,y0,z0),(x1,y1,z1)), mass_g (if density given), obj}."""
    b = cast(b, "IBody2")
    mp = b.GetMassProperties((density_g_cm3 or 1.0) * 1e3)
    bx = [v * 1e3 for v in b.GetBodyBox()]
    d = {"name": b.Name, "volume_mm3": mp[3] * 1e9, "area_mm2": mp[4] * 1e6, "com_mm": tuple(v * 1e3 for v in mp[0:3]),
         "box": (tuple(bx[0:3]), tuple(bx[3:6])), "obj": b}
    if density_g_cm3:
        d["mass_g"] = mp[5] * 1e3
    return d


def body_masses(doc, density_g_cm3=None):
    """body_info() of every solid body. density defaults to the part's material density, so
    sum(mass_g) == mass_props(doc)['mass_g'] when all bodies share the part material.
    Body NAMES change when a later feature touches the body (a trimmed member is renamed
    'Trim/Extend3'): identify members by position (body_at) rather than by name."""
    if density_g_cm3 is None:
        density_g_cm3 = mass_props(doc)["density_g_cm3"]
    return [body_info(b, density_g_cm3) for b in bodies(doc)]


def member_bodies(doc, member):
    """Bodies still named after structural member feature `member`: '<name>[n]', or just '<name>'
    when the feature made a single body."""
    name = member if isinstance(member, str) else member.Name
    return [b for b in bodies(doc) if b.Name.startswith(name + "[") or b.Name == name]


def body_at(doc, pt, tol=1e-3):
    """The solid body whose material contains / touches point pt (x, y, z mm). For a hollow member
    give a point ON A FACE of the wall, or use body_on_segment(). Raises unless exactly one body matches."""
    hits = []
    for b in bodies(doc):
        bx = [v * 1e3 for v in b.GetBodyBox()]
        if any(pt[i] < bx[i] - tol or pt[i] > bx[i + 3] + tol for i in range(3)):
            continue
        for f in casts(b.GetFaces(), "IFace2"):
            r = f.GetClosestPointOn(pt[0] / 1e3, pt[1] / 1e3, pt[2] / 1e3)
            if r is not None and math.dist([v * 1e3 for v in r[0:3]], pt) <= tol:
                hits.append(b)
                break
    if len(hits) != 1:
        raise SwxError("body_at%r matched %d bodies (give a point on a face of exactly one body)" % (tuple(pt), len(hits)))
    return hits[0]


def body_on_segment(doc, p1, p2, frac=0.5):
    """The member body that runs along the path segment p1-p2: the body whose bounding box contains
    the point at `frac` of the segment and whose box is the smallest such (so a point on a path
    line in the hollow of a tube still finds the tube). Use for straight members."""
    pt = tuple(p1[i] + (p2[i] - p1[i]) * frac for i in range(3))
    best = None
    for b in bodies(doc):
        bx = [v * 1e3 for v in b.GetBodyBox()]
        if all(bx[i] - 1e-6 <= pt[i] <= bx[i + 3] + 1e-6 for i in range(3)):
            size = math.dist(bx[0:3], bx[3:6])
            if best is None or size < best[0]:
                best = (size, b)
    if best is None:
        raise SwxError("no body around %r" % (pt,))
    return best[1]


def face_at(doc, pt, normal=None, body=None, tol=1e-3, first=False):
    """The face (IFace2) that contains point pt (mm); `normal` (unit vector) narrows the choice to
    planar faces facing that way, `body` to one body. Raises unless exactly one face matches;
    first=True returns the first of several (fine for coplanar faces of neighbouring members,
    e.g. as a Trim/Extend plane)."""
    hits = []
    for b in ([body] if body is not None else bodies(doc)):
        bx = [v * 1e3 for v in b.GetBodyBox()]
        if any(pt[i] < bx[i] - tol or pt[i] > bx[i + 3] + tol for i in range(3)):
            continue
        for f in casts(b.GetFaces(), "IFace2"):
            if normal is not None:
                if not cast(f.GetSurface(), "ISurface").IsPlane():
                    continue
                if math.dist(f.Normal, normal) > 1e-6:
                    continue
            r = f.GetClosestPointOn(pt[0] / 1e3, pt[1] / 1e3, pt[2] / 1e3)
            if r is not None and math.dist([v * 1e3 for v in r[0:3]], pt) <= tol:
                hits.append(f)
    if len(hits) != 1 and not (first and hits):
        raise SwxError("face_at%r matched %d faces" % (tuple(pt), len(hits)))
    return hits[0]


# ---------------------------------------------------------------- trim / extend
def trim_extend(doc, to_trim, boundary, kind="trim", gap=0.0, coped=False, allow_extension=True):
    """Trim/Extend feature. Returns the feature ('Trim/Extend1').

    to_trim  : body or list of bodies to trim (IBody2 objects - fetch them fresh, see body_at).
    boundary : bodies and/or planar faces that bound the trim.
               A FACE boundary cuts with the infinite plane of that face (a clean planar cut:
               volume = section area x length along the axis). One Trim/Extend feature trims ONE
               end of a member by ONE plane: with several faces in one call SOLIDWORKS applies
               only one of them, so a list of faces (one body to trim) is run as one feature per
               face here (the last feature is returned). Off-cuts beyond a plane stay as bodies:
               delete_bodies().
               A BODY boundary cuts the member where it enters that body (simple cut: by the
               body's contact faces extended; coped=True: around its actual shape).
    kind     : 'trim' (end trim) | 'miter' | 'butt1' | 'butt2' - the corner types of the
               Trim/Extend PropertyManager; for the last three give ONE body in each list.
               'miter' cuts AND EXTENDS both bodies to the bisector plane; 'butt1': to_trim stops on
               the boundary member, which runs through; 'butt2': to_trim runs through.
    gap      : weld gap between the trimmed member and the boundary.
    A member that only REACHES the boundary loses its end. A member whose path continues THROUGH
    the boundary plane is split: the far piece stays as a separate body (off-cut) - remove it
    with delete_bodies() (find it by position; check the body count after every trim).
    The trimmed body is renamed after this feature."""
    tb = list(to_trim) if isinstance(to_trim, (list, tuple)) else [to_trim]
    bd = list(boundary) if isinstance(boundary, (list, tuple)) else [boundary]
    if kind == "trim" and len(bd) > 1 and len(tb) == 1 and all(_is_face(o) for o in bd):
        # several planar faces in ONE call: SOLIDWORKS applies only one of the planes (measured).
        # One feature per face instead; the body is found again by a point inside it.
        probe = _inside_point(doc, tb[0], bd)
        made = None
        for fc in bd:
            made = trim_extend(doc, body_at(doc, probe) if made is not None else tb[0], fc, kind, gap, coped, allow_extension)
        return made
    opts = (1 if allow_extension else 0) | (2 if allow_extension else 0) | (4 if coped else 0) | 8
    clear(doc)
    for o in tb:
        select_obj(doc, o, append=True, mark=1)
    for o in bd:
        select_obj(doc, o, append=True, mark=2)
    before = {x.Name for x in features(doc) if x.GetTypeName2() == "WeldCornerFeat"}
    f = doc.FeatureManager.InsertWeldmentTrimFeature2(TRIM_KINDS[kind], opts, gap / 1e3, obj_array(tb), obj_array(bd))
    clear(doc)
    new = [x for x in features(doc) if x.GetTypeName2() == "WeldCornerFeat" and x.Name not in before]
    # the call returns an object even when SOLIDWORKS made nothing (e.g. a second mitre on an end that is
    # already mitred): trust the feature tree, not the return value
    if f is None or not new:
        raise SwxError("trim/extend (%s) made no feature - an end that is already mitred cannot be mitred again "
                       "(use corner_miter / cut_by_plane), and the boundary must meet the member" % kind)
    return new[-1]


def _is_face(o):
    import swx
    return isinstance(o.get("obj") if isinstance(o, dict) else o, swx.swm.IFace2)


def _inside_point(doc, body, faces_):
    """A point (mm) on `body` far from the planes of `faces_` at which body_at() finds this body
    alone - used to find the body again after each of several trims."""
    planes = []
    for f in faces_:
        pr = cast(cast(f, "IFace2").GetSurface(), "ISurface").PlaneParams
        planes.append((pr[0:3], [v * 1e3 for v in pr[3:6]]))
    cand = []
    for f in casts(body.GetFaces(), "IFace2"):
        bx = [v * 1e3 for v in f.GetBox()]
        c = [(bx[i] + bx[i + 3]) / 2 for i in range(3)]
        r = f.GetClosestPointOn(c[0] / 1e3, c[1] / 1e3, c[2] / 1e3)
        if r is None:
            continue
        q = tuple(v * 1e3 for v in r[0:3])
        cand.append((min(abs(_dot(_sub(q, pt), n)) for n, pt in planes), q))
    name = body.Name
    for d, q in sorted(cand, reverse=True):
        try:
            if body_at(doc, q).Name == name:
                return q
        except SwxError:
            continue
    raise SwxError("could not find a reference point on the body to trim")


def delete_bodies(doc, bodies_):
    """Delete/Keep Body feature that removes the given solid bodies (IBody2, fetched fresh).
    Needed after trim_extend on a member whose path runs THROUGH the boundary (a cross member
    drawn from outer line to outer line): the trim keeps the piece beyond the boundary as a body
    of its own (the UI's keep/discard choice is not in the API), and it stays in the mass and in
    the cut list until it is deleted. Returns the feature."""
    bs = list(bodies_) if isinstance(bodies_, (list, tuple)) else [bodies_]
    n0 = len(bodies(doc))
    clear(doc)
    for b in bs:
        select_obj(doc, b, append=True)
    f = _feat(doc.FeatureManager.InsertDeleteBody2(False), "delete body")
    clear(doc)
    if len(bodies(doc)) != n0 - len(bs):
        raise SwxError("delete_bodies: %d bodies before, %d after, asked to delete %d" % (n0, len(bodies(doc)), len(bs)))
    return f


# ---------------------------------------------------------------- end caps, gussets
def end_cap(doc, end_faces, thickness, direction="outward", inset=0.0, offset=None, ratio=0.5,
            chamfer=None, fillet=None, reverse=False):
    """End Cap on the open end face(s) of tube members (the annular planar end faces).
    direction : 'outward' (cap added beyond the end: member keeps its length),
                'inward' (the tube is shortened by `thickness`, overall length unchanged),
                'inset' (cap sits `inset` inside the tube end).
    offset    : distance from the tube's outer edge to the cap edge; None -> ratio x wall thickness.
    chamfer / fillet : corner treatment size of the cap, None for sharp corners.
    Returns the feature. Each cap is a new body (a cut-list item of its own).
    Tested: outward, inward, offset, ratio default, chamfer. Untested: inset, fillet, reverse."""
    fs = list(end_faces) if isinstance(end_faces, (list, tuple)) else [end_faces]
    clear(doc)
    for f in fs:
        select_obj(doc, f, append=True, mark=1)
    d = {"outward": 0, "inward": 1, "inset": 2}[direction]
    corner = chamfer is not None or fillet is not None
    val = (chamfer if chamfer is not None else fillet if fillet is not None else 0.0) / 1e3
    ft = doc.FeatureManager.InsertEndCapFeature3(thickness / 1e3, offset is not None, chamfer is not None or fillet is None,
                                                 (offset or 0.0) / 1e3, ratio, val, corner, inset / 1e3, bool(reverse), d)
    clear(doc)
    return _feat(ft, "end cap")


def gusset(doc, face1, face2, thickness, d1, d2, d3=None, angle=None, d4=None, chamfer=None,
           location="center", side="both", offset=0.0, flip_offset=False, swap=False):
    """Gusset between two planar faces that meet at an edge (inside corner of two members).
    Triangular: d1 along face1's side, d2 along face2's side. Polygonal: give d3 (the short
    return edge) and either angle (degrees) or d4. chamfer = (d5, d6) cuts the inside corner for
    the weld bead. location: 'start' | 'center' | 'end' along the common edge (+ offset).
    side: 'inner' | 'both' | 'outer' = which side of the location plane the thickness goes.
    Returns the feature; the gusset is a new body.
    Tested: triangle, polygon with d3 + 45 deg angle, centre/both. Untested: d4, chamfer, offset,
    start/end locations, inner/outer sides - measure the body when you use them."""
    clear(doc)
    select_obj(doc, face1, append=True, mark=1)
    select_obj(doc, face2, append=True, mark=1)
    poly = d3 is not None
    cham = chamfer is not None
    ft = doc.FeatureManager.InsertGussetFeature3(
        thickness / 1e3, {"inner": 0, "both": 1, "outer": 2}[side], {"start": 0, "center": 1, "end": 2}[location],
        poly, d1 / 1e3, d2 / 1e3, (d3 or 0.0) / 1e3, math.radians(angle or 45.0), (d4 or 0.0) / 1e3,
        bool(offset), offset / 1e3, 0, bool(flip_offset), bool(swap), d4 is not None,
        (chamfer[0] if cham else 0.0) / 1e3, (chamfer[1] if cham else 0.0) / 1e3, math.radians(45.0), cham, cham)
    clear(doc)
    return _feat(ft, "gusset")


# ---------------------------------------------------------------- cut list
def cut_list(doc, update=True):
    """Update the cut list and read it: [{name, type, qty, bodies:[names], props:{...}, length,
    total_length}] - one entry per cut-list item folder (identical bodies are grouped).
    props are the cut-list properties as SOLIDWORKS evaluates them (LENGTH, ANGLE1, ANGLE2,
    DESCRIPTION, MATERIAL, QUANTITY, TOTAL LENGTH, ...; numbers converted to float, in document
    units and decimals). length = float(LENGTH) or None; total_length = qty x length."""
    if update:
        doc.ForceRebuild3(False)
    out = []
    for f in features(doc):
        t = f.GetTypeName2()
        if t not in ("CutListFolder", "SolidBodyFolder", "SubWeldFolder"):
            continue
        bf = cast(f.GetSpecificFeature2(), "IBodyFolder")
        if t == "SolidBodyFolder":
            if update:
                try:
                    bf.SetAutomaticCutList(True)
                    bf.UpdateCutList()
                except Exception:
                    pass
            continue
        n = bf.GetBodyCount()
        if not n:
            continue
        names = [b.Name for b in casts(bf.GetBodies() or [], "IBody2")]
        pm = cast(f.CustomPropertyManager, "ICustomPropertyManager")
        d = {}
        for k in pm.GetNames() or []:
            r = pm.Get6(k, False, "", "", False, False)
            v = r[2]
            try:
                v = float(v)
            except (TypeError, ValueError):
                try:
                    if k.upper().startswith("ANGLE"):
                        v = float(str(v).rstrip("\u00b0 "))      # '45°' -> 45.0
                except ValueError:
                    pass
            d[k] = v
        L = d.get("LENGTH")
        L = L if isinstance(L, float) else None
        out.append({"name": f.Name, "type": {1: "solid", 2: "sheet metal", 3: "weldment"}.get(bf.GetCutListType(), bf.GetCutListType()),
                    "qty": n, "bodies": names, "props": d, "length": L,
                    "total_length": (L * n if L is not None else None)})
    return out


def cut_list_totals(doc, update=True):
    """{profile: total length mm} summed over the cut-list items that have a LENGTH (structural
    members), keyed by DESCRIPTION (library profiles carry one) or else by the profile name taken
    from the body name. Bodies renamed by a Trim/Extend land under 'Trim/Extend<n>' - then go by
    cut_list() and the item LENGTHs instead."""
    tot = {}
    for it in cut_list(doc, update):
        if it["length"] is not None:
            k = str(it["props"].get("DESCRIPTION") or it["bodies"][0].split(" (")[0].split("[")[0])
            tot[k] = tot.get(k, 0.0) + it["total_length"]
    return tot


def cut_scoped(doc, sketch, bodies_, depth=None, through_all=True, both=True, reverse=False):
    """Extruded cut of a closed sketch that affects ONLY the given bodies (feature scope), e.g. a
    true cope: the circle of a pipe's outside diameter cut through the member that lands on it.
    through_all + both (default) cuts in both directions; otherwise blind `depth` mm.
    Other bodies the cut passes through are left alone."""
    bs = list(bodies_) if isinstance(bodies_, (list, tuple)) else [bodies_]
    clear(doc)
    select(doc, sketch, "SKETCH")
    for b in bs:
        select_obj(doc, b, append=True, mark=8)       # mark 8 = feature-scope body
    t = K.swEndCondThroughAll if through_all else K.swEndCondBlind
    f = doc.FeatureManager.FeatureCut4(
        not (through_all and both), False, reverse, t, t if (through_all and both) else K.swEndCondBlind, (depth or 0.0) / 1e3, 0.0,
        False, False, False, False, 0.0, 0.0, False, False, False, False, False, True, False, True, True, False,
        K.swStartSketchPlane, 0.0, False, False)
    clear(doc)
    return _feat(f, "scoped cut of %s" % sketch)


def cope(doc, body, p1, p2, radius, extend=0.0):
    """COPED end by real geometry: cut `body` (IBody2, fetched fresh) with the solid cylinder of
    `radius` mm around the line p1 -> p2 (mm; the path line of the round member it lands on, radius
    = that member's OUTSIDE radius; `extend` lengthens the cylinder at both ends). Only this body
    is cut (feature scope); the boundary member stays whole. Returns the cut feature.
    This is what a coped pipe-to-pipe joint is and what the API's own trim cannot build
    (structural-member and Trim/Extend 'coped' options give flat cuts - see the module document).
    Use: build the members UNTRIMMED / with their path ends on the boundary's axis (so the end
    reaches inside the boundary pipe), then cope each landing member with every pipe it lands on,
    in the trim order of the drawing (a member coped earlier is itself a boundary for later ones:
    cope with the boundary's full path line). A member whose path runs THROUGH the boundary is
    split in two bodies: delete the off-cut with delete_bodies(). Bodies are renamed by the cut:
    fetch them again (body_at / body_on_segment).
    A coped end at an angle other than 90 degrees reads about 1e-4 light in mass properties (the
    same tolerance artefact as mitred pipes, see the module document)."""
    body = cast(body, "IBody2")
    a = _unit(_sub(p2, p1))
    L = _len(_sub(p2, p1)) + 2.0 * extend
    mid = _mul(_add(p1, p2), 0.5)
    t = (1.0, 0.0, 0.0) if abs(a[0]) < 0.9 else (0.0, 1.0, 0.0)
    u = _unit(_cross(a, t)); v = _cross(a, u)
    v0 = body.GetMassProperties(1.0)[3]
    pl = ref_plane_3pts(doc, mid, _add(mid, _mul(u, 100.0)), _add(mid, _mul(v, 100.0)))
    sk = Sketch(doc, pl.Name)
    c = sk.to_sketch(*mid)
    sk.circle(c[0], c[1], radius)
    sname = sk.close()
    clear(doc)
    select(doc, sname, "SKETCH")
    select_obj(doc, body, append=True, mark=8)       # mark 8 = feature-scope body
    f = doc.FeatureManager.FeatureCut4(
        True, False, False, K.swEndCondMidPlane, K.swEndCondBlind, L / 1e3, 0.0, False, False, False, False,
        0.0, 0.0, False, False, False, False, False, True, False, True, True, False, K.swStartSketchPlane, 0.0, False, False)
    clear(doc)
    f = _feat(f, "cope cut (the cylinder must intersect the body)")
    return f


def coped_volume(p1, p2, section, start=(), end=(), planes=(), n=200, square_ends=True):
    """Volume and centroid of ONE straight member with coped / mitred ends, by numerical integration
    over the fibres of its section - an independent check of cope() and the tool for frames that
    are quicker to compute than to build. Pure Python + numpy, no SOLIDWORKS. All mm.
      p1, p2  : ends of the member's path line (the member exists for 0 <= t <= |p2 - p1|).
      section : ('pipe', od, wall) | ('bar', d) | ('tube', w, h, wall) (sharp corners; w along `u`)
                | ('tube', w, h, wall, u) with u = direction of the profile's horizontal.
      start / end : boundary cylinders coping the START / END of the member: [(q1, q2, R), ...] =
                the solid cylinder of radius R about the INFINITE line through q1, q2. A fibre that
                enters the cylinder is cut where it leaves it (start) / enters it (end); fibres
                that miss it are not cut.
      planes  : [(normal, point), ...] - keep the side the normal points to (mitre and flat cuts;
                for a mitre between this member and its neighbour at node P: normal = u_self -
                u_other with both unit vectors pointing AWAY from P, point = P).
      square_ends : True - the member also stops square at p1 and p2 (nothing beyond the path
                ends). False - only the planes / cylinders end it: needed for MITRES, whose outer
                side reaches past the node (then every end must have a plane or a cylinder).
      n       : radial subdivisions (error about (1/n)^2; n=200 gives 1e-5 relative).
    Returns (volume mm^3, (cx, cy, cz))."""
    import numpy as np
    unit = lambda q: np.array(q, float) / np.linalg.norm(np.array(q, float))
    p1 = np.array(p1, float); p2 = np.array(p2, float)
    L = float(np.linalg.norm(p2 - p1)); a = (p2 - p1) / L
    kind = section[0]
    if kind in ("pipe", "bar"):
        ro = section[1] / 2.0
        ri = ro - section[2] if kind == "pipe" else 0.0
        r = ri + (np.arange(n) + 0.5) * (ro - ri) / n
        ph = (np.arange(2 * n) + 0.5) * math.pi / n
        R_, P_ = np.meshgrid(r, ph)
        su, sv, w = (R_ * np.cos(P_)).ravel(), (R_ * np.sin(P_)).ravel(), (R_ * ((ro - ri) / n) * (math.pi / n)).ravel()
        uh = None
    elif kind == "tube":
        W, H, tw = section[1:4]
        uh = section[4] if len(section) > 4 else None
        us, vs, ws = [], [], []
        for u0, u1, v0, v1 in ((-W / 2, W / 2, H / 2 - tw, H / 2), (-W / 2, W / 2, -H / 2, -H / 2 + tw),
                               (-W / 2, -W / 2 + tw, -H / 2 + tw, H / 2 - tw), (W / 2 - tw, W / 2, -H / 2 + tw, H / 2 - tw)):
            uu = u0 + (np.arange(n) + 0.5) * (u1 - u0) / n; vv = v0 + (np.arange(n) + 0.5) * (v1 - v0) / n
            U, V = np.meshgrid(uu, vv)
            us.append(U.ravel()); vs.append(V.ravel()); ws.append(np.full(U.size, (u1 - u0) * (v1 - v0) / n / n))
        su, sv, w = np.concatenate(us), np.concatenate(vs), np.concatenate(ws)
    else:
        raise SwxError("section must be ('pipe', od, wall), ('bar', d) or ('tube', w, h, wall[, u])")
    if uh is None:
        tt = np.array([0, 1, 0.0]) if abs(a[1]) < 0.9 else np.array([1, 0, 0.0])
        u = unit(np.cross(tt, a))
    else:
        u = unit(np.array(uh, float) - np.dot(uh, a) * a)
    v = np.cross(a, u)
    base = p1[None, :] + su[:, None] * u + sv[:, None] * v
    t0 = np.full(len(su), 0.0 if square_ends else -1e9); t1 = np.full(len(su), L if square_ends else 1e9)
    for nn, pt in planes:
        nn = np.array(nn, float); pt = np.array(pt, float)
        A = nn @ a; B = (pt - base) @ nn
        if A > 1e-12:
            t0 = np.maximum(t0, B / A)
        elif A < -1e-12:
            t1 = np.minimum(t1, B / A)
        else:
            t1 = np.where(B > 0, t0, t1)
    for which, cyls in ((0, start), (1, end)):
        for q1, q2, Rc in cyls:
            q1 = np.array(q1, float); c = unit(np.array(q2, float) - q1)
            d0 = base - q1; d0p = d0 - (d0 @ c)[:, None] * c; ap = a - (a @ c) * c
            AA = ap @ ap; BB = 2 * (d0p @ ap); CC = (d0p * d0p).sum(1) - Rc * Rc
            if AA < 1e-12:
                continue
            disc = BB * BB - 4 * AA * CC; hit = disc > 0
            sq = np.sqrt(np.where(hit, disc, 0)); ta = (-BB - sq) / (2 * AA); tb = (-BB + sq) / (2 * AA)
            if which == 0:
                t0 = np.where(hit, np.maximum(t0, tb), t0)
            else:
                t1 = np.where(hit, np.minimum(t1, ta), t1)
    Ls = np.clip(t1 - t0, 0, None); tm = (t0 + t1) / 2
    V = float((Ls * w).sum())
    cen = ((base * (Ls * w)[:, None]).sum(0) + a * (Ls * tm * w).sum()) / V
    return V, tuple(float(x) for x in cen)


# ---------------------------------------------------------------- plane cuts (what Trim/Extend cannot do)
def ref_plane_3pts(doc, p0, p1, p2):
    """Reference plane through three model points (mm): a helper 3D sketch with three points is
    created first. Returns the plane IFeature."""
    s = Sketch3D(doc)
    for p in (p0, p1, p2):
        s.point(p)
    name = s.close()
    clear(doc)
    for i in range(3):
        select(doc, "Point%d@%s" % (i + 1, name), "EXTSKETCHPOINT", append=i > 0, mark=i)
    if doc.FeatureManager.InsertRefPlane(4, 0, 4, 0, 4, 0) is None:
        raise SwxError("reference plane through 3 points failed")
    clear(doc)
    return cast(doc.Extension.GetLastFeatureAdded(), "IFeature")


def _extreme(body, n):
    r = body.GetExtremePoint(n[0], n[1], n[2], 0, 0, 0)
    return tuple(v * 1e3 for v in r[1:4])


def cut_by_plane(doc, body, point, normal, size=None):
    """Cut ONE body with the plane through `point` (mm) and remove everything on the side `normal`
    points to. The other bodies are untouched (feature scope = this body). Built from a reference
    plane, a large rectangle sketch and a blind extruded cut, so it is an ordinary editable
    feature. Returns the cut feature, or None when the body has nothing on that side.
    This is the tool for cuts Trim/Extend refuses: a second mitre on an end that is already
    mitred (three-member corners), or a cut by a plane no face lies on."""
    body = cast(body, "IBody2")
    n = _unit(normal)
    far = _extreme(body, n)
    depth_needed = _dot(_sub(far, point), n)
    if depth_needed <= 1e-6:
        return None
    bx = [v * 1e3 for v in body.GetBodyBox()]
    R = size or 2.0 * math.dist(bx[0:3], bx[3:6]) + 2.0 * max(abs(_dot(_sub(bx[0:3], point), n)), 1.0)
    a = (1.0, 0.0, 0.0) if abs(n[0]) < 0.9 else (0.0, 1.0, 0.0)
    u = _unit(_cross(n, a)); v = _cross(n, u)
    pl = ref_plane_3pts(doc, point, _add(point, _mul(u, 100.0)), _add(point, _mul(v, 100.0)))
    sk = Sketch(doc, pl.Name)
    cs = [sk.to_sketch(*_add(point, _add(_mul(u, R * i), _mul(v, R * j)))) for i, j in ((-1, -1), (1, -1), (1, 1), (-1, 1))]
    sk.polyline(cs)
    o, ex, ey = sk.to_model(0, 0), sk.to_model(1, 0), sk.to_model(0, 1)
    ns = _cross(_sub(ex, o), _sub(ey, o))            # sketch normal; a cut goes OPPOSITE to it by default
    reverse = _dot(ns, n) > 0
    sname = sk.close()
    clear(doc)
    select(doc, sname, "SKETCH")
    select_obj(doc, body, append=True, mark=8)       # mark 8 = feature-scope body
    f = doc.FeatureManager.FeatureCut4(
        True, False, reverse, K.swEndCondBlind, K.swEndCondBlind, (depth_needed + 1.0) / 1e3, 0.0, False, False, False, False,
        0.0, 0.0, False, False, False, False, False, True, False, True, True, False, K.swStartSketchPlane, 0.0, False, False)
    clear(doc)
    f = _feat(f, "plane cut")
    for fc in casts(f.GetFaces() or [], "IFace2"):
        nb = cast(fc.GetBody(), "IBody2")
        if _dot(_sub(_extreme(nb, n), point), n) > 1e-6:
            raise SwxError("plane cut went the wrong way")
        break
    return f


def miter_planes(vertex, directions):
    """Mitre (bisector) planes of a corner where members leave `vertex` along unit `directions`:
    for member i the list of normals pointing to what must be REMOVED from it, one per other
    member: n_ij = u_j - u_i. Two members with the same section meet on that plane."""
    us = [_unit(d) for d in directions]
    return [[_sub(us[j], us[i]) for j in range(len(us)) if j != i] for i in range(len(us))]


def corner_miter(doc, vertex, far_points, skip=()):
    """Make all members meeting at `vertex` (mm) end in a common mitred corner by plane cuts.
    far_points: for each member the OTHER end of its path line (or any point further along it) -
    it gives the member's direction and finds its body (body_on_segment(vertex, far)).
    Every member is cut by the bisector plane with each other member; pairs in `skip`
    (index tuples) are left out, and cuts that would remove nothing are skipped automatically.
    The members must already reach past the vertex far enough to fill the corner: mitre two of
    them first (group corner 'miter' or trim_extend(kind='miter'), which EXTENDS both), and draw
    the path of a further member a section diagonal longer than the vertex.
    Returns the list of cut features made."""
    dirs = [_unit(_sub(p, vertex)) for p in far_points]
    made = []
    for i, p in enumerate(far_points):
        for j in range(len(far_points)):
            if j == i or (i, j) in skip or (j, i) in skip:
                continue
            b = body_on_segment(doc, vertex, p)
            f = cut_by_plane(doc, b, vertex, _sub(dirs[j], dirs[i]))
            if f is not None:
                made.append(f)
    return made
