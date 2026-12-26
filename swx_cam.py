"""swx_cam - SOLIDWORKS CAM (the CAMWorks-based add-in) helpers. See modules/cam.md.

Units of the CAM API as used here: lengths mm, feeds mm/min, spindle rpm, times minutes.
(ICWOperation toolpath lengths come back in metres; the helpers convert to mm.)
Verified on SOLIDWORKS CAM 2025 SP5. Imports from swx; swx never imports this file.
"""
import os, re, math, ctypes, sqlite3, collections, glob, hashlib, threading, time
import pythoncom
import win32com.client as wc
from win32com.client import gencache
from swx import *

CAM_DIR = r"C:\Program Files\SOLIDWORKS Corp\SOLIDWORKS CAM"
CAM_DLL = os.path.join(CAM_DIR, "cwaddinu.dll")
CAM_TLB = os.path.join(CAM_DIR, "camworks.tlb")
CAM_PROGID = "CAMWorksAddin.MWAddin"
MEB = r"C:\ProgramData\SOLIDWORKS\SOLIDWORKS CAM\MATLIBx64\Resources\microestimatingmaterials.meb"

# InsertOperation codes (CWOperationsCatalog) and interactive feature types (CWInteractiveFeatType_e)
OP = dict(rough=0, contour=1, drill=2, bore=3, ream=4, tap=5, centerdrill=8, countersink=9, threadmill=10, face=20)
FEAT = dict(pocket=0, slot=1, corner_slot=2, boss=3, hole=4, open_pocket=5, face=6, open_profile=7, engrave=8, curve=9)

_m = None
_ole = None


def _mod():
    """The generated early-binding module of camworks.tlb (pywin32 user cache)."""
    global _m, _ole
    if _m is None:
        if not os.path.exists(CAM_TLB):
            raise SwxError("SOLIDWORKS CAM is not installed (%s missing)" % CAM_TLB)
        la = pythoncom.LoadTypeLib(CAM_TLB).GetLibAttr()
        _m = gencache.EnsureModule(la[0], la[1], la[3], la[4])
        _ole = ctypes.OleDLL("oleaut32")
        _ole.CreateStdDispatch.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p,
                                           ctypes.POINTER(ctypes.c_void_p)]
    return _m


def _addr(o):
    return int(re.search(r"obj at (0x[0-9A-Fa-f]+)", repr(o)).group(1), 16)


_ti_cache = {}


def _vt_typeinfo(iface):
    if iface not in _ti_cache:
        tlb = pythoncom.LoadTypeLib(CAM_TLB)
        ti = tlb.GetTypeInfoOfGuid(getattr(_mod(), iface).CLSID)
        if ti.GetTypeAttr().typekind == pythoncom.TKIND_DISPATCH:
            ti = ti.GetRefTypeInfo(ti.GetRefTypeOfImplType(-1))
        _ti_cache[iface] = ti
    return _ti_cache[iface]


class _Std:
    """A standard dispatch built on one vtable; keeps the vtable pointer alive."""
    def __init__(self, disp, keep):
        self.d, self.keep = disp, keep

    def __getattr__(self, n):
        return getattr(self.d, n)


def ci(o, iface):
    """Cast a CAM object to the interface `iface` (e.g. "ICWOperation").

    CAM objects answer IDispatch with one merged dispatcher whose dispids do not match the type
    library, so the ordinary early-bound wrapper calls the wrong member. This queries the real
    vtable and wraps it with oleaut32.CreateStdDispatch + the interface's own type info.
    Raises SwxError when the object does not implement the interface."""
    cls = getattr(_mod(), iface)
    raw = getattr(o, "_oleobj_", o)
    raw = getattr(raw, "keep", raw)
    if raw is None:
        raise SwxError("ci(None, %s)" % iface)
    try:
        vt = raw.QueryInterface(cls.CLSID, pythoncom.IID_IUnknown)
    except pythoncom.com_error:
        vt = None
    if vt is None:
        raise SwxError("object does not implement %s" % iface)
    p = ctypes.c_void_p()
    _ole.CreateStdDispatch(None, _addr(vt), _addr(_vt_typeinfo(iface)), ctypes.byref(p))
    d = pythoncom.ObjectFromAddress(p.value, pythoncom.IID_IUnknown).QueryInterface(pythoncom.IID_IDispatch)
    out = cls(_Std(d, vt))
    for n in _DB_WRITERS:                      # an instance attribute hides the class's method of that name
        if n in cls.__dict__:
            out.__dict__[n] = _guarded(getattr(out, n), "%s.%s" % (iface, n))
    return out


# ------------------------------------------------------------------ Technology Database write guard
# CAM API members that write to the Technology Database, or may do so (the help does not say: they
# save tools / cribs / holders / schemes / default strategies, or start another user database).
_DB_WRITERS = ("SetDefaultStrategyFromTechDB", "SetDefaultStrategySchemeMill", "SetDefaultStrategySchemeTurn",
               "SetDefaultStrategySchemeEDM", "SaveTool", "SaveTool2", "SaveTool3", "SaveActiveToolCrib",
               "SaveActiveToolCribAs", "UpdateUserDefinedToolPath", "UpdateUserDefinedHolderPath", "WriteInLibrary",
               "DeleteCuttingParam", "UpdateScheme", "IStartUserTechDB", "ISwitchToUserTechDB")
_db_job = False                 # True only inside techdb_job(), where writes land in the job's own file


def _db_guard(what):
    if not _db_job:
        raise SwxError("%s writes (or may write) to the Technology Database, and that is the user's ORIGINAL file "
                       "whatever techdb_get() reports: techdb_set() does not switch the database of a running session. "
                       "Refused. Do such work on another database file: with techdb_job(job_db, backup_folder): ..." % what)


def _guarded(fn, what):
    def call(*a, **k):
        _db_guard(what)
        return fn(*a, **k)
    return call


TECHDB_JOB_NOTE = os.path.join(os.environ.get("LOCALAPPDATA", os.path.expanduser("~")), "swx_techdb_job.txt")


def techdb_main():
    """The database file CAM really opens: the installed ProgramData TechDB.cwdb of the newest version."""
    f = sorted(glob.glob(r"C:\ProgramData\SOLIDWORKS\SOLIDWORKS CAM *\TechDB\TechDB.cwdb"))
    if not f:
        raise SwxError("no installed TechDB.cwdb found under ProgramData")
    return f[-1]


