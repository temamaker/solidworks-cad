# Simulation module (linear static FEA)

Read this when the task involves SOLIDWORKS Simulation: a static study on a part or assembly -
materials, fixtures, loads, mesh, run, and reading displacements, stresses, strains, reaction
forces or factor of safety at a location; section 8 adds frequency, buckling, thermal, symmetry and connectors. The general
method in `SKILL.md` (read the drawing, script the build, verify) still applies; this file adds
what is specific.

```python
sys.path.insert(0, r"<skill folder>")
from swx import *
from swx_sim import *         # helpers below; every one is exercised in tests/test_sim.py
```

Needs the Simulation add-in (installed with SOLIDWORKS Premium / Simulation licences) and
`numpy`. Every helper is checked against a closed form in `tests/test_sim.py`.

## 1. Workflow

1. **Read the problem as a mechanics problem first.** Write down: geometry and where the origin
   and axes are; material (E, nu, density, yield); which faces are fixed; each load with its kind
   (TOTAL force on a face / per item / pressure / torque), direction and sign; mesh (size,
   quality, mesher, controls); and each asked value as (component, location). "Stress" with no
   qualifier is von Mises; "displacement" is URES unless a direction is named.
2. **Compute the closed-form result first** (plain Python): PL^3/3EI, Mc/I, P/A, TL/GJ, Tr/J,
   Kt x nominal, Lame... The FEA number must then land within a few % of it (section 4 says how far apart
   they legitimately are). A larger gap is a set-up mistake - never "the FEA knows better".
3. **Build the part with swx** so that the asked locations have simple coordinates (origin at
   the centre of the fixed face, X along the length...). Check `bbox` and volume. Save it.
4. **Study**: `sim_load()` -> `s = new_study(doc, "name", results_dir=...)` ->
   `material_custom(s, E, nu, density, yield)` -> `fix` / `restrain` -> `force` / `pressure` /
   `torque` ... -> `mesh_control` (before meshing) -> `mesh(s, size=..., quality="high",
   mesher="curvature")` -> `run(s)`. Fetch faces / edges AFTER `new_study` (objects fetched before
   it give "Memory is locked" when used in a later study). No "." in study names.
5. **Check** `run(s)["equilibrium"]` (always; `run` raises when the reactions do not balance the
   loads), look at one `plot(...)`, then read results with
   `probe`, `values_on`, `result_minmax`, `reactions`, `fos_at` / `fos_on`.
6. **Reconcile** with step 2 and, for stress concentrations, run `convergence(...)`.

Faces, edges and vertices are passed as swx objects or the dicts of `find_faces` / `find_edges`
(lists for several). Get them AFTER the last geometry change; entity objects go stale on rebuild.

The first `probe` / `nodal` of a result type fetches the table of ALL nodes over COM: 10 s at 50 000 nodes, more than
5 min at 260 000 (the solve took 25 s), later readings are immediate. Stay below about 100 000 nodes, refine locally with
`mesh_control`, or ask for extremes with `api_minmax`. The per-node calls `Get...ComponentForAllStepsAtNode` give error 4 in static studies.

Disk: with Simulation in use the free space on C: falls by several GB (page file) and comes back when SOLIDWORKS is
closed: restart it below 2 GB free.

Speed: mesh 1-6 s, solve 1-4 s for 5-30 k nodes (high quality). SOLIDWORKS sat at 2.5-3 GB after
dozens of studies and reached 11 GB after about 150; call `restart_sw(max_gb=4)` + `sim_load()`
between jobs.

## 2. Helpers (`swx_sim.py`) - mm, N, MPa, N.m, degrees

