# Sheet metal module

Read this when the task involves sheet-metal features: base flange/tab, edge or miter flange, hem,
jog, sketched bend, closed corner, unfold/fold, flat pattern, K-factor / bend allowance / bend
deduction / gauge table, convert to sheet metal, insert bends, cut-list properties. The general method in `SKILL.md` (read the drawing, script the build, verify) still
applies; this file adds what is specific.

```python
sys.path.insert(0, r"<skill folder>")
from swx import *
from swx_sm import *          # helpers below; every one is exercised in tests/test_sm.py
```

Every helper is checked against a closed form in `tests/test_sm.py` (62 checks).

## 1. Speed first

Out-of-process API calls take about 8 ms each unless `ISldWorks.CommandInProgress` is set; a
sheet-metal build queries `edges()`/`faces()` constantly (a 90-edge part costs 15 s per `edges()`
call without it, 0.6 s with it). Wrap builds and queries:

```python
with fast_api():              # in swx.py; always switched off again on exit
    doc = build(...)
```

A script that seems hung inside `edges()` is usually just slow for this reason.

## 2. Workflow

1. **Read the drawing for sheet-metal intent.** Sheet-metal drawings dimension the OUTSIDE of the
   folded part. Note for each wall: outside size, which way the material thickness goes, flange
   length reference (to the outer face = outer virtual sharp), flange position (does the overall
   size include the flange? then Material Inside), gaps at corners ("0.50 TYP"), hem type/gap/
   length and where its length is measured, what is asked on the flat pattern and between which
   lines. Write down thickness, inside bend radius, bend-allowance setting, material/density.
2. **Choose the construction** (section 4 has what each feature can and cannot do):
   - U or L channel: one `base_flange` from an OPEN profile of the outside lines.
   - Lips on the rim of a flat blank: `miter_flange` or `edge_flange` with several edges.
   - Lips on the ends of walls that are joined by bends (frame around an open end): only
     `edge_flange([...3 edges...], gap=...)` works; a miter flange stops at the first bend.
   - Cut-outs and holes: `sm_cut` (depth = thickness). Across a bend: `unfold`, `sm_cut`, `fold`.
3. **Build with a parametric function** (rebuild-from-scratch style): parameters in, new document
   out. Check `bbox(doc)` against the outside dimensions after the base flange and after every
   flange (this catches the thickness on the wrong side and a wrong flange position at once).
4. **Parameters that change later**: geometry (A, B, C, D) -> rebuild from scratch; K-factor,
   bend allowance, bend deduction, thickness, radius -> `set_sm_params` on the existing part.
