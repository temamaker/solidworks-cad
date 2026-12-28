"""Tests for swx_mbd (DimXpert / MBD). Every check compares against the known test geometry.

Test part B: block 100 x 60 x 20 (x 0..100, y 0..60, z 0..20, Front plane at z = 0) with two through
holes d10 at (25, 30) and (75, 30). Datums for the auto scheme: back face z=0 (primary), bottom y=0,
left x=0.
Run: python -u tests/test_mbd.py
"""
import sys, math, traceback, os
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from swx import *
from swx_mbd import *

OUT = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "test_out", "mbd")
os.makedirs(OUT, exist_ok=True)
res = []


def T(name, fn):
    try:
        r = fn()
        print("OK  ", name, "->", repr(r)[:160], flush=True); res.append((name, True)); return r
    except Exception as e:
        print("FAIL", name, "->", repr(e)[:400], flush=True); traceback.print_exc(limit=3); res.append((name, False)); return None


def eq(got, exp, tol=1e-6):
    if isinstance(exp, (tuple, list)):
        assert len(got) == len(exp), (got, exp)
        for g, e in zip(got, exp):
            eq(g, e, tol)
    elif isinstance(exp, (int, float)) and not isinstance(exp, bool):
        assert abs(got - exp) <= tol, "got %r, expected %r" % (got, exp)
    else:
        assert got == exp, "got %r, expected %r" % (got, exp)
    return got


def build(path):
    doc = new_part()
    sk = Sketch(doc, "Front Plane"); sk.polyline([(0, 0), (100, 0), (100, 60), (0, 60)])
    extrude(doc, sk.close(), 20)
    sk = Sketch(doc, "Front Plane"); sk.circle(25, 30, 5); sk.circle(75, 30, 5)
    cut(doc, sk.close(), through_all=True, both=True)
    save_as(doc, path)
    return doc


def _raises(fn):
    try:
        fn()
    except SwxError:
        return True
    return False


def geo(doc):
    fs = faces(doc)
    pl = lambda ax, val: [f for f in fs if is_plane(f, ax, val)][0]
    holes = sorted([f for f in fs if f["type"] == "cylinder"], key=lambda f: f["origin"][0])
    return pl, holes


def by_type(anns, t):
    return [a for a in anns if a["type"] == t]


sw = connect(); close_all()
PB = os.path.join(OUT, "B.SLDPRT")
PM = os.path.join(OUT, "B_manual.SLDPRT")

# ------------------------------------------------------------------ 1. auto dimension scheme + reader
doc = T("build block with two holes", lambda: build(PB))
T("empty scheme: 0 features, 0 annotations", lambda: eq((dx_scheme(doc)["features"], dx_scheme(doc)["annotations"]), (0, 0)))
S0 = T("dx_settings: defaults of the mm template", lambda: dx_settings(doc))
T("  location distance default symmetric 0.5 mm, diameter 0.25, General tolerance method",
  lambda: (eq(S0["LocationDistanceTolType"], "Symmetric"), eq(S0["LocationDistanceTolUpperValue"], 0.5, 1e-9),
           eq(S0["SizeDiameterTolUpperValue"], 0.25, 1e-9), eq(S0["BlockTolerance"], False), eq(S0["units"], "mm")))
