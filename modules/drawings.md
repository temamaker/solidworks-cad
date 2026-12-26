# Drawings module

Read this when the task involves a drawing document (.SLDDRW): creating or reading views
(standard, projected, auxiliary, section, detail, broken-out, crop, break, alternate position,
relative-to-model), dimensions and measurements taken in a view, notes and property links, title
blocks, BOM and general tables, balloons, exporting a sheet. The general method
in `SKILL.md` still applies; this file adds what is specific.

```python
sys.path.insert(0, r"<skill folder>")
from swx import *
from swx_dw import *          # helpers below; every one is exercised in tests/test_dw.py
```

Every helper is checked against a closed form in `tests/test_dw.py` (124 checks: `part` half and
`asm` half, run separately or together).

## 1. Workflow

1. **Look first.** `export_sheet(dw, "x.png", dpi=110)` and Read the picture - before, and after
   every step that adds a view. It is a print-quality render of the sheet (not a screen grab),
   so pixel = sheet mm x dpi / 25.4, origin bottom-left on the sheet, top-left in the picture.
   Compare it with the reference figure, if there is one, side by side: view orientation, which side the section
   arrows point, whether a section is as WIDE as its parent view (see 4.3).
2. **Inventory the drawing**: `sheet_info(dw)` (size, scale, first/third angle, format),
   `views(dw)` + `view_info(v)`, `sketch_lines(dw)` (lines sketched on the sheet), `tables(dw)`,
   `notes(dw)`. Inventory the model too (`get_props`, `configs`, `components`).
3. **Every number two ways**: in the drawing (a dimension or `section_faces`) and from the
   model geometry (`true_angle`, `projected_angle`, a cut in the part, properties x counts).
   They must agree to all digits.
4. **Save a copy per stage** (`save_as(dw, path, copy=True)`) plus PNG/PDF of the sheet.
5. Restart SOLIDWORKS between heavy sections (`restart_sw(max_gb=4)`); a drawing with five
   views of an assembly costs about 1 GB.

## 2. Conventions (all measured)

- **Units**: helpers take and return sheet **mm**, degrees, mm^2. The API is metres/radians.
- **Sheet coordinates**: origin at the bottom-left corner of the paper, x right, y up.
  `view_info(v)["pos"]` is the centre of the view's bounding box; `"outline"` includes the
  view's annotations and sketch entities (a dimension or a long sketch line enlarges it).
  Exception: for a DETAIL view `pos` is not its centre (it is where the parent's origin would
  be); locate it by the centre of `"outline"` or with `to_sheet(detail, p_model)`.
- **Model -> sheet**: `to_sheet(v, p_model_mm)`; built on `IView.ModelToViewTransform`
  (`sheet = scale * (p . R) + t`, R row-vectors, includes view scale, position and rotation).
  `view_dir(v)` = (right, up, towards-reader) unit vectors in model space.
  For a component of an assembly view use `to_sheet(v, comp_to_asm(comp, p))`;
  `view_edges(v, comp)` already does it for its `s_*` fields.
- **View rotation**: `IView.Angle`, CCW positive, radians (`rotate_view`, `align_edge`).
- **View sketch space**: a sketch belonging to a view is in model-size units about the view
  origin: `sketch = (sheet - view origin) / scale` (rotated with the view). `DrawSketch(dw, v)`
  takes sheet mm (or model mm through `.model(p)`) and converts. A detail circle radius is
  therefore `paper radius / scale`: `detail_view(dw, v, c, radius, ...)` takes the radius in
  PAPER mm of the parent view, so "R40 in model units" in a 1:2 view is `radius=20`.
- **Point-to-point dimension in a scaled view** shows the MODEL value (independent of the view
  scale; Projected type = distance as projected in that view). The paper distance is
  `math.dist(to_sheet(v, p1), to_sheet(v, p2))` = model value x view scale.
