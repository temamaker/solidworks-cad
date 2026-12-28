# SOLIDWORKS Flow Simulation (CFD) — `swx_flow.py`

For: internal / external projects of any kind (gas, liquid, conduction in solids, gravity, radiation, rotation,
transient, 2D), boundary conditions, fans, porous media, heat sources, every kind of goal, mesh level, running the
solver, goal values, field / point values, parameter tables and plot pictures. Verified on Flow Simulation 2025 SP5 (licensed,
not demo). Tests: `tests/test_flow.py` (31 checks, about 10 minutes, some 16 small solves).

```python
from swx import *
from swx_flow import *
flag = flow_startup()               # remember the add-in's start-up flag (SOLIDWORKS must be CLOSED here)
F = flow_start()                    # starts SOLIDWORKS WITH the add-in (or attaches to one that has it)
doc = flow_open(copy_of_model)      # open_doc + answers Flow's question boxes
pr = project("Re 100")              # activate a stored project  (project_names() lists them)
r = solve(pr)                       # mesh + run, blocking; refuses under 1.2 GB free disk
g = goals(pr)                       # {name: value, av, min, max, delta, criteria, converged, history}
clean_results(pr)                   # results are 2-40 MB per run: delete them when the numbers are read
... quit_sw(); flow_startup(flag)   # put the start-up flag back AFTER SOLIDWORKS has closed
```

## Work without showing anything on the user's screen

`python hidden_desktop.py [-t SECONDS] script.py` runs a script, and the SOLIDWORKS it starts, on a Windows desktop that
is never displayed: no splash, window, dialog, mouse or key. Everything in this module works there (solver, pictures).
SOLIDWORKS must be closed before the first script and stays open there; start EVERY following script the same way.
`python hidden_desktop.py --dialogs [OK]` lists the message boxes waiting there (and presses a button).
SOLIDWORKS grows by several GB of page file in an hour of solves: when free disk falls, `quit_sw()` and start again.

## How the API is reached (read once)

- **Do not `LoadAddIn` it.** `ISldWorks.LoadAddIn(binCFW\FW03.dll)` into a running session crashes inside
  FW03.dll (access violation; SOLIDWORKS survives, add-in not loaded). The supported route is the Flow API:
  `NIKCommonApi2.BaseApiObject` → `LoadProductAPI2("Flow Simulation", "2025")` → `RunProduct2(SLDWORKS.exe,
  binCFW)`, which starts SOLIDWORKS with the add-in; `Attach2RunningObject2(pid)` attaches later.
  `flow_start()` does this and raises if SOLIDWORKS runs without the add-in (then `quit_sw()` first).
  **RunProduct2 sets the add-in's start-up flag to 1** (`HKCU\Software\SolidWorks\AddInsStartup\{D08D09B9-…}`):
  `flow_startup()` before, `flow_startup(flag)` after `quit_sw()`.
- Three layers. NIKCommonApi2 (`Project.p`, help `Flow Simulation\lang\english\CFWAPI.chm`) and the add-in's own
  `sw.GetAddInObject("FloWorks.App").GetAPI()` (`Project.h`) are plain late binding. The rich object model
  `EFDApi.tlb` (project settings, all features, plots) is `efd()`: the loaded add-in publishes it in the Running
  Object Table. It needs its type library registered for the user: `efd()` does that by itself (HKCU only);
  `efd_unregister()` removes it. For something without a helper: `efd_features(pr)`, `efd_feature(pr, name, "IFan")`,
  `efd_params(f)`, `EF("efdFanType")`; `settings_xml(pr)` = every setting of the project as Flow stores it.
- Units: **SI everywhere** (m, m/s, Pa, K, kg/s, m³/s, N, W) whatever the project's unit system; coordinates in
  metres in model axes. Only face objects come from `swx` (mm).
