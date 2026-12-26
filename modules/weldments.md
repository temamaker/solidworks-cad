# Weldments module

Read this when the task involves weldment features: 3D-sketch frames, weldment profiles and the
profile library, structural members (groups, corner treatments, gaps, pierce point, profile
rotation/alignment/mirror), Trim/Extend, end caps, gussets, cut lists, per-member mass. The general method in `SKILL.md` (read the drawing, script the build, verify) still
applies; this file adds what is specific.

```python
sys.path.insert(0, r"<skill folder>")
from swx import *
from swx_wd import *          # helpers below; every one is exercised in tests/test_wd.py
```

Every helper is checked against a closed form in `tests/test_wd.py` (62 checks).

## 1. Workflow

1. **Read the frame.** A weldment drawing is a wireframe (the 3D sketch) plus a profile. List:
   every path line/arc with its end points in model coordinates; where the origin is and which
   way the axes point (it decides the centre of mass); angles - an angle printed on an
   orthographic view of a 3D wireframe is the PROJECTED angle in that view, not the true 3D
   angle (compute both when in doubt: the two readings can differ by only 0.1 % in mass);
   radii implied by tangency; the profile section and its pierce points; per joint the corner
   type (mitre / butt1 / butt2 / trimmed), the gap, and which member runs through.
2. **Compute the result in closed form first** (plain Python). Almost every weldment number is
   `section area x length`:
   - mitred or butt-jointed chain, same section: total volume = area x total path length
     (a mitre splits the corner evenly; in a butt joint one member gains half a width and the
     other loses it);
   - arc member, symmetric section: area x arc length at the path;
   - member cut by a plane at any angle: area x length along the axis between the cuts.
   A model that misses the closed form by more than 1e-5 is wrong somewhere.
3. **Build**: `Sketch3D` -> profile (`rect_tube_profile` / `custom_profile` / `std_profile`) ->
   `structural_member` (one feature per set of members that should trim each other) ->
   `trim_extend` / `corner_miter` -> `end_cap`, `gusset` -> `set_material`.
4. **Measure**: `mass_props(doc)` for the part, `body_masses(doc)` or
   `body_info(body_on_segment(doc, p1, p2), density)` for one member, `cut_list(doc)` for
   lengths, angles and quantities.
5. **Verify** (section 6).

Wrap builds and queries in `with fast_api():` (see `SKILL.md`): a frame of 12 members queries
hundreds of faces. Weldment work leaks memory quickly (about 0.1 GB per document built and
closed, up to 1 GB for a part with plane cuts; one test session reached 13 GB and stopped on the
"critically low on memory" dialog): save after every stage, and call `restart_sw(max_gb=4)`
between jobs.

## 2. Helpers (`swx_wd.py`) - mm, degrees, grams

