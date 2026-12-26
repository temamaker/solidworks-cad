# Surfacing module

Read this when the task involves surface bodies: extruded / revolved / swept / lofted / boundary /
filled / planar / offset surfaces, trim, untrim, extend, knit, thicken, delete or replace face,
face fillets, curves (split line, projected, through points, 3D-sketch splines), closing an
imported surface into a solid, or checking a surface (area, open edges, tangency / curvature
across an edge). The general method in `SKILL.md` (read the drawing,
script the build, verify) still applies; this file adds what is specific.

```python
sys.path.insert(0, r"<skill folder>")
from swx import *
from swx_su import *          # helpers below; every one is exercised in tests/test_su.py
```

`swx_su` re-exports the surface helpers that already live in `swx_mold.py` (`sheet_bodies`,
`body`, `body_box`, `body_props`, `faces_area`, `planar_surface`, `ruled_surface`,
`cut_with_surface`, `delete_bodies`, `keep_bodies`, `combine`, `import_part`), so one import is
enough. Its own `knit` replaces the mold one (same call, plus gap control).

Every helper is checked against a closed form in `tests/test_su.py`.

Units: mm, mm^2, mm^3, degrees, grams, like the rest of swx. Points are model coordinates in mm.

## 1. Workflow

1. **Look before drawing.** `feature_tree(doc)`, `surface_table(doc)` (every surface body with
   its faces, areas, open edges), `contact_sheet(doc, png)`. On an imported part list the
   sketches: a sketch that holds only a **Sketch Picture** has no segments - the picture is a
   tracing aid, not geometry (section 5.1).
2. **Curves first.** Every sweep / loft / boundary / fill lives on its curves. Take boundaries
   from the model as edge objects (`open_edges(body)`), sample them with `edge_points(edge, n)`,
   and build new ones with `sketch_spline` (2D) or `spline_3d` / `Sketch3D` (3D).
3. **One surface per feature**, then `surface_area(body)` and `open_edges(body)` straight away.
   The return value of a surface feature call is not proof (some return None on success):
   every helper here checks for the new body instead.
4. **Join**: `face_fillet` (two bodies -> trimmed and knit into one) or `trim_surface` + `knit`.
5. **Close**: `planar_surface` / `fill_surface` on the open loops, `knit`, check
   `open_edges == []`, then `knit(try_solid=True)` or `solid_from_surface`.
6. **Measure**: `surface_area(face or body)`, `mass_props(doc)` after `set_material`.
   Run the checklist in section 6.

Face / edge / body objects die with every new feature or sketch (COM "disconnected" or a silent
wrong pick). Re-query (`body(doc, name)`, `open_edges`, `faces(doc, "surface")`) after each step;
keep names and coordinates, not objects.

## 2. Helpers