class techdb_job:
    """with techdb_job(job_db, backup_folder): start_sw(); ... CAM work ...; quit_sw()

    Work on ANOTHER Technology Database. The only route that works is to put the job's file in the place
    of the installed one while SOLIDWORKS is closed (techdb_set() and the registry value TechDBPath are
    ignored). job_db: an existing .cwdb, or a new path - then it starts as a copy of the user's file.
    Entry (SOLIDWORKS must be closed): the installed TechDB.cwdb, CAM's Backup copy, the registry value
    TechDBPath and the add-in start-up flag are saved in backup_folder with md5s, then the job file goes in.
    Inside, writing calls are allowed: they land in the job's file. Exit, also after an error: SOLIDWORKS
    is closed (documents not saved are DISCARDED), the database is copied back to job_db with whatever
    CAM wrote, the user's files are restored and compared by md5. SwxError if that fails.
    Save new parts to a file inside the block: closing an unsaved part with CAM data opens a Save As
    dialog that blocks the exit.
    If the script dies in between, techdb_recover() restores; cam_load() and a new techdb_job refuse until then.
    Needs the user's permission to touch the installation's settings. The start-up must be the agent's own."""
    def __init__(self, job_db, backup_folder):
        self.job, self.folder = os.path.abspath(job_db), os.path.abspath(backup_folder)

    def __enter__(self):
        import shutil
        global _db_job
        if sw_process() is not None:
            raise SwxError("techdb_job: close SOLIDWORKS first (quit_sw) - it keeps the database open")
        if os.path.exists(TECHDB_JOB_NOTE):
            raise SwxError("an earlier techdb_job was not restored: run techdb_recover() first")
        main = techdb_main()
        if os.path.normcase(self.job) == os.path.normcase(main):
            raise SwxError("job_db must not be the installed database itself")
        if not os.path.exists(self.job):
            os.makedirs(os.path.dirname(self.job), exist_ok=True)
            shutil.copy2(main, self.job)
        ver = os.path.basename(os.path.dirname(os.path.dirname(main))).split()[-1]
        reg = [(r"Software\SolidWorks\SOLIDWORKS CAM\%s" % ver, "TechDBPath"), (_STARTUP_KEY, None)]
        files = [main] + glob.glob(os.path.join(os.path.dirname(main), "Backup", "*.cwdb"))
        self._p = preserved(self.folder, files, reg)
        self._p.__enter__()
        with open(TECHDB_JOB_NOTE, "w", encoding="utf-8") as fh:
            fh.write(self.folder)
        try:
            shutil.copyfile(self.job, main)
            if hashlib.md5(open(main, "rb").read()).digest() != hashlib.md5(open(self.job, "rb").read()).digest():
                raise SwxError("the job database did not arrive in place")
        except BaseException:
            techdb_recover()
            raise
        self.main, _db_job = main, True
        return self

    def __exit__(self, *a):
        import shutil
        global _db_job
        _db_job = False
        try:
            if sw_process() is not None:
                quit_sw(discard_unsaved=True)
        except Exception:
            p = sw_process()                                   # it was started inside this block: end it
            if p:
                import subprocess
                subprocess.run(["taskkill", "/F", "/PID", str(p[0])], capture_output=True)
                time.sleep(3)
        try:
            shutil.copyfile(self.main, self.job)
        finally:
            techdb_recover()
        return False


def techdb_recover():
    """Restore the user's Technology Database after a techdb_job whose script died (SOLIDWORKS closed).
    Harmless when there is nothing to do. -> list of the files and values restored, md5 checked."""
    if not os.path.exists(TECHDB_JOB_NOTE):
        return []
    if sw_process() is not None:
        raise SwxError("techdb_recover: close SOLIDWORKS first")
    folder = open(TECHDB_JOB_NOTE, encoding="utf-8").read().strip()
    done = restore_preserved(folder) if os.path.exists(os.path.join(folder, "restore.json")) else []
    os.remove(TECHDB_JOB_NOTE)
    return done


def techdb_files():
    """The Technology Database files a CAM session can write: the installed originals under
    ProgramData, CAM's own Backup copies, and the file named by the registry value TechDBPath."""
    out = glob.glob(r"C:\ProgramData\SOLIDWORKS\SOLIDWORKS CAM *\TechDB\*.cwdb") + \
        glob.glob(r"C:\ProgramData\SOLIDWORKS\SOLIDWORKS CAM *\TechDB\Backup\*.cwdb")
    import winreg
    try:
        root = winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\SolidWorks\SOLIDWORKS CAM")
        for i in range(winreg.QueryInfoKey(root)[0]):
            try:
                v = winreg.QueryValueEx(winreg.OpenKey(root, winreg.EnumKey(root, i)), "TechDBPath")[0]
            except OSError:
                continue
            if v and os.path.isfile(v) and os.path.normcase(v) not in [os.path.normcase(x) for x in out]:
                out.append(v)
    except OSError:
        pass
    return out


def techdb_hash(paths=None):
    """{path: md5} of the Technology Database files (default techdb_files()). Reads only; works
    without SOLIDWORKS. Take one BEFORE the CAM session and hand it to techdb_changed()."""
    return {p: hashlib.md5(open(p, "rb").read()).hexdigest() for p in (paths or techdb_files())}


def techdb_changed(before=None):
    """Files whose content differs from `before` (a techdb_hash() result; default: the one cam_load()
    took when this script first loaded CAM) -> [path]; [] = the originals are untouched."""
    b = before if before is not None else _db_hash0
    if b is None:
        raise SwxError("no earlier hash: call techdb_hash() before the CAM session and pass it in")
    now = {p: (hashlib.md5(open(p, "rb").read()).hexdigest() if os.path.isfile(p) else None) for p in b}
    return [p for p in b if now[p] != b[p]] + [p for p in techdb_files() if p not in b]


_db_hash0 = None


def coll(o):
    """ICWDispatchCollection -> list of raw items."""
    c = ci(o, "ICWDispatchCollection")
    return [c.Item(i) for i in range(c.Count)]


# ------------------------------------------------------------------ add-in, context, TechDB
def cam_load():
    """Load the add-in for this session (does not change its start-up flag) -> ICWApp5.
    Raises SwxError if it is missing or in demo mode (unlicensed). The first call of a script also
    records the hash of the TechDB files for techdb_changed()."""
    global _db_hash0
    if os.path.exists(TECHDB_JOB_NOTE) and not _db_job and sw_process() is None:
        raise SwxError("a techdb_job was not restored: run techdb_recover() before starting CAM")
    if _db_hash0 is None:
        _db_hash0 = techdb_hash()
    sw = app()
    ad = sw.GetAddInObject(CAM_PROGID)
    if ad is None:
        if not os.path.exists(CAM_DLL):
            raise SwxError("SOLIDWORKS CAM add-in not installed: %s" % CAM_DLL)
        r = sw.LoadAddIn(CAM_DLL)
        ad = sw.GetAddInObject(CAM_PROGID)
        if ad is None:
            raise SwxError("SOLIDWORKS CAM add-in did not load (LoadAddIn -> %r)" % (r,))
    a = ci(wc.dynamic.Dispatch(ad._oleobj_).GetCWApp(), "ICWApp5")
    if a.GetIsCAMWorksInDemoMode():
        raise SwxError("SOLIDWORKS CAM runs in demo mode (no licence)")
    a.SilentMode = True          # otherwise closing a document pops a CAM 'Save changes?' box
    return a


_STARTUP_KEY = r"Software\SolidWorks\AddInsStartup\{CCAC6208-0E19-6455-2022-2025CEB541FA}"     # SOLIDWORKS CAM 2025


