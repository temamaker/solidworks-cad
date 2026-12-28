# MBD module (DimXpert, annotation views, 3D PMI)

Read this when the task involves Model Based Definition in a PART: DimXpert features and
annotations (size / location dimensions, datums, geometric tolerances, patterns), tolerance
status, DimXpert document settings, annotation views and which note or dimension belongs to
which, model notes and note styles (`.sldnotestl`), reference dimensions with tolerances, 3D
Views, publishing to 3D PDF / STEP 242 / eDrawings. The general method in
`SKILL.md` still applies; this file adds what is specific.

```python
sys.path.insert(0, r"<skill folder>")
from swx import *
from swx_mbd import *         # helpers below; every one is exercised in tests/test_mbd.py
```

Helpers are checked on a self-built block in `tests/test_mbd.py`. No SOLIDWORKS MBD licence was
available: the 3D View, 3D PDF and STEP 242 helpers have never run to the end (section 3).

## 1. Workflow

1. **Inventory, do not look.** A figure shows where a note is DRAWN, not which annotation view
   owns it, and a dimension's witness lines do not tell which two DimXpert features it joins.
   Read: `dx_scheme(doc)`, `dx_features(doc)`, `dx_annotations(doc)`, `annotation_views(doc)`,
   `model_notes(doc)`, `ref_dims(doc)`, `dx_settings(doc)`.
2. **DimXpert is per configuration.** Every `dx_*` helper takes `config=None` (active one). A
   scheme present in one configuration is absent in another until copied.
3. **Every number two ways**: the DimXpert nominal AND the geometry (`faces(doc)` planes /
   cylinder axes, `measure`). For a location dimension: |origin feature position - tolerance
   feature position| along `direction`.
4. **Units**: the DimXpert API hands out **mm and degrees** whatever the document units are
   (measured; unlike the rest of the SOLIDWORKS API, which is metres). The number inside an
   annotation NAME, e.g. `DistanceBetween3@Plane5(1.97)`, is in DOCUMENT units (1.97 in = the
   50.0 mm nominal). Convert before comparing.
5. **Default tolerances come from the document**, not from the annotation: Document Properties >
   DimXpert > Size / Location / Geometric Tolerance (`dx_settings`). A dimension you create picks
   them up at creation time: the "± value" shown beside the nominal is that setting.

## 2. Reading