| Group | Helper | What it does / returns |
|---|---|---|
| Curves | `sketch_spline(doc, plane, pts, extra_lines=())` | 2D sketch with one spline through model points; sketch name |
| | `Sketch3D(doc)` `.line/.spline/.point/.convert/.close()` | 3D sketch in model mm; `spline_3d(doc, pts)` one-liner |
| | `curve_through_points(doc, pts)` | Curve Through XYZ Points feature (reference curve) |
| | `projected_curve(doc, sketch, faces)` | sketch projected on faces |
| | `composite_curve(doc, items)` | sketches / edges / curves joined end to end |
| | `split_line(doc, sketch, faces)` | projection split line; returns the number of faces added |
| | `edge_points(edge, n)` / `edge_length(edge)` / `curve_length(doc, name)` | sample / measure |
| Create | `extrude_surface(doc, sketch, depth, depth2=None, midplane=False, draft_deg=0, cap_ends=False)` | open or closed profile |
| | `revolve_surface(doc, sketch, angle_deg=360, axis=None, midplane=False)` | axis = centreline in the sketch or a named axis / sketch line |
| | `sweep_surface(doc, profile, path, guides=(), twist='follow_path' \| 'keep_normal')` | profile / path / guides: sketch names, edge objects, curve names |
| | `loft_surface(doc, profiles, guides=(), centerline=None, closed=False, start=None, end=None)` | `start` / `end`: `None`, `'normal'`, `'vector'`, `'tangent'` (to the face next to an edge profile), `'curvature'` |
| | `boundary_surface(doc, dir1, dir2=(), tangency1=None, tangency2=None)` | one or two directions; end conditions `'tangent'`, `'curvature'`, `'normal'`, `('tangent', 2.0)` (section 3.5) |
| | `boundary_end_conditions(doc, feature, dir1, dir2)` | the same for an existing Boundary Surface |
| | `fill_surface(doc, boundaries, constraints=(), merge=False, try_solid=False)` | boundaries: items or `(item, 'contact' \| 'tangent' \| 'curvature')`; constraint curves = sketches / points inside |
| | `planar_surface(doc, sketch or edges)` | (from swx_mold) bounded planar patch |
| | `offset_surface(doc, faces, distance, reverse=False)` | distance 0 = copy of the faces as a new body |
| | `ruled_surface(...)` | (from swx_mold) |
| Edit | `extend_surface(doc, edges_or_faces, distance, linear=False)` | same surface or linear extension |
| | `trim_surface(doc, tools, picks, keep=True, mutual=False, knit_result=True)` | tools: sketch / plane / surface body; picks: points on the pieces to keep (or remove) |
| | `untrim_surface(doc, face_or_edges, which='all' \| 'internal' \| 'external', merge=True)` | removes trim loops / extends an edge |
| | `delete_face(doc, faces, mode='delete' \| 'patch' \| 'fill')` | on solids and surfaces; `{'solids','sheets','volume_mm3'}` |
| | `replace_face(doc, target_faces, replacement)` | solid or surface face replaced by a surface body |
| | `face_fillet(doc, faces1, faces2, radius, curvature_continuous=False, trim=True)` | between two surface bodies or two face sets; `{'feature','faces','area_mm2','reverse'}` |
| | `surface_fillet(doc, edges, radius, curvature_continuous=False)` | edge fillet on ONE knit surface body |
| Bodies | `knit(doc, surfaces=None, try_solid=False, merge=True, tol=None, gap_max=None)` | `{'feature','sheets','solids','open_edges'}` |
| | `mirror_bodies(doc, plane, bodies=None, knit_surfaces=True)` | mirror surface / solid bodies |
| | `move_copy_bodies(doc, bodies, translate=None, rotate_deg=None, about=(0,0,0), copy=False)` | Move/Copy Body |
| | `thicken(doc, surface, thickness, side='one' \| 'other' \| 'both')` / `thicken_cut(...)` | boss / cut |
| | `solid_from_surface(doc, surface=None)` | closed surface body -> solid (Thicken "create solid from enclosed volume") |
| | `cut_with_surface(...)` | (from swx_mold) |
| Import | `import_surfaces(path)` | Parasolid / STEP / IGES keeping surface bodies as they are |
| | `check_bodies(doc)` | per body: geometry faults (`Check3`), open edges, gap count |
| | `import_diagnosis(doc)` | Import Diagnostics "attempt to heal all"; before / after |
| Measure | `surface_area(face \| body \| list)` | mm^2 |
| | `surface_table(doc)` | per surface body: faces (type, area), total, open edges, box |
| | `open_edges(body)` | edges with one face: `[{'obj','p1','p2','mid','length','body'}]` |
| | `gap_report(doc, max_gap=1.0)` | pairs of open edges that run alongside each other, with the distance |
| | `edge_continuity(edge)` | `{'g0_mm','g1_deg','g2','class': 'G0'\|'G1'\|'G2'}` across a shared edge |
| | `continuity_between(face_a, face_b, pts)` | the same between two faces of DIFFERENT bodies at given points |
| | `point_on_face(face, near=None)` / `point_on_body(body, near)` | a point that really lies on it (for picks) |
| | `feature_faces(doc, feature)` | faces a feature made |

## 3. Recipes

### 3.1 Wall from an imported edge down to a footprint (sweep with a guide)