| Helper | Purpose |
|---|---|
| `Sketch3D(doc)` / `Sketch3D(doc, "3DSketch1")` | New / re-opened 3D sketch in MODEL coordinates. `line(p1, p2)`, `polyline(pts, closed, merge)`, `arc3(p1, p2, mid)`, `arc(centre, p1, p2, short=True)`, `tangent_arc(p_start, direction, p_end)`, `path(pts, radius, closed)` (polyline with rounded corners = bent tube), `point(p)`, `relate(items, rel)`, `dim(items, name)`, `status()`, `close()` -> name. `Sketch3D.name_of(seg)`, `Sketch3D.end(seg, 0/1/2)`. |
| `sketch3d_segments(doc, name)` / `sketch_length(doc, name)` | Read a 3D sketch (also a provided one): names, end points, lengths, arc centre/radius; total length as Tools > Measure shows it. |
| `rect_tube_profile(lib, std, type, size, width, height, wall, r_outer, r_inner, points)` -> `(path, area)` | Rectangular/square tube profile with pierce points at the side midpoints and outer corners. `pipe_profile(...)`, `angle_profile(...)`, `custom_profile(lib, std, type, size, draw, points)` for anything else; `save_profile(doc, sketch, lib, std, type, size)` saves an existing sketch. Files go to `<lib>\<Standard>\<Type>\<Size>.sldlfp`. |
| `profile_locations()`, `add_profile_location(folder)`, `remove_profile_location(folder)` | The Weldment Profiles file locations (persistent user setting). See section 3. |
| `std_profiles(standard)`, `profile_configs(path)`, `std_profile(standard, type, size)` -> `(path, config)` | Installed library profiles (ansi inch, iso, ...). |
| `group(segments, corner, angle, align, align_axis, mirror, gap, gap_other, merge_miter, merge_arcs)` | One structural-member group (dict). |
| `structural_member(doc, profile, groups, sketch, config, coped, protrusion, pierce)` | Insert a Structural Member feature (adds the Weldment feature if missing). |
| `set_pierce_point(doc, member, (x, y))`, `profile_points(doc, member)`, `member_groups(doc, member)`, `member_bodies(doc, member)` | Locate-profile point; read a member back. |
| `trim_extend(doc, to_trim, boundary, kind, gap, coped)` | Trim/Extend: end trim against faces or bodies, or corner types mitre / butt1 / butt2 between two bodies. |
| `cope(doc, body, p1, p2, radius, extend=0)` | COPED end by real geometry: cuts ONE body with the solid cylinder of `radius` about the line p1 -> p2 (the boundary pipe's path and outside radius). |
| `coped_volume(p1, p2, section, start, end, planes, n, square_ends)` -> `(volume, centroid)` | Numerical volume of one straight member (pipe / bar / rectangular tube) with coped and plane-cut ends; no SOLIDWORKS needed. |
| `profile_with_origin(src, (x, y), lib, std, type, size)` | Copy of a profile whose sketch origin is the wanted pierce point (substitute for `set_pierce_point` when the member cannot be modified). |
| `delete_bodies(doc, bodies)` | Delete Body feature: removes the off-cut a trim leaves when the member's path runs through the boundary. |
| `cut_by_plane(doc, body, point, normal)`, `cut_scoped(doc, sketch, bodies)`, `corner_miter(doc, vertex, far_points)`, `miter_planes(...)`, `ref_plane_3pts(...)` | What Trim/Extend cannot do: a cut of ONE body by any plane, a true cope, a three-member mitre. |
| `end_cap(doc, end_faces, thickness, direction, inset, offset, ratio, chamfer, fillet)` | End caps. |
| `gusset(doc, face1, face2, thickness, d1, d2, d3, angle, d4, chamfer, location, side, offset)` | Triangular / polygonal gussets. |
| `cut_list(doc)`, `cut_list_totals(doc)` | Update and read the cut list: item, quantity, bodies, LENGTH, ANGLE1/2, DESCRIPTION, MATERIAL, total length per profile. |
| `body_masses(doc)`, `body_info(body, density)`, `body_on_segment(doc, p1, p2)`, `body_at(doc, pt)`, `face_at(doc, pt, normal)` | Per-body volume/mass/box and finding a member or face by POSITION (names do not survive). |

Material for all bodies: `set_material(doc, "1060 Alloy")` (in `swx`).

## 3. Profiles and the library

- A weldment profile is a part saved as `.sldlfp` with its profile sketch SELECTED at save time
  (`save_profile` does this; SOLIDWORKS writes the extension as `.SLDLFP`). The sketch origin is
  the default pierce point; every sketch point and vertex is a possible one - add sketch points
  wherever the task asks for pierce points (`points=`).
- Library layout: `<root>\<Standard>\<Type>\<Size>.sldlfp`. The API takes the FILE PATH, so a
  profile works from any folder; the file location only matters for the user interface. Never
  write into the installed library or `C:\Program Files`: keep `<root>` in the task folder.
- The file locations are ONE string, entries separated by `;`, stored per user and kept across
  sessions (`swFileLocationsWeldmentProfiles`). `add_profile_location(root)` appends the folder
  if it is missing (returns True) and does nothing when it is there (False);
  `remove_profile_location(root)` takes exactly that entry out again. Other entries and their
  order are never touched. Pattern for a job: `added = add_profile_location(LIB)` ... at the end
  `if added: remove_profile_location(LIB)` unless the user wants the library to stay.
- SOLIDWORKS 2025 ships CONFIGURED profiles: `iso\square tube.sldlfp` holds the sizes as
  configurations (`profile_configs(path)` -> `['20 x 20 x 2', ...]`), and
  `structural_member(..., config='40 x 40 x 4')` selects one. `std_profile('iso', 'square tube',
  '40 x 40 x 4')` returns both; with the older one-file-per-size layout the config is `''`.
  Do not trust a nominal size for a closed form: measure the end-face area of a short member.

## 4. Measured conventions

**3D sketch**
- `Sketch3D` switches automatic sketch relations off while it is open. Without that, an arc that
  starts on another arc's centre point dragged the first arc 100 mm away even with `AddToDB` on.
  Read the sketch back (`sketch3d_segments`) and compare the total length with the closed form.
- `sketch3d_segments` does not return creation order (arcs come before lines). Segment NAMES are
  numbered per type in creation order (`Line1..`, `Arc1..`): keep the names the creators return.
- Arcs: `arc3` (three points) is unambiguous in space; `arc()` and `tangent_arc()` compute the
  third point for you. A 180-degree arc needs `arc3` (the plane is otherwise undefined).
- Relations that work in a 3D sketch: `sgALONGX3D/Y3D/Z3D` on lines, `sgCOINCIDENT` (point-point,
  point-origin, line-on-plane with `("Front Plane", "PLANE")`), `sgMERGEPOINTS`, `sgPARALLEL`,
  `sgPERPENDICULAR`. `sgSAMELENGTH` between two 3D lines was accepted without effect: dimension
  both lines instead. Dimensions: line length, angle
  between two lines, drive with `set_dim("NAME@3DSketch1", v)`. Three lines along X/Y/Z with
  three length dimensions and the start on the origin report `status() == 'full'`.
  For most frames exact coordinates (rebuild from scratch) are faster and just as correct.

**Structural members**
- A group is a contiguous chain (closed loops allowed, arcs allowed) or a set of parallel
  disjoint lines. All members of one feature share the profile.
- Default orientation: for a path along +Z the profile sketch's x is model X and y is model Y.
  For other directions do not guess - check `bbox`/body boxes (a horizontal frame in the XZ
  plane put the profile's y axis along model Y, i.e. the tube's "height" is vertical).
- `angle=90` turns the profile counter-clockwise about the path direction (+Z path:
  (x, y) -> (-y, x)). `mirror='horizontal'` mirrors about the profile's horizontal axis (flips
  profile y), `'vertical'` flips profile x.
