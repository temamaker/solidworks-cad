# Mold tools module

Read this when the task involves mould design: importing a moulded part (Parasolid / STEP),
draft analysis and face counts, undercuts, scale (shrink), draft features, parting line,
shut-off surfaces, parting surface, tooling split (core and cavity blocks), side cores, the
cavity feature, or getting the moulded part back out of a mould assembly.
The general method in `SKILL.md` (read the drawing, script the build, verify) still applies;
this file adds what is specific.

```python
sys.path.insert(0, r"<skill folder>")
from swx import *
from swx_mold import *        # helpers below; every one is exercised in tests/test_mold.py
```

Every helper is checked against a closed form in `tests/test_mold.py` (53 checks).

Units: the helpers take and return mm, mm^2, mm^3, degrees, grams, g/cm^3 like the rest of swx.
Mould drawings are often in inches and pounds: constants `IN` (25.4), `IN2`, `IN3` (mm^3 per in^3),
`LB` (453.59237 g) and `LB_IN3` (27.6799 g/cm^3 per lb/in^3) convert; e.g. a block mass in lb is
`body_props(b, 0.27818 * LB_IN3)["mass_g"] / LB`.

## 1. Workflow

1. **Import and look.** `doc = import_part(path, save_as)`; `contact_sheet(doc, png)`;
   `bbox(doc)`, `mass_props(doc)`, `faces(doc)`. Find the pull direction (the task names a plane:
   the pull is its normal; "Top Plane" = +Y) and where the origin sits in the part.
2. **Analyse.** `draft_analysis(doc, pull, angle)` counts faces by class;
   `undercut_check(doc, pull)` finds faces no straight pull can release.
3. **Prepare the part**, in the order the task gives: `draft_parting_line` / `draft_neutral_plane`,
   then `scale_part` (shrink allowance: the cavity is the part x (1 + s)). Order matters for
   every later coordinate - after a scale about the centroid nothing sits on round numbers.
4. **Split**: `split_straddle` (only if there are straddle faces) -> `parting_line` ->
   `shut_off` (only if the part has through openings) -> `parting_surface` -> a rectangle
   sketch for the block outline -> `tooling_split`.
5. **Extras**: `side_core` on a block for undercuts; `combine`, `delete_bodies`.
6. **Measure**: `body_props(body, density)` per body (a tooling-split part is multibody:
   `mass_props(doc)` would add everything up). Then run the checklist in section 6.

The other direction - mould assembly given, moulded part wanted - is `mold_void` (section 3.4).

Decide early which of two things the task wants: a **number** (volume, mass, area, count)
or a **feature tree**. Numbers have closed forms worth computing first (section 6); the
features are there to cross-check them.

## 2. Helpers