| Helper | Purpose |
|---|---|
| `sim_loaded()`, `sim_load()`, `sim_unload()` | Load the add-in through `LoadAddIn(cosworks.dll)` and get the CosmosWorks object. Does not touch the "load at start-up" setting; after `restart_sw` call `sim_load()` again. |
| `new_study(doc, name, mesh_type="solid"/"shell"/"mixed", results_dir, large_displacement, solver)` -> `Study` | New linear static study, activated. ALWAYS pass `results_dir` (a folder you own): mesh and results (.CWR, large) are written there, not next to the part. `studies(doc)`, `get_study(doc, name)`, `delete_study(doc, name)`. |
| `duplicate_study(s, new_name, with_mesh=True)` | Copy of a study with its materials, fixtures and loads - for a load variation or a finer mesh. |
| `solid_bodies(s)` | `[{'component', 'name', 'obj', ...}]` - multibody part: one component, several bodies named `SolidBody 1(Boss-Extrude1)` (the CAD body name in brackets); assembly: one per component. The ORDER varies from run to run: pick bodies by name. |
| `material_custom(s, E, nu, density, yield_strength, tensile_strength, name, bodies, alpha)` | Linear elastic isotropic material from numbers (MPa, kg/m^3). `bodies=None` all; else component / body name fragments (`bodies=["Boss-Extrude1"]`, `bodies=["partA"]`) - indices work but the order is not stable. |
| `material_library(s, "AISI 1020", bodies)` / `material_props(s, body)` (body: index, body or component name fragment) | Library material per body (`solidworks materials` library); read back `{'name','E','nu','density','yield',...}` in MPa, kg/m^3. |
| `shells(s)`, `shell_define(s, thickness, E, nu, density, yield_strength, which, thick)` | Shell study: thickness and custom material of each surface body / sheet-metal body (`thickness=None` keeps a sheet-metal body's own). Also sets the material on the solid body of a sheet-metal part (section 5). |
| `shell_material_library(s, "Plain Carbon Steel", which, thickness, thick)` -> `shell_props(s)` | Library material on shells (and on the sheet-metal solid body). `shell_props(s)`: thickness, formulation and the material each shell really uses (`GetShellMaterial`). |
| `shell_stress(s, comp, where=None)` | Shell stress at both faces and split: `{'top','bottom','membrane','bending'}` - arrays over all nodes, or floats at a node number / nearest shell node to a point. membrane = (top+bottom)/2, bending = (top-bottom)/2. `shell_tensors(s)` gives the raw per-node tensors. |
| `edges(doc, "surface")`, `faces(doc, "surface")`, `find_edges(doc, pred, kind="surface")` (in `swx`) | Entities of SURFACE bodies (shell edges for fixtures, loads, contact sets); `kind="all"` for both. The default lists solid bodies only. |
| `fix(s, entities, kind)` | `'fixed'`, `'immovable'`, `'roller'`, `'symmetry'` (planar faces), `'hinge'` (cylindrical faces). On faces, edges or vertices. |
| `restrain(s, entities, ref="Front Plane", d1, d2, d3, kind)` | Advanced fixture / prescribed displacement (mm; `None` = free, 0 = held). `kind='reference'` (directions of a plane: Front Plane = global X, Y, Z), `'flat'` (in-face 1, in-face 2, normal), `'cylindrical'` (radial, circumferential, axial). |
| `force(s, entities, (Fx, Fy, Fz), per_item=False, ref="Front Plane")` | Force in global components (N), TOTAL over the selection unless `per_item=True`. Faces, edges, vertices. |
| `normal_force(s, faces, value, per_item=False)` | Normal force; **positive pushes into the face**. |
| `pressure(s, faces, MPa)` | **Positive pushes into the face; tensile pressure = negative value.** |
| `torque(s, faces, N.m, axis)` | Torque about a reference axis name or a cylindrical face's axis. |
| `gravity(s, (gx, gy, gz))` | m/s^2, global. Needs density. |
| `remote_load(s, faces, at, force_, moment, rigid=False)` | Force/moment at a point in space carried to faces (distributed or rigid connection). |
| `global_contact(s, kind)`, `component_contact(s, components, kind)`, `contacts(s)` | `'bonded'` (default of a new study), `'contact'` (no penetration), `'free'`. |
| `contact_set(s, set1, set2, kind="bonded")` | Local interaction: `set1` faces / shell edges / vertices, `set2` FACES. A bonded set also joins entities that do not touch (shell edge 1 mm above a face). |
| `global_clearance(s, gap=None)` | Read / set the gap range (mm) of the global bonded interaction. Default 0.01 % of the model size: gaps are NOT bonded. |
| `mesh_control(s, entities, size, ratio=1.5)` | Local element size on faces/edges/vertices. Before `mesh`. |
| `mesh_defaults(s, mesher="standard")` | What the Mesh PropertyManager proposes, per mesher: standard (size, tolerance); `"curvature"` / `"blended"` (max, min element size). |
| `mesh(s, size=None, tolerance, quality="high", mesher="curvature", min_size, growth, min_elements_per_circle)` -> `mesh_info(s)` + `'used'` | `size=None` = THAT mesher's own default. `size` is the global size (standard) or the maximum size (curvature meshers, with `min_size`). Returns `{'nodes','elements','size','quality','mesher','controls','max_aspect',..., 'used': {'mesher','default','size','tolerance' or 'max_size','min_size'}}`. |
| `run(s, attempts=3, check=True, tol=0.05)` | Solve; raises `SwxError` with the decoded `swsRunAnalysisError_e` and the tail of the solver log; repeats a spurious error 24 (section 5); raises when the displacements are absurd (`check_sane`) and when the whole-model reaction does not balance the recorded loads (force error > `tol`; `check=False` only flags). Returns `{'seconds','nodes','elements','equilibrium': {'ok','force_error','moment_error'} or None}`. |
| `nodes(s)`, `elements(s)`, `nodal(s, comp)` | Raw arrays (numpy): node ids and mm coordinates, element connectivity, one component at every node. |
| `result_minmax(s, comp)` / `api_minmax(s, comp)` | Model min/max with node and location / the same from SOLIDWORKS' own GetMinMax (cross-check). |
| `probe(s, comp, (x, y, z), mode="interp"/"nearest", on=face)` -> `{'value', ...}` | Value at a location: interpolated inside the containing element (default), or nearest node (optionally nearest node ON a face/edge). `probe_many(s, comps, pt)`. |
| `values_on(s, comp, entity)` | `[(node, (x,y,z), value)]` for the nodes on a face / edge / vertex -> max on a hole wall, average along an edge. |
| `twist(s, entity, origin, axis)` | Mean rotation of an edge/face about an axis (angle of twist). |
| `reactions(s, entities=None)` | `{'F': (Fx,Fy,Fz) N, 'Fres', 'M_origin' N.m, 'model_F'}` on fixture entities (faces, edges incl. surface-body edges, vertices) or the whole model. |
| `equilibrium(s, tol=0.01)` | Whole-model reactions + loads applied through these helpers = 0? `{'ok','force_error','moment_error','reaction_F','applied_F',...}`. |
| `free_body(s, entities)` | Free-body force on faces: `(Fx, Fy, Fz, Fres)`. |
| `fos_min(s)`, `fos_at(s, point)`, `fos_on(s, entity)` | Factor of safety = yield / von Mises: model minimum (SOLIDWORKS' own), at a point, lowest on a face/edge. |
| `plot(s, comp_or_"FOS", path, view)` | PNG of a result plot (deformed, with legend). |
| `study_loads(s)`, `suppress_load(s, name)`, `set_load_value(s, load, value)` | Inspect / suppress / change loads of an existing or duplicated study, then `run` again. |
| `convergence(s, quantity, sizes)` | Re-mesh at each size, re-run, report `value` and `change_pct`. |
| `cleanup_results(s_or_dir)` | Delete result files. |
| `cwi(obj, "ICWxxx")` | Wrap any raw Simulation COM object so its typed methods work (section 5). |

Components: `UX UY UZ URES` (mm); `SX SY SZ TXY TXZ TYZ P1 P2 P3 VON INT` (MPa);
`EPSX EPSY EPSZ GMXY GMXZ GMYZ ESTRN E1 E2 E3` (strain, dimensionless), global axes.
Frequency, buckling, thermal (steady / transient), thermal stress, cyclic symmetry, centrifugal
and bearing loads, non-uniform pressure, spring / rigid connectors, elastic support, beam loads
and the adaptive options are in **section 8**. Not implemented: non-linear,
dynamic, fatigue, drop test, 2D simplification (no API). Other interfaces are in the API help
(`python swdoc.py ICWLoadsAndRestraintsManager AddBearingLoad`, ...) and work through `cwi(...)`.

## 3. Recipes

```python
# cantilever, end load, probe + FOS
doc = new_part(); sk = Sketch(doc, "Front Plane"); sk.rect(0, -12.5, 400, 12.5)
extrude(doc, sk.close(), 15, midplane=True); save_as(doc, path)
PF = lambda a, v: find_faces(doc, lambda f: is_plane(f, a, v))[0]      # a = 0/1/2 for x/y/z
sim_load()
s = new_study(doc, "bend", results_dir=results_folder)
material_custom(s, 71000, 0.33, 2700, 280)
fix(s, PF(0, 0))
force(s, PF(0, 400), (0, -200, 0))                 # 200 N total, -Y
mesh(s, size=5, quality="high", mesher="curvature"); run(s)
assert equilibrium(s)["ok"]
probe(s, "UY", (400, 0, 0))["value"]               # mm
probe(s, "SX", (100, 12.5, 0))["value"]            # MPa on the top face
fos_at(s, (100, 12.5, 0))

# plate with hole: tensile pressure, mesh control, max on the hole wall, reaction
pressure(s, PF(0, 300), -20.0)                     # NEGATIVE = pulls
hole = find_faces(doc, lambda f: is_cyl(f, 12.5))
mesh_control(s, hole, 1.5); mesh(s); run(s)        # size None = default global size
max(v for _, _, v in values_on(s, "SX", hole)); fos_on(s, hole)
reactions(s, PF(0, 0))["F"]                        # N; equals minus the applied load

# shaft in torsion
torque(s, PF(0, 250), 300.0, outer_cyl_face)       # N.m about the cylinder axis
edge = find_edges(doc, lambda e: e["type"] == "circle" and near(e["center"], (250, 0, 0), 1e-6) and near(e["radius"], 20, 1e-6))[0]
twist(s, edge, axis=(1, 0, 0))["ut_mean"]          # mm of arc at the edge; ["angle_deg"]

# two bonded bodies / components with different materials
material_custom(s, 200000, 0.3, 7850, 300, bodies=["Boss-Extrude1"]); material_custom(s, 70000, 0.3, 2700, 200, bodies=["Boss-Extrude2"])
global_contact(s, "bonded")                        # the default anyway
# assembly: bodies=["partA"], component_contact(s, [component(asm, "a-1"), component(asm, "b-1")], "bonded")
# assembly faces: faces(component(asm, "a-1")) - coordinates are the COMPONENT's (comp_to_asm converts);
# find_faces(asm, ...) / bbox(asm) do not work on an assembly document. Results are in assembly axes.
probe(s, "UX", (300, 0, 0))["value"]               # end face: F/A (L1/E1 + L2/E2)
probe(s, "UX", (120, -12.5, 0))["value"]           # mid-edge of the joint: 0.7 % above F L1/(A E1), see 4
fos_at(s, (210, 12.5, 0), yield_strength=240)      # two yields in the study: name the one of that body

# symmetry model: 90-degree segment of a thick-walled open tube (axis Z), internal pressure p
sk.line(ri, 0, ro, 0); sk.arc(0, 0, ro, 0, 0, ro, ccw=True); sk.line(0, ro, 0, ri); sk.arc(0, 0, 0, ri, ri, 0, ccw=False)
extrude(doc, sk.close(), L)                        # cut faces are x = 0 and y = 0, ends z = 0 and z = L
fix(s, PF(0, 0), "symmetry"); fix(s, PF(1, 0), "symmetry"); fix(s, PF(2, 0), "roller")
pressure(s, find_faces(doc, lambda f: is_cyl(f, ri)), p)      # the load is NOT divided: pressure is per area
probe(s, "P1", (ri, 0, L / 2))["value"]            # hoop at the bore  = p (ro^2 + ri^2)/(ro^2 - ri^2)
probe(s, "P1", (ro, 0, L / 2))["value"]            # hoop at the OD    = 2 p ri^2/(ro^2 - ri^2)
probe(s, "UX", (ri, 0, 0))["value"]                # radial displacement on the y = 0 cut face, where UX
                                                   # is radial = ri/E (hoop + nu p)  (open ends: sigma_z = 0)
fos_min(s)["min"]                                  # yield / sqrt(hoop^2 + p^2 + hoop p) at the bore
reactions(s, PF(1, 0))["Fres"]                     # ONE cut face = p ri L (projected bore area)

# beam fixed at both ends, uniform pressure q on the top face (w = q x width, N/mm)
fix(s, [PF(0, 0), PF(0, L)]); pressure(s, PF(1, h / 2), q)
probe(s, "UY", (L / 2, -h / 2, 0))["value"]        # between wL^4/384EI and that + wL^2/(8 (5/6) G A)
probe(s, "SX", (L / 2, -h / 2, 0))["value"]        # (wL^2/24) c / I at mid-span (ends: wL^2/12, singular)
reactions(s, PF(0, 0))["F"][1]                     # wL/2 on EACH end face

# load variation / design-scenario style rerun
d = duplicate_study(s, "double")
f = [l for l in study_loads(d) if l["kind"] == "force"][0]["obj"]
set_load_value(d, f, (0, -400, 0)); run(d)

# h-convergence of one number
convergence(duplicate_study(s, "conv", with_mesh=False), lambda q: probe(q, "SX", P)["value"], (8, 5, 3))

# shell study on a surface body
s = new_study(doc, "plate", mesh_type="shell", results_dir=R)
shell_define(s, 4.0, 200000, 0.3, 7800, 250); fix(s, edge0); force(s, edge1, (0, -10, 0))
mesh(s, size=5); run(s); probe(s, "UY", pt, mode="nearest")

# sheet-metal part (SOLIDWORKS meshes it as a shell on its own; fixtures / loads go on its faces)
s = new_study(doc, "sm", results_dir=R)                       # shells(s) has one entry with the sheet thickness
shell_material_library(s, "Plain Carbon Steel")               # shell AND the solid body (else error 24)
fix(s, faces_a, "immovable"); force(s, face_b, (0, -650 * 4.4482216, 0))
mesh(s, mesher="standard"); r = run(s); assert r["equilibrium"]["ok"]
i = int(nodal(s, "URES").argmax()); node = int(nodes(s)[0][i])    # "where it moves most"
shell_stress(s, "SX", node)                                   # {'top', 'bottom', 'membrane', 'bending', ...}

# surface bodies (shells) standing 1 mm off a solid plate: bond across the modelling gap
E = edges(doc, "surface"); top = [e for e in E if near(e["p1"][1], 61)]; bot = [e for e in E if near(e["p1"][1], 11)]
shell_define(s, 1.0, 200000, 0.3); material_custom(s, 200000, 0.3)     # mixed study: shells and the solid separately
fix(s, top); contact_set(s, bot, plate_top_face, "bonded")    # or: global_clearance(s, 1.5)
reactions(s, [e for e in top if e["body"] == "Surface-Extrude1[1]"])["F"]      # per support; the supports must sum to the load

# a task that only says "default mesh": run two meshers and report the spread
for m in ("standard", "blended"):
    print(mesh(s, mesher=m)["used"], run(s)["equilibrium"], result_minmax(s, "URES")["max"])
```

## 4. Conventions and accuracy (all measured)

Units and signs
- Helpers take and return mm, N, MPa, N.m. Underneath, the API returns node coordinates in
  metres (single precision: a node "at 400" reads 400.00001), displacements in the unit asked
  (the helpers ask mm), stresses in the unit asked (N/mm^2), reactions in N and N.m.
- Result components are in GLOBAL axes. Stress values are node-averaged ("nodal"), which is what
  the SOLIDWORKS plots and the Probe tool show by default.
- Shear column order in the API's stress and strain tables is XY, XZ, YZ (the help says
  "Txy, Tyz, Txz"; checked with a beam: section-average TXZ = V/A for a Z load).
- Normal force and pressure: positive pushes into the material. For pressure the API's unit
  argument 3 (N/mm^2) is silently ignored and `ReverseDirection2` does not change the solution:
  the helper sends Pa with a sign.
- `force(..., ref="Front Plane")`: components are global (Fx, Fy, Fz) with their signs.
- "Total" vs "per item": `force`/`normal_force`/`torque` default to the TOTAL over all selected
  entities, split by area. `per_item=True` gives each entity the full value. The classic
  mistake is the opposite reading - `equilibrium` exposes it.
- Reaction = force of the support on the model: reaction + applied = 0.
- `reactions(s, face)` sums the nodes ON that face, including those of edges it shares with a
  neighbouring fixture: the roller end face of a quarter ring showed 500 N in X and Y that belong
  to the symmetry faces. Read the component the fixture can carry (normal to a roller /
  symmetry face); it is right to < 0.01 %.
- A new study's mesher is "blended curvature-based"; `mesh()` sets what you ask (default
  `"curvature"`, high quality).
