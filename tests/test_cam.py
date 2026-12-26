"""Tests of swx_cam on a block built here (120 x 80 x 30 mm, one 60 x 40 x 10 pocket, two dia 10
through holes). Each check states its tolerance.
    python -u tests/test_cam.py
Never writes to the Technology Database: the hash of the user's files is taken before CAM is loaded
and compared at the end. The path CAM reports is pointed at a copy and restored (that does NOT switch
the database in use, see modules/cam.md)."""
import sys, time, math, traceback, os, shutil
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import swx
from swx import *
from swx_cam import *
OUT = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "test_out", "cam")
os.makedirs(OUT, exist_ok=True)
res = []


def T(name, fn):
    try:
        r = fn(); print("OK  ", name, "->", repr(r)[:300]); res.append((name, True)); return r
    except Exception as e:
        print("FAIL", name, "->", repr(e)[:500]); traceback.print_exc(limit=4); res.append((name, False)); return None


def close_to(got, exp, tol_pct, what=""):
    err = abs(got - exp) / abs(exp) * 100 if exp else abs(got)
    assert err <= tol_pct, "%s: got %.6g, expected %.6g, error %.3g %% > %s %%" % (what, got, exp, err, tol_pct)
    return "%.6g (exp %.6g, %.2g%%)" % (got, exp, err)


def _refuses(fn):
    try:
        fn()
    except SwxError as e:
        return "refused: " + str(e)[:60]
    raise AssertionError("should have raised SwxError")


def cleanup():
    """Close only the documents made here (unsaved new parts and files under test_out/cam)."""
    for title, path, _ in open_docs():
        if not path or os.path.normcase(path).startswith(os.path.normcase(OUT)):
            try:
                app().ActivateDoc3(title, False, 0, 0); close(cast(app().ActiveDoc, "IModelDoc2"))
            except Exception as e:
                print("close:", title, e)


HASH0 = techdb_hash()                 # before CAM is loaded
print("TechDB hashes at start:", HASH0)


def t_hash_offline():
    p = os.path.join(OUT, "hash.tmp"); open(p, "wb").write(b"abc")
    h = techdb_hash([p]); assert h == {p: "900150983cd24fb0d6963f7d28e17f72"}, h          # md5("abc")
    installed = [x for x in techdb_files() if x not in h]
    assert not [x for x in techdb_changed(h) if x == p]
    open(p, "wb").write(b"abd"); ch = techdb_changed(h); os.remove(p); gone = techdb_changed(h)
    assert p in ch and p in gone and len(HASH0) >= 1, (ch, gone, installed)
    return "same / edited / deleted file told apart", len(HASH0)
T("techdb_hash / techdb_changed (offline)", t_hash_offline)

