# SOLIDWORKS CAM (2.5-axis milling) — `swx_cam.py`

For: machine / post / stock / coordinate system, machinable features (automatic and interactive),
operation plans, operation parameters, toolpaths, **estimated machining times and toolpath
lengths**, G-code and setup sheets. Verified on SOLIDWORKS CAM 2025 SP5
(add-in licensed, not in demo mode). Tests: `tests/test_cam.py` (47 checks).

```python
from swx import *
from swx_cam import *
start_sw(); doc = open_doc(copy_of_part)
c = cam_ctx()                       # loads the add-in for the session; c.a c.doc c.d3 c.pd c.m5 c.mm
```

## How the API is reached (read once)

- Add-in DLL `C:\Program Files\SOLIDWORKS Corp\SOLIDWORKS CAM\cwaddinu.dll`, ProgID
  `CAMWorksAddin.MWAddin`, type library `camworks.tlb` next to it. `sw.LoadAddIn(dll)` loads it for
  the session only (the start-up flag in `HKCU\Software\SolidWorks\AddInsStartup` is untouched);
  `sw.GetAddInObject(progid).GetCWApp()` is the root (`ICWApp5`). `CoCreateInstance` does not work.
  **On exit SOLIDWORKS records the add-in as "load at start-up" (flag 0 → 1).** To leave the machine as
  found: `flag = cam_startup()` before loading, `cam_startup(flag)` after `quit_sw()`.
- **Every CAM object must be cast with `ci(obj, "ICW…")`.** CAM objects answer `IDispatch` with one
  merged dispatcher whose dispids do not match the type library, so a normal early-bound pywin32
  wrapper silently calls the wrong member (garbage values, "Member not found"). `ci` queries the
  real vtable and wraps it with `CreateStdDispatch`. Collections: `coll(x)`.
- API help `Lang\English\swcamapihelp.chm` has signatures only; the user help `CAM_Help.chm`
  explains the parameters. Index either with `swdoc.py`. The type-library dump is the real reference.
- Units: lengths mm, feeds mm/min, times **minutes**; `ICWOperation.Toolpath*Length` is in metres
  (helpers return mm); the workpiece bounding box getter is in metres.
- `cam_load()` sets `SilentMode`: otherwise closing a part with unsaved CAM data pops a
  "SOLIDWORKS CAM Warning — Save changes?" box that blocks the session.

## Technology Database (the user's file — never write to it)