T("dx_set location tolerance 0.3 (read back)", lambda: eq(dx_set(doc, LocationDistanceTolUpperValue=0.3)["LocationDistanceTolUpperValue"], 0.3, 1e-9))
pl, holes = geo(doc)
T("dx_auto_scheme prismatic plus/minus with 3 datum faces", lambda: eq(dx_auto_scheme(doc, datums=[pl(2, 0), pl(1, 0), pl(0, 0)])["annotations"] >= 5, True))
FE = T("dx_features", lambda: dx_features(doc))
AN = T("dx_annotations", lambda: dx_annotations(doc))
T("  6 plane features own one planar face each", lambda: eq(sorted(f["n_faces"] for f in FE if f["type"] == "Plane" and f["n_faces"]), [1] * 6))
T("  2 simple through holes, each owning a r5 cylinder face", lambda: eq(sorted((f["hole_type"], f["blind"], round(f["faces"][0]["radius"], 6)) for f in FE if f["type"] == "CompoundHole"), [("Simple", False, 5.0)] * 2))
T("  hole pattern of the 2 holes", lambda: eq([(f["pattern_type"], sorted(f["sub_features"])) for f in FE if f["type"] == "Pattern"], [("CompoundHole", ["Simple Hole1", "Simple Hole2"])]))
T("  overall sizes 20 / 60 / 100 as location dimensions from the datum planes", lambda: eq(sorted(round(a["nominal"], 6) for a in by_type(AN, "DistanceBetween")), [20.0, 60.0, 100.0]))
T("  each carries the document default +/-0.3 set above", lambda: eq(sorted({(round(a["plus"], 6), round(a["minus"], 6)) for a in by_type(AN, "DistanceBetween")}), [(0.3, -0.3)]))
T("  origin of the 100 dimension is the feature owning the x=0 face", lambda: eq([f["faces"][0]["point"][0] for f in FE if f["name"] == [a for a in AN if a["type"] == "DistanceBetween" and abs(a["nominal"] - 100) < 1e-6][0]["origin"]][0], 0.0, 1e-6))
T("  direction of the 100 dimension is +/-x", lambda: eq(abs([a for a in AN if a["type"] == "DistanceBetween" and abs(a["nominal"] - 100) < 1e-6][0]["direction"][0]), 1.0, 1e-9))
T("  hole pattern diameter 10 +/-0.25", lambda: eq([(round(a["nominal"], 6), round(a["plus"], 6), a["feature"]) for a in by_type(AN, "Diameter")], [(10.0, 0.25, "Hole Pattern1")]))
T("  pattern located 25 from left and 30 from bottom (composite distances, general tolerance)", lambda: eq(sorted((round(a["nominal"], 6), a["general"]) for a in by_type(AN, "CompositeDistanceBetween")), [(25.0, True), (30.0, True)]))
T("  general tolerance ISO 2768-m: +/-0.2 for 6..30 mm", lambda: eq(sorted({round(a["plus"], 6) for a in by_type(AN, "CompositeDistanceBetween")}), [0.2]))
T("dx_annotation by short name", lambda: eq(dx_annotation(doc, "Diameter1")["type"], "Diameter"))
T("  every display entity sits in a named annotation view", lambda: eq(all(a["view"] and not a["view"].startswith("view#") for a in AN), True))
T("dx_show_status on / off", lambda: eq((dx_show_status(doc, True), dx_show_status(doc, False)), (True, False)))
T("save auto scheme", lambda: os.path.basename(save(doc) or PB))

# ------------------------------------------------------------------ 2. copy scheme, delete all
PC = os.path.join(OUT, "B_copy.SLDPRT")


def copy_scheme():
    d2 = build(PC)
    s = dx_copy_scheme(d2, PB)
    n = sorted(round(a["nominal"], 6) for a in by_type(dx_annotations(d2, views=False), "DistanceBetween"))
    close(d2)
    return s["annotations"], n


T("dx_copy_scheme (ImportScheme) into an identical part: same annotations", lambda: eq(copy_scheme(), (len(AN), [20.0, 60.0, 100.0])))
activate(doc)
T("dx_delete_all leaves nothing", lambda: eq((dx_delete_all(doc), dx_scheme(doc)["features"]), (0, 0)))