- Enum names: `flow_enums()`; shortcuts `PT` (parameter), `BC`, `GP` (goal parameter), `MK` (field marker).
- Question boxes block the COM call. `flow_open` / `project` / `delete_project` answer them through
  `dialog_guard`; `flow_dialogs()` lists open ones (their text is a task dialog: buttons only).
  - "the model was modified. Do you want to reset mesh settings?" → **No** (keeps the stored, often manual, mesh).
  - "Project has some substances which are missing in the Engineering database … Add All / Cancel" → Cancel is
    pressed. The project then opens and reads but **`solve` refuses** (returns at once; the helper raises).
    "Add All" writes user items into the Engineering Database: a persistent change, do it only with the user's
    agreement (validation models 14 Heat conduction and 19 Porous screen need it).

## What can be done by program

| Task | Helper | Notes |
|---|---|---|
| Create a project | `new_project(name, **settings)` | without settings: internal, water, SI, adiabatic walls, 293.2 K, 101325 Pa, level 3, domain = fluid volume (with `conduction=True` = whole model). Settings: those of the next row. External needs `domain_box=` (m). `rotation="global", omega=, axis="X"/"Y"/"Z"`: the axis only at creation. External: `symmetry=("ymin", "zmin")`, also only at creation: put that side of `domain_box` on the plane; forces and flows are then those of the half (`symmetry_sides(pr)` reads back). Not with `flow2d=` (which is itself two symmetry sides): `symmetry=("ymin", "zmin", "zmax")`. `template=` takes any `.fwp`. |
| Project settings | `project_settings(pr, analysis=, fluid=, conduction=, solid=, fluid_flow=, gravity=, transient=, time_step=, rotation=, omega=, radiation=, flow=, flow2d=, velocity=, temperature=, pressure=, solid_temperature=, wall=, wall_value=, fluid_temperature=, roughness=, units=, domain_box=, exclude_cavities=)`, `read_settings(pr)` | what the Wizard sets; only what is given changes. Conduction in solids only: `conduction=True, fluid_flow=False`, analysis internal. Closed cavity without openings: `exclude_cavities=False`. `wall=` = outer walls when conduction is on. |
| Domain | `domain(pr, …)`, `model_domain(pr)` | An internal project WITH conduction needs the whole model as its domain (what the interface does); the API's own reset keeps only the fluid volume, which cuts off outer walls and falsifies solid temperatures (about 8 % of the rise in one heater). `project_settings(conduction=True)` and `rebuild_project(reset_domain=True)` correct it: check `project_info(pr)["domain"]` against `bbox(doc)` in projects made otherwise. |
| Mixtures | `new_project(…, fluid=["Methane", "Nitrogen"])`, `concentrations(pr, "IN1", Methane=0.3, Nitrogen=0.7)` | MASS fractions, sum 1, at every inlet; without a name = initial / ambient. Results: `result_parameters(pr, "fraction")` lists "Mass Fraction of …" and "Volume Fraction of …": not the same number. |
| Database names | `edb("gas" / "liquid" / "solid" / "fan" / "porous" / "surface" / "contact" / "units", "text")` | read only. |
| Bodies as fluid / solid (in assemblies the body name is "Component-1/Body") | `enable_body(pr, False, body=)`, `add_solid_material(pr, "Alumina (96%)", body=)` | a switched-off body is fluid space (Component Control). |
| Projects of a model | `project_names()`, `project(name)`, `clone_project(src, new, new_config=)`, `delete_project(name)` | activating switches the model configuration; re-query faces after. Delete only a non-active project. |
| Settings | `project_info`, `initial_conditions(pr, Temperature=…, VelocityAlongXdirection=…)`, `pr.p.EnableHeatTransferInSolids = True`, `pr.p.EnableGravitation` | free-stream velocity of an external analysis = the initial velocity. |
| Lids | none in the Flow API | model each lid as a separate body (`extrude(..., merge=False)`) or component; apply openings to its INNER face. |
| Boundary conditions | `add_bc(pr, kind, face, name=, **values)`, `set_feature(pr, name, Velocity=…)`, `flow_features(pr)` (= `features(pr)`; with a document `features` / `feature` stay the ones of `swx`) | kinds: InletVelocity, InletMassFlow, InletVolumetricFlow, Outlet…, StaticPressure, TotalPressure, EnvironmentPressure, RealWall, IdealWall. `developed=True` (or `developed_inlet(pr, name, on)`) = "Fully developed flow" of an inlet: splits between outlets and pressure drops depend on it strongly (tens of percent in a branched pipe). A profile / table value (dependency) reads as 0 and cannot be written. |
| Walls | `add_wall(pr, faces, temperature= / roughness= / omega=, axis= / stator=True)`, `htc=` with `temperature=` and `fluid_temperature=` | wetted faces only. htc gives q = h (Tw − Tref). |
| Goals | `add_surface_goal(pr, "StaticPressure", face, "av")`, `add_volume_goal(pr, "SolidTemperature", body=…)`, `add_global_goal(pr, "XForce")`, `add_point_goal(pr, "StaticPressure", x, y, z)` (m), `add_equation_goal(pr, "dp", "{p in}-{p out}")` | calc av / bulk / min / max. Flow rates and forces are integrals. `convergence=False` / `goal_convergence(pr, name, on)`: watch a value without letting it decide when the run stops. Equation: goal names in braces, SI numbers. |
| Fans | `add_fan(pr, curve, faces, kind="inlet" / "outlet" / "internal", outlet_faces=)`, `fan_curve(name)` | lid inner face, or `faces` = intake and `outlet_faces` of a body for an internal fan. Works at: outlet static − intake total pressure = curve (checked ≤ 0.5 %). |
| Porous medium | `add_porous(pr, medium, body=)` | database media only. Law in `settings_xml`; "Isotropic" is Δp = 200 s⁻¹ · ṁ · L / A (1.4 % at level 5, −11 % at level 3: give the body several cells). |
| Rotation | `rotation="global"` + `stator=True` walls; `rotation="mixing"` or `"sliding"` + `add_rotating_region(pr, omega, body=)` | region body = a body of revolution around the rotor (the helper switches it off as a solid). The sign of omega follows the body's own axis: check the swirl direction. Sliding needs `transient=`. Couette torque: global 1 %, sliding 5 %, mixing (averaging) 20–27 % off because its interface sits in the shear layer; mixing on a fan / impeller was not checked. In water such spin-up runs stop long before they are converged: compare with a run of `calc_options(max_iterations=800, max_travels=1e6, goals_convergence=False, refinement=False)`. |
| Contact resistance | `add_contact_resistance(pr, faces, resistance=m²K/W)` or `(solid=, thickness=)` | reads 6–9 % low at level 4–5. |
| Radiation | `radiation=True` | all surfaces black (within 0.1 % of σA(T₁⁴−T₂⁴)); read "Net Radiant Flux" with `surface_parameters`: HeatTransferRate goals do not contain it. |
| Heat sources | `add_surface_source(pr, faces, HeatGenerationRate=W)` or `(…, SpecificSurfaceHeatGenerationRate=W/m²)`, `add_volume_source` | the rate is the TOTAL over all faces given; a flux acts on the wetted area only (a wall face that runs on under a lid counts only where it touches fluid). The source type is set to match the value. Both solved and checked by Q = ṁ·c_p·ΔT against a `add_surface_goal(pr, "Temperature", outlet, "bulk")` goal (within 0.4 % at level 3). Replace a source: `delete_flow_feature` + add. |
| Local mesh | `add_local_mesh(pr, faces=…, FluidSolidBoundaryCellsRefinementLevel=3, AdjustEquidistantRefinement=True, EquidistantRefinementNumberOfShells=1, EquidistantRefinementLevel=2, EquidistantRefinementOffsetDistance1=0.004)` | shell (m) of fine cells around a body: the way to do external flow. Sphere Re 100 (C_D 1.09, Nu 6.6–7.3): level 5 alone 346 000 cells, 251 s, C_D 0.99, Nu 6.0; level 3 + this 166 000 cells, 101 s, C_D 1.11, Nu 6.9. |
| Mesh | `mesh_level(pr, 1..7, gap=)` | automatic initial mesh level and minimum gap. Manual basic mesh (cell counts, control planes) and solution-adaptive refinement settings: UI. |
| Stop criteria | `calc_options(pr, max_iterations=, max_travels=, goals_convergence=, refinement=)` | Default: goal convergence or 4 travels. WITHOUT goals Flow uses internal criteria and stops too, mostly after 1.6–2 travels: flow values are within about 1 % then, solid temperatures are not settled (about 8 % of the rise above ambient still to go in one case). |
| Run | `solve(pr, mesh=True, new=True, timeout=900, full=False)` → ok, seconds, cells, iterations, travels, stop (why it ended), attempts, result_mb | `full=True` = run to the travels limit; use it for solid temperatures and to judge the default stop. `solver_info(pr)` = the solver's own summary. blocking; a watchdog ends only the solver processes this call started. `mesh_only(pr)`. The solver sometimes dies at its start without a message (seen in 3 of 8 identical transient runs); that case is repeated by itself, up to 8 times (`attempts`). |
| Goal values | `goals(pr)`, `goal(pr, name)`, `iterations(pr)` | every goal stored in the project, incl. global / equation goals. |
| Field | `field_minmax(pr, "Velocity")` → min, max, where; `point_value(pr, "Pressure", x, y, z)`; `line_values` | markers: Pressure, TotalPressure, DynamicPressure, Velocity, X_velocity…, Temperature, Temperature_fluid / _solid, Density, Laminar_Viscosity, Mach_Number, Tau (shear stress), HeatTransferCoef … |
| Tables | `surface_parameters(pr, ["Pressure"], faces)`, `volume_parameters(pr, …, body=)`, `result_parameters(pr, "text")` | min / max / average / bulk average on any selection AFTER the run. Integrals (flow rate, force, heat rate) need a goal before the run. |
| Pictures | `cut_plot(pr, "Velocity", "YZ", pos_mm, "a.png", vectors=, limits=)`, `surface_plot(pr, "Pressure", faces, "b.png")` | with legend; LOOK at the PNG. `limits=` does not change the legend range. |
| Stored plots | `export_stored_plots(pr)` + `read_xls` | Batch Results Processing writes stored XY plots / parameter tables to .xls in the results folder. |
| Disk | `free_gb()`, `folder_mb()`, `clean_results(pr)` | results live in a numbered folder next to the model (`pr.folder`). |

