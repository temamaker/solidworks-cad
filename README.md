![solidworks-cad: a professional-level SOLIDWORKS tool for Claude](docs/banner.png)

Give Claude a drawing, a part or a question. It works in your own SOLIDWORKS, builds real, editable
features, measures the result and checks its own work.

**Professional-level SOLIDWORKS tool.** It has passed generated practice exams similar to CSWP, CSWPA Sheet
Metal, Weldments, Surfacing, Mold Making and Drawing Tools, and the Simulation, Flow and CAM exams
([scores](#results)). It holds no official certification and is not affiliated with Dassault Systemes.

## See it work

**A pump housing, feature by feature**

![A pump housing with a spiral volute built in 44 features, then sectioned and turned](docs/build.gif)

44 features, no rebuild errors, 165 s of modelling. The GIF shows one frame per feature, then two sections
and a turn. An independent count of the volume in plain Python agrees within 0.2 %.

**A stress study**

![Von Mises stress on a loaded arm bracket with the deformation animated](docs/simulation.gif)

A steel bracket with 12 kN on the eye, 81 982 nodes, meshed and solved in 18 s. Bending stress at mid-arm:
56.3 MPa, against 56.4 MPa by hand. Peak 112 MPa, safety factor 3.1. Deformation is drawn up to 120 times
its real size.

**Air around a car**

![Air speed around a simple car shape, on the centre plane and on a moving cross-section](docs/flow.gif)

Air at 30 m/s, about 137 000 cells, solved in 6 minutes. This is one steady solution with a moving section.
The drag coefficient came out at about 0.42; treat it as an estimate, because no finer mesh was run.

**Toolpaths for a milled plate**

![Nine milling and drilling operations with their toolpaths](docs/cam.gif)

4 features recognised, 9 operations planned and their toolpaths generated in 41 s, including modelling the
part. Estimated machining time: 12.2 minutes.

*Every picture was exported by SOLIDWORKS 2025 from our own designs. The feature list and the caption lines
were added from the run logs. None of the GIFs plays in real time.*

## Install

### Easiest: let Claude do it

On a Windows PC with SOLIDWORKS and Python 3 installed, open Claude Code and paste:

```text
Install the solidworks-cad skill from https://github.com/temamaker/solidworks-cad
Clone it to ~/.claude/skills/solidworks-cad, install the Python packages its README lists, and check
that SOLIDWORKS is installed. Then use the skill to model a 40 mm cube with a 20 mm through hole and
tell me its volume.
```

The volume should be about 51 434 mm³. If Claude cannot find the skill, restart Claude Code and ask again.

### By hand

```powershell
git clone https://github.com/temamaker/solidworks-cad "$HOME\.claude\skills\solidworks-cad"
pip install pywin32 Pillow numpy openpyxl xlrd
```

The first API help lookup unpacks the help that ships with SOLIDWORKS into `%LOCALAPPDATA%\swx\apidocs`
(about a minute, about 400 MB).

### Requirements

- Windows with SOLIDWORKS installed and licensed (developed on SOLIDWORKS 2025).
- Python 3 with `pywin32` and `Pillow`; also `numpy` for simulation and for coped weldment members,
  and `openpyxl` / `xlrd` to read result tables exported by Flow Simulation.
- The matching add-in and licence for the simulation, CAM and Flow Simulation modules, and
  SOLIDWORKS MBD for 3D Views, 3D PDF and STEP 242. Sheet-metal gauge tables need Excel.

## What you can ask for

- "Model this part from the drawing and give me its mass."
- "Add a configuration with a 12 mm wall and tell me how the centre of mass moves."
- "Mate these components and check for interference."
- "Fix this face, put 2 kN on that one, and show me where the stress peaks."
- "How much pressure does this manifold lose at 2 m/s?"
- "Generate the toolpaths for this plate and estimate the machining time."

It covers parts, configurations, equations and assemblies, plus sheet metal, weldments, drawings, mold
tools, surfacing, MBD, simulation (FEA), Flow Simulation (CFD) and CAM. Claude loads a topic only when the
task needs it.

## Results

![Practice exam scores: Weldments, Drawing Tools, Mold Making and Simulation Professional 100 %, CSWP and Simulation Associate 97 %, CAM 92 %, Sheet Metal 86 %, Surfacing and Flow 77 %](docs/exams.png)

The library also has about 800 automated checks that run in SOLIDWORKS, mostly against closed-form values.

![Six parts modelled by the agent from dimensioned practice drawings](docs/gallery.png)

*Parts built from dimensioned drawings. Top: revolved cup with ported flange, elbow with angled ported arms,
twin-cylinder hinge body. Bottom: drafted and shelled box with ribs, a four-configuration bracket driven by
equations, a C-channel with an equation-driven hole pattern.*

### Practice problems

The skill was tested on practice problems. An agent received each problem as a drawing plus text,
without the answer, built or edited the model in SOLIDWORKS, and reported the requested mass,
volume or centre of mass. An answer within 1 % of the published one counts as correct.

![Share of practice problems solved correctly, by set and by kind of task](docs/results.png)

| Practice set | Correct |
|---|---|
| Set 1: parts, configurations and edits, assemblies | 90 % |
| Set 2: held-out problems, fresh agent using only this skill | 100 % |
| Set 3: part modelling | 100 % |
| Set 4: parts, edits of provided parts, assembly | 97 % |
| **All** | **96 %** |

| Kind of task | Correct |
|---|---|
| Parts from drawings | 100 % |
| Edits and configurations | 100 % |
| Assemblies | 88 % |

The one miss in set 4 was an interference volume in a robotic-arm assembly; the cause has not
been found (a rebuild with real mates gives a value 0.1 % away from the one entered, so the
expected value must rest on something else).

Set 2 in detail:

| Problem | Type | Error vs published answer |
|---|---|---|
| Elbow with angled ported arms | part from drawing | +0.30 % |
| Same part, arms re-oriented, port added | modification | -0.002 % |
| Twin-cylinder hinge body (7 views) | part from drawing | 0 |
| Drafted, shelled box with ribs | part from drawing | -0.09 % |
| Nine fillets under global variables | edit provided part | 0 |
| C-channel, equations, 4 configurations | configurations | 0 |
| Perforated strip, equation-driven pattern | configurations | 0 |
| Four assembly questions (centre of mass, move-until-collision) | assemblies | 0 on all coordinates |

Set 1 notes:

- Parts: all correct; two answers off by 0.02 % and 0.13 %, the other four exact.
- Configurations and edits: all match.
- Assemblies: the two misses are one linkage problem whose published answer depends on
  component placements the drawing does not dimension; the agent's pose matches the problem's
  own picture. One further answer was 0.27 % off because a groove is labelled 2 mm but drawn
  1.5 mm; the alternative the agent reported matches exactly.

## Limitations

- **Assemblies are the weak spot.** In the practice problems, all three wrong answers are assembly questions: two from a
  linkage whose published answer depends on placements the drawing does not give, one
  interference volume. Results that depend on an exact pose (interference volumes, contact
  angles) are far more sensitive than a mass or a centre of mass and deserve a second check.
- **Small sample, narrow range.** The practice problems are about 70 questions from one family. Good results here do
  not say how it behaves on your drawings.
- **One attempt per practice exam.** The scores are single runs, not averages. Surfacing, Flow Simulation
  and Sheet Metal scored lowest, so check those results most carefully. For one of the wrong Flow answers
  the cause is still unknown.
- **Still not tested at all:** large assemblies and PDM.
- **Main limits per module** (each module document lists the rest, with workarounds):
  - *Sheet metal:* jogs and hems narrower than their edge are built from other features; no helpers
    for lofted bends, swept flanges, vents, tab and slot, or flanges on curved edges.
  - *Weldments:* the API cannot make coped cuts against round members or three-member mitre corners;
    helpers cut the same geometry, so the tree and some cut-list values differ from a hand-made
    frame. Weld beads are untested.
  - *Drawings:* hole, revision and weld tables, layers, sheet-format editing and GD&T symbols are
    not covered; switching the type of an existing BOM is not possible, only inserting a new one.
  - *Simulation:* beam joints take no fixtures or loads by script, so beam ends are held and loaded through a
    bonded block; adaptive meshing does not run its refinement loop; non-linear, dynamic, fatigue,
    drop-test and 2D studies are not implemented; pin, bolt and bearing connectors are created but not verified.
  - *Mould tools:* there is no API for the Core feature, so side cores are made with body operations;
    draft and undercut results are computed by the helper; runners and gates are not covered.
  - *Surfacing:* end conditions of a boundary surface can only be set through the feature's dialog,
    which needs SOLIDWORKS 2025, visible and in English; mutual trim is emulated; the area of a drafted extruded surface
    deserves a second check.
  - *MBD:* no SOLIDWORKS MBD licence was available, so 3D Views, 3D PDF and STEP 242 publishing have
    never run; parts only; some DimXpert steps (mid-plane features, Notes Area) need the user interface.
  - *CAM:* 2.5-axis milling only. The Technology Database can only be switched by swapping the
    installed file while SOLIDWORKS is closed, so it needs a restart; dwell times and saving an
    operation plan as a strategy have no API.
  - *Flow Simulation:* averaged rotating regions came out 20 to 27 % off and contact resistance reads low;
    periodic sides, moving walls and emissivity per face are not covered. Results depend on the mesh, so
    repeat important ones one level finer.
- **API gaps.** Some things the SOLIDWORKS API will not do, or not reliably: path mates could
  not be created and were emulated with a point at the same arc length; lofts failed in one
  problem and were replaced by an equivalent drafted extrude; per-configuration global variables
  crash SOLIDWORKS 2025 and need a workaround the skill documents.
- **Assemblies were sometimes posed by computed transforms** instead of mates. The numbers come
  out right, but the saved assembly is not constrained the way a person would leave it.
- **It reads drawings from images.** Ambiguous or inconsistent drawings (an undimensioned radius,
  "all fillets", a label that disagrees with the picture) are where errors come from. The skill
  makes the agent report the alternatives instead of choosing silently; it cannot remove the
  ambiguity.
- **Not blind in a strict sense.** In sets 1 and 2 the agent was told not to look at the
  answers, but nothing technically prevented it.
- **Speed.** Roughly a person's pace: 30 to 60 minutes for a set of six or seven practice
  questions, each rebuild taking from seconds to a minute.
- **Environment.** Windows only, one SOLIDWORKS session at a time, developed on SOLIDWORKS 2025.
  SOLIDWORKS leaks memory under long automation and has to be restarted now and then; the
  library changes one user setting (see below).
- **Supervision.** This is a tool for an agent working with an engineer who checks the result,
  not a replacement for one. It is not meant for taking certification exams on someone's behalf.

## Contents

| File | Purpose |
|---|---|
| `SKILL.md` | The method the agent follows: reading the drawing, building from a script, editing provided files, assemblies, verification gates, where answers go wrong, and which module to load for a topic. |
| `swx.py` | Helper library (mm, degrees, grams). `from swx import *`. |
| `drawing.py` | Crops, enlarged tiles and a millimetre-grid overlay for checking a reading against a drawing. |
| `swdoc.py` | Offline search of the SOLIDWORKS API help installed with the product. |
| `hidden_desktop.py` | Runs a script and its SOLIDWORKS on an invisible Windows desktop, so you can keep using the PC. |
| `screen_notice.py` | Warns you before a step that needs the visible screen, and tells you when it is over. |
| `modules/sheet-metal.md`, `swx_sm.py` | Sheet metal: flanges, hems, bends, flat patterns, bend allowances, forming tools, cut-list properties. |
| `modules/weldments.md`, `swx_wd.py` | Weldments: 3D sketches, profiles, structural members, trims and copes, end caps, gussets, cut lists. |
| `modules/drawings.md`, `swx_dw.py` | Drawings: views, sections, dimensions, notes and properties, BOM tables, balloons, sheet export. |
| `modules/simulation.md`, `swx_sim.py` | Simulation (FEA): static, frequency, thermal and buckling studies, mesh, results, checks against hand formulas. |
| `modules/mold-tools.md`, `swx_mold.py` | Mould tools: draft and undercut analysis, parting line and surfaces, tooling split, side cores, cavities. |
| `modules/surfacing.md`, `swx_su.py` | Surfacing: creating, trimming, knitting, thickening and repairing surfaces, continuity checks. |
| `modules/mbd.md`, `swx_mbd.py` | MBD / DimXpert: reading and creating annotations, tolerance settings, annotation views, notes, publishing. |
| `modules/cam.md`, `swx_cam.py` | SOLIDWORKS CAM: 2.5-axis features, operations, toolpaths, machining times, G-code, setup sheets. |
| `modules/flow.md`, `swx_flow.py` | Flow Simulation (CFD): projects, boundary conditions, goals, solving, reading results. |
| `templates/` | Project templates for Flow Simulation. |
| `tests/` | Regression tests. They need a running SOLIDWORKS, close all open documents, and write to `test_out/`. |

## Things to know

- The library turns off the SOLIDWORKS option "Input dimension value" when it connects, because
  the popup blocks automation. Turn it back on under Tools > Options > General if you want it.
- SOLIDWORKS leaks memory under long automation; the skill explains when to save and restart.
- `quit_sw()` refuses to close SOLIDWORKS while documents are unsaved unless told to discard them.
- Changing settings or data files: `preserved(...)` in `swx.py` backs up the files and registry values
  you name, restores them after the job, also after an error, and checks that they are as before.
  After a crash, run `restore_preserved(folder)`.
- CAM keeps its Technology Database in one installed file, and some API calls write to it.
  `swx_cam.py` refuses those calls. To work on another database, `techdb_job(...)` swaps the file in
  while SOLIDWORKS is closed and restores the original at the end; `techdb_recover()` does so after a crash.
- The CAM and Flow Simulation add-ins get marked to load at every start once they have been used;
  `cam_startup()` and `flow_startup()` read that flag and put it back.
- Run the tests in this order: `test_swx.py`, `test_asm.py`, `test_new.py`, `test_angle.py`,
  `test_contact.py` (later tests reuse parts the earlier ones save).
- Each module has its own test, which can be run alone: `test_sm.py`, `test_wd.py`, `test_dw.py`,
  `test_sim.py`, `test_mold.py`, `test_su.py`, `test_mbd.py`, `test_cam.py`, `test_flow.py`. Checks that
  use sample files shipped with SOLIDWORKS are skipped when those are not installed.
- `test_cam_db.py` swaps the installed CAM database for a copy while it runs and restores it. Run it
  only if that is acceptable.

## Credit

The practice problems, their drawings and their answers are the work and copyright of Dassault
Systemes SolidWorks Corp. and come from their official SOLIDWORKS practice
material. None of that material is reproduced here: the pictures above are renders of models
the agent built, not Dassault's drawings. If you want to try the problems yourself, get them
from Dassault Systemes.

The simulation module was also compared with the verification problems in the help installed with
SOLIDWORKS Simulation. Those are Dassault Systemes' work too; `modules/simulation.md` lists only the
percentage differences.

## License

MIT, see [LICENSE](LICENSE). The license covers this repository's code and text, not SOLIDWORKS
or Dassault Systemes' practice material.

SOLIDWORKS is a registered trademark of Dassault Systemes SolidWorks Corp. This project is not
affiliated with or endorsed by Dassault Systemes.