| helper | returns |
|---|---|
| `dx_scheme(doc)` | name, description, comment, feature and annotation counts (0 when empty) |
| `dx_features(doc, with_faces=True)` | per feature: `name`, `type` (Plane, Cylinder, Boss, CompoundHole, Pattern, Width, Notch, Slot, Pocket, Cone, Sphere, Fillet, Chamfer, Surface, IntersectPoint / Line / Plane / Circle ...), `faces` (swx face dicts: plane point+normal, cylinder origin+axis+radius), `annotations` applied to it, `applies_to` (pattern members), hole details (`hole_type` Simple / Counterbore / Countersink, `through`), pattern details (`pattern_type`, members), intersection-feature parents where exposed |
| `dx_feature(doc, name)` | one of the above |
| `dx_annotations(doc, views=True)` | per annotation: `name`, `short` (name before `@`), `type` (Diameter, Radius, Length, Width, Depth, DistanceBetween, AngleBetween, CompositeDistanceBetween, ConeAngle, CounterBore, CounterSinkDiameter/Angle, Chamfer, Datum, DatumTarget, Position, Flatness, Perpendicularity, Parallelism, Angularity, SurfaceProfile, LineProfile, Circularity, Cylindricity, Straightness, Symmetry, Concentricity, CircularRunout, TotalRunout, Tangency ...), `feature` (the tolerance feature), `view` (annotation view of its display entity) |
| – dimensions add | `nominal`, `plus`, `minus`, `upper`, `lower`, `tol_type`, `general` (tolerance comes from the general / block table), `display_tol` ('symmetric', 'bilateral', ...), `fit`; DistanceBetween / AngleBetween add `origin` (origin feature), `direction` (unit vector), `supplement` |
| – datums add | `letter`, `used_by` (tolerances referencing it, where exposed) |
| – geometric tolerances add | `tolerance` (mm), `modifier` (MMC / LMC / RFS / NoMCM), `zone`, `datums` `[[(letter, modifier)], ...]` primary..tertiary, `frame` (the control frame as displayed) |
| `dx_annotation(doc, "Diameter1")` | one annotation by full or short name |
| `dx_settings(doc)` | Document Properties > DimXpert: method (block / general / general block), tolerance class, block tolerance values, size / location / chain / geometric defaults (`LocationDistanceTolType`, `LocationDistanceTolUpperValue`, `SizeDiameterTolUpperValue`, `GeometricSurfaceProfileTolValue`, ...), in mm / deg, plus `units` |
| `annotation_views(doc)` | every annotation view: `name` ('*Front', 'Notes Area', 'Unassigned Items', 'Annotation View 1' ...), `flat_to_screen`, `unassigned`, `count`, `members` (annotation names) |
| `view_of(doc, annotation)` | name of the view that owns a note / dimension / DimXpert display entity |
| `model_notes(doc)` | notes in the model: `name`, `text`, `view`, `style`, `flag_notes` (flag note ids in the text), `numbered`, `pos` |
| `model_annotations(doc)` | every annotation in the model with type and owner view |
| `ref_dims(doc)` | reference (driven) dimensions: `value`, `tol` (none / symmetric / bilateral / limit / fit ...), `plus` / `minus`, `upper` / `lower` limits, `hole_fit` / `shaft_fit`, owning `view`. What it runs between is not exposed: match the value against the geometry (`faces`, `bbox`) |
| `sw_help("topic")`, `sw_help(grep="regex")` | text of a topic of the INSTALLED user help (`sldworks.chm`, decompiled to the temp folder on first use), or the topics matching a regex. Use it for every conceptual point (section 6 names the topics) |
| `views_3d(doc)`, `pdf_themes()`, `theme_info(theme)` | 3D Views (MBD licence), installed 3D PDF templates, pages / viewports / tables of one template (plain XML read, no licence needed) |

Measured facts behind the readers (do not rediscover):

- Route: `IConfiguration.DimXpertManager(True)` -> `.DimXpertPart` -> `GetFeatures()` /
  `GetAnnotations()`. Objects arrive as bare dispatch; `dxcast(obj, "IDimXpertFeature")` binds
  them to the generated `swdimxpert.tlb` wrapper (pywin32 user cache). API help for this library
  is NOT in `swdoc.py`; it is `swdimxpertapi.chm` in the install's `api` folder.
- `IAnnotationView` has no name property. Names are found by selecting candidates
  (`SelectByID2(name, "ANNVIEW", ...)`) and comparing with `ISldWorks.IsSame`; pass unusual
  custom names with `names=("My View",)`. Ownership = `IAnnotation.AnnotationView` compared the
  same way. The Notes Area is the view with `Always2D` (flat to screen); it can be called
  'Notes Area' or 'Notes Area1' ... (both are probed). A view listed as `view#<n>` has a name the
  probe does not know: pass it in `names`.
- Three counts that differ - say which one is meant: `dx_scheme()["annotations"]` =
  `len(dx_annotations())` = entries of the DimXpertManager tree (each size / location dimension,
  datum and tolerance once - THE count of "annotations in the scheme"); `model_annotations()` lists
  DISPLAY entities, where a pattern location dimension appears twice (block below: 17 against 16)
  and a combined callout once (length + width of a pocket); `annotation_views()[i]["count"]`
  counts display entities per view.
- `tol_type` reads `PlusMinusNoNominal` for a dimension carrying the document's symmetric /
  bilateral default and `BlockToleranceNoNominal` for general / block tolerance (`general` True).
  For a Symmetric default the API still returns the stale stored lower value; the helper replaces
  `minus` by `-plus` when the display dimension is symmetric.
