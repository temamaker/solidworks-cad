---
name: solidworks-cad
description: Model, edit, assemble and measure in SOLIDWORKS by driving the installed application from Python (COM API) - build parts from dimensioned drawings, modify provided parts, configurations, equations and global variables, assemblies with mates, interference and move-until-collision studies, mass properties and centre of mass. Modules add sheet metal, weldments, drawings, simulation (FEA), mold tools, surfacing, MBD / DimXpert, CAM and Flow Simulation. Use for any CAD task in SOLIDWORKS - "model this part", "what is the mass / volume / centre of mass", "edit this SLDPRT", "add a configuration", "mate these components", "check interference", or whenever the user hands over a drawing or SOLIDWORKS files and wants a model or a number back.
---

# Driving SOLIDWORKS as an agent

You work SOLIDWORKS through its COM API from Python scripts, and you check your work by measuring
the model and by looking at pictures of it. A CAD result is only as good as the reading of the
drawing behind it, so most of this document is about reading and verifying, not about the API.

The wrong and doubtful results met while developing this method all came from the situations in
"Where results go wrong" below - read that section before your first part.

## Tools (in this skill's folder)

| File | What it is |
|---|---|
| `swx.py` | Tested helper library. `from swx import *`. Units: mm, degrees, grams, mm^3. Read its docstrings before writing code - each helper documents its conventions and traps. |
| `drawing.py` | Drawing-reading tools: `crop`, `tiles` (enlarged pieces of a sheet), `overlay` (mm grid plus your candidate geometry drawn over a calibrated orthographic view). |
| `swdoc.py` | Offline API help. `python swdoc.py IFeatureManager FeatureCut4`, `--enum swEndConditions_e`, `--find pattern`, `--grep "regex"`, `--page <example>.htm`. Use it whenever you call the raw API; never guess an argument list. First use on a machine builds the help cache (about a minute). |

### Modules (load only what the task needs)

This file is the general method and covers parts, edits, configurations and assemblies. Topics
with their own feature set live in a module: a document under `modules/` plus, where needed, a
helper library next to `swx.py` that imports from `swx` (never the other way round). Read a
module's document only when the task involves its topic, and import its helpers only then.

