import sys, os, math
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from swx import *
OUT = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "test_out")
sw = connect(); close_all()
# two simple parts: block 40x30x20 with hole d10 at centre; pin d10 x 50
d = new_part(); sk = Sketch(d, "Front Plane"); sk.rect(0,0,40,30); sk.circle(20,15,5); extrude(d, sk.close(), 20)
pb = save_as(d, os.path.join(OUT, "blk.SLDPRT")); close(d)
d = new_part(); sk = Sketch(d, "Front Plane"); sk.circle(0,0,5); extrude(d, sk.close(), 50)
pp = save_as(d, os.path.join(OUT, "pin.SLDPRT")); close(d)
a = new_assembly()
blk = add_component(a, pb, fixed=True); print("blk xf", comp_transform(blk))
pin = add_component(a, pp, (100,80,60)); print("pin xf0", comp_transform(pin))
print("comps", [(c.Name2, c.IsFixed()) for c in components(a)])
hole = [f for f in faces(blk) if f["type"]=="cylinder"][0]
shaft = [f for f in faces(pin) if f["type"]=="cylinder"][0]
print("mate1", mate(a, hole["obj"], shaft["obj"], "concentric").Name)
bf = [f for f in faces(blk) if f["type"]=="plane" and near(f["normal"], (0,0,1))][0]
pf = [f for f in faces(pin) if f["type"]=="plane" and near(f["normal"], (0,0,-1))][0]
print("mate2", mate(a, bf["obj"], pf["obj"], "distance", 7.0).Name)
print("pin xf", comp_transform(pin))
print("errors", rebuild(a), "mates", mates(a))
print("mass", mass_props(a))
print("interf", interferences(a))
print("dims", {k:v for k,v in dims(a).items()})
set_dim(a, "D1@Distance1", 12.0); rebuild(a); print("pin xf after", comp_transform(pin)[1], "com", mass_props(a)["com_mm"])
print("plane mate", mate(a, ("Top Plane@blk-1@"+a.GetTitle().split(".")[0], "PLANE"), ("Top Plane@pin-1@"+a.GetTitle().split(".")[0], "PLANE"), "parallel").Name)
print(contact_sheet(a, os.path.join(OUT, "asm.png")))
bf = [f for f in faces(blk) if f["type"]=="plane" and near(f["normal"], (0,0,1))][0]
pf = [f for f in faces(pin) if f["type"]=="plane" and near(f["normal"], (0,0,-1))][0]
print(measure(a, [bf["obj"], pf["obj"]]))