start_sw()
a = cam_load()
ORIG = techdb_get(a)
print("TechDB linked at start:", ORIG)
G = {}
try:
    cleanup()
    def t_techdb():
        cp = os.path.join(OUT, "TechDB-test.cwdb")
        if not os.path.exists(cp): shutil.copy2(ORIG, cp)
        old = techdb_set(cp, a)
        assert old == ORIG and os.path.normcase(techdb_get(a)) == os.path.normcase(cp)
        return techdb_get(a)
    T("techdb: link to a copy", t_techdb)
    T("techdb: missing file refused", lambda: _refuses(lambda: techdb_set(os.path.join(OUT, "nope.cwdb"), a)))

    def t_part():
        doc = new_part()
        sk = Sketch(doc, "Top Plane"); sk.rect(0, 0, 120, 80); n = sk.close(); G["sk"] = n; extrude(doc, n, 30, reverse=True)
        b = bbox(doc)
        assert near(b[1][1], 0, 1e-6) and near(b[0][1], -30, 1e-6), b       # top face on the Top Plane
        sk = Sketch(doc, "Top Plane"); sk.rect(30, 20, 90, 60); n = sk.close(); cut(doc, n, 10)
        sk = Sketch(doc, "Top Plane"); sk.circle(15, 40, 5); sk.circle(105, 40, 5); n = sk.close(); cut(doc, n, through_all=True)
        save_as(doc, os.path.join(OUT, "cam_block.SLDPRT"))
        G["doc"] = doc
        return bbox(doc)
    T("part: block with pocket and two holes", t_part)

    c = T("context", cam_ctx); G["c"] = c

    def t_machine():
        mi = machine_info(c)
        assert mi["name"] and mi["tools"], mi
        return mi["name"], mi["duty"], len(mi["tools"])
    T("machine: name, duty, tool crib", t_machine)
    T("post: missing .ctl refused", lambda: _refuses(lambda: set_post(c, r"C:\nope\x.ctl")))

    def t_post_sel():
        p = glob.glob(r"C:\ProgramData\SOLIDWORKS\SOLIDWORKS CAM *\Posts\Mill\FANUC*.ctl") or glob.glob(r"C:\ProgramData\SOLIDWORKS\SOLIDWORKS CAM *\Posts\Mill\*.ctl")
        return os.path.basename(set_post(c, p[0]))
    T("post: select", t_post_sel)

    def t_stock():
        s = stock_bbox(c, yp=2.0)
        assert sorted(round(x, 3) for x in s) == [32.0, 80.0, 120.0], s      # 2 mm on top (+Y = up here)
        return s
    T("stock: bounding box + 2 mm on top (exact)", t_stock)

    def t_afr():
        fs = afr(c)
        names = [f["name"] for f in fs]; G["feats"] = names
        pk = [n for n in names if "Pocket" in n and "Open" not in n]; hl = [n for n in names if "Hole" in n]
        assert len(pk) == 1 and len(hl) == 1, names       # one pocket, one hole GROUP (2 holes)
        d = [f["depth"] for f in fs if f["name"] == pk[0]][0]
        assert abs(d - 10.0) < 1e-6, d
        G["pocket"], G["hole"] = pk[0], hl[0]
        return names
    T("AFR: 1 pocket (depth 10 exact), 1 hole group", t_afr)

    def t_face_feat():
        assert not [n for n in G["feats"] if "Face" in n], G["feats"]      # AFR alone makes no face feature here
        n = insert_sketch_feature(c, "face", G["sk"], 2.0, reverse=True)
        G["face"] = n; return n, [f["name"] for f in features(c)]
    T("interactive feature: face feature from the outline sketch", t_face_feat)

    def t_strategy():
        f = [x for x in features(c) if x["name"] == G["pocket"]][0]
        other = [s for s in f["strategies"] if s == "Rough-Finish"][0]
        assert set_strategy(c, G["pocket"], other) == other
        return other, _refuses(lambda: set_strategy(c, G["pocket"], "No Such Strategy"))
    T("strategy: set Rough-Finish, unknown refused", t_strategy)

    def t_gop():
        names = gen_op_plan(c)
        G["ops"] = names
        kinds = [op_info(c, n)["kind"] for n in names]
        assert kinds.count("ICWFaceMillOp") == 1 and kinds.count("ICWRghMillOp") == 1 and "ICWDrillOp" in kinds, list(zip(names, kinds))
        G["faceop"] = names[kinds.index("ICWFaceMillOp")]; G["rough"] = names[kinds.index("ICWRghMillOp")]
        G["drill"] = names[kinds.index("ICWDrillOp")]
        return list(zip(names, kinds))
    T("operation plan: 1 face, 1 rough, drill present", t_gop)

    def t_face():
        n = G["faceop"]
        face_params(c, n, stepover_pct=70.0, first=2.0, max_cut=2.0, final=0.0, zigzag=True)
        generate(c, [n])
        i = op_info(c, n); G["fi"] = i
        D = i["tool_dia"]
        cl = [o for o in parse_cl(save_cl(c, os.path.join(OUT, "block.clt"))) if o["name"] == n][0]
        cuts = [m for m in cl["moves"] if m[0] == "feed" and abs(m[3][2] - m[4][2]) < 1e-6]
        levels = sorted(set(round(m[4][2], 3) for m in cuts)); G["levels"] = levels
        assert len(levels) == 1, levels                        # 2 mm of stock, max cut 2 mm -> one Z level
        # passes run along one side of the 120 x 80 face. Hand estimate per level: n passes, each at
        # least the bare side length and at most side + 3 D (run-on + run-off), plus (n-1) links.
        lo = hi = None
        for side, across in ((120.0, 80.0), (80.0, 120.0)):
            npass = max(1, math.ceil(across / (0.7 * D)))
            l, h = npass * side, npass * (side + 3.0 * D) + (npass - 1) * 0.7 * D + 2 * D
            lo = l if lo is None else min(lo, l); hi = h if hi is None else max(hi, h)
        assert lo <= i["feed_len"] <= hi, (i["feed_len"], lo, hi, D)
        return "feed length %.1f mm within hand band [%.0f, %.0f] (tool dia %.0f), level %s" % (i["feed_len"], lo, hi, D, levels)
    T("face mill: one Z level, feed length inside the hand-estimated band", t_face)

    def t_cl():
        p = save_cl(c, os.path.join(OUT, "block.clt"))
        cl = {o["name"]: cl_summary(o) for o in parse_cl(p)}; G["cl"] = cl
        s = cl[G["faceop"]]; i = G["fi"]
        return (close_to(s["feed_len"], i["feed_len"], 0.01, "CL feed length vs API"),
                close_to(s["feed_t"], i["feed_t"], 0.01, "sum(len/feed) vs API feed time"))
    T("face mill: time = sum(length / feed) from the CL file (0.01 %)", t_cl)

    def t_single_feed():
        s = G["cl"][G["faceop"]]; i = G["fi"]
        main = max(s["by_feed"].items(), key=lambda kv: kv[1])
        assert abs(main[0] - i["feed"]) < 0.01 * i["feed"], (main, i["feed"])     # dominant CL feed = op XY feed
        assert i["feed_t"] >= i["feed_len"] / i["feed"] * 0.999                    # slower plunge/links only add time
        return "XY feed %.1f carries %.0f of %.0f mm" % (main[0], main[1], s["feed_len"])
    T("face mill: dominant CL feed equals the operation XY feed (1 %)", t_single_feed)

    def t_feed_formula():
        i = G["fi"]
        nflutes = i["feed"] / (i["feed_per_tooth"] * i["spindle"])
        assert abs(nflutes - round(nflutes)) < 1e-3 and round(nflutes) >= 1, nflutes
        v = math.pi * i["tool_dia"] * i["spindle"] / 1000.0
        return "flutes %.0f" % nflutes, close_to(v, i["surface_speed"], 0.01, "pi D n vs SurfaceFeed")
    T("F = fpt x flutes x rpm, v = pi D n (0.01 %)", t_feed_formula)

    def t_all():
        generate(c)
        o = operations(c); G["all"] = o
        st = setup_times(c)
        s0 = st["setups"][0]
        tot = sum(x["feed_t"] + x["rapid_t"] for x in o)
        return (close_to(s0["toolpath"], tot, 0.01, "setup toolpath = sum(feed + rapid)"),
                close_to(s0["total"], s0["toolpath"] + s0["tool_change"], 0.001, "setup total"))
    T("all toolpaths; setup time = sum of op feed + rapid (0.01 %)", t_all)

    def t_rough_change():
        n = G["rough"]
        t0 = op_info(c, n)
        rough_params(c, n, stepover_pct=20.0); generate(c, [n])
        t1 = op_info(c, n)
        assert t1["feed_len"] > t0["feed_len"] * 1.2, (t0["feed_len"], t1["feed_len"])     # smaller stepover -> longer path
        return "%.0f -> %.0f mm" % (t0["feed_len"], t1["feed_len"])
    T("rough mill: 20 % stepover lengthens the path (> 20 %)", t_rough_change)

    def t_drill():
        i = op_info(c, G["drill"])
        cyc = [o for o in parse_cl(save_cl(c, os.path.join(OUT, "block.clt"))) if o["name"] == G["drill"]][0]["cycles"]
        assert any(x.startswith("DRILL") for x in cyc), cyc
        assert i["feed_len"] >= 2 * 30.0, i["feed_len"]          # two through holes of 30 mm
        return "feed %.1f mm, cycle %s" % (i["feed_len"], [x[:40] for x in cyc if x.startswith("DRILL")])
    T("drill: 2 through holes -> feed length >= 60 mm, DRILL cycle in CL", t_drill)

    def t_drill_cl():
        # regression: GOTOs inside CYCLE/ON..OFF used to be summed as feed moves at a stale feed
        n = G["drill"]
        drill_params(c, n, pecking=False); set_clearance(c, n, 5.0); generate(c, [n])
        i = op_info(c, n)
        cl = [o for o in parse_cl(save_cl(c, os.path.join(OUT, "block.clt"))) if o["name"] == n][0]
        s = cl_summary(cl)
        assert s["cycle_exact"], cl["cycles"]
        holes = [m for m in cl["moves"] if m[5] == "CYCLE"]
        assert len(holes) == 2 and abs(holes[0][2] - i["feed_len"] / 2) < 1e-3, holes
        return (close_to(s["feed_len"], i["feed_len"], 0.01, "cycle feed length"), close_to(s["feed_t"], i["feed_t"], 0.01, "cycle feed time"),
                close_to(s["rapid_len"], i["rapid_len"], 0.01, "cycle rapid length"))
    T("drill: CL cycle expanded per hole = API feed length, feed time, rapid length (0.01 %)", t_drill_cl)

    def t_cl_rapid():
        out = []
        for o in parse_cl(save_cl(c, os.path.join(OUT, "block.clt"))):
            i = op_info(c, o["name"]); s = cl_summary(o)
            if i["generated"] and s["cycle_exact"] and i["rapid_len"] > 0:
                out.append(close_to(s["rapid_len"], i["rapid_len"], 0.01, "rapid length of " + o["name"]))
        assert len(out) >= 2, out
        return out
    T("CL: rapid length per operation = API (inter-operation move not counted, 0.01 %)", t_cl_rapid)

    def t_cl_offline():
        p = os.path.join(OUT, "synthetic.clt")
        open(p, "w").write("\n".join([
            "OPFEATSTART/Mill1-F [x]", "RAPID/", "GOTO/ 0.0,0.0,25.0", "RAPID/", "GOTO/ 0.0,0.0,2.0", "FEDRAT/ MMPM,100.0",
            "GOTO/ 0.0,0.0,-5.0", "FEDRAT/ MMPM,400.0", "GOTO/ 10.0,0.0,-5.0", "RAPID/", "GOTO/ 10.0,0.0,25.0", "OPFEATEND/Mill1-F",
            "OPFEATSTART/Drill1-H [x]", "RAPID/", "GOTO/ 14.0,90.0,25.0", "CYCLE/ ON",
            "CYCLE/ DRILL,G98,28.001610,DRILLING,5.000000,2.000000,MMPM,1101.555364,5.000000,28.000000 28.000000 DWELL,0.000000",
            "GOTO/ 14.0,90.0,-3.0", "GOTO/ 14.0,14.0,-3.0", "GOTO/ 150.0,14.0,-3.0", "GOTO/ 150.0,90.0,-3.0", "CYCLE/ OFF", "OPFEATEND/Drill1-H",
            "OPFEATSTART/Drill2-H [x]", "RAPID/", "GOTO/ 0.0,0.0,25.0", "CYCLE/ ON",
            "CYCLE/ DRILL,G98,20.000000,PECKING,5.000000,2.000000,MMPM,500.000000,3.000000,28.000000 28.000000 DWELL,0.000000",
            "GOTO/ 0.0,0.0,-3.0", "CYCLE/ OFF", "OPFEATEND/Drill2-H", "FINI"]))
        m, d, d2 = [cl_summary(o) for o in parse_cl(p)]
        assert abs(m["feed_len"] - 17.0) < 1e-9 and abs(m["rapid_len"] - 53.0) < 1e-9 and abs(m["feed_t"] - (7 / 100.0 + 10 / 400.0)) < 1e-12, m
        # values measured on SOLIDWORKS CAM 2025: 4 holes dia 10 through 25 mm, clearance 5 -> 132.00644 / 604.00644 mm
        assert abs(d["feed_len"] - 132.00644) < 1e-5 and abs(d["rapid_len"] - 604.00644) < 1e-5 and d["cycle_exact"], d
        assert abs(d["feed_t"] - 132.00644 / 1101.555364) < 1e-9, d
        assert d2["cycle_exact"] is False, d2            # pecking deeper than the first peck: flagged as approximate
        return m["feed_len"], d["feed_len"], d["rapid_len"], d2["cycle_exact"]
    T("CL parser (offline): mill moves, drill cycle expansion, deep pecking flagged", t_cl_offline)

    def t_lib():
        L = lib_fs("End Mill (peripheral)", 20.0, 8.0)
        assert L["row"][:2] == (1.0, 0.375) and L["sfm"] == 685.0 and abs(L["per_tooth_in"] - 0.0044) < 1e-9, L
        L2 = lib_fs("End Mill (peripheral)", 20.0, 12.0)
        assert L2["sfm"] == 680.0, L2
        return L["row"], L2["row"], _refuses(lambda: lib_fs("End Mill (peripheral)", 20, 8, material="Unobtainium"))
    T("feed/speed library: 6061-T6, carbide 20 mm rows (exact)", t_lib)

    def t_lib_matches_cam():
        i = [x for x in G["all"] if x["kind"] == "ICWRghMillOp"][0]
        mat = "6061-T6"
        hits = []
        for cut_pct in (20, 30, 40, 50, 60, 75, 100):
            try: L = lib_fs("End Mill (peripheral)", i["tool_dia"], i["tool_dia"] * cut_pct / 100.0, mat, machine_info(c)["duty"], i["tool_material"])
            except SwxError: continue
            if abs(L["surface_m_min"] - i["surface_speed"]) < 0.01 and abs(L["per_tooth_mm"] - i["feed_per_tooth"]) < 1e-4: hits.append(cut_pct)
        return "CAM default %.3f m/min, %.5f mm/tooth; library rows matching at radial cut %% %s (informative: stock material may differ)" % (i["surface_speed"], i["feed_per_tooth"], hits)
    T("feed/speed library vs CAM default on the rough op (informative)", t_lib_matches_cam)

    def t_lib_apply():
        n = G["rough"]; i0 = [x for x in G["all"] if x["name"] == n][0]
        set_fs(c, n, spindle=1000.0, feed_per_tooth=0.01)                    # spoil, then restore from the library
        rpm, fpt = lib_apply(c, n, "End Mill (peripheral)", 0.4 * i0["tool_dia"])
        generate(c, [n]); i = op_info(c, n)
        return (close_to(i["spindle"], i0["spindle"], 0.01, "rpm vs CAM default"), close_to(i["feed"], i0["feed"], 0.01, "feed vs CAM default"))
    T("lib_apply at 40 % radial cut reproduces CAM's own default F/S (0.01 %)", t_lib_apply)

    def t_tool():
        n = G["rough"]; i0 = op_info(c, n)
        other = [t for t in machine_info(c)["tools"] if "FL" in t["comment"] and "FACE" not in t["comment"] and t["dia"] < i0["tool_dia"] and t["dia"] >= 6]
        got = set_tool(c, n, other[0]["comment"])
        i1 = op_info(c, n)
        assert got == other[0]["comment"] and abs(i1["spindle"] - i0["spindle"]) < 1e-6      # API keeps the stale speed
        lib_apply(c, n, "End Mill (peripheral)", 0.4 * i1["tool_dia"]); generate(c, [n]); i2 = op_info(c, n)
        assert i2["spindle"] > i0["spindle"], (i0["spindle"], i2["spindle"])                  # smaller tool -> faster
        return got, "stale %.0f rpm -> library %.0f rpm" % (i1["spindle"], i2["spindle"]), _refuses(lambda: set_tool(c, n, "no such tool"))
    T("set_tool keeps stale speed; lib_apply fixes it; unknown tool refused", t_tool)

    def t_contour():
        n = [x["name"] for x in G["all"] if x["kind"] == "ICWFinishMillOp3"][0]
        r = contour_params(c, n, climb=True, first=5.0, max_cut=5.0, final=0.0, entry_none=True, lead_perpendicular=True, leadout_same=True, apply_all=True)
        set_clearance(c, n, 4.0); set_fs(c, n, z_pct=25.0, leadin_pct=75.0); generate(c, [n])
        i = op_info(c, n)
        cl = [o for o in parse_cl(save_cl(c, os.path.join(OUT, "block.clt"))) if o["name"] == n][0]
        lv = sorted(set(round(m[4][2], 3) for m in cl["moves"] if m[0] == "feed" and abs(m[3][2] - m[4][2]) < 1e-6))
        assert len(lv) == 2 and abs(lv[1] - lv[0] - 5.0) < 1e-3, lv           # 10 mm pocket in two 5 mm cuts
        assert i["clearance"][0] == 4.0 and i["z_feed"][0] == 25.0 and i["leadin_feed"][0] == 75.0, i
        fz = min(cl_summary(cl)["by_feed"]); assert abs(fz - 0.25 * i["feed"]) < 0.01 * i["feed"], (fz, i["feed"])
        return r["climb"], lv, "plunge feed %.1f = 25 %% of %.1f" % (fz, i["feed"])
    T("contour: 2 levels of 5 mm (exact), Z feed 25 % in the CL (1 %)", t_contour)

    def t_drillp():
        n = G["drill"]
        r = drill_params(c, n, pecking=True, sub_peck=7.0); set_depth(c, n, 20.0); generate(c, [n])
        cyc = [o for o in parse_cl(save_cl(c, os.path.join(OUT, "block.clt"))) if o["name"] == n][0]["cycles"]
        d = [x for x in cyc if x.startswith("DRILL")][0].split(",")
        assert abs(float(d[2]) - 20.0) < 1e-6 and d[3] == "PECKING" and abs(float(d[5]) - 7.0) < 1e-6, d
        return r, d[:6]
    T("drill: pecking, sub peck 7, depth 20 appear in the CL cycle (exact)", t_drillp)

    def t_guard():
        r = [_refuses(lambda: sort_ops(c))]
        f = feature(c, G["pocket"])[0]
        g = f.__dict__.get("SetDefaultStrategyFromTechDB")
        assert g is not None and g.__qualname__.startswith("_guarded"), g                 # never reaches CAM if this fails
        r.append(_refuses(lambda: f.SetDefaultStrategyFromTechDB(1)))
        tc = ci(c.m5.IGetToolcrib(), "ICWToolcrib4")
        assert all("_guarded" in tc.__dict__[n].__qualname__ for n in ("SaveTool", "SaveTool2", "SaveTool3", "SaveActiveToolCrib"))
        r.append(_refuses(lambda: tc.SaveTool(1)))
        import swx_cam
        assert swx_cam._db_job is False and not hasattr(swx_cam, "techdb_writes_allowed")   # only techdb_job opens the guard
        assert techdb_changed(HASH0) == []
        return r[:2]
    T("TechDB guard: sort_ops and raw writing members refused, files unchanged", t_guard)

    def t_ops_fast():
        t0 = time.time(); o = operations(c); dt = time.time() - t0
        one = [op_info(c, n) for n in op_names(c)]
        assert [x["name"] for x in o] == op_names(c) and o == one, "operations() differs from op_info()"
        return "%d operations in %.2f s" % (len(o), dt), _refuses(lambda: op_info(c, "no such op"))
    T("operations() in one pass = op_info() one by one", t_ops_fast)

    def t_sort():                                  # was sort_ops(): that saves a sort scheme and is now refused
        before = [o["name"] for o in operations(c)]
        rev = order_ops(c, before[::-1]); assert rev == before[::-1], (before, rev)
        after = order_ops(c)
        assert sorted(before) == sorted(after) and op_info(c, after[0])["kind"] == "ICWFaceMillOp", (before, after)
        return after
    T("sort operations: same set, face mill first", t_sort)

    def t_pct():
        n = [x["name"] for x in G["all"] if x["kind"] == "ICWFinishMillOp3"][0]
        D = op_info(c, n)["tool_dia"]; pct = 100.0 * 2.5 / D                                # 2.5 mm as % of the tool
        r = contour_params(c, n, first_pct=pct, max_pct=pct, final=0.0); generate(c, [n])
        cl = [o for o in parse_cl(save_cl(c, os.path.join(OUT, "block.clt"))) if o["name"] == n][0]
        lv = sorted(set(round(m[4][2], 3) for m in cl["moves"] if m[0] == "feed" and abs(m[3][2] - m[4][2]) < 1e-6), reverse=True)
        assert abs(r["max"][0] - 2.5) < 1e-6 and len(lv) == 4 and all(abs(lv[i] + 2.5 * (i + 1)) < 1e-3 for i in range(4)), (r, lv)
        return "%.4g %% of dia %.4g -> levels %s" % (pct, D, lv)
    T("contour: depth cut given in % of the tool = 2.5 mm levels in a 10 mm pocket (exact)", t_pct)

    T("stock from a missing sketch / missing coordinate system refused",
      lambda: (_refuses(lambda: stock_from_sketch(c, "NoSuchSketch", 10.0)), _refuses(lambda: set_fcs(c, "NoSuchCsys"))))

    def t_insert():
        before = [o["name"] for o in operations(c)]
        n = insert_op(c, G["hole"], "centerdrill")
        assert n not in before and op_info(c, n)["kind"] == "ICWCenterDrillOp"
        delete_op(c, n)
        assert [o["name"] for o in operations(c)] == before
        return n
    T("interactive op: insert center drill, delete", t_insert)

    def t_perim():
        n = insert_perimeter_feature(c)
        assert n in [f["name"] for f in features(c)]
        return n
    T("interactive feature: part perimeter", t_perim)

    def t_post():
        g = post(c, os.path.join(OUT, "block.nc"))
        assert "G1" in g or "G01" in g, g[:200]
        ntc = len(re.findall(r"\bM0?6\b", g))
        assert ntc >= 3, ntc
        return "%d lines, %d tool changes" % (g.count("\n"), ntc)
    T("post-process: G-code with feed moves and >= 3 tool changes", t_post)

    def t_sheet():
        generate(c)
        s = setup_sheet(c, os.path.join(OUT, "sheet"))
        st = setup_times(c)
        assert abs(s["setups"][0]["total"] - st["setups"][0]["total"]) <= 0.011, (s["setups"], st)
        return s["setups"], len(s["operations"])
    T("setup sheet: setup total equals the API value (0.01 min rounding)", t_sheet)

    T("save_strategy / simulate: honest refusal", lambda: (_refuses(save_strategy), _refuses(simulate)))

    # ---- second part: 300 x 200 x 40 block, three-step hole, two clamps, an open side wall
    def t_part2():
        doc = new_part(); H = {"doc": doc}
        sk = Sketch(doc, "Top Plane"); sk.rect(0, 0, 300, 200); H["outline"] = sk.close(); extrude(doc, H["outline"], 40, reverse=True)
        for r, d in ((20, 8), (14, 20), (6, None)):                              # dia 40 x 8, dia 28 to 20, dia 12 through
            sk = Sketch(doc, "Top Plane"); sk.circle(150, 100, r); n = sk.close()
            cut(doc, n, d) if d else cut(doc, n, through_all=True)
        sk = Sketch(doc, "Top Plane"); sk.rect(20, 80, 50, 120); sk.rect(250, 80, 280, 120); H["clamps"] = sk.close()
        cast(swx.feature(doc, H["clamps"]), "IFeature").Name = "CLAMPS"      # swx_cam.feature is the CAM one; H["clamps"] = "CLAMPS"
        sk = Sketch(doc, "Top Plane"); sk.line(0, 60, 300, 60); H["open"] = sk.close()
        save_as(doc, os.path.join(OUT, "cam_block2.SLDPRT"))
        G["H"] = H; H["c"] = cam_ctx()
        # coordinate system at the model origin, Z = model Y: CL x, y = the sketch coordinates used here
        cs = cast(doc.FeatureManager.CreateCoordinateSystemUsingNumericalValues(True, 0, 0, 0, True, -math.pi / 2, 0, 0), "IFeature")
        set_fcs(H["c"], cs.Name); stock_bbox(H["c"], yp=2.0); H["feats"] = [(f["name"], f["iface"], f.get("strategies")) for f in afr(H["c"])]
        return H["feats"]
    T("part 2: block with a three-step hole", t_part2)
    H = G["H"]; c2 = H["c"]

    def t_ms():
        n = [f[0] for f in H["feats"] if "MS" in f[0] or "MultiStep" in f[1]][0]
        st = [f for f in features(c2) if f["name"] == n][0]
        have = st["strategies"]; assert st["strategy"] in have and len(have) >= 2, st
        other = [s for s in have if s != st.get("strategy")][0]
        got = set_strategy(c2, n, other)
        assert got == other
        again = ci(feature(c2, n)[1], "ICWMultiStepFeature").IGetActiveAttribute()
        assert techdb_changed(HASH0) == []
        return n, have, st.get("strategy"), "->", got, again, _refuses(lambda: set_strategy(c2, n, "No Such Strategy"))
    T("multi-step hole: strategy changed and read back; TechDB unchanged", t_ms)

    def t_avoid():
        f = insert_sketch_feature(c2, "face", H["outline"], 2.0, reverse=True); gen_op_plan(c2, [f])
        n = [o["name"] for o in operations(c2) if o["kind"] == "ICWFaceMillOp"][0]
        def gap():
            """smallest distance (mm) from the tool axis on cutting moves to each clamp"""
            cl = [o for o in parse_cl(save_cl(c2, os.path.join(OUT, "block2.clt"))) if o["name"] == n][0]
            pts = []
            for m in cl["moves"]:
                if m[0] == "feed" and abs(m[3][2] - m[4][2]) < 1e-6:
                    k = max(1, int(m[2])); pts += [tuple(m[3][i] + (m[4][i] - m[3][i]) * j / k for i in range(2)) for j in range(k + 1)]
            return [min(math.hypot(max(x0 - x, 0, x - x1), max(y0 - y, 0, y - y1)) for x, y in pts) for x0, y0, x1, y1 in H["rect"]]
        generate(c2, [n]); H["rect"] = [(20, 80, 50, 120), (250, 80, 280, 120)]
        free = gap(); k = avoid_area(c2, n, "CLAMPS", allowance=3.0); generate(c2, [n]); D = op_info(c2, n)["tool_dia"]; g = gap()
        assert k == 2 and max(free) < D / 2, (k, free)
        assert all(x >= D / 2 + 3.0 - 0.05 for x in g), (g, D)
        clear_avoid_areas(c2, n); generate(c2, [n]); back = gap()
        assert max(back) < D / 2, back
        return "loops %d, tool dia %.4g: distance to the clamps %s -> %s (>= D/2 + 3), cleared %s" % (k, D, free, g, back)
    T("avoid area: both clamp loops kept clear by D/2 + 3 mm allowance", t_avoid)

    def t_flip():
        f = insert_sketch_feature(c2, "open_profile", H["open"], 10.0, reverse=False)
        n = insert_op(c2, f, "contour"); set_tool(c2, n, "FL")
        contour_params(c2, n, first=10.0, max_cut=10.0, final=0.0)
        def side():
            generate(c2, [n])
            cl = [o for o in parse_cl(save_cl(c2, os.path.join(OUT, "block2.clt"))) if o["name"] == n][0]
            mv = max((m for m in cl["moves"] if m[0] == "feed"), key=lambda m: m[2])
            return (mv[3][1] + mv[4][1]) / 2
        a0 = flip_cut_side(c2, f); y0 = side(); a1 = flip_cut_side(c2, f, not a0); y1 = side(); D = op_info(c2, n)["tool_dia"]
        assert a1 != a0 and abs(abs(y1 - y0) - D) < 0.05, (a0, a1, y0, y1, D)                # path jumps from one side of the line to the other
        H["flip"] = (f, a1)
        return "%s y %.3f -> %s y %.3f (tool dia %.4g)" % (a0, y0, a1, y1, D), _refuses(lambda: flip_cut_side(c2, H["feats"][0][0]))
    T("open profile: flip_cut_side moves the path by exactly one tool diameter", t_flip)

    def t_pcontour():
        f, n = insert_perimeter_contour(c2, "FL")
        contour_params(c2, n, first=20.0, max_cut=20.0, final=0.0, side_cut=50.0); generate(c2, [n]); i = op_info(c2, n)
        D = i["tool_dia"]; per = 2 * (300 + 200)
        cl = [o for o in parse_cl(save_cl(c2, os.path.join(OUT, "block2.clt"))) if o["name"] == n][0]
        lv = sorted(set(round(m[4][2], 3) for m in cl["moves"] if m[0] == "feed" and abs(m[3][2] - m[4][2]) < 1e-6))
        assert i["features"] == [f] and len(lv) >= 2, (i, lv)
        # per level one lap: at least the outline, at most the lap around square corners plus leads
        assert len(lv) * per <= i["feed_len"] <= len(lv) * (per + 4 * D + 8 * D) + 100, (i["feed_len"], per, D, lv)
        return f, n, "feed %.1f mm on %d levels, outline %d mm" % (i["feed_len"], len(lv), per)
    T("part perimeter: contour inserted by hand, one lap per level (one side pass)", t_pcontour)

    def t_prompt():
        doc = H["doc"]; save(doc)
        d = [k for k, v in dims(doc).items() if abs(v - 40.0) < 1e-6]
        set_dim(doc, d[0], 45.0); rebuild(doc)
        t0 = time.time()
        with cam_prompts() as seen:
            save(doc)
        dt = time.time() - t0
        flip = flip_cut_side(cam_ctx(), H["flip"][0])
        assert dt < 90 and bbox(doc)[1][1] - bbox(doc)[0][1] > 44.9, dt
        return "saved in %.1f s, prompts answered: %s, open-profile flip %s (was %s)" % (dt, seen, flip, H["flip"][1])
    T("save after a part edit does not block on the CAM rebuild prompt", t_prompt)
finally:
    def t_restore():
        techdb_set(ORIG, a)
        now = techdb_get(a)
        assert os.path.normcase(now) == os.path.normcase(ORIG), (now, ORIG)
        return now
    T("techdb: original link restored", t_restore)
    cleanup()
    T("techdb: no file of the user changed during the run", lambda: (_ for _ in ()).throw(AssertionError(techdb_changed(HASH0))) if techdb_changed(HASH0) else HASH0)

bad = [n for n, ok in res if not ok]
print("%d checks, %d failed" % (len(res), len(bad)))
print("FAILED:", bad)
