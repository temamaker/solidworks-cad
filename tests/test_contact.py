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
