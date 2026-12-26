import sys, os
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from swx import *
OUT = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "test_out")
sw = connect(); close_all()
pb = os.path.join(OUT, "blk.SLDPRT")
a = new_assembly(); save_as(a, os.path.join(OUT, "contact.SLDASM")); T = a.GetTitle().split(".")[0]
b1 = add_component(a, pb, fixed=True); b2 = add_component(a, pb, (70, 0, 0))
for pl in ("Top Plane", "Front Plane"):
    mate(a, (pl+"@blk-1@"+T, "PLANE"), (pl+"@blk-2@"+T, "PLANE"), "coincident", align="aligned")
m = mate(a, ("Right Plane@blk-1@"+T, "PLANE"), ("Right Plane@blk-2@"+T, "PLANE"), "distance", 70.0)
print("xf", comp_transform(b2)[1], "entities", mate_entities(a, m.Name), "mate_errors", mate_errors(a))
free, hit, why = first_contact(a, lambda v: set_dim(a, "D1@"+m.Name, v), 70.0, 10.0, 7.0, tol=1e-5)
print("free", free, "hit", hit, why[0], why[1][0][:2])
d = cast(sw.GetOpenDocumentByName(pb), "IModelDoc2"); print("override flag plain part:", mass_props(d)["mass_overridden"])
close_all()
# a part that carries an ASSIGNED mass and centre of mass: mass_props must return them and set the flag
d = new_part(); sk = Sketch(d, "Front Plane"); sk.rect(0, 0, 40, 30); extrude(d, sk.close(), 20); set_density(d, 1.0)
mp = cast(d.Extension.CreateMassProperty2(), "IMassProperty2")
o = cast(mp.GetOverrideOptions(), "IMassPropertyOverrideOptions"); o.OverrideMass = True; o.OverrideCenterOfMass = True
assert o.SetOverrideMassValue(0.1) and o.SetOverrideCenterOfMassValue(dbl_array([0.005, 0.015, 0.010]), ""), "values refused"
assert mp.SetOverrideOptions(o, K.swThisConfiguration, None), "could not assign mass and centre of mass"
r = mass_props(d); print("override flag, assigned 100 g at (5, 15, 10):", r["mass_overridden"], r["mass_g"], r["com_mm"])
assert r["mass_overridden"] and abs(r["mass_g"] - 100.0) < 1e-6 and near(r["com_mm"], (5, 15, 10), 1e-6), r
close_all()