- `align=<segment or edge>, align_axis='horizontal'|'vertical'`: that profile axis is laid along
  the reference direction (projected square to the member). "Align the vertical axis of the
  profile with segment #1" = `align="Line1", align_axis="vertical"`.
- Unsymmetric profile (angle, channel) on a loop: every member of a chain gets the profile the
  same way relative to its travel direction, so "leg to the inside on all members" is one setting
  for the whole group - but which one is not predictable. Build, read one body's box (which side
  of the path line the leg is on, above or below the sketch plane), then choose:
  `mirror='vertical'` swaps inside/outside, `mirror='horizontal'` swaps up/down, `angle=180` does
  both. Draw the profile with the pierce point (heel) on the sketch origin and no `pierce=` is
  needed. Mitres of such a loop are cut on the vertical bisector plane through the node; a member
  whose section lies wholly inside the loop has cut-list LENGTH = its path length, and
  ANGLE1/ANGLE2 = 90 - half the corner angle at each end.
- Pierce point `(x, y)` (profile-sketch mm): the member shifts by `(-x, -y)` in profile axes.
- Corner treatments inside a group (measured on a 40 mm tube, segments listed [first, second]):
  `butt1`: the FIRST runs through to the outside (+half width), the second stops on its face
  (-half width); `butt2`: the other way round. Either way the sum of the two lengths is
  unchanged, so a butt-jointed frame weighs area x path length. On a CLOSED loop every member
  gains at one end and loses at the other. `miter`: both cut on the bisector plane.
  Tangent line-arc joints are cut square whatever the setting.
- `gap` (within the group): mitre - the gap is measured square to the mitre plane, each member
  end loses `(gap/2)/sin(half corner angle)` (90-degree corner: `gap/sqrt(2)`); butt - only the
  butting member is shortened, by `gap`.
- Groups of one feature: a later group is cut back to the outer faces of the members of earlier
  groups it runs into (a post standing on a beam loses half the beam height); `gap_other` adds
  a gap there. This worked for a T joint; it did NOT trim members that end on a corner vertex
  where two members of an earlier group meet (they came out untrimmed) - put such
  members in their own feature and use `trim_extend`.
- Body names: `<feature>[n]`, or just `<feature>` when the feature made one body. A body touched
  by a later feature takes that feature's name (`Trim/Extend3`, `Cut-Extrude2`): find members by
  position (`body_on_segment(doc, p1, p2)`), not by name. Body objects go stale after every
  feature; fetch them again.