def cam_startup(value=None):
    """Read (value=None) or write the 'load at start-up' flag of the CAM add-in (0 / 1; None if absent).
    SOLIDWORKS rewrites it to 1 on exit when the add-in was loaded in the session: read it before
    cam_load(), and write it back AFTER quit_sw() to leave the start-up state as found."""
    import winreg
    try:
        k = winreg.OpenKey(winreg.HKEY_CURRENT_USER, _STARTUP_KEY, 0, winreg.KEY_READ | winreg.KEY_SET_VALUE)
    except OSError:
        if value is None: return None
        raise SwxError("add-in start-up key not found: " + _STARTUP_KEY)
    if value is not None:
        if sw_process() is not None:
            raise SwxError("write the start-up flag after quit_sw(): SOLIDWORKS overwrites it on exit")
        winreg.SetValueEx(k, None, 0, winreg.REG_DWORD, int(value))
    return winreg.QueryValueEx(k, None)[0]


class Cam:
    """CAM objects of the ACTIVE part: a (ICWApp5), doc (IModelDoc2), d3 (ICWDoc3), pd (ICWPartDoc2),
    m5 (ICWMachine5), mm (ICWMillMachine)."""
    def __init__(self):
        self.a = cam_load()
        self.doc = cast(app().ActiveDoc, "IModelDoc2")
        cd = self.a.IGetActiveDoc()
        if cd is None:
            raise SwxError("no active CAM document (open a part first)")
        self.pd = ci(cd, "ICWPartDoc2")
        self.d3 = ci(cd, "ICWDoc3")
        mach = self.pd.IGetMachine()
        self.m5 = ci(mach, "ICWMachine5")
        self.mm = ci(mach, "ICWMillMachine")


def cam_ctx():
    return Cam()


def techdb_get(a=None):
    """The TechDB path CAM REPORTS. After techdb_set() this is not the file the session uses."""
    return (a or cam_load()).IGetTechDBPath()


def techdb_set(path, a=None):
    """Change the TechDB path CAM reports. Returns the previous path (hand it back at the end).

    THIS DOES NOT SWITCH THE DATABASE: the running session keeps using the file it opened when CAM
    loaded (normally the user's original in ProgramData), for reading and for WRITING. A strategy
    default "written to the copy" landed in the original that way. So it protects nothing; calls that
    write are refused by the guard in ci() instead. The real switch is techdb_job()."""
    a = a or cam_load()
    if not os.path.isfile(path):
        raise SwxError("TechDB file not found: %s" % path)
    old = a.IGetTechDBPath()
    a.ISetTechDBPath(path)
    now = a.IGetTechDBPath()
    if os.path.normcase(now) != os.path.normcase(path):
        raise SwxError("TechDB link is %r, wanted %r" % (now, path))
    return old


def machine_info(c):
    """Machine name, duty, post, coordinate system, tool crib tools."""
    tc = ci(c.m5.IGetToolcrib(), "ICWToolcrib4")
    tools = []
    for t in coll(tc.GetAllTools()):
        t = ci(t, "ICWTool")
        tools.append(dict(station=t.StnNo, comment=t.Comment, dia=t.CutDiameter, material=t.ToolMaterial))
    return dict(name=c.mm.Name, duty=c.m5.MachineDuty, controller=c.m5.GetController(),
                csys=c.m5.GetCoordinateSystemName(), tools=tools)


def set_post(c, ctl_path):
    """Select the post processor by full path of its .ctl file."""
    if not os.path.isfile(ctl_path):
        raise SwxError("post processor not found: %s" % ctl_path)
    c.m5.SetController2(False, ctl_path, ctl_path)       # returns False even when it worked
    got = c.m5.GetController()
    if os.path.normcase(got) != os.path.normcase(ctl_path):
        raise SwxError("post processor is %r, wanted %r" % (got, ctl_path))
    return got


def find_tool(c, text):
    """The tool-crib tool whose comment contains `text` (lowest station if several) -> raw tool."""
    tc = ci(c.m5.IGetToolcrib(), "ICWToolcrib4")
    hit = [t for t in coll(tc.GetAllTools()) if text.lower() in ci(t, "ICWTool").Comment.lower()]
    if not hit:
        raise SwxError("no tool-crib tool matches %r; have %s" % (text, [t["comment"] for t in machine_info(c)["tools"]]))
    return sorted(hit, key=lambda t: ci(t, "ICWTool").StnNo)[0]


# ------------------------------------------------------------------ stock, coordinate system
def _wp(c):
    return ci(c.m5.IGetWorkpiece(), "ICWMillWorkpiece")


def stock_size(c):
    """Stock bounding box (dx, dy, dz) in mm, model axes."""
    r = _wp(c).GetBoundingBoxSize(0, 0, 0, 0, 0, 0)
    v = [x * 1000.0 for x in r[-6:]]
    return (v[3] - v[0], v[4] - v[1], v[5] - v[2]) if len(v) == 6 else tuple(v)


def stock_bbox(c, xp=0.0, yp=0.0, zp=0.0, xn=0.0, yn=0.0, zn=0.0):
    """Stock = part bounding box grown by the given offsets (mm) on +X,+Y,+Z,-X,-Y,-Z (model axes)."""
    if not _wp(c).DefineWorkpieceAsBoundingBox(xp, yp, zp, xn, yn, zn, False, False, False):
        raise SwxError("DefineWorkpieceAsBoundingBox failed")
    return stock_size(c)


def stock_from_sketch(c, sketch, depth, reverse=False):
    """Stock = extruded sketch, depth in mm. Check stock_size() and flip `reverse` if the block grew
    away from the part."""
    if not _wp(c).DefineWorkpieceFromSWSketch(sketch, float(depth), bool(reverse)):
        raise SwxError("DefineWorkpieceFromSWSketch(%r) failed" % sketch)
    return stock_size(c)


def set_fcs(c, csys_name):
    """Use a SOLIDWORKS coordinate-system feature as Fixture Coordinate System (its Z = tool axis)."""
    if not c.m5.SetCoordinateSystem(csys_name):
        raise SwxError("SetCoordinateSystem(%r) failed" % csys_name)
    return c.m5.GetCoordinateSystemName()


# ------------------------------------------------------------------ features
def afr(c):
    """Extract Machinable Features -> list from features()."""
    c.d3.ExtractMachinableFeatures()
    return features(c)


def _setups(c):
    return coll(c.m5.IGetEnumSetups())


def _feats(c):
    out = []
    for s in _setups(c):
        bs = ci(s, "ICWBaseSetup")
        for f in coll(bs.IGetEnumFeatures()):
            out.append((bs.SetupName, ci(f, "ICWFeature"), f))
    return out


def _strategies(raw):
    """(interface that holds the strategy, names). For a multi-step hole IGetAllAttributes lists the
    milling strategies, none of which it accepts; its own list is IGetAllAttributes2."""
    try:
        ms = ci(raw, "ICWMultiStepFeature")
        return ms, list(ms.IGetAllAttributes2() or ())
    except SwxError:
        mf = ci(raw, "ICWMillFeature")
        return mf, list(mf.IGetAllAttributes() or ())


def features(c):
    """[dict(setup, name, strategy, strategies, depth, iface)]"""
    out = []
    for sn, f, raw in _feats(c):
        d = dict(setup=sn, name=f.FeatureName, iface=type(raw).__name__)
        try:
            mf = ci(raw, "ICWMillFeature")
            d.update(strategy=mf.GetAttribute("", 0)[0], strategies=_strategies(raw)[1], depth=mf.Depth)
        except Exception:
            pass
        out.append(d)
    return out