- **Default mesh, per mesher** (`mesh(s, mesher=m)` with no size; values from `mesh_defaults(s, m)`,
  the same numbers the PropertyManager opens with): standard = global size + tolerance 5 %;
  curvature-based = max 2 x the standard size, min = max / 5 (`GetDefaultMaxAndMinElementSize`);
  blended = max 2 x the standard size, min from the geometry (`SetMeshAndParamsForDefaultBCB`:
  5 % of max on one part, 12.6 % on a plate with holes, 100 % on a plain block). The three
  defaults are three different meshes (14 k / 6.7 k / 5.7 k nodes on the test plate; tip
  deflection within 0.15 %, but a stress at a concentration differs more).
- `ICWStudy.CreateMesh(units, a, b)`: for the standard mesher a = global size, b = tolerance; for
  the curvature meshers a = MAXIMUM and b = MINIMUM element size - it overwrites
  `ICWMesh.MinElementSize`, so setting that property before the call does nothing. `mesh(...,
  min_size=)` passes it as b (default 5 % of `size`).
- **Which default is meant by "default mesh".** Files and instructions from older releases may assume the
  STANDARD mesher: `mesh(s, mesher="standard")` at its default size. When
  it matters, run standard AND blended default and report both with the spread.

How close FEA and theory legitimately are (high-quality mesh, 4+ elements through a section)
- Uniaxial stress, displacement, strain, reactions: < 0.01 %.
- Beam bending: deflection within 0.5 % of beam theory, either side. Two real effects that
  simple PL^3/3EI ignores: shear deflection PL/(kGA) adds (0.3 % at L/h = 16), and a FIXED face
  suppresses Poisson contraction, which stiffens the root and subtracts about as much (with
  nu = 0 the FEA matched Timoshenko to 0.001 %). A reference value may include the shear term.
  Bending stress at a point away from the ends: 0.05 %. Right at the fixed face the stress is
  a singularity - never read "max stress" of a fixed-end model, probe the stated point.
- "Far-field" stress near a hole is not the nominal stress: on the load axis 3 diameters from
  the hole centre SX was 4.5 % below nominal (Kirsch: 1 - 2.5(a/r)^2 + 1.5(a/r)^4).
- Draft-quality mesh: 6 % too stiff in bending at the same size. Use it only if the problem
  demands it.
- Torsion of a round shaft: von Mises = sqrt(3) x T r / J within 0.1 %. A torque on a free face
  leaves a tiny net side force, so URES at ONE point of the free end can be 2 % off TL/GJ x r,
  while the average around the edge (`twist`) is within 0.01 %. Report the edge average and
  note the scatter. Whole-model reaction moment came out 0.4 % above the applied torque.
- Stress concentration (hole in a plate, 1 mm control on d20): within 1.5 % of Kt x net-section
  stress; the value is on the hole wall at mid-thickness-to-surface, 90 deg from the load.
  Kt is based on the NET section: sigma_max = Kt x P / ((W - d) t), Kt ~ 2 + 0.284 k - 0.6 k^2
  + 1.32 k^3 with k = 1 - d/W (finite-width plate) - not 3 x gross stress unless d/W -> 0.
- Thick cylinder (Lame): hoop stress at the bore 0.8 % low at 8 elements through the wall
  (0.2 % low at 5 elements, 4 mm mesh on a 20 mm wall), bore displacement 0.003 %, `fos_min`
  0.3 % below yield / von Mises (the model maximum is a node on an end face).
- Beam fixed at BOTH ends (L/h = 20, uniform load): mid-span deflection 1.6 % above
  wL^4/384EI and 1.5 % below that plus the shear term wL^2/(8kGA) - the fixed faces hold the
  section flat, so only part of the shear deflection develops; halving the mesh changed it
  0.08 %. A reference value may use either formula: the FEA value sits between them. Mid-span
  bending stress 0.4 % below (wL^2/24) c/I.