| Group | Helper | What it does / returns |
|---|---|---|
| Import | `import_part(path, save_as_path=None)` | Parasolid / STEP / IGES / ACIS -> new part with `Imported1` |
| Direction | `pull_vector(doc, pull)` | unit vector from a tuple, a plane name or a planar face |
| Draft analysis | `draft_analysis(doc, pull, angle)` | `{'positive','negative','requires_draft','straddle','total','steep'}` face counts |
| | `draft_classify(doc, pull, angle)` | per face: `obj, cls, amin, amax, area, steep` |
| | `draft_analysis_sw(doc, parting_line_name, angle)` | SOLIDWORKS' own counts (needs a Parting Line feature) |
| | `split_straddle(doc, plane)` | silhouette split of every straddle face; returns how many |
| Undercut | `undercut_check(doc, pull)` / `undercut_faces(doc, pull, full=False)` | per face `none` / `occluded` / `straddle`, which side sees it (`dir`) and the fraction hidden from both sides (`hidden`); `full=True` = completely hidden faces only |
| Scale | `scale_part(doc, factor, about, bodies_=None)` | `factor` number or `(fx, fy, fz)`; `about` `'centroid'`, `'origin'` or a coordinate-system name |
| Draft feature | `draft_neutral_plane(doc, neutral, faces, angle, flip)` | returns `{'feature','dv'}` |
| | `draft_parting_line(doc, pull, edges, angle, flip, time_limit=150)` | returns `{'feature','dv','other_face','estimate'}`; refuses at once when no face at the rim runs along the pull |
| | `draft_wall_dv(perimeter, depth, angle, area_grows, corners)` | the same volume in closed form: check of the feature, or instead of it |
| | `sw_watchdog(seconds)` | context manager: ends a SOLIDWORKS that hangs inside a call (own session only, save first) |
| Parting | `parting_edges(doc, pull, angle=0, vertical='negative')` | candidate edges between positive and negative faces |
| | `outer_loop(face)`, `inner_loops(face, flat=True)` | edges of a face's outer loop / of its opening rims |
| | `parting_line(doc, pull, edges, flip=False)` | `{'feature','name','status','edges','sheets'}` |
| | `shut_off(doc, edges, knit=True, patch='contact', no_fill=None)` | `{'loops','edges','status','area_mm2','sheets','unfilled','nonplanar'}` |
| | `planar_patches(doc, rim_edges, on_faces=None, copies=1)` | piecewise-planar patch of ONE opening whose rim crosses a step: `{'pieces','areas','area_mm2'}` |
| | `parting_surface(doc, distance, kind='perpendicular')` | `{'feature','name','body','area_mm2','reverse_offset'}`; turns itself round when the default runs into the part |
| | `mold_folders(doc)` | bodies in the Cavity / Core / Parting surface-body folders |
| | `tooling_split(doc, sketch, depth1, depth2, interlock=False, interlock_angle_deg, core_extra, cavity_extra, parting_extra)` | `{'dir1','dir2','part','block_volume',...}` |
| Core | `side_core(doc, sketch, target, depth_along=None, depth_away=0, draft_deg=0, draft_outward=True, reverse=False)` | `{'core','rest','core_volume','rest_volume'}` (emulated, see 5) |
| Loop areas | `loop_area(edges, normal, step)` | area / perimeter / centre of closed loops by integration along the edges, no surface needed |
| | `section_loops(bodies, axis, level)` | loops of the cross-section at a level |
| | `narrowest_openings(bodies, axis, lo, hi)` | each opening of a wall where it is narrowest: area, level, through or pocket |
| Assembly | `mold_void(asm, region=None, time_limit=900)` | connected empty spaces of a closed mould, largest first; parts inside sub-assemblies included |
| | `slab_volumes(bodies, lo, hi, axis, cuts)` | solid and free volume of a box, slab by slab: insert mass without parting line or tooling split |
| | `void_check(asm, groups, region=None)` | volume bookkeeping of the above |
| | `clip_bodies(bodies, lo, hi)` | the part of temporary bodies inside a box: `(bodies, volume)` |
| | `part_from_bodies(bodies, path)` | new part document from temporary bodies |
| | `molded_part_mass(volume, density, shrink, convention)` | grams, for either shrink convention |
| | `cavity(asm, mold_comp, [design_comps], scale_percent, about)` | Cavity feature; returns the volume removed |
| | `join_bodies_volume(asm, names=None)` | union of components (Join equivalent): `(volume, bodies)` |
| | `component_bodies(asm)`, `temp_box(lo, hi)` | temporary bodies in assembly coordinates |
| Bodies | `body(doc, name)`, `body_props(b, density)`, `body_table(doc, density)`, `body_box(b)` | volume, mass, area, centre of mass, exact box of ONE body |
| | `sheet_bodies(doc)` | surface bodies |
| | `delete_bodies(doc, bodies)`, `keep_bodies(doc, bodies)` | Delete/Keep Body feature |
| | `combine(doc, 'subtract'/'add'/'common', main, tools)` | Combine feature |
| Surfaces | `planar_surface(doc, edges or sketch)` | new sheet body |
| | `knit(doc, surfaces, try_solid=False)` | Knit Surface |
| | `ruled_surface(doc, edges, distance, kind, direction, angle_deg, alternate_face)` | Ruled Surface (interlock surfaces); distance is along the ruling |
| | `cut_with_surface(doc, surface or plane)` | returns the volume removed |
| | `faces_area(faces)` | total area of a list of faces |
| Housekeeping | `dismiss_whats_wrong()` | closes the "What's Wrong" window a failed mould feature leaves |

Every helper checks its result (feature present and error-free, body counts, volume identities)
and raises `SwxError` with the reason. NOT implemented: interlock-surface automation beyond
`ruled_surface` + `tooling_split(interlock=True)` (recipe 3.7), manual parting surfaces by loft/sweep, runners
and gates, the Insert-Mold-Folders command (folders appear by themselves), parting-line `Step`
draft, and `ICoreFeatureData` editing of a core made by hand.