- `IDimXpertTolerance.Get*Datums` returns nothing on this install even when the frame shows
  A|B|C; `datums` is then filled from the displayed control frame (modifier `None`).
- A flatness / form tolerance created through the API reads `tolerance` 0.0 until edited in the
  UI or with `dx_set_frame` when created with `dx_gtol`; auto-scheme tolerances read their real values.
- Tolerance STATUS per feature (under / fully / over constrained, the `(-)` / `(+)` marks in the
  DimXpertManager) is no API value, but readable: `dx_status_colors(doc, "a.png", view)` shows the
  status, takes a snapshot and gives the shares of green (fully) / yellow (under) / red (over
  constrained); look at the picture for which face it is, from two opposite views. Cross-check by
  reasoning: a feature needs its size and its location in each needed direction, once.
- `dangling` in `dx_annotations` = the geometry is gone (`IAnnotation.IsDangling()`). Dangling ones can
  be missing from `dx_annotations`: `dangling_annotations(doc)` looks among all annotations.
- `merged` (`IAnnotation.Visible` = 3) marks a duplicate that is displayed once with an instance count.

## 3. Creating

All creators select the faces, call the DimXpert API and report what appeared (the `Insert*`
methods return False even on success - success is judged by new annotations / features).

| helper | does | notes |
|---|---|---|
| `dx_auto_scheme(doc, part_type="prismatic"/"turned", tolerance="plus_minus"/"geometric", pattern="linear"/"polar", datums=[f1, f2, f3], features=None)` | Auto Dimension Scheme | give datum faces (primary, secondary, tertiary) - without them nothing is created. `features=[faces]` limits the scope (selection marks: datums 0, scope faces 51, 52, ...). The API returns False even on success: count annotations. Block with 2 holes: plus-minus -> 6 annotations; geometric -> 3 datums, flatness, 2 perpendicularities, 3 sizes, diameter, position at MMC to A|B|C. Takes about a second and is repeatable (same result on two fresh copies). More measured behaviour below the table |
| `dx_size_dim(doc, face, selector="default")` | Size Dimension | a hole gets Diameter and its hole pattern is created automatically |
| `dx_location_dim(doc, origin_face, feature_face, direction="normal"/"x"/"y"/"z")` | Location Dimension | plane-plane, plane-hole, hole-hole verified; first selection is the ORIGIN feature; between two parallel hole axes give `direction="x"` / `"y"` for the component asked ("measured along X") |
| `dx_datum(doc, face)` | Datum | next free letter; letters keep counting after Delete All |
| `dx_gtol(doc, "flatness", face)` | Geometric Tolerance | creates the frame, often empty; fill it: `dx_set_frame(annotation, "0.2", ("A", "B"))` (`IGtol.SetFrameValues2`) |
| `dx_pattern(doc, faces, kind="collection"/"manual"/"linked")` | Pattern Feature | collection of two holes verified |
| `dx_copy_scheme(doc, source_path)` | Import Scheme from another similar DOCUMENT into the active configuration (which must have no scheme). A message box would block the call for ever: the helper closes one-button boxes; if it still hangs, `sw_dialogs()` from a second process | Copy Scheme between configurations of the same part: UI only, `RunCommand(2017)` opens the PropertyManager |
| `dx_delete_all(doc)` | Delete All Tolerances | names keep counting up afterwards (`Simple Hole3`), never rely on `...1` |
| `dx_show_status(doc, on)` | Show Tolerance Status colours | `dx_status_colors(doc, png)` reads them |
| `dx_set(doc, LocationDistanceTolUpperValue=0.3, ...)` | change DimXpert document defaults (mm / deg) | keeps upper/lower in step for Symmetric types |
| `insert_annotation_view(doc, "front"/"back"/"left"/"right"/"top"/"bottom"/"iso"/...)`, `activate_annotation_view`, `move_to_annotation_view(doc, [annotations], "Notes Area")` | create / activate / assign | the Notes Area itself cannot be created by API (see 4) |
| `add_model_note(doc, text, at=(x,y,z), view=None)` | note in the active or named annotation view | |
| `load_note_style(doc, path.sldnotestl, at)` / `save_note_style(note, name, folder)` | insert a note from a Note Style file WITH its stored text / write one | |
| `add_ref_dim(doc, [obj1, obj2], at)`, `set_dim_tolerance(dim, "symmetric" / "bilateral" / "limit", plus, minus)`, `set_dim_tolerance(dim, "fit", hole_fit="H7", shaft_fit="")` | reference dimension + tolerance | the non-DimXpert way to put a toleranced PMI dimension on a model. Fit: SOLIDWORKS looks the ISO 286 deviations up; `rebuild(doc)` then read `ref_dims` `plus` / `minus` / `upper` / `lower` (d20 H7 -> +0.021 / 0, max 20.021; check against the ISO 286 table by hand) |
| `capture_3d_view`, `activate_3d_view`, `publish_3d_pdf(doc, path, theme, ...)`, `publish_step242(doc, path)` | need a SOLIDWORKS MBD licence | without it they raise `SwxError` ("MBD licence not available") - never silently skipped. NOT verified beyond that: no licence was available |
| `publish_edrawings(doc, path.eprt)` | eDrawings file (works without MBD) | |