def feature(c, name):
    """-> (ICWFeature, raw) by exact name."""
    for sn, f, raw in _feats(c):
        if f.FeatureName == name:
            return f, raw
    raise SwxError("no CAM feature %r; have %s" % (name, [f.FeatureName for _, f, _ in _feats(c)]))


def set_strategy(c, name, strategy):
    """Make `strategy` (a name from features(c)[i]["strategies"]) the active one of a feature. Follow
    with gen_op_plan(c, [name]). For a multi-step hole ISetActiveAttribute has no effect; there the
    strategy's database ID goes into ICWMultiStepFeature.Attribute (that sets the feature, it does
    not write the TechDB). NEVER use SetDefaultStrategyFromTechDB for this: it rewrites the database."""
    f, raw = feature(c, name)
    mf, have = _strategies(raw)
    if strategy not in have:
        raise SwxError("%s has no strategy %r; have %s" % (name, strategy, have))
    if hasattr(mf, "GetTdbIdForAttribute"):            # multi-step hole
        i = mf.GetTdbIdForAttribute(strategy)
        if not i:
            raise SwxError("%s: no database ID for strategy %r" % (name, strategy))
        mf.Attribute = i
    else:
        mf.ISetActiveAttribute(strategy)       # ICWFeature.SetStrategy has no effect
    got = mf.GetAttribute("", 0)[0]
    if got != strategy:
        raise SwxError("%s: strategy is still %r, wanted %r" % (name, got, strategy))
    return got


def flip_cut_side(c, name, flip=None):
    """Side on which an open-profile or curve feature is cut. flip None = read, True / False = set
    (generate the operation again afterwards). CAM can change it by itself when it rebuilds after a
    part edit: read it again then and compare the CL coordinates with the wanted side. -> flag."""
    raw = feature(c, name)[1]
    for i in ("ICWOpenProfileFeat", "ICWProfileCurveFeat"):
        try:
            p = ci(raw, i); break
        except SwxError:
            p = None
    if p is None:
        raise SwxError("%s is not an open profile or curve feature" % name)
    if flip is not None and bool(p.GetFlipCutDirection()) != bool(flip):
        p.SetFlipCutDirection(bool(flip))
        if bool(p.GetFlipCutDirection()) != bool(flip):
            raise SwxError("%s: cut side did not change" % name)
    return bool(p.GetFlipCutDirection())


def insert_perimeter_feature(c, setup_index=0):
    """Part-perimeter feature (a boss around the part outline) in a mill part setup -> name."""
    before = [f.FeatureName for _, f, _ in _feats(c)]
    ci(_setups(c)[setup_index], "ICWSetup").InsertPerimeterFeature(0)
    new = [f.FeatureName for _, f, _ in _feats(c) if f.FeatureName not in before]
    if not new:
        raise SwxError("InsertPerimeterFeature made nothing")
    return new[0]


def insert_perimeter_contour(c, tool_text=None, setup_index=0):
    """Part-perimeter feature plus ONE contour mill on it. The operation plan gives such a feature no
    operation, so the contour is inserted by hand; it carries placeholder feeds/speeds: follow with
    lib_apply() / set_fs(), contour_params(), generate(). -> (feature name, operation name)"""
    f = insert_perimeter_feature(c, setup_index)
    n = insert_op(c, f, "contour")
    if tool_text:
        set_tool(c, n, tool_text)
    return f, n


def insert_sketch_feature(c, kind, sketch, depth, setup_index=0, through=False, reverse=False, up_to_stock=False):
    """Interactive 2.5-axis feature from a sketch. kind in FEAT (pocket, slot, boss, hole,
    open_pocket, face, open_profile, engrave, curve); depth mm, or up_to_stock=True (a face feature
    from the part-top outline sketch up to the stock top - on this install that variant gives a
    feature without toolpath; for a face feature pass depth = stock above the part and
    reverse=True instead) -> feature name."""
    before = [f.FeatureName for _, f, _ in _feats(c)]
    st = ci(_setups(c)[setup_index], "ICWSetup")
    r = st.CreateMillFeature(FEAT[kind], sketch, bool(up_to_stock), float(depth), bool(reverse), False, False, bool(through), 0.0, 0, True, 0)
    new = [f.FeatureName for _, f, _ in _feats(c) if f.FeatureName not in before]
    if r is None or not new:
        raise SwxError("CreateMillFeature(%s, %r) made nothing" % (kind, sketch))
    return new[0]


# ------------------------------------------------------------------ operations
def _ops(c):
    out = []
    for s in coll(c.m5.IGetEnumOpSetups()):
        bs = ci(s, "ICWBaseOpSetup")
        for o in coll(bs.IGetEnumOperations()):
            out.append((bs.OpSetupName, ci(o, "ICWOperation"), o))
    return out


def op_names(c):
    """Operation names in tree order (fast: no parameters are read)."""
    return [o.OperationName for _, o, _ in _ops(c)]


def gen_op_plan(c, names=None):
    """Generate Operation Plan for the named features (default: all), regenerating existing ones."""
    for sn, f, raw in _feats(c):
        if names is None or f.FeatureName in names:
            f.GenerateOpPlan(2)
    return [o.OperationName for _, o, _ in _ops(c)]


def op(c, name):
    """-> (ICWOperation, raw) by exact operation name."""
    for sn, o, raw in _ops(c):
        if o.OperationName == name:
            return o, raw
    raise SwxError("no operation %r; have %s" % (name, [o.OperationName for _, o, _ in _ops(c)]))


def _nc(raw):
    return ci(ci(raw, "ICWMillOperation3").IGetNCParam(), "ICWNCParam4")


def insert_op(c, feature_name, kind, after=None):
    """Interactive operation on a feature. kind in OP. after = operation name (default: last).
    The new operation has placeholder feeds/speeds: set the tool, then lib_apply() or set_fs()."""
    f, fraw = feature(c, feature_name)
    allops = _ops(c)
    ref = op(c, after)[1] if after else (allops[-1][2] if allops else None)
    r = f.InsertOperation(OP[kind], ref)
    if r is None:
        raise SwxError("InsertOperation(%s) on %s failed" % (kind, feature_name))
    return ci(r, "ICWOperation").OperationName


def delete_op(c, name):
    c.m5.DeleteOperationByName(name, False)


def combine_ops(c, name):
    """Combine Operations: merges the following same-type/same-tool operations into `name`."""
    ci(op(c, name)[1], "ICWMillOperation3").CombineOperations()
    return [o.OperationName for _, o, _ in _ops(c)]


def sort_ops(c):
    """The add-in's own Sort Operations with the default rules. Refused by default: it has to save a
    sort scheme first (UpdateScheme; without it SortOperations faults) and that may go into the user's
    Technology Database. Use order_ops(), which only moves operations in the tree."""
    _db_guard("sort_ops (UpdateScheme)")
    sl = ci(c.m5.CreateSortOperationsLogicInstance(), "ICWSortOperationsLogic")
    sl.SetStrategy(0); sl.SetOptions(1); sl.SetFirstSortBy(0); sl.SetSubsequentSortBy(2); sl.UpdateScheme()
    c.m5.SortOperations(1)
    return op_names(c)