- Two bonded materials end to end: end displacement 0.2 % below F/A (L1/E1 + L2/E2) (the
  Poisson mismatch at the joint stiffens it). The joint face does not stay plane: UX over it
  ranged -1.2 % (centre) to +2.6 % (corners) around F L1/(A E1), mid-edge +0.7 %; stress and
  strain half a segment away from the joint are exact.
- Shell cantilever plate: 1.5 % stiffer than the beam formula (plate effect, 1 - nu^2 ...).
- Doubling the loads of a linear study doubles displacements and stresses and halves FOS.

Probing
- `probe(...)` interpolates with the element's quadratic shape functions at the exact
  coordinates. `mode="nearest"` reproduces a click with the Probe tool; with a 5 mm mesh the
  nearest node can be 2 mm away and the stress several % different - prefer the default.
- A point on a true curved surface lies marginally outside the faceted mesh between nodes; the
  probe extrapolates there (`'inside'` slightly negative). Points far outside raise.
- For "at the edge of the hole" / "maximum on face X" use `values_on` and take the max - it is
  mesh-node based like the SOLIDWORKS plot annotation.
- Shell results: displacements as usual; stresses from the arrays (`nodal`, `values_on`,
  `result_minmax`) are those of the shell's TOP face; interpolated probing is refused - use
  `mode="nearest"`. For the bottom face, membrane or bending part use `shell_stress` (checked on
  a strip under tension + bending: bending = M c / I to 0.003 %, membrane = F / A exactly; top
  face identical to the result table for every component).

## 5. Dead ends and workarounds

- **Early-bound calls hit the wrong member.** The dispids at run time differ from those in
  `cosworks.tlb` (e.g. `ICWMaterial.SetPropertyByName2`: 34 in the type library, 20 at run
  time), so pywin32's generated classes fail with "Invalid number of parameters" or "The server
  threw an exception"; pure late binding fails on methods with out-parameters ("Type mismatch").
  `cwi(obj, "ICWxxx")` solves both: generated signatures, dispids resolved by name at run time.
  EVERY object returned by a Simulation call must be wrapped again with its interface name
  (`cwi(study.MeshManager... )`; the helper `Study` properties `s.lbc`, `s.cwmesh`, `s.results`,
  `s.contacts`, `s.cw` are already wrapped). The add-in object itself is taken late bound.
- **Children die with their parent wrapper.** `ICWSolidBody` etc. throw "The server threw an
  exception" once the Python wrapper of the manager that produced them is garbage collected.
  Keep parents alive (the `Study` object caches them); do not write
  `cwi(s.cw.SolidManager, ...).GetComponentAt(0)...` chains in one expression and keep the leaf.
- **Entity arrays** must be plain Python lists of the raw dispatch objects (`_ents`); a
  `VARIANT` array gives "Memory is locked".
- **Out-parameters** come back as extra return values: `obj, err = mgr.AddRestraint(...)`.
- **Results folder**: the mesh lives there too. Deleting the files of a study and re-running
  gives run error 23 - mesh again. `cleanup_results` only at the very end.
- **`GetFreeBodyForcesAndMomentsForAStep` returns zeros**; `GetFreeBodyForcesAndMoments` works.
- **Remote load** in a static study needs `SetForceOrTranslationValuesEx2` /
  `SetMomentOrRotationValuesEx2` (per direction a code 0 none / 1 force / 2 translation); the
  older setters give "Type mismatch".
- **Global interaction**: `SetGlobalContact` takes `swsContactType_e` (0 bonded, 1 free, 2 no
  penetration), not the enum its help page names (with that one "free" stays bonded). In an
  ASSEMBLY study `SetGlobalContact` and editing the 'Global Interaction' item have no effect on
  the solution: `global_contact` deletes it and creates one component interaction over all
  top-level components instead. Verify a non-bonded set-up by a result (a free interface must
  unload the far part or make the run fail as unstable), not by reading the setting back.
- **`GetDisplacementAtPoints`** returns (nearest node, value) pairs, not interpolated values.
- **Unstable model** (rigid-body motion left free, parts not bonded): the solver usually does
  NOT fail - it returns absurd displacements (1e11 mm). `run` checks this (`check_sane`).
- **Spurious run error 24** on multibody-part and assembly studies (not seen on single-body
  parts): `RunAnalysis` returns 24 although the model is sound - on the first call the solver
  does not start (`.LOG`: "No. of DOF = 0"), on the next call it solves and writes the results
  but still returns 24. `run` therefore checks the results database after a 24 (written during
  the call, DOF > 0), repeats up to 3 times, and reports `'attempts'` / `'warning'`. The numbers
  of such a run matched theory every time. Restarting SOLIDWORKS does not cure it.
- **Body order**: the index order of `solid_bodies` (and of `IPartDoc.GetBodies2`) changed
  between identical runs; the names are right. A material given by index landed on the other
  body in 1 run of 6.
- **Result plots**: the picture is the deformed shape at SOLIDWORKS' automatic scale; zoom-to-fit
  frames the undeformed model, so a strongly exaggerated shape can run off the image.
- **Blended mesher on shells can return garbage without any error.** On a sheet-metal shell
  with the blended curvature-based mesher at a small maximum size most runs finished "fine" and
  were wrong: URES 30 % off, reaction sums far from the load. `run` now compares the whole-model
  reaction with the recorded loads and raises (`check=False`: flags in `'equilibrium'` /
  `'warning'`). Re-mesh with `mesher="standard"`; never report a run whose equilibrium is off.
  (Not reproduced on a flat strip - the flag is tested with a falsified load record.)
- **Sheet-metal part as shell: error 24 / "No. of DOF = 0" on every run** when the material is
  set on the shell only. The study also lists the body under `solid_bodies(s)` and wants the
  material there too: `shell_define` / `shell_material_library` set both (pure-shell studies
  only; in a mixed study the solids are real and you set them with `material_custom`).
  Read shell materials back with `shell_props` (`ICWShell.GetShellMaterial`);
  `GetDefaultMaterial` is a blank and reads defaults. A sheet-metal shell has an empty display
  name (listed as `Shell-1`) and brings its thickness.
- **Shell face argument ignored.** `GetStress` / `GetStressForEntities3` return the top face
  whatever shell-face value they get. `GetStressTensorValuesForAllNodesOfElement` returns both
  faces (rows: element, face 0 top / 1 bottom, node, SX SY SZ TXY TXZ TYZ); call it ONCE with all
  element numbers - one call per element takes seconds and times out. `shell_stress` does that.
- **`GetNodeDataFromEntity` returns nothing for a closed circular edge of a surface body**
  (count 0): `reactions` / `values_on` then find the edge's nodes by geometry (straight and full
  circular edges); the reaction total itself comes from
  `GetReactionForcesAndMomentsWithSelections` and is right in any case (`'M_origin'` is None
  when the nodes cannot be listed).
- **Gaps are not bonded.** The global interaction's clearance is 0.01 % of the model size
  (`global_clearance(s)`), so a shell drawn 1 mm off a plate is disconnected: the run raises
  (rigid-body motion) or, if the far part is restrained too, it silently carries nothing.
  `contact_set(s, shell_edges, face, "bonded")` (`CreateContactSet2(1, 0, edges, [face], 0)`)
  or `global_clearance(s, 1.5)` (`IncludeClearance2`, `ClearanceValue`) - identical results.
- **Localized templates**: the standard planes are called "Face / Dessus / Droite", "Plan de
  face" ...; `ref="Front Plane"` (and "Top Plane", "Right Plane") is then resolved to the first
  (second, third) reference plane of the tree.