## 3. Recipes

### 3.1 Cavity block from an imported part

```python
doc = import_part(r"...\Bracket.x_t", r"...\work.SLDPRT")
vpart = mass_props(doc)["volume_mm3"]
split_straddle(doc, "Top Plane")                      # rounds that cross the silhouette (0 = none)
pe = parting_edges(doc, "Top Plane")                  # then keep the OUTER loop only
pl = parting_line(doc, "Top Plane", pe)               # status 3 = separable, 4 = needs shut-off
ps = parting_surface(doc, 150.0)                      # farther than the block outline
sk = Sketch(doc, "Top Plane"); sk.rect(-127, -127, 127, 127); name = sk.close()
ts = tooling_split(doc, name, 4 * IN, 3 * IN)         # depth1 along +normal, depth2 against it
lower = body_props(ts["dir2"], 0.27818 * LB_IN3)
print(lower["mass_g"] / LB, lower["box"])
```

- The block outline and the two depths come from the figure. **Depths are measured from the
  sketch plane**, not from the parting surface. When the figure dimensions the block from a
  feature of the part (a letter from the block's top to the parting step, say), work out the
  two depths from the part's coordinates first - and check `body_props(...)["box"]` of the
  result against every lettered dimension.
- "Cavity" and "core" are naming: SOLIDWORKS calls the block on the positive-pull side the
  cavity; a figure shows which half it means (the one with the impression you can see).
  Compute both blocks and say which one is reported.
- The part's centre is rarely the origin; if the figure centres the block on the part, centre
  the rectangle on `bbox(doc)`, not on (0, 0).
- Closed form for a planar parting surface: block volume = outline x depth - (volume of the
  part on that side of the plane). For a stepped/curved parting surface build it - the two
  blocks and the part must still add up to outline x (depth1 + depth2).

### 3.2 Draft analysis count

```python
c = draft_analysis(doc, "Top Plane", 1.0)   # {'positive': n, 'negative': n, 'straddle': n, ...}
```

How the classes are computed (and what SOLIDWORKS does - `draft_analysis_sw` agreed on every
part tried, at 0.5, 1, 3 and 10 degrees): the draft angle at a point of a face is
`asin(n . pull)` with `n` the outward normal; +90 looks along the pull, 0 is a wall parallel to
it. Per FACE, with `lo`/`hi` the smallest and largest angle over the face:

| Class | Condition | Typical faces |
|---|---|---|
| positive | `lo >= 0` and `hi >= angle` | tops, walls leaning away, a fillet running 0..90 |
| negative | `hi <= 0` and `lo <= -angle` | undersides, mirror image of the above |
| requires_draft | whole face within (-angle, +angle) | vertical walls, holes along the pull, tapers below the angle |
| straddle | `lo < 0 < hi` | a full round or a hole across the pull, unsplit |

- Curved faces are judged by their extremes, so a quarter-round fillet from a vertical wall to
  a flat top is **positive**, not "requires draft" (SOLIDWORKS only reports such faces
  separately when *Find steep faces* is ticked; the helper flags them `steep` and counts them
  in their class).
- The angle only moves faces between requires_draft and positive/negative. If the count does
  not change between 0.5 and 3 degrees the part simply has no shallow faces.
- Reversing the pull swaps positive and negative.
- **Straddle faces and face counts**: an imported part usually has
  full rounds as single faces (straddle). A figure of the analysis that shows only green and
  red - no blue/straddle colour - was taken after the faces were split at the silhouette
  (the Parting Line command's *Split faces* option does it). Count both ways:
  `draft_analysis` before and after `split_straddle(doc, plane)`. Faces that cross the vertical by less
  than 0.25 deg (fillets running from -0.08 to 85 deg on real parts) cannot be split - their silhouette lies
  on their own edge; `split_straddle` leaves them, `draft_analysis` still counts them as straddle (so does
  SOLIDWORKS) and `parting_edges` puts them on their dominant side. A straddle face splits
  into one piece per silhouette crossing: a hole across the pull gives 1 positive + 1 negative,
  but a round bar sitting on a flat top (the cylinder runs from -30 deg round to -30 deg) gives
  1 positive + 2 negative strips. Never add "one each" by hand - split and recount (and print
  `draft_classify` after the split).
- Counts are of faces as SOLIDWORKS stores them: a cylinder is one face (two after a
  silhouette split); imported geometry may carry seam-split faces - look at `faces(doc)`.

### 3.3 Shut-off surfaces and their area

```python
bottom = [f for f in faces(doc) if f["type"] == "plane" and abs(f["point"][1]) < 1e-6][0]
parting_line(doc, "Top Plane", outer_loop(bottom))
so = shut_off(doc, inner_loops(bottom))               # rims of ALL openings, one side of the part
print(so["loops"], so["status"], so["area_mm2"] / IN2)
```

- The feature needs a Parting Line first and the rim edges selected explicitly (the UI finds
  loops by itself; the API call with nothing selected is created and discarded).
- All rims must be on the same side: the side where the two mould halves meet. For a hole
  through a flat plate either side gives the same area; for a hole through a drafted or
  stepped wall the two ends differ - compute both and say which was used.
- **Where the patch sits: take the narrowest cross-section of each opening** - the
  inner rim of a drafted, filleted or stepped wall, not the outer face. `narrowest_openings(bodies(doc),
  "y", lo, hi)` gives area and level of each; the outer rim gives a clearly larger number.
- **When the feature or `planar_surface` refuses a rim**: `loop_area(rim_edges, normal)` (error about 1e-7
  relative on circles), or `section_loops` at the level of the rim.
- `area_mm2` is the area of the patches. Cross-checks: `faces_area` of the face the openings
  break through, compared with the same outline without openings (e.g. `pi R^2 - face area`
  for a disc); or `planar_surface(doc, loop)` on each rim (works without any mould feature -
  the fallback when the shut-off feature refuses); or the closed form of the opening section.
- Closed form for a curved slot with fully rounded ends: (sector between the two wall radii
  over the angle between the end-arc CENTRES) + one full end circle. Taking the angle to the
  slot tips, or dividing a full disc by the number of slots, gives values that are close
  but wrong - check against the measured area.
- Number of loops = number of through openings. A count that differs means a missed opening or
  an opening that is really a blind pocket.
- **A parting line can sit above openings and still report status 3** (stepped tray with four
  holes): the status is not a reason to skip the shut-off.
- **Opening whose rim is not in one plane** (a window across a step line, a hole over the edge
  of a ramp): the feature's contact patch there is a free-form surface - on a 16 x 12 window
  across a 12 mm step it had 1811 mm^2 and reached 52 mm below the part; the true two-piece
  patch is 210 mm^2. `shut_off` reports such loops in `'nonplanar'`. Do it like a toolmaker:

  ```python
  so = shut_off(doc, all_rims, no_fill=window_rim)           # the feature leaves that loop open
  pp = planar_patches(doc, window_rim, on_faces=underside_faces, copies=2)   # one flat piece per face
  area = so["area_mm2"] + pp["area_mm2"]
  ...
  ts = tooling_split(doc, sk, d1, d2, core_extra=[p[0] for p in pp["pieces"]],
                     cavity_extra=[p[1] for p in pp["pieces"]])
  ```

  Re-query the rim edges before each call (objects go stale). A hole that lies entirely on one
  inclined face is planar and needs none of this: its patch is the ellipse, area = hole section
  / cos(slope).

### 3.4 Moulded part from a mould assembly, with shrink

```python
asm = open_doc(r"...\Mold.SLDASM")
groups = mold_void(asm)                      # largest first; each {'volume_mm3','box','open','bodies'}
print(void_check(asm, groups))               # residual should be ~0
main = groups[0]
part, v = clip_bodies(main["bodies"], lo, hi)        # only if a runner / flash must come off
m = molded_part_mass(v, 1.02, 0.006)                 # grams; 1.02 g/cm^3, shrink 0.6 %
doc = part_from_bodies(part, r"...\molded.SLDPRT"); scale_part(doc, 1 - 0.006)
```

- **Full mould base (dozens of components): pass `region`** = the box of the cavity and core inserts, about
  1 mm INSIDE their outer faces: `mold_void(asm, region=(lo, hi))`, `void_check(asm, g, region=(lo, hi))`.
  Get the box from `component_bodies(asm)` and `body_box`. Only parts reaching into it are used, and no
  region wall coincides with an insert face, which is what ends in error 547. Then take off what is not
  the part - gate, sprue / nozzle seat, flash films - with `clip_bodies` or a closed form.
- The moulded part is the void the plastic fills: region box minus every component. Other
  voids are real too (ejector-pin clearances, leader-pin holes, chamfer gaps between plates) -
  print every group's box and decide by position and size which one is the impression. `open`
  says the void reaches the region boundary (the sprue makes the impression open as well).
- **Shrink.** The cavity is cut for the part scaled by (1 + s), so the cooled part is smaller
  than the void. Readings, all returned by `molded_part_mass` / easy to compute:
  `V (1 - s)^3` (the usual reading of "shrink s on the moulded part"; scale feature with 1 - s: what "apply a shrink of s to the part" means in
  SOLIDWORKS terms), `V / (1 + s)^3` (exact inverse of the mould scale; differs by 3 s^2, i.e.
  0.01 % at 0.6 % - the same to about 4 figures), `V` (no shrink) and `V (1 + s)^3` (the wrong way
  round). Say which reading was used. Density does not change.
- **Flash.** Thin films where two components do not quite meet (a 5 micron gap around an
  insert, a sliver beside the runner) join the main void. `clip_bodies` to the box of the
  true impression and report `group volume - clipped volume` as flash; it can be
  below the printed precision, but say so.
- Components that overlap (`interferences(asm)`) count once: `void_check` handles it.
- The saved model may consist of several bodies (the helper cuts the region in two when the
  plain subtraction fails): mass properties are unaffected.

If you are instead given a part and a block as assembly components, the Cavity feature does
the subtraction: `cavity(asm, block_comp, [part_comp], scale_percent=2.0)` (the assembly must
be saved; the feature is written into the block's part file; cavity = part x (1 + pct/100)).

### 3.5 Side core

```python
blk = ts["dir2"]                                         # the tooling body the core is cut from
sk = Sketch(doc, "Front Plane"); ...; name = sk.close()  # closed outline of the core
r = side_core(doc, name, blk, draft_deg=2.0, draft_outward=True, reverse=True)
print(body_props(r["core"], 7.8)["mass_g"], body_props(r["core"])["box"])
```

- The extraction direction is the sketch plane's normal (`reverse=True` for the other way);
  `depth_along=None` runs to the outside of the block ("through all"), `depth_away` extends
  the other way from the sketch plane.
- Draft **outward** means the section grows from the sketch plane toward the outside of the
  mould (the core can be pulled out); inward is the usual mistake and changes the mass by
  tens of percent on a long core. The helper verifies the taper from the prism's end faces.
- The sketch is usually dimensioned from part features (centred on a hole, so many mm below
  the parting plane): take those coordinates from the model after draft and scale, never from
  the nominal drawing.
- A dimension to a filleted corner of the outline is to the virtual sharp unless the figure
  shows tangent extension lines - on a tapered outline the two readings differ by ~1 %.
- The core takes the impression with it: `core_volume` is prism ∩ block, which already
  excludes the part's volume.

- The side core from the helper is `prism ∩ block`. When the prism passes through the part and
  the window it serves, the core is the outer plug plus the window fill; closed form for a
  rectangle a x b with draft t = tan(angle), from x1 to x2 off the sketch plane:
  `[a b x + (a + b) t x^2 + 4/3 t^2 x^3]` between the limits.

### 3.6 Draft before the split

```python
d = draft_parting_line(doc, "Front Plane", hole_rim_edges, 2.0, flip=True)   # d["dv"] < 0: material removed
d = draft_neutral_plane(doc, "Top Plane", wall_faces, 5.0)                    # d["dv"] tells which way
```

`flip` decides whether the faces lean in or out; the sign that adds or removes material
depends on the edge and plane orientation, so read `dv` (mm^3) and rebuild with the other flip
if it is the wrong way. A hole in a moulded part opens toward the side its core is pulled to
(material removed, widest at the parting edge's far end); a boss narrows away from the parting
line. When the task does not say, compute both and report both.

`d["dv"]` is checked against an estimate from the face areas, because on a rim in a TILTED wall SOLIDWORKS
drafts the big wall instead of the opening by default. Independent check, or the result itself when the
feature is refused (rim with an edge fillet): `draft_wall_dv(rim_perimeter, wall_depth_along_pull, angle,
area_grows=True, corners="round" | "sharp")` = P d^2/2 tan(a) +/- c d^3/3 tan(a)^2, with c = pi for a rounded
rim and the sum of tan(exterior angle / 2) for sharp corners (4 for a rectangle).

### 3.7 Interlock surface and a stepped split

```python
ps = parting_surface(doc, 10.0)                       # the ring that stays flat around the part
pln = offset_plane(doc, "Top Plane", 12.0, flip=True) # where the blocks meet outside the interlock
print(plane_info(doc, pln.Name))                      # check it landed at -12, flip if not
sk = Sketch(doc, pln.Name); sk.rect(-60, -60, 60, 60); name = sk.close()
ts = tooling_split(doc, name, 47.0, 28.0, interlock=True, interlock_angle_deg=8.0)
```

- With `interlock=True` the parting surface must END INSIDE the block outline and the block
  sketch must sit on the plane where the two blocks meet outside the interlock (above or below
  the parting surface, never on it). The feature rules a tapered surface from the parting
  surface's outer edge to that plane by itself. Depths are from that sketch plane.
- The interlock surface alone (its area): `ruled_surface(doc, [outer edge of the parting
  surface], h / cos(angle), kind="tapered", direction=<planar face whose normal points the way
  the surface must run>, angle_deg=angle)`; check the box (it must reach the meeting plane and
  lean the right way, else `alternate_face=True`). Closed form for a circular edge: frustum
  `pi (r1 + r2) h / cos(angle)` with `r2 = r1 + h tan(angle)`.
- Surfaces SOLIDWORKS derives from a circular parting edge are spline approximations (radius
  off by up to 0.04 mm): areas and block volumes come out within 0.03 % / a few mm^3 of the
  closed form, and "blocks + part" misses the block volume by about 2 mm^3. Report the closed
  form when the shape has one.
- Stepped (non-planar) parting line: `parting_surface(kind="perpendicular")` follows the steps
  (area = 3D length of the parting line x distance + corner fans, `pi d^2` in total for four
  square corners); the tooling split works on it directly. Closed form of the lower block:
  outline width x integral of (parting height + depth2) along the step direction, minus what
  the part hangs below the parting surface.

### 3.8 Core / cavity insert mass when the feature chain fails

Core + cavity = block - scaled part, whatever the parting surface or interlock looks like: one number for
the pair needs no split at all. For one insert take the free volume slab by slab:

```python
r = slab_volumes(bodies(doc), lo, hi, axis="y", cuts=[parting_level, rim_level])   # box = the insert's block
steel = sum(v for q in r["slabs"] for v, box in q["pieces"] if belongs_to_this_half(box))
```

The inside of a cup and pockets that open to the other side come out as separate pieces of a slab: assign
them to the half that fills them. Slabs that end non-manifold are halved automatically.

### 3.9 Reading a mould assembly

- **Maximum mould opening** (stripper / three-plate moulds): closed stack height + the sum of the
  shoulder-bolt travels, each travel read from the head's underside to the floor of its counterbore.
- **Cooling channel with a flow problem**: look for a circuit that is made of two halves that do not
  connect (each a dead end). A channel with baffles is a working channel. Get the channel voids with a
  temporary-body subtraction and look whether inlet and outlet belong to one void.
- **Side core / insert dimensioned on a tapered, filleted outline**: widths are at the virtual sharps, heights
  from the parting (rim) plane, block centred on the origin unless the figure shows otherwise.
- **Parting surface with a tapered interlock**: closed form for the flat perimeter band + the interlock
  frustum, plus what bridges gaps in the wall outline - so the true value is above the flat one.
- **Scale feature**: volumes follow factor^3 exactly, which makes a quick check.

## 4. Conventions measured (they differ from, or are missing in, the help)

- **Pull direction**: a plane name means the plane's normal (Top Plane = +Y, Front = +Z,
  Right = +X). `parting_line(..., flip=True)` reverses it. Positive draft faces look along the
  pull. Face counts for positive/negative swap with the direction - when the task names
  only a plane and asks for "negative" faces on a part that is not symmetric in count, report
  both and decide from the figure's colours (green = positive, red = negative, yellow =
  requires draft, blue = straddle).
- **Selection marks**: parting line - direction 1, edges 4 (at least one edge; direction alone
  returns nothing). Shut-off - rim edges 0. Tooling split - sketch 0, core surface body 1,
  cavity surface body 2, parting surface body 4. Parting-line draft - direction 1, edges 4.
  Split line silhouette - faces 1, direction plane 2. Planar surface and knit - 1.
  Ruled surface - edges 4 (6 for the alternate face), vector 1; tooling split takes several
  surface bodies per mark (hand-made patches next to the folder bodies). Scale with several bodies -
  the bodies must be selected (mark 0), otherwise no feature is returned.
- **Parting surface type**: the creator takes 0 tangent / 1 normal / 2 perpendicular to pull;
  the help enum says perpendicular = 4 and 3/4 fail (the feature data reads back 4).
- **Parting surface direction**: the offset sense follows the edge sense, not the part: from a
  single circular edge the default ring ran inward. `parting_surface` checks the result against
  the part's bounding box and rebuilds with `reverse_offset` flipped (`'reverse_offset'` in the
  result says which was used).
- **Ruled surface, tapered to vector**: `InsertRuledSurfaceFromEdge2` ignores its angle (the
  feature comes out at 3 deg) and both flip arguments; the helper sets the angle through
  `IRuledSurfaceFeatureData`. The sense is the direction reference's own normal (plane name =
  +normal; pass a planar face looking the other way to go there). Distance is the ruling
  length, not the height.