KIND_ORDER = ("ICWFaceMillOp", "ICWRghMillOp", "ICWFinishMillOp3", "ICWCenterDrillOp", "ICWDrillOp", "ICWCounterSinkOp",
              "ICWBoreOp", "ICWReamOp", "ICWTapOp", "ICWThreadMillOp2")


def order_ops(c, names=None):
    """Put the operations of every setup in a wanted order by moving them in the operation tree (no
    sort scheme, no Technology Database). names: operation names, first to last (those left out
    follow in their present order); default: by type, KIND_ORDER = face, rough, contour, center
    drill, drill, countersink, bore, ream, tap, thread mill. Regenerate toolpaths afterwards when
    rapid moves matter. -> the names in their new order."""
    for s in coll(c.m5.IGetEnumOpSetups()):
        bs = ci(s, "ICWBaseOpSetup")
        L = [(ci(o, "ICWOperation").OperationName, type(o).__name__) for o in coll(bs.IGetEnumOperations())]
        if names is None:
            want = sorted(L, key=lambda t: KIND_ORDER.index(t[1]) if t[1] in KIND_ORDER else len(KIND_ORDER))
        else:
            want = sorted(L, key=lambda t: names.index(t[0]) if t[0] in names else len(names))
        want = [t[0] for t in want]
        for i, n in enumerate(want):
            raw = {ci(o, "ICWOperation").OperationName: o for o in coll(bs.IGetEnumOperations())}
            if list(raw)[i] != n:
                bs.InsertOperationAfter(raw[n], raw[want[i - 1]] if i else None, False)
        got = [ci(o, "ICWOperation").OperationName for o in coll(bs.IGetEnumOperations())]
        if got != want:
            raise SwxError("order_ops: operations are %s, wanted %s" % (got, want))
    return op_names(c)


def set_tool(c, name, tool_text):
    """Give the operation a tool from the crib (comment contains tool_text). Mill operations keep
    their OLD spindle speed and feed per tooth: follow with lib_apply() or set_fs()."""
    ci(op(c, name)[1], "ICWMillOperation3").SetTool(find_tool(c, tool_text))
    return ci(op(c, name)[0].IGetTool(), "ICWTool").Comment


def set_fs(c, name, spindle=None, feed_per_tooth=None, z_pct=None, leadin_pct=None, library=True):
    """Spindle rpm and feed per tooth (mm; per rev for drills). XY feed = fpt x flutes x rpm is
    recomputed by CAM at toolpath generation. z_pct / leadin_pct: % of XY feed."""
    nc = _nc(op(c, name)[1])
    nc.SetSpeedFeedMethod(1 if library else 0)
    if feed_per_tooth is not None: nc.FeedPerTooth = float(feed_per_tooth)
    if spindle is not None: nc.SetSpndlSpeed(float(spindle))
    if z_pct is not None: nc.SetZFeedrate(float(z_pct), True)
    if leadin_pct is not None: nc.SetLeadinFeedrate(float(leadin_pct), True)


def set_clearance(c, name, dist, plane=0):
    """Clearance plane: plane 0 = top of feature, distance mm."""
    nc = _nc(op(c, name)[1])
    nc.SetClrPlaneUseSetupStatus(False)
    nc.SetClrPlanePrms(float(dist), plane)


def set_depth(c, name, depth):
    """Override the machining depth (mm) of every feature of the operation."""
    o, raw = op(c, name)
    mo = ci(raw, "ICWMillOperation3")
    for f in coll(o.IGetAllFeatures()):
        mo.SetOverrideMachiningDepth(f, True)
        mo.SetMachiningDepthValue(f, float(depth))


def face_params(c, name, stepover_pct=None, min_side_pct=None, max_side_pct=None, first=None, max_cut=None, final=None,
                zigzag=None):
    """Face mill. Stepover control is forced to Automatic (ICWFaceMillOp.CutMethod = 1; 0 means
    'user-defined number of cuts', i.e. a single centre pass). Depths in mm, offsets in % of tool."""
    k = ci(op(c, name)[1], "ICWFaceMillOp")
    k.CutMethod = 1
    if stepover_pct is not None: k.SetMaxStepOver(float(stepover_pct), True)
    if min_side_pct is not None: k.SetMinSideOffset(float(min_side_pct), True)
    if max_side_pct is not None: k.SetMaxSideOffset(float(max_side_pct), True)
    if first is not None: k.SetFirstCutAmount(float(first), False)
    if max_cut is not None: k.SetMaxCutAmount(float(max_cut), False)
    if final is not None: k.SetFinalCutAmount(float(final))
    if zigzag is not None: k.ZigZagType = bool(zigzag)
    return dict(stepover=k.GetMaxStepOver(0, False), first=k.GetFirstCutAmount(0, False), max=k.GetMaxCutAmount(0, False),
                final=k.GetFinalCutAmount(), zigzag=k.ZigZagType)


def rough_params(c, name, pattern=None, stepover_pct=None, conventional=None, first=None, max_cut=None, final=None,
                 ramp_deg=None):
    """Rough mill. pattern 0 = Pocket In, 1 = Pocket Out. first/max_cut in mm (set as amounts: the
    percentage setters change the getters but not the toolpath). ramp_deg -> ramp entry."""
    o, raw = op(c, name)
    r = ci(raw, "ICWRghMillOp")
    if pattern is not None: r.PocketMethod = pattern
    if stepover_pct is not None: r.SetStepover(True, float(stepover_pct))
    if conventional is not None: r.CutMethod = 1 if conventional else 0
    if first is not None: r.FirstDepthAmt = float(first)
    if max_cut is not None: r.SbsqDepthAmt = float(max_cut)
    if final is not None: r.FinCutAmt = float(final)
    if ramp_deg is not None:
        for f in coll(o.IGetAllFeatures()):
            r.SetEntryExitType(f, 2); r.SetRampAngle(f, float(ramp_deg))
    return dict(pattern=r.PocketMethod, stepover=r.GetStepOver(False, 0), cut=r.CutMethod, first=r.FirstDepthAmt,
                max=r.SbsqDepthAmt, final=r.FinCutAmt)