- **"Memory is locked"** on `fix` / `force`: the face objects were fetched before `new_study`
  (or belong to an earlier study's session). Fetch entities after each `new_study`.
- **No results after a clean solve**: with the SOLIDWORKS process at about 3.6 GB or more
  (`sw_process()`), `RunAnalysis` returned 0 but `study.Results` was `None`, and a later mesh call
  hung. `run()` now raises with that advice; call `restart_sw(max_gb=3)` + `sim_load()` between
  jobs when many studies are solved in one session.
- **Vertices for a fixture** (3-2-1 restraint of a body that must expand freely): `cast(edge["obj"], "IEdge").GetStartVertex()` /
  `GetEndVertex()`; `restrain(s, vertex, d2=0.0, d3=0.0)` accepts them (also on assembly components).
- **Study names with "."** ("size 2.5"): `CreateNewStudy3` returns error 2; `new_study` raises.
- **Simulation user help** (theory): `<install>\lang\english\cworks.chm`; the
  verification problems (statement, theory and SOLIDWORKS value per problem) are `vcwlinear.chm`
  and `vcwnafems.chm` in the same folder. `hh.exe -decompile` produces nothing for it; `7z x cworks.chm -o<folder>` extracts the
  HTML pages, which can then be searched as text.
- **API help**: `python swdoc.py ICWStudy CreateMesh`, `--enum swsRunAnalysisError_e`,
  `--grep "mesh control"` search the Simulation API help (indexed from `cworksapi.chm` on first
  use) next to the SOLIDWORKS one.

## 6. Verification checklist

1. `run(s)["equilibrium"]["ok"]` / `equilibrium(s)["ok"]` - whole-model reaction equals minus the applied load (force error
   < 1 %; moment error < 2 %). Also compare the reaction with the load you MEANT by hand
   (pressure x area, total force): the helper can only confirm what it was told to apply.
2. Closed form vs FEA for every reported number, with the expected gaps of section 4. Outside
   them, check in this order: load total vs per item; pressure vs force; sign/direction; the
   face (use `plot` and look at the deformed shape); E in MPa; the probe point's coordinates and
   axes; nearest-node vs interpolated; mesh quality (draft?); component (SX vs VON vs P1).
3. `mesh_info(s)`: quality "high", the mesher and size the problem states, `controls` count.
4. Mesh convergence for any stress read at a concentration or a maximum:
   `convergence(...)`; accept when the last refinement changes the value < 2 %. A value that
   keeps climbing sits on a singularity (fixture edge, sharp re-entrant corner) - it is not a
   result; read the stress at the stated point instead.
5. Displacement magnitudes are small against the model (linear analysis); max |U| > 10 % of the
   model size means a wrong unit, a wrong E or an under-restrained model.
6. FOS: `fos_at`/`fos_on` use yield / von Mises at the location; `fos_min` is the model minimum
   and includes singular nodes at fixtures. With different yields in one study `fos_at`/`fos_on`
   raise until you pass `yield_strength=` of the body the location is in.
7. Material read back with `material_props(s, body)` (E, nu, yield in MPa) for every body.

## 7. Working to a given specification

- **Follow the stated set-up literally**: the named material from the library (not numbers typed
  from memory), the fixture type named, the load as worded (total on the listed faces), the
  units asked. Do not "improve" the model (no extra fillets, no finer mesh, no symmetry cut)
  without saying so.
- **Mesh**: "default mesh" is ambiguous between meshers (section 4): name the one used, high
  quality, and report the spread when it matters.
- **Immovable vs Fixed**: the same on solids. On shells (and beams) Fixed also holds the
  rotations, Immovable only the translations - a shell edge that is Immovable is a hinge line.
  Use exactly the one named: `fix(s, ents, "immovable")` / `"fixed"`.
- **"At the location which moves most"** = the node of maximum URES
  (`result_minmax(s, "URES")["max_node"]`). Check it is also the node of the largest |UY| (or
  whatever component is asked); if not, say so and give both.
- **Signed vs absolute**: a displacement "in Y" is signed in the model's axes; give the sign
  the model has unless a magnitude is asked for.
- **Shell "bending stress"** = the Bending choice of the plot's shell-face option:
  `shell_stress(s, comp, node)["bending"]` (not top, not membrane); sign follows the top face.
- **Mixed solid + shell models** need a bonded connection across every modelling gap
  (`contact_set` or `global_clearance`), and thickness + material on every shell AND material
  on the solid.
- **Reactions on listed supports**: `reactions(s, entities)` per support; the supports
  together must sum to the applied load - if they do not, a support or a bond is missing.
- Unit conversions in plain Python at the end (1 lbf = 4.4482216 N, 1 MPa = 145.0377 psi,
  1 in = 25.4 mm).
- Pin / bolt connector results listed by SOLIDWORKS: axial force, shear force, bending moment,
  torque; the pin/bolt check reports a calculated factor of safety. For theory, search the
  extracted help pages (`cworks.chm`, section 5) rather than writing from memory.

## 8. Frequency, thermal, buckling, symmetry, connectors, beams, convergence

Everything here was run on SOLIDWORKS 2025 through the API and checked against SOLIDWORKS' own
verification problems (table at the end). `new_study(doc, name, kind=...)` with `kind` =
`'static'` (default) | `'frequency'` | `'buckling'` | `'thermal'`; `s.kind` tells which. `run(s)`
does the equilibrium check only for static studies; for the others it returns `{'steps': n}`.
All readers (`nodal`, `probe`, `values_on`, `result_minmax`) take `step=` (mode number / time
step; default `s.step`, set with `set_step(s, k)`) and `ref=` (a plane, axis or coordinate system
name: components in that system - with an AXIS, `SX` = radial, `SY` = tangential, `SZ` = axial).

### 8.1 Helpers

| Helper | What it does |
|---|---|
| `frequency_options(s, modes=5, upper_bound=None, soft_spring=None)` | Number of modes (also the number of buckling modes of a buckling study) or all modes below a frequency in Hz. |
| `frequencies(s)` | `[{'mode', 'hz', 'rad_s', 'period_s', 'rigid'}]`; `rigid` = frequency ~ 0 (rigid-body mode). |
| `mass_participation(s)` | Per mode the mass participation in X, Y, Z (fraction of the total mass, 0..1) and a `'sum'` row. |
| `mode_shape(s, mode)` | Where the mode shape is largest (`max_at`, mm), its direction and `main_axis`. Amplitudes of a mode shape are NORMALISED - only the shape and the ratios mean something. |
| `buckling_factors(s)` | List of buckling load factors (mode 1 first). Critical load = factor x applied load. |
| `thermal_options(s, transient=False, total_time=None, time_step=None, initial_from=None)` | Steady state or transient (seconds). |
| `temperature(s, entities, T_C, initial=False)` | Thermal study: fixed temperature on faces/edges/vertices, or `initial=True` on BODIES (transient start). Static study: the temperature load (with `thermal_load`). |
| `convection(s, faces, h, ambient_C)` | h in W/(m^2 K). |
| `heat_flux(s, faces, q)` / `heat_power(s, entities, Q)` | W/m^2 on faces / total W on faces or bodies (volumetric source). |
| `radiation(s, faces, emissivity, ambient_C, view_factor=1)` | Surface-to-ambient radiation. |
| `heat_power_through(s, entities, step=None)` | `{'in', 'out', 'net'}` in W through faces (net > 0 = heat entering the body there). |
| `times(s)` | Time of each step of a transient thermal study. |
| `thermal_load(s, source=None, time_step=1, zero_strain=None)` | Static study: `source=None` = temperatures given in this study, `source='<thermal study>'` = its solved temperatures; `zero_strain` in deg C. |
| `material_custom(..., alpha=, conductivity=, specific_heat=)` | alpha 1/K, k W/(m K), c J/(kg K); `shell_define` takes the same. |
| `restrain(..., rot=(r1, r2, r3))` | Rotations (shell edges, vertices): needed for symmetry on SHELLS. |
| `cyclic_symmetry(s, face1, face2, axis)` | The two cut faces of a sector + the axis. |
| `centrifugal(s, axis, omega, alpha=0)` | rad/s, rad/s^2. |
| `bearing_load(s, faces, csys, fx, fy)` | Sinusoidal bearing pressure on a hole; csys Z = hole axis. |
| `pressure_nonuniform(s, faces, value, csys, const, x, y, xy, xx, yy)` | p = value x polynomial in the csys coordinates (m). Hydrostatic: a coordinate system at any height (`doc.FeatureManager.InsertCoordinateSystem(False, False, False)` = at the origin), then `value=rho*g`, `const=` height of the liquid surface, `y=-1`. |
| `distributed_mass(s, faces, kg)` | Non-structural mass. `remote_load(...)` (section 2) covers remote force / moment. |
| `spring(s, ents1, ents2, k_normal, k_shear, kind='flat', total=True)` | Spring connector between parallel faces / concentric cylinders / two vertices. |
| `elastic_support(s, faces, k_normal, k_shear=0, total=False)` | Spring foundation, (N/m)/m^2. |
| `rigid_connector(s, faces1, faces2)` | Faces of two bodies move as one rigid body. |
| `pin(...)`, `bolt(...)`, `bearing_connector(...)` | Created through the API but NOT verified end to end here - see 8.6. |
| `friction(contact, mu)` | Friction coefficient on a `contact_set(..., 'contact')`. |
| `connector_forces(s, name)` | Shear / axial / bending / torque of a pin, bolt, spring or bearing connector. |
| `adaptive(s, 'p' or 'h' or None, ...)`, `adaptive_history(s)` | Adaptive options; see 8.5 for what works. |
| `mesh_quality(s)` | `max_aspect`, `worst_jacobian`, node and element counts. |
| `convergence(s, quantity, sizes, **mesh_kw)` | Manual convergence table (section 2) - the reliable way. |
| `beams(s)`, `to_beam`, `beam_define`, `beam_joints`, `beam_load`, `beam_mesh`, `beam_forces`, `beam_stress_minmax`; `beam_end_block`, `beam_end_fix`, `beam_end_stiff`, `beam_end_face` | Beam studies: loads, fixing ends, limits in 8.4. |

### 8.2 Recipes

```python
# FREQUENCY - natural frequencies of a cantilever (no load needed; a load only matters through stress stiffening)
s = new_study(doc, "freq", kind="frequency", results_dir=RES)
material_custom(s, E, nu, density)                 # DENSITY IS REQUIRED
fix(s, root); frequency_options(s, modes=5)
mesh(s); run(s)
for m in frequencies(s): print(m["mode"], m["hz"], m["rad_s"], m["rigid"])
mass_participation(s)[-1]                          # 'sum': > 0.8 in a direction = enough modes for dynamics
mode_shape(s, 1)["main_axis"]                      # which way mode 1 moves
# no fixtures at all -> 6 modes at 0 Hz first (rigid=True); ask for 6 + n modes. A roller on one
# planar face leaves 3 rigid modes (2 translations + 1 rotation in the plane).

# THERMAL steady state: fixed temperature one end, convection on the sides
s = new_study(doc, "th", kind="thermal", results_dir=RES)
material_custom(s, conductivity=k)                 # steady state needs only k
temperature(s, hot_face, 100.0); convection(s, side_faces, h, 20.0)
mesh(s); run(s)
probe(s, "TEMP", (x, y, z))["value"]               # deg C
values_on(s, "TEMP", face)                         # [(node, xyz, T)] -> average / max / min
result_minmax(s, "TEMP"); probe(s, "HFLUXN", pt)   # resultant heat flux W/m^2; HFLUXX/Y/Z components; GRADN K/m
heat_power_through(s, hot_face)["net"]             # W entering through the face (= what leaves by convection)

# THERMAL transient: needs k, density, specific heat and an INITIAL temperature on the bodies
material_custom(s, conductivity=k, density=rho, specific_heat=c)
thermal_options(s, transient=True, total_time=60.0, time_step=1.0)
temperature(s, bodies(doc)[0], 200.0, initial=True); convection(s, faces_, h, 70.0)
mesh(s); run(s); n = steps(s)                      # n = total_time / time_step
probe(s, "TEMP", pt, step=n)["value"]              # at the end; step=k -> time k * time_step

# THERMAL STRESS in a static study
s = new_study(doc, "ts", results_dir=RES); material_custom(s, E, nu, rho, alpha=1.2e-5)
thermal_load(s, zero_strain=20.0); temperature(s, bodies(doc)[0], 70.0)     # uniform dT = 50
# or: thermal_load(s, source="th", zero_strain=20.0)                         # temperatures of the thermal study "th"
fix(...); mesh(s); run(s)                           # fully held bar: SX = -E alpha dT

# BUCKLING: apply the real load, read the factor
s = new_study(doc, "b", kind="buckling", results_dir=RES); material_custom(s, E, nu, rho)
fix(s, base); force(s, top, (0, 0, -P)); frequency_options(s, modes=2)
mesh(s); run(s); blf = buckling_factors(s)[0]      # critical load = blf * P

# SYMMETRY: solids -> fix(s, cut_face, "symmetry"); shells -> translation normal to the cut plane
# and the two rotations about the in-plane axes (quarter plate in the X-Z plane):
restrain(s, edge_on_x0, d1=0.0, rot=(None, 0.0, 0.0)); restrain(s, edge_on_z0, d3=0.0, rot=(0.0, 0.0, None))
# apply HALF / QUARTER of a load that lies on the cut (a centre force F on a quarter model: F/4);
# pressures and body loads stay as they are. Reactions and strain energy of the model are for the
# modelled fraction: multiply by 2 / 4. Displacements and stresses need no factor.

# CYCLIC SYMMETRY + centrifugal load (45-degree sector of a disk, reference axis "Axis1")
cyclic_symmetry(s, cut1, cut2, "Axis1"); fix(s, back_face, "roller"); centrifugal(s, "Axis1", omega=25.0)
mesh(s); run(s, check=False)
probe(s, "SX", pt, ref="Axis1")                    # radial stress; "SY" tangential (hoop)

# CONNECTORS (multibody part or assembly; give the bodies a 'free' or 'contact' global interaction)
spring(s, faceA, faceB, k_normal=1e6, k_shear=1e6)             # N/m total
elastic_support(s, base_faces, k_normal=1e9)                   # (N/m)/m^2: settlement = pressure / k
c = contact_set(s, f1, f2, "contact"); friction(c, 0.3)
bearing_load(s, hole_faces, "Coordinate System1", fy=-400.0)   # csys Z along the hole axis
```

### 8.3 What the results mean

| Result | Unit | Notes |
|---|---|---|
| Natural frequency | Hz (`hz`), rad/s (`rad_s` = 2 pi f), period s | Depends on stiffness / mass only: sqrt(E/rho). Doubling E -> x 1.414; loads do not change it unless stress stiffening is on (tension raises, compression lowers; at the buckling load f -> 0). |
| Mode shape | normalised | No physical amplitude. Symmetric sections give PAIRS of equal frequencies (two bending planes). |
| Mass participation | fraction 0..1 | Sum over the modes >= 0.8 per direction is the usual criterion for dynamics. |
| Buckling load factor | - | > 1 safe, 0..1 buckles under the applied load, negative = buckles only if the loads are reversed (help: *Buckling Factor of Safety*). Linear buckling is non-conservative. |
| `TEMP` | deg C | Steady state does not depend on rho, c; transient does (diffusivity k / (rho c)). |
| `HFLUXN` (`HFLUXX/Y/Z`) | W/m^2 | Heat flux = -k grad T. `GRADN` (`GRADX/Y/Z`) in K/m. |
| Heat power | W | `heat_power_through`; in steady state the sum over all boundaries is 0. Measured on a pin fin (d10 x 150, base at fixed T): the value through the FIXED-TEMPERATURE face converges slowly from below (9.39 / 9.45 / 9.47 / 9.48 W with a 3 mm mesh and 1 / 0.5 / 0.25 mm controls on that face; exact 9.497) - refine at that face and extrapolate, or integrate h (T - T_amb) over the convection faces from probed temperatures (9.496 W on the 0.5 mm mesh). A convection face that shares an edge with the fixed-temperature face reports part of the input as `'in'`: read its `'out'`, not `'net'`. |
| Transient thermal | - | Time integration is implicit (backward Euler): for a decay rate L = h A / (rho V c) the error after time t is about + L^2 t dt / 2 of the temperature excess (0.5 % at L dt = 0.013 over 60 steps: 69.49 C at dt 2.5 s, 69.39 at 1.25 s, exact 69.27) - halve the step once and extrapolate. Result files: about 0.6 kB per node per saved step (10 k nodes x 60 steps = 360 MB): keep the mesh coarse (3 k nodes gave the same temperature to 0.01 C) and `cleanup_results` after each study. |
| Thermal stress | MPa | Free expansion gives strain alpha dT and NO stress; stress appears only where expansion is prevented. |

### 8.4 Beams and trusses - what the API can and cannot do (measured)

- Structural members of a weldment are beams in a new study automatically (`beams(s)`); `to_beam(s, body)`
  converts an extruded body, then `beam_joints(s)`. Bars whose axes meet are joined.
- **Fixing a beam end**: joints take no fixtures by program (`AddRestraint` / `AddForce3` with selection type
  1 refuse every entity, errors 16-18; `SelectByID2` at a joint hangs SOLIDWORKS). Instead bond the end to a
  solid block that touches its end face, and fix the block (one block per end; embedding the beam did not bond;
  a truss member at a block gave error 24):

  ```python
  k = beam_end_block(doc, end_face)                    # before the study; the face is flush with the beam's end
  s = new_study(doc, "b", results_dir=R, solver=1)     # 1 = direct solver
  to_beam(s, "Boss-Extrude1"); beam_joints(s)
  beam_end_fix(s, k)                                   # block 10 x stiffer than steel, far face fixed
  beam_define(s, E=2e5, nu=0.3, density=7850, yield_strength=250, shear=1)      # LAST material call
  beam_load(s, "Boss-Extrude1", (0, -100, 0))          # total N, or per_length=True: N/m; moment=(0, 0, 50) N.m
  mesh(s, size=20, mesher="standard"); run(s); reactions(s, beam_end_face(s, k))
  ```
  Concentrated end load: a second block (`beam_end_stiff`) + `remote_load(s, beam_end_face(s, k2), end_point,
  force_=, moment=)`. Cantilever (uniform, end force + moment, axial) within 0.3 %, fixed portal frame: thrust and
  corner moment within 0.1 % of the frame formulas. A block 100 x stiffer than steel gave garbage (seen by `run`).
- Which section axis is direction 1 or 2 can change from run to run on a square section: read both moments.
- Point load inside a span: split the bar there, or superpose by hand.
- **Order**: every material call resets the shear factors and the torsional constant, and `material_custom` without
  `bodies=` overwrites the beams' material: `beam_define(..., shear=1, torsion=mm^4)` last. The API property
  `BeamTorsionalConstant` itself is in m^4. `BeamDistForMaxShearStress` cannot be read.
- `beam_joints` finds nothing on imported bodies before `to_beam`. `beam_mesh(s)` for studies of beams only
  (`CreateMesh(0, 0, 0)` fails with error 5); with blocks (mixed) use `mesh(s, size=, mesher="standard")`.
- `run` checks the equilibrium of mixed beam studies, except with gravity (`equilibrium_note`).
- `GetBeamForcesForEntities` returns the elements of ONE beam whatever beam was selected, not always the same
  one: with several beams trust `beam_forces` only after recognising the beam from its values; support reactions
  come from the blocks.
- Alternative: mesh the member as a SOLID (or shell) - a cantilever came out
  within 1.9 % of beam theory with a coarse 2-in mesh (0.03 % from SOLIDWORKS' own solid result) - and use the hand formulas of 8.7 for axial
  force, bending moment, shear and deflection; a truss is statics by hand (method of joints) with
  delta = F L / (A E) per member.
- Beam stresses: axial = P / A, bending = M c / I in each of the two section directions, torsional
  = T c / J, "upper bound axial and bending" (worst case) = |P/A| + |M1 c1 / I1| + |M2 c2 / I2|
  (help: *Beam Stress Components*). Directions 1 and 2 are the section's local axes (*Beam
  Directions*). Trusses carry axial force only; joints are pinned.

### 8.5 Mesh quality and convergence (measured)

- `mesh_quality(s)`: aspect ratio (ideal 1; fine below 5) and Jacobian ratio (1 = straight edges;
  high-quality elements on curved faces get more; the check flags > 40 and negative values).
  Draft elements (4-node tetrahedra / 3-node triangles, linear, constant strain) are too stiff:
  plate with a hole, 8 mm mesh, peak stress 31.4 MPa draft vs 29.5 high quality at the same size,
  32.0 converged.
- `mesh_control(s, entities, size, ratio)` on faces / edges / vertices, then `mesh(s, size=...)`.
  A 0.8 mm control on the hole with an 8 mm global size gave 32.1 MPa with 12 863 nodes - the
  same as a uniform 2 mm mesh with 137 565 nodes.
- `convergence(s, lambda s: result_minmax(s, "SX")["max"], [8, 4, 2], mesher="standard")` ->
  29.46 / 31.99 / 31.98 MPa (change 8.6 %, then 0.06 %): converged when the change is below ~2 %.
- A stress that keeps rising with every refinement is a SINGULARITY (sharp re-entrant corner,
  point load, edge of a fixed face): displacements converge, the stress there does not. Read the
  stress away from it, or add the fillet.
- `adaptive(s, 'p')` with the study's default settings solves (the .OUT file lists the polynomial
  orders; `adaptive_history(s)`), but on a cantilever test the p-adaptive tip deflection was 5 %
  further from theory than the plain high-quality solution, and after changing the p settings
  through the API RunAnalysis returned error 24. `adaptive(s, 'h')` is accepted, but
  `RunAnalysis()` then solves ONCE: no refinement loop runs through the API and the convergence
  graph has no API. Do convergence work with `convergence()` and `mesh_control()`.