- **Undercut "occluded"**: SOLIDWORKS lists a face as occluded undercut only when the whole
  face is hidden from both sides. `undercut_check`'s class `occluded` is wider (any sample
  hidden): for the dialog's count or area use `hidden == 1.0` / `undercut_faces(full=True)`.
- **Parting line status** (`IPartingLineFeatureData.Status`): 3 complete and separable,
  4 complete but shut-off surfaces needed, 2 loop open, 1 redundant edges. Shut-off status 2 =
  complete.
- **Tooling split depths** are from the sketch plane; depth1 along the plane normal.
- **Failed mould features**: the creators return a feature object even when the feature
  fails; it then has error code 1, disappears from the tree, and a non-modal "What's Wrong"
  window stays open. The helpers detect this, close the window and raise.
- **Scale**: `InsertScale(type, uniform, x, y, z)` with type 0 centroid, 1 origin,
  2 coordinate system (select it first). Scaling about the centroid keeps the centre of mass
  but moves every face: re-measure before sketching.
- **Cavity scale** is a percentage (2.0 = 2 %), not a factor.
- **Surface bodies**: the parting line creates `Parting Line1[2]` / `[3]` sheet bodies in the
  "Cavity Surface Bodies" / "Core Surface Bodies" folders only when the part separates; with
  through openings they appear after the shut-off feature (knitted with its patches).