**Not by program** (accepted without effect, or no way found): translating wall; outer-wall condition on single faces
(use the default `wall=`, or a thin body held at a temperature with `add_volume_source(Temperature=)`); surface heat
source on a face that touches no fluid (use a thin body); emissivity per face; periodic domain sides, changing the symmetry sides of an existing project, and new
database items (a stored project keeps them: `clone_project`). Not tried: flow trajectories, manual basic mesh, reports.

## Where each number is read

- **Pressure drop**: surface goals "Av Static Pressure" (or Total Pressure for a loss coefficient) on the inlet
  and outlet lids, defined BEFORE the run; Δp = difference of the two `goal()` values. Without goals:
  `point_value` on the axis at two stations (this is how the developed gradient is taken).
- **Max velocity / temperature**: `field_minmax` (whole domain, with location) or a goal with calc "max".
- **Flow rate**: surface goal MassFlow / VolumeFlow on an opening (the sign depends on the face normal: take `abs`).
- **Force / drag**: surface goal XForce … on the body's faces (or a stored global goal "GG Force (X)");
  C_D = F / (½ ρ U² · D · L) with L = the domain thickness in a 2D run.
- **Convergence**: `goals()[name]`: `delta` (max − min over the analysis interval) ≤ `criteria` ⇒ `converged`;
  `progress` 100 %. The run stops when every goal used for convergence control has converged, or at the travels /
  iterations limit — check `converged`, not only that the solver finished (Technical Reference, "Calculation
  Control Options", p. 149–150).
- `value` is the last iteration, `av` the average over the analysis interval — the Goals table shows both;
  when the "averaged value" is asked for, that is `av`.
- `point_value` uses a result handler loaded into the Python process (`BaseApiObject.LoadFDAResultFile`): the
  project's own `LoadResults()` evaluator answers 0.0 for everything. `field_minmax` and `goals` come from the add-in.

## Mesh level — what depends on it (measured)

Laminar pipe (bore 10 mm, 200 mm long, water, 0.01 m/s; theory dP/dx = 32 μ u / D² = 3.2016 Pa/m, u_max = 2 u):

| Level | Cells | Time | Results | dP/dx error | u_max error |
|---|---|---|---|---|---|
| 3 | 11 584 | 8 s | 4.7 MB | −1.2 % (measured at 0.02 m/s) | −15 % |
| 4 | 27 536 | 18 s | 10 MB | −3.5 % | −8 % |
| 5 | 73 048 | 43 s | 26 MB | −1.5 % | −3.6 % |

Integral quantities (pressure drop, flow rate, loss coefficient) are good to a few percent at level 3–5; local
extremes (peak velocity) need level 5+ or a 2D / symmetry model. Flow rate through an opening is exact to 0.5 %.
The validation models use manual meshes in 2D / with symmetry planes: 2 600–100 000 cells, 9–120 s.

## CFD concepts (page numbers: the installed Tutorial.pdf / technicalreference.pdf)

- **Internal vs external** (Tutorial p. 25): internal = flow bounded by the model's walls (pipes, valves,
  enclosures); every opening must be closed with a **lid** so the fluid volume is watertight (Tutorial p. 69);
  external = flow around the model, the computational domain is a box around it and its faces carry the ambient
  conditions. "Exclude cavities without flow conditions" drops closed pockets from an internal analysis.
