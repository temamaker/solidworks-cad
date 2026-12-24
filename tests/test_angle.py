import sys, os, math
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from swx import *
OUT = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "test_out")
sw = connect(); print("proc", sw_process(), "dialogs", sw_dialogs())
pb, pp = os.path.join(OUT, "blk.SLDPRT"), os.path.join(OUT, "pin.SLDPRT")
a = new_assembly(); save_as(a, os.path.join(OUT, "ang.SLDASM"))
T = a.GetTitle().split(".")[0]
blk = add_component(a, pb, fixed=True); b2 = add_component(a, pb, (60, 10, 40))
h1 = [f for f in faces(blk) if f["type"]=="cylinder"][0]; h2 = [f for f in faces(b2) if f["type"]=="cylinder"][0]
print(mate(a, h1["obj"], h2["obj"], "concentric").Name, flush=True)
f1 = [f for f in faces(blk) if is_plane(f,2,20)][0]; f2 = [f for f in faces(b2) if is_plane(f,2,0)][0]
print(mate(a, f1["obj"], f2["obj"], "coincident").Name, comp_transform(b2), flush=True)
save(a)
for al in ("aligned", "anti", "closest"):
    try:
        m = mate(a, ("Top Plane@blk-1@"+T, "PLANE"), ("Top Plane@blk-2@"+T, "PLANE"), "angle", 10.0, align=al)
        r, t = comp_transform(b2)
        print(al, m.Name, "x-axis", [round(v,4) for v in r[0]], "angle", round(math.degrees(math.atan2(r[0][1], r[0][0])),3), rebuild(a), flush=True)
        set_dim(a, "D1@"+m.Name, 25.0); rebuild(a); r,_ = comp_transform(b2); print("   ->25:", round(math.degrees(math.atan2(r[0][1], r[0][0])),3))
        delete_feature(a, m.Name)
    except Exception as e:
        print(al, "FAILED", repr(e)[:200], flush=True)
print(plane_info(cast(sw.GetOpenDocumentByName(pb), "IModelDoc2"), "Top Plane"))
print("proc", sw_process())