- `IBody2.GetBodyBox` is loose by a few tenths of a mm on curved bodies; `body_box` /
  `body_props(...)["box"]` use extreme points and are exact.

## 5. Dead ends and workarounds

| Dead end | Workaround |
|---|---|
| Draft analysis: `MoldDraftAnalysis` only colours the model, returns no counts | `draft_analysis` (own classification from face normals); SOLIDWORKS' counts are reachable through a Parting Line feature's data (`draft_analysis_sw`: `AccessSelections`, `DraftAnalysis(rad)`, `GetFacesByTypeCount(0..3)`) |
| Undercut analysis has no API result | `undercut_check` by ray casting (`RayIntersections`) from points 0.02 mm off each face |
| Parting line with only the direction selected (auto-detect edges) returns nothing | `split_straddle` + `parting_edges` / `outer_loop`, pass the edges |
| Shut-off with nothing selected is created and discarded | pass the rims: `inner_loops(face)` |
| Shut-off before a parting line is discarded | create the parting line first; for an area alone use `planar_surface` on each rim |
| **Core feature has no creator** (`ICoreFeatureData` only reads an existing one) | `side_core`: drafted extrude as a separate body, then temporary-body intersection/subtraction with the tooling body; the results replace it as imported bodies |
| Parting-line draft returns nothing when the default face of any edge is not draftable (typically the rim on the far side of a through hole) | `draft_parting_line` starts the feature on an edge that works (or on the wall at the angle it already has, which moves nothing), then sets edges, *Other Face* flags, angle and direction through `IDraftFeatureData2` |
| A helper that "hangs" on an imported part with hundreds of edges | usually edge queries outside `fast_api()` (a minute per pass): `draft_parting_line` now runs inside it (27 s instead of over 5 minutes); a true hang ends with `sw_watchdog` |
| `InsertMultiFaceDraft` with edges on mark 2 + edge draft + flip **hangs** the call | never use mark 2 for parting-line draft edges |
| Combine / temp-body subtraction of mould components fails "non-manifold" (error 547: plates touching along edges and tangent faces) | `mold_void`: puts a failing component back and tries it after the others, then cuts the region in halves (repeatedly) and reconnects the pieces across the cuts; best cure is a `region` 1 mm inside the inserts |
| Faces of a temporary body raise "object disconnected" | the body was garbage collected: keep the list from `clip_bodies` referenced |
| Bodies read from a component's part file are in the wrong place | `component_bodies(asm)` applies the component transform |
| `clip_bodies` on a film a few microns thick returns nothing | measure flash as group volume minus the clipped part volume |
| Cavity feature: `EditPart2` returns -2 on an unsaved assembly | save the assembly first (the helper says so) |
| Ray tests 2 microns off a face give false self-hits | offset 20 microns (built in) |
| Shut-off contact patch on a rim that is not planar is a free-form bulge (wrong area, wrong split) | `shut_off(no_fill=...)` + `planar_patches` + `tooling_split(core_extra=, cavity_extra=)` |
| Planar surface from model edges plus a sketch line selected together returns nothing | 3D sketch: convert the edges, add the closing line, planar surface from the sketch (`planar_patches`) |
| Parting surface from a circular parting edge runs into the part | built into `parting_surface` (auto `reverse_offset`) |
| Ruled surface creator ignores taper angle and flips | angle through the feature data (built in); direction by the reference face's normal; lean by `alternate_face` |