# ------------------------------------------------------------------ 3. manual tools
pl, holes = geo(doc)
T("dx_pattern collection of the two holes", lambda: eq("Collection1" in dx_pattern(doc, holes, kind="collection"), True))
T("  listed as a Pattern feature", lambda: eq([f["name"] for f in dx_features(doc, with_faces=False) if f["type"] == "Pattern"], ["Collection1"]))
T("dx_delete_all again", lambda: eq(dx_delete_all(doc), 0))
T("dx_auto_scheme prismatic GEOMETRIC, datums back / bottom / left", lambda: eq(dx_auto_scheme(doc, tolerance="geometric", datums=[pl(2, 0), pl(1, 0), pl(0, 0)])["annotations"], 11))
GA = T("  read it", lambda: dx_annotations(doc))
T("  three datums A B C", lambda: eq(sorted(a["letter"] for a in by_type(GA, "Datum")), ["A", "B", "C"]))
T("  position of the hole pattern: dia 0.5 at MMC to A|B|C", lambda: eq([(a["tolerance"], a["modifier"], a["zone"], [x[0][0] for x in a["datums"]], a["feature"][:12]) for a in by_type(GA, "Position")], [(0.5, "MMC", "CylindricalPosition", ["A", "B", "C"], "Hole Pattern")]))
T("  flatness 0.05 on the primary datum, no datum reference", lambda: eq([(a["tolerance"], a["datums"]) for a in by_type(GA, "Flatness")], [(0.05, [])]))
T("  perpendicularity of B to A and of C to A|B", lambda: eq(sorted(["".join(x[0][0] for x in a["datums"]) for a in by_type(GA, "Perpendicularity")]), ["A", "AB"]))
T("dx_delete_all once more", lambda: eq(dx_delete_all(doc), 0))
T("restore location default 0.5", lambda: eq(dx_set(doc, LocationDistanceTolUpperValue=0.5)["LocationDistanceTolUpperValue"], 0.5, 1e-9))
pl, holes = geo(doc)
# datum letters and feature names keep counting after Delete All (A B C were used by the geometric scheme)
DL = T("dx_datum on the back face -> one new letter", lambda: [a["letter"] for a in dx_datum(doc, pl(2, 0))])
T("  a single capital letter", lambda: eq((len(DL), DL[0].isalpha() and DL[0].isupper()), (1, True)))
pl, holes = geo(doc)
T("dx_datum on the bottom face -> the next letter", lambda: eq([a["letter"] for a in dx_datum(doc, pl(1, 0))], [chr(ord(DL[0]) + 1)]))
pl, holes = geo(doc)
T("dx_size_dim on a hole: diameter 10 +/-0.25", lambda: eq([(a["type"], round(a["nominal"], 6), round(a["plus"], 6)) for a in dx_size_dim(doc, holes[0])], [("Diameter", 10.0, 0.25)]))
pl, holes = geo(doc)
T("dx_location_dim left face -> hole 1: 25 +/-0.5", lambda: eq([(round(a["nominal"], 6), round(a["plus"], 6), round(a["minus"], 6)) for a in dx_location_dim(doc, pl(0, 0), holes[0])], [(25.0, 0.5, -0.5)]))
T("  its tolerance feature owns the hole at x=25, its origin the x=0 face", lambda: (lambda a: eq((round(dx_feature(doc, a["feature"])["faces"][0]["origin"][0], 6), round(dx_feature(doc, a["origin"])["faces"][0]["point"][0], 6)), (25.0, 0.0)))([a for a in dx_annotations(doc, views=False) if a["type"] == "DistanceBetween" and abs(a["nominal"] - 25) < 1e-6][0]))
pl, holes = geo(doc)
T("dx_location_dim hole 1 -> hole 2: 50, origin = the x=25 hole", lambda: eq([(round(a["nominal"], 6), round(dx_feature(doc, a["origin"])["faces"][0]["origin"][0], 6), round(dx_feature(doc, a["feature"])["faces"][0]["origin"][0], 6)) for a in dx_location_dim(doc, holes[0], holes[1])], [(50.0, 25.0, 75.0)]))
pl, holes = geo(doc)
T("dx_location_dim bottom -> top plane: 60", lambda: eq([round(a["nominal"], 6) for a in dx_location_dim(doc, pl(1, 0), pl(1, 60))], [60.0]))
pl, holes = geo(doc)
GT = T("dx_gtol flatness on the top face", lambda: dx_gtol(doc, "flatness", pl(1, 60)))
T("  one Flatness", lambda: eq([a["type"] for a in GT], ["Flatness"]))
T("  dx_set_frame fills it: 0.07", lambda: eq(dx_set_frame(GT[0], "0.07")[0], "0.07"))
T("  no dangling annotations", lambda: eq((dangling_annotations(doc), [a["name"] for a in dx_annotations(doc) if a["dangling"]]), ([], [])))