- **Lids**: solid bodies / components that close openings; boundary conditions go on the lid face that touches
  the fluid. Lids take part in heat conduction unless given an insulator material or disabled.
- **Boundary conditions**: flow openings (inlet / outlet mass flow, volume flow, velocity, Mach), pressure
  openings (static pressure, total pressure, **environment pressure** = total pressure for inflow and static for
  outflow — the usual outlet to atmosphere), walls (real wall with temperature / heat transfer coefficient /
  roughness / motion; ideal wall = frictionless adiabatic, used as a symmetry plane). A well-posed internal
  problem has at least one pressure opening or a consistent set of flow rates; the usual pairing is flow rate
  at the inlet + pressure at the outlet.
- **Goals** (Tutorial p. 92; Technical Reference p. 148–150): global (whole domain), surface (faces), volume
  (bodies), point, equation (formula of other goals, e.g. pressure drop or drag coefficient). They are convergence
  criteria and result monitors: the solver stops when their dispersion over the analysis interval is below the
  criterion. A value needed from the run should be a goal before the run.
- **Travel**: one pass of the flow through the domain; the default finish condition is goals convergence with a
  maximum of 4 travels.
- **Mesh**: Cartesian cells cut by the geometry (fluid, solid, partial cells). Global mesh level 1–7 and minimum
  gap size (the smallest passage that must be resolved); local mesh on a face / body / region refines fluid,
  solid or boundary cells, channels and curvature; solution-adaptive refinement splits cells during the run.
  A result should be checked at two levels: in a branched pipe with fast air the pressure drop at level 4 was 20 % below level 3.