Auto Dimension Scheme, measured on a 120 x 80 x 30 block with a stepped corner, two d10 holes,
one d16 hole and a blind rectangular pocket (datums: back, bottom, left face):

- Plus and Minus -> 16 annotations: 5 plane locations (step faces and the three faces opposite the
  datums), `Diameter` of the hole PATTERN (the two equal holes are collected into `Hole Pattern1`,
  one diameter for both) + 2 pattern locations of type `CompositeDistanceBetween`, diameter + 2
  locations of the single hole, and for the pocket `Length`, `Width`, `Depth` + 2 locations to its
  CENTRE (pocket X 85..110 -> 97.5 from the tertiary face).
- A sharp-cornered rectangular pocket is named `Slot1` (type `CompoundClosedSlot3D`).
- Which document default each gets: plane / hole / pocket locations = Location Dimension > Distance
  (`LocationDistanceTol...`); the pattern's composite locations = Chain Dimension > Pattern location
  (`ChainPatternLocTol...`), a different number; diameters = `SizeDiameterTol...`; pocket length /
  width / depth = `SizeLengthSlotTol...` / `SizeWidthSlotTol...` / `SizeDepthTol...`.
- Geometric -> 19 annotations: 3 datums, 6 feature control frames (flatness on A, perpendicularity
  B to A, perpendicularity C to A|B, position at MMC to A|B|C on the hole pattern, the single hole
  and the pocket), 5 size dimensions and 5 plus-minus `DistanceBetween` that still locate the plain
  planes. Count tolerances with `[a for a in dx_annotations(doc) if a["kind"] == "geometric"]`.

## 4. Dead ends (do not retry) and workarounds

- **Never dimension the same feature twice with the same tool** (second `InsertSizeDimension` on
  a hole that already has its diameter) and never set `TextPosition` on the option object:
  SOLIDWORKS showed the feature-selector popup and spun at 100 % CPU until killed. Check
  `dx_features(...)[i]["annotations"]` first. Run MBD scripts with a timeout.
- **Width (mid-plane) feature**: `InsertSizeDimension` with the Width selector on two opposing
  faces created nothing in any selection order. To dimension from a mid-plane, compute it from
  the two faces (mid-plane position = mean of the plane positions) and take the tolerance from
  `dx_settings` - the UI result is nominal = |mid-plane - feature| with the Location default.
- **Notes Area**: parts from the default template of this install have none and there is no API
  to insert one (UI: Annotations > Notes folder RMB > Insert Notes Area). `add_model_note(...,
  view="Notes Area")` raises with that explanation. Work on a file that has one.
- **Note style on an existing note** (`LoadStyle` + `SetStyleName`) applies formatting only, not
  the text; `InsertAnnotationFavorite` (used by `load_note_style`) brings the text. A document
  that already contains a style of the same name refuses the insert.