| Topic | Document | Helpers | Read only when the task involves ... |
|---|---|---|---|
| Sheet metal | `modules/sheet-metal.md` | `swx_sm.py` | base/edge/miter flanges, hems, jogs, sketched bends, closed corners, unfold/fold, flat patterns, K-factor / bend allowance / bend deduction / gauge tables, convert to sheet metal, cut-list properties |
| Weldments | `modules/weldments.md` | `swx_wd.py` | 3D-sketch frames, weldment profiles (.sldlfp) and the profile library, structural members (groups, mitre/butt corners, gaps, pierce point, profile alignment), trim/extend, end caps, gussets, cut lists (length, angles, quantities), mass of single members |
| Drawings | `modules/drawings.md` | `swx_dw.py` | drawing documents (.SLDDRW): model / projected / auxiliary / section / detail / broken-out / crop / break / alternate-position / relative views, view scale and rotation, sketching and dimensioning in views (True vs Projected), measuring in a view (angles, section areas), notes and property links, title blocks, BOM tables (grouping, sorting, property and equation columns, totals), balloons, sheet export to PNG/PDF/DXF |
| Simulation | `modules/simulation.md` | `swx_sim.py` | SOLIDWORKS Simulation linear static studies (FEA): materials, fixtures, forces / pressure / torque / gravity / remote loads, bonded bodies and components, mesh size / quality / controls, run, probing displacement / stress / strain at a location, reaction forces, factor of safety, result plots, mesh convergence; also frequency (natural frequencies, rigid-body modes, mass participation), thermal (steady / transient, convection, radiation, heat power) and thermal stress, buckling load factors, symmetry on solids and shells, cyclic symmetry, centrifugal / bearing / non-uniform loads, spring / rigid connectors and elastic support, hand-calculation formulas and an FEA theory summary |
| Mold tools | `modules/mold-tools.md` | `swx_mold.py` | importing Parasolid/STEP parts, draft analysis face counts (positive / negative / requires draft / straddle), undercut check, scale (shrink), neutral-plane and parting-line draft, parting line, shut-off surfaces and their area, parting surface, tooling split (core / cavity block mass), side cores, cavity feature, moulded part out of a mould assembly (void volume, shrink conventions, flash), body-level mass, combine / delete bodies, planar / knit / ruled surfaces |
| Surfacing | `modules/surfacing.md` | `swx_su.py` | surface bodies: extruded / revolved / swept (guide curves) / lofted / boundary / filled / planar / offset surfaces, trim (standard, mutual), untrim, extend, knit (gap control, form solid), thicken and thickened cut, delete / replace face, face fillets (curvature continuous), split line / projected / through-points curves, 3D-sketch splines, mirror and move/copy of bodies, closing an imported surface into a solid, sketch pictures, surface area per face / body, open edges and gaps, tangency / curvature continuity across an edge (zebra check) |
| MBD / DimXpert | `modules/mbd.md` | `swx_mbd.py` | Model Based Definition in parts: reading DimXpert features and annotations (size / location dimensions, datums, geometric tolerances, patterns, which features a dimension joins), DimXpert document tolerance settings, auto dimension scheme, creating size / location dimensions, datums, patterns, annotation views and which view owns a note or dimension, model notes and note styles (`.sldnotestl`), reference dimensions with tolerance, 3D Views and 3D PDF / STEP 242 / eDrawings publishing, MBD concepts |
| CAM | `modules/cam.md` | `swx_cam.py` | SOLIDWORKS CAM 2.5-axis milling: Technology Database link, machine / post processor / stock / fixture coordinate system, automatic and interactive machinable features and strategies, operation plans, tools and operation parameters (depths, stepover, lead-in, feeds/speeds library), toolpaths, estimated machining time (feed / rapid / non-cutting / tool change) and toolpath lengths, CL file, G-code, setup sheet |
| Flow Simulation | `modules/flow.md` | `swx_flow.py` | SOLIDWORKS Flow Simulation (CFD): starting SOLIDWORKS with the add-in, projects stored in a model (activate, clone, edit, solve), new projects of any type (internal / external / 2D, gas or liquid, conduction in solids, gravity, radiation, rotation, transient), lids as bodies, boundary conditions (inlet velocity / mass / volume flow, static / total / environment pressure, walls with temperature / HTC / roughness), fans, porous media, rotating regions, contact resistance, solid materials, global / point / surface / volume / equation goals, mesh level, running the solver with a disk-space guard, goal values and convergence, field min / max and point values, pressure drop, friction factor, loss coefficient, drag coefficient, surface and volume parameter tables, cut and surface plots, CFD concepts and the list of what does not work. Run its scripts through `hidden_desktop.py` (needs `templates/`) |

To keep SOLIDWORKS off the user's screen, start scripts with `python hidden_desktop.py script.py` (own invisible
Windows desktop; the tests of all modules pass there). SOLIDWORKS stays open on that desktop: start every later script the same way, and
`python hidden_desktop.py --dialogs [OK]` shows / presses a box waiting there. If a step really needs the visible
screen, mouse or keyboard, wrap it in `screen_notice.takeover("what")`: it warns the user and tells them when it is over.

A new module follows the same pattern: `modules/<topic>.md` (workflow, measured conventions, API
dead ends with workarounds, verification checks), `swx_<topic>.py`, `tests/test_<topic>.py`, and
one row in this table. Nothing topic-specific goes into this file or into `swx.py`.