### 8.6 Connectors, contact and special loads (measured)

| Item | Status |
|---|---|
| Spring connector (flat faces) | Verified: 100 N / 1e6 N/m = 0.100 mm. `StiffnessType` 0 = TOTAL, 1 = distributed (the reverse of the enum names). |
| Elastic support | Verified: settlement = p / k. Here `StiffnessType` 1 = total, 0 = distributed. |
| Rigid connector | Solves, equilibrium exact. |
| Bearing load | Verified: reaction = applied 400 N. |
| Non-uniform pressure | Verified: integral of p(X) over the face = reaction (800 N). |
| Distributed mass | Verified qualitatively: first frequency drops (5170 -> 636 Hz with 2 kg on a small block). |
| Remote load / mass, gravity, torque | Section 2, verified there. A pure remote MOMENT is now handled by the equilibrium check. |
| Centrifugal, cyclic symmetry | Verified on the rotating disk (table below). |
| Contact set with friction | `friction(c, mu)` sets and reads back; no solved friction case here. |
| Pin connector | Created (`pin`), values read back, `connector_forces` returns numbers - but in a multibody PART with free global contact the model stayed singular (rigid-body motion). Not verified; use on assemblies and check the forces. |
| Bolt connector | Created (`bolt`), values read back (diameters in mm); the solver stopped with "Source surface not defined at Bolt connector" on a multibody part. Not verified. |
| Bearing connector | `AddBearingConnector` refused two coaxial holes (error 4): it needs a real shaft face in a housing. Not verified. |
| Shrink fit | Not tested. |
| 2D simplification (plane stress / strain / axisymmetric) | No API in `cworksapi` (only result-plot members mention it). Model in 3D: plane stress = thin extrusion, axisymmetric = a sector with symmetry / cyclic symmetry. |