- **Entities of a view** (`view_edges/view_vertices/view_faces`) carry true model coordinates in
  `p*` (the part's own space for a component). `view_vertices` corrects a SOLIDWORKS quirk:
  raw `IVertex.GetPoint()` of a view vertex is translated by the view position.
- **A cylinder seen from the side has no visible edges**: its outline is two SILHOUETTE edges -
  `view_edges(v, comp, silhouettes=True)` (type `'silhouette'`, usable for dimensions and note /
  balloon leaders). Such a component can be missing from `view_components(v)`; take it from the
  assembly instead: `component(asm_doc, "PIN-1")` works in every `view_*` helper.
- **Automatic view scaling** (user option, ON by default): inserting the first view silently
  changes the SHEET scale. `model_view/three_view/relative_view` switch it off for the call and
  restore it. `export_sheet` likewise saves/restores the TIFF export options it needs.
- **First vs third angle** only changes where an orthographic projected view shows up; the
  rule the helpers use is the viewer's: `projected_view(dw, v, at)` returns the view whose
  type follows from where `at` lies relative to the parent - check with `view_dir(new)[2]`.
  A **diagonal** placement gives the isometric-type pictorial view seen from that corner
  (placed up-right = seen from the top-right-front corner, on first- and third-angle sheets
  alike). The diagonal zone is measured from the parent's OUTLINE (which includes its
  annotations), so place it beyond the outline corner, then move it (`aligned=False`).
- **Section direction**: the reader stands on the LEFT of the cutting line's travel p1 -> p2 and
  looks right; arrows point to the right of travel. `flip=True` reverses. Same on first- and
  third-angle sheets.
- **Dimension type Projected / True** is a property of the VIEW (`IView.ProjectedDimensions`),
  default Projected for orthographic views and True for isometric / relative pictorial views.
  **Changing it deletes the reference dimensions already in that view** - set it before the
  first dimension. In an orthographic view of a flat face the two agree; in a pictorial view
  they do not (the same two edges can read more than 10 degrees apart).
- **BOM equations**: text must start with `=`; `{2}` = two decimals; a custom property goes in
  backticks, a column by its title in single quotes: ``={2}`Cost`*'QTY.'``. Cell equations are
  A1-style with the header as row 1: `={2}SUM(E2:E5)`.

## 3. Helpers (`swx_dw.py`)

| Area | Helpers |
|---|---|
| Document, sheets | `new_drawing(size, scale, first_angle, sheet_format)` (template-less empty sheet), `open_drawing`, `sheets`, `sheet_info`, `set_sheet`, `add_sheet`, `activate_sheet`, `export_sheet(dw, path.png/.pdf/.dxf, dpi, sheet_name)`, `tiff_settings(restore=None)` (read / write back the image-export options) |
| Views | `model_view(dw, model, "front"/"top"/.../"iso", at, scale, config)`, `three_view`, `projected_view`, `aux_view(dw, v, edge, at)`, `relative_view(dw, model_doc, face_a, face_b, at, a="front", b="top")` (faces as objects or dicts; raises unless planar and perpendicular), `normal_view(dw, model_doc, face, at, up=None, scale=None)` (view square onto ANY planar face), `section_view(dw, v, pts, at, label, flip, aligned_section, in_model)`, `detail_view`, `broken_out_section`, `crop_view`, `break_view`, `alternate_position(dw, v, config)`, `delete_view` |
| View state | `views`, `view`, `view_info`, `set_view(pos, scale, angle, display, config, projected_dims, lock_position)`, `rotate_view`, `align_edge(dw, v, edge_or_p1, p2, to=0)` (rotate the view until an edge is horizontal/at an angle), `lock_focus`, `show_component(dw, v, name, visible)`, `drawing_components`, `view_components` |
| Geometry in a view | `view_edges(v, comp)`, `view_faces`, `view_vertices` (model + sheet coordinates), `to_sheet`, `view_dir`, `sheet_angle`, `projected_angle(v, e1, e2)`, `true_angle(e1, e2)`, `select_in_view`, `measure_in_view(dw, v, items)`, `component_at(dw, v, sheet_pt)` |
| Sketch | `DrawSketch(dw, v=None)` (`line`, `polyline`, `rect`, `circle`, `spline`, `model`, `close`), `sketch_lines(dw, v=None)`, `move_sketch_to_view(dw, v, lines)` (keeps the line where it is on the paper) |
| Dimensions | `add_dim(dw, v, items, at, kind="auto"/"horizontal"/"vertical", projected=None)` (edges, vertices, sketch lines mixed), `view_dims(v)`, `dim_info`, `set_dim_precision`, `import_model_items` |
| Section measurement | `section_faces(v)` (area, perimeter, sheet box, `edge_on`), `hatched_area(v, box=None)` |
| Notes, properties | `add_note(dw, text, at, v=None, attach=None)`, `notes(dw, v=None)`, `get_props(doc, config="")`, `set_prop(doc, name, value, config="")` |
| Tables | `general_table(dw, rows, at)`, `tables(dw)`, `table_rows`, `table_dicts`, `table_set`, `table_text`, `table_add_row` |
| BOM | `insert_bom(dw, v, kind="top"/"parts"/"indented", config, grouping="one"/"separate"/"same_name", start, increment, keep_item_numbers, follow_assembly_order)`, `bom_options`, `bom_columns`, `bom_set_column(dw, t, i, prop=...)`, `bom_add_column(dw, t, title, prop= / equation=)`, `bom_sort(dw, t, column, ascending, method, keep_item_numbers)`, `bom_total(dw, t, column)`, `bom_rows(t)` (row -> component names), `bom_item_of(t, component)` |
| Balloons | `auto_balloon(dw, v)`, `add_balloon(dw, v, entity, at)`, `balloons(v)` (text + component) |