Run scripts with `python -u yourscript.py` (Python 3 with pywin32 and Pillow; `-u` so progress
shows during long builds; write to a log file rather than piping through `tail`; print "d" for
the diameter sign). Start each script with `sys.path.insert(0, r"<this skill folder>")`.
SOLIDWORKS stays open between scripts, so work in small steps: build, measure, look, continue.
`connect()` attaches to the running session or starts one. Give long commands a generous timeout.
Wrap builds and query-heavy code in `with fast_api():` - API calls from an outside process are
about 30 times faster inside it (8 ms -> 0.2 ms each); a script that seems to hang in `edges()` or
`faces()` on a part with many faces is usually just running without it.

For anything `swx` lacks (patterns, sweep, loft, draft, design tables, replace component,
coordinate systems...) call the raw API on the typed objects - `doc.FeatureManager`,
`doc.Extension`, `cast(doc, "IAssemblyDoc")` - after reading the member's help page. The help's
examples are VBA and translate line by line.

### Raw API rules that bite

- The API is metres, radians, kilograms. `swx` helpers are mm, degrees, grams.
- `cast(obj, "IFace2")` gives a typed object: methods take parentheses, properties do not, as in
  the help. Objects out of raw arrays (`GetFaces`, `GetFeatures`, `GetComponents`...) are untyped
  and must be cast first. A cast to an interface the object does not implement does not fail - it
  silently calls a different member. An `ISketch` is not an `IFeature`: use `feature(doc, name)`
  and `f.GetSpecificFeature2()`.
- `[out]` parameters: pass a plain `0`/`None` and read the values from the returned tuple.
  Null objects: `None`. Empty arrays: `EMPTY`. Number arrays: `dbl_array([...])`.
- Constants: `K.swEndCondThroughAll` etc. `dir(K)` is empty; look values up with `swdoc.py --enum`.
- Face and edge objects go stale after any rebuild or new feature. Re-query `faces(doc)` /
  `edges(doc)` each time you select. They return dicts; the COM object is `d["obj"]`.
- Select with objects (`select_obj`) or names (`select`) and the selection mark the feature wants
  (its help page lists the marks). Avoid selecting by coordinates; on faces not facing the camera
  it misses.
- A feature creator returning `None` means SOLIDWORKS refused: open profile, wrong direction,
  wrong selection or marks. `swx` raises `SwxError`. Do not continue past it.
- `IMassProperty` returns the computed instead of the assigned mass depending on the order its
  properties are read. Use `mass_props()` (built on `IMassProperty2`), not your own calls. Its
  keys are `mass_g`, `volume_mm3`, `area_mm2`, `density_g_cm3`, `com_mm`, `mass_overridden`
  (there is no `mass` key).
- `faces(doc)` / `edges(doc)` / `bodies(doc)` list SOLID bodies; pass `kind="surface"` (or
  `"all"`) for surface bodies. `bbox(doc)` also works on an assembly document (solid bodies of
  all part components, assembly axes).

### Opening and closing SOLIDWORKS

- Start of a job: `started = start_sw()` - launches SOLIDWORKS if it is not running and warms it
  up. Do it before anything time-critical (a demo, a meeting). It returns True when this call started
  SOLIDWORKS, False when it was already running.
- End of a job: save what must be kept, `close(doc)` every document you opened, and if the
  session is the agent's (`started` was True, or the user handed the whole session over), finish
  with `quit_sw()`. It refuses while documents are unsaved; pass `discard_unsaved=True` only for
  your own scratch documents. If SOLIDWORKS was already running when you arrived, the user may
  have work in it: close only your own documents and leave it open. `open_docs()` lists what is
  open and what is unsaved.
- Work in whatever folder the task gives you; nothing in this skill depends on the current
  directory. Keep the skill folder read-only and put scripts, models and pictures in the task
  folder.

### The user's settings and data files: back up, change, restore

Options, registry values, templates, libraries and databases belong to the user. Change one only when the
job needs it and the user allows it; copy it first, and put everything back right after the job, also
when the job fails:

```python
with preserved(r"<task folder>\settings_backup", files=[...], registry=[(r"Software\SolidWorks\...", "Name")]):
    ...                                    # change, do the job (files SOLIDWORKS holds open: enter and leave with it closed)
```