- **Heat**: "Conduction" (heat conduction in solids) on = conjugate heat transfer, solids need materials; off =
  walls are adiabatic or have a set temperature / heat flux. Heat sources: surface (W or W/m²), volume (W, W/m³,
  temperature).
- **Fans / porous media**: a fan is a lid face (or internal face) with a fan curve from the Engineering Database;
  a porous medium is a body with a resistance law (k = −grad P / (ρ V), e.g. k = (A·V + B)/ρ — validations.pdf
  p. 116) treated as a distributed drag, and its component is disabled as a solid in Component Control.
- **Result features**: cut plots (section contours / vectors), surface plots, flow trajectories, XY plots along a
  sketch, surface parameters (min / max / average / bulk average, integrals such as force and flow rate on
  selected faces), volume and point parameters, goal plots, report.
- **Hand formulas**: Re = ρ U D / μ; laminar pipe Δp = 32 μ U L / D² (f = 64/Re), u_max = 2 U; plates 2h apart:
  dP/dx = 3 μ U / h², u_max = 1.5 U; turbulent smooth pipe f = 0.316 / Re^0.25 (Blasius); sudden expansion
  ζ = (1 − A₀/A₁)² of the inlet dynamic head; loss coefficient ζ = ΔP_total / (½ ρ U²); entrance length ≈ 0.06 Re D
  laminar; water at 293.2 K: ρ = 997.56 kg/m³, μ = 1.0005·10⁻³ Pa·s (Flow's database values).

## Dead ends (do not retry)

- Point goal "out of valid region" with correct coordinates: happens in a SOLIDWORKS session that has worked on an
  external project before (cause not found). Save, `quit_sw()`, `flow_start()`, repeat: verified; or `point_value` after
  the run. Otherwise the point is not in the fluid, or the project has no openings yet.
- One script that builds several models: if a solve is refused without a message although the settings read back right,
  run the same steps in a new Python process (worked every time; SOLIDWORKS can stay open).
- `SetComputationalDomain` with 12-element arrays (as if to pass side types) corrupts the session.
- The solver summary's "High Mach number flow: On" says nothing about the project setting.
- `LoadAddIn(FW03.dll)` (crash); `EFDApiSrv` launcher (use `efd()`); `FloWorks.App.GetNGPInterface()` (None).
- EFD: string arrays need `_bstrs()` ("Memory is locked"); database collections count from 1; `put_DefaultSolidAxis` does
  not turn the rotation axis; contact resistance types in m²K/W make the solver refuse; a template saved from a project
  with switched-off components blocks the solve on another model ("components … are lost").
- `FDAProject.LoadResults().CreateParametersEvaluatorAtPoint` → always 0.0. Use `point_value`.
- `ITopologyBasedFeature.UpdateReferenciesFromSelection` with reference type 1–3 takes nothing; type 0 works.
- `ModelConfiguration.RemoveProject` returns False; `IDocumentApi.DeleteProject` works (with its Confirm box).
- Deleting a results folder while the model is open leaves `<n>.fbd` and `<n>.geom` (locked, 0.1 MB).
- `mesh_level` reads None on a project with a manual mesh (it has no automatic level).

## Checks before reporting a number

1. `solve()["ok"]`, and the goal you report has `converged` True (or say it stopped on travels / iterations).
2. Several outlets: which one is "A", "B", "C" is decided by a labelled snapshot in the view of the drawing, not by
   coordinates alone; swapped names look perfectly plausible.
3. Mass balance: inlet and outlet flow goals agree; pressure at the pressure opening equals the set value.
4. Reynolds number computed by hand: laminar / turbulent as expected; compare with the hand formula above
   where one exists (straight pipe, plates, expansion).
5. Repeat one level finer when the accuracy needed is tighter than the mesh sensitivity in the table.
6. `clean_results`, free disk checked; after `quit_sw()` the start-up flag restored (`flow_startup(flag)`).