The six `AddXxx` methods for pin, spring, bolt, elastic support, bearing load and distributed
mass declare their error argument without the "out" flag in `cosworks.tlb`; called through the
generated wrapper they die with `'tuple' object has no attribute 'InvokeTypes'`. `_add_out()`
in `swx_sim.py` invokes them by name with the flag corrected - use it for any other method that
shows this error.

### 8.7 Hand calculations to check every result

| Case | Formula |
|---|---|
| Cantilever, end load P | deflection P L^3 / (3 E I), slope P L^2 / (2 E I), M_max = P L at the wall |
| Cantilever, end moment M | deflection M L^2 / (2 E I) |
| Cantilever, uniform w | w L^4 / (8 E I), M_max = w L^2 / 2 |
| Simply supported, centre P | P L^3 / (48 E I), M_max = P L / 4 |
| Simply supported, uniform w | 5 w L^4 / (384 E I), M_max = w L^2 / 8 |
| Fixed - fixed, centre P / uniform w | P L^3 / (192 E I) ; w L^4 / (384 E I) |
| Bending / axial / torsion stress | M c / I ; P / A ; T r / J (J = pi d^4 / 32); rectangle I = b h^3 / 12, circle I = pi d^4 / 64 |
| Bar | delta = P L / (A E); thermal: free delta = alpha dT L; fully restrained stress = -E alpha dT (bi-axially: -E alpha dT / (1 - nu)) |
| Beam natural frequency | f_n = (lambda_n^2 / (2 pi L^2)) sqrt(E I / (rho A)); lambda L: cantilever 1.875, 4.694, 7.855; pinned-pinned n pi; fixed-fixed (= free-free) 4.730, 7.853, 10.996; fixed-pinned 3.927, 7.069 |
| Spring-mass | f = (1 / 2 pi) sqrt(k / m); cantilever with tip mass: k = 3 E I / L^3 |
| Axial bar frequency | fixed-free f_n = (2n - 1) / (4 L) sqrt(E / rho) |
| Euler buckling | P_cr = pi^2 E I / (K L)^2; K = 2 fixed-free, 1 pinned-pinned, 0.7 fixed-pinned, 0.5 fixed-fixed; smallest I |
| Plane wall conduction | Q = k A (T1 - T2) / L; resistances in series: L / (k A), 1 / (h A) |
| Cylinder wall | Q = 2 pi k L (T1 - T2) / ln(r2 / r1) |
| Fin, insulated tip | m = sqrt(h P / (k A)); T(x) - T_inf = (T_b - T_inf) cosh(m (L - x)) / cosh(m L); Q = sqrt(h P k A) (T_b - T_inf) tanh(m L) |
| Radiation | q = eps sigma (T^4 - T_amb^4), sigma = 5.670e-8 W/(m^2 K^4), T in KELVIN |
| Lumped transient (Bi = h L_c / k < 0.1) | (T - T_inf) / (T_0 - T_inf) = exp(-h A t / (rho V c)) |
| Rotating solid disk | sigma_r = (3 + nu) / 8 rho w^2 (R^2 - r^2); centre sigma_r = sigma_t = (3 + nu) / 8 rho w^2 R^2 |
| Thin pressure vessel | hoop p r / t, axial p r / (2 t) |
| Stress concentration | sigma_max = K_t sigma_nom (net section). Hole in a wide plate K_t = 3; finite width d / w = 0.2 -> about 2.5; smaller fillet radius -> larger K_t; K_t depends on geometry only, not on material or load size. |