It checks md5s and values on the way out and raises if something is not as it was; after a crash run
`restore_preserved(folder)`. Read a system option before setting it and set it back the same way. A
module may have its own version (CAM database: `techdb_job`). Report what was changed and restored.

### Keeping SOLIDWORKS alive

SOLIDWORKS leaks memory under long automation - interference sweeps most of all - and ends in
"SOLIDWORKS is out of memory" and a deadlock that loses everything unsaved.

- `save(doc)` / `save_as(doc, path)` after every step that worked, and always before mating,
  sweeping or trying something new. Keep every build script re-runnable from scratch.
- Close documents you are done with. Print `sw_process()` during long jobs and call
  `restart_sw(max_gb=4)` between jobs and between sweeps (it restarts only above the
  limit; afterwards re-open your files - old document objects are dead).
- A call that never returns usually means a dialog is waiting: from another shell run
  `python -c "from swx import *; print(sw_process(), sw_dialogs())"` (works while SOLIDWORKS is
  hung). `desktop_screenshot()` is the last resort: it captures whatever the user has on screen,
  so delete it after looking.
- After a crash ("Internal application error", "The remote procedure call failed") wait about
  40 s for the old process to die before `connect()`, or it attaches to the dying one.
- If SOLIDWORKS is deadlocked on a fatal dialog and this session was started by the agent and
  holds only the agent's work, end that one process by PID (`Stop-Process -Id <pid> -Force`),
  delete the `~$` lock files in your folder and `connect()` again. If the user may have their own
  documents open in it, stop and ask instead.

## The method

### 1. Read the drawing until nothing is assumed

Look at the sheet at full resolution and enlarge every region with small text
(`drawing.py tiles`). Before modelling, write a **dimension inventory**: every dimension, note,
hint and table entry, each with the feature it controls. Then check:

- Every dimension on the sheet is used by your plan - an unused one means you misread what it
  refers to. Every size the plan needs is on the sheet or follows from a note (symmetry, TYP,
  "all fillets R..", tangent, equal).
- Which view each dimension lives in and what it runs between (edge, centreline, tangent point,
  virtual sharp). Diameter or radius. Blind depth or through.
- Where the origin is (marked on the sheet) and how the views map to Front / Top / Right.
- Design-intent notes: symmetric, tangent, concentric, equal thickness, "not symmetric".
- For a modification stage: compare the two sheets region by region and list every change.
  Changes are often topological (a wall moves to the other side, a cut becomes a boss, a hole is
  now made before the shell), not just a number.

When the sheet does not dimension something outright - which edge a dimension runs to, an
undimensioned radius, how deep a pocket goes - calibrate an orthographic view (two points a known
distance apart) and use `drawing.overlay` to draw each candidate over the printed lines; the right
one lies on them. Calibrate on a known dimension in the same crop every time. Never scale a value
off the picture when a dimension gives it; scale only to choose between readings.

### 2. Build parts with a script

Two styles, chosen per task:

- **Rebuild from scratch** - default for "build this, then change it" stages. One Python function
  takes a parameter dict and builds the whole part in a new document; sketches are exact
  coordinates. A change is a new dict and a fresh build: deterministic, no leftover state.
- **Driven model** - required when one file must hold several states (configurations, equations,
  global variables, design table). Sketches get relations and named driving dimensions -
  `sk.relate(...)`, `sk.dim(..., name="H")` until `sk.status() == "full"` - then drive them with
  `set_global` / `add_equation` / `add_config` + `set_dim`. Check every configuration: equations
  hold, sketches still fully defined, no rebuild errors.

Compute sketch coordinates in Python to full precision (tangent points, intersections, arc
centres): `Sketch` adds geometry with snapping off, so endpoints must coincide numerically. Build
in the order a designer would - main body, bosses, cuts, holes, fillets and chamfers last, shell
where the drawing implies it. After every feature check the volume moved in the expected direction
by a plausible amount.

Known traps:

- Fillets: tangent propagation lets one fillet consume edges a later one wanted. Choose edges by
  their two adjacent faces (`pick_edges`), decide the order, use `propagate=False` where a fillet
  must stop, and confirm each fillet's volume change has the right sign (convex minus, concave
  plus). "ALL FILLETS R.." means the edges the pictures show rounded - compare every view.
- Hole callouts naming a fastener ("CBORE for M5 hex bolt") are Hole Wizard holes: use
  `hole_wizard`, then measure the diameters and depths it produced. A plain "d4, 7 DEEP" may be
  to the drill tip or to the shoulder - measure the section view; a revolved cut of the exact
  drill profile gives either.
- A modification sheet can move a feature without dimensioning the move: measure the new position
  on the sheet instead of assuming only the printed values changed.
- "Up To Next" is unreliable through the API (it has cut through a whole part): compute a blind
  depth, driven by an equation when it must follow other dimensions.
- Bodies that end exactly on a curved face create sliver faces that break later fillets: overlap
  them generously inside each other.
- Depth or extent the sheet does not dimension: your model's orthographic views must show the
  same edge and hidden-line pattern as the drawing's. An extra or missing line is a wrong depth.
- The cut direction default is not always into the material: if `cut` raises, use `reverse=True`.
- Multi-thickness shell (`IShellFeatureData.SetMultipleThicknessAtIndex` does nothing through
  pywin32): select faces to remove with mark 1, then for EACH thicker face `select_obj(doc, f,
  append=True, mark=2)` followed at once by `doc.InsertFeatureShellAddThickness(t_metres)`, then
  `doc.InsertFeatureShell(default_metres, False)`. Check `GetMultipleThicknessFacesCount()`.
  With several bodies present, filter the faces by position or the shell silently takes the wrong ones.
- Suppressing a feature in named configurations: `SetSuppression2` with a Python list returns
  True and does nothing; activate each configuration and call `suppress()`. A feature added
  after `add_config` can come in unsuppressed in other configurations: walk all of them and check.
- When a cut removes the face a later sketch was tied to (dangling relation, a gap appears),
  repair the dependent feature so it follows the new surface, as a person would, and say so.
- Provided assemblies: call `ResolveAllLightWeightComponents` before `mass_props` (it can read
  0 otherwise), and open only the files you need - opening everything at once costs minutes and GBs.
- Direction guessing for bosses goes away if you put a plane at the feature's mid-length and
  extrude with `midplane=True`. `offset_plane` takes a distance and a flip (or a negative distance), not a coordinate; `extrude` on it still goes along +normal:
  check where the plane landed with `plane_info` and flip if needed.