**`techdb_set(path)` does NOT switch the database.** It changes the path CAM reports
(`techdb_get()`); the session keeps using, for reads and WRITES, the file it opened when CAM loaded:
normally the user's original `C:\ProgramData\SOLIDWORKS\SOLIDWORKS CAM 2025\TechDB\TechDB.cwdb`
(SQLite). A call to `SetDefaultStrategyFromTechDB` made after `techdb_set(copy)` changed rows of the
original, and CAM copied the changed file over `TechDB\Backup\` as well.

- `ci()` refuses the members that write or may write (`_DB_WRITERS`: `SetDefaultStrategyFromTechDB`,
  `SaveTool*`, `SaveActiveToolCrib*`, `UpdateScheme`, `ISwitchToUserTechDB`, ...); `sort_ops` and
  `save_strategy` refuse too. The guard covers objects made with `ci()` only: do not call these
  members another way.
- **Working on another database: `techdb_job`.** With SOLIDWORKS closed it backs up the installed files, puts
  the job's file in their place, and restores and verifies them at the end; inside the block the writing
  calls are allowed and land in the job's file (measured: CAM reads the job's strategy schemes, and a
  default-strategy write changed the job file only):

  ```python
  with techdb_job(r"...\job.cwdb", r"...\settings_backup"):   # SOLIDWORKS closed; job.cwdb is created if absent
      start_sw(); doc = open_doc(p); c = cam_ctx(); ...; save(doc)   # save every part to a file before the end
  ```

  On exit SOLIDWORKS is closed and unsaved documents are dropped. If the script dies, `techdb_recover()`
  restores (CAM refuses to load through `cam_load` until then). It changes installed files for the
  duration of the job: only where the user allows that. Test: `tests/test_cam_db.py`.
- Two more things about the file: the strategy a new feature gets comes from the active scheme (tables
  `MillStrategyScheme`, `MillStrategySchemeParams`), not from `FeaAttribute.Default`; and CAM overwrites
  `TechDB\Backup\TechDB.cwdb` with the main file when SOLIDWORKS closes, so that copy is no safe backup.
- **Not a switch**: `techdb_set()`; the registry value `...\SOLIDWORKS CAM\2025\TechDBPath` set before
  the start (ignored: CAM reports and uses the installed file). `ISwitchToUserTechDB` / `IStartUserTechDB`: never called.
- **Hash check, every CAM job**: `h = techdb_hash()` before CAM is loaded, `techdb_changed(h)` after
  each session (also after `quit_sw()`); `[]` = untouched. If the main file is listed, stop and tell the
  user. `cam_load()` also keeps a hash of its own for `techdb_changed()`.
- Everything stored in the PART (strategy of a feature, operation parameters, tools added to the part's
  crib with `AddNewTool`) needs no database write.

## Workflow and helpers

| Step | Helper | Notes |
|---|---|---|
| Machine, crib | `machine_info(c)` | name, duty, post, FCS name, tools (station, comment, dia, material). The machine stored in the part is used; changing the machine has no helper. |
| Post processor | `set_post(c, r"…\Posts\Mill\NAME.ctl")` | full path; `SetController2` returns False even on success, the helper checks `GetController()`. |
| Stock | `stock_from_sketch(c, "STOCK", 60, reverse=True)`, `stock_bbox(c, yp=2)`, `stock_size(c)` | depth in mm; always check `stock_size` and the side (`reverse`). Offsets are in MODEL axes. Stock material is read from the part; there is no setter here. |
| Coordinate system | create a SOLIDWORKS coordinate system (origin at the wanted stock corner, Z = tool axis), then `set_fcs(c, name)` | e.g. `doc.FeatureManager.CreateCoordinateSystemUsingNumericalValues(True, x, y, z, True, rx, ry, rz)` in metres/radians. CL coordinates are then relative to it — check a known corner. |
| Features | `afr(c)`, `features(c)`, `set_strategy(c, feat, "Rough-Finish")`, `insert_perimeter_feature(c)`, `insert_sketch_feature(c, kind, sketch, depth, reverse=)` | AFR makes pockets / hole groups / open pockets; a Face Feature only when the part's own options ask for it — otherwise `insert_sketch_feature(c, "face", outline_sketch, stock_above, reverse=True)`. `ICWFeature.SetStrategy` does nothing: the helper uses `ISetActiveAttribute`. |
| Multi-step hole, open profile, perimeter | `set_strategy` (multi-step holes too), `flip_cut_side(c, feat, flip=None)`, `insert_perimeter_contour(c, tool)` | see traps below. |
| Operation plan | `gen_op_plan(c, [names])` | regenerates the ops of those features. Operation numbering is not contiguous — always look names up with `operations(c)`. The plan may add TechDB tools to the crib (e.g. a 63 mm face mill): set the tool the task names. |
| Interactive ops | `insert_op(c, feat, "centerdrill" / "drill" / "contour" / "rough" / "face")`, `delete_op`, `combine_ops(c, first_op)`, `order_ops(c, names=None)` | `order_ops` moves operations in the tree (default: face, rough, contour, center drill, drill ...); it replaces `sort_ops`, which is refused because it saves a scheme. Inserted ops carry placeholder feeds/speeds. |
| Parameters | `set_tool`, `set_fs`, `set_clearance`, `set_depth`, `face_params`, `rough_params`, `contour_params`, `drill_params` | see traps below. Anything else: `ci(op(c, name)[1], "ICWRghMillOp" / "ICWFinishMillOp3" / "ICWFaceMillOp" / "ICWDrillOp" / "ICWCenterDrillOp")` and `ICWNCParam4`. |
| Avoid areas (clamps) | `avoid_area(c, op, sketch, allowance=mm)`, `clear_avoid_areas(c, op)` | all closed loops of the sketch. |
| Toolpaths | `generate(c, [names])` | synchronous, seconds. |
| Numbers | `op_names(c)`, `op_info(c, name)`, `operations(c)`, `setup_times(c)` | below. `op_names` when only names are needed. |
| Outputs | `save_cl` + `parse_cl` / `cl_summary`, `post(c, path)`, `setup_sheet(c, folder)` | below. |

## Where each number is read

- **Operation**: `op_info` → `feed_len`, `rapid_len` (mm), `feed_t`, `rapid_t`, `noncut_t` (min),
  `time = feed + rapid + non-cutting` (the Statistics tab's total). Non-cutting is 0.05–0.06 min per
  operation plus dwell (a 1 s dwell on 4 holes adds 0.067).
- **Setup**: `setup_times` → `toolpath` = Σ(feed + rapid) of its operations (non-cutting NOT
  included), `tool_change`, `total = toolpath + tool_change`. Machine totals add the index time.
- **Setup sheet** (`setup_sheet`): same values rounded to 2 decimals; per operation its
  `RelationTime` is feed + rapid. **Posted `.set` file**: "ESTIMATED MACHINE TIME" (to the second).
- **CL file** (`save_cl` → `parse_cl`): every move with its feed; `cl_summary` reproduces CAM's feed
  length and feed time (Σ length / feed) to 6 digits — use it as the independent check and to see Z
  levels, pass counts, lead-ins. Reading CL records one by one over COM takes minutes: do not.
  `cl_summary` also reproduces CAM's rapid length (the move from the previous operation's end is
  not counted, as in CAM). Drill cycles are `CYCLE/` text (depth, peck amounts, feed, clearance,
  dwell) followed by one GOTO per hole at the feature top; `parse_cl` expands each hole into
  rapid down to the R plane, ONE feed move of clearance + depth (attrib `CYCLE`), rapid back to the
  initial level. That equals `op_info` for plain drilling and for center drills (pecking no deeper
  than the first peck); a deeper pecking cycle is only approximated: `cycle_exact` is False then.
- **Hole operations**: feed length = holes x (machining depth + clearance-plane distance) - the
  feed starts at the operation's clearance plane, which is the R word of the posted G81/G83. The
  machining depth "as created" of a through hole includes the drill point as CAM computes it
  (dia 10: 25 -> 28.0016, dia 8.5: 30 -> 32.5514); a blind flat-bottom hole keeps its own depth
  (15 -> 15). Posted Z word = feature top in FCS - depth. The plan creates drills as Pecking
  (`drill_params(...)["type"] == 1`): "Drilling" in a task means `drill_params(c, op, pecking=False)`
  (CL cycle type `DRILLING`, posted G81). For a hole operation the feed that counts is
  `op_info(...)["z_feed"][0]` = `feed_per_tooth` (mm/rev) x rpm; `["feed"]` (XY) is not used and can
  be stale. `set_fs(c, drill, spindle=6000, feed_per_tooth=0.08, library=False)` gave 480 mm/min.
- State which components a reported time contains (feed, rapid, non-cutting, tool change) and add
  exactly the ones asked for.

## Feeds and speeds "defined by Library" — the main trap

The library is the Micro Estimating database
`C:\ProgramData\SOLIDWORKS\SOLIDWORKS CAM\MATLIBx64\Resources\microestimatingmaterials.meb`
(SQLite; `lib_fs` reads it read-only). Value = f(stock material, machine duty, tool material,
table, tool diameter, cut amount): the first table diameter ≥ tool diameter and the first cut row
≥ the cut, no interpolation; rpm = SFM·0.3048·1000 / (π·D), capped at the machine's maximum
(12000 here) at generation; XY feed = feed per tooth × flutes × rpm (per rev for drills).

- In the UI, changing the tool or the cut amounts re-queries the library. **Through the API it does
  not**: after `set_tool` or a stepover change a mill operation keeps the old rpm and feed per tooth
  (a 100 mm face mill ran at the 63 mm tool's rpm, so its time was several percent off). Call
  `lib_apply(c, op_name, table, cut_mm)` (or `set_fs`) before `generate`.
- Which cut amount (found by matching operation plans the add-in generated itself):
  rough mill → table "End Mill (peripheral)", cut = stepover in mm (default 40 % of the tool);
  contour mill on pockets / perimeters → same table, cut = 40 % of the tool diameter;
  contour mill on a hole → cut = wall thickness (counterbore radius − drilled radius);
  chamfer with a countersink → same table with the tool's own material (HSS) and 40 %;
  face mill → table "Face Mill" (speed for a 100 mm cutter: 1675 SFM → 1625 rpm);
  drill → table "Drill" by drill diameter. Drill and center-drill operations DO look the library
  up by themselves at generation (center drill uses its pilot diameter and hits the rpm cap).
- `test_cam` proves the rule on the default plan: `lib_apply` at 40 % returns CAM's own rpm and feed.
- Check: `op_info` → `feed ≈ feed_per_tooth × flutes × spindle`, `surface_speed = π·D·n/1000`.

## Parameter traps

- "F/S defined by Operation: S / F": `set_fs(c, op, spindle=S, feed_per_tooth=F / (flutes x S), z_pct=,
  leadin_pct=, library=False)` (the default `library=True` leaves the mode on Library); the XY feed
  appears in `op_info` after `generate` - read it back. Set it AFTER `set_tool`.
- Engrave feature: `insert_sketch_feature(c, "engrave", sketch, depth)` cuts into the part without
  `reverse`; its plan brings a scribe tool (station 15+) - set the tool the task names. Depth passes
  = depth / max cut, each with its own plunge from the clearance distance.
- Rough mill `pattern` codes seen: 0 Pocket In, 1 Pocket Out, 7 = the slot/open-pocket default
  (parallel passes); "keep the pattern as created" = do not pass `pattern`.
- Face mill: `ICWFaceMillOp.CutMethod` is the stepover control (1 = automatic from max stepover,
  0 = user-defined number of cuts → one centre pass), not climb/conventional (`MillingType`).
- Rough mill: first / max cut depth must be set as amounts (`FirstDepthAmt`, `SbsqDepthAmt`, mm);
  the percentage setters change the getters but not the toolpath. A "%" in the dialog is of the
  tool diameter (70 % of 20 mm = 14 mm). `PocketMethod` 0 = Pocket In, 1 = Pocket Out. Entry ramp:
  per feature `SetEntryExitType(f, 2)` + `SetRampAngle`.
- Contour mill: `CutMethod` 0 = climb; lead-in type 2 = perpendicular (1 = arc);
  previous allowance needs `OverridePrevAllow = True`, otherwise CAM restores the automatic value
  and adds side passes; chamfer machining = `SetIsChamferMachining` + length + clearance +
  `SetChamferType` (0 = feature edge is the OUTER edge, 1 = apex).
- Hole operations: machining depth via `set_depth` (override per feature); pecking amounts via
  `drill_params`; **dwell has no API** (defaults: center drill 1 s, drill 0).
- A multi-step (counterbore) hole group: a contour mill inserted on it machines the counterbore
  cylinder (diameter and depth come from the feature).

- **Depth cut given in %** (of the tool diameter): `contour_params(first_pct=, max_pct=)` converts to
  mm with the operation's current tool - set the tool first, and again after changing it. The API's
  own percent mode of `SetFirstDepthCut` / `SetMaxDepthCut` gives wrong depths. The maximum cut is a
  ceiling: CAM spreads what is left after the first cut evenly (10 mm deep, first 4, max 4: levels 4, 7, 10).
- **Number of side passes**: contour mill `side_cut` (mm) at least as large as the material left
  beside the path gives ONE side pass; the default (40 % of the tool) gives several and multiplies
  the time. A task that says the cut is made in the first pass (laser, plasma, through-cutting) means one.
- **Multi-step hole**: `IGetAllAttributes` lists the milling strategies, none of which it accepts, and
  `ISetActiveAttribute` fails. `features` / `set_strategy` use its own list (`IGetAllAttributes2`:
  `MSH1(mm)`, ...) and write the strategy ID to `.Attribute`. A plan that needs tools missing from the
  crib gives incomplete operations while "use tool crib tools only" is on
  (`c.m5.SetToolcribPriority2(True, False)`, plan, `(True, True)`).
- **Avoid area**: `AddAvoidArea(sketch)` alone takes one loop of the sketch; `avoid_area` switches the
  definition to the whole sketch (`Set3xGeometryDefinitionType(2)` + `Rebuild()`). The allowance setter
  is in METRES (default 0.002); the helper takes mm.
- **Clearance plane type**: `set_clearance(c, op, d, plane=0)` is the top of the FEATURE, 3 is the top of the
  STOCK; the rapid lengths differ, so use the one the task names.
- **Edit of the part after CAM data exists**: the next save opens the modal "SOLIDWORKS CAM Warning"
  rebuild prompt and the COM call never returns. `with cam_prompts() as seen: save(doc)` presses Full.
  Then take a new `cam_ctx()`, read feature depths again, check `flip_cut_side` of every open profile
  (the cut side can flip on the rebuild; compare the CL coordinates with the wanted side) and generate.
- **Part perimeter**: the operation plan gives a perimeter feature no operation;
  `insert_perimeter_contour(c, tool)` inserts the contour mill, then feeds, depths and `side_cut` as usual.
- **Speed**: 60 operations took minutes one by one; `operations()` now reads the tree once inside
  `fast_api()` (about 0.03 s per operation). Wrap your own loops over `_ops(c)` in `with fast_api():`.

## Dead ends (do not retry)

- Saving an operation plan as a TechDB strategy; operation dwell; opening the Operation Parameters
  dialog and driving it — no API (`save_strategy` raises). Simulation gives pictures / STL only.
- `ICWMachine.SetController(name, …)` (all forms fail and clear the post), `GetPostProcessorList`,
  `ICWOpSetup3.InsertOperationWithTool`, `ICWMachine5.GenerateXMLSetupSheet` (writes nothing; the
  setup-level call works), `RebuildActiveDocForCAMData2` as a way to refresh feeds/speeds.
- The MES COM server (`materiallibrarycom.dll`) cannot be instantiated completely from Python;
  the SQLite file is the working route.
- `CreateMillFeature(…, bUptoWorkPiece=True)` for a face feature: feature appears, no toolpath.

## Checks before reporting a time or a length

1. Tool of each operation is the one named (`operations(c)`), and its rpm/feed were refreshed from
   the library after any tool or cut change.
2. Z levels and pass counts in the CL file match the stated cut depths; stock size and FCS corner
   are right (first face pass starts outside the stock at the expected corner).
3. `cl_summary` feed length/time = `op_info`; setup total = Σ(feed + rapid) + tool change;
   setup sheet and the posted `.set` time agree.
4. Against a reference time, a difference of several percent means a setup error (stale
   feeds/speeds, wrong cut depth units, missing override), not a version offset; offsets that looked
   like a release difference were at most 0.2 %.
5. `techdb_changed(h) == []` and the reported path restored (`techdb_get()`); after `quit_sw()` the add-in start-up flag put back
   (`cam_startup(flag)`).