5. **Measure**: folded mass with `mass_props`; flat pattern with `flat_info` (exact) and
   `cut_list_props` (SOLIDWORKS' own numbers, 2 decimals).
6. **Verify** (section 6) before reporting.

## 3. Helpers (`swx_sm.py`) - mm, degrees

| Helper | Purpose |
|---|---|
| `base_flange(doc, sketch, thickness, radius, depth=None, flip_thickness=False, reverse=False, midplane=False, k_factor=None, bend_allowance=None, bend_deduction=None, merge=False)` | Base Flange/Tab. Closed sketch -> flat blank. Open sketch of lines -> extruded `depth`, each corner becomes a bend. `merge=True` with a closed sketch on a wall of an existing body -> Tab joined to that body. |
| `base_flange_gauge(doc, sketch, table_path, gauge, radius=None, depth=10)` / `gauge_tables()` | Base flange driven by a gauge table (thickness, radii, K from the .xlsx; needs Excel). |
| `sm_params(doc)` / `set_sm_params(doc, thickness=, radius=, k_factor=, bend_allowance=, bend_deduction=)` | Read / change the part-level parameters (raises if a value did not take). |
| `bend_allowance_of(doc, angle_deg=90, radius=None)` | Developed length of one bend under the current settings. |
| `edge_flange(doc, edges, length, angle_deg=90, position="material_inside", length_from="outer", gap=None, trim_side_bends=False, inset=(0,0), radius=None, k_factor=..., relief=None, relief_width=None, relief_depth=None, relief_ratio=None)` | Edge flange on one or several edges (one feature); any angle; per-flange radius, allowance and relief. |
| `miter_flange(doc, sketch, edges, gap=0.25, position="material_inside", trim_side_bends=False, start_offset=0, end_offset=0)` | Miter flange along a chain of edges of one flat. |
| `hem(doc, edges, kind="closed"/"open"/"teardrop"/"rolled", length, gap, angle_deg, radius, position="inside"/"outside")` | Hem over the whole edge. |
| `hem_partial(doc, edge, inset=(a,b), outer_face, kind="open", length, gap)` | Material-inside hem narrower than its edge ("Edit Hem Width"). |
| `sketched_bend(doc, face, line, fixed_point, angle_deg=90, position="centerline", flip=False)` | Bend a flat wall along a line. |
| `jog(doc, face, line, fixed_point, offset, angle_deg=90, flip=False)` | Z-step (built from two sketched bends). |
| `closed_corner(doc, extend_faces, match_faces, kind="butt"/"overlap"/"underlap", gap=0.1, overlap_ratio=1)` | Close the open corner between two flanges. |
| `sm_cut(doc, sketch, depth=None, reverse=False, normal_cut=True, both=False)` | Cut (through all when depth is None). |
| `unfold(doc, fixed_face, bends=None)` / `fold(doc, fixed_face, bends=None)` / `bend_features(doc)` | Unfold/Fold features (all bends by default). |
| `flatten(doc, on=True)` / `is_flat(doc)` | Unsuppress / suppress the Flat-Pattern feature. |
| `flat_info(doc, keep_flat=False)` | Flatten, return `size` (extents), `bbox`, `area`, `volume`, `bend_lines`, fold back. |
| `bend_lines(doc)` | Bend-line end points in the flat (model mm). |
| `cut_list_props(doc)` / `cut_list_all(doc)` | Bounding Box Length/Width/Area, Area-Blank, Bends, Cutting Length-Outer/Inner, Cut Outs, thickness, mass... |
| `form_tool(doc, sldftp_path, face, point, angle_deg=0)` / `forming_tools()` | Place one forming-tool instance at a point of a face / list the design-library tools. |
| `convert_to_sheet_metal(doc, fixed_face, bend_edges, thickness, radius, gap=1, rip_edges=(), relief="tear", relief_ratio=0.5, overlap="open_butt", overlap_ratio=0.5)` | Solid -> sheet metal with bends on the chosen edges. |
| `insert_bends(doc, fixed_face, radius, k_factor=0.5)` | Thin-walled solid -> sheet metal (Flatten-Bends / Process-Bends). |
| `edge_near(doc, pt)` / `face_near(doc, pt, normal=None)` | Pick an edge by midpoint or any point on it / a planar face by a point on it. |

Edges and faces are passed as objects **or as points** `(x, y, z)`. Prefer points: objects die at
every rebuild and each sheet-metal feature rebuilds.

## 4. Conventions that were measured (do not guess them)

**Base flange.** For an open profile the material is added on one side of the sketch lines;
which side depends on the drawing direction of the profile. Build, read `bbox`, and if a size
is one thickness too large rebuild with `flip_thickness=True` so the sketch lines are the
OUTSIDE of the part. Bends get inside radius `radius`.
For a CLOSED profile (flat blank) `flip_thickness` does nothing; `reverse=True` puts the blank on
the other side of the sketch plane (Top Plane sketch: y = -t..0 by default, 0..t with reverse).
A **Tab** (material added in the plane of an existing wall) is `base_flange(doc, sketch_on_that_
face, t, r, merge=True)`; without `merge=True` the sketch becomes a second sheet-metal body
(`mass_props` then reads 0 and the flat pattern ignores it).

**Edge flange.**
- Pick, on the thickness (end) face, the edge on the side the flange must rise to. For a lip
  rising from the inside of a wall whose outer face is z = 0: the edge at z = t.
- `length_from="outer"`: tip-to-outer-face height (what drawings show). `"inner"` gives
  length + t, `"tangent"` gives length + t + r, for a 90 degree flange.
- `position`: `material_inside` keeps the parent's overall size (the flange's outer face is
  flush with the old end; the parent is shortened by t + r); `material_outside` adds t;
  `bend_outside` adds t + r.
- Several edges in one call make one feature with a common `gap`. Between lips on walls joined
  by a bend the ends are mitred at 45 degrees and the gap is the perpendicular distance between
  the mitre faces (each lip is set back gap/2 x sqrt2 along its edge). On a flat blank the
  flange ends stay square and the gap is the diagonal distance between their inner corners.
- The API takes the flange length from one profile sketch per edge, not from its length
  argument. The sketch height is the length from the INNER virtual sharp; the helper computes it
  for the given angle (see below) and, for a single full-width edge, also sets the length
  through the feature definition.