- `IAnnotation.SaveStyle(name, path)` takes a FOLDER prefix ending in `\`, not a file name.
- DimXpert default `...LowerValue` settings are refused while the type is Symmetric (`dx_set`
  handles it).
- MBD add-in commands (`RunCommand(3185)` load/unload, 3141 Capture 3D View, 3451 Publish 3D PDF,
  3198 Publish STEP 242, 3142 Template Editor) do nothing without the licence.
- DimXpert UI command ids, all needing a human to finish the PropertyManager: 591 Auto Dimension
  Scheme, 592 Location Dimension, 625 Size Dimension, 593 Datum, 594 Geometric Tolerance, 627
  Pattern Feature, 595 Show Tolerance Status, 596 Delete All, 2017 Copy Scheme, 3182 Basic
  Location Dimension, 3197 Basic Size Dimension, 3325 General Profile Tolerance, 3450 Datum
  Target, 3467 Angle Dimension. Prefer the API helpers; these are listed so a blocked task can
  say exactly which command the user must run.

## 5. Recipes

**Which features does a location dimension join?**
```python
a = dx_annotation(doc, "DistanceBetween3")
a["origin"], a["feature"], a["nominal"], a["direction"]      # e.g. 'Plane2', 'Plane5', 50.0 mm, (0,1,0)
[f["point"] for f in dx_feature(doc, a["feature"])["faces"]] # confirm with the face positions
```

**Which annotation view owns each note?** `[(n["text"][:20], n["view"]) for n in model_notes(doc)]`
and `annotation_views(doc)` for `flat_to_screen`. A note drawn beside the front of the model can
still belong to the Notes Area, and the reverse.

**Default tolerance after "loading" a `.sldnotestl`**: it is a Note Style with text.
`load_note_style(doc, path)` inserts the note; read `text` (a `$PRP:"..."` link that resolves to
nothing shows as blank, the literal number after it is what the note states). It does NOT change
`dx_settings(doc)`; report both readings when either could be meant.

**Location dimension from a mid-plane to a hole** (when the Width feature will not build): mid =
mean of the two end-face positions; nominal = |hole axis position - mid|; tolerance =
`dx_settings(doc)["LocationDistanceTolUpperValue"]` with `LocationDistanceTolType`; convert to the
document unit. Cross-check with an API location dimension from one end face (its nominal +
the mid-plane result = half the length).

## 6. MBD concepts to KNOW (from the installed help, `sldworks.chm` unless noted)

**Location Dimension tool** (topic "DimXpert Location Dimension", `c_dimxpert_location_dimension.htm`)
- Applies linear and angular dimensions BETWEEN TWO DimXpert features, "excluding surface,
  fillet, chamfer, and pocket features".
- Linear: between parallel plane / axis / line type features, between two points, a point and a
  plane / axis / line, and skew axes. Angular: between non-parallel plane / axis / line features.
- Feature classes - point: intersect point, sphere. Plane: plane, notch, width, intersect plane.
  Axis / line: cone, cylinder, boss, simple hole, counterbore, countersink, slot, intersect line.
- It does not size anything: a hole diameter, a width, a radius, a chamfer, a counterbore are
  SIZE dimensions ("DimXpert Size Dimension Supported Features",
  `c_dimxpert_size_supported_features.htm`: boss diameter, chamfer, cone angle, cylinder radius,
  fillet radius, counterbore / countersink / simple hole incl. depth and thread, notch length /
  width / depth, slot, width, sphere). Verified: the Location call on one hole creates nothing.
- Edge selection is supported only between two planes. Default tolerance and type come from
  Document Properties > DimXpert > Location Dimension.

**Reading the help**: `sw_help("c_dimxpert_location_dimension")` returns the topic text,
`sw_help(grep="projected viewport")` the topics that mention a phrase. Quote the topic file in the
report. Where the help is silent, say so - do not fill the gap from memory.

**Features DimXpert recognises** ("DimXpert Features", `c_dimxpert_features.htm`): boss (full 360°
external cylinder), chamfer, cone, cylinder (partial or full), fillet, counterbore hole,
countersink hole, simple hole (>180° of arc), notch, plane, pocket, slot, surface (non-prismatic
face), width (two parallel planes with opposing normals), wedge (two non-parallel opposing
planes), sphere, and derived features: intersect circle (cone ∩ plane), intersect line (plane ∩
plane), intersect plane (concentric cylinder ∩ cone), intersect point (plane ∩ axis of a
cylinder / cone). Patterns / collections / compound features: "Discrete DimXpert Feature Types"
(`c_discrete_dimxpert_feature_types.htm`); Pattern Feature tool makes linked patterns, manual
patterns and collections (`t_using_dimxpert_pattern_feature.htm`,
`HIDD_SWIFT_PATTERN_CREATE.htm`). Hole Wizard counterbores with head clearance / near-side
countersink are not recognised as counterbores.

**Linked pattern** (`c_discrete_dimxpert_feature_types.htm`): a DimXpert pattern based on and
associated with SOLIDWORKS modelling feature(s); it updates when they change and carries a link
icon in the DimXpertManager. Supported modelling features: chamfer, circular pattern, extruded cut,
fillet, Hole Wizard, linear pattern, mirror, simple hole. Four equal holes are LINKED when modelled
as one Hole Wizard or Simple Hole feature, as one cut-extrude whose sketch contains only the four
circles, or as one hole followed by a linear / circular pattern; NOT linked when the part is an
imported body or when the whole part is one sketch and one extrude. In the PropertyManager a linked
pattern lists the SOLIDWORKS features, a manual pattern / collection lists DimXpert features
("Find all on same face" for holes, bosses, notches, slots).

**Auto Dimension Scheme** (`r_auto_dimension_scheme_propertymanager.htm`,
`c_Auto_Dim_Scheme_Part_Types_Prismatic_Turned.htm`,
`c_Auto_Dim_Scheme_Tol_Types_Plus-Minus_Geom.htm`): settings are part type, tolerance type,
datum / reference features, scope. It aims to fully constrain size and location; it never deletes
or overrides existing dimensions; it creates no angle dimensions except the Inclined Plane option.
How it works (`t_how_auto_dimension_scheme_works.htm`): with Scope = All features it first runs
feature recognition - pre-existing features are left unchanged, Feature Filters are observed,
modelling features (Hole Wizard, fillet, chamfer) have priority over topology, complex features
(counterbore, slot, pocket) over simple ones (plane, simple hole). Feature recognition does NOT
recognise **compound hole or compound plane, intersect plane or intersect point, width**: define
them beforehand if needed. Then size tolerances for all features of size, then locations, then
display items placed in annotation views (active and existing views first), duplicates grouped
with instance counts.
Prismatic: diameters with a leader in the view perpendicular to the axis, POSITION tolerances for
features concentric to a datum axis. Turned: diameters as linear dimensions parallel to the axis,
RUNOUT tolerances. Plus and Minus: features of size located with linear dimensions, pockets
dimensioned, surface (profile) features NOT dimensioned. Geometric: position / runout, surface
profile for pockets and surfaces, and the datum features are toleranced to each other.

**Tolerance status** (`t_showing_the_dimxpert_tolerance_status.htm`,
`c_dimxpert_show_tolerance_status.htm`): under constrained = **yellow**, fully constrained =
**green**, over constrained = **red**; faces without a colour belong to no DimXpert feature. In
the DimXpertManager: no mark = fully, `(+)` = over, `(-)` = under constrained. Colours are set at
System Options > Colors. Plus-minus-only schemes often cannot be fully constrained when features
share a centreline (zero distance).

**Copy scheme** ("DimXpert Copy Tolerance Scheme PropertyManager", `HIDD_DVE_SWIFT_SCHEMA.htm`):
copies a scheme from one CONFIGURATION of a part to another; needs a part with multiple
configurations; copies are **not synchronised** with the source. Across documents: Import Scheme
(`t_copying_dimXpert_schemes_across_documents.htm`) - the target configuration must have NO
scheme, the source must be a similar document.

**DimXpert tolerance methods** ("Document Properties - DimXpert", `HIDD_TX_BLOCKTOL_OPTIONS.htm`):
Block Tolerance (inch habit, by number of decimals - trailing zeroes matter), General Tolerance
(ISO 2768-1 classes Fine / Medium / Coarse / Very Coarse, or Custom1 / Custom2 loaded from
`general tolerances.xlsx` with Load Custom; file location in System Options > File Locations >
DimXpert General Tolerance File), General Block Tolerance (one length and one angle value, backed
by custom properties). General profile tolerance note: Note PropertyManager > Insert DimXpert
General Profile Tolerance (`c_general_profile_tolerance.htm`).

**Annotation views** (`c_annotation_views_top.htm`, `c_annotation_view_flat_to_screen.htm`,
`t_displaying_annotation_views.htm`, `HIDD_DVE_INSERT_ANNOTATION_VIEW.htm`): hold annotations by
viewing direction, under the Annotations folder. **Notes Area** is always flat to screen and its
content stays static while the model rotates; several notes areas can exist (Notes folder RMB >
Insert Notes Area; Show on Open). Unassigned Items holds annotations with no view. RMB options:
Activate (new annotations go to the active view), Orient, Activate and Reorient, Show, Hide.
"Automatically Place into Annotation Views" on the Annotations folder. Annotations are moved with
Select Annotation View / drag in the tree. A sheet-metal part gets a Flat pattern view.

**3D Views vs annotation views** (`c_3D_views_for_model_based_definition.htm`,
`t_creating_3D_View.htm`; needs SOLIDWORKS MBD): a 3D View is a captured STATE - name,
configuration, display state, the annotation views shown, orientation and zoom, section, exploded
or model-break state - on the 3D Views tab at the bottom of the window; double-click restores it.
An annotation view only groups annotations by orientation. 3D Views are what gets published
(3D PDF, eDrawings, STEP 242) and can be inserted in a drawing.

**3D PDF Template Editor** ("3D PDF Template Editor Options", `r_theme_options.htm`;
"Multiple Viewports", `t_create_multiple_viewports.htm`; "Pages", `c_mbd_pages_divider.htm`):
- Insert: template text, text field, custom property field (also configuration specific), PDF
  form field; BOM table, hole table, generic table, bend table placeholder; background, image,
  imported notes; primary viewport, thumbnails; additional viewports.
- Viewports: **Independent** ("do not depend on the original viewport or the 3D View Palette";
  the reader controls each one by itself; its view is chosen in the publisher) or **Projected**
  ("can be assigned to back, top, bottom, right, or left of the primary viewport" - those five
  only: no front, no isometric / trimetric). A projected viewport is a projection OF the primary
  viewport ("You can project viewports from the primary viewport", `t_create_multiple_viewports.htm`),
  so it depends on it and follows its rotation - that dependence is what separates it from
  an independent viewport. Viewports can be moved and resized freely; several fit on one page.
- Pages: add, remove, rename, reorder (e.g. start with a cover page; two installed templates start
  with a `Cover Page` sheet that has no viewport); more than one sheet per PDF. Page Setup: paper size and orientation. Lock, group, order, align elements.
- Publish to 3D PDF PropertyManager: choose template, 3D Views to include, primary and thumbnail
  views, independent-viewport content, accuracy, attach STEP 242 / other files.
- Installed templates: `<install>\data\themes\<name>\theme.xml` (`pdf_themes()`, `theme_info`).

**Other outputs**: STEP 242 carries semantic PMI (`r_publish_step242.htm`); eDrawings keeps
3D Views and annotations (`t_publish_mbd_edrawings.htm`). **DimXpert in assemblies**
(`c_dimxpert_assemblies.htm`): annotations made in parts do not appear in the assembly; only
those created in the open assembly do. **Flag notes** (`c_flag_notes_2.htm`,
`t_annotations_creating_flag_notes.htm`): numbered note items added to the Flag Note Bank and
referenced by flag note balloons.