def contour_params(c, name, climb=None, first=None, max_cut=None, final=None, entry_none=False, lead_perpendicular=False,
                   leadout_same=False, apply_all=False, prev_allowance=None, gouge_check=None,
                   chamfer=None, chamfer_len=None, chamfer_clear=None, chamfer_outer_edge=None,
                   first_pct=None, max_pct=None, side_cut=None):
    """Contour mill (ICWFinishMillOp3). first / max_cut / final in mm. first_pct / max_pct: a task's
    "% of tool diameter", converted here to mm with the operation's CURRENT tool (set_tool first): the
    API's own percent mode of Set...DepthCut gives wrong depths. side_cut mm: radial cut amount; when it
    is at least the material left beside the path there is a single side pass. prev_allowance=0 forces a single side pass (sets the
    override flag; without it CAM puts the automatic value back). chamfer_outer_edge True/False =
    'Feature edge: outer edge / apex'."""
    o, raw = op(c, name)
    k = ci(raw, "ICWFinishMillOp3")
    if climb is not None: k.CutMethod = 0 if climb else 1
    if first_pct is not None or max_pct is not None:
        D = ci(o.IGetTool(), "ICWTool").CutDiameter
        if first_pct is not None: first = D * first_pct / 100.0
        if max_pct is not None: max_cut = D * max_pct / 100.0
    if side_cut is not None: k.SetSideCutAmt(float(side_cut), False)
    if first is not None: k.SetFirstDepthCut(float(first), False)
    if max_cut is not None: k.SetMaxDepthCut(float(max_cut), False)
    if final is not None: k.FinalDepthCut = float(final)
    if gouge_check is not None: k.GougeCheck = bool(gouge_check)
    if chamfer is not None: k.SetIsChamferMachining(bool(chamfer))
    if chamfer_len is not None: k.SetChamferLength(float(chamfer_len))
    if chamfer_clear is not None: k.SetChamferClearance(float(chamfer_clear))
    if chamfer_outer_edge is not None: k.SetChamferType(0 if chamfer_outer_edge else 1)
    for f in coll(o.IGetAllFeatures()):
        if prev_allowance is not None:
            k.OverridePrevAllow = True
            k.SetPreviousAllowance(f, float(prev_allowance))
        if entry_none: k.SetEntryExitType(f, 0)
        if lead_perpendicular: ci(k.IGetLeadin(f), "ICWLeadInOut").LeadType = 2
        if leadout_same: ci(k.IGetLeadout(f), "ICWLeadInOut").SetIsSameLeadinout(True)
    if apply_all: k.LeadInOutApplyToAll = True
    return dict(climb=k.CutMethod == 0, first=k.GetFirstDepthCut(0, False), max=k.GetMaxDepthCut(0, False),
                final=k.FinalDepthCut, chamfer=k.GetIsChamferMachining(False), chamfer_len=k.GetChamferLength(),
                chamfer_clear=k.GetChamferClearance(), chamfer_type=k.GetChamferType())


def avoid_area(c, name, sketch, allowance=None):
    """Avoid area of an operation from ALL closed loops of a sketch (clamps). AddAvoidArea alone takes
    one loop; the definition is switched to the whole sketch and rebuilt. allowance in mm (the API
    value is metres, default 2 mm; face mill only). Generate the toolpath afterwards -> loops used."""
    o, raw = op(c, name)
    g = o.AddAvoidArea(sketch, 0)
    if g is None:
        raise SwxError("AddAvoidArea(%r) failed on %s" % (sketch, name))
    g = ci(g, "ICW3XBaseGeometry")
    g.Set3xGeometryDefinitionType(2)
    g.Rebuild()
    n = g.GetNumSegmentChains()
    if n < 1:
        raise SwxError("avoid area from %r has no closed loop" % sketch)
    if allowance is not None:
        k = ci(raw, "ICWFaceMillOp")
        k.SetAvoidAllowance(allowance / 1000.0)
        if abs(k.GetAvoidAllowance() * 1000.0 - allowance) > 1e-6:
            raise SwxError("avoid allowance reads %g mm" % (k.GetAvoidAllowance() * 1000.0))
    return n


def clear_avoid_areas(c, name):
    """Remove every avoid area of an operation."""
    op(c, name)[0].RemoveAvoidArea(None, True)


def drill_params(c, name, pecking=None, sub_peck=None, spot=None):
    """Drill (pecking, sub_peck mm) or center drill (spot=True -> spot drilling). Dwell has no API
    (defaults seen: center drill 1 s, drill 0 s)."""
    raw = op(c, name)[1]
    if type(raw).__name__ == "ICWCenterDrillOp" or spot is not None:
        k = ci(raw, "ICWCenterDrillOp")
        if spot is not None: k.type = 1 if spot else 0
        return dict(type=k.type, peck=k.GetPeckingAmt(0, 0))
    k = ci(raw, "ICWDrillOp")
    if pecking is not None: k.DrillType = 1 if pecking else 0
    if sub_peck is not None: k.SetPeckingAmt(k.GetPeckingAmt(0, 0)[0], float(sub_peck))
    return dict(type=k.DrillType, peck=k.GetPeckingAmt(0, 0))


def generate(c, names=None):
    """Generate toolpaths (named operations or all). Synchronous."""
    done = []
    for sn, o, raw in _ops(c):
        if names is None or o.OperationName in names:
            o.GenerateToolpath()
            if not o.GetIsToolpathGenerated():
                raise SwxError("no toolpath for %s" % o.OperationName)
            done.append(o.OperationName)
    return done


def op_info(c, name, _hit=None):
    """Tool, feeds/speeds and times of one operation. time = feed + rapid + noncut (what the
    Operation Parameters > Statistics tab totals); the setup sheet's operation time is feed + rapid."""
    if _hit is None:                                       # one pass over the tree, not two
        with fast_api():
            _hit = next((h for h in _ops(c) if h[1].OperationName == name), None)
            if _hit is None:
                op(c, name)                                # raises with the list of names
            return op_info(c, name, _hit)
    sn, o, raw = _hit
    t = ci(o.IGetTool(), "ICWTool")
    nc = _nc(raw)
    d = dict(name=name, kind=type(raw).__name__, setup=sn,
             features=[ci(x, "ICWFeature").FeatureName for x in coll(o.IGetAllFeatures())],
             tool=t.Comment, station=t.StnNo, tool_dia=t.CutDiameter, tool_material=t.ToolMaterial,
             library=nc.GetSpeedFeedMethod() == 1, spindle=nc.GetSpndlSpeed(), feed=nc.XYFeed, feed_per_tooth=nc.FeedPerTooth,
             surface_speed=nc.SurfaceFeed, z_feed=nc.GetZFeedrate2(0, False), leadin_feed=nc.GetLeadinFeedrate(0, False),
             clearance=nc.GetClrPlanePrms(0, 0), generated=bool(o.GetIsToolpathGenerated()),
             feed_len=o.ToolpathFeedLength * 1000.0, rapid_len=o.ToolpathRapidLength * 1000.0,
             feed_t=o.ToolpathFeedTime, rapid_t=o.ToolpathRapidTime, noncut_t=o.ToolpathNonCuttingTime)
    d["time"] = d["feed_t"] + d["rapid_t"] + d["noncut_t"]
    return d


def operations(c):
    """op_info of every operation, reading the operation tree once, inside fast_api() (0.03 s per
    operation instead of 0.45). For names only: op_names(c)."""
    with fast_api():
        return [op_info(c, h[1].OperationName, h) for h in _ops(c)]


def setup_times(c):
    """Per mill part setup: toolpath (= sum of feed + rapid of its operations, no non-cutting),
    tool_change, total = toolpath + tool_change; plus the machine totals (machine adds index time)."""
    out = []
    for s in coll(c.m5.IGetEnumOpSetups()):
        b = ci(s, "ICWBaseOpSetup")
        out.append(dict(setup=b.OpSetupName, toolpath=b.ToolpathTime, tool_change=b.ToolChangeTime, total=b.ToolpathTotalTime))
    return dict(setups=out, machine=dict(toolpath=c.m5.ToolpathTime, tool_change=c.m5.ToolChangeTime,
                                         index=c.m5.ToolIndexTime, total=c.m5.ToolpathTotalTime))