- `inset=(a, b)` makes a partial-width flange; SOLIDWORKS adds its default relief beside it.
  `relief="rectangular"|"obround"|"tear"` with `relief_width` / `relief_depth` (or
  `relief_ratio`) gives THIS flange a custom relief; `radius=` its own bend radius (through
  `UseDefaultBendRadius=False` + `BendRadius` on the flange definition - `IOneBendFeatureData.
  BendRadius` of the EdgeBend sub-feature does not take; `SetCustomBendAllowance` on the
  one-bend data does); `k_factor` / `bend_allowance` / `bend_deduction` its own allowance.

**Edge flange at other angles (measured at 45, 90 and 135 degrees; t = 2, r = 3, K = 0.4, blank
100 long, flange 30).** `angle_deg` = theta is the angle the flange is bent THROUGH (90 = square
lip, 45 = barely raised, 135 = folded back past square). With T = tan(theta / 2):

- Length datums: outer virtual sharp -> bend tangent = (r + t) T; inner virtual sharp -> bend
  tangent = r T. So `length_from="outer"` L means a straight leg of L - (r + t) T, `"inner"`
  L - r T, `"tangent"` L (leg = flat material of the flange beyond the bend).
- Where the bend starts (the tangent line on the parent), measured from the parent's original
  end edge A, per `position`:

  | position | parent flat ends at | 90 deg | 45 deg | 135 deg |
  |---|---|---|---|---|
  | `material_inside` | A - (r + t) T - t / tan(theta) | A - 5 | A - 4.0711 | A - 10.0711 |
  | `material_outside` | A - r T (inner virtual sharp on the old edge) | A - 3 | A - 1.2426 | A - 7.2426 |
  | `bend_outside` | A (bend starts at the old edge) | A | A | A |
  | `virtual_sharp` | A - (r + t) T with the outer datum, A - r T with the inner datum | A - 5 / A - 3 | A - 2.0711 / A - 1.2426 |not measured |
  | `tangent` (tangent to bend) | 90 deg only; refused at 45 deg | A - 5 (A - 3 with the tangent datum) | no feature | not measured |

- **Flat length by hand** = (parent flat from the table) + BA + leg, BA = theta_rad (r + K t).
  Example 45 deg, material inside, outer length 30: 95.9289 + 2.9845 + 27.9289 = 126.8424
  (model: 126.8424). A chain of same-sense bends: flat = sum of flats + sum of theta (r + K t);
  sensitivity to the K-factor dX/dK = t x sum of theta (radians) - use it to scan K when a flat
  size misses a known reference value by a few tenths.
- The checked combinations are in the test `edge flange at 45 / 135 degrees`.

**Miter flange.** The profile sketch must lie on a plane normal to the first edge at one of its
ends and start on that edge (for a blank whose edge starts at the origin a default plane works;
otherwise `offset_plane`). A line of length h starting on the inner edge gives an outside height
h + t. It follows edges of ONE flat only: edges of faces separated by an existing bend are
skipped without an error (check `cut_list_props(doc)["Bends"]`).

**Hem.**
- The API's position value 0 is Material Inside and 1 is Bend Outside (the help's enum says 1/2;
  2 is refused). The helper hides this: `position="inside"` keeps the overall size, `"outside"`
  adds the hem's outer radius.
- `length` runs from the outermost point of the hem bend to the hem's free end. Open hem: inside
  radius gap/2, flat part = length - gap/2 - t. Closed hem: SOLIDWORKS leaves a 0.1 mm slit
  (inside radius 0.05, stack 2t + 0.1).
- The hem folds to the side of the selected edge (`reverse` changed nothing in testing).
- Next to neighbouring material the hem is set back 0.1 mm (tear relief).
- Partial-width hem, **Bend Outside**, nothing removed from the wall (hem bend starts at the
  wall's free edge, wall keeps its height): add a Tab of the hem's width and of height
  ro = gap/2 + t (open hem; other types not tested) above the edge with `base_flange(..., merge=True)`, then
  `hem(..., position="inside", length=lip + ro)` on the tab's top edge (the edge on the side the
  hem folds to). The Material-Inside hem consumes exactly the tab: bend starts at the old edge,
  ends are square, no relief, full width (measured; flat = wall + BA + lip).
  `hem_partial` is the Material-Inside variant (it notches the wall instead).

**Sketched bend.** The moving side swings towards the outward normal of the face you sketched on.
Flat length is conserved. `position`: `centerline` puts the middle of the bend on the line;
`material_inside` puts the bent wall's outer face on the line; `material_outside` its inner
face; `bend_outside` starts the bend at the line.