```python
top = sheet_bodies(doc)[0]
side = max(open_edges(top), key=lambda e: e["length"])          # the boundary to hang the wall on
pts = edge_points(side["obj"], 40)
foot = sketch_spline(doc, "Top Plane", [(x, 0.0, z + y * math.tan(math.radians(3))) for x, y, z in pts])
x0, y0, z0 = pts[-1]                                             # profile in a plane through one end
pl = offset_plane(doc, "Right Plane", x0).Name
sk = Sketch(doc, pl); a = sk.to_sketch(x0, y0, z0); b = sk.to_sketch(x0, 0.0, z0 + y0 * math.tan(math.radians(3)))
sk.line(a[0], a[1], b[0], b[1]); prof = sk.close()
side = max(open_edges(body(doc, top.Name)), key=lambda e: e["length"])   # re-query: sketches were made
wall = sweep_surface(doc, prof, foot, guides=[side["obj"]], twist="keep_normal")
```
The profile must touch both path and guide (its end points are pierce points). A drafted wall
is a ruled surface: check the area against the plain integral of |edge point - foot point| along
the edge. Swapping path and guide, or `follow_path`, changes the area in the 5th digit only; a
`fill_surface` on the same boundaries is NOT the same surface (it bulges slightly: 0.04 % in area in one case).

### 3.2 Fillet between two surface bodies

```python
r = face_fillet(doc, body(doc, a).GetFaces(), body(doc, b).GetFaces(), 3.0, curvature_continuous=True)
r["area_mm2"], r["reverse"]          # the fillet face(s); which normals had to be flipped
```
The helper tries the four normal-direction combinations and keeps the first that builds; with
`trim=True` the two bodies come back trimmed and knit into one. When more than one combination
could build (a T or X crossing) pass `reverse1` / `reverse2` yourself and check where the fillet
lies (`r["faces"][0]["point"]`). A curvature-continuous fillet has a different (larger) area than
the circular one of the same radius: 416.5 vs 392.7 for R5 x 50 at 90 deg.

### 3.3 Trim

```python
sk = Sketch(doc, "Front Plane"); sk.line(10, 0, 10 + 60 * math.tan(math.radians(5)), 60); cut = sk.close()
trim_surface(doc, cut, [point_on_body(body(doc, name), (100, 5, 0))], keep=True)
```
Picks are points ON the pieces (use `point_on_body` to snap a rough point). The helper verifies
that each picked piece stayed (or went) and that area went down. Tools may be sketches (projected
along the sketch normal, extended to cross the body), planes or other surface bodies. Standard
trim leaves the tool alone; `mutual=True` trims both and knits (emulated, section 4).

### 3.4 Closing a surface into a solid

```python
b = knit(doc)["sheets"][0]
for loop in ...:                                   # each open loop
    planar_surface(doc, [e for e in open_edges(body(doc, b)) if ...])
r = knit(doc, try_solid=True)                      # r["solids"] == 1, r["open_edges"] == 0
```
- An open boundary is not always a closed loop of edges you expect: two planar openings that
  share a corner form ONE loop. Split it with a sketch line (2D sketch on the plane of one
  opening), cap one opening with `fill_surface(edges + [line sketch])` or `planar_surface`, then
  the other with the new cap's edge.
- `fill_surface` on a planar loop gives a plane; on a non-planar loop it gives a patch with no
  closed form - prefer `planar_surface` where the loop is planar (it refuses otherwise, a check
  in itself).
- If `knit(try_solid=True)` leaves a closed surface body (it did on an imported NURBS body with
  tolerant edges), `solid_from_surface(doc)` makes the solid; both give the same volume.
- A mirror is cheaper than building twice: `mirror_bodies(doc, "Front Plane")` knits the two
  halves when they touch on the plane. It checks what the mirrored bodies themselves add.
- Hole edges: `untrim_surface(..., connect_endpoints=False)` extends along the surface; True bridges with a
  straight edge. Thickened cut on part of a face: split the face, take an `offset_surface(..., 0)` copy
  of the band, `thicken_cut` that copy. Closed shells: `knit(try_solid=True)`.