## 4. Recipes

### 4.1 A view "in the orientation shown" when the part lies skew
Standard views of an imported/skew part are useless (`*Front` looks pictorial). Use the UI's
*Relative to Model*: pick the planar face that must face the reader and a perpendicular face
for a second direction: `relative_view(dw, part, face_front, face_other, at, a="front",
b="bottom")`. Choose the faces from `faces(part)` (largest planar face with the right normal).
Then make the named edge horizontal with `align_edge(dw, v, edge, None, to=0)` and compare the
export with the figure (a mirrored picture = wrong side: take the opposite face normal).

### 4.2 Dimension between a model edge and a line sketched on the sheet
A sheet sketch line cannot be dimensioned against a model edge. Move it into the view first:
`move_sketch_to_view(dw, v, sketch_lines(dw))` (cut/paste equivalent, keeps the sheet position
and angle exactly - verify with `sketch_lines(dw, v)`), then
`add_dim(dw, v, [edge, line], at=point_inside_the_wanted_sector)`. The text position chooses
which of the four sectors is dimensioned (X or 180 - X), like the mouse does.
Model check: `sheet_angle(v, p1, p2)` of the edge minus the line's angle.

### 4.3 Sections and the area of a hatched region
- `section_view(dw, v, pts, at, label, in_model=True)`: 2 points = straight; more points = one
  connected cutting line. Points in model mm of the view's model, or sheet mm.
- Stepped line, `aligned_section=False`: classic offset section, pieces projected, the jog is
  seen edge-on. `aligned_section=True`: every piece is **unfolded** into the paper - for a
  stepped (orthogonal) line the jog plane is laid flat, so the view is WIDER than its parent
  by the jog length and the hatched region is one continuous face. Older drawings made
  with the legacy sketched-line section show exactly this. **When matching a given drawing, compare the
  width of its section with its parent view before choosing**: a section wider than its parent is
  the unfolded type, and its hatched area includes the jog.
- `section_faces(sv)`: one dict per cut face with TRUE area and perimeter, its sheet bounding
  box and `edge_on`. `hatched_area(sv, box)` sums the faces a reader sees inside a sheet box -
  the number Tools > Measure shows for the clicked hatch region(s).
- Model cross-check: cut the part with the same planes (extruded cut from a sketch of the
  cutting line, one side) and take the areas of the new planar faces whose normal is the
  cutting direction. For a stepped cut the jog face is one of them - decide explicitly whether
  the figure's region includes it.
- A broken-out section's faces are read the same way (walls + floor).

