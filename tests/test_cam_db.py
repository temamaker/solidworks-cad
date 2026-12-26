"""Tests of swx.preserved and swx_cam.techdb_job: working on another Technology Database.
    python -u tests/test_cam_db.py [offline]
SWAPS the installed TechDB.cwdb for a copy while it runs and restores it (md5 checked at the end). Needs
SOLIDWORKS closed at the start. 'offline': only the checks that need no SOLIDWORKS. Not part of
test_cam.py because it touches an installed file: run it only when that is allowed."""
import sys, os, subprocess, sqlite3, shutil, traceback, tempfile
HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, HERE)
import swx
from swx import *
import swx_cam
from swx_cam import *
OUT = os.path.join(HERE, "test_out", "cam_db"); os.makedirs(OUT, exist_ok=True)
BK = os.path.join(OUT, "backup"); JOB = os.path.join(OUT, "job.cwdb")
res = []


def T(name, fn):
    try:
        r = fn(); print("OK  ", name, "->", repr(r)[:400], flush=True); res.append((name, True)); return r
    except Exception as e:
        print("FAIL", name, "->", repr(e)[:600], flush=True); traceback.print_exc(limit=4); res.append((name, False))


def refuses(fn, word):
    try: fn()
    except SwxError as e:
        assert word in str(e), e
        return "refused: " + str(e)[:60]
    raise AssertionError("should have raised SwxError")


assert sw_process() is None, "close SOLIDWORKS first"
assert not os.path.exists(TECHDB_JOB_NOTE), "an earlier job is not restored: techdb_recover()"
H0 = techdb_hash(); FLAG = cam_startup(); MAIN = techdb_main()
print("start:", H0, "start-up flag", FLAG)
# a second copy of the originals, independent of the code under test
SAFE = os.path.join(OUT, "safe"); os.makedirs(SAFE, exist_ok=True)
for i, p in enumerate(H0): shutil.copy2(p, os.path.join(SAFE, "%d.cwdb" % i))
for p in (JOB,):
    if os.path.exists(p): os.remove(p)
KEY = r"Software\SolidWorks\SOLIDWORKS CAM"


def t_preserved():
    d = tempfile.mkdtemp(dir=OUT); a, b = os.path.join(d, "a.txt"), os.path.join(d, "new.txt")
    open(a, "w").write("one"); reg = (KEY, "swx_test_value"); swx._reg(*reg, value="old", typ=1)
    try:
        with preserved(os.path.join(d, "bk"), [a, b], [reg, (KEY, "swx_test_absent")]):
            open(a, "w").write("two"); open(b, "w").write("x"); swx._reg(*reg, value="new", typ=1); swx._reg(KEY, "swx_test_absent", value="z", typ=1)
            r = refuses(lambda: preserved(os.path.join(d, "bk"), [a]).__enter__(), "not restored")
            raise KeyError("job fails")
    except KeyError: pass
    assert open(a).read() == "one" and not os.path.exists(b) and swx._reg(*reg) == ("old", 1) and swx._reg(KEY, "swx_test_absent") is None
    swx._reg(*reg, delete=True); shutil.rmtree(d)
    return r, "file, new file, two registry values back after a failing job"
T("preserved: everything back although the job raised", t_preserved)


def t_crash():
    code = ("import sys, os; sys.path.insert(0, %r)\nfrom swx_cam import *\n"
            "j = techdb_job(%r, %r); j.__enter__()\nopen(j.main, 'ab').write(b'damage'); os._exit(3)" % (HERE, JOB, BK))
    p = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True)
    assert p.returncode == 3, p.stderr
    ch = techdb_changed(H0)
    r = refuses(lambda: techdb_job(JOB, BK).__enter__(), "techdb_recover"), refuses(cam_load, "techdb_recover")
    done = techdb_recover()
    assert MAIN in ch and techdb_changed(H0) == [] and MAIN in done and techdb_recover() == [], (ch, done)
    return r
