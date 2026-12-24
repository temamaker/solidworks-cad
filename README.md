# solidworks-cad

An agent skill for driving an installed copy of SOLIDWORKS from Python over its COM API: build
parts from dimensioned drawings, edit existing parts, work with configurations, equations and
global variables, assemble with mates, run interference and move-until-collision studies, and
read mass properties.

![Six parts modelled by the agent from dimensioned practice drawings](docs/gallery.png)

*Parts built by an agent using this skill, each from a dimensioned drawing, through the SOLIDWORKS
API alone. Top: revolved cup with ported flange, elbow with angled ported arms, twin-cylinder
hinge body. Bottom: drafted and shelled box with ribs, a four-configuration bracket driven by
equations, a C-channel with an equation-driven hole pattern.*

## How it was tested

The skill was developed against practice problems at CSWA/CSWP level taken from Dassault
Systemes' official SOLIDWORKS practice material. An agent received each problem as a drawing plus
text, with the printed answer removed, built or edited the model in SOLIDWORKS, and reported the
requested mass, volume or centre of mass. Answers were then compared with the published ones. An
answer within 1 % counts as correct.

It was then run on two generated sample exams at the same level, which were graded after the 
agent submitted the results.

![Share of questions answered correctly, by test and by kind of task](docs/results.png)

| Test | Questions | Correct | Share |
|---|---|---|---|
| Practice round 1: parts, configurations and edits, assemblies | 20 | 18 | 90 % |
| Practice round 2: held-out problems, fresh agent using only this skill | 11 | 11 | 100 % |
| Generated sample exam, one segment (part modelling) | 5 | 5 | 100 % |
| Generated sample exam, full (parts, edits of provided parts, assembly) | 37 | 36 | 97 % |
| **All** | **73** | **70** | **96 %** |

| Kind of task | Questions | Correct | Share |
|---|---|---|---|
| Parts from drawings | 26 | 26 | 100 % |
| Edits and configurations | 22 | 22 | 100 % |
| Assemblies | 25 | 22 | 88 % |

The full sample exam's one miss was an interference volume in a robotic-arm assembly;
the cause has not been found (a rebuild with real mates gives a value 0.1 % away from the one
entered, so the published value must rest on something else).

Round 2 in detail:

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

Round 1 notes:

- Parts (6 / 6): two answers off by 0.02 % and 0.13 %, the other four exact.
- Configurations and edits (7 / 7): all match.
- Assemblies (5 / 7): the two misses are one linkage problem whose published answer depends on
  component placements the drawing does not dimension; the agent's pose matches the problem's
  own picture. One further answer was 0.27 % off because a groove is labelled 2 mm but drawn
  1.5 mm; the alternative the agent reported matches exactly.

## Limitations

- **Assemblies are the weak spot.** All three wrong answers are assembly questions: two from a
  linkage whose published answer depends on placements the drawing does not give, one
  interference volume. Results that depend on an exact pose (interference volumes, contact
  angles) are far more sensitive than a mass or a centre of mass and deserve a second check.
- **Small sample, narrow range.** 73 questions from one family of problems. Good results here do
  not say how it behaves on your drawings.
- **Not tested at all:** 2D drawings, sheet metal, weldments, surfacing, mould tools, simulation,
  large assemblies, PDM. The skill points the agent at the API help for these but has no tested
  helpers.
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
- **Not blind in a strict sense.** In the practice rounds the agent was told not to look at the
  answers, but nothing technically prevented it.
- **Speed.** Roughly a person's pace: 30 to 60 minutes for a set of six or seven practice
  questions, each rebuild taking from seconds to a minute.
- **Environment.** Windows only, one SOLIDWORKS session at a time, developed on SOLIDWORKS 2025.
  SOLIDWORKS leaks memory under long automation and has to be restarted now and then; the
  library changes one user setting (see below).
- **Supervision.** This is a tool for an agent working with an engineer who checks the result,
  not a replacement for one. It is not meant for taking certification exams on someone's behalf.

### Credit

The practice problems, their drawings and their answers are the work and copyright of Dassault
Systemes SolidWorks Corp. and come from their official SOLIDWORKS certification practice
material. None of that material is reproduced here: the pictures above are renders of models
the agent built, not Dassault's drawings. If you want to try the problems yourself, get them
from Dassault Systemes.

## Contents

| File | Purpose |
|---|---|
| `SKILL.md` | The method the agent follows: reading the drawing, building from a script, editing provided files, assemblies, verification gates, where answers go wrong. |
| `swx.py` | Helper library (mm, degrees, grams). `from swx import *`. |
| `drawing.py` | Crops, enlarged tiles and a millimetre-grid overlay for checking a reading against a drawing. |
| `swdoc.py` | Offline search of the SOLIDWORKS API help installed with the product. |
| `tests/` | Regression tests. They need a running SOLIDWORKS, close all open documents, and write to `test_out/`. |

## Requirements

- Windows with SOLIDWORKS installed and licensed (developed on SOLIDWORKS 2025).
- Python 3 with `pywin32` and `Pillow`.

## Install

Copy this folder to your skills directory (for Claude Code: `~/.claude/skills/solidworks-cad/`).
The first `swdoc.py` call unpacks the API help that ships with SOLIDWORKS into
`%LOCALAPPDATA%\swx\apidocs` (about a minute, about 250 MB).

## Things to know

- The library turns off the SOLIDWORKS option "Input dimension value" when it connects, because
  the popup blocks automation. Turn it back on under Tools > Options > General if you want it.
- SOLIDWORKS leaks memory under long automation; the skill explains when to save and restart.
- `quit_sw()` refuses to close SOLIDWORKS while documents are unsaved unless told to discard them.
- Run the tests in this order: `test_swx.py`, `test_asm.py`, `test_new.py`, `test_angle.py`,
  `test_contact.py` (later tests reuse parts the earlier ones save).

## License

MIT, see [LICENSE](LICENSE). The license covers this repository's code and text, not SOLIDWORKS
or Dassault Systemes' practice material.

SOLIDWORKS is a registered trademark of Dassault Systemes SolidWorks Corp. This project is not
affiliated with or endorsed by Dassault Systemes.