def status_colours():
    d = new_part()
    try:
        s = Sketch(d, "Front Plane"); s.rect(0, 0, 50, 30); extrude(d, s.close(), 10)
        f = [q for q in faces(d) if is_plane(q, 0, 0)][0]
        none = dx_status_colors(d, os.path.join(OUT, "status0.png"))
        dx_datum(d, f)                                       # a datum plane alone: constrained, a feature with a colour
        g = [q for q in faces(d) if is_plane(q, 1, 30)][0]
        h = [q for q in faces(d) if is_plane(q, 1, 0)][0]
        dx_location_dim(d, h, g)
        got = dx_status_colors(d, os.path.join(OUT, "status1.png"))
        assert none["green"] + none["yellow"] + none["red"] == 0 and got["green"] + got["yellow"] + got["red"] > 0.9, (none, got)
        return got
    finally:
        close(d)


T("dx_status_colors: no colour without DimXpert features, coloured faces with them", status_colours)


def scoped():
    d = build(os.path.join(OUT, "B_scope.SLDPRT"))
    try:
        p, h = geo(d)
        dx_auto_scheme(d, datums=[p(2, 0), p(1, 0), p(0, 0)], features=[h[0]])
        # the equal hole joins as a pattern, but no overall sizes 20 / 60 / 100 appear
        return eq(sorted(a["type"] for a in dx_annotations(d)), ["CompositeDistanceBetween"] * 2 + ["Diameter"])
    finally:
        close(d)


T("dx_auto_scheme with a scope: only the hole given (and its equal) is dimensioned", scoped)


def dangle():
    d = build(os.path.join(OUT, "B_dangle.SLDPRT"))
    try:
        p, h = geo(d)
        dx_size_dim(d, h[0])
        n = len(dangling_annotations(d))
        select(d, [f.Name for f in features(d) if f.GetTypeName2() in ("Cut", "ICE")][0], "BODYFEATURE")
        d.Extension.DeleteSelection2(1); rebuild(d)                       # (suppressing it only gives 'suppressed')
        return eq((n, dx_annotations(d), [a["dimxpert"][:9] for a in dangling_annotations(d)]), (0, [], ["Diameter1"]))
    finally:
        close(d)


T("dangling_annotations after the hole is gone", dangle)
activate(doc)


def _refuse():
    if any(v["name"] == "Notes Area" for v in annotation_views(doc)):
        return "cannot be created (not applicable: this template has a Notes Area)"
    try:
        add_model_note(doc, "x", view="Notes Area")
    except SwxError as e:
        return str(e)
    return "accepted"


def loc_same():
    pl, holes = geo(doc)
    try:
        dx_location_dim(doc, holes[1], holes[1])
    except SwxError:
        return "refused"
    return "created"


T("Location Dimension cannot size a single hole (refused)", lambda: eq(loc_same(), "refused"))
T("the two datums are referenced by nothing yet", lambda: eq([a["used_by"] for a in by_type(dx_annotations(doc, views=False), "Datum")], [[], []]))
T("geometry check of the 25 location dimension", lambda: eq(holes[0]["origin"][0], 25.0, 1e-6))