# ------------------------------------------------------------------ feed/speed library
def lib_fs(op_table, tool_dia, cut, material="6061-T6", duty="Medium duty", tool_material="Carbide"):
    """Look up the feed/speed library (read-only) the way CAM does: first table diameter >= tool,
    first cut row >= `cut`. op_table: "End Mill (peripheral)" (rough/contour mill; cut = radial depth
    mm: stepover for rough, 40 % of the tool diameter for contour on pockets/perimeters, wall
    thickness for a hole), "Face Mill", "Drill" (cut = drill diameter).
    -> dict(sfm, per_tooth_in, surface_m_min, per_tooth_mm, row)"""
    if not os.path.isfile(MEB):
        raise SwxError("feed/speed library not found: %s" % MEB)
    con = sqlite3.connect("file:%s?mode=ro" % MEB.replace("\\", "/"), uri=True)
    try:
        def one(sql, v):
            r = con.execute(sql, (v,)).fetchone()
            if r is None: raise SwxError("feed/speed library has no %r" % (v,))
            return r[0]
        mid = one("select MaterialID from tblMaterial where CommonName=?", material)
        did = one("select MaterialDutyID from tblMaterialDuty where DutyName=?", duty)
        tid = one("select ToolNameID from tblMaterialToolName where ToolName=?", tool_material)
        oid = one("select OpID from tblMaterialSFOp where OpName=?", op_table)
        rows = con.execute("select RangeMeasure, Measure1, Measure2, Measure3 from tblMaterialSF where MaterialID=? and "
                           "ToolNameID=? and MachineDutyID=? and OpID=? order by RangeMeasure, Measure1", (mid, tid, did, oid)).fetchall()
    finally:
        con.close()
    if not rows:
        raise SwxError("no library rows for %s / %s / %s / %s" % (material, duty, tool_material, op_table))
    d, cut_in = tool_dia / 25.4, cut / 25.4
    rngs = sorted(set(r[0] for r in rows))
    rng = next((x for x in rngs if x >= d - 1e-9), rngs[-1])
    cand = [r for r in rows if r[0] == rng]
    row = next((r for r in cand if r[1] >= cut_in - 1e-9), cand[-1])
    return dict(sfm=row[2], per_tooth_in=row[3], surface_m_min=row[2] * 0.3048, per_tooth_mm=row[3] * 25.4, row=row)


def lib_apply(c, name, op_table, cut, material="6061-T6"):
    """Set the library spindle speed and feed per tooth on a MILL operation whose tool or cut
    amounts were changed by API (the UI recalculates by itself, the API does not).
    Speed is capped at 12000 rpm only by CAM itself at generation. -> (rpm, fpt mm)"""
    o, raw = op(c, name)
    t = ci(o.IGetTool(), "ICWTool")
    L = lib_fs(op_table, t.CutDiameter, cut, material=material, duty=c.m5.MachineDuty, tool_material=t.ToolMaterial)
    rpm = L["surface_m_min"] * 1000.0 / (math.pi * t.CutDiameter)
    set_fs(c, name, spindle=rpm, feed_per_tooth=L["per_tooth_mm"])
    return rpm, L["per_tooth_mm"]


# ------------------------------------------------------------------ outputs
def save_cl(c, path):
    """Write the APT CL file of all operations (fast; reading CL records over COM is very slow)."""
    c.m5.SaveCLFile(path)
    if not os.path.isfile(path):
        raise SwxError("CL file not written: %s" % path)
    return path


_CYC = re.compile(r"(G9[89]),([-\d.]+),(\w+),([-\d.]+),([-\d.]+),\w+,([-\d.]+),([-\d.]+)")


def parse_cl(path):
    """CL file -> [dict(name, moves=[(kind 'rapid'|'feed', feed mm/min, length mm, p0, p1, attrib)], cycles=[line],
    cycle_exact=bool)].
    The rapid from the previous operation's end to this one's start is not counted (CAM does not
    count it either), so cl_summary reproduces op_info's rapid length too.
    Drill cycles (CYCLE/ON .. OFF; each GOTO inside is a hole position at the feature top) are
    expanded per hole into: rapid to the hole, rapid from the initial level down to the R plane
    (top + clearance), one feed move 'CYCLE' of clearance + depth at the cycle feed, rapid back to
    the initial level (G98). That reproduces CAM's feed length, feed time and rapid length for
    plain drilling and for a pecking cycle no deeper than its first peck; for a deeper pecking
    cycle or a G99 cycle the expansion is an approximation and cycle_exact is False."""
    ops_, cur, pos, rapid, feed, attr, circ, cyc, in_cyc = [], None, None, False, 0.0, None, None, None, False
    for line in open(path, encoding="latin-1"):
        line = line.strip()
        if not line: continue
        key, _, rest = line.partition("/")
        key = key.strip(); rest = rest.strip()
        if key == "OPFEATSTART":
            name = rest.split("-")[0]
            if cur is None or cur["name"] != name:
                cur = dict(name=name, moves=[], cycles=[], cycle_exact=True); ops_.append(cur)
                pos = None
        elif key == "RAPID": rapid = True
        elif key == "FEDRAT": feed = float(rest.split(",")[1])
        elif key == "MOVE_ATTRIB": attr = rest.split(",")[0]
        elif key == "CYCLE" and cur is not None:
            cur["cycles"].append(rest)
            if rest.upper().startswith("ON"): in_cyc, cyc = True, None
            elif rest.upper().startswith("OFF"): in_cyc, cyc = False, None
            else:
                m = _CYC.search(rest)
                if m:
                    cyc = dict(ret=m.group(1), depth=float(m.group(2)), type=m.group(3), peck=float(m.group(4)),
                               feed=float(m.group(6)), clear=float(m.group(7)))
                    if cyc["ret"] != "G98" or ("PECK" in cyc["type"] and cyc["depth"] > cyc["peck"] + 1e-9):
                        cur["cycle_exact"] = False
                else:
                    cur["cycle_exact"] = False
        elif key == "CIRCLE": circ = [float(x) for x in rest.split(",")[:7]] + [rest.split(",")[7].strip()]
        elif key == "GOTO":
            p = tuple(float(x) for x in rest.split(",")[:3])
            if in_cyc and cyc and cur is not None:
                z0 = pos[2] if pos is not None else p[2]                 # initial level
                top = (p[0], p[1], z0); rpl = (p[0], p[1], p[2] + cyc["clear"]); bot = (p[0], p[1], p[2] - cyc["depth"])
                if pos is not None and math.dist(pos, top) > 1e-9:
                    cur["moves"].append(("rapid", 0.0, math.dist(pos, top), pos, top, None))
                if abs(z0 - rpl[2]) > 1e-9:
                    cur["moves"].append(("rapid", 0.0, abs(z0 - rpl[2]), top, rpl, None))
                cur["moves"].append(("feed", cyc["feed"], cyc["clear"] + cyc["depth"], rpl, bot, "CYCLE"))
                cur["moves"].append(("rapid", 0.0, abs(z0 - bot[2]), bot, top, None))
                pos, rapid, attr, circ = top, False, None, None
                continue
            if pos is not None and cur is not None:
                if circ:
                    ctr, r = circ[0:3], circ[6]
                    a0 = math.atan2(pos[1] - ctr[1], pos[0] - ctr[0]); a1 = math.atan2(p[1] - ctr[1], p[0] - ctr[0])
                    d = (a1 - a0) % (2 * math.pi) if circ[7].startswith("COUNTER") else (a0 - a1) % (2 * math.pi)
                    if d < 1e-9: d = 2 * math.pi
                    L = math.hypot(r * d, p[2] - pos[2])
                else:
                    L = math.dist(pos, p)
                cur["moves"].append(("rapid" if rapid else "feed", feed, L, pos, p, attr))
            pos, rapid, attr, circ = p, False, None, None
    return ops_