- **Second check advised:** confirm the area of a tapered (drafted) extruded surface by another
  route, for example a ruled surface with the same taper; the two can differ slightly.

### 3.5 Tangent / curvature-continuous bridge between two surfaces

```python
s = loft_surface(doc, [edge_a, edge_b], start="curvature", end="curvature")   # or 'tangent'
continuity_between(face_a, new_face, pts_on_edge_a)        # g1_deg 0.0
```
Measured: `None` leaves the kink, `'tangent'` gives G1, `'curvature'` gives G2 (zero cross
curvature at a planar neighbour). `fill_surface` with `(edge, 'tangent')` / `(edge, 'curvature')`
does the same for an n-sided hole.

**Boundary Surface with end conditions** (what a task that names the feature and its settings wants):

```python
s = boundary_surface(doc, [edge_a, edge_b], tangency1="tangent")                 # both curves
s = boundary_surface(doc, [edge_a, edge_b], tangency1=["curvature", None])       # one entry per curve
s = boundary_surface(doc, [sketch1, sketch2], tangency1="normal")                # normal to profile
s = boundary_surface(doc, [edge_a, edge_b], tangency1=[("tangent", 2.0), ("tangent", 0.5)])   # tangent lengths
```

The API has no working route (section 4), so the helper builds the surface with contact and then sets the
types on the feature's **property page** with window messages to its controls - no mouse, no keyboard.
It is SOLIDWORKS' own feature with its own settings, not an approximation: every setting is read back from the
page and the angle at the seams is measured. Checked: tangent = 0.0000 deg, curvature next to a cylinder R 20 =
0.05000 1/mm (tangent alone 0.036) and 0 at a plane, tangent both ends = the tangent loft to 1e-6.
- 'tangent' / 'curvature' need the EDGE of the neighbouring surface, not a sketch lying on it.
- With curves in both directions there is no tangent length, only a "tangent influence" in % (not supported);
  direction vectors, the alignment choice and *Flip* are not supported either: raise, or left at the default.
- The other direction's curves must reach the edge along the tangent asked for; otherwise SOLIDWORKS shows
  a message box, which the helper closes, cancels the page, deletes the surface and raises.
- **Curvature is not the same surface as a curvature loft** (1303.10 against 1289.86 mm2 on the same two
  edges, both G2). Build the feature the task names. For tangent the two agree when built from the same edges.
- Needs SOLIDWORKS 2025 with English texts, visible, and about 2-3 s per curve. Opening the page uses
  memory: check `sw_process()` after a dozen of them.

**Bulge.** Loft `start='tangent'` and fill surfaces bulge on long, pointed outlines (a nose or a tail): the
tangent length grows with the chord. Without end conditions, a boundary surface or two half lofts that share the
section curve stay flat. `GetDefinition()` of a surface loft returns None: its tangent length cannot
be edited afterwards - use `boundary_surface` with a length.

### 3.6 Is it smooth? (zebra stripes without a screen)

`edge_continuity(edge)` samples the two faces along a shared edge: `g1_deg` is the angle between
the normals (zebra stripes break when it is not 0), `g2` the jump in cross-edge normal curvature
(stripes meet but kink when it is not 0). Circular fillet on a plane: `G1`, `g2 = 1/R`.
Curvature-continuous fillet: `G2`. For faces of two bodies that only touch use
`continuity_between`. Whole-model sweep: `[edge_continuity(e["obj"])["class"] for e in edges(doc, "surface") if shared]`.

### 3.7 Imported surfaces

`import_surfaces(path)` then `check_bodies(doc)` (faults, open edges) and `gap_report(doc)` (which
open edges run alongside each other and how far apart). Gaps below about 0.1 mm close with
`knit(doc, tol=gap)`; larger ones need `fill_surface` / `extend_surface` + `trim_surface`.
`import_diagnosis(doc)` runs SOLIDWORKS' own heal on imported features that have nothing built
on them yet; it re-creates and renames the bodies, and with gap closing on it turned an open
IGES half cylinder into a zero-volume solid (the helper raises: re-import, `close_gaps=False`). STEP / IGES round trips move areas in the 5th digit (1.9e-5 on a cylinder);
Parasolid is exact.