### 4.4 Angles in a pictorial view
`projected_angle(v, e1, e2)` (what a Projected dimension prints) and `true_angle(e1, e2)` (3D,
what a True dimension prints) - compute both, state which one is reported ("Dimension Type:
Projected"). An angular dimension may come out as the supplement depending on `at`; put `at`
inside the sector, or compare `min(x, 180 - x)`.

### 4.5 BOM
```python
t = insert_bom(dw, v, kind="top", config="Default", grouping="one", start=1, increment=1,
               keep_item_numbers=False)          # False = item numbers may change on reorder
bom_set_column(dw, t, 1, prop="PartNo")          # custom-property column
bom_set_column(dw, t, 2, prop="Description", title="DESCRIPTION")
bom_sort(dw, t, "PartNo", ascending=True)        # literal (text) sort: "100" < "20" < "3"
bom_add_column(dw, t, "Total Cost", equation="{2}`Cost`*'QTY.'")
bom_total(dw, t, "Total Cost")                   # adds a row with ={2}SUM(...) -> (row, text, value)
bom_rows(t)                                      # [{'item', 'cells', 'components': [...]}]
```
- Grouping `"one"` = all configurations of a part in one row; `"separate"` = one row per
  configuration (a component used in two configurations then shows Qty 1 + 1, not 2);
  `"same_name"` = configurations with the same name together.
- "Sort ascending by part number" on text part numbers is a LITERAL sort (default method is
  numeric). Sort persists through rebuilds.
- Which item is component X: `bom_item_of(t, "Name-1")` (also a part inside a sub-assembly, or
  a file name) - no balloon needed. To find WHICH component a figure's arrow points at, convert
  the arrow tip from the exported picture to sheet mm and call `component_at(dw, v, pt)`; try
  a few points around the tip (just off the edge returns None).
- Model cross-check for quantities and costs: count `components(asm)` by file and multiply by
  `get_props(part)["Cost"]`.

- Preparing the model: a component is left out with
  `comp.SetExcludeFromBOM2(True, 2, None)` (2 = all configurations; check `GetExcludeFromBOM2(1, None)`);
  configuration-specific properties with `set_prop(part, name, value, config="Long")` (a BOM with
  grouping `"separate"` then lists each configuration with its own PartNo / Description / Cost).
- Row counts: `len(table_dicts(t))` counts every body row INCLUDING a total row added by
  `bom_total`; `bom_rows(t)` / count before adding the total for "data rows".

### 4.6 Notes and properties
`$PRP:"x"` = this drawing; `$PRPSHEET:"x"` = model of the sheet's property view (title blocks);
`$PRPVIEW:"x"` = model of the view the note belongs to (`add_note(..., v=v)`);
`$PRPMODEL:"x"` = the component the note's leader is attached to (`attach=edge`). All four
measured. `notes(dw)` lists the title-block notes with their link source and evaluated text.

### 4.7 Alternate position and a dimension between the two positions
The assembly needs a configuration for the other position: drive the moving part with mates
(e.g. concentric on a reference axis + a parallel mate in the closed configuration, an ANGLE
mate in the open one, each suppressed in the other configuration with `suppress`). An angle
mate has four solutions (alignment x flip): try them and keep the one whose
`comp_to_asm(comp, point)` equals the closed-form position. Then
```python
alt = alternate_position(dw, fv, "Open")
lev = component(asm_doc, "LEVER-1")                      # fetch AFTER inserting the alternate view
a = [x for x in view_vertices(fv, lev) if near(x["p"], V_part, 1e-6)][0]
b = [x for x in view_vertices(alt, lev) if near(x["p"], V_part, 1e-6)][0]   # same part point
d = add_dim(dw, fv, [(fv, a), (alt, b)], at=(...))       # (view, item) pairs across views
```
Identify the vertex by its part-space `p`; in the alternate view `s` is computed from the
ACTIVE assembly configuration and is not where the phantom lines are.

### 4.8 True shape of an oblique face

`normal_view(dw, part_doc, face, at, up=None, scale=None)` shows a planar face square to the
reader: it orients the model view from the face normal, saves it as a named view
(`NormalTo1`, ...) and inserts a model view of it; `view_dir(v)[2]` is checked against the
normal. Lengths, angles (`projected_angle`) and areas read in it are true values of that face
(test: the corner-cut face of a cube, oblique to all three axes, shows as an equilateral
triangle with 60-degree corners). Use it for "a view normal to face X" /
"true view". `relative_view` does the same only when a second planar face perpendicular to the
first exists (it raises when the two faces
are not perpendicular). An auxiliary view about an edge of ANOTHER auxiliary view did not give
the face-normal view in testing; for an
angle or length on an oblique face the analytic route (face normal + edge vectors from
`faces` / `edges` of the model) is always available as a cross-check.

### 4.9 Reading a provided drawing against a picture

- **The provided drawing file outranks a variant picture.** When a picture supplied with the task
  differs from the file (a component missing, another sheet), work from the file and find
  out WHY the picture differs: components hidden in the view (`IView.GetHiddenComponents`,
  `drawing_components(v)` -> `visible`), other sheets and views, and assembly-level hide /
  suppress in the referenced configuration. A component with no visible edges in a view may
  simply be OCCLUDED by others - that is not "hidden".
- **Which edge a locating dimension attaches to**, when the picture is too small to see: predict
  the sheet position of each candidate edge (`view_edges(...)["s1"]`, scaled to image pixels
  with two known points) and measure the dimension's extension line in the image to
  sub-pixel accuracy (intensity-weighted centre of the dark line across its width, averaged
  along its length). The candidate within a fraction of a pixel wins; a 1-pixel miss rules a
  candidate out.
- **Section through a convex part**: cross-check `section_faces` by intersecting the body's
  edges with the cutting plane in plain Python (the polygon through the intersection points has
  the section's area and perimeter).
- **Aligned (unfolded) sections**: SOLIDWORKS returns a MERGED cut face (what one Measure click
  on the hatched region gives) in addition to the pieces of each leg. `section_faces` lists all
  of them: do not add the merged face to its pieces. Check: merged perimeter = sum of the
  pieces' perimeters - 2 x the fold chord (the line the two legs share), merged area = sum of
  the piece areas. `s_box` / `edge_on` are computed from the model-to-view transform of the
  UNFOLDED view and are wrong for the swung leg, and face boxes are loose: identify faces of an
  aligned section by area / perimeter, not by `s_box`. (Labelling merged vs piece faces in the
  helper is not done.)
- **BOM "literal" sort** = `IBomTableAnnotation.Sort` (`bom_sort(..., method="literal")`), the
  call the UI makes: case-sensitive, UPPERCASE before lowercase. Do not re-sort in Python with
  a case-insensitive key.
- **BOM type** (top-level / parts only / indented) is fixed when the table is inserted; there is
  no reliable in-place switch through the API: `insert_bom(dw, v, kind=...)` a new table of the
  needed type (delete the old one or move it off the sheet) and re-apply columns / sort.

### 4.10 Angle between two positions of a part (cross-view dimension refused)

`add_dim` between an edge in one view and the same edge in ANOTHER view is refused by
SOLIDWORKS (only a view and its own alternate-position overlay work, section 4.7). Route that
always works: open the assembly, read `comp_transform(component(asm, name))` in each
configuration (`show_config`; fetch the component again after the switch), rotate the edge's
direction vector by both rotations and take the angle between the two (projected into the
view plane with `view_dir(v)` when the drawn angle is wanted).

## 5. Dead ends and workarounds

| What does not work | Workaround |
|---|---|
| Saving a sheet as .png gives a 1-bit screen grab (~900 px) | `export_sheet`: TIFF print capture at chosen dpi, converted with Pillow (options restored) |
| `IView.GetVisibleComponents` returns components without transforms | `view_components` (via `GetVisibleDrawingComponents`) |
| Picking a face by sheet point (`SelectByID2("", "FACE", x, y)`) selects something but the owner component cannot be read back (`GetSelectedObjectsComponent4` None, `IEntity.GetComponent` fails) | `component_at`: ray through the paper against each visible component's bodies |
| Section/cut faces from `GetFaceHatches` are temporary: cannot be selected, passed to `IMeasure`, and die at the next selection change | read area/perimeter in `section_faces` (does it immediately) |
| Toggling Projected/True on a view deletes its dimensions | choose the type first; `add_dim(projected=...)` only toggles when different |
| Auto-balloon's default item order ("order sequentially") renumbers AND re-sorts the BOM | `auto_balloon` sets `ItemOrder = 1` (do not change item numbers); `renumber=True` opts in |
| Equation column without leading `=` shows the text literally; a property in single quotes gives 0 | `bom_add_column` adds the `=`; properties in backticks |
| `SetCellEquation` on a body cell of an equation column breaks that cell; header row index -1 is invalid | totals only in an added row (`bom_total`) |
| A text cell cannot be written into a BOM quantity column of the total row | leave the label out or put it in a text column |
| BOM template lookup through the executable path fails | `bom_template()` searches `<install>\lang\<language>` and the BOM-template file locations |
| `IMeasure` in a drawing rounds to the document's displayed decimals (5085.84 for 5085.8407) | use `view_faces/section_faces` values (full precision) for results, `measure_in_view` as a check |
| `view_edges()['s_length']` ignores a view break (computed from the unbroken transform) | dimensions across a break show the true length; use model values |
| Diagonal projected view lands orthographic when placed inside the parent's outline zone | place beyond the outline corner, then move |
| `IView.Orientation` name is empty for projected / relative views | identify a view by `view_dir(v)` |
| `delete_view` of a detail view leaves its detail circle in the parent | `dw.Extension.SelectByID2("Detail Circle1@Drawing View2", "DETAILCIRCLE", 0, 0, 0, False, 0, None, 0)` then `DeleteSelection2(0)` (names from `IView.GetDetailCircles`) |
| TIFF export options after `export_sheet` | The paper-size selector and the custom width / height are coupled: the width / height getters report the SELECTED standard size unless the selector is 12 (user defined), and writes are refused unless it is 12. A plain read-and-write-back loses the custom size. | `tiff_settings()` reads the custom size with the selector switched to 12 and restores selector LAST; `export_sheet` uses it (test: every option identical before and after, from both selector states). |
| `view_edges(v, silhouettes=True)` | `ISilhouetteEdge.GetStartPoint` throws on some silhouette edges; a large assembly view takes minutes. | Failing edges are skipped; use `with fast_api():`, `comp=`, and silhouettes only when needed. |
| `component_at` on a big assembly (several hundred components: no result in minutes) | A ray test per component is too slow. | Components are pre-filtered by their box projected to the sheet; only the few whose box contains the point are ray-tested. |
| `broken_out_section` depth | Measured from a loose front-most point of the model (a few tenths of a mm off in one case); circular profile not offered. | NOT fixed: after creating it read the cut face's plane back (`section_faces(v)[i]["point"]`) and correct the depth by the difference; draw a circle as a closed spline / many-sided polygon. |
| `export_sheet(dpi < 100)` still renders at 100 dpi | compute pixels from the picture size, not from the dpi you asked for |
| After `export_sheet` the TIFF paper width/height options read as the standard paper size (0.2159 x 0.2794) instead of the stored custom value | harmless: with a standard paper size selected SOLIDWORKS reports that size; `export_sheet` writes the old values back while the size is still user-defined (the set is refused afterwards); whether the registry keeps them was not checked |
| A relative view comes in with Dimension Type True (`projected_dims` False) | `set_view(dw, v, projected_dims=True)` before the first dimension when a Projected value is wanted |

Not covered (not needed so far, untested): hole tables, revision tables, weld tables, layers,
exploded-view state of a drawing view (set the view's configuration to one that is exploded),
editing sheet formats, GD&T symbols.

## 6. Drawing value or model value?

| Asked to "measure in the drawing" | Same number from the model | They differ when |
|---|---|---|
| length of an edge | `edges(part)` length | Projected type in a view where the edge is foreshortened (`s_length / scale`) |
| angle between two edges | `true_angle` | Projected type in a non-normal view -> `projected_angle` |
| angle to a sheet/view sketch line | `sheet_angle` of the edge minus the line angle | never (pure 2D) - but depends on the view rotation |
| area / perimeter of a section region | cut the part, planar faces of the cut | unfolded (aligned-type) sections include the jog face; projected ones show it edge-on |
| BOM quantity | count of components by file (and configuration) | grouping option; parts-only vs top-level; excluded-from-BOM components |
| BOM cost totals | sum of property x count | rounding per row (`{2}`) before summing |

## 7. Verification checklist

- Export and LOOK after each view; compare silhouette, arrows, hatch regions with the figure.
- `view_info(v)["scale"]` and `sheet_info(dw)["scale"]` are what the task says (auto-scale!).
- The named edge really is horizontal: `view_edges` `s_angle` = 0 (or 180).
- Dimension type of the view is the wanted one before dimensioning.
- A section is as wide as the figure's relative to its parent; faces counted = regions outlined.
- Angles: sector vs supplement.
- BOM: column sources (`bom_columns`), options (`bom_options`), order after sort AND after any
  balloon operation, totals recomputed from the model.
- Persistent settings unchanged (helpers restore auto-scaling and TIFF options).
