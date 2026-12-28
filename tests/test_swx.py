import sys, math, traceback, os
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from swx import *
OUT = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "test_out")
os.makedirs(OUT, exist_ok=True)
res = []
def T(name, fn):
    try:
        r = fn(); print("OK  ", name, "->", repr(r)[:260]); res.append((name, True)); return r
    except Exception as e:
        print("FAIL", name, "->", repr(e)[:400]); traceback.print_exc(limit=3); res.append((name, False)); return None

sw = connect(); close_all()
doc = new_part()
def prof():
    sk = Sketch(doc, "Front Plane")
    # 100x60 plate with a R20 rounded top-right corner
    sk.line(0,0,100,0); sk.line(100,0,100,40); sk.arc(80,40,100,40,80,60,ccw=True); sk.line(80,60,0,60); sk.line(0,60,0,0)
    return sk.close()
s1 = T("sketch1", prof)
T("extrude 20", lambda: extrude(doc, s1, 20).Name)
exp = (100*60 - (400 - math.pi*400/4))*20
T("volume check", lambda: (mass_props(doc)["volume_mm3"], exp))
def hole():
    top = find_faces(doc, lambda f: f["type"]=="plane" and near(f["normal"], (0,0,1)))[0]
    sk = Sketch(doc, top["obj"]); print("   to_sketch(30,30,20) =", sk.to_sketch(30,30,20), " to_model(30,30)=", sk.to_model(30,30))
    x,y = sk.to_sketch(30,30,20); sk.circle(x,y,10); return sk.close()
s2 = T("sketch2 on face", hole)
T("cut through", lambda: cut(doc, s2, through_all=True).Name)
T("volume check2", lambda: (mass_props(doc)["volume_mm3"], exp - math.pi*100*20))
T("fillet 4 vertical edge", lambda: fillet(doc, [e["obj"] for e in find_edges(doc, lambda e: e["type"]=="line" and near(e["p1"][:2], (0,0)) and near(e["p2"][:2], (0,0)))], 5).Name)
T("chamfer", lambda: chamfer(doc, [e["obj"] for e in find_edges(doc, lambda e: e["type"]=="line" and near(e["mid"], (100,20,20), 0.01))], 3).Name)
T("offset plane", lambda: offset_plane(doc, "Top Plane", 80).Name)
def square_repair():
    d = new_part(); sk = Sketch(d, "Front Plane"); real = sk.m
    class Squares:                                    # a rectangle tool that makes squares
        def __getattr__(self, n): return getattr(real, n)
        def CreateCornerRectangle(self, a, b, c, x, y, z): return real.CreateCornerRectangle(a, b, c, min(x, y), min(x, y), z)
    sk.m = Squares(); sk.rect(0, 0, 40, 30); sk.m = real
    extrude(d, sk.close(), 20); v = mass_props(d)["volume_mm3"]; n = len(edges(d)); close(d)
    assert abs(v - 24000) < 1e-6 and n == 12, (v, n)
    return v
T("Sketch.rect repairs a rectangle that came out square", square_repair)
def planes():
    d = new_part(); out = []
    for dist, flip, z in ((12, False, 12), (12, True, -12), (-12, False, -12), (-12, True, 12)):
        f = offset_plane(d, "Front Plane", dist, flip)
        got = cast(f.GetSpecificFeature2(), "IRefPlane").Transform.ArrayData[11] * 1e3
        assert abs(got - z) < 1e-6, (dist, flip, got)
        sk = Sketch(d, f.Name); sk.circle(0, 0, 3)
        e = extrude(d, sk.close(), 2, merge=False)
        out.append([round(b.GetBodyBox()[i] * 1e3, 3) for b in bodies(d) if b.Name == e.Name for i in (2, 5)])
    close(d)
    assert out == [[12, 14], [-12, -10], [-12, -10], [12, 14]], out
    return out
T("offset_plane: negative distance = other side; extrude still goes to +normal", planes)
def assigned():
    d = new_part(); sk = Sketch(d, "Front Plane"); sk.rect(0, 0, 20, 10); extrude(d, sk.close(), 10); set_density(d, 2.7)
    a = mass_props(d)
    mp = cast(d.Extension.CreateMassProperty2(), "IMassProperty2")
    o = cast(mp.GetOverrideOptions(), "IMassPropertyOverrideOptions"); o.OverrideMass = True
    assert o.SetOverrideMassValue(0.05) and mp.SetOverrideOptions(o, K.swThisConfiguration, None)
    b = mass_props(d); close(d)
    assert not a["mass_overridden"] and abs(a["mass_g"] - 5.4) < 1e-6 and b["mass_overridden"] and abs(b["mass_g"] - 50) < 1e-6, (a, b)
    return a["mass_g"], b["mass_g"]
T("mass_overridden when only the mass is assigned", assigned)
def boss2():
    sk = Sketch(doc, "Right Plane"); print("   right: to_sketch(0,10,5) =", sk.to_sketch(0,10,5))
    sk.circle(-10, 30, 6); return sk.close()