def cl_summary(cl_op):
    """feed_len, rapid_len (mm), feed_t (min) = sum(length / feed), by_feed {feed: length},
    cycle_exact (False: a pecking / G99 drill cycle was only approximated - trust op_info there)."""
    mv = cl_op["moves"]
    by = collections.defaultdict(float)
    for m in mv:
        if m[0] == "feed": by[round(m[1], 2)] += m[2]
    return dict(name=cl_op["name"], feed_len=sum(m[2] for m in mv if m[0] == "feed"),
                rapid_len=sum(m[2] for m in mv if m[0] == "rapid"),
                feed_t=sum(m[2] / m[1] for m in mv if m[0] == "feed" and m[1] > 0), by_feed=dict(by),
                cycle_exact=cl_op.get("cycle_exact", True))


def post(c, path):
    """Post-process all operations -> G-code text. Writes `path` and a .set file next to it
    (tool list and 'ESTIMATED MACHINE TIME')."""
    if not c.d3.IsPostingAllowed():
        raise SwxError("posting not allowed: select a post processor (set_post) and generate all toolpaths first")
    if os.path.exists(path): os.remove(path)
    c.pd.PostProcess(path)
    if not os.path.isfile(path):
        raise SwxError("post-processing wrote no file")
    return open(path, encoding="latin-1").read()


def setup_sheet(c, folder):
    """XML setup sheet (written as <folder>\\<part>\\<file>.<setup>.xml; first setup is parsed) -> dict(path, machine_total, setups=[...], operations=[dict(feed_len, rapid_len,
    feed_t, rapid_t, noncut_t, time = feed + rapid)]). Values are rounded to 2 decimals by CAM."""
    os.makedirs(folder, exist_ok=True)
    before = set(glob.glob(os.path.join(folder, "**", "*.xml"), recursive=True))
    for st in coll(c.m5.IGetEnumOpSetups()):      # the machine-level call writes nothing; the setup-level one does
        ci(st, "ICWBaseOpSetup").GenerateXMLSetupSheet(folder, "Mill Operations", False)      # returns False even when it wrote
    new = [p for p in glob.glob(os.path.join(folder, "**", "*.xml"), recursive=True)]
    new = [p for p in new if p not in before] or sorted(new, key=os.path.getmtime)[-1:]
    if not new:
        raise SwxError("setup sheet not written into %s" % folder)
    s = open(new[0], encoding="utf-8", errors="replace").read()
    def attrs(tag):
        return [dict(re.findall(r'(\w+)="([^"]*)"', m)) for m in re.findall(r"<%s\b([^>]*)>" % tag, s)]
    f = lambda v: float(v) if re.fullmatch(r"-?[\d.]+", v or "") else None
    opsx = [dict(feed_len=f(a.get("FeedLength")), rapid_len=f(a.get("RapidLength")), feed_t=f(a.get("FeedTime")),
                 rapid_t=f(a.get("RapidTime")), noncut_t=f(a.get("RelationNonCutTime")), time=f(a.get("RelationTime")))
            for a in attrs("rep_Relation") if "RelationTime" in a]
    sets = [dict(name=a.get("SetupAttrSetupLabel"), toolpath=f(a.get("SetupAttrMachTime")), tool_change=f(a.get("SetupAttrToolChangeTime")),
                 total=f(a.get("SetupAttrTotalMachTime"))) for a in re.findall(r"<\w+\b[^>]*SetupAttrMachTime[^>]*>", s) and
            [dict(re.findall(r'(\w+)="([^"]*)"', m)) for m in re.findall(r"<\w+\b[^>]*SetupAttrMachTime[^>]*>", s)]]
    mt = re.search(r'MchTotalMachiningTimeOfMachine="([\d.]+)"', s)
    return dict(path=new[0], machine_total=float(mt.group(1)) if mt else None, setups=sets, operations=opsx)


def _cam_boxes_of(p):
    """[(hwnd, title, [(hwnd, button text)])] of the add-in's message boxes in the SOLIDWORKS process p."""
    import win32gui, win32process
    found = []

    def each(h, _):
        if win32gui.IsWindowVisible(h) and win32gui.GetClassName(h) == "#32770" and "CAM" in win32gui.GetWindowText(h) \
                and win32process.GetWindowThreadProcessId(h)[1] == p:
            kids = []
            win32gui.EnumChildWindows(h, lambda x, __: kids.append((x, win32gui.GetClassName(x), win32gui.GetWindowText(x))) or True, None)
            found.append((h, win32gui.GetWindowText(h), [(x, t.replace("&", "")) for x, k, t in kids if k == "Button" and t]))
        return True

    win32gui.EnumWindows(each, None)
    return found


def _sw_pid():
    return app().GetProcessID()


class cam_prompts:
    """with cam_prompts() as seen: save(doc)

    After a part edit the next save opens SOLIDWORKS CAM's modal rebuild prompt and the COM call never
    returns. While the block runs a thread watches for message boxes of the add-in and presses
    `answer` ("Full" = full rebuild of the CAM data). A box without that button is left alone
    (look at sw_dialogs() from another shell). seen = [(title, button pressed)].
    After the rebuild: flip_cut_side() of open profiles, feature depths and toolpaths must be
    checked / generated again."""
    def __init__(self, answer="Full"):
        self.answer, self.seen, self._stop = answer, [], threading.Event()

    def _watch(self, pid):
        import win32gui
        while not self._stop.wait(0.3):
            try:
                for h, title, btns in _cam_boxes_of(pid):
                    hit = [x for x, t in btns if t.strip().lower() == self.answer.lower()]
                    if hit:
                        win32gui.PostMessage(hit[0], 0x00F5, 0, 0)          # BM_CLICK
                        self.seen.append((title, self.answer))
                        time.sleep(1.0)
            except Exception:
                pass

    def __enter__(self):
        self._pid = _sw_pid()
        self._th = threading.Thread(target=self._watch, args=(self._pid,), daemon=True)
        self._th.start()
        return self.seen

    def __exit__(self, *a):
        self._stop.set(); self._th.join(3)
        return False


def save_strategy(*a, **k):
    raise SwxError("Saving an operation plan as a TechDB strategy has no API in SOLIDWORKS CAM 2025: "
                   "UI only (right-click the feature > Save Operation Plan), and it writes the user's TechDB")


def simulate(*a, **k):
    raise SwxError("Toolpath simulation yields no numbers through the API (pictures/STL only); "
                   "use op_info / setup_times / setup_sheet / parse_cl instead")