### 8.8 Theory summary (topic of the installed help in italics)

- **Element types.** Solid: tetrahedra, 3 translations per node; draft = 4 nodes (linear), high
  quality = 10 nodes (parabolic). Shell: triangles, 6 degrees of freedom per node (3 translations
  + 3 rotations); draft 3 nodes, high 6; thin (Kirchhoff) when span / thickness > 20, else thick
  (shear-deformable) (*Shell Mesh*, *Modeling Shell Problems*). Beam: 2 nodes, 6 degrees of
  freedom per node, any section, carries axial, shear, bending and torsion; truss: axial only
  (*Beams and Trusses*). Use solids for bulky parts, shells for sheet metal / thin walls, beams for
  slender members (length / largest section dimension > about 10), mixed mesh when the model has
  several kinds; rotations exist only on shell and beam nodes, so a solid cannot take a moment at
  a node and a symmetry / fixed condition on a solid involves translations only.
- **h versus p adaptivity** (*Adaptive Methods*): both are based on error estimation and exist
  for STATIC studies. h refines the mesh (smaller elements) where the error is high; p keeps the
  mesh and raises the polynomial order of the elements (up to 5) where needed ("selective
  adaptive p-method"), solid elements only; loops stop when the global criterion converges (total
  strain energy, RMS displacement or RMS von Mises stress), all local errors converge, or the
  maximum number of loops is reached. The convergence graph is produced by adaptive studies.
- **Convergence and singularities.** Refining must change the result less and less;
  displacements converge first, stresses later. Strain energy rises towards the exact value as
  the mesh is refined (a displacement-based model is too stiff). Stress at a sharp re-entrant
  corner, a point load or a point support is unbounded: it grows with every refinement and is not
  a result. Mesh controls refine locally; the growth ratio keeps the transition smooth.
- **Symmetry** (*Symmetry*, *Symmetry Restraint for Solid Models*, *Symmetry Restraints for Shell
  Models*, *Cyclic Symmetry*): geometry, material, loads AND fixtures must all be symmetric. On
  the cut: no translation normal to it; shells also no rotation about the axes lying in the cut
  plane. Not valid for frequency / buckling when anti-symmetric modes matter (a half model loses
  them). Cyclic symmetry: two cut faces of equal shape and an axis, 360 / angle an integer, static
  and non-linear studies only.
- **Rigid-body modes** (*Rigid Body Modes*, *Preventing Rigid Body Motion*, *Use Soft Spring to
  Stabilize Model*): an unrestrained body has 6 (3 translations + 3 rotations) at 0 Hz; the
  frequency solver finds them in addition to the flexible modes requested. A static study needs
  all 6 removed (fixtures, or soft springs / inertial relief for self-equilibrated loads); a
  singular-matrix / "large displacement" message usually means one is left.
- **Frequency** (*Frequency Analysis*, *Required Input for Frequency Analysis*): needs E, nu and
  density, no loads. Resonance when a forcing frequency meets a natural one. Adding mass lowers
  frequencies, adding stiffness (supports, thickness in bending) raises them.
- **Buckling** (*Linearized Buckling Analysis*, *Buckling Factor of Safety*): critical load =
  factor x applied load; only the lowest positive factor matters; slender members in compression.
- **Thermal** (*Thermal Analysis*, *Output of Thermal Analysis*): conduction (k), convection (h,
  bulk temperature), radiation (emissivity, view factor, Kelvin). Steady state needs only k;
  transient adds density and specific heat, an initial temperature, total time and time step.
  A thermal study's temperatures can load a static study (*Flow/Thermal Effects*); the strain is
  alpha (T - T_zero-strain).
- **Mesh quality** (*Mesh Quality Checks*): aspect ratio (1 is ideal; most elements below 5) and
  Jacobian ratio (1 for straight-edged elements; mid-side nodes on curved boundaries distort
  parabolic elements; ratios up to 40 are accepted, negative = failed element). Curvature-based
  meshers put more elements on curved faces; draft quality is for quick checks only.
- **Contact / interaction types** (*Contact*, *Bonded Contact*, *Free Contact*): bonded (as if
  welded), contact = no penetration (surfaces may separate and slide; friction optional;
  non-linear, solved iteratively), free (bodies may pass through each other), shrink fit
  (interference resolved to contact pressure), virtual wall. Local sets override component
  interactions, which override the global one. Compatible mesh = shared nodes on the interface.
- **Connector types** (*Summary of Connectors*): spring (normal / shear stiffness, total or
  distributed, optional preload; compression-only / tension-only variants), pin (coaxial
  cylindrical faces; retaining ring = no relative axial translation, key = no relative rotation),
  bolt (head and nut edges, shank diameter, material, preload as axial force or torque with a
  friction factor; needs no-penetration contact between the clamped parts), rigid (faces of
  different bodies keep their relative position), bearing (shaft face in a housing; rigid or
  flexible, self-aligning), elastic support (spring foundation on faces), link (rigid bar between
  two points, pinned ends), spot weld, edge weld. A bearing LOAD is not a connector: it is a
  sinusoidal / parabolic pressure on the loaded half of a cylindrical face.

### 8.9 Verification against SOLIDWORKS' documented problems

Built from the bare geometry with the helpers above (new study each time) and compared with the
verification problems of the installed Simulation help (section 5). The statements and values are in
that help; only the differences are listed here (0 = below 0.005 %).

| Problem in the help | Quantity | Difference from the help's SOLIDWORKS value | Difference from the help's theory value |
|---|---|---|---|
| Frequency_7 cantilever, solid | f1, f2 | -0.80 %; -0.79 % | +0.29 %; -0.30 % |
| Frequency_13 long bar, solid | f1, f3, f5 | +0.03 %; 0; 0 | -0.22 %; -1.16 %; -1.41 % |
| Frequency_14 ring, 3 rigid modes | modes 4, 6, 8 | 0; 0; 0 | +0.76 %; +0.79 %; +0.85 % |
| Frequency_2 plate, shell | f1 | +0.01 % | -0.04 % |
| Thermal_8 fin | tip temperature (F) | 0 | 0 |
| Thermal_10 rod with radiation | end temperature (C); heat | 0; +0.01 % | -0.01 %; +0.01 % |
| Thermal_3 transient cylinder | temperature (C) at 60 s | +0.02 % | +0.92 % |
| Thermal_7 transient slab, shell | temperature (C); flux | +0.02 %; -0.01 % | -0.26 %; +0.41 % |
| Static_16 cantilever, solid | tip deflection | -0.04 % | +1.82 % |
| Static_17 thermal expansion | UZ | 0 | 0 |
| Static_1 quarter plate, shell + symmetry | centre deflection (point load; pressure) | +0.01 %; 0 | +0.03 %; +0.06 % |
| Static_18 rotating disk, sector | radial, tangential stress | +1.25 %; +0.35 % | +0.40 %; +0.17 % |
| Buckling_3 column | load factor | 0 | -0.03 % |