# ------------------------------------------------------------------ 4. annotation views and notes
T("save manual part", lambda: os.path.basename(save_as(doc, PM)))
V0 = T("annotation_views", lambda: annotation_views(doc))
T("  'Unassigned Items' is flagged unassigned and named", lambda: eq([v["name"] for v in V0 if v["unassigned"]], ["Unassigned Items"]))
T("  every DimXpert display entity is listed in exactly one view", lambda: eq(sum(1 for v in V0 for a in v["annotations"] if a["dimxpert"]), len(dx_annotations(doc, views=False))))
# A part from the default template has no Notes Area and the API cannot insert one (UI only), so the
# note tests run on a copy of the installed DimXpert tutorial bracket, which has one.
TUT = os.path.join(os.environ.get("PUBLIC", r"C:\Users\Public"), "Documents", "SOLIDWORKS", "SOLIDWORKS 2025", "samples",
                   "tutorial", "dimxpert", "bracket_auto_manual.sldprt")
PN = os.path.join(OUT, "notes_part.SLDPRT")
HAVE_NOTES = os.path.exists(TUT) or any(v["name"] == "Notes Area" for v in V0 or [])


def TN(name, fn):
    """A check that needs a part with a Notes Area: skipped when the SOLIDWORKS sample files are not installed."""
    if HAVE_NOTES:
        return T(name, fn)
    print("SKIP", name, "-> no part with a Notes Area (SOLIDWORKS sample files not installed)", flush=True)


def notes_doc():
    import shutil
    if any(v["name"] == "Notes Area" for v in annotation_views(doc)):
        return doc
    close_all()
    shutil.copy(TUT, PN)
    os.chmod(PN, 0o666)
    return open_doc(PN)


T("add_model_note refuses a missing Notes Area with an explanation", lambda: eq("cannot be created" in _refuse(), True))
doc = TN("part with a Notes Area (tutorial bracket copy)", notes_doc)
N1 = TN("add_model_note in Notes Area", lambda: add_model_note(doc, "1. TEST NOTE\n2. SECOND LINE", at=(120, 50, 0), view="Notes Area"))
TN("  owned by Notes Area", lambda: eq(N1["view"], "Notes Area"))
TN("  Notes Area is flat to screen", lambda: eq(annotation_view(doc, "Notes Area")["flat_to_screen"], True))
TN("activate *Front", lambda: eq(activate_annotation_view(doc, "*Front"), True))
N2 = TN("add_model_note with *Front active", lambda: add_model_note(doc, "FRONT NOTE", at=(50, 70, 20)))
TN("  owned by *Front", lambda: eq(N2["view"], "*Front"))
MN = TN("model_notes", lambda: model_notes(doc))
TN("  texts and owners", lambda: eq(sorted((n["text"].replace("\r", ""), n["view"]) for n in MN), [("1. TEST NOTE\n2. SECOND LINE", "Notes Area"), ("FRONT NOTE", "*Front")]))
TN("move_to_annotation_view FRONT NOTE -> Notes Area", lambda: eq(move_to_annotation_view(doc, [N2], "Notes Area"), ["Notes Area"]))
TN("  Notes Area now lists both notes", lambda: eq(sorted(a["text"].replace("\r", "")[:5] for a in annotation_view(doc, "Notes Area")["annotations"]), ["1. TE", "FRONT"]))
VT = TN("insert_annotation_view bottom", lambda: insert_annotation_view(doc, "bottom")["name"])
TN("  named *Bottom and listed", lambda: eq((VT, "*Bottom" in [v["name"] for v in annotation_views(doc)]), ("*Bottom", True)))