- When reference values exist (a mass on the drawing, a supplier's figure, an earlier revision), use
  them as calibration: a correct model matches to a fraction of a gram. A near miss means a misread,
  not rounding. When a model matches the other reference values but misses one by a few tenths,
  scan the parameter behind that one (K-factor, gap, relief, mesh default) for the value it was made with.

Recipes for things `swx` has no helper for (all worked in testing):

- A different global-variable value per configuration: do NOT use `IEquationMgr.Add3` or
  `SetEquationAndConfigurationOption` - they crash SOLIDWORKS 2025 at the next configuration
  switch. Add equations with `add_equation` before creating configurations, make the DRIVING
  dimension configuration-specific with `set_dim`, and feed the global from it:
  `add_equation(doc, '"W" = "W@Sketch1"')`.
- Plane through a line, perpendicular to a base plane (angled arms, ports): sketch the line on
  the base plane, then `SelectByID2("Line1@" + sketch, "EXTSKETCHSEGMENT", ..., mark 0)`,
  `SelectByID2("Top Plane", "PLANE", ..., append, mark 1)`,
  `doc.FeatureManager.InsertRefPlane(4, 0, 2, 0, 0, 0)`; draw on it using `sk.to_sketch(X, Y, Z)`.
- Linear pattern: select the direction edge with mark 1 (second direction mark 2), the seed
  feature with `f.Select2(True, 4)`, then `FeatureLinearPattern5`. The direction sense is
  unpredictable: try the flip combinations and keep the one whose volume change is right.
- Edges where two different features meet (the usual meaning of "fillet all junctions"):
  for each `edge_faces(doc)` entry compare `cast(face["obj"].GetFeature(), "IFeature").Name` of
  its two faces; different names = junction edge.
- A taper whose small-end corner radius is concentric with the large one is the same solid as a
  drafted extrude, which is far more reliable through the API than a loft.

### 3. Edit a provided file

Understand it first: `feature_tree`, `dims`, `equations`, `configs`, `sketch_segments`, `bbox`,
`mass_props`, and a `contact_sheet` of all six sides (the change is often underneath). Work on a
copy. For "make it match the drawing", put the starter's pictures beside the drawing view by view
and list every difference before editing: dimension values, feature counts, feature order, added
features. If the starter reproduces a closed-form volume you have a validated formula to check
each new state against.

Tools: `set_dim`, `suppress`, `rollback(doc, "Fillet1")` to insert features earlier, `reorder`,
`delete_feature`, `rib`, `edit_sketch`, `set_global`, `add_equation`, `add_config`.

- When an edit removes the edges a downstream fillet used, that feature errors: recreate it on the
  equivalent edges of the new geometry.
- A feature added while one configuration is active is suppressed in the others. After adding
  features walk every configuration (`show_config` + `feature_tree`) and fix suppression. Check
  that configurations you did not mean to change still have their old volume.
- In a family with undrawn members, derive the rule from the drawn ones (which dimension follows
  the count, which features switch between variants) and state which sibling each undrawn one was
  modelled on.
- When two feature orders are plausible (cut before or after draft, hole before or after shell),
  compute a dimension that differs between them and measure it on the drawing.
- Drafted curved ends are easier as a revolved cut of the drafted profile than as a drafted
  extruded cut (outward-drafted cuts are often refused).

### 4. Assemblies

Inspect first: for every supplied part its configurations and which one is used, `bbox`, the
faces you will mate, and `component_masses(asm)` once components are in. Provided parts often
carry an assigned mass or a dummy density, so the centre of mass is dominated by a few parts -
know which, because their placement decides the result.

- A provided assembly usually already contains what you need: configurations that sample the
  motion, and a suppressed driver mate (a distance or angle mate with a telling name). For each
  configuration list mate dimensions, suppression states and `interferences` before building
  anything of your own; a configuration that already interferes tells you the colliding pair.
  Use `mate_entities(asm, name)` to see what a mate connects. Prefer driving an existing mate's
  dimension - but first check the pose follows the dimension (equal steps give equal motion,
  `mate_errors(asm) == []`); a provided driver can be broken, and then you add your own.
- Orientation is part of the result. "Fix the base at the origin, as shown" means the assembly's
  axes are the pictured ones (look for the triad and which way is up in the named views) - the
  base part's own axes may be different. Decide the frame from the pictures, state it in your
  report, and if another convention is plausible give the result in both.
- `add_component(asm, path, fixed=True)` for the base, the rest floating; pre-position them with
  `set_comp_transform` near the pictured pose so mates resolve to the right branch.
- `mate(asm, a, b, kind, value)` with face/edge objects from `faces(comp)` / `edges(comp)` or
  named reference geometry. Every mate has two solutions: after each one, `rebuild(asm)` must
  return `[]` and `comp_transform(comp)` must be where the picture shows it. For angle mates the
  three alignments gave +10, -170 and -10 degrees in testing - read the transform back, flip if
  needed.
- A sub-assembly that must articulate: `make_flexible(asm, comp)`. Check its saved state before
  assuming it can stay rigid. Mates are features: `suppress(asm, "Angle1")` turns one off.
- Drive a mechanism with an angle (or distance) mate on reference planes of the moving part, or
  by editing an existing mate's dimension with `set_dim`. A driving mate that duplicates a
  freedom another mate already holds is rejected as over-defining: suppress the other one first.
- When adding your own angle driver, mate planes that are roughly perpendicular in the final
  pose rather than parallel, try alignment and flip until the pose is unchanged from the start
  (re-open the file after a wrong attempt: it can throw a linkage onto another branch), then drive.
- Component objects die when the configuration is switched; fetch them again with `component`.
- Centre of mass: `mass_props(asm)` or `mass_props(asm, "Coordinate System1")`. Do not touch
  materials of provided parts. The assembly mass must equal the sum of `component_masses`. A part
  with an assigned mass or centre of mass (`mass_overridden`) keeps it whatever you suppress or
  cut in it - that is how the file was made; report it and leave it.
- Interference: `interferences(asm)`; `boxes=True` also says where the parts touch.
- "Move until collision": no interactive tool is needed. `first_contact(asm, apply, start, stop,
  step)` steps the driving value until interference appears and bisects to the contact; it
  returns the last free value and what blocked the motion: an interfering pair, or mates that
  stop solving (a slot or limit mate reaching its end is a legitimate end of travel, often at the
  same instant as the collision). It is slow on large assemblies (tens of seconds per step): run
  it detached with a log file, coarse step first. Check the motion is the one described
  (which part moves, what stays locked, what must stay horizontal) and that the touching pair and
  end pose match the picture supplied - measure the picture (pin-to-pin directions against
  `comp_transform` angles) and say so.

### 5. Verify before you report - every time

A number you have not cross-checked is a guess. For each result, all that apply:

1. `rebuild(doc)` returns `[]`; one solid body unless the drawing shows otherwise.
2. `bbox(doc)` matches the overall dimensions in all three axes.
3. `contact_sheet(doc, png)`, then look at it beside the drawing: same silhouette in each view,
   same hole count, fillets on the same edges, features on the same sides. Compare every
   orthographic view the sheet has - most misreadings show up as a line that is in one picture
   and not the other. Use `snapshot(..., box=...)` and `drawing.overlay` on doubtful regions.
4. Spot-measure what was hardest to read (`faces`, `edges`, `measure`): hole sizes and positions,
   wall thicknesses, radii, angles.
5. An independent closed-form volume in plain Python from the same parameters, wherever the shape
   allows; otherwise a hand estimate from primitives to 5-10 %.
6. For stages, the change between stages has the sign and rough size the change implies.
7. Assemblies: no unintended interference, every transform matches the picture, mass adds up.

If a check fails, fix the model; do not explain the discrepancy away.

### 6. Where results go wrong

These are the cases that produced the wrong or doubtful results in testing. None is a modelling
slip; each is a place where the sheet does not determine the result and a silent choice was made.

- **Placement shown only pictorially.** A part that can slide along a pin, a lever that can sit
  on either side, a gap no dimension gives. List the free play of every joint (from the face
  boxes). If a result depends on it - collision studies almost always do - compute it at
  the candidate positions (flush each side, centred) and report the range with your choice. The
  unmarked position of a lever along its pin can move a collision angle by several degrees.
- **A label that disagrees with the picture.** If a dimensioned feature scales differently from
  its label, the dimension probably refers to something else than you think (pitch, not width).
  Re-read its extension lines; if it still disagrees, compute both and report both.
- **Rounded printed values.** A printed angle can be the rounded angle of a part face. If a part
  has a face at nearly the printed angle, compute that variant too.
- **Which edges "all fillets" covers, which side an undimensioned feature sits on, the height of
  an undrawn family member.** Decide from the pictures, say what you decided, give the alternative
  number when it is cheap.
- **Orientation and frame** of an assembly result (above).
- **Reference values are not always self-consistent**, and they can differ slightly between
  SOLIDWORKS versions. If your model matches every dimension and every picture and still differs
  from a reference value, say so and show the evidence rather than bending the model.

### 7. Report

Give each result in the units and precision asked, with: how it was verified, your confidence, the
choices you made where the sheet was silent, and the alternative values. Save every model, script
and verification picture, and say where they are.