- `mass_props` on mitred tubes with rounded corners is accurate to about 3e-6 (the mitre cuts
  the corner radii in ellipses); straight members are exact, planar-trimmed ones came out 2e-5 light,
  a round pipe trimmed obliquely at both ends 6e-5 to 1.3e-4 light (quote the closed form
  `area x axial length between the planes` and give the model value beside it).

**Trim/Extend**
- One feature trims ONE end. A member trimmed at both ends needs two calls.
- FACE boundary = the infinite plane of that face: the clean planar end cut drawings show for
  "trimmed to the member it touches"; volume = area x axial length. Pick the face with
  `face_at(doc, point_on_face, normal=...)`; where two members' faces are coplanar and the point
  is on their joint use `first=True`.
- BODY boundary on flat-faced members: the member is cut along the faces it enters, which for an
  inclined member is NOT one plane (0.25 % heavier than the planar cut on one set of inclined
  legs). Square joints (post on beam) give the
  same result as a face.
- `kind='miter'` between two bodies cuts AND extends both to the bisector plane (works on ends
  left by corner 'none' or by a butt joint). `'butt1'`: `to_trim` stops on the boundary member;
  `'butt2'`: `to_trim` runs through and the boundary member stops.
- `gap` pulls the trimmed end back by the gap, square to the cut.
- Several bodies can go to one face in ONE call (four legs trimmed to the plane of one underside
  face: one feature, the four bodies stay one cut-list item).
- `kind='trim'` only shortens: a member that ends short of the face plane is NOT extended (the
  helper raises "made no feature"). To make a member run through over a post, use the butt type
  between the two bodies: `trim_extend(doc, post, beam, kind='butt1', gap=g)` EXTENDS the beam to
  the post's outer face and stops the post `g` short of the beam's face (measured: 80x40 beam on
  40-wide posts, path 0..1400 -> beam -20..1420, post top at beam face - g). One call per post.
- Off-cuts: when the member's path continues THROUGH the trim plane (a cross member drawn from
  outer line to outer line and trimmed to inner faces with a gap), the piece beyond the plane
  stayed as an extra body, in the mass and in the cut list. A post whose path merely starts
  inside the skid it stands on left none. Count `bodies(doc)` after every trim and remove
  off-cuts with `delete_bodies(doc, [...])` (find them by box position).

**End caps** (40 x 40 x 4 tube): the cap is a plate `thickness` thick whose edge is set back from
the tube's outer edge by `ratio x wall` (default 0.5 -> 36 x 36) or by `offset`. `'outward'`
adds the plate beyond the end (overall length + thickness); `'inward'` shortens the tube by the
thickness first, so the overall length stays. `chamfer=4` cuts four 4 mm corner chamfers. The
cap is a separate body and its own cut-list item. Select the annular end face with `face_at`.

**Gussets**: select the two faces that meet in the inside corner. Triangle: volume
`d1*d2/2*thickness`, `d1` along the first face, `d2` along the second. Polygon with `d3` and a
45-degree angle: `d1 x d2` rectangle minus the cut-off corner triangle with legs `d1 - d3`,
`d2 - d3`. `location='center', side='both'`: centred on the middle of the common edge.

**Cut list**: `cut_list(doc)` forces a rebuild and updates the list. Identical bodies share one
item (`qty`). LENGTH of a mitred member is its LONG side (path length + half a section width
per mitred end, e.g. 800 centreline, 40 tube -> 840); of a butt member its actual cut length.
ANGLE1/ANGLE2 are the end-cut angles (45 for a square mitre, 0 for a square cut); SOLIDWORKS
stores them as text with a degree sign, the helper returns floats. A custom profile has no
DESCRIPTION unless its file carries one. `cut_list_totals` sums LENGTH x quantity per profile.
Values are rounded to the document's decimals. A member trimmed by planes at both ends reports
its LONG side and the two cut angles (so LENGTH is more than the length along the axis); a member finished with `cut_by_plane` reports odd values (ANGLE1 '-').
For a mass use the body; for a cut-list length say which definition the number has.

### Round-pipe frames: coped joints, trim order, mass-property artefact

- **Read a round-pipe frame as COPED unless told otherwise.** In the figures a coped T-joint
  shows a V-shaped / curved saddle line where the branch meets the run in plan view; a flat cut
  would show a straight line across the branch. The difference is not small: with the
  flat cuts the API builds, whole pipe frames came out about 1 % light. Say which joint was assumed.