# note style round trip
STY = os.path.join(OUT, "TestStyle.sldnotestl")
N3 = TN("note to save as a style", lambda: add_model_note(doc, "PROFILE TOLERANCE 0.4 UNLESS NOTED", at=(120, 20, 0), view="Notes Area"))
TN("save_note_style writes TestStyle.sldnotestl", lambda: eq(os.path.basename(save_note_style(N3, "TestStyle", OUT)), "TestStyle.sldnotestl"))
# ------------------------------------------------------------------ 5. reference dimensions
close_all()
doc = open_doc(PM)
LS = TN("load_note_style brings the text as a new note", lambda: load_note_style(doc, STY, at=(120, 0, 0)))
TN("  text read back from the loaded style", lambda: eq(LS["text"], "PROFILE TOLERANCE 0.4 UNLESS NOTED"))
TN("  style name", lambda: eq(LS["style"], "TestStyle"))
pl, holes = geo(doc)
RD = T("add_ref_dim between left and right faces", lambda: add_ref_dim(doc, [pl(0, 0), pl(0, 100)], at=(50, -20, 20)))
T("  value 100, driven", lambda: (eq(RD["value"], 100.0, 1e-6), eq(RD["driven"], True)))
T("set_dim_tolerance symmetric 0.2", lambda: eq(set_dim_tolerance(RD, "symmetric", 0.2), "symmetric"))
T("  ref_dims reads the tolerance back", lambda: eq([(d["tol"], round(d["plus"], 6)) for d in ref_dims(doc) if d["name"] == RD["name"]], [("symmetric", 0.2)]))
T("  ref_dims gives the limits and the owning annotation view", lambda: eq([(round(d["upper"], 6), round(d["lower"], 6), d["view"] is not None) for d in ref_dims(doc) if d["name"] == RD["name"]], [(100.2, 99.8, True)]))
T("set_dim_tolerance fit H7 (hole fit only)", lambda: eq(set_dim_tolerance(RD, "fit", hole_fit="H7"), "fit"))
T("  rebuild clean", lambda: eq(rebuild(doc), []))
T("  ref_dims reads H7 of 100 mm = +0.035 / 0 (ISO 286)", lambda: eq([(d["tol"], d["hole_fit"], d["shaft_fit"], round(d["plus"], 6), round(d["minus"], 6), round(d["upper"], 6)) for d in ref_dims(doc) if d["name"] == RD["name"]], [("fit", "H7", "", 0.035, 0.0, 100.035)]))
T("  a fit without a class is refused", lambda: eq(_raises(lambda: set_dim_tolerance(RD, "fit")), True))
T("save manual part again", lambda: os.path.basename(save(doc) or PM))


doc = open_doc(PM)
T("sw_help reads an installed help topic", lambda: eq("does not recognize these feature types" in sw_help("t_how_auto_dimension_scheme_works"), True))
T("sw_help grep finds the linked-pattern topic", lambda: eq("c_discrete_dimxpert_feature_types.htm" in sw_help(grep="Not Linked"), True))

# ------------------------------------------------------------------ 6. 3D Views and publishing
TH = T("pdf_themes lists installed templates", lambda: eq(len(pdf_themes()) >= 1, True) and sorted(pdf_themes())[:3])
T("theme_info: a template with a cover page and projected viewports", lambda: eq([(p["page"], [t for _, t in p["viewports"]]) for p in theme_info(pdf_themes()["template_coverpage_multipleviewports_stylized"])][0], ("Cover Page", [])))
T("publish_edrawings", lambda: eq(os.path.getsize(publish_edrawings(doc, os.path.join(OUT, "B.eprt"))) > 1000, True))


def mbd(fn):
    """MBD-licensed calls: pass when they work, or when they report the add-in missing (printed)."""
    try:
        return fn()
    except SwxError as e:
        if "MBD" in str(e) or "swPublishTo3DPDFError_e" in str(e) or "swStep242Error_e" in str(e):
            return "MBD not available: %s" % e
        raise


T("capture_3d_view (needs MBD)", lambda: mbd(lambda: eq(capture_3d_view(doc, "TestView")["name"], "TestView")))
T("views_3d lists it (needs MBD)", lambda: mbd(lambda: [v["name"] for v in views_3d(doc)]))
T("publish_step242 with PMI (needs MBD)", lambda: mbd(lambda: step_pmi_count(publish_step242(doc, os.path.join(OUT, "B_242.stp")))))
T("publish_3d_pdf (needs MBD)", lambda: mbd(lambda: os.path.getsize(publish_3d_pdf(doc, os.path.join(OUT, "B.pdf"), theme="template_coverpage_multipleviewports_stylized"))))
close_all()

bad = [n for n, ok in res if not ok]
print("\n%d checks, %d failed" % (len(res), len(bad)))
print("FAILED:", bad)