## 4. What the API does and does not do (measured on SOLIDWORKS 2025)

| Feature | Route | Notes |
|---|---|---|
| Extruded surface | `FeatureExtruRefSurface3` | cap ends: one direction caps the far end only; two directions + caps returns a SOLID |
| Revolved surface | `FeatureRevolve2` (surface flag) | |
| Swept surface | `InsertSweepSurface3` | marks profile 1, guides 2, path 4; twist 0 follow path, 1 keep normal |
| Lofted surface | `InsertLoftRefSurface2` | marks profiles 1, guides 2, centreline 4, vectors 8 / 32; end types 0 none, 1 normal, 2 vector, 3 tangency to face, 4 curvature to face. Open profiles are matched by the end NEAREST THE PICK POINT of each selection: a sketch selected by name at (0, 0, 0) lofts only when that happens to pick matching ends (two off-centre arcs made no feature). The helper picks each named sketch just inside the start of its first segment, so draw the profiles in the same sense. Tangent length is not an argument (stays 1) |
| Boundary surface | `InsertNetBlend2` type 2 | returns None even on success; marks 8192 i + 1 (dir 1), 8192 i + 2 (dir 2). **End conditions are ignored** (types 1, 3, 4, 6, other marks, faces instead of edges, `InsertNetBlend`, every influence type: always the 'none' surface). `ModifyDefinition` returns False and leaves the feature in error even when nothing was changed, with 2 or 3 curves; `GetGuideTangencyType` / `GetTangentLength` read 0 whatever is set. **Works: the property page** (`boundary_end_conditions`): `RunCommand(623)`, curve list 2556 / 2652 (posted click), type 8938 / 8939 (`CB_SETCURSEL` + `CBN_SELCHANGE`), length 14719 / 4988 (`WM_CHAR` + `WM_KILLFOCUS`), OK = `RunCommand(-2)` |
| Filled surface | `InsertFillSurface2` | marks contact 257 (sketch 1), tangent 513, curvature 1025, constraint curves 4; options 1 optimize, 2 try solid, 4 merge, 8 reverse |
| Planar surface | `InsertPlanarRefSurface` | |
| Offset surface | `InsertOffsetSurface` | distance 0 = copy |
| Extend | `InsertExtendSurface` | |
| Trim, standard | `PreTrimSurface` / `PostTrimSurface` | tool selected before Pre (mark 0); pieces by `SelectByID2("", "SURFACEBODY", x, y, z, True, 0, None, 0)` after Pre - the call returns False and the selection count stays 0, yet it registers. It is a SCREEN pick (the surface in front at that pixel wins), so the helper changes the view until the verified result comes out |
| Trim, mutual | **emulated** | `PreTrimSurface(True, ...)` never returned a feature. Emulation: Offset-0 copy of body 1, trim body 1 by body 2, trim body 2 by the copy, delete the copy, knit: three more features in the tree than the dialog would make, same geometry |
| Untrim | `InsertUntrimSurface` | |
| Knit | `InsertSewRefSurface` | drops "try to form solid" and "merge entities" unless the gap filter argument is on; the helper sets them through `ISurfaceKnitFeatureData` and reads them back |
| Thicken / thickened cut | `FeatureBossThicken` / `FeatureCutThicken` | fill-volume flag = solid from a closed surface |
| Delete face | `InsertDeleteFace` + mode | 'fill' re-patches with one face (on a fillet it rebuilds a round, not a chamfer) |
| Replace face | `InsertReplaceFace` | marks 1 target, 2 replacement |
| Face fillet | `FeatureFillet3`, type Face | marks 2 and 4; options 2 uniform, 1 propagate, 256 curvature continuous, 2048 / 4096 reverse normal of set 1 / 2, 1024 no trim. The newer `CreateDefinition` route makes no feature on surface bodies |
| Surface (edge) fillet | `FeatureFillet3` on edges of a knit body | |
| Split line / projected curve / curve through points / composite | `InsertSplitLineProject`, `InsertProjectedSketch2`, `InsertCurveFile*`, `InsertCompositeCurve` | |
| Mirror bodies | `InsertMirrorFeature2` | bodies mark 256, plane mark 2 |
| Move / copy body | `InsertMoveCopyBody2` | angle arguments come in the order Z, Y, X (the help says X, Y, Z); the helper takes (rx, ry, rz) |
| Import diagnostics | `IPartDoc.ImportDiagnosis` | heal-all only; the per-face / per-gap repair dialog has no API. `check_bodies` + `gap_report` say what is wrong |
| Zebra / curvature display | no API for the picture's verdict | computed instead: `edge_continuity`, `continuity_between` |