- **Workflow.** Build the run members first (mitred loops as one group). Build every landing
  member in its own feature with its path ending ON the axis of the pipe it lands on (the end
  then reaches inside it), then `cope(doc, body_on_segment(doc, a, b), run_p1, run_p2, R)` for
  each pipe it lands on. At a node where it meets two pipes, cope with both. Check each body:
  `volume / area` = axis length minus roughly R (a 90-degree cope of equal pipes removes a mean
  length of 0.83-0.9 R; exactly `coped_volume`).
- **Trim order matters** where three pipes meet: the member trimmed LATER is also cut by the one
  trimmed before it (which is not cut by the later one). Follow the order the drawing implies
  (primary loop, then verticals, then diagonals); in one frame the alternative order moved
  the mass by 0.09 %. With `cope` the order is simply which members
  you cut with which cylinders.
- **SOLIDWORKS reads obliquely cut pipes light.** Mass properties of a round pipe with a mitre or
  an oblique cope come out about 1e-4 to 2e-4 below the exact volume (measured: a 60-degree coped
  d48x4 pipe -1.1e-4; mitred 34x5 pipes -1.8e-4, i.e. 0.25 g per 90-degree mitre). Square cuts
  and 90-degree copes are exact (1e-9 / 3e-6). When a closed-form or
  `coped_volume` value is compared with a mass read in SOLIDWORKS, expect the closed form to sit that
  much higher; the closed form is the exact one.
- **Profile orientation on diagonals.** A profile on a path that is diagonal in a horizontal or
  vertical plane can come out rotated about the path (a 40x40 tube on a 45-degree brace appeared
  as a diamond: box +/-28.3 across). ALWAYS check the body boxes against the figure and fix with
  `group(..., angle=)` or `align=`.

### Reading helpers - small print

- `features(doc)` returns typed IFeature objects (`f.Name`, `f.GetTypeName2()`), not names.
- `sketch3d_segments(doc, name)` on a 2D sketch returns SKETCH coordinates with z = 0 (not
  model coordinates): map them with the sketch plane, or use `Sketch.to_model`.
- Cut-list item COUNTS can be worked out from the figure plus the cut-list folder contents
  (`cut_list(doc)`: one item per distinct profile + length + end angles) without building.
- End caps add a closed-form volume, no model needed: the cap plate (outline set back by
  `ratio x wall` or `offset`, x thickness, less chamfers); INWARD caps also shorten the tube by
  the cap thickness (net change = plate - section area x thickness), outward caps do not
  (section 4, End caps).

## 5. API dead ends and workarounds