s3 = T("sketch3 right", boss2)
T("extrude midplane", lambda: extrude(doc, s3, 30, midplane=True, merge=False).Name)
T("bodies", lambda: len(bodies(doc)))
T("feature_tree", lambda: feature_tree(doc))
T("dims", lambda: dims(doc))
T("set_global", lambda: (set_global(doc, "A", 25), equations(doc)))
T("add_equation", lambda: (add_equation(doc, '"D1@Boss-Extrude1" = "A"'), equations(doc), mass_props(doc)["volume_mm3"]))
T("set_global change", lambda: (set_global(doc, "A", 30), equations(doc), dims(doc).get("D1@Boss-Extrude1@Part1.SLDPRT"), bbox(doc)))
T("rebuild errors", lambda: rebuild(doc))
T("set_density", lambda: (set_density(doc, 2.7), mass_props(doc)))
T("set_material", lambda: (set_material(doc, "AISI 1020"), mass_props(doc)["density_g_cm3"]))
T("faces", lambda: [(f["type"], round(f["area"],1)) for f in faces(doc)][:8])
T("edges", lambda: [(e["type"], round(e["length"],2)) for e in edges(doc)][:8])
def meas():
    fs = find_faces(doc, lambda f: f["type"]=="plane" and abs(f["normal"][0])==1)
    return measure(doc, [fs[0]["obj"], fs[1]["obj"]])
T("measure", meas)
T("snapshot", lambda: snapshot(doc, os.path.join(OUT, "iso.png")))
def snap_box():
    # zoom on the region around the hole in every standard view: the model must fill the picture
    # (regression: the box used to be passed in model space, which is right for 'front' only and
    # gave an empty picture in iso / top / back ...)
    from PIL import Image
    out = {}
    for vw in ("front", "back", "top", "bottom", "left", "right", "iso"):
        im = Image.open(snapshot(doc, os.path.join(OUT, "box_%s.png" % vw), vw, (700, 500), box=((15, 15, 0), (45, 45, 20)))).convert("L")
        px = im.load(); w, h = im.size
        pts = [(x, y) for x in range(0, w, 5) for y in range(0, h, 5)]
        out[vw] = round(sum(1 for q in pts if px[q] < 190) / len(pts), 2)
        assert out[vw] > 0.3, "view %s: model covers only %s of the picture" % (vw, out)
    return out
T("snapshot box= in every view", snap_box)
T("contact_sheet", lambda: contact_sheet(doc, os.path.join(OUT, "sheet.png")))
T("configs", lambda: (configs(doc), active_config(doc), add_config(doc, "B"), configs(doc)))
T("config dim", lambda: (set_dim(doc, "D1@Fillet1", 8), rebuild(doc), mass_props(doc)["volume_mm3"], show_config(doc, "Default"), mass_props(doc)["volume_mm3"]))
T("suppress", lambda: (suppress(doc, "Chamfer1"), feature_tree(doc)[-6:]))
p = os.path.join(OUT, "t1.SLDPRT")
T("save_as", lambda: save_as(doc, p))
T("close/open", lambda: (close(doc), open_doc(p).GetTitle()))
doc = active_doc()
T("sketch_segments", lambda: sketch_segments(doc, "Sketch1"))
# revolve + shell + mirror in a second part
doc2 = new_part()
def rv():
    sk = Sketch(doc2, "Front Plane"); sk.centerline(0,0,0,50); sk.polyline([(0,0),(30,0),(30,40),(0,40)]); return sk.close()
s = T("rev sketch", rv)
T("revolve", lambda: (revolve(doc2, s).Name, mass_props(doc2)["volume_mm3"], math.pi*900*40))
T("shell", lambda: (shell(doc2, [f["obj"] for f in find_faces(doc2, lambda f: f["type"]=="plane" and near(f["normal"], (0,1,0)))], 2).Name, mass_props(doc2)["volume_mm3"], math.pi*900*40 - math.pi*28*28*38))
def lug():
    sk = Sketch(doc2, "Top Plane"); sk.rect(30-2, -5, 45, 5); return sk.close()
s = T("lug sketch", lug)
T("lug extrude", lambda: extrude(doc2, s, 10, reverse=False).Name)
T("lug bbox", lambda: bbox(doc2))
T("mirror", lambda: (mirror(doc2, "Right Plane", ["Boss-Extrude1"]).Name, bbox(doc2)))
# assembly
a = new_assembly()
T("add comp", lambda: add_component(a, p).Name2)
T("add comp2", lambda: add_component(a, p, (50,10,5)).Name2)
T("components", lambda: [(c.Name2, c.IsFixed()) for c in components(a)])
T("asm mass", lambda: mass_props(a))
def asm_bbox():
    b = bbox(a)                                   # two copies of the part, the second moved by (50, 10, 5)
    pb = bbox(cast(components(a)[0].GetModelDoc2(), "IModelDoc2"))
    size = tuple(round(b[1][i] - b[0][i], 6) for i in range(3))
    exp = tuple(round(pb[1][i] - pb[0][i] + d, 6) for i, d in enumerate((50, 10, 5)))
    assert size == exp, (b, pb, size, exp)
    return b
T("bbox on an assembly document = union of the component boxes", asm_bbox)
def surf_kinds():
    d = new_part()
    sk = Sketch(d, "Front Plane"); sk.rect(0, 0, 40, 30); extrude(d, sk.close(), 10)
    ns, ne = len(faces(d)), len(edges(d))
    assert (ns, ne) == (6, 12) and len(bodies(d, "surface")) == 0 and len(faces(d, kind="surface")) == 0, (ns, ne)
    assert len(faces(d, kind="all")) == 6 and len(edges(d, kind="all")) == 12 and "body" in edges(d, kind="all")[0]
    close(d); return ns, ne
T("faces/edges/bodies kind= solid | surface | all", surf_kinds)
T("interferences", lambda: interferences(a))
T("mates", lambda: mates(a))
print("\nFAILED:", [n for n, ok in res if not ok])