T("techdb_job: script killed inside the job -> blocked, techdb_recover() restores by md5", t_crash)


def t_error():
    try:
        with techdb_job(JOB, BK): raise KeyError("job fails")
    except KeyError: pass
    assert techdb_changed(H0) == [] and refuses(lambda: swx_cam._db_guard("x"), "techdb_job")
    return "restored"
T("techdb_job: restored after an error in the block, guard on again", t_error)


def block(hole=False):
    """120 x 80 x 30 block with a 60 x 40 x 10 pocket, or with a three-step hole -> (ctx, name, active strategy, all).
    Saved to a file: an unsaved part with CAM data makes SOLIDWORKS ask for a name when it is closed."""
    d = new_part(); sk = Sketch(d, "Top Plane"); sk.rect(0, 0, 120, 80); extrude(d, sk.close(), 30, reverse=True)
    if hole:
        for r, t in ((20, 8), (14, 20)):
            sk = Sketch(d, "Top Plane"); sk.circle(60, 40, r); cut(d, sk.close(), t)
        sk = Sketch(d, "Top Plane"); sk.circle(60, 40, 6); cut(d, sk.close(), through_all=True)
    else:
        sk = Sketch(d, "Top Plane"); sk.rect(30, 20, 90, 60); cut(d, sk.close(), 10)
    save_as(d, os.path.join(OUT, "part.SLDPRT"))
    c = cam_ctx(); f = [x for x in afr(c) if ("MS" if hole else "Pocket") in x["name"]][0]; save(d)
    return c, f["name"], f["strategy"], f["strategies"]


def defaults(path):
    con = sqlite3.connect("file:%s?mode=ro" % path.replace("\\", "/"), uri=True)
    try: return con.execute('select ID, FeaID, AttrID, Attribute from FeaAttribute where "Default" <> 0').fetchall()
    finally: con.close()


def t_read():
    # edit the job file: 'Coarse' becomes the strategy of new pockets in every strategy scheme
    if not os.path.exists(JOB): shutil.copy2(MAIN, JOB)
    con = sqlite3.connect(JOB)
    con.execute("update MillStrategySchemeParams set StrategyID = 5, StrategyName = 'Coarse' where FeaID in (5, 6, 7)")
    con.commit(); con.close()
    with techdb_job(JOB, BK):
        start_sw(); got = block()[2]
    ch = techdb_changed(H0)
    assert got == "Coarse" and ch == [], (got, ch)
    return "a new pocket gets strategy %r from the job database; originals back" % got


def t_write():
    before = defaults(JOB)
    with techdb_job(JOB, BK):
        start_sw(); c, n, act, have = block(hole=True)
        ok = feature(c, n)[0].SetDefaultStrategyFromTechDB(5)
    after = defaults(JOB); ch = techdb_changed(H0)
    assert ch == [], ch
    assert after != before, (ok, "no write arrived in the job file")
    return ok, "default rows changed in the JOB file: %s -> %s" % (sorted(set(before) - set(after)), sorted(set(after) - set(before)))


def t_normal():
    start_sw(); got = block()[2]; quit_sw(discard_unsaved=True); cam_startup(FLAG)
    assert got != "Coarse", got
    return "normal session afterwards: %r" % got


if "offline" not in sys.argv:
    T("techdb_job: CAM READS the job database", t_read)
    T("techdb_job: a write lands in the job database, not in the user's", t_write)
    T("a normal session afterwards uses the user's database again", t_normal)


def t_final():
    # a normal CAM session refreshes TechDB\Backup from the main file by itself: only the main file must be equal
    now = techdb_hash()
    assert now[MAIN] == H0[MAIN] and cam_startup() == FLAG and not os.path.exists(TECHDB_JOB_NOTE) and sw_process() is None, (now, cam_startup())
    return now
T("installed database equal by md5, start-up flag as found, SOLIDWORKS closed", t_final)
bad = [n for n, ok in res if not ok]
print("%d checks, %d failed" % (len(res), len(bad)))
print("FAILED:", bad)