| What | Finding | Workaround |
|---|---|---|
| Per-corner treatment override, trim order, three-member mitre in a Structural Member | Not exposed for group-based members: `IStructuralMemberFeatureData.GetConnectionPointsCount()` is 0, `ConnectionType` has nothing to act on; `ICornerMember.TrimOrder` belongs to Structure System, a different feature. | Choose corner types per corner by how you split the groups (corner 'none' + `trim_extend(kind=...)` per corner), and `corner_miter()` for corners with three or more members. |
| Second mitre on an end that is already mitred | `InsertWeldmentTrimFeature2` makes nothing but still returns an object. `trim_extend` checks the tree and raises. | `cut_by_plane(doc, body, vertex, n)` with the bisector normal `n = u_other - u_this`; `corner_miter(doc, vertex, far_points)` does all pairs. The member being cut must already fill the corner: mitre two members first (that extends them) and draw the path of a further member about one section diagonal past the vertex (a second 3D sketch is fine). Result: the exact solid. Lost: the corner is ordinary cut features, not a corner treatment, and the cut member's cut-list LENGTH/ANGLE values are no longer those of a mitred member (check `cut_list` before quoting them; measure the body instead). |
| Coped cut against a curved member | No API route builds it: the structural member's `ConnectedSegmentsOption` reads back "coped" but builds flat; `InsertWeldmentTrimFeature2` end condition 4 needs the extension bits 1\|2 to create anything and its cope bit 4 changes nothing; a pipe as boundary body gives a FLAT end just clear of the pipe (0.29 mm above the crown of a d48 pipe; a flat-cut d48x4 post is 1.7 % lighter than the coped one, a whole pipe frame about 1 %). | `cope(doc, member_body, p1, p2, R)`: real geometry - a mid-plane extruded cut of the boundary pipe's outside circle along its path line, feature scope = the member only. Checked: square tube on a pipe = closed form to 1e-9, round bar on an equal pipe = area x L - 8r^3/3, pipe on pipe = `coped_volume` to 3e-6. `cut_scoped(doc, circle_sketch, member)` is the same cut from a sketch you draw yourself (through-all; it returns no feature when a circle of the sketch does not pass through the scoped body - one circle per call, on a plane perpendicular to the boundary). When building is not worth it: `coped_volume(...)` per member. |
| `set_pierce_point` / `structural_member(pierce=)` fails with a COM exception at `fd.Groups = ...` | Seen once on a one-group member of an existing part; not reproduced on fresh or re-opened test parts (test `set_pierce_point on a saved and re-opened ...` passes). | `profile_with_origin(profile, (x, y), ...)`: a copy of the profile whose sketch origin is the wanted pierce point, used with no pierce argument; flip the side with `group(..., angle=180)`. Check the body box. |
| Two faces of one end in ONE `InsertWeldmentTrimFeature2` call | Only one of the two planes is applied. | `trim_extend(doc, body, [face1, face2])` now runs one feature per face (one body to trim); off-cuts stay as bodies - `delete_bodies`. |
| Multi-group structural member: supports ending on a corner of a loop group | Trimmed inconsistently (one diagonal of a frame was left untrimmed while its mirror twin was cut). | After EVERY member feature compare each body's volume / area with the length the sketch gives; put misbehaving members in their own feature and trim / cope them explicitly. |
| Three-member mitre corner WITH weld gaps | Cannot be driven: no connection points are exposed (`GetConnectionPointsCount()` is 0), gap settings act within a group only. | Compute by geometry: each mitre plane pulled back by HALF the gap along its normal (`coped_volume(..., planes=[(n, P + n_unit * gap / 2)], square_ends=False)` or `cut_by_plane` at the shifted point). This is a geometric reading of the gap, not a SOLIDWORKS corner treatment: say so. |
| Trim against a plane no face lies on / a reference plane | Trim/Extend takes faces and bodies only. | `cut_by_plane`. |
| `InsertWeldmentTrimFeature2` return value | Non-null even when nothing was created. | Compare the feature tree (the helper does). |
| Material of a single body | `IBody2.SetMaterialProperty` returns "no error" in a weldment part and changes nothing. | `set_material` for the part; for one member of another material compute `body_info(body, density)["mass_g"]` and add up yourself. |
| Members of a later group ending on an earlier group's corner vertex | Not trimmed (or trimmed oddly at arc joints). | Separate feature + `trim_extend` to faces. |
| Weld beads / fillet beads | Not covered here (`InsertFilletBeadFeature3` exists; untested). | They add no mass to the cut-list members; model as a swept solid if mass matters. |
| A whole member the weldment feature refuses (odd path, twisted profile) | - | Build the same solid with `extrude` / a sweep of the profile sketch. Mass and centre of mass are right; lost: the body is not a structural member, so no LENGTH/ANGLE in the cut list (it becomes a generic cut-list item). |

## 6. Verification checklist

1. 3D sketch: `sketch_length` equals the closed-form total; arc radii/centres read back as
   intended; segment count as drawn.
2. After every structural member: `rebuild(doc) == []`, body count = member count, each body's
   `volume / area` = the length you expect (butt: +/- half width; mitre: path length), profile
   orientation from the body boxes against the picture (which face is the wide one).
3. After every trim: the trimmed body's volume = area x axial length between the cut planes;
   its box ends where the neighbouring member's face is.
4. Whole part: mass = sum of `body_masses`; equals the closed form to 1e-5; no interference
   between members (`vol(doc)` of the bodies adds up; joints overlap nowhere - corner 'none'
   members DO overlap until trimmed).
5. Reference value, when one exists: the model should match it within a few 1e-5. A miss of 0.1-0.5 % is
   a wrong trim type or a wrong angle reading, not rounding: compute the planar-cut closed form
   and the alternative angle reading and compare.
6. `snapshot` each state (iso, and a `box=` close-up of every special corner - `box=` works in
   the orthographic views (`view='front'|'top'|'right'`); with `view='iso'` it gave a blank picture) beside the figure:
   which member runs through at each corner, open tube ends, wide face direction.
7. Coped frames: every coped body against `coped_volume` (90-degree joints to 1e-5; oblique
   ones read 1e-4 light in SOLIDWORKS), boundary members unchanged, body count unchanged
   (an extra body = an off-cut to delete).
8. Single members: take the body by position and check it against a closed form or a
   numerical integral of the section over the cut planes (they agreed to about 2e-5 on a
   mitred leg).