Named features that are created for real through the API: Scale, Draft (neutral plane and
parting line), Split Line (silhouette), Parting Line, Shut-Off Surfaces, Parting Surface,
Tooling Split, Cavity, Combine, Delete/Keep Body, Planar Surface, Knit, Ruled Surface, Cut With
Surface. Emulated: Core (side core / lifter), draft-analysis counts and undercut analysis
(computed), the moulded-part-from-assembly Boolean (temporary bodies), Join (temporary bodies).

## 6. Verification checklist

- [ ] Import: one solid body, volume and bounding box sensible in the stated units.
- [ ] Scale: volume after = factor^3 x volume before (non-uniform: fx fy fz); the fixed point
      (centroid / origin / coordinate system) did not move.
- [ ] Draft feature: `dv` has the intended sign; the drafted faces show the angle in
      `draft_classify` (`amin = amax = angle`).
- [ ] Draft analysis: positive + negative + requires_draft + straddle = number of faces;
      counted before and after the silhouette split; `draft_analysis_sw` agrees once a parting
      line exists.
- [ ] Parting line: status 3 (or 4 before shut-off); edge count matches the figure if it
      prints one.
- [ ] Shut-off: loops = number of through openings; status 2; `nonplanar` empty (else no-fill
      + `planar_patches`); area = closed form or `pi R^2 - face area` style difference.
- [ ] Parting surface: runs outward (box larger than the part) and reaches past the block
      outline everywhere - except with an interlock, where it must end inside it; area = parting
      line length x distance + fans.
- [ ] Undercut: say which definition was used (any point hidden / whole face hidden) and print
      `hidden` per face.
- [ ] Tooling split: block 1 + block 2 + part = outline area x (depth1 + depth2) (the helper
      checks to 1e-6); each block's box matches the lettered dimensions.
- [ ] Core: core + rest = block before; core box reaches the block's outside face; taper
      direction as intended.
- [ ] Mould assembly: `void_check` residual ~ 0; the chosen void is where the impression is;
      mass with and without shrink both computed; flash reported.
- [ ] Mass: density converted correctly (`x LB_IN3` from lb/in^3), mass of ONE body, not the
      document.
- [ ] Reference value: when one exists, the result matches it to its printed decimals. A near miss
      (0.1 - 1 %) is a misreading - block on the wrong centre, wrong half, draft the wrong way,
      shrink convention, straddle faces - not rounding.