Dead ends worth knowing:
- A helper that seems to hang on a surface feature: look at `sw_dialogs()`. A message box with one OK button blocks
  the call until it is closed.
- Loft / boundary profile picks exactly ON a profile end point, or equidistant from both ends, make no
  feature (no error either); a pick a few percent along the curve works. The helpers do this.
- `SelectByRay` for trim pieces selects visibly but `PostTrimSurface` then returns None.
- Edge parameter ranges (`GetCurveParams2/3`) come sign-flipped when the edge runs against its
  curve; sampling UMin..UMax as given walks another stretch of the curve. `edge_points` checks
  the range against the end points.
- An export (`save_as` to .x_t / .step / .igs) writes only the selected bodies when something is
  selected: `clear(doc)` first.
- Mass properties on a NURBS solid wobble by about 7e-5 relative between default and maximum
  accuracy, and a face's area shifts in the 5th-6th digit once it is knit into a solid (tolerant
  edges). Read face areas BEFORE closing the body; quote mass to the digits that survive both.

## 5. Reading the given data

### 5.1 Sketch picture
```python
f = feature(doc, "123")                        # sketches of imported / template parts may have odd names
sub = cast(f.GetFirstSubFeature(), "IFeature")                 # type name 'SketchBitmap'
sp = cast(sub.GetSpecificFeature2(), "ISketchPicture")
n, w, h = sp.GetPixelmapSize(0, 0)                             # byte count, width, height (pixels)
px = sp.GetPixelmap()                                          # n bytes, n // (w * h) per pixel (RGB / RGBA), row by row
p = cast(sp.GetPointOnSketchFromPixel(row, col), "IMathPoint").ArrayData    # sketch coordinates, metres
```
There is no helper for this; the calls above worked on the one part they were tried on. Threshold
the pixels in Python to find the outline, convert a few dozen outline pixels to sketch
coordinates and compare them with the curve you intend to draw.
A sketch picture gives a footprint to about one pixel (0.1 mm on the part it was tried on): enough to DECIDE
between readings (which way a draft leans, which edge the outline follows), not to dimension
from. Derive the curve from the model geometry and the stated angle, and use the picture to
confirm it (all points within a pixel).

### 5.2 Which way does an angle lean?
Compute both and compare with the picture / figure before building on it; report both values.
The areas of a wall leaning outward, inward or standing vertical can differ by well under 1 %, so a
later check will not always catch the wrong one.

## 6. Checks before reporting

1. `feature_errors(doc)` is empty and `rebuild(doc)` clean.
2. Body count is what the step should leave (`len(sheet_bodies(doc))`, `len(bodies(doc))`).
3. `open_edges(body)` matches the intent: the count of boundary edges for an open surface, `[]`
   before making a solid.
4. Area by two routes: the face asked for (`surface_area(face)`) and body total minus the others;
   and a closed form or plain-Python integral where one exists (ruled wall, cylinder, plane).
5. A length after a trim: `body_box(body)` gives it directly.
6. Fillets and bridges: `edge_continuity` class is what was asked (G1 circular, G2 curvature
   continuous).
7. Against a known reference value, a miss beyond the stated tolerance means something upstream is
   wrong: find it, do not explain it away.
8. Multi-stage jobs: save a copy of the part after each stage (`save_as(doc, path, copy=True)`)
   so a later failure does not cost the earlier state.