**Jog with "Fix projected length" ON** (the wall's free end stays where it was; material is
added). `jog` conserves material, so lengthen the wall first: for a 90 degree jog of offset d
(same-side faces) on a wall of height Hw, build the wall with height
Hw + 2 BA + (d - 2r - t) - (2r + t), then `jog` with the line at the centre of the first bend in
the still-flat wall: (height of the web's near face above the datum) - r + BA/2 for a wall whose
flat state is measured from that datum. Measured result: web face, offset and free end all exact.

**Unfold / fold of one bend.** Bend names come from `bend_features(doc)` (`Miterbend1..n` in the
order of the miter flange's edges, `EdgeBend1`, `SketchBend1`...). To be sure which is which,
`unfold(doc, base_point, [name])` and look at `bbox`. In the unfolded state `faces()` boxes are
loose by +-0.005 mm even on planar faces: take exact positions of the bend-tangent lines from
the vertices of the flattened bend strip's edges (`face["obj"].GetEdges()` -> `_edge_desc`),
or from the closed form (strip length = BA = 2 (r + t) - BD, ending at the base's tangent line).
Read the volume BEFORE opening the cut sketch (`mass_props` read while the sketch was open gave a wrong volume in testing).

**Sheet-metal parameters** live on the top-level `Sheet-Metal` FOLDER feature
(`doc.FeatureManager.GetSheetMetalFolder().GetFeature()`), not on the body's `Sheet-Metal1`.
`set_sm_params` handles it.

**Flat pattern.** `flatten(doc)` unsuppresses `Flat-Pattern1`; the flat lies in the plane of the
fixed face, so `flat_info(doc)["size"]` gives blank length, width and thickness along the model
axes. `cut_list_props` gives the minimal bounding rectangle whatever the orientation, rounded to
the document's decimals; `Bounding Box Area` = Length x Width, `Bounding Box Area-Blank` = the
blank's own face area (notches, cut-outs and holes removed) - a plain "bounding box
area" normally means the first.

**Formulas** (t thickness, r inside radius, K k-factor, angle A in radians, outside dimensions
O1, O2 of the two legs of a 90 degree bend):
- bend allowance BA = A (r + K t); for 90 degrees: (pi/2)(r + K t)
- flat length = O1 + O2 - 2 (r + t) + BA = O1 + O2 - BD, bend deduction BD = 2 (r + t) - BA
- a flat-pattern dimension across n parallel 90 degree bends = sum of outside dimensions - n BD
- folded volume of a wall strip of width w = w t (flats + sum of A (r + t/2)); it does not
  depend on K. The flat blank's volume (area x t) does, so never take the mass from the
  flattened state.

## 5. What the API cannot do, and the workaround

| Wanted | What happens | Workaround (in the helper) |
|---|---|---|
| Hem narrower than its edge (Edit Hem Width) | Editing the hem's profile sketch (move the endpoints, redraw the line, with or without a collinear relation) makes the Hem feature fail with "unknown error". | `hem_partial`: notch the edge by the hem's outer radius over the hem width, then a Bend-Outside hem on the notch floor. Same solid; the tree shows a cut + hem. |
| Jog | `IModelDoc2.InsertSheetMetalJog` creates nothing (all selection orders, marks, enum values tried). | `jog`: two opposite sketched bends, far one first. Same solid; tree shows two Sketched Bends. Flat length is conserved (= jog with "Fix projected length" off). |
| Double hem | `InsertSheetMetalHem2` type 4 returns no feature. | Two hems, the second on the free edge of the first. |
| Miter flange across walls joined by bends | Only the first edge gets a flange, silently. | `edge_flange` with all the edges and `gap`. |
| Edge-flange length argument | Ignored; the profile sketch decides. | Helper draws the sketch to the right height. |
| One profile sketch for a multi-edge flange | Refused: one sketch per edge is required. | Helper makes them. |
| K-factor/thickness on `Sheet-Metal1` | `ModifyDefinition` returns True, nothing changes. | Write to the folder feature (`set_sm_params`). |
| `InsertConvertToSheetMetal2` return value | False even on success. | Helper checks for the Convert-Solid feature. |
| Cut-list values | Rounded to 2 decimals. | `flat_info` for exact sizes. |
| `cut_list_props` right after Convert to Sheet Metal ("no cut-list folder") | The cut-list items do not exist until the top "Cut list" (`SolidBodyFolder`) feature is updated. | `cut_list_all` / `cut_list_props` call `IBodyFolder.UpdateCutList()` on it first. |
| Custom (non-rectangular) edge-flange profile | The helper draws a rectangle; editing the profile sketch to another shape was not made to work. | Rectangular flange + a **Tab**: sketch the extra outline on the flange's face and `base_flange(doc, sk, t, r, merge=True)`. The tab sketch must OVERLAP the flange (share area with it); a sketch that only touches the flange along an edge fails. Or cut the rectangle down with `sm_cut`. |
| Attaching an Excel gauge / bend table to an EXISTING part | Not attempted through the API (`base_flange_gauge` covers new parts; needs Excel). | "Change to gauge N": read thickness, allowed radius and bend allowance / K for that gauge from the table (open the .xls with a spreadsheet reader, or `base_flange_gauge` on a scratch part and `sm_params`), then `set_sm_params(doc, thickness=, radius=, k_factor= / bend_allowance=)`. The FOLDED mass depends only on thickness and radius; the table's bend allowance changes only the flat. |
| Forming tool by a sketch of points | `InsertFormToolFeature` with a point sketch selected returns nothing. | `form_tool(doc, sldftp_path, face, point, angle_deg)`: picks the face at the point with `SelectByRay`, then `InsertFormToolFeature(path, False, radians(angle), "", True, True, True, True, False)`. |

**Forming tools.** `forming_tools()` lists the design library's `.sldftp` files (louvers, lances,
embosses, ribs, extruded flanges). `form_tool(doc, path, face, point, angle_deg)` places one
instance. Measured: the API's `Flip` argument has no effect; the rotation
angle decides which way an unsymmetric tool (louver) faces - 90 vs 270 moved the centre of mass,
so build ONE instance, look at it and read `mass_props` before patterning. Check
whether the drawing measures the tool's position from the bend-TANGENT edge of that face or from
the outer mold line. A forming tool changes the mass very little but moves the
centre of mass: report a centre of mass only after the orientation is settled.

**Corners given as gaps between flanges.** When the drawing dimensions the corner as a GAP
between neighbouring flanges, build edge flanges on all the edges in one call with `gap=` -
not a miter flange: the two differ slightly in the corner, and so in mass.

**Notes on the sheet such as "no interference after flattening"** are a CHECK the finished part
must pass (look at the flat pattern), not an instruction to change geometry.

**Convert to sheet metal - rip type.** `convert_to_sheet_metal(..., relief=, overlap=)`:
`overlap="open_butt"` (default), `"overlap"`, `"underlap"` change the flat pattern and its
bounding box. The raw call behind it, for reverse thickness, obround relief 0.5 and overlap type 2:
`InsertConvertToSheetMetal2(t, True, False, r, gap, 3, 0.5, 2, 0.5, False)`. When the drawing does
not name the rip type, compute the variants and report which one was used. (Test box with corner rips only: overlap = open butt;
underlap builds a different body with a rebuild warning on the feature - always `rebuild(doc)`.)

Not covered by helpers (use the raw API with `swdoc.py`): lofted bends, swept
flange, gussets, corner relief/break corner, tab and slot, vents, curved edge flanges (an edge
flange on an arc edge was not tested).

## 6. Verification checklist (in addition to SKILL.md section 5)

1. `rebuild(doc) == []`, one body, `bbox(doc)` equals the drawing's outside dimensions after the
   base flange and again at the end (flanges/hems with the wrong position change it by t, t + r
   or the hem radius).
2. `cut_list_props(doc)["Bends"]` equals the number of bends you intended - a flange that
   silently skipped an edge shows here.
3. Flange and hem heights: read the planar faces' boxes (`faces(doc)`), e.g. a lip's outer face
   must span r + t ... D.
4. Flat pattern builds (`flat_info` raises otherwise) and its outline has the shape the drawing
   shows (`flatten`, `snapshot`).
5. Closed forms: every flat dimension across 90 degree bends = outside dimensions - n BD; lip and
   wall areas x t for the volume; each cut removes area x t. A K-factor change must reproduce
   the formula to 1e-6 and leave the folded mass unchanged.
6. Mass is read in the FOLDED state.
7. Ambiguities typical of sheet-metal sheets - compute both and report: hem Material Inside vs
   Bend Outside (differs by the hem radius in height), where a hem/flange length is measured
   from, which flat dimension is asked (across which bend lines), Bounding Box Area vs
   Area-Blank, whether an undimensioned feature stays centred when a size changes (often it
   does not affect mass or flat size at all - check before worrying).
